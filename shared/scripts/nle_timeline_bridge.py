#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tick-exact .otio and .fcproj round-trip with non-destructive overrides."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

FCPROJ_TICKS_PER_SECOND = 254_016_000_000
KDENLIVE_FLATPAK = "org.kde.kdenlive"


def seconds_to_fc_ticks(seconds: float) -> int:
    return int(round(float(seconds) * FCPROJ_TICKS_PER_SECOND))


def fc_ticks_to_seconds(ticks: int) -> float:
    return int(ticks) / float(FCPROJ_TICKS_PER_SECOND)


def otio_from_beats(beats: list[dict], *, fps: float) -> dict:
    clips = []
    for beat in beats:
        clips.append({
            "OTIO_SCHEMA": "Clip.2",
            "name": beat["id"],
            "source_range": {
                "OTIO_SCHEMA": "TimeRange.1",
                "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": float(beat["t0"]) * fps, "rate": fps},
                "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": (float(beat["t1"]) - float(beat["t0"])) * fps, "rate": fps},
            },
        })
    return {
        "OTIO_SCHEMA": "Timeline.1",
        "name": "chaoscut",
        "tracks": {"OTIO_SCHEMA": "Stack.1", "children": [{"OTIO_SCHEMA": "Track.1", "kind": "Video", "children": clips}]},
    }


def fcproj_from_beats(beats: list[dict], *, fps: float) -> dict:
    if fps not in (24.0, 29.97, 30.0, 60.0):
        raise ValueError("fps must be 24, 29.97, 30, or 60")
    items = []
    for beat in beats:
        items.append({
            "id": beat["id"],
            "start_ticks": seconds_to_fc_ticks(beat["t0"]),
            "duration_ticks": seconds_to_fc_ticks(float(beat["t1"]) - float(beat["t0"])),
            "rate": fps,
        })
    return {"schema": "fcproj.v0.21.1", "ticks_per_second": FCPROJ_TICKS_PER_SECOND, "fps": fps, "clips": items}


def beats_from_fcproj(doc: dict) -> list[dict]:
    beats = []
    for clip in doc.get("clips") or []:
        t0 = fc_ticks_to_seconds(int(clip["start_ticks"]))
        t1 = t0 + fc_ticks_to_seconds(int(clip["duration_ticks"]))
        beats.append({"id": clip["id"], "t0": t0, "t1": t1})
    return beats


def beats_from_otio(doc: dict) -> list[dict]:
    track = doc["tracks"]["children"][0]
    beats = []
    for clip in track.get("children") or []:
        rate = float(clip["source_range"]["start_time"]["rate"])
        t0 = float(clip["source_range"]["start_time"]["value"]) / rate
        dur = float(clip["source_range"]["duration"]["value"]) / rate
        beats.append({"id": clip["name"], "t0": t0, "t1": t0 + dur})
    return beats


def diff_overrides(before: list[dict], after: list[dict]) -> dict:
    prev = {b["id"]: b for b in before}
    changed = []
    for beat in after:
        old = prev.get(beat["id"])
        if old is None or abs(old["t0"] - beat["t0"]) > 1e-9 or abs(old["t1"] - beat["t1"]) > 1e-9:
            changed.append(beat["id"])
    return {"schema": "chaoscut/overrides/v1", "locked_tracks": ["video"], "dirty_beats": changed}


def _xml_text(value: str) -> str:
    return escape(str(value))


def _xml_attr(value: str) -> str:
    return escape(str(value), {'"': "&quot;"})


def _beat_frames(beat: dict, fps: float) -> int:
    return max(int(round((float(beat["t1"]) - float(beat["t0"])) * fps)), 1)


def mlt_from_beats(beats: list[dict], *, fps: float) -> str:
    """Minimal MLT playlist melt 26.12 can open. Times are integer frames."""
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<mlt LC_NUMERIC="C" version="7.0.0" title="chaoscut" root="">',
        f'  <profile description="chaoscut" width="1920" height="1080" progressive="1" sample_aspect_num="1" sample_aspect_den="1" display_aspect_num="16" display_aspect_den="9" frame_rate_num="{int(round(fps * 1000))}" frame_rate_den="1000" colorspace="709"/>',
    ]
    cursor = 0
    entries: list[str] = []
    for index, beat in enumerate(beats):
        start = int(round(float(beat["t0"]) * fps))
        if start > cursor:
            entries.append(f'    <blank length="{start - cursor}"/>')
            cursor = start
        frames = _beat_frames(beat, fps)
        producer_id = f"producer{index}"
        beat_id = _xml_attr(beat["id"])
        last = frames - 1
        lines.extend([
            f'  <producer id="{producer_id}" in="0" out="{last}">',
            '    <property name="mlt_service">color</property>',
            '    <property name="resource">black</property>',
            f'    <property name="length">{frames}</property>',
            f'    <property name="chaoscut.beat_id">{_xml_text(beat["id"])}</property>',
            "  </producer>",
        ])
        entries.append(f'    <entry producer="{producer_id}" in="0" out="{last}"/>')
        cursor = max(cursor, start) + frames
    last_frame = max(cursor - 1, 0)
    lines.append('  <playlist id="playlist0">')
    lines.extend(entries)
    lines.extend([
        "  </playlist>",
        f'  <tractor id="tractor0" in="0" out="{last_frame}">',
        '    <track producer="playlist0"/>',
        "  </tractor>",
        "</mlt>",
        "",
    ])
    return "\n".join(lines)


def _profile_fps(root: ET.Element) -> float:
    profile = root.find("profile")
    if profile is None:
        return 30.0
    num = float(profile.get("frame_rate_num") or 30)
    den = float(profile.get("frame_rate_den") or 1)
    if den == 0:
        raise ValueError("MLT profile frame_rate_den is 0")
    return num / den


def _producer_props(producer: ET.Element) -> dict[str, str]:
    props = {}
    for prop in producer.findall("property"):
        name = prop.get("name")
        if name:
            props[name] = prop.text or ""
    return props


def _nested_xml_resource(root: ET.Element, mlt_path: Path) -> Path | None:
    producers = {prod.get("id"): prod for prod in root.findall("producer") if prod.get("id")}
    playlist = root.find("playlist")
    if playlist is None:
        return None
    entries = list(playlist)
    if len(entries) != 1 or entries[0].tag != "entry":
        return None
    producer = producers.get(entries[0].get("producer") or "")
    if producer is None:
        return None
    props = _producer_props(producer)
    if props.get("mlt_service") != "xml":
        return None
    resource = props.get("resource") or ""
    if not resource:
        return None
    candidate = Path(resource)
    if not candidate.is_absolute():
        base = Path(root.get("root") or mlt_path.parent)
        candidate = (base / resource).resolve()
    if candidate.is_file() and candidate.resolve() != mlt_path.resolve():
        return candidate
    return None


def beats_from_mlt(mlt_path: Path) -> list[dict]:
    """Read beat ids and timeline times from an MLT playlist melt can open."""
    path = Path(mlt_path)
    root = ET.parse(path).getroot()
    nested = _nested_xml_resource(root, path)
    if nested is not None:
        return beats_from_mlt(nested)
    fps = _profile_fps(root)
    producers = {prod.get("id"): prod for prod in root.findall("producer") if prod.get("id")}
    playlist = root.find("playlist")
    if playlist is None:
        raise ValueError(f"MLT playlist missing in {path}")
    beats = []
    cursor = 0
    blank_index = 0
    for child in playlist:
        if child.tag == "blank":
            cursor += max(int(child.get("length") or 0), 0)
            blank_index += 1
            continue
        if child.tag != "entry":
            continue
        producer_id = child.get("producer") or ""
        producer = producers.get(producer_id)
        props = _producer_props(producer) if producer is not None else {}
        beat_id = props.get("chaoscut.beat_id") or (producer.get("id") if producer is not None else producer_id) or f"clip{len(beats)}"
        in_frame = int(child.get("in") or 0)
        out_frame = child.get("out")
        if out_frame is None:
            frames = int(props.get("length") or 1)
        else:
            frames = int(out_frame) - in_frame + 1
        frames = max(frames, 1)
        t0 = cursor / fps
        t1 = (cursor + frames) / fps
        beats.append({"id": beat_id, "t0": t0, "t1": t1})
        cursor += frames
    if not beats and blank_index:
        raise ValueError(f"MLT playlist in {path} has blanks only and no clip ids")
    return beats


def locate_melt() -> dict | None:
    """Find melt on PATH or in the Kdenlive Flatpak. Does not change PATH."""
    flatpak = shutil.which("flatpak")
    if flatpak:
        info = subprocess.run(
            [flatpak, "info", KDENLIVE_FLATPAK],
            capture_output=True, text=True, timeout=20,
        )
        if info.returncode == 0:
            version = ""
            for line in (info.stdout or "").splitlines():
                if line.strip().lower().startswith("version:"):
                    version = line.split(":", 1)[1].strip()
                    break
            return {
                "kind": "flatpak",
                "argv": [flatpak, "run", "--command=melt", KDENLIVE_FLATPAK],
                "kdenlive_version": version,
                "label": f"flatpak run --command=melt {KDENLIVE_FLATPAK}",
            }
    melt = shutil.which("melt")
    if melt:
        return {"kind": "path", "argv": [melt], "kdenlive_version": None, "label": melt}
    return None


def _melt_argv(located: dict, paths: list[Path]) -> list[str]:
    argv = list(located["argv"])
    if located.get("kind") != "flatpak":
        return argv
    extras = []
    seen = set()
    for path in paths:
        resolved = str(Path(path).resolve())
        parent = str(Path(resolved).parent)
        for item in (resolved, parent):
            flag = f"--filesystem={item}"
            if flag not in seen:
                extras.append(flag)
                seen.add(flag)
    return [argv[0], "run", *extras, *argv[2:]]


def _run_melt(located: dict, args: list[str], paths: list[Path], timeout: int = 60) -> subprocess.CompletedProcess:
    cmd = _melt_argv(located, paths) + args
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def melt_version(located: dict | None = None) -> str:
    found = located if located is not None else locate_melt()
    if not found:
        raise FileNotFoundError("melt is not installed; Kdenlive round-trip cannot run")
    proc = _run_melt(found, ["-version"], [])
    text = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    if proc.returncode != 0 or not text:
        raise RuntimeError(f"melt -version failed: {text[-400:]}")
    for line in text.splitlines():
        if line.lower().startswith("melt "):
            return line.strip()
    return text.splitlines()[0].strip()


def melt_probe(mlt_path: Path) -> dict:
    """Invoke melt when it is installed. Missing melt fails closed."""
    located = locate_melt()
    if not located:
        raise FileNotFoundError("melt is not installed; Kdenlive round-trip cannot run")
    path = Path(mlt_path)
    proc = _run_melt(
        located,
        [str(path), "-consumer", "null", "terminate_on_pause=1"],
        [path],
    )
    err = (proc.stderr or "") + (proc.stdout or "")
    # Flatpak melt prints GTK "Failed to load module" on this workstation. That is not an MLT load failure.
    if proc.returncode != 0 or "Failed to load" in err.replace("Failed to load module", ""):
        raise RuntimeError(f"melt failed to open {path}: {err[-400:]}")
    return {
        "melt": located["label"],
        "kind": located["kind"],
        "kdenlive_version": located.get("kdenlive_version"),
        "melt_version": melt_version(located),
        "returncode": proc.returncode,
        "stderr": err[-400:],
    }


def melt_roundtrip(beats: list[dict], workdir: Path, *, fps: float) -> dict:
    """Export MLT, open it with melt, dump XML, and import beats back."""
    located = locate_melt()
    if not located:
        raise FileNotFoundError("melt is not installed; Kdenlive round-trip cannot run")
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    mlt_path = work / "timeline.mlt"
    dump_path = work / "timeline-melt.mlt"
    mlt_path.write_text(mlt_from_beats(beats, fps=fps), encoding="utf-8")
    probe = melt_probe(mlt_path)
    dump = _run_melt(
        located,
        [str(mlt_path), "-consumer", f"xml:{dump_path}"],
        [mlt_path, dump_path],
    )
    dump_err = (dump.stderr or "") + (dump.stdout or "")
    if dump.returncode != 0 or "Failed to load" in dump_err.replace("Failed to load module", "") or not dump_path.is_file():
        raise RuntimeError(f"melt failed to dump {mlt_path}: {dump_err[-400:]}")
    imported = beats_from_mlt(dump_path)
    return {
        **probe,
        "mlt": str(mlt_path),
        "dump": str(dump_path),
        "beats": imported,
        "dump_returncode": dump.returncode,
    }


def confine(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    resolved.relative_to(root.resolve())
    return resolved


def beats_touched_by_slip(beats: list[dict], beat_id: str, slip_s: float) -> list[str]:
    prev = {b["id"]: b for b in beats}
    old = prev[beat_id]
    new_t0 = float(old["t0"]) + float(slip_s)
    new_t1 = float(old["t1"]) + float(slip_s)
    dirty = []
    for beat in beats:
        if float(beat["t0"]) < new_t1 and float(beat["t1"]) > new_t0:
            dirty.append(beat["id"])
        elif beat["id"] == beat_id:
            dirty.append(beat["id"])
    # A slip touches the moved beat and at most its immediate neighbours.
    ordered = [b["id"] for b in beats]
    if beat_id in ordered:
        i = ordered.index(beat_id)
        window = set(ordered[max(0, i - 1) : i + 2])
        dirty = [bid for bid in dirty if bid in window]
    return dirty


def invalidate_beats(manifest: dict, dirty_ids: list[str]) -> dict:
    beats = []
    for beat in manifest.get("beats") or []:
        item = dict(beat)
        if item.get("id") in dirty_ids:
            item["dirty"] = True
        beats.append(item)
    return {**manifest, "beats": beats}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--beats", type=Path, required=True)
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--otio", type=Path, required=True)
    ap.add_argument("--fcproj", type=Path, required=True)
    a = ap.parse_args(argv)
    beats = json.loads(a.beats.read_text(encoding="utf-8"))
    a.otio.write_text(json.dumps(otio_from_beats(beats, fps=a.fps), indent=2) + "\n", encoding="utf-8")
    a.fcproj.write_text(json.dumps(fcproj_from_beats(beats, fps=a.fps), indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

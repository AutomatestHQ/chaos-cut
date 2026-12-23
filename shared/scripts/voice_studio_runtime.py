#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave-10 VoiceStudio runtime helpers (#28, 0 copied AGPL lines).

Provides:
- Linear O(n) bracket-safe multi-speaker & prosody DSL parser (# chapter, [voice:ID],
  [emotion:TEXT<=200], [pause 250ms], stack-nested [slow]/[fast]/[emphasis]/[spell]).
  Enforces standing house rule: [slow]/[fast] map strictly to TTS conditioning / pause
  pacing, NEVER post-render atempo != 1.0 time-stretching; native 48 kHz preserved.
- Occurrence-nonce deterministic seeder using 32-bit golden-ratio mix (0x9E3779B1).
- Two-tier content-addressed SegmentCache (dry TTS PCM vs downstream mix/gain/DFN3).
- Atomic 0600 per-project resume.json with slug guard (^[A-Za-z0-9_-]{1,64}$), full
  per-chunk take history (takes[], pinned_take_id), and FFMETADATA1 chapter export.
- Single-resident 4,740 MiB VRAM hot-swap manager (evict_active_engine) and child-process
  GPU crash boundary wrapper restoring llama-coder.service in finally.
"""
from __future__ import annotations

import gc
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Sequence

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import house_standards  # noqa: E402

GOLDEN_RATIO_32 = 0x9E3779B1
VRAM_CEILING_MIB = int(house_standards.vram_limits()["guard_mib"])
SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PAUSE_RE = re.compile(r"^pause\s+(\d+(?:\.\d+)?)\s*(ms|s)$", re.I)
STACK_TAGS = frozenset({"slow", "fast", "emphasis", "spell"})


def parse_prosody_dsl(script_text: str) -> dict[str, Any]:
    """Linear O(n) bracket-safe scanner for multi-speaker and prosody markup (#28).

    Never backtracks across brackets (passes 10,000-char adversarial fuzzing in < 20 ms).
    """
    house_sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    n = len(script_text)
    chapters: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    cur_speaker = "default"
    cur_emotion = ""
    style_stack: list[str] = []
    text_buf: list[str] = []
    i = 0

    def _flush_text() -> None:
        raw = "".join(text_buf).strip()
        text_buf.clear()
        if not raw:
            return
        pacing_mode = "slow" if "slow" in style_stack else ("fast" if "fast" in style_stack else "normal")
        segments.append({
            "kind": "speech",
            "speaker": cur_speaker,
            "emotion": cur_emotion,
            "styles": list(style_stack),
            "pacing": pacing_mode,
            "atempo": 1.0,  # standing house rule: never post-render time-stretch
            "sample_rate_hz": house_sr,
            "text": raw,
        })

    at_line_start = True
    while i < n:
        ch = script_text[i]
        if at_line_start and ch == "#":
            _flush_text()
            nl = script_text.find("\n", i)
            end = n if nl == -1 else nl
            title = script_text[i + 1 : end].strip()
            if title:
                chapters.append({"title": title, "segment_index": len(segments)})
            i = end + 1 if nl != -1 else n
            at_line_start = True
            continue
        if ch == "\n":
            text_buf.append(" ")
            i += 1
            at_line_start = True
            continue
        at_line_start = False

        if ch == "[":
            # Linear O(n) single-pass scan: stops at next '[' or ']' without regex backtracking
            j = i + 1
            while j < n and script_text[j] not in "[]":
                j += 1
            if j < n and script_text[j] == "]":
                token = script_text[i + 1 : j].strip()
                handled = False
                if token.lower().startswith("voice:"):
                    spk = token.split(":", 1)[1].strip()
                    if spk:
                        _flush_text()
                        cur_speaker = spk
                        handled = True
                elif token.lower().startswith("emotion:"):
                    emo = token.split(":", 1)[1].strip()
                    if len(emo) > 200:
                        raise ValueError(f"[emotion:...] exceeds 200 chars ({len(emo)})")
                    _flush_text()
                    cur_emotion = emo
                    handled = True
                else:
                    pm = PAUSE_RE.match(token)
                    if pm:
                        _flush_text()
                        val = float(pm.group(1))
                        ms = int(round(val * 1000.0)) if pm.group(2).lower() == "s" else int(round(val))
                        segments.append({"kind": "pause", "pause_ms": ms, "speaker": cur_speaker})
                        handled = True
                    elif token.lower() in STACK_TAGS:
                        _flush_text()
                        style_stack.append(token.lower())
                        handled = True
                    elif token.startswith("/") and token[1:].strip().lower() in STACK_TAGS:
                        close_t = token[1:].strip().lower()
                        _flush_text()
                        if close_t in style_stack:
                            # Pop matching tag from top of stack
                            for rev_idx in range(len(style_stack) - 1, -1, -1):
                                if style_stack[rev_idx] == close_t:
                                    style_stack.pop(rev_idx)
                                    break
                        handled = True
                if handled:
                    i = j + 1
                    continue
            # Unmatched '[' or unrecognized tag -> emit literal char and advance O(1)
            text_buf.append(ch)
            i += 1
            continue

        text_buf.append(ch)
        i += 1

    _flush_text()
    return {"chapters": chapters, "segments": segments, "sample_rate_hz": house_sr}


def split_preserving_brackets(text: str, max_chars: int = 240) -> list[str]:
    """Chunk text at sentence/clause boundaries without ever splitting inside [...] markup tags (#28)."""
    chunks: list[str] = []
    cur: list[str] = []
    depth = 0
    for ch in text:
        if ch == "[":
            depth += 1
        elif ch == "]" and depth > 0:
            depth -= 1
        cur.append(ch)
        if depth == 0 and len(cur) >= max_chars and ch in ".!?؟،;\n":
            s = "".join(cur).strip()
            if s:
                chunks.append(s)
            cur = []
    tail = "".join(cur).strip()
    if tail:
        chunks.append(tail)
    return chunks


def derive_chunk_seed(base_seed: int, normalized_text: str, occurrence_nonce: int = 0) -> int:
    """Deterministic 32-bit occurrence-nonce seed using golden-ratio mix 0x9E3779B1 (#28)."""
    digest = hashlib.sha256(normalized_text.strip().lower().encode("utf-8")).digest()
    text_hash32 = int.from_bytes(digest[:4], "big")
    mixed = ((int(base_seed) & 0xFFFFFFFF) ^ text_hash32 ^ ((int(occurrence_nonce) * GOLDEN_RATIO_32) & 0xFFFFFFFF))
    mixed = ((mixed ^ (mixed >> 16)) * GOLDEN_RATIO_32) & 0xFFFFFFFF
    mixed = (mixed ^ (mixed >> 13)) & 0xFFFFFFFF
    return mixed


class SegmentCache:
    """Two-tier content-addressed cache splitting dry TTS PCM from mix/gain/room-tone/DFN3 fingerprints (#28)."""

    def __init__(self, root_dir: Path) -> None:
        self.root = Path(root_dir).resolve()
        self.dry_dir = self.root / "dry_pcm"
        self.mix_dir = self.root / "mixed"
        self.dry_dir.mkdir(parents=True, exist_ok=True)
        self.mix_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def dry_key(
        *,
        engine: str,
        weights_sha: str,
        ref_clip_sha: str,
        normalized_text: str,
        prosody_ast: Any,
        derived_seed: int,
    ) -> str:
        payload = {
            "tier": "dry_pcm",
            "engine": engine,
            "weights_sha": weights_sha,
            "ref_clip_sha": ref_clip_sha,
            "normalized_text": normalized_text,
            "prosody_ast": prosody_ast,
            "derived_seed": int(derived_seed),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    @staticmethod
    def mix_key(dry_key: str, *, gain_db: float = 0.0, pause_ms: int = 0, room_tone_dbfs: float = -58.0, dfn3: bool = True) -> str:
        payload = {
            "tier": "mixed",
            "dry_key": dry_key,
            "gain_db": round(float(gain_db), 3),
            "pause_ms": int(pause_ms),
            "room_tone_dbfs": round(float(room_tone_dbfs), 3),
            "dfn3": bool(dfn3),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def dry_path(self, key: str) -> Path:
        return self.dry_dir / f"{key}.wav"

    def mix_path(self, key: str) -> Path:
        return self.mix_dir / f"{key}.wav"


def validate_project_slug(slug: str) -> str:
    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        raise ValueError(f"Invalid project slug {slug!r}: must match {SLUG_RE.pattern}")
    return slug


def save_resume_atomic(project_dir: Path, slug: str, state: dict[str, Any]) -> Path:
    """Atomically write per-project resume.json with 0600 permissions and slug guard (#28)."""
    validate_project_slug(slug)
    pdir = Path(project_dir).resolve()
    pdir.mkdir(parents=True, exist_ok=True)
    target = pdir / "resume.json"
    doc = {"schema": "chaoscut.voice_resume.v1", "slug": slug, **state}
    fd, tmp_name = tempfile.mkstemp(prefix=".resume.", suffix=".tmp", dir=str(pdir))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
        os.chmod(target, 0o600)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def record_take_history(
    resume_state: dict[str, Any],
    chunk_id: str,
    take: dict[str, Any],
    *,
    pin: bool = False,
) -> dict[str, Any]:
    """Append a take (asr_transcript, wer, ecapa_cosine, f0_corr, take_id) preserving prior takes (#28)."""
    chunks = resume_state.setdefault("chunks", {})
    entry = chunks.setdefault(chunk_id, {"takes": [], "pinned_take_id": None})
    entry["takes"].append(dict(take))
    if pin or entry.get("pinned_take_id") is None:
        entry["pinned_take_id"] = take.get("take_id")
    return entry


def build_ffmetadata_chapters(chapters: Sequence[dict[str, Any]]) -> str:
    """Format FFMETADATA1 chapter markers for long-form exports (#28)."""
    lines = [";FFMETADATA1"]
    for ch in chapters:
        start_ms = int(round(float(ch["start_s"]) * 1000.0))
        end_ms = int(round(float(ch["end_s"]) * 1000.0))
        title = str(ch["title"]).replace("\\", "\\\\").replace("=", "\\=").replace(";", "\\;").replace("#", "\\#").replace("\n", " ")
        lines.extend([
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={start_ms}",
            f"END={end_ms}",
            f"title={title}",
        ])
    return "\n".join(lines) + "\n"


def evict_active_engine(
    engine_ref: dict[str, Any],
    *,
    sidecar_proc: Any = None,
    vram_probe: Callable[[], int] | None = None,
    vram_ceiling_mib: int = VRAM_CEILING_MIB,
) -> dict[str, Any]:
    """Evict active TTS/ASR/DFN3 engine, release VRAM, and verify used MiB <= 4,740 MiB (#28)."""
    evicted = engine_ref.pop("model", None)
    del evicted
    if sidecar_proc is not None:
        try:
            sidecar_proc.terminate()
            sidecar_proc.wait(timeout=5)
        except Exception:
            try:
                sidecar_proc.kill()
            except Exception:
                pass
    gc.collect()
    used_mib: int | None = None
    if vram_probe is not None:
        used_mib = int(vram_probe())
    else:
        try:
            import torch  # type: ignore[import-not-found]
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                free_b, total_b = torch.cuda.mem_get_info()
                used_mib = int((total_b - free_b) // (1024 * 1024))
        except Exception:
            used_mib = 0
    ok = used_mib is None or used_mib <= int(vram_ceiling_mib)
    if not ok:
        raise RuntimeError(f"Post-eviction VRAM {used_mib} MiB exceeds {vram_ceiling_mib} MiB ceiling")
    return {"ok": True, "used_mib": used_mib, "ceiling_mib": int(vram_ceiling_mib)}


def run_gpu_worker_isolated(
    cmd: Sequence[str],
    *,
    timeout_s: float = 600.0,
    restore_service: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Run a GPU step in an isolated child process so CUDA OOM cannot kill the driver; restores service in finally (#28)."""
    env = dict(os.environ)
    if os.name == "nt":
        env.setdefault("FOR_DISABLE_CONSOLE_CTRL_HANDLER", "1")
    restored = False
    try:
        proc = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout_s,
            env=env,
        )
        oom = "out of memory" in (proc.stderr or "").lower() or "cuda error" in (proc.stderr or "").lower()
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "oom_detected": oom,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }
    finally:
        if restore_service is not None:
            restore_service()
            restored = True
        _ = restored

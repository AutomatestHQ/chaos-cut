#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""fetch_asr_models.py [--list] [--verify] [--root DIR] [NAME ...]

Download the pinned ASR models from docs/setup/models.lock.json and verify SHA256 (stdlib only: urllib, hashlib).
  no NAME      = the production set: whisper-large-v3 (GPU profile) and whisper-medium (explicit CPU profile)
  NAME ...     = any of the lock entries (whisper-small, ctc-ar, ctc-en, ...)  |  --list shows them with sizes
  --verify     = check what is on disk, download nothing (exit 1 when a file is missing or wrong)
Root: --root, else env VP_ASR_MODELS, else ~/.cache/video-producer/asr-models. Whisper folders are laid out as faster-whisper expects
(<root>/faster-whisper-large-v3/model.bin ...) and transcribe.py finds them there. ctc-en goes to <TORCH_HOME or ~/.cache/torch>/hub/checkpoints/.
Files download to NAME.part, are hashed, then renamed: a wrong hash deletes the partial file and exits 1. Existing verified files are kept.
Set HF_ENDPOINT to use a mirror. A token is never needed for these public models; none is read or printed."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

LOCK = Path(__file__).resolve().parents[3] / "docs/setup/models.lock.json"   # the one model lock (setup); the skill-local lock was merged into it
LOCK_IDS = {"whisper-large-v3": "faster-whisper-large-v3", "whisper-medium": "faster-whisper-medium", "whisper-small": "faster-whisper-small",
            "ctc-ar": "wav2vec2-xlsr-53-arabic", "ctc-en": "wav2vec2-base-960h"}
DEST = {"whisper-large-v3": "faster-whisper-large-v3", "whisper-medium": "faster-whisper-medium", "whisper-small": "faster-whisper-small",
        "ctc-ar": "wav2vec2-large-xlsr-53-arabic", "ctc-en": "torch-hub/checkpoints/wav2vec2_fairseq_base_ls960_asr_ls960.pth"}
DEFAULT_SET = ("whisper-large-v3", "whisper-medium")


class HashMismatch(Exception):
    pass


class VerifyError(Exception):
    """A locked file is missing, has the wrong size, or has the wrong SHA256."""


def load_lock(path: Path = LOCK) -> dict:
    """ASR entries of docs/setup/models.lock.json, in the transcription view (file/bytes keys, transcription names)."""
    by_id = {m["id"]: m for m in json.loads(path.read_text(encoding="utf-8"))["models"]}
    out = {}
    for name, mid in LOCK_IDS.items():
        m = by_id[mid]
        e = {"kind": m["kind"], "license": m.get("licence"), "role": m.get("role"), "dest": DEST[name]}
        e.update({k: m[k] for k in ("verification", "verified_at", "verified_by", "verified_on", "evidence", "note") if k in m})
        if m["kind"] == "hf":
            e.update(repo=m["repo"], revision=m["revision"],
                     files=[{"file": f["path"], "sha256": f["sha256"], "bytes": f["size"]} for f in m["files"]])
        else:
            f = m["files"][0]
            e.update(url=f["url"], sha256=f["sha256"], bytes=f["size"])
        out[name] = e
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def models_root(root=None) -> Path:
    return Path(root or os.environ.get("VP_ASR_MODELS") or Path.home() / ".cache/video-producer/asr-models")


def torch_checkpoints(env=None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("TORCH_HOME") or Path.home() / ".cache/torch") / "hub/checkpoints"


def targets(name: str, entry: dict, root: Path, env=None):
    """[(url, dest_path, sha256, bytes)] for one lock entry."""
    if entry["kind"] == "url":
        return [(entry["url"], torch_checkpoints(env) / Path(entry["dest"]).name, entry["sha256"], entry["bytes"])]
    base = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/") if env is None else (env.get("HF_ENDPOINT") or "https://huggingface.co").rstrip("/")
    return [(f"{base}/{entry['repo']}/resolve/{entry['revision']}/{f['file']}", root / entry["dest"] / f["file"], f["sha256"], f["bytes"]) for f in entry["files"]]


def verify_file(dest: Path, sha: str, size: int) -> bool:
    return dest.is_file() and dest.stat().st_size == size and sha256_file(dest) == sha


def marker_path(dest: Path) -> Path:
    return dest.with_name(dest.name + ".verified")


def verify_file_cached(dest: Path, sha: str, size: int, deep: bool = False, hasher=None) -> str:
    """Runtime check of one locked file. Size is ALWAYS checked. SHA256 is computed on first use (no marker), when the file's size or mtime
    changed since the marker was written, or when deep=True (--verify); otherwise the cached marker is trusted. Returns "marker" or "sha256".
    Raises VerifyError on a missing file, wrong size or wrong hash (a wrong hash also removes a stale marker)."""
    if not dest.is_file():
        raise VerifyError(f"missing {dest}")
    st = dest.stat()
    if st.st_size != size:
        raise VerifyError(f"{dest}: size {st.st_size} != locked {size}")
    mk = marker_path(dest)
    want = {"sha256": sha, "bytes": size, "mtime_ns": st.st_mtime_ns}
    if not deep and mk.is_file():
        try:
            if json.loads(mk.read_text(encoding="utf-8")) == want:
                return "marker"
        except (OSError, ValueError):
            pass
    got = (hasher or sha256_file)(dest)
    if got != sha:
        try:
            mk.unlink()
        except OSError:
            pass
        raise VerifyError(f"{dest}: SHA256 {got} != locked {sha}")
    try:
        mk.write_text(json.dumps(want), encoding="utf-8")
    except OSError:
        pass        # read-only model folder: still verified this run, just not cached
    return "sha256"


def verify_targets(items, deep: bool = False, hasher=None) -> dict:
    """items: [(dest, sha256, bytes)]. Returns {"files": n, "method": "sha256"|"marker"}; raises VerifyError."""
    methods = [verify_file_cached(d, s, b, deep, hasher) for d, s, b in items]
    return {"files": len(items), "method": "sha256" if "sha256" in methods else "marker"}


def verify_locked(name: str, lock: dict, root=None, deep: bool = False, env=None, directory=None, hasher=None) -> dict:
    """Verify every file of lock entry NAME on disk (under root, or under DIRECTORY for an hf entry) and return
    {"name", "revision"|"url", "files", "method", "path"}. Raises VerifyError."""
    entry = lock[name]
    if directory is not None and entry["kind"] == "hf":
        items = [(Path(directory) / f["file"], f["sha256"], f["bytes"]) for f in entry["files"]]
    else:
        items = [(dest, sha, size) for _, dest, sha, size in targets(name, entry, models_root(root), env)]
    info = verify_targets(items, deep, hasher)
    path = Path(directory) if directory is not None else (items[0][0].parent if entry["kind"] == "hf" else items[0][0])
    return {"name": name, "revision": entry.get("revision") or entry.get("sha256"), "path": str(path), **info}


def download(url: str, dest: Path, sha: str, opener=urllib.request.urlopen) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": "video-producer-fetch-asr-models"})
    with opener(req, timeout=120) as r, open(part, "wb") as out:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            out.write(chunk)
    if h.hexdigest() != sha:
        part.unlink()
        raise HashMismatch(f"{url}: SHA256 {h.hexdigest()} != locked {sha}")
    part.replace(dest)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("names", nargs="*"); ap.add_argument("--list", action="store_true"); ap.add_argument("--verify", action="store_true"); ap.add_argument("--root")
    a = ap.parse_args(argv)
    lock = load_lock()
    if a.list:
        for k, v in lock.items():
            tot = sum(f["bytes"] for f in v["files"]) if "files" in v else v["bytes"]
            print(f"{k:18} {tot / 1e6:9.1f} MB  {v['license'][:40]:40} {v['role']}")
        return 0
    names = a.names or list(DEFAULT_SET)
    unknown = [n for n in names if n not in lock]
    if unknown:
        print(f"unknown model(s): {unknown}; known: {sorted(lock)}", file=sys.stderr)
        return 2
    root, bad = models_root(a.root), 0
    for n in names:
        for url, dest, sha, size in targets(n, lock[n], root):
            if verify_file(dest, sha, size):
                print(f"OK    {n}: {dest}")
                continue
            if a.verify:
                print(f"FAIL  {n}: missing or wrong {dest}")
                bad += 1
                continue
            print(f"GET   {n}: {dest.name} ({size / 1e6:.1f} MB)")
            try:
                download(url, dest, sha)
                print(f"OK    {n}: {dest}")
            except (HashMismatch, OSError) as e:
                print(f"FAIL  {n}: {e}", file=sys.stderr)
                bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

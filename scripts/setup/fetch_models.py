#!/usr/bin/env python3
"""fetch_models.py: download and sha256-verify every model, binary and font in docs/setup/models.lock.json.

Idempotent: a file whose size and sha256 already match is skipped. A mismatch is re-downloaded once,
then reported as FAIL (never used). Nothing is deleted outside the target file being replaced.

Usage:
  python3 scripts/setup/fetch_models.py --profile minimal|gpu|extras|all   (default minimal)
  python3 scripts/setup/fetch_models.py --only faster-whisper-medium,font-cairo
  python3 scripts/setup/fetch_models.py --list            # what would be fetched, with sizes
  python3 scripts/setup/fetch_models.py --verify-only     # check what is on disk, download nothing
  python3 scripts/setup/fetch_models.py --dry-run
Env: VP_MODELS_DIR VP_TOOLS_DIR VP_BIN_DIR VP_FONTS_DIR TORCH_HOME HF_HOME (see the lock _doc).
Hugging Face entries with hf_cache=true are ALSO placed in the HF cache (huggingface_hub.snapshot_download
at the pinned revision) when huggingface_hub is importable, so from_pretrained("<repo>") works offline.
"""
import argparse
import hashlib
import importlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

STAGING_FREE_FLOOR_BYTES = 536_870_912  # 512 MiB staging headroom floor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lock  # noqa: E402


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ok_on_disk(dest: Path, spec: dict) -> bool:
    if not dest.is_file():
        return False
    if spec.get("size") is not None and dest.stat().st_size != spec["size"]:
        return False
    return spec.get("sha256") is None or sha256(dest) == spec["sha256"]


def download(url: str, dest: Path, opener=None):
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "video-producer-setup/1"})
    with (opener or urllib.request.urlopen)(req) as r, open(part, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    os.replace(part, dest)


def unpack(archive: Path, target: Path):
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            z.extractall(target)
    elif archive.name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(archive) as t:
            t.extractall(target, filter="data") if sys.version_info >= (3, 12) else t.extractall(target)


def _existing_anchor(path: Path) -> Path:
    cur = path.resolve(strict=False)
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return cur


def check_free_disk(sel, disk_usage_fn=None, log=print) -> bool:
    """Verify available free disk space covers unmatched downloads, conversion output, and 512 MiB floor."""
    usage = disk_usage_fn or shutil.disk_usage
    plat = _lock.platform_tag()
    buckets: dict[int, list] = {}
    for _, e in sel:
        if e.get("kind") in ("bundled", "system-font") or e.get("unresolved"):
            continue
        target = _lock.expand(e["target_dir"])
        entry_unmatched = 0
        entry_conv = 0
        for spec in e.get("files", []):
            if spec.get("platforms") and plat not in spec["platforms"]:
                continue
            dest = target / spec["path"]
            if ok_on_disk(dest, spec):
                continue
            dl = int(spec.get("size") or 0)
            entry_unmatched += dl
            if spec.get("conversion_output_bytes") is not None:
                entry_conv += int(spec["conversion_output_bytes"])
            elif spec.get("convert_to_safetensors"):
                entry_conv += dl
        if entry_unmatched == 0 and entry_conv == 0:
            continue
        if e.get("conversion_output_bytes") is not None:
            entry_conv += int(e["conversion_output_bytes"])
        elif e.get("convert_to_safetensors") and entry_conv == 0:
            entry_conv += entry_unmatched
        anchor = _existing_anchor(target)
        dev = os.stat(anchor).st_dev
        if dev not in buckets:
            buckets[dev] = [anchor, 0, 0]
        buckets[dev][1] += entry_unmatched
        buckets[dev][2] += entry_conv
    for anchor, dl_bytes, conv_bytes in buckets.values():
        free_bytes = int(usage(anchor).free)
        required = dl_bytes + conv_bytes + STAGING_FREE_FLOOR_BYTES
        if free_bytes < required:
            log(
                f"FAIL disk-preflight: {anchor} has {free_bytes} bytes free, need >= {required} bytes "
                f"(unmatched_download_bytes={dl_bytes} + conversion_output_bytes={conv_bytes} "
                f"+ floor={STAGING_FREE_FLOOR_BYTES})"
            )
            return False
    return True


def convert_checkpoint_to_safetensors(
    src_path: Path | str,
    dst_path: Path | str,
    expected_tensors: dict[str, tuple[int, ...]],
    *,
    metadata: dict[str, str] | None = None,
    torch_mod=None,
    save_file_fn=None,
) -> Path:
    """Safely load a PyTorch checkpoint (weights_only=True), validate tensor names/shapes, and atomically write .safetensors."""
    if not isinstance(expected_tensors, dict) or not expected_tensors:
        raise ValueError("expected_tensors must be a non-empty mapping of tensor names to shapes")
    src = Path(src_path)
    dst = Path(dst_path)
    torch_lib = torch_mod if torch_mod is not None else importlib.import_module("torch")
    saver = save_file_fn if save_file_fn is not None else importlib.import_module("safetensors.torch").save_file
    state = torch_lib.load(str(src), map_location="cpu", weights_only=True)
    if not isinstance(state, dict):
        raise ValueError(f"checkpoint {src} did not load to a tensor mapping")
    got_keys = set(state.keys())
    want_keys = set(expected_tensors.keys())
    if got_keys != want_keys:
        missing = sorted(want_keys - got_keys)
        extra = sorted(got_keys - want_keys)
        raise ValueError(f"checkpoint tensor key mismatch for {src}: missing={missing} extra={extra}")
    out_tensors = {}
    for name, want_shape in expected_tensors.items():
        tensor = state[name]
        if not hasattr(tensor, "shape"):
            raise ValueError(f"checkpoint entry {name!r} has no shape attribute")
        got_shape = tuple(int(d) for d in tensor.shape)
        exp_shape = tuple(int(d) for d in want_shape)
        if got_shape != exp_shape:
            raise ValueError(f"checkpoint tensor shape mismatch for {name!r}: got {got_shape}, expected {exp_shape}")
        if hasattr(tensor, "is_contiguous") and not tensor.is_contiguous():
            tensor = tensor.contiguous()
        out_tensors[name] = tensor
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=str(dst.parent))
    tmp_path: Path | None = Path(tmp_name)
    try:
        os.close(fd)
        fd = -1
        if metadata is None:
            saver(out_tensors, str(tmp_path))
        else:
            saver(out_tensors, str(tmp_path), metadata=metadata)
        os.replace(tmp_path, dst)
        tmp_path = None
        return dst
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def fetch_entry(section, e, args, opener=None, log=print):
    if e.get("kind") in ("bundled", "system-font"):
        if e.get("kind") == "bundled":
            for spec in e["files"]:
                p = _lock.expand(e["target_dir"]) / spec["path"]
                good = ok_on_disk(p, spec)
                log(("PASS " if good else "FAIL ") + f"{e['id']}: bundled {p}")
                if not good:
                    return False
        else:
            log(f"SKIP {e['id']}: system package ({e.get('apt', '')}); bootstrap installs it")
        return True
    if e.get("unresolved"):
        log(f"TODO {e['id']}: {e['unresolved']}")
        return True
    target = _lock.expand(e["target_dir"])
    plat = _lock.platform_tag()
    good_all = True
    for spec in e["files"]:
        if spec.get("platforms") and plat not in spec["platforms"]:
            continue
        dest = target / spec["path"]
        if ok_on_disk(dest, spec):
            log(f"PASS {e['id']}: {dest} (already verified)")
            continue
        if args.verify_only or args.dry_run:
            log(("PLAN " if args.dry_run else "FAIL ") + f"{e['id']}: {spec['url']} -> {dest} ({spec.get('size', 0) / 1e6:.1f} MB)")
            good_all &= bool(args.dry_run)
            continue
        for attempt in (1, 2):
            try:
                download(spec["url"], dest, opener)
            except Exception as exc:  # network errors are reported, not raised
                log(f"FAIL {e['id']}: download error {exc}")
                break
            if ok_on_disk(dest, spec):
                log(f"PASS {e['id']}: {dest}")
                break
            log(f"FAIL {e['id']}: sha256/size mismatch on attempt {attempt}")
        else:
            pass
        if not ok_on_disk(dest, spec):
            good_all = False
            continue
        if spec.get("chmod") or e.get("chmod"):
            dest.chmod(int(spec.get("chmod") or e.get("chmod"), 8))
        if e.get("unzip"):
            unpack(dest, target)
    if good_all and e.get("kind") == "font" and not (args.dry_run or args.verify_only) and shutil.which("fc-cache"):
        subprocess.run(["fc-cache", "-f", str(target)], check=False, capture_output=True, timeout=30)
    if good_all and e.get("kind") == "hf" and e.get("hf_cache") and not (args.dry_run or args.verify_only) and not args.no_hf_cache:
        try:
            from huggingface_hub import snapshot_download  # type: ignore
            snapshot_download(e["repo"], revision=e["revision"], allow_patterns=[f["path"] for f in e["files"]])
            log(f"PASS {e['id']}: also in the HF cache @ {e['revision'][:8]}")
        except ImportError:
            log(f"INFO {e['id']}: huggingface_hub not importable; files are in {target} only")
        except Exception as exc:
            log(f"INFO {e['id']}: HF cache populate skipped ({exc}); files are in {target}")
    return good_all


def main(argv=None, opener=None, log=print, disk_usage_fn=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--profile", default="minimal", choices=["minimal", "gpu", "extras", "all"])
    ap.add_argument("--only", default="", help="comma-separated ids (overrides --profile)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify-only", action="store_true")
    ap.add_argument("--no-hf-cache", action="store_true")
    ap.add_argument("--lock", default=None)
    args = ap.parse_args(argv)
    lock = _lock.load(args.lock)
    only = {x for x in args.only.split(",") if x}
    sel = list(_lock.selected(lock, args.profile, only or None))
    if only - {e["id"] for _, e in sel}:
        log(f"FAIL unknown ids: {sorted(only - {e['id'] for _, e in sel})}")
        return 2
    if args.list:
        total = 0
        for section, e in sel:
            total += e.get("size", 0) or 0
            log(f"{section:8} {e['id']:32} {(e.get('size', 0) or 0) / 1e6:9.1f} MB  {e.get('licence', '')}")
        log(f"total {total / 1e9:.2f} GB")
        return 0
    if not (args.dry_run or args.verify_only) and not check_free_disk(sel, disk_usage_fn=disk_usage_fn, log=log):
        return 2
    bad = [e["id"] for section, e in sel if not fetch_entry(section, e, args, opener, log)]
    log(f"summary: {len(sel) - len(bad)}/{len(sel)} ok" + (f"; FAIL {bad}" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

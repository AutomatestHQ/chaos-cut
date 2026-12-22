#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Parity-gated FFmpeg/OpenCV alpha pass compositor (Issue #96).

Synthesizes the Remotion `pass: "alpha"` track in ~6-10s instead of ~4 min of headless Chrome,
ONLY when `Short.tsx` and `PresenterFrame.tsx` match canonical template SHA-256 digests (fail-closed
to Remotion `pass: "alpha"` on any customization).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
CANONICAL_SHORT_TSX = REPO_ROOT / "skills/remotion-vertical-short/templates/Short.tsx"
CANONICAL_PRESENTER_FRAME_TSX = REPO_ROOT / "skills/presenter-framing-vertical/templates/PresenterFrame.tsx"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _presenter_frame_preserves_canonical_geometry(pf_src: str) -> bool:
    import re
    norm = re.sub(r"\s+", " ", pf_src).strip()
    if any(tok in norm for tok in ("<Freeze", "freezeStill", "freezeAlpha", "freezeAtFrame")):
        return False
    required = (
        'objectFit: "cover"',
        'objectPosition: "50% 0%"',
        'transformOrigin: "50% 0%"',
        'extrapolateRight: "clamp"',
        "<OffthreadVideo",
    )
    return all(frag in norm for frag in required)


def _short_preserves_canonical_alpha_geometry(short_src: str) -> bool:
    import re
    norm = re.sub(r"\s+", " ", short_src).strip()
    if "<Freeze" in norm:
        return False
    required_fragments = (
        'import { PresenterFrame } from "./PresenterFrame"',
        'if (rawShot.freezeStill != null || rawShot.freezeAlpha != null || rawShot.freezeAtFrame !== undefined) { throw new Error(',
        'const presenter = take ? <PresenterFrame src={take} trimBefore={s.trimBefore === false ? 0 : st} zoom={s.zoom}',
        'style={s.layout === "split" ? { top: SPLIT.top, height: SPLIT.bottom - SPLIT.top, bottom: "auto" } : undefined}',
        'if (s.layout === "presenter") return presenter;',
        '<Sequence from={presenterStartFrame(SB)}',
        '<ShotView s={s} alpha={alpha} />',
    )
    if not all(frag in norm for frag in required_fragments):
        return False
    for m_root in re.finditer(r"<AbsoluteFill\b[^>]*style=\{\{([^}]*)\}\}[^>]*>", norm):
        if "transform" in m_root.group(1):
            return False
    for pat in (
        r"<ShotView\b[^>]*>",
        r"<Sequence\b[^>]*from=\{presenterStartFrame\(SB\)\}[^>]*>",
    ):
        for m_wrap in re.finditer(pat, norm):
            if "transform" in m_wrap.group(0):
                return False
    return True


def verify_alpha_templates(
    remotion_dir: Path,
    *,
    canonical_short: Path = CANONICAL_SHORT_TSX,
    canonical_presenter_frame: Path = CANONICAL_PRESENTER_FRAME_TSX,
    extra_allowed_hashes: dict[str, set[str]] | None = None,
) -> tuple[bool, str]:
    """Fail-closed SHA-256 + structural alpha-geometry check on remotion/src/{Short,PresenterFrame}.tsx."""
    rdir = Path(remotion_dir)
    checks = [
        ("PresenterFrame.tsx", rdir / "src/PresenterFrame.tsx", canonical_presenter_frame),
        ("Short.tsx", rdir / "src/Short.tsx", canonical_short),
    ]
    structural_used = False
    for name, actual, canon in checks:
        if not actual.is_file():
            return False, f"missing {actual}"
        if not canon.is_file():
            return False, f"missing canonical template {canon}"
        h_act = _sha256_file(actual)
        h_can = _sha256_file(canon)
        allowed = {h_can}
        if extra_allowed_hashes and name in extra_allowed_hashes:
            allowed |= set(extra_allowed_hashes[name])
        if h_act not in allowed:
            src_txt = actual.read_text(encoding="utf-8", errors="replace")
            if name == "PresenterFrame.tsx" and _presenter_frame_preserves_canonical_geometry(src_txt):
                structural_used = True
                continue
            if name == "Short.tsx" and _short_preserves_canonical_alpha_geometry(src_txt):
                structural_used = True
                continue
            return False, f"{name} hash {h_act[:12]} diverges from canonical {h_can[:12]}"
    if structural_used:
        return True, "structural PresenterFrame + Short.tsx presenter-alpha geometry verified"
    return True, "canonical templates verified"


def _interpolate_zoom(local_frame: int, zoom: list[float] | tuple[float, float], ramp_frames: int = 90) -> float:
    z0, z1 = float(zoom[0]), float(zoom[1])
    if ramp_frames <= 0:
        return z1
    t = max(0.0, min(1.0, float(local_frame) / float(ramp_frames)))
    return z0 + (z1 - z0) * t


def _transform_top_anchored_frame(
    src_gray: np.ndarray,
    out_w: int,
    out_h: int,
    zoom: float,
    panel_bottom: int | None = None,
    panel_top: int = 0,
) -> np.ndarray:
    """Exact subpixel top-anchored objectFit:cover (50% 0%) + transform:scale(zoom) origin (50% 0%)."""
    import cv2

    sh, sw = src_gray.shape[:2]
    p_top = max(0, int(panel_top))
    box_h = max(1, (int(panel_bottom) if panel_bottom is not None else out_h) - p_top)
    # CSS objectFit: cover fills (out_w, box_h) preserving source aspect ratio, anchored at 50% 0%
    scale_cover = max(out_w / float(sw), box_h / float(sh))
    cov_w = sw * scale_cover
    cov_h = sh * scale_cover
    # Top-center origin: x shifted by (out_w - cov_w) / 2, y anchored at 0
    dx_cover = (out_w - cov_w) * 0.5
    # Then CSS transform: scale(zoom) with transformOrigin: "50% 0%" around (out_w / 2, 0):
    # X_out = out_w/2 + zoom * (X_cov - out_w/2) = zoom*scale_cover*x_src + out_w/2 * (1 - zoom) + zoom*dx_cover
    # Wait: since dx_cover = (out_w - sw*scale_cover)/2, simplifying gives:
    # X_out = (zoom * scale_cover) * x_src + (out_w - sw * zoom * scale_cover) * 0.5
    # Y_out = (zoom * scale_cover) * y_src + 0
    eff_s = zoom * scale_cover
    tx = (out_w - sw * eff_s) * 0.5
    if abs(eff_s - 1.0) < 1e-6 and abs(tx) < 1e-6 and sw == out_w:
        if p_top == 0 and box_h == out_h and sh >= out_h:
            return np.ascontiguousarray(src_gray[:out_h, :out_w])
        canvas = np.zeros((out_h, out_w), dtype=np.uint8)
        h_copy = max(0, min(out_h - p_top, box_h, sh))
        if h_copy > 0:
            canvas[p_top:p_top + h_copy, :] = src_gray[:h_copy, :out_w]
        return canvas
    M = np.array([[eff_s, 0.0, tx], [0.0, eff_s, 0.0]], dtype=np.float64)
    panel = cv2.warpAffine(
        src_gray, M, (out_w, box_h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    if p_top == 0 and box_h == out_h:
        return panel
    canvas = np.zeros((out_h, out_w), dtype=np.uint8)
    h_copy = max(0, min(out_h - p_top, box_h))
    if h_copy > 0:
        canvas[p_top:p_top + h_copy, :] = panel[:h_copy, :]
    return canvas


def _read_video_gray_frames(path: Path) -> list[np.ndarray]:
    import cv2

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"cannot open alpha source {path}")
    frames: list[np.ndarray] = []
    try:
        while True:
            ok, fr = cap.read()
            if not ok:
                break
            if fr.ndim == 3:
                fr = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
            frames.append(fr)
    finally:
        cap.release()
    return frames


def synthesize_alpha_video(
    alpha_timeline: dict[str, Any],
    public_dir: Path,
    out_path: Path,
    *,
    crf: int = 16,
) -> dict[str, Any]:
    """Synthesize Remotion-equivalent `pass: "alpha"` video from `alpha_timeline` via OpenCV + FFmpeg."""
    import cv2

    W = int(alpha_timeline["W"])
    H = int(alpha_timeline["H"])
    fps = int(round(float(alpha_timeline["fps"])))
    total_frames = int(alpha_timeline["total_frames"])
    split_cfg = alpha_timeline.get("split_panel") or {}
    split_top = int(split_cfg.get("top") or 0)
    split_bottom = int(split_cfg.get("bottom") or H)
    shots = alpha_timeline.get("shots") or []

    class _AlphaVideoStream:
        """Streaming grayscale frame reader with O(1) RAM instead of caching full uncompressed clips."""

        def __init__(self, path: Path) -> None:
            self.path = path
            self._cap = cv2.VideoCapture(str(path))
            if not self._cap.isOpened():
                raise RuntimeError(f"cannot open alpha source {path}")
            self._next_idx = 0
            self._last_idx = -1
            self._last_frame: np.ndarray | None = None
            self._eof_idx: int | None = None

        def read_frame(self, idx: int) -> np.ndarray:
            target = max(0, int(idx))
            if target == self._last_idx and self._last_frame is not None:
                return self._last_frame
            if self._eof_idx is not None and target >= self._eof_idx and self._last_frame is not None:
                return self._last_frame
            if target != self._next_idx:
                if target > self._next_idx and (target - self._next_idx) <= 4:
                    while self._next_idx < target:
                        ok, fr = self._cap.read()
                        if not ok:
                            self._eof_idx = self._next_idx
                            if self._last_frame is not None:
                                return self._last_frame
                            raise RuntimeError(f"alpha source has no readable frames: {self.path}")
                        if fr.ndim == 3:
                            fr = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
                        self._last_idx = self._next_idx
                        self._last_frame = fr
                        self._next_idx += 1
                else:
                    self._cap.set(cv2.CAP_PROP_POS_FRAMES, target)
                    self._next_idx = target
            ok, fr = self._cap.read()
            if not ok:
                self._eof_idx = self._next_idx
                if self._last_frame is not None:
                    return self._last_frame
                raise RuntimeError(f"alpha source has no readable frames: {self.path}")
            if fr.ndim == 3:
                fr = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
            self._last_idx = self._next_idx
            self._last_frame = fr
            self._next_idx += 1
            return fr

        def close(self) -> None:
            self._cap.release()

    src_streams: dict[str, _AlphaVideoStream] = {}
    still_cache: dict[str, np.ndarray] = {}

    def get_src_stream(rel: str) -> _AlphaVideoStream:
        if rel not in src_streams:
            p = (public_dir / rel).resolve()
            if not p.is_file():
                raise FileNotFoundError(f"missing presenter alpha file: {p}")
            src_streams[rel] = _AlphaVideoStream(p)
        return src_streams[rel]

    def get_still(rel: str) -> np.ndarray:
        if rel not in still_cache:
            p = (public_dir / rel).resolve()
            if not p.is_file():
                raise FileNotFoundError(f"missing freezeAlpha still: {p}")
            im = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
            if im is None:
                raise RuntimeError(f"unreadable freezeAlpha still: {p}")
            still_cache[rel] = im
        return still_cache[rel]

    # Map global frame -> active shot (last matching sequence wins in Remotion)
    frame_shot: list[dict[str, Any] | None] = [None] * total_frames
    for s in shots:
        g0 = max(0, int(s["global_from_frame"]))
        g1 = min(total_frames, int(s["global_to_frame"]))
        for gf in range(g0, g1):
            frame_shot[gf] = s

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.suffix.lower() == ".mov":
        vcodec = ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuv444p10le"]
    elif out_path.suffix.lower() == ".mkv":
        vcodec = ["-c:v", "ffv1", "-pix_fmt", "gray"]
    else:
        import shutil
        if str(REPO_ROOT / "shared/scripts") not in sys.path:
            sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
        import house_standards as _hs
        nv_codec = str(_hs.get("encode.draft.codec"))
        nv_preset = str(_hs.get("encode.draft.preset"))
        has_nvenc = (
            bool(shutil.which("nvidia-smi"))
            and subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=30).returncode == 0
            and nv_codec in subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30).stdout
        )
        if has_nvenc:
            vcodec = ["-c:v", nv_codec, "-preset", nv_preset, "-rc", "vbr", "-cq", str(crf), "-b:v", "0", "-pix_fmt", "yuv420p"]
        else:
            vcodec = ["-c:v", "libx264", "-preset", "fast", "-crf", str(crf), "-pix_fmt", "yuv420p"]

    import shutil as _shutil
    cmd = [
        *(["nice", "-n", "10"] if _shutil.which("nice") else []),
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "1",
        "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
        "-threads", "6", *vcodec, "-an", str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    black = np.zeros((H, W), dtype=np.uint8).tobytes()
    assert proc.stdin is not None
    try:
        for gf in range(total_frames):
            s = frame_shot[gf]
            if s is None:
                proc.stdin.write(black)
                continue
            local_f = gf - int(s["global_from_frame"])
            if s.get("freeze_at_frame") is not None or s.get("freeze_alpha"):
                raise ValueError("presenter freeze is forbidden in alpha_timeline (zero-freeze rule)")
            stream = get_src_stream(str(s["alpha"]))
            idx = max(0, int(s.get("trim_before_frame", 0)) + local_f)
            src_fr = stream.read_frame(idx)
            z = _interpolate_zoom(local_f, s.get("zoom") or [1.0, 1.0], int(s.get("zoom_ramp_frames") or 90))
            panel_t = split_top if s.get("layout") == "split" else 0
            panel_b = split_bottom if s.get("layout") == "split" else None
            out_fr = _transform_top_anchored_frame(src_fr, W, H, z, panel_bottom=panel_b, panel_top=panel_t)
            proc.stdin.write(out_fr.tobytes())
    finally:
        for st in src_streams.values():
            st.close()
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        if proc.stderr:
            proc.stderr.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg alpha encode failed ({rc}): {err[:300]}")

    return {"ok": True, "frames": total_frames, "out": str(out_path)}


def compute_mask_iou(a: np.ndarray, b: np.ndarray, thr: int = 128) -> float:
    ma = a >= thr
    mb = b >= thr
    inter = int(np.logical_and(ma, mb).sum())
    union = int(np.logical_or(ma, mb).sum())
    if union == 0:
        return 1.0 if inter == 0 else 0.0
    return float(inter) / float(union)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Parity-gated FFmpeg alpha compositor")
    sub = ap.add_subparsers(dest="cmd", required=True)
    vc = sub.add_parser("verify-templates")
    vc.add_argument("--remotion-dir", type=Path, required=True)

    sc = sub.add_parser("synth")
    sc.add_argument("--timeline", type=Path, required=True)
    sc.add_argument("--public-dir", type=Path, required=True)
    sc.add_argument("--out", type=Path, required=True)
    sc.add_argument("--remotion-dir", type=Path)
    sc.add_argument("--skip-template-check", action="store_true")
    sc.add_argument("--crf", type=int, default=16)
    a = ap.parse_args(argv)

    if a.cmd == "verify-templates":
        ok, reason = verify_alpha_templates(a.remotion_dir)
        print(json.dumps({"ok": ok, "reason": reason}))
        return 0 if ok else 1

    if not a.skip_template_check:
        if not a.remotion_dir:
            print(json.dumps({"ok": False, "reason": "--remotion-dir required unless --skip-template-check"}), file=sys.stderr)
            return 2
        ok, reason = verify_alpha_templates(a.remotion_dir)
        if not ok:
            print(json.dumps({"ok": False, "fallback": "remotion", "reason": reason}))
            return 3

    tl = json.loads(a.timeline.read_text(encoding="utf-8"))
    rep = synthesize_alpha_video(tl, a.public_dir, a.out, crf=a.crf)
    print(json.dumps(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# SPDX-License-Identifier: Apache-2.0
"""Exact rational timeline, shutter kernel, render budget guard, and EDL scanner."""
from __future__ import annotations

from dataclasses import dataclass
import errno
from fractions import Fraction
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import stat
import subprocess
import sys
from typing import Dict, List, Mapping, Optional, Tuple

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[1] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import _cut3_hardening as _h  # noqa: E402
import house_standards as _hs  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()

NS_PER_SEC = 1_000_000_000
PCM_48KHZ_HZ: int = _HOUSE_LOUDNESS["audio_sample_rate_hz"]
TRUE_PEAK_192KHZ_HZ: int = _h.require_strict_int(
    _hs.get("loudness.limiter_oversample_hz"), "loudness.limiter_oversample_hz", min_value=PCM_48KHZ_HZ
)
MAX_BROLL_SPAN_NS: int = int(round(_h.require_finite_number(_hs.get("broll.max_clip_s"), "broll.max_clip_s", strict_gt=0.0) * NS_PER_SEC))
ROG_VRAM_CAP_MIB: int = _h.require_strict_int(_hs.vram_limits()["guard_mib"], "vram.guard_mib", min_value=1)
BJQ_TIMEOUT_S = 30.0
MAX_BJQ_BINARY_BYTES = 64 * 1024 * 1024


class BudgetTrapError(RuntimeError):
    pass


@dataclass(frozen=True)
class RationalFps:
    num: int
    den: int = 1

    def __post_init__(self) -> None:
        num = _h.require_strict_int(self.num, "num", min_value=1)
        den = _h.require_strict_int(self.den, "den", min_value=1)
        g = math.gcd(num, den)
        object.__setattr__(self, "num", num // g)
        object.__setattr__(self, "den", den // g)

    def frame_to_ns(self, idx: int) -> int:
        frame_idx = _h.require_strict_int(idx, "idx", min_value=0)
        return (frame_idx * NS_PER_SEC * self.den) // self.num

    def frame_to_seconds(self, idx: int) -> Fraction:
        frame_idx = _h.require_strict_int(idx, "idx", min_value=0)
        return Fraction(frame_idx * self.den, self.num)

    @classmethod
    def cinema_23976(cls) -> "RationalFps":
        return cls(24000, 1001)

    @classmethod
    def ntsc_2997(cls) -> "RationalFps":
        return cls(30000, 1001)

    @classmethod
    def cfr_30(cls) -> "RationalFps":
        return cls(30, 1)

    @classmethod
    def cfr_60(cls) -> "RationalFps":
        return cls(60, 1)


@dataclass(frozen=True)
class Timebase:
    num: int
    den: int

    def __post_init__(self) -> None:
        num = _h.require_strict_int(self.num, "num", min_value=1)
        den = _h.require_strict_int(self.den, "den", min_value=1)
        g = math.gcd(num, den)
        object.__setattr__(self, "num", num // g)
        object.__setattr__(self, "den", den // g)

    @classmethod
    def nanoseconds(cls) -> "Timebase":
        return cls(1, NS_PER_SEC)

    @classmethod
    def pcm_48khz(cls) -> "Timebase":
        return cls(1, PCM_48KHZ_HZ)

    @classmethod
    def true_peak_192khz(cls) -> "Timebase":
        return cls(1, TRUE_PEAK_192KHZ_HZ)

    def ns_to_pcm_samples(self, ns: int, rate_hz: Optional[int] = None) -> int:
        ns_val = _h.require_strict_int(ns, "ns", min_value=0)
        if rate_hz is not None:
            rate = _h.require_strict_int(rate_hz, "rate_hz", min_value=1)
            return (ns_val * rate) // NS_PER_SEC
        return (ns_val * self.den) // (NS_PER_SEC * self.num)


def conform_broll_span_ns(start_ns: int, end_ns: int, max_span_ns: int = MAX_BROLL_SPAN_NS) -> Tuple[int, int]:
    s_ns = _h.require_strict_int(start_ns, "start_ns", min_value=0)
    e_ns = _h.require_strict_int(end_ns, "end_ns", min_value=0)
    cap_ns = _h.require_strict_int(max_span_ns, "max_span_ns", min_value=1)
    if e_ns < s_ns:
        raise ValueError("invalid span")
    return s_ns, min(e_ns, s_ns + cap_ns)


def split_span_exact(start_s: Fraction, end_s: Fraction, split_s: Fraction) -> Tuple[Tuple[Fraction, Fraction], Tuple[Fraction, Fraction]]:
    """Split a rational clip span while conserving exact total duration."""
    if not (isinstance(start_s, Fraction) and isinstance(end_s, Fraction) and isinstance(split_s, Fraction)):
        raise ValueError("span bounds must be exact Fraction values")
    if start_s < 0 or end_s < start_s or not (start_s <= split_s <= end_s):
        raise ValueError("invalid rational split bounds")
    return (start_s, split_s), (split_s, end_s)


@dataclass(frozen=True)
class ShutterKernel:
    angle_deg: int

    def __post_init__(self) -> None:
        angle = _h.require_strict_int(self.angle_deg, "angle_deg", min_value=0, max_value=360)
        object.__setattr__(self, "angle_deg", angle)

    def weights(self, samples: int = 5) -> Tuple[float, ...]:
        count = _h.require_strict_int(samples, "samples", min_value=1, max_value=1024)
        if self.angle_deg == 0 or count == 1:
            return (1.0,)
        duty = self.angle_deg / 360.0
        half = (count - 1) / 2.0
        raw = [1.0 if duty >= 1.0 else max(0.0, 1.0 - (abs(i - half) / half) * (1.0 - duty)) for i in range(count)]
        tot = sum(raw)
        return tuple(round(w / tot, 8) for w in raw)


@dataclass
class RenderStageBudget:
    max_steps: int
    max_heap_allocs: int
    max_buffer_copies: int
    max_vram_mib: int = ROG_VRAM_CAP_MIB
    steps: int = 0
    heap_allocs: int = 0
    buffer_copies: int = 0
    peak_vram_mib: int = 0

    def __post_init__(self) -> None:
        self.max_steps = _h.require_strict_int(self.max_steps, "max_steps", min_value=0)
        self.max_heap_allocs = _h.require_strict_int(self.max_heap_allocs, "max_heap_allocs", min_value=0)
        self.max_buffer_copies = _h.require_strict_int(self.max_buffer_copies, "max_buffer_copies", min_value=0)
        self.max_vram_mib = _h.require_strict_int(self.max_vram_mib, "max_vram_mib", min_value=0)
        self.steps = _h.require_strict_int(self.steps, "steps", min_value=0)
        self.heap_allocs = _h.require_strict_int(self.heap_allocs, "heap_allocs", min_value=0)
        self.buffer_copies = _h.require_strict_int(self.buffer_copies, "buffer_copies", min_value=0)
        self.peak_vram_mib = _h.require_strict_int(self.peak_vram_mib, "peak_vram_mib", min_value=0)
        self._check(self.steps, self.heap_allocs, self.buffer_copies, self.peak_vram_mib)

    def _check(self, steps: int, allocs: int, copies: int, vram: int) -> None:
        if steps > self.max_steps:
            raise BudgetTrapError(f"steps {steps} > {self.max_steps}")
        if allocs > self.max_heap_allocs:
            raise BudgetTrapError(f"allocs {allocs} > {self.max_heap_allocs}")
        if copies > self.max_buffer_copies:
            raise BudgetTrapError(f"copies {copies} > {self.max_buffer_copies}")
        if vram > self.max_vram_mib:
            raise BudgetTrapError(f"vram {vram} > {self.max_vram_mib}")

    def record(self, steps: int = 0, heap_allocs: int = 0, buffer_copies: int = 0, vram_mib: int = 0) -> None:
        d_steps = _h.require_strict_int(steps, "steps", min_value=0)
        d_allocs = _h.require_strict_int(heap_allocs, "heap_allocs", min_value=0)
        d_copies = _h.require_strict_int(buffer_copies, "buffer_copies", min_value=0)
        v_mib = _h.require_strict_int(vram_mib, "vram_mib", min_value=0)
        next_steps = self.steps + d_steps
        next_allocs = self.heap_allocs + d_allocs
        next_copies = self.buffer_copies + d_copies
        next_vram = max(self.peak_vram_mib, v_mib)
        self._check(next_steps, next_allocs, next_copies, next_vram)
        self.steps = next_steps
        self.heap_allocs = next_allocs
        self.buffer_copies = next_copies
        self.peak_vram_mib = next_vram


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant rejected in EDL NDJSON: {token!r}")


def _parse_ndjson_objects(ndjson_text: str) -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    for idx, line in enumerate(ndjson_text.splitlines(), 1):
        if not line.strip():
            continue
        obj = json.loads(line, parse_constant=_reject_json_constant)
        if not isinstance(obj, dict):
            raise ValueError(f"EDL NDJSON line {idx} must be a JSON object")
        rows.append(obj)
    return rows


def scan_edl_ndjson_with_fallback(
    ndjson_text: str,
    env: Optional[Mapping[str, str]] = None,
    bin_path: Optional[str] = None,
    expected_sha256: Optional[str] = None,
) -> List[Dict[str, object]]:
    text = _h.require_str(ndjson_text, "ndjson_text", max_len=10_000_000)
    ae = env if env is not None else os.environ
    if ae.get("CHAOS_BLOOD_TOOLS") == "1" and bin_path is not None and expected_sha256 is not None:
        clean_bin = _h.require_str(bin_path, "bin_path", non_empty=True, max_len=4096)
        if _h.has_cf_or_ctrl_chars(clean_bin):
            raise ValueError("bin_path contains forbidden control or Cf characters")
        if not os.path.isabs(clean_bin):
            raise ValueError("bin_path must be an absolute path")
        exp = _h.require_str(expected_sha256, "expected_sha256", non_empty=True, max_len=128).strip().lower()
        if _h.SHA256_HEX_RE.fullmatch(exp) is None:
            raise ValueError("expected_sha256 must be 64 lowercase hex characters")

        open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(clean_bin, open_flags)
        except OSError as exc:
            if exc.errno == errno.ENOENT:
                return _parse_ndjson_objects(text)
            raise RuntimeError(f"bjq path open rejected: {exc}") from exc

        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise RuntimeError(f"bjq path must be a regular non-symlink file: {clean_bin!r}")
            if st.st_size > MAX_BJQ_BINARY_BYTES:
                raise RuntimeError(f"bjq binary exceeds max allowed size ({MAX_BJQ_BINARY_BYTES} B)")
            h = hashlib.sha256()
            total_read = 0
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                total_read += len(chunk)
                if total_read > MAX_BJQ_BINARY_BYTES:
                    raise RuntimeError(f"bjq binary exceeds max allowed size ({MAX_BJQ_BINARY_BYTES} B)")
                h.update(chunk)
            dig = h.hexdigest()
            if not hmac.compare_digest(dig, exp):
                raise RuntimeError(f"bjq SHA-256 mismatch: {dig} != {exp}")
            os.lseek(fd, 0, os.SEEK_SET)
            if os.path.isdir("/proc/self/fd"):
                exec_target = f"/proc/self/fd/{fd}"
                proc = subprocess.run(
                    [exec_target, "-c", "."],
                    input=text,
                    text=True,
                    capture_output=True,
                    check=True,
                    timeout=BJQ_TIMEOUT_S,
                    pass_fds=(fd,),
                )
            else:
                proc = subprocess.run(
                    [clean_bin, "-c", "."],
                    input=text,
                    text=True,
                    capture_output=True,
                    check=True,
                    timeout=BJQ_TIMEOUT_S,
                )
            return _parse_ndjson_objects(proc.stdout)
        finally:
            os.close(fd)
    return _parse_ndjson_objects(text)

# SPDX-License-Identifier: Apache-2.0
"""CPU look-dev shader, .cube 3D LUT parser, and Formula v9.3 audio verifier."""
from __future__ import annotations

from collections.abc import Mapping as AbcMapping, Sequence as AbcSequence
from dataclasses import dataclass
import math
from pathlib import Path
import sys
from typing import List, Mapping, Sequence, Tuple
import unicodedata

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[1] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import _cut3_hardening as _h  # noqa: E402
import house_standards as _hs  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()
ALIMITER_LIMIT: float = _HOUSE_LOUDNESS["alimiter_limit_linear_2dbtp"]
HOUSE_MASTER_LUFS: float = _HOUSE_LOUDNESS["integrated_lufs"]
HOUSE_MASTER_LUFS_TOL: float = _HOUSE_LOUDNESS["master_lufs_tol_strict"]
HOUSE_TRUE_PEAK_MAX_DBTP: float = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
HOUSE_ALIMITER_AUTO_LEVEL: bool = _HOUSE_LOUDNESS["alimiter_auto_level"]
HOUSE_BGM_BED_LUFS: float = _h.require_finite_number(_hs.get("bgm.under_voice_lufs"), "bgm.under_voice_lufs")
_FACE_Y_RANGE = _hs.get("cpu_failover_hd.face_y_mean_range")
FACE_Y_MIN: float = _h.require_finite_number(_FACE_Y_RANGE[0], "cpu_failover_hd.face_y_mean_range[0]")
FACE_Y_MAX: float = _h.require_finite_number(_FACE_Y_RANGE[1], "cpu_failover_hd.face_y_mean_range[1]")
RIM_YELLOW_MEAN_MAX: float = _h.require_finite_number(
    _hs.get("cpu_failover_hd.rim_yellow_mean_max"), "cpu_failover_hd.rim_yellow_mean_max", strict_gt=0.0
)
HOUSE_SHOW_SERIES_SUBTITLE: bool = _h.require_bool(
    _hs.get("end_card.show_series_subtitle"), "end_card.show_series_subtitle"
)
_RAW_BANNED_SUBTITLES: tuple[str, ...] = tuple(str(x) for x in _hs.get("end_card.banned_subtitles"))
BANNED_SUBTITLE: str = _RAW_BANNED_SUBTITLES[0]
MAX_CUBE_LUT_SIZE = 65
MAX_SUBTITLE_LEN = 65536


def _is_finite_num(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, int) and value.bit_length() > 512:
        return False
    return math.isfinite(float(value))


def _normalize_arabic_subtitle(text: str) -> str:
    cur = text
    for _ in range(8):
        nxt = unicodedata.normalize("NFKC", cur)
        nxt = _h.decode_escapes_fixed_point(nxt)
        nxt = unicodedata.normalize("NFKC", nxt)
        nxt = "".join(ch for ch in nxt if unicodedata.category(ch) not in ("Cf", "Cc", "Mn") and ch != "\u0640")
        if nxt == cur:
            break
        cur = nxt
    return " ".join(cur.split()).casefold()


_NORMALIZED_BANNED_SUBTITLES: tuple[str, ...] = tuple(_normalize_arabic_subtitle(s) for s in _RAW_BANNED_SUBTITLES)


@dataclass(frozen=True)
class CpuLookDevShader:
    wb_gain_r: float = 1.0
    wb_gain_g: float = 1.0
    wb_gain_b: float = 1.0
    vignette_strength: float = 0.12
    rim_despill: float = 0.85

    def __post_init__(self) -> None:
        _h.require_finite_number(self.wb_gain_r, "wb_gain_r", min_value=0.0, max_value=16.0)
        _h.require_finite_number(self.wb_gain_g, "wb_gain_g", min_value=0.0, max_value=16.0)
        _h.require_finite_number(self.wb_gain_b, "wb_gain_b", min_value=0.0, max_value=16.0)
        _h.require_finite_number(self.vignette_strength, "vignette_strength", min_value=0.0, max_value=1.0)
        _h.require_finite_number(self.rim_despill, "rim_despill", min_value=0.0, max_value=1.0)

    def eval_pixel(self, r: float, g: float, b: float, u: float, v: float) -> Tuple[float, float, float]:
        rf = _h.require_finite_number(r, "r")
        gf = _h.require_finite_number(g, "g")
        bf = _h.require_finite_number(b, "b")
        uf = _h.require_finite_number(u, "u")
        vf = _h.require_finite_number(v, "v")
        rr, gg, bb = rf * self.wb_gain_r, gf * self.wb_gain_g, bf * self.wb_gain_b
        edge = min(1.0, math.hypot(uf - 0.5, vf - 0.5) * 2.0)
        y = max(0.0, 0.5 * (rr + gg) - bb) * edge * self.rim_despill
        vig = max(0.0, 1.0 - self.vignette_strength * edge * edge)
        return (
            round(min(255.0, max(0.0, rr - y) * vig), 4),
            round(min(255.0, max(0.0, gg - y) * vig), 4),
            round(min(255.0, max(0.0, bb * vig)), 4),
        )

    def check_golden_pixels(self, rim_pixels: Sequence[Tuple[float, float, float]], wb_anchor_luma: float) -> List[str]:
        errs: List[str] = []
        luma = _h.require_finite_number(wb_anchor_luma, "wb_anchor_luma")
        if not (FACE_Y_MIN <= luma <= FACE_Y_MAX):
            errs.append(f"wb_anchor_luma {luma} outside [{FACE_Y_MIN}, {FACE_Y_MAX}]")
        if rim_pixels:
            yv = [max(0.0, 0.5 * (o[0] + o[1]) - o[2]) for o in (self.eval_pixel(r, g, b, 0.99, 0.5) for r, g, b in rim_pixels)]
            mean_y = sum(yv) / len(yv)
            if mean_y > RIM_YELLOW_MEAN_MAX:
                errs.append(f"rim_yellow_mean {mean_y:.3f} > {RIM_YELLOW_MEAN_MAX}")
        return errs

    def to_wgsl(self) -> str:
        return (
            "struct Params{wb:vec3<f32>,vig:f32,despill:f32};\n"
            "@fragment fn fs_main(@location(0) uv:vec2<f32>,c0:vec3<f32>,p:Params)->@location(0) vec4<f32>{"
            "var c=c0*p.wb;let e=clamp(length(uv-vec2<f32>(0.5))*2.0,0.0,1.0);"
            "let y=max(0.0,0.5*(c.r+c.g)-c.b)*e*p.despill;"
            "c.r=max(0.0,c.r-y);c.g=max(0.0,c.g-y);return vec4<f32>(c*(1.0-p.vig*e*e),1.0);}\n"
        )


@dataclass(frozen=True)
class CubeLut3D:
    size: int
    domain_min: Tuple[float, float, float]
    domain_max: Tuple[float, float, float]
    table: Tuple[Tuple[float, float, float], ...]

    def __post_init__(self) -> None:
        sz = _h.require_strict_int(self.size, "size", min_value=2, max_value=MAX_CUBE_LUT_SIZE)
        if len(self.domain_min) != 3 or len(self.domain_max) != 3:
            raise ValueError("domain_min and domain_max must be 3-tuples")
        dmin = tuple(_h.require_finite_number(x, f"domain_min[{i}]") for i, x in enumerate(self.domain_min))
        dmax = tuple(_h.require_finite_number(x, f"domain_max[{i}]") for i, x in enumerate(self.domain_max))
        if any(dmax[i] <= dmin[i] or not math.isfinite(dmax[i] - dmin[i]) for i in range(3)):
            raise ValueError("Invalid domain bounds")
        if len(self.table) != sz**3:
            raise ValueError(f"Bad LUT size={sz} n={len(self.table)}")
        for idx, entry in enumerate(self.table):
            if len(entry) != 3 or not all(_is_finite_num(c) for c in entry):
                raise ValueError(f"Non-finite or malformed LUT entry at {idx}")

    def _at(self, ri: int, gi: int, bi: int) -> Tuple[float, float, float]:
        return self.table[ri + gi * self.size + bi * self.size * self.size]

    def sample(self, r: float, g: float, b: float) -> Tuple[float, float, float]:
        rf = _h.require_finite_number(r, "r")
        gf = _h.require_finite_number(g, "g")
        bf = _h.require_finite_number(b, "b")

        def _norm(v: float, idx: int) -> float:
            lo, hi = self.domain_min[idx], self.domain_max[idx]
            if v <= lo:
                return 0.0
            if v >= hi:
                return float(self.size - 1)
            return ((v - lo) / (hi - lo)) * (self.size - 1)

        fr, fg, fb = _norm(rf, 0), _norm(gf, 1), _norm(bf, 2)
        r0, g0, b0 = int(fr), int(fg), int(fb)
        r1, g1, b1 = min(self.size - 1, r0 + 1), min(self.size - 1, g0 + 1), min(self.size - 1, b0 + 1)
        dr, dg, db = fr - r0, fg - g0, fb - b0

        def _lerp(a: Tuple[float, float, float], b_: Tuple[float, float, float], t: float) -> Tuple[float, float, float]:
            return (a[0] + (b_[0] - a[0]) * t, a[1] + (b_[1] - a[1]) * t, a[2] + (b_[2] - a[2]) * t)

        c0 = _lerp(_lerp(self._at(r0, g0, b0), self._at(r1, g0, b0), dr), _lerp(self._at(r0, g1, b0), self._at(r1, g1, b0), dr), dg)
        c1 = _lerp(_lerp(self._at(r0, g0, b1), self._at(r1, g0, b1), dr), _lerp(self._at(r0, g1, b1), self._at(r1, g1, b1), dr), dg)
        return _lerp(c0, c1, db)


def parse_and_eval_cube_lut(
    cube_text: str,
    check_rgb: Tuple[float, float, float] = (0.5, 0.5, 0.5),
) -> Tuple[CubeLut3D, Tuple[float, float, float]]:
    text = _h.require_str(cube_text, "cube_text", max_len=20_000_000)
    if isinstance(check_rgb, (str, bytes, bytearray)) or not isinstance(check_rgb, AbcSequence) or len(check_rgb) != 3:
        raise ValueError("check_rgb must be a 3-tuple of finite floats")
    chk = (
        _h.require_finite_number(check_rgb[0], "check_rgb[0]"),
        _h.require_finite_number(check_rgb[1], "check_rgb[1]"),
        _h.require_finite_number(check_rgb[2], "check_rgb[2]"),
    )
    size = 0
    seen_size = False
    seen_dmin = False
    seen_dmax = False
    dmin: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    dmax: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    entries: List[Tuple[float, float, float]] = []
    max_entries_cap = MAX_CUBE_LUT_SIZE**3

    for raw in text.splitlines():
        s = raw.strip()
        if not s or s[0] == "#":
            continue
        p = s.split()
        if p[0] == "TITLE":
            if entries:
                raise ValueError("TITLE header cannot appear after LUT entries")
            continue
        if p[0] == "LUT_3D_SIZE":
            if entries or len(p) != 2 or seen_size:
                raise ValueError(f"Invalid LUT_3D_SIZE directive: {s!r}")
            size = int(p[1])
            seen_size = True
            if not (2 <= size <= MAX_CUBE_LUT_SIZE):
                raise ValueError(f"LUT_3D_SIZE out of bounds [2, {MAX_CUBE_LUT_SIZE}]: {size}")
            max_entries_cap = size**3
        elif p[0] == "DOMAIN_MIN":
            if entries or len(p) != 4 or seen_dmin:
                raise ValueError(f"Invalid DOMAIN_MIN directive: {s!r}")
            dmin = (float(p[1]), float(p[2]), float(p[3]))
            if not all(math.isfinite(x) for x in dmin):
                raise ValueError(f"Non-finite DOMAIN_MIN: {dmin}")
            seen_dmin = True
        elif p[0] == "DOMAIN_MAX":
            if entries or len(p) != 4 or seen_dmax:
                raise ValueError(f"Invalid DOMAIN_MAX directive: {s!r}")
            dmax = (float(p[1]), float(p[2]), float(p[3]))
            if not all(math.isfinite(x) for x in dmax):
                raise ValueError(f"Non-finite DOMAIN_MAX: {dmax}")
            seen_dmax = True
        elif len(p) == 3:
            if len(entries) >= max_entries_cap:
                raise ValueError(f"LUT entry count exceeds capacity ({max_entries_cap})")
            rgb = (float(p[0]), float(p[1]), float(p[2]))
            if not all(math.isfinite(x) for x in rgb):
                raise ValueError(f"Non-finite LUT: {rgb}")
            entries.append(rgb)
        else:
            raise ValueError(f"Unsupported or malformed .cube line: {s!r}")

    if not seen_size or len(entries) != size**3:
        raise ValueError(f"Bad LUT size={size} n={len(entries)}")
    if any(dmax[i] <= dmin[i] for i in range(3)):
        raise ValueError("Invalid domain bounds")
    lut = CubeLut3D(size, dmin, dmax, tuple(entries))
    return lut, lut.sample(*chk)


def verify_formula_v93_master_envelope(spec: Mapping[str, object]) -> List[str]:
    errs: List[str] = []
    bgm = spec.get("bgm_bed_lufs")
    if not _is_finite_num(bgm) or abs(float(bgm) - HOUSE_BGM_BED_LUFS) > 0.5:
        errs.append("bgm_bed_lufs")
    master = spec.get("master_lufs")
    if not _is_finite_num(master) or abs(float(master) - HOUSE_MASTER_LUFS) > HOUSE_MASTER_LUFS_TOL:
        errs.append("master_lufs")
    tp = spec.get("true_peak_dbtp")
    if not _is_finite_num(tp) or float(tp) > HOUSE_TRUE_PEAK_MAX_DBTP:
        errs.append("true_peak_dbtp")
    alim = spec.get("alimiter_limit")
    if not _is_finite_num(alim) or abs(float(alim) - ALIMITER_LIMIT) > 1e-6:
        errs.append("alimiter_limit")
    auto_lvl = spec.get("alimiter_auto_level")
    if not isinstance(auto_lvl, bool) or auto_lvl is not HOUSE_ALIMITER_AUTO_LEVEL:
        errs.append("alimiter_auto_level")
    raw_ec = spec.get("end_card")
    if raw_ec is None:
        ec: Mapping[str, object] = {}
    elif isinstance(raw_ec, AbcMapping):
        ec = raw_ec
    else:
        errs.append("end_card")
        return errs
    show_sub = ec.get("show_series_subtitle", False)
    if not isinstance(show_sub, bool) or show_sub is not HOUSE_SHOW_SERIES_SUBTITLE:
        errs.append("show_series_subtitle")
    raw_sub = ec.get("subtitle_text", "")
    if not isinstance(raw_sub, str) or len(raw_sub) > MAX_SUBTITLE_LEN:
        errs.append("banned_subtitle")
    else:
        norm_sub = _normalize_arabic_subtitle(raw_sub)
        if any(banned in norm_sub for banned in _NORMALIZED_BANNED_SUBTITLES):
            errs.append("banned_subtitle")
    return errs

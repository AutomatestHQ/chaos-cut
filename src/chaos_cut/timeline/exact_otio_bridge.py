"""Exact integer rational timeline math and fail-closed .otio interchange."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable

PCM_HZ = 48_000
FLICKS_PER_SECOND = 705_600_000


class MissingReferenceError(ValueError):
    """Raised when a clip has no linked media at the render gate."""


@dataclass(frozen=True)
class ExactTime:
    ticks: int
    rate_num: int
    rate_den: int = 1

    def __post_init__(self) -> None:
        if self.rate_num <= 0 or self.rate_den <= 0:
            raise ValueError("rate must be positive")

    def fraction(self) -> Fraction:
        return Fraction(self.ticks * self.rate_den, self.rate_num)

    def to_ticks(self, rate_num: int, rate_den: int = 1) -> int:
        value = self.fraction() * Fraction(rate_num, rate_den)
        if value.denominator != 1:
            raise ValueError("time is not an integer tick at the requested rate")
        return int(value)

    def pcm_samples(self, sample_rate: int = PCM_HZ) -> int:
        return self.to_ticks(sample_rate, 1)

    def __add__(self, other: "ExactTime") -> "ExactTime":
        rate = self.rate_num * other.rate_den
        left = self.ticks * other.rate_den * other.rate_num
        # Keep a common integer rate: LCM via rates.
        a = Fraction(self.rate_num, self.rate_den)
        b = Fraction(other.rate_num, other.rate_den)
        common = a * b / _gcd_frac(a, b)
        ticks = self.to_ticks(common.numerator, common.denominator) + other.to_ticks(
            common.numerator, common.denominator
        )
        return ExactTime(ticks, common.numerator, common.denominator)


def _gcd_frac(a: Fraction, b: Fraction) -> Fraction:
    # gcd of two rates a=n1/d1, b=n2/d2 is gcd(n1,n2)/lcm(d1,d2) after scaling; use Fraction arithmetic.
    return Fraction(_gcd(a.numerator * b.denominator, b.numerator * a.denominator), a.denominator * b.denominator)


def _gcd(a: int, b: int) -> int:
    while b:
        a, b = b, a % b
    return abs(a)


def frames_to_time(frames: int, fps_num: int, fps_den: int = 1) -> ExactTime:
    return ExactTime(frames, fps_num, fps_den)


def concat_cuts(durations: Iterable[ExactTime]) -> ExactTime:
    total = ExactTime(0, PCM_HZ, 1)
    for item in durations:
        total = total + item
    return total


def roundtrip_pcm_samples(cuts: list[tuple[int, int, int]], sample_rate: int = PCM_HZ) -> int:
    """cuts: (frames, fps_num, fps_den). Return total PCM samples with 0 drift."""
    total = 0
    for frames, fps_num, fps_den in cuts:
        t = frames_to_time(frames, fps_num, fps_den)
        total += t.pcm_samples(sample_rate)
    return total


def export_otio(clips: list[dict]) -> dict:
    children = []
    for clip in clips:
        ref = clip.get("media_reference")
        if not ref or ref.get("OTIO_SCHEMA") == "MissingReference.1" or not ref.get("target_url"):
            raise MissingReferenceError(f"clip {clip.get('name')!r} has MissingReference")
        start: ExactTime = clip["start"]
        duration: ExactTime = clip["duration"]
        children.append(
            {
                "OTIO_SCHEMA": "Clip.2",
                "name": clip["name"],
                "media_reference": {
                    "OTIO_SCHEMA": "ExternalReference.1",
                    "target_url": ref["target_url"],
                },
                "source_range": {
                    "OTIO_SCHEMA": "TimeRange.1",
                    "start_time": {
                        "OTIO_SCHEMA": "RationalTime.1",
                        "value": start.ticks,
                        "rate": float(Fraction(start.rate_num, start.rate_den)),
                    },
                    "duration": {
                        "OTIO_SCHEMA": "RationalTime.1",
                        "value": duration.ticks,
                        "rate": float(Fraction(duration.rate_num, duration.rate_den)),
                    },
                },
                "metadata": {
                    "chaoscut": {
                        "start_ticks": start.ticks,
                        "start_rate_num": start.rate_num,
                        "start_rate_den": start.rate_den,
                        "duration_ticks": duration.ticks,
                        "duration_rate_num": duration.rate_num,
                        "duration_rate_den": duration.rate_den,
                    }
                },
            }
        )
    return {
        "OTIO_SCHEMA": "Timeline.1",
        "name": "chaoscut-exact",
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "children": [{"OTIO_SCHEMA": "Track.1", "kind": "Video", "children": children}],
        },
    }

#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Pre-eviction capability and knob validation gate for TTS engine switching.

Validates requested engine knobs against a declared capability map BEFORE any resident model
is evicted. Invalid engines, unsupported knobs, disabled knobs, or out-of-contract values
raise KnobValidationError (ValueError subclass with http_status = 400).
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from typing import Any, TypeVar

T = TypeVar("T")


class KnobValidationError(ValueError):
    """Raised when an engine id or requested knob fails capability validation (HTTP 400)."""

    http_status: int = 400

    def __init__(
        self,
        message: str,
        *,
        engine_id: str,
        unsupported_knobs: Iterable[str] = (),
        invalid_values: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = 400
        self.engine_id = engine_id
        self.unsupported_knobs = tuple(sorted(unsupported_knobs))
        self.invalid_values = dict(invalid_values or {})


def _normalize_engine_rules(engine_id: str, raw_spec: Any) -> dict[str, Any]:
    """Convert a capability_map entry into {knob_name: rule_dict_or_bool}."""
    if isinstance(raw_spec, Mapping):
        if "knobs" in raw_spec:
            inner = raw_spec["knobs"]
        elif "supported_knobs" in raw_spec:
            inner = raw_spec["supported_knobs"]
        else:
            return dict(raw_spec)
        return _normalize_engine_rules(engine_id, inner)
    if isinstance(raw_spec, (set, frozenset, list, tuple)):
        rules: dict[str, Any] = {}
        for item in raw_spec:
            if not isinstance(item, str) or not item:
                raise KnobValidationError(
                    f"invalid capability entry for engine {engine_id!r}",
                    engine_id=engine_id,
                )
            rules[item] = True
        return rules
    raise KnobValidationError(
        f"invalid capability spec for engine {engine_id!r}",
        engine_id=engine_id,
    )


def _check_value(name: str, value: Any, rule: Any) -> str | None:
    """Return an error string if value violates rule, else None."""
    if rule is None or rule is True:
        return None
    if not isinstance(rule, Mapping):
        return f"invalid rule definition for knob {name!r}"

    expected = rule.get("type")
    if expected == "bool":
        if not isinstance(value, bool):
            return "expected bool"
    elif expected == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            return "expected int"
    elif expected == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            return "expected finite float"
    elif expected == "str":
        if not isinstance(value, str):
            return "expected str"
    elif expected is not None:
        return f"unsupported type rule {expected!r}"

    if "choices" in rule and value not in rule["choices"]:
        return f"value {value!r} not in allowed choices {list(rule['choices'])!r}"

    if "min" in rule or "max" in rule:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            return "expected finite number for range check"
        num = float(value)
        if "min" in rule and num < float(rule["min"]):
            return f"value {value!r} below minimum {rule['min']!r}"
        if "max" in rule and num > float(rule["max"]):
            return f"value {value!r} above maximum {rule['max']!r}"

    return None


def validate_engine_knobs(
    engine_id: str,
    requested_knobs: Mapping[str, Any],
    capability_map: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate requested_knobs for engine_id against capability_map; raise HTTP 400 error on mismatch."""
    if not isinstance(engine_id, str) or not engine_id:
        raise KnobValidationError("engine_id must be a non-empty string", engine_id=str(engine_id))
    if not isinstance(requested_knobs, Mapping):
        raise KnobValidationError(
            f"requested_knobs for engine {engine_id!r} must be a mapping",
            engine_id=engine_id,
        )
    if not isinstance(capability_map, Mapping) or engine_id not in capability_map:
        raise KnobValidationError(
            f"unknown engine_id: {engine_id!r}",
            engine_id=engine_id,
        )

    rules = _normalize_engine_rules(engine_id, capability_map[engine_id])
    unsupported: list[str] = []
    invalid_values: dict[str, str] = {}

    for knob, value in requested_knobs.items():
        if not isinstance(knob, str) or knob not in rules or rules[knob] is False:
            unsupported.append(str(knob))
            continue
        err = _check_value(knob, value, rules[knob])
        if err is not None:
            invalid_values[knob] = err

    if unsupported or invalid_values:
        parts = [f"invalid knobs for engine {engine_id!r}"]
        if unsupported:
            parts.append(f"unsupported={sorted(unsupported)}")
        if invalid_values:
            parts.append(f"invalid={dict(sorted(invalid_values.items()))}")
        raise KnobValidationError(
            "; ".join(parts),
            engine_id=engine_id,
            unsupported_knobs=unsupported,
            invalid_values=invalid_values,
        )

    return dict(requested_knobs)


def switch_engine_with_gate(
    engine_id: str,
    requested_knobs: Mapping[str, Any],
    capability_map: Mapping[str, Any],
    *,
    evict: Callable[[], Any] | None = None,
    load: Callable[[str, dict[str, Any]], T],
    model_id: str | None = None,
    pinned_revision: str | None = None,
) -> T:
    """Validate knobs and optional three-axis model allowlist first, then evict and load target engine."""
    validated = validate_engine_knobs(engine_id, requested_knobs, capability_map)
    if model_id is not None:
        import sys
        from pathlib import Path

        scripts_root = str(Path(__file__).resolve().parents[1])
        if scripts_root not in sys.path:
            sys.path.insert(0, scripts_root)
        import voice_weights_firewall  # noqa: E402

        voice_weights_firewall.validate_model_weights(model_id, pinned_revision=pinned_revision)
    if evict is not None:
        evict()
    return load(engine_id, validated)

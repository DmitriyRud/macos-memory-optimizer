"""Gauge/counter dynamics and window statistics (Memory-Metrics.md, invariant 7).

A rate is delta / dt for a positive dt between two points of the same boot. A shift of
kern.boottime by a few seconds is a clock correction, not a reboot (mmo.config). The
first point is the base. A falling counter breaks the
series; a falling swap.used (gauge) is fine. Points without boot_time cannot
be joined: continuity is never invented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mmo.config import DEFAULT_POLICY
from mmo.envelope import is_number, metric_value, parse_rfc3339

TREND_SIGNALS = {
    # name -> (layer, key, kind)
    "swap_used": ("4", "swap_used", "gauge"),
    "pageouts": ("4", "pageouts", "counter"),
    "swapouts": ("4", "swapouts", "counter"),
}


@dataclass
class Rates:
    intervals: list[float | None]
    rates: dict[str, list[float | None]]
    breaks: list[dict[str, Any]] = field(default_factory=list)
    unavailable: list[dict[str, Any]] = field(default_factory=list)
    deltas: dict[str, list[float | None]] = field(
        default_factory=lambda: {name: [] for name in TREND_SIGNALS})


def same_boot(b0: int, b1: int, tolerance_s: int = DEFAULT_POLICY.boot_time_tolerance_s) -> bool:
    return abs(b1 - b0) <= tolerance_s


def point_value(point: dict[str, Any], layer: str, key: str) -> Any:
    try:
        return metric_value(point["levels"][layer][key])
    except (KeyError, TypeError):
        return None


def signal_value(point: dict[str, Any], name: str) -> int | float | None:
    """A trend signal as a non-negative number; None for anything else, a boolean included."""
    layer, key, _ = TREND_SIGNALS[name]
    value = point_value(point, layer, key)
    return value if is_number(value) and value >= 0 else None


def _timestamp(point: dict[str, Any]) -> float | None:
    try:
        return parse_rfc3339(point["timestamp"])
    except (KeyError, TypeError, ValueError):
        return None


def compute_rates(points: list[dict[str, Any]],
                  boot_time_tolerance_s: int = DEFAULT_POLICY.boot_time_tolerance_s) -> Rates:
    result = Rates([], {name: [] for name in TREND_SIGNALS})
    for i in range(1, len(points)):
        prev, cur = points[i - 1], points[i]
        reason = None
        t0, t1 = _timestamp(prev), _timestamp(cur)
        b0, b1 = prev.get("boot_time"), cur.get("boot_time")
        # Round to ms: float subtraction near 1.8e9 would put exact 9.0/11.0 steps off the boundary.
        dt = None if t0 is None or t1 is None else round(t1 - t0, 3)
        if type(b0) is not int or type(b1) is not int:
            reason = "boot_time_unknown"
        elif not same_boot(b0, b1, boot_time_tolerance_s):
            reason = "reboot"
        elif dt is None:
            reason = "timestamp_unknown"
        elif dt <= 0:
            reason = "non_positive_dt"
        result.intervals.append(dt)
        if reason:
            result.breaks.append({"index": i, "reason": reason})
            for name in TREND_SIGNALS:
                result.rates[name].append(None)
                result.deltas[name].append(None)
            continue
        assert dt is not None
        for name, (_, _, kind) in TREND_SIGNALS.items():
            v0, v1 = signal_value(prev, name), signal_value(cur, name)
            if v0 is None or v1 is None:
                result.unavailable.append({"index": i, "signal": name})
                result.rates[name].append(None)
                result.deltas[name].append(None)
                continue
            delta = v1 - v0
            if kind == "counter" and delta < 0:
                result.breaks.append({"index": i, "reason": f"counter_reset:{name}"})
                result.rates[name].append(None)
                result.deltas[name].append(None)
                continue
            result.rates[name].append(round(delta / dt, 6))
            result.deltas[name].append(delta)
    return result


def quantile_r7(values: list[float], p: float) -> float:
    """Linear interpolation quantile (R-7, numpy 'linear'), fixed by review item L2."""
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    h = (len(ordered) - 1) * p
    lo = int(h)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (h - lo) * (ordered[hi] - ordered[lo])


SUMMARY_METRICS = (
    ("1", "free"),
    ("1", "speculative"),
    ("1", "active"),
    ("1", "inactive"),
    ("1", "wired"),
    ("1", "compressor_occupied"),
    ("1", "immediately_free"),
    ("3", "memorystatus_level"),
    ("4", "swap_used"),
)


def summarize(points: list[dict[str, Any]]) -> dict[str, Any]:
    """Median and quartiles (R-7) per gauge over the points that have a value."""
    summary: dict[str, Any] = {}
    for layer, key in SUMMARY_METRICS:
        values = [v for p in points if is_number(v := point_value(p, layer, key))]
        unit = None
        for p in points:
            try:
                unit = p["levels"][layer][key]["unit"]
                break
            except (KeyError, TypeError):
                continue
        if not values:
            summary[key] = {"n": 0, "unit": unit, "q1": None, "median": None, "q3": None,
                            "method": "R-7", "reason": "no measured values"}
            continue
        summary[key] = {
            "n": len(values),
            "unit": unit,
            "q1": round(quantile_r7(values, 0.25), 3),
            "median": round(quantile_r7(values, 0.5), 3),
            "q3": round(quantile_r7(values, 0.75), 3),
            "method": "R-7",
            "reason": None,
        }
    return summary

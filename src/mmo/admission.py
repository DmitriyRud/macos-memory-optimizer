"""LOCAL_AI admission over one window (Memory-Metrics.md, assumption M2).

Rules are applied top to bottom:
  reliable CRITICAL (4)           -> DENY / CRITICAL
  reliable WARN (2)               -> DEFER / WARN
  incomplete or invalid window    -> UNKNOWN / INVALID_WINDOW
  all NORMAL with any growth      -> DEFER / GROWTH
  all NORMAL without growth       -> ALLOW / STABLE
Growth means more than zero swap.used or Swapouts in any interval, or more Pageouts
than the configured threshold (mmo.config, default 0: any growth). Free + Inactive,
load average and percents do not vote. Nothing is started, stopped or unloaded.

A window is invalid when one of its points contradicts itself: a boolean or a negative number
in place of a signal, a pressure level that does not match the pressure state, or a page
balance called VALID in a snapshot marked as inconsistent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mmo.config import DEFAULT_POLICY, Policy
from mmo.envelope import EXIT_OK, EXIT_PARTIAL, is_number, issue
from mmo.metrics import OUT_OF_RANGE_REJECT_COUNT, PRESSURE_STATES
from mmo.series import TREND_SIGNALS, compute_rates, point_value, signal_value

WINDOW_POINTS = 61
STEP_TARGET_S = 10.0
STEP_MIN_S = 9.0
STEP_MAX_S = 11.0
RELIABLE_LEVELS = frozenset({1, 2, 4})


@dataclass
class AdmissionResult:
    decision: str
    reason: str
    pressure_levels: list[int | None]
    trends: dict[str, list[float | None]]
    problems: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, str]] = field(default_factory=list)
    policy: Policy = DEFAULT_POLICY

    @property
    def window_valid(self) -> bool:
        return not self.problems

    @property
    def exit_code(self) -> int:
        # H3: code 0 only on a complete valid window; otherwise 3, decision kept.
        return EXIT_OK if self.window_valid and self.decision != "UNKNOWN" else EXIT_PARTIAL

    def to_data(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "reason": self.reason,
            "window_valid": self.window_valid,
            "problems": self.problems,
            "pressure_levels": self.pressure_levels,
            "trends": self.trends,
            "policy": "M2 (calibrated with qwen3.5:4b only, 12 pairs on one machine; "
                      "not confirmed for other models)",
            "policy_config": self.policy.to_data(),
            "limitations": [
                "Admission describes conditions; it does not guarantee that a model fits.",
                "Required bytes for a model are UNKNOWN without model, context and "
                "parallelism data.",
                "System-wide pressure is not attributed to any single application.",
            ],
        }


def reliable_level(point: dict[str, Any]) -> int | None:
    """1, 2 or 4 as an integer: True == 1 in Python, but it is not a pressure level."""
    value = point_value(point, "3", "pressure_level")
    return value if type(value) is int and value in RELIABLE_LEVELS else None


def _reconciliation_conflict(point: dict[str, Any]) -> bool:
    """The page balance is called VALID against the residual or the range of the same point."""
    if point_value(point, "1", "reconciliation") != "VALID":
        return False
    residual, low, high = (point_value(point, "1", key)
                           for key in ("residual", "tolerance_min", "tolerance_max"))
    if type(residual) is not int:
        return True
    # Points written by 0.1.0 have no range; the build is judged separately (mmo.os_build).
    return is_number(low) and is_number(high) and not low <= residual <= high


def _contradictions(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Points that cannot be true as a whole. Each one closes the admission."""
    found: dict[str, list[int]] = {}
    for i, point in enumerate(points):
        level = point_value(point, "3", "pressure_level")
        broken = [name for name, (layer, key, _) in TREND_SIGNALS.items()
                  if point_value(point, layer, key) is not None
                  and signal_value(point, name) is None]
        if broken or isinstance(level, bool):
            found.setdefault("invalid_metric", []).append(i)
        if (known := reliable_level(point)) is not None \
                and point_value(point, "3", "pressure_state") != PRESSURE_STATES[known]:
            found.setdefault("pressure_conflict", []).append(i)
        # INCONSISTENT and UNKNOWN balances are reported as layer1_invalid by the caller.
        if point.get("inconsistent_snapshot") is not False \
                and point_value(point, "1", "reconciliation") in ("VALID", "OUT_OF_RANGE"):
            found.setdefault("inconsistent_snapshot", []).append(i)
        if _reconciliation_conflict(point):
            found.setdefault("reconciliation_conflict", []).append(i)
    return [{"code": code, "detail": f"indices {indices[:10]}"}
            for code, indices in found.items()]


def _has_growth(deltas: dict[str, list[float | None]], policy: Policy) -> bool:
    allowed = {"pageouts": policy.pageouts_max_growth_pages}
    return any(d is not None and d > allowed.get(name, 0)
               for name in TREND_SIGNALS for d in deltas[name])


def evaluate(points: list[dict[str, Any]], extra_problems: list[dict[str, Any]] | None = None,
             policy: Policy = DEFAULT_POLICY) -> AdmissionResult:
    levels = [reliable_level(p) for p in points]
    rates = compute_rates(points, policy.boot_time_tolerance_s)
    problems: list[dict[str, Any]] = list(extra_problems or [])
    warnings: list[dict[str, str]] = []

    if len(points) != WINDOW_POINTS:
        problems.append({"code": "incomplete_window",
                         "detail": f"{len(points)} points, {WINDOW_POINTS} required"})
    unknown_idx = [i for i, lv in enumerate(levels) if lv is None]
    if unknown_idx:
        problems.append({"code": "unknown_pressure", "detail": f"indices {unknown_idx[:10]}"})
    problems.extend(_contradictions(points))
    for brk in rates.breaks:
        problems.append({"code": "discontinuity", "detail": f"{brk['reason']} at {brk['index']}"})
    for i, dt in enumerate(rates.intervals, start=1):
        if dt is not None and dt > 0 and not (STEP_MIN_S <= dt <= STEP_MAX_S):
            problems.append({"code": "step_out_of_range", "detail": f"dt={dt} at {i}"})
    recons = [point_value(p, "1", "reconciliation") for p in points]
    hard_invalid = [i for i, r in enumerate(recons) if r not in ("VALID", "OUT_OF_RANGE")]
    out_of_range = [i for i, r in enumerate(recons) if r == "OUT_OF_RANGE"]
    if hard_invalid:
        problems.append({"code": "layer1_invalid", "detail": f"indices {hard_invalid[:10]}"})
    if len(out_of_range) >= OUT_OF_RANGE_REJECT_COUNT:
        problems.append({
            "code": "layer1_out_of_range",
            "detail": f"{len(out_of_range)} points out of range: indices {out_of_range[:10]}",
        })
    if out_of_range:
        warnings.append(issue(
            "layer1_residual_out_of_range",
            "levels.1.reconciliation",
            f"{len(out_of_range)} point(s) outside M1 residual range "
            f"(indices {out_of_range[:10]})",
        ))
    if rates.unavailable:
        signals = sorted({u["signal"] for u in rates.unavailable})
        problems.append({"code": "trend_unavailable", "detail": ", ".join(signals)})

    if any(lv == 4 for lv in levels):
        decision, reason = "DENY", "CRITICAL"
    elif any(lv == 2 for lv in levels):
        decision, reason = "DEFER", "WARN"
    elif problems:
        decision, reason = "UNKNOWN", "INVALID_WINDOW"
    elif _has_growth(rates.deltas, policy):
        decision, reason = "DEFER", "GROWTH"
    else:
        decision, reason = "ALLOW", "STABLE"
    if policy.relaxed:
        warnings.append(issue(
            "policy_relaxed", "policy_config.pageouts_max_growth_pages",
            f"Pageouts may grow by up to {policy.pageouts_max_growth_pages} pages per interval; "
            "the approved default is 0"))
    return AdmissionResult(decision, reason, levels, rates.rates, problems, warnings, policy)

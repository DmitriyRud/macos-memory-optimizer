"""One answer for one model: "можно", "нельзя" or "неизвестно", with a reason.

Joins the size check (mmo.llm_fit) with the M2 window (mmo.admission) for `mmo admit`.
Rules are applied top to bottom; a wrong ALLOW is worse than a wrong DEFER:

  larger than the GPU limit or usable memory   -> DENY / MODEL_TOO_LARGE
  window DENY                                  -> DENY / CRITICAL
  window DEFER                                 -> DEFER / WARN or GROWTH
  does not fit into memory available now       -> DEFER / NOT_ENOUGH_FREE_MEMORY
  window UNKNOWN                               -> UNKNOWN / INVALID_WINDOW
  model size, memory state or GPU limit unknown -> UNKNOWN / ..._UNKNOWN
  fits with less than the reserve              -> DEFER / MODEL_TIGHT
  weights calculated, not read from files      -> UNKNOWN / WEIGHTS_NOT_CONFIRMED
  overhead not measured for this request       -> UNKNOWN / ENGINE_OVERHEAD_UNCALIBRATED
  otherwise                                    -> ALLOW / FITS_AND_STABLE

The size of a model includes its measured process overhead (mmo.overhead). A model without
such a measurement needs more memory than its known size by an unknown amount: that can
still prove "no", but never ALLOW. The same holds for a measurement of another artifact or
engine build (mmo.identity) and for weights calculated by a formula.

Nothing is started, stopped or unloaded: the caller acts on the answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mmo import identity
from mmo import llm_estimate as le
from mmo.admission import STEP_MAX_S, AdmissionResult, reliable_level
from mmo.config import DEFAULT_POLICY, Policy
from mmo.envelope import EXIT_OK, EXIT_PARTIAL
from mmo.series import compute_rates

YES, NO, UNKNOWN_ANSWER = "можно", "нельзя", "неизвестно"
ANSWERS = {"ALLOW": YES, "DEFER": NO, "DENY": NO, "UNKNOWN": UNKNOWN_ANSWER}
# Limits that closing applications cannot change.
PERMANENT_LIMITS = frozenset({"GPU_LIMIT_EXCEEDED", "USABLE_MEMORY_EXCEEDED"})

WINDOW_TEXT = {
    "CRITICAL": "давление памяти CRITICAL",
    "WARN": "давление памяти WARN",
    "GROWTH": "в окне росли swap, Pageouts или Swapouts",
    "INVALID_WINDOW": "окно измерений неполное или недостоверное",
    "STABLE": "давление NORMAL, роста swap, Pageouts и Swapouts нет",
}

# Owner decision: what makes an ALLOW wrong after the fact. Pageouts alone do not.
FALSE_ALLOW_CRITERIA = ("PRESSURE_WARN", "SWAP_GROWTH", "SWAPOUTS_GROWTH", "MODEL_FAILURE")

# How far the rule itself was checked. There is no "validated" status yet: the effect of the
# current thresholds and overhead on new pairs was never measured.
CALIBRATION_NOT_VALIDATED, CALIBRATION_MISSING = "NOT_VALIDATED", "NOT_CALIBRATED"
CALIBRATION_SOURCE = "docs/research/llm-runs/2026-12-26-calibration.md"
CALIBRATION_REASON = (
    "правило допуска получено на 12 парах qwen3.5:4b с одной машины и на независимых запусках "
    "не проверялось; эффект внесённого оверхеда и область 4–7 GiB доступной памяти не измерены"
)


@dataclass(frozen=True)
class Verdict:
    decision: str
    reason: str
    explanation: str
    answer: str
    exit_code: int
    evidence_class: str = le.EVIDENCE_ADVISORY
    evidence_note: str = le.EVIDENCE_NOTES[le.EVIDENCE_ADVISORY]


def is_too_large(fit: dict[str, Any]) -> bool:
    """The model can never fit on this Mac with these settings, whatever is running."""
    return fit["code"] == "DOES_NOT_FIT" and bool(PERMANENT_LIMITS & set(fit["reason_codes"]))


WEIGHTS_NOT_CHECKED = "наличие файлов весов не проверялось"
PROFILE_REQUIRED_FIELDS = ("engine", "engine_version", "weights_id", "prefill_block", "mtp")
INCOMPLETE_PROFILE_REASON = "профиль калибровки не полный"


def _profile_incomplete(overhead: dict[str, Any]) -> bool:
    """True when the measurement is legacy or has any unknown/missing profile field."""
    if overhead.get("legacy") is True:
        return True
    profile = overhead.get("profile")
    if not isinstance(profile, dict):
        return False
    for key in PROFILE_REQUIRED_FIELDS:
        value = profile.get(key)
        if value is None or (isinstance(value, str) and value.strip().lower() in ("", "unknown")):
            return True
    return False


def _identity_gap(overhead: dict[str, Any]) -> str | None:
    """Why the measured profile is not proven to describe this Mac; None when it is."""
    result = overhead.get("identity")
    if isinstance(result, dict) and result.get("confirmed") is True:
        return None
    reason = result.get("reason") if isinstance(result, dict) else None
    return reason or identity.NOT_CHECKED


def evidence_of(overhead: dict[str, Any] | None) -> tuple[str, str]:
    """Return (evidence_class, evidence_note) for an overhead measurement or its absence."""
    if overhead is None:
        return le.EVIDENCE_ADVISORY, le.EVIDENCE_NOTES[le.EVIDENCE_ADVISORY]
    raw_cls = overhead.get("evidence_class")
    interrupted_count = overhead.get("interrupted_count") or 0
    peak = overhead.get("risk_peak_lower_bound_bytes")
    if raw_cls == le.EVIDENCE_INTERRUPTED or (
        overhead.get("bytes") is None and interrupted_count > 0
    ):
        note = overhead.get("evidence_note")
        if not note:
            peak_text = (
                f": пик {peak / le.GIB:.2f} GiB — только нижняя граница риска" if peak else ""
            )
            note = (
                f"прерванные прогоны ({interrupted_count}){peak_text}; "
                "не калибрует оверхед и не даёт ALLOW"
            )
        return le.EVIDENCE_INTERRUPTED, note
    if _profile_incomplete(overhead):
        note = overhead.get("evidence_note") or (
            f"{INCOMPLETE_PROFILE_REASON}: аналитический ориентир (advisory), не даёт ALLOW"
        )
        return le.EVIDENCE_ADVISORY, note
    if raw_cls == le.EVIDENCE_ADVISORY:
        return (
            le.EVIDENCE_ADVISORY,
            overhead.get("evidence_note") or le.EVIDENCE_NOTES[le.EVIDENCE_ADVISORY],
        )
    if (
        overhead.get("bytes") is not None
        and overhead.get("calibrated") is True
        and raw_cls in (None, le.EVIDENCE_MEASURED)
    ):
        if gap := _identity_gap(overhead):
            return le.EVIDENCE_ADVISORY, f"{gap}: аналитический ориентир (advisory), не даёт ALLOW"
        return (
            le.EVIDENCE_MEASURED,
            overhead.get("evidence_note") or le.EVIDENCE_NOTES[le.EVIDENCE_MEASURED],
        )
    return (
        le.EVIDENCE_ADVISORY,
        overhead.get("evidence_note") or le.EVIDENCE_NOTES[le.EVIDENCE_ADVISORY],
    )


def overhead_gap(overhead: dict[str, Any] | None) -> str | None:
    """Why the engine overhead cannot support an ALLOW; None only for measured evidence."""
    ev_class, ev_note = evidence_of(overhead)
    if ev_class == le.EVIDENCE_MEASURED:
        return None
    if overhead is not None and _profile_incomplete(overhead):
        detail = overhead.get("note")
        if detail and INCOMPLETE_PROFILE_REASON in detail:
            return detail
        if detail:
            return f"{INCOMPLETE_PROFILE_REASON}; {detail}"
        return INCOMPLETE_PROFILE_REASON
    if ev_class == le.EVIDENCE_INTERRUPTED:
        return f"оверхед движка не измерен: {ev_note}"
    detail = overhead and overhead.get("note")
    if overhead is not None and overhead.get("calibrated") is True:
        detail = detail or _identity_gap(overhead)
    return detail or "оверхед движка для этой модели не измерен, реальный расход выше оценки"


def calibration(verdict: Verdict, model_named: bool) -> dict[str, Any]:
    """Status of the calibration behind an answer. It is shown next to ALLOW as well."""
    measured = not model_named or verdict.evidence_class == le.EVIDENCE_MEASURED
    return {
        "status": CALIBRATION_NOT_VALIDATED if measured else CALIBRATION_MISSING,
        "reason": CALIBRATION_REASON if measured
        else f"{verdict.evidence_note}. Кроме того, {CALIBRATION_REASON}",
        "independent_runs": 0,
        "source": CALIBRATION_SOURCE,
    }


def _decide(
    window: AdmissionResult | None,
    fit: dict[str, Any],
    weights_confirmed: bool,
    overhead_measured: bool,
) -> tuple[str, str]:
    if is_too_large(fit):
        return "DENY", "MODEL_TOO_LARGE"
    if window is None:
        return "UNKNOWN", "INVALID_WINDOW"
    if window.decision in ("DENY", "DEFER"):
        return window.decision, window.reason
    if fit["code"] == "DOES_NOT_FIT":
        return "DEFER", "NOT_ENOUGH_FREE_MEMORY"
    if window.decision != "ALLOW":
        return "UNKNOWN", window.reason
    if fit["code"] == "UNKNOWN":
        size_unknown = "SIZE_UNKNOWN" in fit["reason_codes"]
        return "UNKNOWN", "MODEL_SIZE_UNKNOWN" if size_unknown else "MEMORY_STATE_UNKNOWN"
    if "GPU_LIMIT_UNKNOWN" in fit["reason_codes"]:
        return "UNKNOWN", "GPU_LIMIT_UNKNOWN"
    if fit["code"] == "TIGHT":
        return "DEFER", "MODEL_TIGHT"
    if not weights_confirmed:
        return "UNKNOWN", "WEIGHTS_NOT_CONFIRMED"
    if not overhead_measured:
        return "UNKNOWN", "ENGINE_OVERHEAD_UNCALIBRATED"
    return "ALLOW", "FITS_AND_STABLE"


def combine(
    window: AdmissionResult | None,
    fit: dict[str, Any] | None,
    fit_text: str = "",
    fit_complete: bool = False,
    overhead: dict[str, Any] | None = None,
    weights_gap: str | None = WEIGHTS_NOT_CHECKED,
) -> Verdict:
    """Join the window with the fit of a model; `fit` is None when no model was named.

    `overhead` is the engine overhead inside `fit`; without a measured one there is no ALLOW.
    `weights_gap` says why the size of the weights is not the size of real files (None: it is).
    """
    if fit is None:
        assert window is not None
        text = f"модель не указана, размер не проверялся; условия: {WINDOW_TEXT[window.reason]}"
        return Verdict(
            window.decision,
            window.reason,
            text,
            UNKNOWN_ANSWER,
            window.exit_code,
            le.EVIDENCE_ADVISORY,
            "модель не указана: оценены только условия окна M2, допуск запуска модели не выдан",
        )
    ev_class, ev_note = evidence_of(overhead)
    gap = overhead_gap(overhead)
    if weights_gap is not None and ev_class == le.EVIDENCE_MEASURED:
        ev_class = le.EVIDENCE_ADVISORY
        ev_note = f"веса не подтверждены: {weights_gap}; не даёт ALLOW"
    decision, reason = _decide(window, fit, weights_gap is None, gap is None)
    parts = [fit_text] if fit_text else []
    parts.append(
        f"условия: {WINDOW_TEXT[window.reason]}"
        if window is not None
        else "окно не собиралось: модель не поместится при любых условиях"
    )
    if weights_gap is not None and reason == "WEIGHTS_NOT_CONFIRMED":
        parts.append(f"веса не подтверждены: {weights_gap}")
    if gap is not None and reason == "ENGINE_OVERHEAD_UNCALIBRATED":
        parts.append(gap)
    window_ok = window is None or window.exit_code == EXIT_OK
    complete = decision != "UNKNOWN" and window_ok and fit_complete
    return Verdict(
        decision,
        reason,
        "; ".join(parts),
        ANSWERS[decision],
        EXIT_OK if complete else EXIT_PARTIAL,
        ev_class,
        ev_note,
    )


def check_false_allow(
    observed: list[dict[str, Any]], *, model_failed: bool, policy: Policy = DEFAULT_POLICY
) -> dict[str, Any]:
    """Was an ALLOW wrong, judging by the points observed after the model was loaded.

    false_allow is True with at least one reason, False only on complete data, and None
    when nothing was found but some values are missing or two points are further apart than
    one step of a window (STEP_MAX_S): a short WARN could hide in such a gap.
    """
    levels = [reliable_level(p) for p in observed]
    rates = compute_rates(observed, policy.boot_time_tolerance_s)
    found = {
        "PRESSURE_WARN": any(level in (2, 4) for level in levels),
        "SWAP_GROWTH": any(d is not None and d > 0 for d in rates.deltas["swap_used"]),
        "SWAPOUTS_GROWTH": any(d is not None and d > 0 for d in rates.deltas["swapouts"]),
        "MODEL_FAILURE": model_failed,
    }
    reasons = [name for name in FALSE_ALLOW_CRITERIA if found[name]]
    complete = (
        len(observed) > 1
        and None not in levels
        and not rates.breaks
        and all(dt is not None and dt <= STEP_MAX_S for dt in rates.intervals)
        and not any(u["signal"] != "pageouts" for u in rates.unavailable)
    )
    return {"false_allow": True if reasons else (False if complete else None), "reasons": reasons}

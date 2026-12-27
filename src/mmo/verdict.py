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
  otherwise                                    -> ALLOW / FITS_AND_STABLE

The size of qwen3.5:4b includes its measured process overhead (mmo.config); other models
have no such measurement, so their answer is marked as not calibrated.

Nothing is started, stopped or unloaded: the caller acts on the answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mmo import llm_estimate as le
from mmo.admission import RELIABLE_LEVELS, AdmissionResult
from mmo.config import DEFAULT_POLICY, Policy
from mmo.envelope import EXIT_OK, EXIT_PARTIAL
from mmo.series import compute_rates, point_value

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

# The only model with a measured process overhead, and the conditions of that measurement.
CALIBRATED_MODEL = "qwen3.5:4b"
CALIBRATED_CONTEXT = 4096
CALIBRATED_BATCH = 1


@dataclass(frozen=True)
class Verdict:
    decision: str
    reason: str
    explanation: str
    answer: str
    exit_code: int


def measured_overhead(
    model_ref: str, context: int, batch: int, policy: Policy = DEFAULT_POLICY
) -> dict[str, Any] | None:
    """Configured overhead of the calibrated model; None for every other model.

    `calibrated` is False, with a reason in `note`, when the value does not cover the request.
    """
    # The Ollama store resolves both spellings to the same manifest (APFS ignores case).
    if model_ref.lower().removeprefix("library/") != CALIBRATED_MODEL:
        return None
    mib = policy.qwen3_5_4b_overhead_mib
    notes = []
    if context > CALIBRATED_CONTEXT or batch > CALIBRATED_BATCH:
        notes.append(
            f"оверхед {CALIBRATED_MODEL} измерен при контексте {CALIBRATED_CONTEXT} и batch "
            f"{CALIBRATED_BATCH}; для большего запроса он может быть выше"
        )
    if mib < DEFAULT_POLICY.qwen3_5_4b_overhead_mib:
        notes.append(
            f"оверхед из конфигурации ({mib} MiB) ниже измеренного "
            f"({DEFAULT_POLICY.qwen3_5_4b_overhead_mib} MiB)"
        )
    source = f"оверхед процесса {CALIBRATED_MODEL}: policy_config.qwen3_5_4b_overhead_mib"
    return {
        **le.size(mib * le.MIB, source, None),
        "calibrated": not notes,
        "note": "; ".join(notes) or None,
    }


def is_too_large(fit: dict[str, Any]) -> bool:
    """The model can never fit on this Mac with these settings, whatever is running."""
    return fit["code"] == "DOES_NOT_FIT" and bool(PERMANENT_LIMITS & set(fit["reason_codes"]))


def _decide(window: AdmissionResult | None, fit: dict[str, Any]) -> tuple[str, str]:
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
    return "ALLOW", "FITS_AND_STABLE"


def combine(
    window: AdmissionResult | None,
    fit: dict[str, Any] | None,
    fit_text: str = "",
    fit_complete: bool = False,
) -> Verdict:
    """Join the window with the fit of a model; `fit` is None when no model was named."""
    if fit is None:
        assert window is not None
        text = f"модель не указана, размер не проверялся; условия: {WINDOW_TEXT[window.reason]}"
        return Verdict(window.decision, window.reason, text, UNKNOWN_ANSWER, window.exit_code)
    decision, reason = _decide(window, fit)
    parts = [fit_text] if fit_text else []
    parts.append(
        f"условия: {WINDOW_TEXT[window.reason]}"
        if window is not None
        else "окно не собиралось: модель не поместится при любых условиях"
    )
    window_ok = window is None or window.exit_code == EXIT_OK
    complete = decision != "UNKNOWN" and window_ok and fit_complete
    return Verdict(
        decision,
        reason,
        "; ".join(parts),
        ANSWERS[decision],
        EXIT_OK if complete else EXIT_PARTIAL,
    )


def check_false_allow(
    observed: list[dict[str, Any]], *, model_failed: bool, policy: Policy = DEFAULT_POLICY
) -> dict[str, Any]:
    """Was an ALLOW wrong, judging by the points observed after the model was loaded.

    false_allow is True with at least one reason, False only on complete data, and None
    when nothing was found but some values are missing.
    """
    levels = [point_value(p, "3", "pressure_level") for p in observed]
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
        and all(level in RELIABLE_LEVELS for level in levels)
        and not rates.breaks
        and not any(u["signal"] != "pageouts" for u in rates.unavailable)
    )
    return {"false_allow": True if reasons else (False if complete else None), "reasons": reasons}

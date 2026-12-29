"""Reference check for an external consumer of `mmo admission` and `mmo admit` JSON.

Admission is open only for schema_version 1, exit code 0 and decision ALLOW. `admit`
must also name the model and answer "можно": without a model only the conditions were
judged, and that does not permit a start. The engine overhead of the model must be measured
and the weights must be real files: older versions of `admit` answered ALLOW without them and
only added a warning. Their output has no `weights_confirmed` and keeps the admission closed.
Any format error or unknown version keeps it closed (CLI-Specification.md).
The check is strict about types: in Python True == 1, False == 0 and 1.0 == 1, so
`schema_version: true`, `schema_version: 1.0` and `exit_code: false` must not pass.
"""

from __future__ import annotations

import json
from typing import Any

from mmo.envelope import is_metric, validate_envelope
from mmo.verdict import YES

BLOCKING_WARNINGS = frozenset({"engine_overhead_unknown", "engine_overhead_uncalibrated",
                               "weights_approximate", "weights_not_confirmed"})


def _window_permits(window: Any) -> bool:
    """The window itself says ALLOW, and every pressure level in it is the integer 1."""
    if not isinstance(window, dict):
        return False
    levels = window.get("pressure_levels")
    return (
        window.get("decision") == "ALLOW"
        and window.get("window_valid") is True
        and window.get("problems") == []
        and isinstance(levels, list)
        and bool(levels)
        and all(type(level) is int and level == 1 for level in levels)
    )


def _estimate_permits(estimate: Any) -> bool:
    """Weights read from files and an overhead measured on this very artifact and engine."""
    if not isinstance(estimate, dict):
        return False
    weights, same = estimate.get("weights"), estimate.get("calibration_identity")
    return (
        estimate.get("evidence_class") in (None, "measured")
        and estimate.get("engine_overhead_calibrated") is True
        and estimate.get("weights_confirmed") is True
        and is_metric(weights)
        and weights["provenance"] in ("MEASURED", "COMPUTED")
        and isinstance(same, dict)
        and same.get("confirmed") is True
    )


def _model_permits(data: dict[str, Any], warnings: list[dict[str, str]]) -> bool:
    """The extra conditions of `admit`: a named model, "можно" and a confirmed estimate."""
    return (
        bool(data.get("model"))
        and data.get("answer") == YES
        and data.get("evidence_class") in (None, "measured")
        and _estimate_permits(data.get("estimate"))
        and not any(warning["code"] in BLOCKING_WARNINGS for warning in warnings)
    )


def admission_permits(stdout_text: str, process_exit_code: int) -> bool:
    """True only if the observed process exit code and the envelope both say ALLOW.

    `process_exit_code` is required: without the code of the process there is no
    way to tie the JSON to the run, so admission stays closed.
    """
    if type(process_exit_code) is not int or process_exit_code != 0:
        return False
    try:
        obj = json.loads(stdout_text)
    except (ValueError, TypeError):
        return False
    if validate_envelope(obj):
        return False
    if obj["schema_version"] != 1 or type(obj["schema_version"]) is not int:
        return False
    if obj.get("command") not in ("admission", "admit"):
        return False
    if type(obj["exit_code"]) is not int or obj["exit_code"] != 0:
        return False
    data = obj.get("data")
    if not isinstance(data, dict) or data.get("decision") != "ALLOW":
        return False
    if obj["command"] == "admission":
        return _window_permits(data)
    return (
        data.get("window_valid") is True
        and data.get("problems") == []
        and _window_permits(data.get("window"))
        and _model_permits(data, obj["warnings"])
    )

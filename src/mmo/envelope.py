"""JSON v1 envelope and metric objects (CLI-Specification.md, section "JSON v1")."""

from __future__ import annotations

import json
import math
import re
from datetime import UTC, datetime
from typing import Any

SCHEMA_VERSION = 1

EXIT_OK = 0
EXIT_INVALID = 2
EXIT_PARTIAL = 3
EXIT_REFUSED = 4
EXIT_ERROR = 5

STATUS_BY_CODE = {
    EXIT_OK: "ok",
    EXIT_INVALID: "invalid_request",
    EXIT_PARTIAL: "partial",
    EXIT_REFUSED: "refused",
    EXIT_ERROR: "error",
}

PROVENANCES = frozenset({"MEASURED", "COMPUTED", "APPROXIMATE", "ASSUMED", "UNKNOWN"})
KINDS = frozenset({"gauge", "counter", "rate", "category"})
NUMERIC_KINDS = KINDS - {"category"}
METRIC_KEYS = frozenset({"value", "unit", "kind", "source", "provenance", "reason"})
ENVELOPE_KEYS = (
    "schema_version",
    "command",
    "status",
    "exit_code",
    "collected_at",
    "build",
    "samples",
    "window_s",
    "data",
    "warnings",
    "errors",
)


class SchemaError(ValueError):
    """Raised when a value would violate the JSON v1 contract."""


def _check_finite(value: Any) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise SchemaError("NaN and infinities are not allowed in JSON v1")


def is_number(value: Any) -> bool:
    """A finite int or float. In Python bool is an int, but True is not a measurement of 1."""
    return type(value) in (int, float) and math.isfinite(value)


def _value_problem(value: Any, kind: Any) -> str | None:
    """Why a known (not null) value cannot be the value of a metric of this kind."""
    if isinstance(value, bool):
        return "a boolean is not a metric value"
    if kind in NUMERIC_KINDS and not is_number(value):
        return f"a {kind} must be a finite number"
    return None


def metric(
    value: Any,
    unit: str,
    kind: str,
    source: str,
    provenance: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """Build one metric object; enforce the UNKNOWN rule (null value, non-empty reason)."""
    if provenance not in PROVENANCES:
        raise SchemaError(f"unknown provenance {provenance!r}")
    if kind not in KINDS:
        raise SchemaError(f"unknown kind {kind!r}")
    if not isinstance(value, (int, float, str, type(None))):
        raise SchemaError("metric value must be a scalar or null")
    _check_finite(value)
    if value is not None and (problem := _value_problem(value, kind)):
        raise SchemaError(problem)
    if provenance == "UNKNOWN":
        if value is not None:
            raise SchemaError("UNKNOWN metric must have value null")
        if not reason:
            raise SchemaError("UNKNOWN metric requires a non-empty reason")
    elif value is None:
        raise SchemaError("a null value requires provenance UNKNOWN")
    return {
        "value": value,
        "unit": unit,
        "kind": kind,
        "source": source,
        "provenance": provenance,
        "reason": reason,
    }


def unknown(unit: str, kind: str, source: str, reason: str) -> dict[str, Any]:
    return metric(None, unit, kind, source, "UNKNOWN", reason)


def is_metric(obj: Any) -> bool:
    return isinstance(obj, dict) and set(obj.keys()) == METRIC_KEYS


def metric_value(obj: Any) -> Any:
    """Return the value of a metric object, or None when it is missing or UNKNOWN."""
    if not is_metric(obj) or obj["provenance"] == "UNKNOWN":
        return None
    return obj["value"]


def issue(code: str, field: str, message: str) -> dict[str, str]:
    return {"code": code, "field": field, "message": message}


def rfc3339(epoch: float) -> str:
    """UTC RFC 3339 with millisecond precision (F-04: second precision skews 9-11 s steps)."""
    millis = round(epoch * 1000)
    base = datetime.fromtimestamp(millis // 1000, UTC)
    return base.strftime("%Y-%m-%dT%H:%M:%S") + f".{millis % 1000:03d}Z"


_RFC3339_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?Z$")


def parse_rfc3339(text: str) -> float:
    """Parse the UTC timestamps this tool emits (with or without a fraction of a second).

    Raises ValueError on anything else.
    """
    match = _RFC3339_RE.match(text) if isinstance(text, str) else None
    if match is None:
        raise ValueError("timestamp must be UTC RFC 3339 ending in Z")
    whole = datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
    fraction = int(match.group(2).ljust(9, "0")) / 1e9 if match.group(2) else 0.0
    return whole.timestamp() + fraction


def build_envelope(
    command: str | None,
    exit_code: int,
    data: Any,
    *,
    collected_at: str | None,
    build: str | None,
    samples: int = 0,
    window_s: float = 0,
    warnings: list[dict[str, str]] | None = None,
    errors: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    if exit_code not in STATUS_BY_CODE:
        raise SchemaError(f"unsupported exit code {exit_code}")
    _check_finite(window_s)
    return {
        "schema_version": SCHEMA_VERSION,
        "command": command,
        "status": STATUS_BY_CODE[exit_code],
        "exit_code": exit_code,
        "collected_at": collected_at,
        "build": build,
        "samples": samples,
        "window_s": window_s,
        "data": data,
        "warnings": list(warnings or []),
        "errors": list(errors or []),
    }


def dumps(envelope: dict[str, Any]) -> str:
    return json.dumps(envelope, ensure_ascii=False, allow_nan=False)


def _walk_metrics(obj: Any, path: str, problems: list[str]) -> None:
    if isinstance(obj, dict):
        if "provenance" in obj and "value" in obj:
            if set(obj.keys()) != METRIC_KEYS:
                problems.append(f"{path}: metric has keys {sorted(obj.keys())}")
                return
            if obj["provenance"] not in PROVENANCES:
                problems.append(f"{path}: bad provenance")
            if obj["kind"] not in KINDS:
                problems.append(f"{path}: bad kind")
            if obj["provenance"] == "UNKNOWN" and (obj["value"] is not None or not obj["reason"]):
                problems.append(f"{path}: UNKNOWN needs null value and a reason")
            if obj["provenance"] != "UNKNOWN" and obj["value"] is None:
                problems.append(f"{path}: null value without UNKNOWN")
            if obj["value"] is not None and (bad := _value_problem(obj["value"], obj["kind"])):
                problems.append(f"{path}: {bad}")
            return
        for key, val in obj.items():
            _walk_metrics(val, f"{path}.{key}", problems)
    elif isinstance(obj, list):
        for i, val in enumerate(obj):
            _walk_metrics(val, f"{path}[{i}]", problems)
    elif isinstance(obj, float) and not math.isfinite(obj):
        problems.append(f"{path}: non-finite number")


def validate_envelope(obj: Any) -> list[str]:
    """Return a list of contract violations (empty list means the envelope is valid)."""
    problems: list[str] = []
    if not isinstance(obj, dict):
        return ["envelope is not an object"]
    for key in ENVELOPE_KEYS:
        if key not in obj:
            problems.append(f"missing field {key}")
    if problems:
        return problems
    # type() is int: bool and float compare equal to 1 / 0 in Python and must not pass (F-03).
    if type(obj["schema_version"]) is not int or obj["schema_version"] != SCHEMA_VERSION:
        problems.append("schema_version is not the integer 1")
    if obj["command"] is not None and not isinstance(obj["command"], str):
        problems.append("command must be a string or null")
    code = obj["exit_code"]
    if type(code) is not int or STATUS_BY_CODE.get(code) != obj["status"]:
        problems.append("status does not match exit_code")
    if type(obj["samples"]) is not int or obj["samples"] < 0:
        problems.append("samples must be a non-negative integer")
    if not is_number(obj["window_s"]) or obj["window_s"] < 0:
        problems.append("window_s must be a non-negative number")
    for list_key in ("warnings", "errors"):
        entries = obj[list_key]
        if not isinstance(entries, list):
            problems.append(f"{list_key} must be an array")
            continue
        for entry in entries:
            if not (
                isinstance(entry, dict)
                and set(entry.keys()) == {"code", "field", "message"}
                and all(isinstance(v, str) for v in entry.values())
            ):
                problems.append(f"{list_key} entry must have string code, field, message")
    _walk_metrics(obj["data"], "data", problems)
    return problems

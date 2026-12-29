"""Is the model about to be started the very one that was measured?

A measured engine overhead belongs to one artifact and one engine build. The profile of the
measurement is compared with what this Mac really has, not only with the options the caller
passed:

  weights_id      SHA-256 of the local Ollama manifest; an option alone never confirms it
  engine_version  version of the installed Ollama.app, else the option --engine-version
  engine, prefill_block, mtp
                  follow from the same artifact on the same engine build; an option that says
                  otherwise is a mismatch

Reads two local files. Nothing is started, and the running server is not asked.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from mmo import llm_estimate as le
from mmo.services import FileSystem

OLLAMA_INFO_PLIST = "/Applications/Ollama.app/Contents/Info.plist"
# How the actual value of a field became known.
OBSERVED, ARGUMENT, DERIVED = "observed", "argument", "derived"
MISMATCH, UNKNOWN = "mismatch", "unknown"

LABELS = {
    "weights_id": "веса модели",
    "engine_version": "версия движка",
    "engine": "движок",
    "prefill_block": "блок prefill",
    "mtp": "режим MTP",
}
HINTS = {
    "weights_id": "нужен локальный манифест Ollama этой модели",
    "engine_version": "Ollama.app не найдена, укажите --engine-version",
}
NOT_CHECKED = "соответствие модели и движка профилю калибровки не проверялось"
NO_PROFILE = "нет профиля калибровки для сравнения"


@dataclass(frozen=True)
class Observed:
    """What this Mac has; None: could not be read."""

    weights_id: str | None = None
    engine_version: str | None = None


def installed_engine_version(fs: FileSystem, home: str | None) -> str | None:
    """"Ollama X.Y.Z" of the installed application; None when absent or ambiguous."""
    paths = [OLLAMA_INFO_PLIST]
    if home:
        paths.append(os.path.join(home, OLLAMA_INFO_PLIST.lstrip("/")))
    found = set()
    for path in paths:
        try:
            version = fs.load_plist(path)["CFBundleShortVersionString"]
        except Exception:  # noqa: BLE001, S112 - any unreadable plist means "not known"
            continue
        if isinstance(version, str) and version.strip():
            found.add(f"Ollama {version.strip()}")
    return found.pop() if len(found) == 1 else None


def _field(expected: Any, actual: Any, status: str) -> dict[str, Any]:
    if actual is None:
        status = UNKNOWN
    elif actual != expected:
        status = MISMATCH
    return {"expected": expected, "actual": actual, "status": status}


def _reason(fields: dict[str, dict[str, Any]]) -> str | None:
    parts = []
    for name, entry in fields.items():
        if entry["status"] == MISMATCH:
            parts.append(f"{LABELS[name]}: измерялось {entry['expected']}, сейчас "
                         f"{entry['actual']}")
        elif entry["status"] == UNKNOWN and name in HINTS:
            parts.append(f"{LABELS[name]}: неизвестно ({HINTS[name]})")
    return "; ".join(parts) or None


def unchecked(reason: str = NOT_CHECKED) -> dict[str, Any]:
    return {"confirmed": False, "reason": reason, "fields": {}}


def check(profile: le.CalibrationProfile, given: le.CalibrationProfile,
          observed: Observed) -> dict[str, Any]:
    """{"confirmed", "reason", "fields"}: does the measured profile describe this Mac now."""
    seen, stated = observed.engine_version, given.engine_version
    fields = {
        # A contradicting --weights-id was already used to select the profile, so a wrong one
        # differs from the observed digest here.
        "weights_id": _field(profile.weights_id, observed.weights_id, OBSERVED),
        "engine_version": _field(profile.engine_version, seen or stated,
                                 OBSERVED if seen else ARGUMENT),
    }
    same_build = all(f["status"] in (OBSERVED, ARGUMENT) for f in fields.values())
    for name in ("engine", "prefill_block", "mtp"):
        expected, value = getattr(profile, name), getattr(given, name)
        if value is None and same_build:
            fields[name] = _field(expected, expected, DERIVED)
        else:
            fields[name] = _field(expected, value, ARGUMENT)
    confirmed = all(f["status"] not in (MISMATCH, UNKNOWN) for f in fields.values())
    return {"confirmed": confirmed, "reason": _reason(fields), "fields": fields}

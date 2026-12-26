"""Reference check for an external consumer of `mmo admission` and `mmo admit` JSON.

Admission is open only for schema_version 1, exit code 0 and decision ALLOW. `admit`
must also name the model and answer "можно": without a model only the conditions were
judged, and that does not permit a start.
Any format error or unknown version keeps it closed (CLI-Specification.md).
The check is strict about types: in Python True == 1, False == 0 and 1.0 == 1, so
`schema_version: true`, `schema_version: 1.0` and `exit_code: false` must not pass.
"""

from __future__ import annotations

import json

from mmo.envelope import validate_envelope
from mmo.verdict import YES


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
    if obj["command"] == "admit" and (not data.get("model") or data.get("answer") != YES):
        return False
    return data.get("window_valid") is True and data.get("problems") == []

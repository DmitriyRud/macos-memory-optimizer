"""Dry-run disable plan under revised rule S1 (Service-Management.md, Safety-Policy.md).

S1 decides only what goes into the plan: third-party background launch
mechanisms in gui/<uid>. The plan is a preview. There is no apply path in
this MVP: APPLY_SHIPPED is False and no code below changes system state.
Running interactive applications are never closed or suspended.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from mmo.services import LIMITATIONS as INVENTORY_LIMITATIONS
from mmo.services import S1_SOURCE_CLASSES

APPLY_SHIPPED = False  # MVP: the apply path does not exist (see README, "Apply").

# Closed enumeration of plan actions. Data only, never a shell string.
ACTION_DISABLE_BACKGROUND_LAUNCH = "DISABLE_BACKGROUND_LAUNCH"
ALLOWED_ACTIONS = frozenset({ACTION_DISABLE_BACKGROUND_LAUNCH})

EXCLUDED_PROTECTION = frozenset(
    {"PROTECTED", "CRITICAL", "UNKNOWN", "IDENTITY_MISMATCH", "NEEDS_VERIFICATION"})

RECOVERY_LIMITATIONS = [
    "Restoring sets an EXPLICIT_ENABLED override: functional equivalence, not an exact "
    "rollback to ABSENT (no confirmed way to delete a new override, launchcontrol.md).",
    "Original overrides of unknown origin are kept as facts and never rewritten.",
    "Memory savings from disabling services are not established by any experiment.",
    "Applying requires a separate future phase, a fresh per-run confirmation and a re-check "
    "of the initial state. Not available in this MVP.",
]


def state_fingerprint(record: dict[str, Any]) -> str:
    """Hash of the initial state a future executor must re-check before acting."""
    keys = ("domain", "label", "identity", "override", "effective_policy", "loaded")
    payload = {k: record.get(k) for k in keys}
    payload["pid"] = record.get("running", {}).get("pid")
    payload["start"] = record.get("running", {}).get("start")
    payload["protection"] = record.get("protection", {}).get("class")
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _exclusion(record: dict[str, Any], keep: frozenset[str]) -> str | None:
    if record.get("domain") == "system":
        return "SYSTEM_DOMAIN"
    if not str(record.get("domain", "")).startswith("gui/"):
        return "UNSUPPORTED_DOMAIN"
    prot = record.get("protection", {}).get("class")
    if prot in EXCLUDED_PROTECTION or prot != "UNPROTECTED":
        return str(prot)
    defn = record.get("definition", {})
    if defn.get("source_class") not in S1_SOURCE_CLASSES:
        return "NOT_S1_MECHANISM"
    if record.get("label") in keep:
        return "USER_KEEP"
    override = record.get("override")
    if override == "EXPLICIT_DISABLED":
        return "ALREADY_DISABLED_BY_ORIGINAL_OVERRIDE"
    if override == "EXPLICIT_ENABLED":
        return "ORIGINAL_OVERRIDE"
    if override != "ABSENT":
        return "OVERRIDE_UNKNOWN"
    if record.get("effective_policy") == "DISABLED_BY_DEFINITION":
        return "DISABLED_BY_DEFINITION"
    return None


def build_plan(records: list[dict[str, Any]], *, domain: str,
               keep: frozenset[str] = frozenset()) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for rec in records:
        reason = _exclusion(rec, keep)
        if reason:
            excluded.append({"domain": rec.get("domain"), "label": rec.get("label"),
                             "reason": reason})
            continue
        items.append({
            "domain": rec["domain"],
            "label": rec["label"],
            "action": ACTION_DISABLE_BACKGROUND_LAUNCH,
            "initial_state": {
                "override": rec["override"],
                "effective_policy": rec["effective_policy"],
                "loaded": rec["loaded"],
                "running": rec["running"]["state"],
                "plist_path": rec["identity"]["plist_path"],
            },
            "change": {"override": {"from": "ABSENT", "to": "EXPLICIT_DISABLED"},
                       "running_process": "not touched: no signal, no unload"},
            "risk": "Background feature of this application stops launching automatically; "
                    "the application itself keeps working when opened by the user.",
            "limitations": RECOVERY_LIMITATIONS,
            "recovery": {"method": "override EXPLICIT_ENABLED (functional equivalence)",
                         "exact_rollback": False},
            "state_fingerprint": state_fingerprint(rec),
        })
    return {
        "dry_run": True,
        "apply_available": APPLY_SHIPPED,
        "apply_status": "NOT_SHIPPED_IN_MVP",
        "rule": "S1 (revised by owner): third-party background launch mechanisms are planned "
                "for disabling by default; --keep LABEL keeps one enabled",
        "domain": domain,
        "requires_per_run_confirmation": True,
        "graph_complete": False,
        # F-18: the plan must say which launch mechanisms the inventory does not cover.
        "limitations": list(INVENTORY_LIMITATIONS),
        "items": items,
        "excluded": excluded,
        "keep": sorted(keep),
    }


def recheck(plan: dict[str, Any], current_records: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Compare a plan with a fresh inventory. Any difference means a future executor must stop.

    Reserved for the future executor (F-16): no CLI command calls it in this MVP, which only
    takes a single snapshot. It is covered by unit tests only.
    """
    current = {(r["domain"], r["label"]): r for r in current_records}
    mismatches = []
    for item in plan.get("items", []):
        rec = current.get((item["domain"], item["label"]))
        if rec is None:
            mismatches.append({"label": item["label"], "reason": "job disappeared"})
        elif state_fingerprint(rec) != item["state_fingerprint"]:
            mismatches.append({"label": item["label"], "reason": "initial state changed"})
    return mismatches

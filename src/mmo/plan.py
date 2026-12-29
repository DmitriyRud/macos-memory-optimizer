"""Disable plan under revised rule S1 (Service-Management.md, Safety-Policy.md).

S1 decides only what goes into the plan: third-party background launch
mechanisms in gui/<uid>. The plan is a preview and no code below changes system
state: mmo.executor applies it, only with the token of a fresh preview.
Running interactive applications are never closed or suspended.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from mmo.services import LIMITATIONS as INVENTORY_LIMITATIONS
from mmo.services import OWN_LABELS, S1_SOURCE_CLASSES, is_remote_access

# Closed enumeration of plan actions. Data only, never a shell string.
ACTION_DISABLE_BACKGROUND_LAUNCH = "DISABLE_BACKGROUND_LAUNCH"
ACTION_ENABLE_BACKGROUND_LAUNCH = "ENABLE_BACKGROUND_LAUNCH"  # rollback of the one above
ALLOWED_ACTIONS = frozenset({ACTION_DISABLE_BACKGROUND_LAUNCH})

TOKEN_TTL_S = 600
TOKEN_CLOCK_SKEW_S = 5
_TOKEN_RE = re.compile(r"^([0-9a-f]{8,10})-([0-9a-f]{20})$")

EXCLUDED_PROTECTION = frozenset(
    {"PROTECTED", "CRITICAL", "UNKNOWN", "IDENTITY_MISMATCH", "NEEDS_VERIFICATION"})

RECOVERY_LIMITATIONS = [
    "Restoring sets an EXPLICIT_ENABLED override: functional equivalence, not an exact "
    "rollback to ABSENT (no confirmed way to delete a new override, launchcontrol.md).",
    "Original overrides of unknown origin are kept as facts and never rewritten.",
    "Memory savings from disabling services are not established by any experiment.",
    "Applying needs the token of a preview not older than 10 minutes, a separate confirmation "
    "for every run and an unchanged initial state. The running process is not stopped.",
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


def identity_fingerprint(record: dict[str, Any]) -> str:
    """Hash of what the job is: its definition, program and signer, without its state.

    The override, the launch state and the process change with every apply and login; this does
    not. A rollback compares it to see that the label still belongs to the same program.
    """
    raw = json.dumps(record.get("identity"), sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _token_digest(purpose: str, plan: dict[str, Any], build: str | None, issued: int) -> str:
    items = sorted((i["domain"], i["label"], i["action"], i["state_fingerprint"])
                   for i in plan["items"])
    raw = json.dumps([purpose, plan["domain"], build, issued, items], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def issue_token(purpose: str, plan: dict[str, Any], build: str | None, now: float) -> str:
    """Token of one preview: it stands for these items in this state at this time.

    It proves that the user saw this very plan; it is not a secret.
    """
    issued = int(now)
    return f"{issued:08x}-{_token_digest(purpose, plan, build, issued)}"


def token_problem(token: str, purpose: str, plan: dict[str, Any], build: str | None,
                  now: float) -> tuple[str, str] | None:
    """(error code, message) when the token does not confirm this plan; None when it does."""
    match = _TOKEN_RE.match(token)
    if match is None:
        return "token_invalid", "the token does not have the format of a preview token"
    issued = int(match.group(1), 16)
    if not -TOKEN_CLOCK_SKEW_S <= now - issued <= TOKEN_TTL_S:
        return "token_expired", f"the preview is older than {TOKEN_TTL_S} s; run it again"
    if match.group(2) != _token_digest(purpose, plan, build, issued):
        return "token_mismatch", ("the plan differs from the confirmed preview (state, items or "
                                  "--keep changed); run the preview again")
    return None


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
    if record.get("label") in OWN_LABELS:
        return "OWN_SERVICE"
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


def forbidden_items(items: list[dict[str, Any]], records: list[dict[str, Any]],
                    keep: frozenset[str] = frozenset()) -> list[dict[str, str]]:
    """Second look right before a change: every reason why an item must not be touched.

    Does not trust the plan: the protection is taken again from the fresh inventory, and own
    and remote-access jobs are recognised by name even if their protection class is wrong.
    """
    current = {(r["domain"], r["label"]): r for r in records}
    found = []
    for item in items:
        record = current.get((item["domain"], item["label"]))
        reason = "NOT_FOUND" if record is None else _exclusion(record, keep)
        if item["action"] not in ALLOWED_ACTIONS:
            reason = "UNSUPPORTED_ACTION"
        elif item["label"] in OWN_LABELS:
            reason = "OWN_SERVICE"
        elif is_remote_access(item["label"],
                              (record or {}).get("identity", {}).get("executable_path")):
            reason = "REMOTE_ACCESS"
        if reason:
            found.append({"label": item["label"], "reason": reason})
    return found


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
            "identity_fingerprint": identity_fingerprint(rec),
        })
    return {
        "dry_run": True,
        # The caller fills the next three with confirmation() when a token may be issued.
        "apply_available": False,
        "apply_status": "NOTHING_TO_APPLY" if not items else "PREVIEW_ONLY",
        "confirmation": None,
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


def confirmation(purpose: str, plan: dict[str, Any], build: str | None,
                 now: float) -> dict[str, Any]:
    """What the user must repeat to apply exactly this preview."""
    return {"token": issue_token(purpose, plan, build, now), "valid_s": TOKEN_TTL_S}


def recheck(plan: dict[str, Any], current_records: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Compare a plan with a fresh inventory.

    Before a change any difference means stop. After a change exactly the changed jobs must
    differ (mmo.executor.verify).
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

"""The only executor of changes: background launch of own third-party jobs in gui/<uid>.

`mmo plan --apply` turns it off and `mmo rollback --apply` turns it on again. Both need the
token of a fresh preview. The order is fixed: journal, change, journal, check. The override
is changed, the running process is not: nothing is stopped or unloaded.

A rollback touches only a job that mmo itself turned off for certain and that is still the same
unprotected program. Everything else in the journal goes to `manual_review`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mmo.envelope import rfc3339
from mmo.history import ChangeJournal, LogWriteError, mask_token, transaction_id
from mmo.plan import (
    ACTION_DISABLE_BACKGROUND_LAUNCH,
    ACTION_ENABLE_BACKGROUND_LAUNCH,
    identity_fingerprint,
    recheck,
    state_fingerprint,
)
from mmo.runner import Runner
from mmo.services import OWN_LABELS, is_remote_access

APPLY, ROLLBACK = "apply", "rollback"
TIMEOUT_CODE = 124  # mmo.runner: the command was cut off, its effect is unknown
# action of an item -> (launchctl subcommand, override expected afterwards)
OPERATIONS = {
    ACTION_DISABLE_BACKGROUND_LAUNCH: ("disable", "EXPLICIT_DISABLED"),
    ACTION_ENABLE_BACKGROUND_LAUNCH: ("enable", "EXPLICIT_ENABLED"),
}
# Recorded override before `apply` -> action that restores it (None = already matches).
ROLLBACK_ACTIONS: dict[str, str | None] = {
    "ABSENT": ACTION_ENABLE_BACKGROUND_LAUNCH,  # functional equivalence: no unset on macOS
    "EXPLICIT_ENABLED": ACTION_ENABLE_BACKGROUND_LAUNCH,
    "EXPLICIT_DISABLED": None,
}
# What the journal knows about one change. Only DONE may be undone without a human.
DONE = "DONE"
RESULT_TIMEOUT = "RESULT_TIMEOUT"
RESULT_MISSING = "RESULT_MISSING"
RESULT_NOT_VERIFIED = "RESULT_NOT_VERIFIED"
INITIAL_STATE_NOT_RECORDED = "INITIAL_STATE_NOT_RECORDED"
REVIEW_MESSAGES = {
    RESULT_TIMEOUT: "launchctl was cut off, so it is not known who turned this job off",
    RESULT_MISSING: "the journal has no result for this job (a crash or a write error)",
    RESULT_NOT_VERIFIED: "the check after the change did not see this job turned off",
    "IDENTITY_NOT_RECORDED": "the journal does not say which program the label belonged to",
    "IDENTITY_CHANGED": "the label now belongs to another definition, program or signer",
    INITIAL_STATE_NOT_RECORDED: "the journal does not say what the override was before the change",
    "REMOTE_ACCESS": "this is a remote access program",
    "OWN_SERVICE": "this is the collector of mmo",
}


@dataclass
class ChangeReport:
    """What happened to each item: changed, failed or not_attempted."""

    states: dict[str, str]
    returncodes: dict[str, int] = field(default_factory=dict)
    journal_error: str | None = None

    @property
    def changed(self) -> list[str]:
        return [label for label, state in self.states.items() if state == "changed"]


def job_id(domain: str, label: str) -> str:
    """Hash of the full job name: the journal itself holds only the redacted label."""
    return hashlib.sha256(f"{domain}/{label}".encode()).hexdigest()


def run_changes(
    kind: str,
    plan: dict[str, Any],
    *,
    transaction: str,
    build: str | None,
    journal: ChangeJournal,
    changer: Runner,
    clock: Callable[[], float],
) -> ChangeReport:
    """Change the items one by one and stop at the first failure.

    Raises LogWriteError when the intent cannot be journalled: then nothing was changed.
    """
    tx_mask = mask_token(transaction)
    tx_id = transaction_id(transaction)
    head = {"kind": kind, "transaction": tx_mask, "domain": plan["domain"], "build": build}
    items = plan["items"]
    journal.append({
        **head,
        "phase": "intent",
        "at": rfc3339(clock()),
        "items": [
            {
                "job_id": job_id(item["domain"], item["label"]),
                "label": item["label"],
                "action": item["action"],
                "initial_state": item["initial_state"],
                "state_fingerprint": item["state_fingerprint"],
                "identity_fingerprint": item["identity_fingerprint"],
            }
            for item in items
        ],
        "transaction_id": tx_id,
    })
    report = ChangeReport({item["label"]: "not_attempted" for item in items})
    for item in items:
        label = item["label"]
        subcommand, _ = OPERATIONS[item["action"]]
        code = changer.run(["launchctl", subcommand, f"{item['domain']}/{label}"]).returncode
        report.states[label] = "changed" if code == 0 else "failed"
        report.returncodes[label] = code
        try:
            journal.append({
                **head,
                "phase": "result",
                "at": rfc3339(clock()),
                "job_id": job_id(item["domain"], label),
                "label": label,
                "returncode": code,
                "transaction_id": tx_id,
            })
        except LogWriteError as exc:
            report.journal_error = str(exc)
            break
        if code != 0:
            break
    return report


def verify(plan: dict[str, Any], report: ChangeReport,
           records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare the state after the change with the plan (mmo.plan.recheck)."""
    differs = {m["label"]: m["reason"] for m in recheck(plan, records)}
    overrides = {r["label"]: r["override"] for r in records if r["domain"] == plan["domain"]}
    problems = []
    for item in plan["items"]:
        label = item["label"]
        expected = OPERATIONS[item["action"]][1]
        if report.states[label] == "changed":
            if label not in differs or overrides.get(label) != expected:
                problems.append({"label": label, "reason": f"override is "
                                 f"{overrides.get(label, 'UNKNOWN')}, expected {expected}"})
        elif label in differs:
            problems.append({"label": label, "reason": f"not changed by mmo: {differs[label]}"})
    return {"verified": not problems, "problems": problems}


def confirmed_jobs(plan: dict[str, Any], report: ChangeReport,
                   check: dict[str, Any]) -> list[dict[str, Any]]:
    """For the journal: every job of the run with its state and whether the check agreed."""
    doubtful = {p["label"] for p in check["problems"]}
    return [{"job_id": job_id(item["domain"], item["label"]),
             "state": report.states[item["label"]],
             "confirmed": report.states[item["label"]] == "changed"
             and item["label"] not in doubtful}
            for item in plan["items"]]


@dataclass(frozen=True)
class OwnChange:
    """One job that mmo turned off, or may have turned off, and did not turn on again."""

    transaction: str
    outcome: str
    identity: str | None  # mmo.plan.identity_fingerprint before the change
    initial_override: str | None = None  # override recorded before the apply run


@dataclass
class _Run:
    """One apply run as the journal tells it."""

    items: dict[str, dict[str, Any]]
    transaction: str = ""
    results: dict[str, Any] = field(default_factory=dict)
    unconfirmed: set[str] = field(default_factory=set)

    def attempted(self) -> dict[str, str]:
        """job_id -> outcome of the jobs that mmo may have changed.

        A result with code 0 is a change. A timeout may be one. The first job without a result
        may be one after a crash; the jobs behind it were never reached.
        """
        found = {}
        for identifier in self.items:
            code = self.results.get(identifier)
            if type(code) is not int:
                found[identifier] = RESULT_MISSING
                break
            if code == TIMEOUT_CODE:
                found[identifier] = RESULT_TIMEOUT
            if code != 0:
                break
            found[identifier] = RESULT_NOT_VERIFIED if identifier in self.unconfirmed else DONE
        return found


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [x for x in value if isinstance(x, dict) and isinstance(x.get("job_id"), str)] \
        if isinstance(value, list) else []


def _initial_override(item: dict[str, Any]) -> str | None:
    initial = item.get("initial_state")
    if not isinstance(initial, dict):
        return None
    override = initial.get("override")
    return override if isinstance(override, str) and override else None


def _run_key(record: dict[str, Any]) -> str:
    """Stable identifier linking intent, result and verify records of one run."""
    tx_id = record.get("transaction_id")
    if isinstance(tx_id, str) and tx_id:
        return tx_id
    return str(record.get("transaction"))


def own_disabled_jobs(journal_records: list[dict[str, Any]]) -> dict[str, OwnChange]:
    """job_id -> the last apply run that turned the job off and was not rolled back."""
    runs: dict[str, _Run] = {}
    for record in journal_records:
        kind, phase = record.get("kind"), record.get("phase")
        run_key, identifier = _run_key(record), record.get("job_id")
        if kind == APPLY and phase == "intent":
            items = {i["job_id"]: i for i in _dicts(record.get("items"))}
            # The override was absent before this run: an older change was undone by someone.
            absent = {j for j, i in items.items() if _initial_override(i) == "ABSENT"}
            for older in runs.values():
                for done in absent & set(older.items):
                    del older.items[done]
            runs[run_key] = _Run(items, transaction=str(record.get("transaction")))
        elif kind == APPLY and phase == "result" and isinstance(identifier, str):
            if run_key in runs:
                runs[run_key].results[identifier] = record.get("returncode")
        elif kind == APPLY and phase == "verify" and run_key in runs:
            runs[run_key].unconfirmed |= {
                j["job_id"] for j in _dicts(record.get("jobs")) if j.get("confirmed") is not True}
        elif kind == ROLLBACK and phase == "result" and record.get("returncode") == 0:
            for run in runs.values():  # a later apply of the same job opens a new run
                run.items.pop(str(identifier), None)
    jobs = {}
    for run_key, run in runs.items():
        for identifier, outcome in run.attempted().items():
            item = run.items[identifier]
            identity = item.get("identity_fingerprint")
            jobs[identifier] = OwnChange(
                run.transaction or run_key,
                outcome,
                identity if isinstance(identity, str) else None,
                _initial_override(item),
            )
    return jobs


def transactions(journal_records: list[dict[str, Any]]) -> set[str]:
    found: set[str] = set()
    for record in journal_records:
        tx_id = record.get("transaction_id")
        if isinstance(tx_id, str) and tx_id:
            found.add(tx_id)
        elif "transaction" in record:
            found.add(str(record["transaction"]))
    return found


def _review_reason(record: dict[str, Any], change: OwnChange) -> str | None:
    """Why this turned-off job must not be turned on by mmo; None when it is our own change.

    The protection comes from the fresh inventory: it may have changed since the apply run.
    """
    protection = record.get("protection", {}).get("class")
    if change.identity is None:
        return "IDENTITY_NOT_RECORDED"
    if identity_fingerprint(record) != change.identity:
        return "IDENTITY_CHANGED"
    if record["label"] in OWN_LABELS:
        return "OWN_SERVICE"
    if is_remote_access(record["label"], record["identity"].get("executable_path")):
        return "REMOTE_ACCESS"
    if protection != "UNPROTECTED":
        return str(protection)
    if change.initial_override not in ROLLBACK_ACTIONS:
        return INITIAL_STATE_NOT_RECORDED
    return None if change.outcome == DONE else change.outcome


def _review_entry(domain: str, label: str, change: OwnChange, reason: str) -> dict[str, Any]:
    message = REVIEW_MESSAGES.get(reason, f"the job is protected now ({reason})")
    return {
        "domain": domain,
        "label": label,
        "transaction": change.transaction,
        "reason": reason,
        "message": f"{message}. mmo does not touch it. The state is in 'launchctl print-disabled "
                   f"{domain}'; if the job must start again, run 'launchctl enable "
                   f"{domain}/{label}' yourself",
    }


def build_rollback(journal_records: list[dict[str, Any]], records: list[dict[str, Any]], *,
                   domain: str, labels: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Preview of the rollback: own unchanged transactions only, in the format of a plan."""
    own = own_disabled_jobs(journal_records)
    current = {job_id(r["domain"], r["label"]): r for r in records if r["domain"] == domain}
    items, excluded, review = [], [], []
    for identifier, change in own.items():
        record = current.get(identifier)
        if record is None:
            excluded.append({"domain": domain, "label": None, "reason": "NOT_FOUND"})
            continue
        label = record["label"]
        if labels and label not in labels:
            excluded.append({"domain": domain, "label": label, "reason": "NOT_REQUESTED"})
        elif record["override"] != "EXPLICIT_DISABLED":
            excluded.append({"domain": domain, "label": label,
                             "reason": "NOT_DISABLED_NOW"})
        elif reason := _review_reason(record, change):
            excluded.append({"domain": domain, "label": label, "reason": reason})
            review.append(_review_entry(domain, label, change, reason))
        elif (action := ROLLBACK_ACTIONS.get(change.initial_override or "")) is None:
            excluded.append({"domain": domain, "label": label,
                             "reason": "ALREADY_IN_INITIAL_STATE"})
        else:
            _, target_override = OPERATIONS[action]
            items.append({
                "domain": domain,
                "label": label,
                "action": action,
                "transaction": change.transaction,
                "initial_state": {"override": record["override"], "loaded": record["loaded"],
                                  "running": record["running"]["state"]},
                "change": {"override": {"from": "EXPLICIT_DISABLED", "to": target_override},
                           "running_process": "not touched: the job starts at the next login or "
                                              "by its own trigger"},
                "state_fingerprint": state_fingerprint(record),
                "identity_fingerprint": identity_fingerprint(record),
            })
    return {
        "dry_run": True,
        "apply_available": False,
        "apply_status": "NOTHING_TO_APPLY" if not items else "PREVIEW_ONLY",
        "confirmation": None,
        "domain": domain,
        "limitations": ["The override becomes EXPLICIT_ENABLED, not ABSENT as it was before: the "
                        "same effect, not an exact rollback. `mmo plan` will not list such a job "
                        "again.",
                        "The journal cannot show that someone else turned a job on and off again "
                        "after mmo: such a job looks like our own change."],
        "items": sorted(items, key=lambda i: i["label"]),
        "excluded": excluded,
        "manual_review": sorted(review, key=lambda i: i["label"]),
    }


def lost_rollback_items(plan: dict[str, Any], fresh: dict[str, Any]) -> list[dict[str, str]]:
    """Second look right before a rollback: items of the confirmed plan that a plan built from
    the fresh inventory and the locked journal no longer contains, with the reason."""
    kept = {(i["label"], i["transaction"]) for i in fresh["items"]}
    reasons = {e["label"]: e["reason"] for e in fresh["excluded"]}
    return [{"label": i["label"], "reason": reasons.get(i["label"], "NOT_OWN_CHANGE")}
            for i in plan["items"] if (i["label"], i["transaction"]) not in kept]

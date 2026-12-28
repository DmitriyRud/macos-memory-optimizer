"""The only executor of changes: background launch of own third-party jobs in gui/<uid>.

`mmo plan --apply` turns it off and `mmo rollback --apply` turns it on again. Both need the
token of a fresh preview. The order is fixed: journal, change, journal, check. The override
is changed, the running process is not: nothing is stopped or unloaded.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mmo.envelope import rfc3339
from mmo.history import ChangeJournal, LogWriteError
from mmo.plan import (
    ACTION_DISABLE_BACKGROUND_LAUNCH,
    ACTION_ENABLE_BACKGROUND_LAUNCH,
    recheck,
    state_fingerprint,
)
from mmo.runner import Runner

APPLY, ROLLBACK = "apply", "rollback"
TIMEOUT_CODE = 124  # mmo.runner: the command was cut off, its effect is unknown
# action of an item -> (launchctl subcommand, override expected afterwards)
OPERATIONS = {
    ACTION_DISABLE_BACKGROUND_LAUNCH: ("disable", "EXPLICIT_DISABLED"),
    ACTION_ENABLE_BACKGROUND_LAUNCH: ("enable", "EXPLICIT_ENABLED"),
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
    head = {"kind": kind, "transaction": transaction, "domain": plan["domain"], "build": build}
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
            }
            for item in items
        ],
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


def _attempted(job_ids: list[str], results: dict[str, Any]) -> list[str]:
    """Jobs of one apply run that mmo may have changed.

    A result with code 0 is a change. A timeout may be one. The first job without a result
    may be one after a crash; the jobs behind it were never reached.
    """
    found = []
    for identifier in job_ids:
        code = results.get(identifier)
        if code in (0, TIMEOUT_CODE) or identifier not in results:
            found.append(identifier)
        if code != 0:
            break
    return found


def own_disabled_jobs(journal_records: list[dict[str, Any]]) -> dict[str, str]:
    """job_id -> transaction for every job that mmo turned off and did not turn on again.

    Whether an uncertain change really happened is decided later by the current override.
    """
    runs: dict[str, list[str]] = {}
    results: dict[str, dict[str, Any]] = {}
    jobs: dict[str, str] = {}
    for record in journal_records:
        kind, phase = record.get("kind"), record.get("phase")
        transaction, identifier = str(record.get("transaction")), record.get("job_id")
        if kind == APPLY and phase == "intent" and isinstance(record.get("items"), list):
            runs[transaction] = [i["job_id"] for i in record["items"]
                                 if isinstance(i, dict) and isinstance(i.get("job_id"), str)]
        elif kind == APPLY and phase == "result" and isinstance(identifier, str):
            results.setdefault(transaction, {})[identifier] = record.get("returncode")
        elif kind == ROLLBACK and phase == "result" and record.get("returncode") == 0:
            for done in runs.values():  # a later apply of the same job opens a new run
                if identifier in done:
                    done.remove(identifier)
    for transaction, job_ids in runs.items():
        for identifier in _attempted(job_ids, results.get(transaction, {})):
            jobs[identifier] = transaction
    return jobs


def transactions(journal_records: list[dict[str, Any]]) -> set[str]:
    return {str(r["transaction"]) for r in journal_records if "transaction" in r}


def build_rollback(journal_records: list[dict[str, Any]], records: list[dict[str, Any]], *,
                   domain: str, labels: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Preview of the rollback: own unchanged transactions only, in the format of a plan."""
    own = own_disabled_jobs(journal_records)
    current = {job_id(r["domain"], r["label"]): r for r in records if r["domain"] == domain}
    items, excluded = [], []
    for identifier, transaction in own.items():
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
        else:
            items.append({
                "domain": domain,
                "label": label,
                "action": ACTION_ENABLE_BACKGROUND_LAUNCH,
                "transaction": transaction,
                "initial_state": {"override": record["override"], "loaded": record["loaded"],
                                  "running": record["running"]["state"]},
                "change": {"override": {"from": "EXPLICIT_DISABLED", "to": "EXPLICIT_ENABLED"},
                           "running_process": "not touched: the job starts at the next login or "
                                              "by its own trigger"},
                "state_fingerprint": state_fingerprint(record),
            })
    return {
        "dry_run": True,
        "apply_available": False,
        "apply_status": "NOTHING_TO_APPLY" if not items else "PREVIEW_ONLY",
        "confirmation": None,
        "domain": domain,
        "limitations": ["The override becomes EXPLICIT_ENABLED, not ABSENT as it was before: the "
                        "same effect, not an exact rollback. `mmo plan` will not list such a job "
                        "again."],
        "items": sorted(items, key=lambda i: i["label"]),
        "excluded": excluded,
    }

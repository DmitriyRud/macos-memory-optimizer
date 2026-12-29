"""Rollback undoes only our own certain changes; one change at a time (audit P0-3, P0-4).

launchctl is always a fake, the journal is always in a temporary directory.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import unittest
from collections.abc import Sequence
from typing import Any
from unittest.mock import patch

from helpers import FakeChanger, run_cli
from mmo.envelope import SCHEMA_VERSION
from mmo.executor import (
    DONE,
    INITIAL_STATE_NOT_RECORDED,
    RESULT_MISSING,
    RESULT_NOT_VERIFIED,
    RESULT_TIMEOUT,
    job_id,
    own_disabled_jobs,
)
from mmo.history import CHANGE_LOCK_NAME, ChangeJournal, JournalBusy, LogWriteError
from mmo.plan import ACTION_ENABLE_BACKGROUND_LAUNCH, identity_fingerprint, state_fingerprint
from mmo.redact import Redactor
from mmo.runner import Result
from test_apply import AGENTS, ApplyCase

GUI = "gui/501"
FIRST, SECOND = AGENTS
SECURE = "com.realvnc.vncserver"  # CRITICAL in the knowledge base on this build
OLD_RUN = "00000000-00000000000000000000"
SAMPLE_RUN = "00000000-0000000000000000000a"


class TimedOut(FakeChanger):
    """The command takes effect, but mmo is told that it was cut off."""

    def run(self, argv: Sequence[str]) -> Result:
        super().run(argv)
        return Result(124, "", "launchctl: timed out")


class OwnershipCase(ApplyCase):
    def rollback(self, *args: str) -> tuple[str, ...]:
        return ("rollback", "--journal", str(self.journal), *args)

    def preview(self) -> dict[str, Any]:
        code, env = self.run_mmo(*self.rollback())
        self.assertEqual(code, 0)
        reviewed = {r["label"] for r in env["data"]["manual_review"]}
        warned = "manual_review_required" in [w["code"] for w in env["warnings"]]
        self.assertEqual(warned, bool(reviewed))
        return env["data"]

    def undo(self, changer: FakeChanger | None = None) -> tuple[int, dict[str, Any]]:
        token = self.token(*self.rollback())
        return self.run_mmo(*self.rollback(), "--apply", "--yes", "--token", token,
                            changer=changer)

    def labels(self, data: dict[str, Any], key: str = "items") -> list[str]:
        # The user name inside a label is redacted in every output.
        return [i["label"].replace("[REDACTED]", "testuser") for i in data[key]]

    def reasons(self, data: dict[str, Any]) -> dict[str, str]:
        found = zip(self.labels(data, "manual_review"), data["manual_review"], strict=True)
        return {label: entry["reason"] for label, entry in found}

    def program(self, label: str, exe: str, team: str = "ABCDE12345") -> None:
        """Another program behind the same label."""
        self.fs.files[f"/Library/LaunchAgents/{label}.plist"] = {"Label": label, "Program": exe}
        self.state.codesign[exe] = f"Identifier=x\nTeamIdentifier={team}\n"

    def record(self, label: str) -> dict[str, Any]:
        _, env = self.run_mmo("explain", GUI, label)
        return env["data"]["service"]

    def disable_outside(self, label: str) -> None:
        self.state.print_disabled[GUI] = (
            f'\n\tdisabled services = {{\n\t\t"{label}" => disabled\n\t}}\n')

    def write_journal(self, label: str, codes: Sequence[int], identity: str | None) -> None:
        head = {"schema_version": SCHEMA_VERSION, "kind": "apply", "transaction": OLD_RUN}
        item = {"job_id": job_id(GUI, label), "label": label,
                "initial_state": {"override": "ABSENT"}, "identity_fingerprint": identity}
        records = [{**head, "phase": "intent", "items": [item]}]
        records += [{**head, "phase": "result", "job_id": item["job_id"], "returncode": c}
                    for c in codes]
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        self.journal.write_text("".join(json.dumps(r) + "\n" for r in records))


class Ownership(OwnershipCase):
    def test_changed_critical_job_is_never_restored_whatever_the_old_result(self):
        self.program(SECURE, "/opt/vnc/helper")
        self.disable_outside(SECURE)
        identity = identity_fingerprint(self.record(SECURE))
        self.assertEqual(self.record(SECURE)["protection"]["class"], "CRITICAL")
        for outcome, codes in {"success": [0], "timeout": [124], "no record": []}.items():
            for name, recorded in {"same": identity, "changed": "0" * 64, "none": None}.items():
                with self.subTest(outcome=outcome, identity=name):
                    self.write_journal(SECURE, codes, recorded)
                    data = self.preview()
                    self.assertEqual((data["items"], data["confirmation"]), ([], None))
                    self.assertEqual(self.labels(data, "manual_review"), [SECURE])
                    self.assertIn("launchctl enable", data["manual_review"][0]["message"])
        self.assertEqual(self.changer.calls, [])

    def test_protection_alone_is_enough_to_refuse(self):
        label = "com.jamf.agent"  # device management in the knowledge base
        self.program(label, "/opt/jamf/agent")
        self.disable_outside(label)
        for build, reason in (("25G342", "CRITICAL"), ("25G450", "NEEDS_VERIFICATION")):
            with self.subTest(build=build):
                self.state.build = build
                self.write_journal(label, [0], identity_fingerprint(self.record(label)))
                data = self.preview()
                self.assertEqual((data["items"], self.reasons(data)), ([], {label: reason}))
        self.write_journal(SECOND, [0], identity_fingerprint(self.record(SECOND)))
        self.disable_outside(SECOND)
        self.assertEqual(self.labels(self.preview()), [SECOND])  # the same journal, no protection

    def test_another_program_or_signer_under_the_label_goes_to_review(self):
        self.confirm(token=self.token())
        same = f"/opt/{SECOND}/helper"
        for name, exe, team in (("program", "/opt/other/helper", "ABCDE12345"),
                                ("signer", same, "ZZZZZ99999")):
            with self.subTest(changed=name):
                self.program(SECOND, exe, team)
                data = self.preview()
                self.assertEqual(self.labels(data), [FIRST])
                self.assertEqual(self.reasons(data), {SECOND: "IDENTITY_CHANGED"})
        self.program(SECOND, same)
        self.assertEqual(len(self.preview()["items"]), 2)

    def test_removed_definition_goes_to_review(self):
        self.confirm(token=self.token())
        del self.fs.files[f"/Library/LaunchAgents/{SECOND}.plist"]
        self.assertEqual(self.reasons(self.preview()), {SECOND: "IDENTITY_CHANGED"})

    def test_change_between_the_preview_and_the_rollback_is_refused(self):
        self.confirm(token=self.token())
        self.changer.calls.clear()
        token = self.token(*self.rollback())
        original, reads = self.state.handle, {"n": 0}

        def handle(argv: list[str]) -> Result | None:
            if argv[:2] == ["launchctl", "print-disabled"]:
                reads["n"] += 1
                if reads["n"] == 2:  # after the token was checked, before the change
                    self.program(SECOND, "/opt/other/helper")
            return original(argv)

        self.state.handle = handle
        before = self.journal.read_text()
        code, env = self.run_mmo(*self.rollback(), "--apply", "--yes", "--token", token)
        self.assertEqual((code, env["errors"][0]["code"]), (4, "protected_item"))
        self.assertIn("IDENTITY_CHANGED", env["errors"][0]["message"])
        self.assertEqual((self.changer.calls, self.journal.read_text()), ([], before))

    def test_older_journal_without_identity_goes_to_review(self):
        self.confirm(token=self.token())
        records = self.records()
        for item in records[0]["items"]:
            del item["identity_fingerprint"]
        self.journal.write_text("".join(json.dumps(r) + "\n" for r in records))
        self.assertEqual(set(self.reasons(self.preview()).values()), {"IDENTITY_NOT_RECORDED"})

    def test_identity_does_not_depend_on_the_state(self):
        before = self.record(SECOND)
        self.disable_outside(SECOND)
        after = self.record(SECOND)
        self.assertNotEqual(state_fingerprint(before), state_fingerprint(after))
        self.assertEqual(identity_fingerprint(before), identity_fingerprint(after))


class FullCycle(OwnershipCase):
    """P0-4: apply, check and rollback on a fake launchctl. The live system stays untouched."""

    def test_apply_check_and_rollback(self):
        code, env = self.confirm(token=self.token())
        self.assertEqual((code, env["data"]["verification"]["verified"]), (0, True))
        self.assertEqual([self.record(a)["override"] for a in AGENTS], ["EXPLICIT_DISABLED"] * 2)
        journal = self.records()
        self.assertEqual([len(i["identity_fingerprint"]) for i in journal[0]["items"]], [64, 64])
        self.assertEqual([(j["state"], j["confirmed"]) for j in journal[-1]["jobs"]],
                         [("changed", True)] * 2)
        self.assertEqual({c.outcome for c in own_disabled_jobs(journal).values()}, {DONE})

        code, env = self.undo()
        self.assertEqual((code, env["data"]["verification"]),
                         (0, {"verified": True, "problems": []}))
        self.assertEqual((env["data"]["changed"], env["data"]["manual_review"]), (2, []))
        self.assertEqual([self.record(a)["override"] for a in AGENTS], ["EXPLICIT_ENABLED"] * 2)
        self.assertEqual(own_disabled_jobs(self.records()), {})
        self.assertEqual(self.changer.calls, [
            ["launchctl", verb, f"{GUI}/{label}"]
            for verb in ("disable", "enable") for label in AGENTS])

    def test_timeout_is_checked_by_hand_even_when_the_job_is_off(self):
        code, env = self.confirm(token=self.token(), changer=TimedOut(self.state))
        self.assertEqual((code, env["data"]["changed"]), (5, 0))
        self.assertFalse(env["data"]["verification"]["verified"])
        self.assertEqual([i["state"] for i in env["data"]["items"]], ["failed", "not_attempted"])
        data = self.preview()
        self.assertEqual((data["items"], self.reasons(data)), ([], {FIRST: RESULT_TIMEOUT}))

    def test_timeout_without_effect_leaves_nothing_to_do(self):
        self.confirm(token=self.token(), changer=FakeChanger(self.state, codes=[124]))
        data = self.preview()
        self.assertEqual((data["items"], data["manual_review"]), ([], []))
        self.assertEqual([e["reason"] for e in data["excluded"]], ["NOT_DISABLED_NOW"])

    def test_crash_during_the_second_change(self):
        case = self

        class Crash(FakeChanger):
            def run(self, argv: Sequence[str]) -> Result:
                result = super().run(argv)
                if len(self.calls) == 2:
                    raise KeyboardInterrupt
                case.assertEqual(result.returncode, 0)
                return result

        code, env = self.confirm(token=self.token(), changer=Crash(self.state))
        self.assertEqual((code, env["errors"][0]["code"]), (5, "interrupted"))
        data = self.preview()
        self.assertEqual(self.labels(data), [FIRST])
        self.assertEqual(self.reasons(data), {SECOND: RESULT_MISSING})
        self.assertEqual(self.undo()[1]["data"]["changed"], 1)  # the lock went with the run
        self.assertEqual(self.reasons(self.preview()), {SECOND: RESULT_MISSING})

    def test_lost_result_record_goes_to_review(self):
        real, calls = ChangeJournal.append, {"n": 0}

        def append(journal: ChangeJournal, record: dict[str, Any]) -> None:
            calls["n"] += 1
            if calls["n"] > 1:
                raise LogWriteError("disk full")
            real(journal, record)

        with patch.object(ChangeJournal, "append", append):
            code, env = self.confirm(token=self.token())
        self.assertEqual((code, env["errors"][0]["code"]), (3, "log_write_failed"))
        self.assertEqual(self.reasons(self.preview()), {FIRST: RESULT_MISSING})

    def test_success_that_the_check_did_not_see_goes_to_review(self):
        class Silent(FakeChanger):
            def run(self, argv: Sequence[str]) -> Result:
                self.calls.append(list(argv))
                return Result(0, "", "")

        code, env = self.confirm(token=self.token(), changer=Silent(self.state))
        self.assertEqual((code, env["data"]["verification"]["verified"]), (3, False))
        self.disable_outside(SECOND)  # later, by someone else
        self.assertEqual(self.reasons(self.preview()), {SECOND: RESULT_NOT_VERIFIED})

    def test_failed_rollback_can_be_repeated(self):
        self.confirm(token=self.token())
        code, env = self.undo(changer=FakeChanger(self.state, codes=[1]))
        self.assertEqual((code, env["data"]["changed"]), (5, 0))
        self.clock.now += 1
        code, env = self.undo()
        self.assertEqual((code, env["data"]["changed"]), (0, 2))

    def test_a_newer_run_replaces_the_older_one(self):
        self.confirm(token=self.token())
        # Someone removed both overrides; then a second run was cut off at the first job.
        self.state.print_disabled[GUI] = "\n\tdisabled services = {\n\t}\n"
        self.clock.now += 1
        self.confirm(token=self.token(), changer=FakeChanger(self.state, codes=[1]))
        self.disable_outside(SECOND)  # not by us: our own change of it was undone before
        data = self.preview()
        self.assertEqual((data["items"], data["manual_review"]), ([], []))

    def test_text_names_the_jobs_to_check(self):
        self.confirm(token=self.token(), changer=TimedOut(self.state))
        _, out, _, _ = run_cli(list(self.rollback()), self.state, fs=self.fs, clock=self.clock)
        self.assertIn("check by hand", out)
        self.assertIn(RESULT_TIMEOUT, out)


class Lock(OwnershipCase):
    HOLDER = ("import fcntl, os, sys\n"
              "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
              "fcntl.flock(fd, fcntl.LOCK_EX)\n"
              "print('locked', flush=True)\n"
              "sys.stdin.read()\n")

    def test_another_process_with_the_lock_stops_apply_and_rollback(self):
        self.confirm(token=self.token())
        self.changer.calls.clear()
        written = self.journal.read_text()
        self.state.print_disabled[GUI] = (
            f'\n\tdisabled services = {{\n\t\t"{FIRST}" => disabled\n\t}}\n')
        lock = self.journal.parent / CHANGE_LOCK_NAME
        self.assertEqual(stat.S_IMODE(os.stat(lock).st_mode), 0o600)
        self.clock.now += 1
        apply_token, undo_token = self.token(), self.token(*self.rollback())
        with subprocess.Popen(  # noqa: S603 - our own interpreter and a constant script
            [sys.executable, "-c", self.HOLDER, str(lock)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ) as other:
            assert other.stdin is not None and other.stdout is not None
            self.assertEqual(other.stdout.readline().strip(), "locked")
            for args, token in ((("plan",), apply_token), (self.rollback(), undo_token)):
                journal = () if args[0] == "rollback" else ("--journal", str(self.journal))
                with self.subTest(command=args[0]):
                    code, env = self.run_mmo(*args, "--apply", "--yes", "--token", token, *journal)
                    self.assertEqual((code, env["errors"][0]["code"]), (4, "change_in_progress"))
            self.assertEqual((self.changer.calls, self.journal.read_text()), ([], written))
            # A preview changes nothing and does not need the lock.
            self.assertEqual(self.run_mmo(*self.rollback())[0], 0)
            other.stdin.close()
            other.wait(timeout=10)
        # The lock file stays, the lock itself is gone with its process.
        code, _ = self.confirm(token=apply_token)
        self.assertEqual((code, len(self.changer.calls)), (0, 1))

    def test_second_run_during_the_change_is_refused(self):
        case, seen = self, []

        class Nested(FakeChanger):
            def run(self, argv: Sequence[str]) -> Result:
                if not seen:
                    seen.append(None)
                    other = FakeChanger(self.state)
                    token = case.token()  # a valid preview of the same state
                    code, env = case.confirm(token=token, changer=other)
                    seen.append((code, env["errors"][0]["code"], other.calls))
                return super().run(argv)

        code, env = self.confirm(token=self.token(), changer=Nested(self.state))
        self.assertEqual((code, env["data"]["changed"]), (0, 2))
        self.assertEqual(seen[1], (4, "change_in_progress", []))
        self.assertEqual([r["phase"] for r in self.records()],
                         ["intent", "result", "result", "verify"])

    def test_token_used_while_this_run_was_waiting_is_seen_under_the_lock(self):
        token, real = self.token(), ChangeJournal.lock

        def lock(journal: ChangeJournal) -> Any:
            # The other run finished between the check of the token and the lock.
            journal.append({"kind": "apply", "phase": "intent", "transaction": token, "items": []})
            return real(journal)

        with patch.object(ChangeJournal, "lock", lock):
            code, env = self.confirm(token=token)
        self.assertEqual((code, env["errors"][0]["code"]), (4, "token_already_used"))
        self.assertEqual(self.changer.calls, [])

    def test_lock_covers_every_journal_of_the_directory(self):
        folder = self.journal.parent
        redactor = Redactor("/Users/testuser", "testuser")
        one, two = (ChangeJournal(folder / name, redactor) for name in ("a.jsonl", "b.jsonl"))
        with one.lock(), self.assertRaises(JournalBusy), two.lock():
            self.fail("two changes at a time")
        with two.lock():
            pass

    def test_lock_that_cannot_be_taken_changes_nothing(self):
        self.journal.parent.mkdir(parents=True)
        target = self.journal.parent / "elsewhere"
        (self.journal.parent / CHANGE_LOCK_NAME).symlink_to(target)
        code, env = self.confirm(token=self.token())
        self.assertEqual((code, env["errors"][0]["code"]), (5, "log_write_failed"))
        self.assertEqual(self.changer.calls, [])
        self.assertFalse(target.exists())


class InitialStateRollback(OwnershipCase):
    """Rollback chooses the action from the recorded initial_state.override."""

    def write_items(self, items: list[dict[str, Any]]) -> None:
        head = {"schema_version": SCHEMA_VERSION, "kind": "apply", "transaction": SAMPLE_RUN}
        records = [{**head, "phase": "intent", "items": items}]
        records += [{**head, "phase": "result", "job_id": i["job_id"], "returncode": 0}
                    for i in items]
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        self.journal.write_text("".join(json.dumps(r) + "\n" for r in records))

    def test_absent_apply_then_rollback_calls_enable_and_records_journal(self):
        self.assertEqual([self.record(a)["override"] for a in AGENTS], ["ABSENT"] * 2)
        code, env = self.confirm(token=self.token())
        self.assertEqual((code, env["data"]["verification"]["verified"]), (0, True))
        own = own_disabled_jobs(self.records())
        self.assertEqual({c.initial_override for c in own.values()}, {"ABSENT"})

        self.changer.calls.clear()
        code, env = self.undo()
        self.assertEqual((code, env["data"]["changed"], env["data"]["manual_review"]), (0, 2, []))
        self.assertEqual(env["data"]["verification"], {"verified": True, "problems": []})
        self.assertEqual(self.changer.calls,
                         [["launchctl", "enable", f"{GUI}/{label}"] for label in AGENTS])
        records = self.records()
        self.assertEqual(
            [(r["kind"], r["phase"]) for r in records],
            [("apply", "intent"), ("apply", "result"), ("apply", "result"), ("apply", "verify"),
             ("rollback", "intent"), ("rollback", "result"), ("rollback", "result"),
             ("rollback", "verify")],
        )
        self.assertTrue(records[-1]["verified"])
        self.assertEqual([(j["state"], j["confirmed"]) for j in records[-1]["jobs"]],
                         [("changed", True)] * 2)
        self.assertEqual(own_disabled_jobs(records), {})

    def test_explicit_enabled_initial_state_restores_via_enable(self):
        identity = identity_fingerprint(self.record(SECOND))
        self.disable_outside(SECOND)
        self.write_items([{
            "job_id": job_id(GUI, SECOND),
            "label": SECOND,
            "initial_state": {"override": "EXPLICIT_ENABLED"},
            "identity_fingerprint": identity,
        }])
        own = own_disabled_jobs(self.records())
        self.assertEqual(own[job_id(GUI, SECOND)].initial_override, "EXPLICIT_ENABLED")

        data = self.preview()
        self.assertEqual((self.labels(data), data["manual_review"]), ([SECOND], []))
        self.assertEqual(data["items"][0]["action"], ACTION_ENABLE_BACKGROUND_LAUNCH)
        self.assertEqual(data["items"][0]["change"]["override"],
                         {"from": "EXPLICIT_DISABLED", "to": "EXPLICIT_ENABLED"})

        code, env = self.undo()
        self.assertEqual((code, env["data"]["changed"]), (0, 1))
        self.assertEqual(env["data"]["verification"], {"verified": True, "problems": []})
        self.assertEqual(self.changer.calls, [["launchctl", "enable", f"{GUI}/{SECOND}"]])
        self.assertEqual(self.record(SECOND)["override"], "EXPLICIT_ENABLED")
        self.assertEqual(own_disabled_jobs(self.records()), {})

    def test_explicit_disabled_initial_state_makes_no_changes(self):
        identity = identity_fingerprint(self.record(SECOND))
        self.disable_outside(SECOND)
        self.write_items([{
            "job_id": job_id(GUI, SECOND),
            "label": SECOND,
            "initial_state": {"override": "EXPLICIT_DISABLED"},
            "identity_fingerprint": identity,
        }])
        own = own_disabled_jobs(self.records())
        self.assertEqual(own[job_id(GUI, SECOND)].initial_override, "EXPLICIT_DISABLED")

        data = self.preview()
        self.assertEqual((data["items"], data["manual_review"], data["confirmation"]),
                         ([], [], None))
        self.assertEqual(data["apply_status"], "NOTHING_TO_APPLY")
        self.assertEqual(data["excluded"],
                         [{"domain": GUI, "label": SECOND, "reason": "ALREADY_IN_INITIAL_STATE"}])

        code, _ = self.run_mmo(*self.rollback(), "--apply", "--yes", "--token", SAMPLE_RUN)
        self.assertEqual(code, 4)
        self.assertEqual(self.changer.calls, [])
        self.assertEqual(self.record(SECOND)["override"], "EXPLICIT_DISABLED")

    def test_missing_or_corrupt_initial_state_goes_to_manual_review(self):
        identity = identity_fingerprint(self.record(SECOND))
        self.disable_outside(SECOND)
        cases: dict[str, dict[str, Any]] = {
            "missing_key": {},
            "empty_dict": {"initial_state": {}},
            "none_override": {"initial_state": {"override": None}},
            "wrong_type": {"initial_state": "ABSENT"},
            "unknown_override": {"initial_state": {"override": "UNKNOWN"}},
        }
        for name, extra in cases.items():
            with self.subTest(case=name):
                self.changer.calls.clear()
                self.write_items([{
                    "job_id": job_id(GUI, SECOND),
                    "label": SECOND,
                    "identity_fingerprint": identity,
                    **extra,
                }])
                data = self.preview()
                self.assertEqual((data["items"], data["confirmation"]), ([], None))
                self.assertEqual(data["apply_status"], "NOTHING_TO_APPLY")
                self.assertEqual(self.reasons(data), {SECOND: INITIAL_STATE_NOT_RECORDED})
                self.assertIn("override", data["manual_review"][0]["message"])
                code, _ = self.run_mmo(*self.rollback(), "--apply", "--yes", "--token", SAMPLE_RUN)
                self.assertEqual(code, 4)
                self.assertEqual(self.changer.calls, [])

    def test_mixed_initial_states_only_enables_jobs_that_differ(self):
        helper = "com.vendor.helper"
        self.program(helper, f"/opt/{helper}/helper")
        helper_id = identity_fingerprint(self.record(helper))
        second_id = identity_fingerprint(self.record(SECOND))
        self.state.print_disabled[GUI] = (
            f'\n\tdisabled services = {{\n\t\t"{helper}" => disabled\n'
            f'\t\t"{SECOND}" => disabled\n\t}}\n')
        self.write_items([
            {
                "job_id": job_id(GUI, helper),
                "label": helper,
                "initial_state": {"override": "EXPLICIT_ENABLED"},
                "identity_fingerprint": helper_id,
            },
            {
                "job_id": job_id(GUI, SECOND),
                "label": SECOND,
                "initial_state": {"override": "EXPLICIT_DISABLED"},
                "identity_fingerprint": second_id,
            },
        ])
        data = self.preview()
        self.assertEqual((self.labels(data), data["manual_review"]), ([helper], []))
        self.assertEqual(data["excluded"],
                         [{"domain": GUI, "label": SECOND, "reason": "ALREADY_IN_INITIAL_STATE"}])

        code, env = self.undo()
        self.assertEqual((code, env["data"]["changed"]), (0, 1))
        self.assertEqual(self.changer.calls, [["launchctl", "enable", f"{GUI}/{helper}"]])
        self.assertEqual(self.record(helper)["override"], "EXPLICIT_ENABLED")
        self.assertEqual(self.record(SECOND)["override"], "EXPLICIT_DISABLED")


if __name__ == "__main__":
    unittest.main()

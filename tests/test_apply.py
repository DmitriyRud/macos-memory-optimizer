"""`plan --apply` and `rollback`: confirmation, protections, journal. launchctl is a fake."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from helpers import (
    FAKE_HOME,
    ROOT,
    FakeChanger,
    FakeClock,
    FakeFS,
    SystemState,
    parse_stdout,
    run_cli,
)
from mmo.executor import DONE, RESULT_NOT_VERIFIED, own_disabled_jobs, transactions
from mmo.history import ChangeJournal, mask_token, transaction_id
from mmo.plan import ACTION_DISABLE_BACKGROUND_LAUNCH, TOKEN_TTL_S, forbidden_items
from mmo.redact import Redactor
from mmo.runner import LaunchctlChanger, PolicyViolation, check_argv, check_change_argv

AGENTS = ("com.testuser.agent", "com.vendor.updater")
REMOTE = "com.teamviewer.teamviewer"
OWN = "local.mmo.collect"


class ApplyCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = Path(tmp.name) / "state" / "changes.jsonl"
        self.clock = FakeClock()
        self.state = SystemState()
        self.state.build = "25G450"
        files = {}
        for label in (*AGENTS, REMOTE, OWN):
            exe = f"/opt/{label}/helper"
            files[f"/Library/LaunchAgents/{label}.plist"] = {"Label": label, "Program": exe}
            self.state.codesign[exe] = "Identifier=x\nTeamIdentifier=ABCDE12345\n"
        self.fs = FakeFS(files)
        self.changer = FakeChanger(self.state)

    def run_mmo(self, *args: str, changer: FakeChanger | None = None
                ) -> tuple[int, dict[str, Any]]:
        code, out, _, runner = run_cli([*args, "--json"], self.state, fs=self.fs,
                                       clock=self.clock, changer=changer or self.changer)
        self.assertEqual(runner.forbidden_calls(), [])  # reads never go through a change
        return code, parse_stdout(out)

    def token(self, *args: str) -> str:
        return self.run_mmo(*(args or ("plan",)))[1]["data"]["confirmation"]["token"]

    def confirm(self, *args: str, token: str, changer: FakeChanger | None = None
                ) -> tuple[int, dict[str, Any]]:
        return self.run_mmo(*(args or ("plan",)), "--apply", "--yes", "--token", token,
                            "--journal", str(self.journal), changer=changer)

    def records(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.journal.read_text().splitlines()]

    def assert_refused(self, result: tuple[int, dict[str, Any]], code: str) -> None:
        self.assertEqual((result[0], result[1]["status"]), (4, "refused"))
        self.assertEqual(result[1]["errors"][0]["code"], code)
        self.assertEqual(self.changer.calls, [])
        self.assertFalse(self.journal.exists())


class Preview(ApplyCase):
    def test_default_is_a_preview_with_a_token_and_changes_nothing(self):
        for args in (("plan",), ("plan", "--dry-run")):
            code, env = self.run_mmo(*args)
            data = env["data"]
            self.assertEqual((code, data["dry_run"], data["apply_available"]), (0, True, True))
            self.assertEqual(data["apply_status"], "CONFIRMATION_REQUIRED")
            self.assertEqual(data["confirmation"]["valid_s"], TOKEN_TTL_S)
            reasons = {e["label"]: e["reason"] for e in data["excluded"]}
            self.assertEqual(reasons, {REMOTE: "NEEDS_VERIFICATION", OWN: "OWN_SERVICE"})
        self.assertEqual(self.changer.calls, [])

    def test_no_token_when_nothing_can_be_applied(self):
        for change, status in (
            (lambda: setattr(self.state, "build", "26A001"), "BUILD_NOT_VERIFIED"),
            (lambda: self.state.print_domain.pop("gui/501"), "INVENTORY_INCOMPLETE"),
        ):
            self.setUp()
            change()
            _, env = self.run_mmo("plan")
            self.assertEqual(env["data"]["apply_status"], status)
            self.assertIsNone(env["data"]["confirmation"])
        self.setUp()
        _, env = self.run_mmo("plan", "--keep", AGENTS[0], "--keep", AGENTS[1])
        self.assertEqual(env["data"]["apply_status"], "NOTHING_TO_APPLY")

    def test_text_shows_how_to_confirm(self):
        _, out, _, _ = run_cli(["plan"], self.state, fs=self.fs, clock=self.clock)
        self.assertIn("DRY RUN: nothing was changed", out)
        self.assertIn(f"--apply --yes --token {self.token()}", out)


class Apply(ApplyCase):
    def test_only_the_autostart_of_the_planned_jobs_is_turned_off(self):
        code, env = self.confirm(token=self.token())
        data = env["data"]
        self.assertEqual((code, data["changed"], data["dry_run"]), (0, 2, False))
        self.assertEqual({i["state"] for i in data["items"]}, {"changed"})
        self.assertEqual(data["verification"], {"verified": True, "problems": []})
        self.assertEqual(self.changer.calls,
                         [["launchctl", "disable", f"gui/501/{label}"] for label in AGENTS])

    def test_journal_is_written_before_the_change_and_hides_the_user_name(self):
        seen: list[int] = []

        class Watching(FakeChanger):
            def run(inner, argv: Sequence[str]):  # noqa: N805
                seen.append(len(self.records()))
                return super().run(argv)

        self.confirm(token=self.token(), changer=Watching(self.state))
        self.assertEqual(seen, [1, 2])  # the intent, then the result of the first job
        phases = [(r["kind"], r["phase"]) for r in self.records()]
        self.assertEqual(phases, [("apply", "intent"), ("apply", "result"), ("apply", "result"),
                                  ("apply", "verify")])
        self.assertNotIn("testuser", self.journal.read_text())
        self.assertEqual(stat.S_IMODE(os.stat(self.journal).st_mode), 0o600)

    def test_unwritable_journal_stops_before_any_change(self):
        token = self.token()
        self.journal.parent.parent.joinpath("state").write_text("a file, not a directory")
        code, env = self.confirm(token=token)
        self.assertEqual((code, env["errors"][0]["code"]), (5, "log_write_failed"))
        self.assertEqual(self.changer.calls, [])

    def test_failure_stops_the_run_and_is_reported(self):
        token = self.token()
        changer = FakeChanger(self.state, codes=[1])
        code, env = self.confirm(token=token, changer=changer)
        self.assertEqual((code, env["data"]["changed"]), (5, 0))
        self.assertEqual([i["state"] for i in env["data"]["items"]], ["failed", "not_attempted"])
        self.assertEqual(len(changer.calls), 1)
        self.clock.now += 1
        changer = FakeChanger(self.state, codes=[0, 1])
        code, env = self.confirm(token=self.token(), changer=changer)
        self.assertEqual((code, env["status"], env["data"]["changed"]), (3, "partial", 1))
        self.assertTrue(env["data"]["verification"]["verified"])

    def test_change_without_effect_is_not_reported_as_done(self):
        class Silent(FakeChanger):
            def run(inner, argv: Sequence[str]):  # noqa: N805
                inner.state = SystemState()  # exit code 0, but the real state stays
                return super().run(argv)

        code, env = self.confirm(token=self.token(), changer=Silent(self.state))
        self.assertEqual((code, env["data"]["verification"]["verified"]), (3, False))
        self.assertIn("change_not_verified", [w["code"] for w in env["warnings"]])


class Refusals(ApplyCase):
    def test_apply_needs_yes_token_and_journal(self):
        token, journal = self.token(), str(self.journal)
        for args in ([], ["--yes"], ["--token", token], ["--yes", "--journal", journal]):
            self.assert_refused(self.run_mmo("plan", "--apply", *args), "confirmation_required")
        for args in (["--apply", "--yes", "--token", token],  # no journal
                     ["--apply", "--dry-run"], ["--yes"], ["--token", token],
                     ["--apply", "--yes", "--token", token, "--journal", str(ROOT / "x.jsonl")]):
            self.assertEqual(self.run_mmo("plan", *args)[0], 2, args)
        self.assertEqual(self.changer.calls, [])

    def test_wrong_old_or_foreign_token(self):
        token = self.token()
        garbage = "x"
        self.assert_refused(self.confirm(token=garbage), "token_invalid")
        forged = token[:-1] + ("0" if token[-1] != "0" else "1")
        self.assert_refused(self.confirm(token=forged), "token_mismatch")
        # The token stands for the plan that was shown, with its --keep.
        self.assert_refused(self.confirm("plan", "--keep", AGENTS[0], token=token),
                            "token_mismatch")
        self.clock.now += TOKEN_TTL_S + 1
        self.assert_refused(self.confirm(token=token), "token_expired")

    def test_state_changed_after_the_preview(self):
        token = self.token()
        self.state.print_domain["gui/501"] = (
            f"gui/501 = {{\n\tservices = {{\n\t\t     900      - \t{AGENTS[0]}\n\t}}\n}}\n")
        self.assert_refused(self.confirm(token=token), "token_mismatch")

    def test_state_changed_between_the_two_inventories(self):
        enabled = f'\n\tdisabled services = {{\n\t\t"{AGENTS[0]}" => enabled\n\t}}\n'
        started = f"gui/501 = {{\n\tservices = {{\n\t\t  900   - \t{AGENTS[0]}\n\t}}\n}}\n"
        for name, text, code in (("print_disabled", enabled, "protected_item"),
                                 ("print_domain", started, "state_changed")):
            self.setUp()
            token = self.token()
            original, reads = self.state.handle, {"n": 0}

            def handle(argv, original=original, reads=reads, name=name, text=text):
                if argv[:2] == ["launchctl", "print-disabled"]:
                    reads["n"] += 1
                    if reads["n"] == 2:
                        getattr(self.state, name)["gui/501"] = text
                return original(argv)

            self.state.handle = handle
            with self.subTest(changed=name):
                self.assert_refused(self.confirm(token=token), code)

    def test_one_token_confirms_one_run(self):
        token = self.token()
        self.confirm(token=token, changer=FakeChanger(self.state, codes=[1]))
        code, env = self.confirm(token=token)
        self.assertEqual((code, env["errors"][0]["code"]), (4, "token_already_used"))
        self.assertEqual(self.changer.calls, [])

    def test_unverified_build_is_read_only(self):
        token = self.token()
        self.state.build = "26A001"
        self.assert_refused(self.confirm(token=token), "unverified_build")

    def test_protected_jobs_are_checked_again_whatever_the_plan_says(self):
        def record(label: str, exe: str = "/opt/x", **extra: Any) -> dict[str, Any]:
            return {"domain": "gui/501", "label": label, "override": "ABSENT",
                    "identity": {"executable_path": exe}, "effective_policy": "ENABLED_BY_DEFAULT",
                    "definition": {"source_class": "LOCAL"},
                    "protection": {"class": "UNPROTECTED"}, **extra}

        records = [
            record("com.realvnc.vncserver"), record(OWN), record("com.anydesk.x"),
            record("com.innocent.name", "/Applications/TeamViewer.app/Contents/MacOS/TeamViewer"),
            record("com.guarded", protection={"class": "CRITICAL"}), record("com.kept"),
            record("com.fine"),
        ]
        items = [{"domain": "gui/501", "label": r["label"],
                  "action": ACTION_DISABLE_BACKGROUND_LAUNCH} for r in records]
        items += [{**items[-1], "label": "com.gone"}, {**items[-1], "action": "BOOTOUT"}]
        found = [(f["label"], f["reason"])
                 for f in forbidden_items(items, records, frozenset({"com.kept"}))]
        self.assertEqual(found, [
            ("com.realvnc.vncserver", "REMOTE_ACCESS"), (OWN, "OWN_SERVICE"),
            ("com.anydesk.x", "REMOTE_ACCESS"), ("com.innocent.name", "REMOTE_ACCESS"),
            ("com.guarded", "CRITICAL"), ("com.kept", "USER_KEEP"), ("com.gone", "NOT_FOUND"),
            ("com.fine", "UNSUPPORTED_ACTION")])


class Rollback(ApplyCase):
    def rollback(self, *args: str) -> tuple[str, ...]:
        return ("rollback", "--journal", str(self.journal), *args)

    def confirm_rollback(self, *args: str) -> tuple[int, dict[str, Any]]:
        token = self.token(*self.rollback(*args))
        return self.run_mmo(*self.rollback(*args), "--apply", "--yes", "--token", token)

    def test_preview_then_apply_turns_the_jobs_on_again(self):
        self.confirm(token=self.token())
        self.changer.calls.clear()
        code, env = self.run_mmo(*self.rollback())
        self.assertEqual((code, env["command"], env["data"]["dry_run"]), (0, "rollback", True))
        self.assertEqual(len(env["data"]["items"]), 2)
        self.assertEqual(self.changer.calls, [])
        code, env = self.confirm_rollback()
        self.assertEqual((code, env["data"]["changed"]), (0, 2))
        self.assertEqual(self.changer.calls,
                         [["launchctl", "enable", f"gui/501/{label}"] for label in AGENTS])
        # Nothing is left to roll back, and an enabled override is never planned again.
        self.assertEqual(self.run_mmo(*self.rollback())[1]["data"]["items"], [])
        self.assertEqual(self.run_mmo("plan")[1]["data"]["items"], [])

    def test_one_label_only(self):
        self.confirm(token=self.token())
        self.changer.calls.clear()
        self.confirm_rollback("--label", AGENTS[1])
        self.assertEqual(self.changer.calls, [["launchctl", "enable", f"gui/501/{AGENTS[1]}"]])
        left = self.run_mmo(*self.rollback())[1]["data"]["items"]
        self.assertEqual([i["label"] for i in left], ["com.[REDACTED].agent"])

    def test_foreign_overrides_are_never_rolled_back(self):
        self.confirm(token=self.token())
        self.state.print_disabled["gui/501"] = (
            f'\n\tdisabled services = {{\n\t\t"{AGENTS[0]}" => enabled\n'
            f'\t\t"{AGENTS[1]}" => disabled\n\t\t"com.foreign" => disabled\n\t}}\n')
        data = self.run_mmo(*self.rollback())[1]["data"]
        self.assertEqual([i["label"] for i in data["items"]], [AGENTS[1]])
        self.assertEqual([e["reason"] for e in data["excluded"]], ["NOT_DISABLED_NOW"])

    def test_plan_token_does_not_confirm_a_rollback(self):
        self.confirm(token=self.token())
        self.changer.calls.clear()
        plan_token = self.token(*self.rollback()).split("-")[0] + "-" + "0" * 20
        code, env = self.run_mmo(*self.rollback(), "--apply", "--yes", "--token", plan_token)
        self.assertEqual((code, env["errors"][0]["code"]), (4, "token_mismatch"))
        self.assertEqual(self.changer.calls, [])

    def test_journal_is_required_and_a_torn_line_is_survived(self):
        self.assertEqual(self.run_mmo("rollback")[0], 2)
        self.assertEqual(self.run_mmo(*self.rollback())[0], 2)
        self.confirm(token=self.token())
        with self.journal.open("a") as fh:
            fh.write('{"schema_version": 1, "kind": "app')
        code, env = self.confirm_rollback()
        self.assertEqual((code, env["data"]["changed"]), (0, 2))
        self.assertIn("journal_lines_skipped", [w["code"] for w in env["warnings"]])
        self.assertEqual(self.records_after_torn_line(), "verify")

    def records_after_torn_line(self) -> str:
        return json.loads(self.journal.read_text().splitlines()[-1])["phase"]


class JournalReading(unittest.TestCase):
    def test_only_reached_jobs_of_a_run_belong_to_mmo(self):
        def run(*codes: int, kind: str = "apply", tx: str = "t") -> list[dict[str, Any]]:
            ids = ["a", "b", "c"]
            intent = {"kind": kind, "phase": "intent", "transaction": tx,
                      "items": [{"job_id": i} for i in ids]}
            return [intent, *({"kind": kind, "phase": "result", "transaction": tx, "job_id": i,
                               "returncode": c} for i, c in zip(ids, codes, strict=False))]

        for records, expected in (
            (run(0, 0, 0), {"a", "b", "c"}),
            (run(0, 1), {"a"}),           # stopped at b
            (run(0, 124), {"a", "b"}),    # b timed out: the override will tell
            (run(0), {"a", "b"}),         # crash while changing b
            (run(), {"a"}),
            (run(0, 0, 0) + run(0, kind="rollback", tx="r"), {"b", "c"}),
            (run(0, 0, 0) + run(0, kind="rollback", tx="r") + run(0, 1, tx="u"), {"a", "b", "c"}),
            ([{"kind": "apply", "phase": "intent", "items": "x"}, {}], set()),
        ):
            self.assertEqual(set(own_disabled_jobs(records)), expected, records)


class ChangeAllowlist(unittest.TestCase):
    def test_only_disable_and_enable_of_own_third_party_jobs(self):
        for sub in ("disable", "enable"):
            check_change_argv(["launchctl", sub, "gui/501/com.vendor.x"], 501)
            with self.assertRaises(PolicyViolation):
                check_argv(["launchctl", sub, "gui/501/com.vendor.x"])  # the reader never may
        for argv in (
            ["launchctl", "bootout", "gui/501/com.x"],
            ["launchctl", "disable", "system/com.x"],
            ["launchctl", "disable", "user/501/com.x"],
            ["launchctl", "disable", "gui/502/com.x"],
            ["launchctl", "disable", "gui/501"],
            ["launchctl", "disable", "gui/501/com.x; true"],
            ["launchctl", "disable", "gui/501/com.apple.Dock.agent"],
            ["launchctl", "disable", "gui/501/com.x", "gui/501/com.y"],
            ["sudo", "launchctl", "disable", "gui/501/com.x"],
            ["launchctl", "print", "gui/501"],
        ):
            with self.subTest(argv=argv), self.assertRaises(PolicyViolation):
                check_change_argv(argv, 501)
        with self.assertRaises(PolicyViolation):
            check_change_argv(["launchctl", "disable", "gui/0/com.x"], 0)

    def test_real_changer_checks_before_it_starts_anything(self):
        for argv in (["launchctl", "bootout", "gui/501/com.x"], ["launchctl", "disable", "system"]):
            with self.assertRaises(PolicyViolation):
                LaunchctlChanger().run(argv)

    def test_home_is_never_the_default_journal(self):
        code, out, _, _ = run_cli(["plan", "--apply", "--yes", "--token", "x", "--json"])
        self.assertEqual((code, parse_stdout(out)["errors"][0]["code"]), (2, "invalid_arguments"))
        self.assertFalse(Path(FAKE_HOME).exists())


class JournalTokenMasking(ApplyCase):
    SAMPLE_RUN = "00000000-0000000000000000000a"
    SAMPLE_RUN_SAME_MASK = "000000000-0000000000000000000a"

    def test_mask_token_formats_and_idempotency(self):
        self.assertEqual(mask_token(self.SAMPLE_RUN), "0000\u2026000a")
        self.assertEqual(mask_token("123456789"), "1234\u20266789")
        for short in ("12345678", "1234567", "1234", ""):
            self.assertEqual(mask_token(short), "****")
        self.assertEqual(mask_token("0000\u2026000a"), "0000\u2026000a")
        self.assertEqual(mask_token("****"), "****")

    def test_apply_and_rollback_never_write_full_token_to_journal(self):
        apply_token = self.token()
        code, env = self.confirm(token=apply_token)
        self.assertEqual((code, env["data"]["changed"]), (0, 2))

        apply_records = self.records()
        self.assertEqual(len(apply_records), 4)
        self.assertEqual({c.outcome for c in own_disabled_jobs(apply_records).values()}, {DONE})

        rollback_args = ("rollback", "--journal", str(self.journal))
        rollback_token = self.token(*rollback_args)
        code, env = self.run_mmo(*rollback_args, "--apply", "--yes", "--token", rollback_token)
        self.assertEqual((code, env["data"]["changed"]), (0, 2))

        raw_lines = self.journal.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(raw_lines), 8)
        for line in raw_lines:
            self.assertNotIn(apply_token, line)
            self.assertNotIn(rollback_token, line)

        records = [json.loads(line) for line in raw_lines]
        for rec in records[:4]:
            self.assertEqual(rec["transaction"], mask_token(apply_token))
            self.assertEqual(rec["transaction_id"], transaction_id(apply_token))
            self.assertEqual(len(rec["transaction_id"]), 16)
        for rec in records[4:]:
            self.assertEqual(rec["transaction"], mask_token(rollback_token))
            self.assertEqual(rec["transaction_id"], transaction_id(rollback_token))
            self.assertEqual(len(rec["transaction_id"]), 16)

        # JSON v1 key names and order for existing fields remain unchanged.
        self.assertEqual(
            list(records[0].keys())[:8],
            ["schema_version", "kind", "transaction", "domain", "build", "phase", "at", "items"],
        )
        self.assertEqual(
            list(records[1].keys())[:10],
            ["schema_version", "kind", "transaction", "domain", "build", "phase", "at",
             "job_id", "label", "returncode"],
        )
        self.assertEqual(
            list(records[3].keys())[:8],
            ["schema_version", "kind", "phase", "transaction", "at", "verified", "problems",
             "jobs"],
        )
        self.assertEqual(own_disabled_jobs(records), {})

    def test_direct_journal_append_masks_raw_token(self):
        journal = ChangeJournal(self.journal, Redactor("/Users/testuser", "testuser"))
        journal.append({
            "kind": "apply",
            "phase": "intent",
            "transaction": self.SAMPLE_RUN,
            "items": [],
        })
        raw = self.journal.read_text(encoding="utf-8")
        self.assertNotIn(self.SAMPLE_RUN, raw)
        record = json.loads(raw.splitlines()[0])
        self.assertEqual(record["transaction"], "0000\u2026000a")
        self.assertEqual(record["transaction_id"], transaction_id(self.SAMPLE_RUN))

    def test_distinct_tokens_with_same_mask_link_independently(self):
        self.assertEqual(mask_token(self.SAMPLE_RUN), mask_token(self.SAMPLE_RUN_SAME_MASK))
        self.assertNotEqual(
            transaction_id(self.SAMPLE_RUN),
            transaction_id(self.SAMPLE_RUN_SAME_MASK),
        )
        journal = ChangeJournal(self.journal, Redactor("/Users/testuser", "testuser"))
        for raw_tx, jid, confirmed in (
            (self.SAMPLE_RUN, "job-a", False),
            (self.SAMPLE_RUN_SAME_MASK, "job-b", True),
        ):
            journal.append({"kind": "apply", "phase": "intent", "transaction": raw_tx,
                            "items": [{"job_id": jid}]})
            journal.append({"kind": "apply", "phase": "result", "transaction": raw_tx,
                            "job_id": jid, "returncode": 0})
            journal.append({"kind": "apply", "phase": "verify", "transaction": raw_tx,
                            "jobs": [{"job_id": jid, "state": "changed", "confirmed": confirmed}]})
        raw = self.journal.read_text(encoding="utf-8")
        self.assertNotIn(self.SAMPLE_RUN, raw)
        self.assertNotIn(self.SAMPLE_RUN_SAME_MASK, raw)
        records = self.records()
        own = own_disabled_jobs(records)
        self.assertEqual(own["job-a"].outcome, RESULT_NOT_VERIFIED)
        self.assertEqual(own["job-b"].outcome, DONE)
        self.assertEqual(
            transactions(records),
            {transaction_id(self.SAMPLE_RUN), transaction_id(self.SAMPLE_RUN_SAME_MASK)},
        )

    def test_legacy_journal_records_without_transaction_id_still_link(self):
        legacy_records = [
            {"schema_version": 1, "kind": "apply", "phase": "intent",
             "transaction": self.SAMPLE_RUN, "items": [{"job_id": "legacy-job"}]},
            {"schema_version": 1, "kind": "apply", "phase": "result",
             "transaction": self.SAMPLE_RUN, "job_id": "legacy-job", "returncode": 0},
            {"schema_version": 1, "kind": "apply", "phase": "verify",
             "transaction": self.SAMPLE_RUN,
             "jobs": [{"job_id": "legacy-job", "state": "changed", "confirmed": True}]},
        ]
        own = own_disabled_jobs(legacy_records)
        self.assertEqual(own["legacy-job"].outcome, DONE)
        self.assertEqual(own["legacy-job"].transaction, self.SAMPLE_RUN)
        self.assertEqual(transactions(legacy_records), {self.SAMPLE_RUN})


if __name__ == "__main__":
    unittest.main()

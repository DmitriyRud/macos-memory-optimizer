"""Tests for the read-only foreground `collect` JSONL history command."""

from __future__ import annotations

import io
import json
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import (
    BOOT,
    BUILD,
    FAKE_HOME,
    FAKE_USER,
    ROOT,
    T0,
    FakeClock,
    FakeFS,
    RecordingRunner,
    SystemState,
    parse_stdout,
    run_cli,
)
from mmo.cli import Context, main
from mmo.history import LogWriteError, LogWriter, is_inside_repo
from mmo.redact import Redactor

ISO_MS_TZ_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}([+-]\d{2}:\d{2}|Z)$"
)


class CollectCommandTests(unittest.TestCase):
    def _state_with_procs(self) -> SystemState:
        st = SystemState()
        st.sysctl["hw.model"] = "MacBookPro18,3"
        st.sysctl["hw.ncpu"] = "10"
        st.ps = (
            "   10     4096 Fri Dec 18 11:44:27 2026\n"
            "   20     8192 Fri Dec 18 11:44:27 2026\n"
            " 4242     2048 Fri Dec 18 11:44:27 2026\n"
        )
        return st

    def test_record_shape_and_field_types(self):
        st = self._state_with_procs()
        footprints = {10: (50_000_000, None), 20: (120_000_000, None), 4242: (15_000_000, None)}
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _err, runner = run_cli(
                ["collect", "--log-dir", tmp, "--interval", "5", "--count", "2", "--top", "2",
                 "--json"],
                state=st,
                footprint_fn=lambda pid: footprints.get(pid, (None, "denied")),
            )
            self.assertEqual(code, 0)
            self.assertEqual(runner.forbidden_calls(), [])
            env = parse_stdout(out)
            self.assertEqual(env["command"], "collect")
            self.assertEqual(env["data"]["records_written"], 2)
            self.assertFalse(env["data"]["interrupted"])

            files = list(Path(tmp).glob("mmo-*.jsonl"))
            self.assertEqual(len(files), 1)
            lines = files[0].read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)

            rec1 = json.loads(lines[0])
            rec2 = json.loads(lines[1])
            self.assertEqual(rec1["schema_version"], 1)
            self.assertRegex(rec1["collected_at"], ISO_MS_TZ_RE)
            self.assertEqual(rec1["boot_time"], BOOT)
            self.assertEqual(rec1["sequence"], 1)
            self.assertEqual(rec2["sequence"], 2)

            # Profile block
            prof = rec1["profile"]
            self.assertEqual(prof["build"], BUILD)
            self.assertEqual(prof["os_version"], "26.7.3")
            self.assertEqual(prof["model_name"], "MacBookPro18,3")
            self.assertEqual(prof["cpu_count"], 10)
            self.assertIsInstance(prof["arch"], str)

            # Memory snapshot
            mem = rec1["memory"]
            self.assertEqual(set(mem["levels"].keys()), {"0", "1", "2", "3", "4", "5"})
            self.assertEqual(mem["levels"]["3"]["pressure_level"]["value"], 1)
            self.assertEqual(mem["levels"]["3"]["memorystatus_level"]["value"], 80)
            self.assertIsInstance(mem["inconsistent_snapshot"], bool)
            self.assertIn("sys_footprint", mem)

            # Top processes (limited to 2, sorted by footprint descending)
            procs = rec1["processes"]
            self.assertEqual(procs["limit"], 2)
            self.assertEqual(len(procs["top"]), 2)
            self.assertEqual([p["pid"] for p in procs["top"]], [20, 10])
            self.assertEqual(procs["coverage"]["processes"], 3)
            self.assertEqual(procs["coverage"]["footprint_available"], 3)

            # Services summary (counts only, no full service list)
            svc = rec1["services_summary"]
            self.assertIn("total", svc)
            self.assertIn("by_domain", svc)
            self.assertIn("gui/501", svc["by_domain"])
            self.assertIn("system", svc["by_domain"])
            self.assertNotIn("items", svc)

            # Collector self resource usage
            cself = rec1["collector_self"]
            self.assertEqual(cself["pid"], 4242)
            self.assertIsInstance(cself["rss_bytes"], int)
            self.assertEqual(cself["footprint_bytes"], 15_000_000)
            self.assertIsInstance(cself["cpu_user_s"], float)
            self.assertIsInstance(cself["cpu_system_s"], float)

    def test_redaction_in_record_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = LogWriter(Path(tmp), keep_days=14, redactor=Redactor(FAKE_HOME, FAKE_USER))
            record = {
                "schema_version": 1,
                "collected_at": "2026-12-19T12:00:00.000+00:00",
                "profile": {
                    "model_name": "MacBookPro",
                    "note": f"home={FAKE_HOME}/Library/Logs/mmo user={FAKE_USER}",
                },
                "memory": {
                    "levels": {"3": {"pressure_level": {"value": 1}}},
                },
                "processes": {
                    "top": [{"pid": 1, "name": "WindowServer", "path": f"{FAKE_HOME}/bin/app"}],
                },
                "warnings": [
                    {"code": "w", "field": "f", "message": f"/Users/otheruser/x {FAKE_USER}"},
                ],
            }
            path = writer.write_record(record, T0)
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn(FAKE_HOME, raw)
            self.assertNotIn(FAKE_USER, raw)
            self.assertNotIn("/Users/otheruser", raw)
            self.assertIn("<HOME>/Library/Logs/mmo", raw)
            self.assertIn("[REDACTED]", raw)
            # Process name and counter stay unredacted
            self.assertIn("WindowServer", raw)
            parsed = json.loads(raw)
            self.assertEqual(parsed["memory"]["levels"]["3"]["pressure_level"]["value"], 1)

    def test_rotation_keeps_newest_n_days_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp)
            # Pre-populate 5 older daily files plus an unrelated file
            for day in ("20261201", "20261202", "20261203", "20261204", "20261205"):
                (log_dir / f"mmo-{day}.jsonl").write_text("{}\n", encoding="utf-8")
            unrelated = log_dir / "notes.txt"
            unrelated.write_text("keep me\n", encoding="utf-8")

            writer = LogWriter(log_dir, keep_days=3, redactor=Redactor(FAKE_HOME, FAKE_USER))
            writer.write_record({"schema_version": 1}, T0)  # writes 20261218 or 20261219

            remaining_daily = sorted(p.name for p in log_dir.glob("mmo-*.jsonl"))
            self.assertEqual(len(remaining_daily), 3)
            self.assertNotIn("mmo-20261201.jsonl", remaining_daily)
            self.assertNotIn("mmo-20261202.jsonl", remaining_daily)
            self.assertNotIn("mmo-20261203.jsonl", remaining_daily)
            self.assertTrue(unrelated.exists())

    def test_log_files_are_private_whatever_the_umask(self):
        st = self._state_with_procs()
        old_umask = os.umask(0)
        self.addCleanup(os.umask, old_umask)
        with tempfile.TemporaryDirectory() as tmp:
            code, _out, _err, _runner = run_cli(
                ["collect", "--log-dir", tmp, "--interval", "1", "--count", "2", "--json"],
                state=st,
            )
            self.assertEqual(code, 0)
            files = list(Path(tmp).glob("mmo-*.jsonl"))
            self.assertEqual([stat.S_IMODE(p.stat().st_mode) for p in files], [0o600])
            self.assertEqual(len(files[0].read_text(encoding="utf-8").splitlines()), 2)

    def test_existing_wider_log_is_tightened_and_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = LogWriter(Path(tmp), redactor=Redactor(FAKE_HOME, FAKE_USER))
            path = writer.daily_path(T0)
            path.write_text("{}\n", encoding="utf-8")
            path.chmod(0o644)
            self.assertEqual(writer.write_record({"schema_version": 1}, T0), path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 2)

    def test_unwritable_log_file_is_a_log_write_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = LogWriter(Path(tmp), redactor=Redactor(FAKE_HOME, FAKE_USER))
            with mock.patch("mmo.history.os.fchmod", side_effect=PermissionError(1, "denied")), \
                    self.assertRaises(LogWriteError):
                writer.write_record({"schema_version": 1}, T0)

    def test_refuses_log_dir_inside_repo(self):
        self.assertTrue(is_inside_repo(ROOT))
        self.assertTrue(is_inside_repo(ROOT / "logs"))
        code, out, _err, runner = run_cli(
            ["collect", "--log-dir", str(ROOT / "logs"), "--count", "1", "--json"]
        )
        self.assertEqual(code, 2)
        env = parse_stdout(out)
        self.assertEqual(env["status"], "invalid_request")
        self.assertEqual(runner.calls, [])

    def test_ctrl_c_writes_final_record_and_exits_zero(self):
        st = self._state_with_procs()
        clock = FakeClock()

        def interrupt_on_sleep(seconds: float) -> None:
            clock.sleep(seconds)
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as tmp:
            runner = RecordingRunner(st.handle)
            out, err = io.StringIO(), io.StringIO()
            ctx = Context(
                runner=runner,
                clock=clock,
                sleep=interrupt_on_sleep,
                monotonic=clock.monotonic,
                redactor=Redactor(FAKE_HOME, FAKE_USER),
                uid=501,
                home=FAKE_HOME,
                fs=FakeFS(),
                footprint_fn=lambda pid: (1024, None),
                self_pid=4242,
                stdout=out,
                stderr=err,
            )
            code = main(["collect", "--log-dir", tmp, "--interval", "10", "--json"], ctx)
            self.assertEqual(code, 0)
            env = parse_stdout(out.getvalue())
            self.assertTrue(env["data"]["interrupted"])
            # 1 initial record + 1 final record on Ctrl-C
            self.assertEqual(env["data"]["records_written"], 2)
            files = list(Path(tmp).glob("mmo-*.jsonl"))
            self.assertEqual(len(files), 1)
            lines = files[0].read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[1])["sequence"], 2)

    def test_no_writes_outside_log_dir(self):
        st = self._state_with_procs()
        with tempfile.TemporaryDirectory() as parent:
            log_dir = Path(parent) / "sub_logs"
            sibling = Path(parent) / "sibling"
            sibling.mkdir()
            code, _out, _err, _runner = run_cli(
                ["collect", "--log-dir", str(log_dir), "--interval", "1", "--count", "1", "--json"],
                state=st,
            )
            self.assertEqual(code, 0)
            self.assertEqual(list(sibling.iterdir()), [])
            self.assertEqual(
                sorted(p.name for p in Path(parent).iterdir()), ["sibling", "sub_logs"]
            )

    def test_write_error_returns_exit_5(self):
        st = self._state_with_procs()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                LogWriter, "write_record", side_effect=LogWriteError("disk full")
            ):
                code, out, _err, _runner = run_cli(
                    ["collect", "--log-dir", tmp, "--interval", "1", "--count", "1", "--json"],
                    state=st,
                )
            self.assertEqual(code, 5)
            env = parse_stdout(out)
            self.assertEqual(env["status"], "error")
            self.assertEqual(env["errors"][0]["code"], "log_write_failed")

    def test_duration_stops_collection(self):
        st = self._state_with_procs()
        clock = FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _err, _runner = run_cli(
                ["collect", "--log-dir", tmp, "--interval", "5", "--duration", "10", "--json"],
                state=st,
                clock=clock,
            )
            self.assertEqual(code, 0)
            env = parse_stdout(out)
            # t=0 (seq 1), t=5 (seq 2), t=10 (seq 3 -> elapsed >= 10, stop)
            self.assertEqual(env["data"]["records_written"], 3)

    def test_wall_clock_corrections_do_not_move_the_schedule(self):
        for shift, problem in ((-3600, "discontinuity"), (3600, "step_out_of_range")):
            clock = FakeClock()
            pauses: list[float] = []
            real_sleep = clock.sleep

            def sleep(seconds: float, clock=clock, pauses=pauses, real=real_sleep,
                      shift=shift) -> None:
                pauses.append(seconds)
                real(seconds)
                if len(pauses) == 2:
                    clock.now += shift  # the system sets the clock during the run

            clock.sleep = sleep  # type: ignore[method-assign]
            with self.subTest(command="measure", shift=shift):
                code, out, _, _ = run_cli(["measure", "--json"], clock=clock)
                self.assertEqual(pauses, [10.0] * 60)
                data = parse_stdout(out)["data"]
                self.assertEqual((code, len(data["series"])), (3, 61))
                self.assertIn(problem, [p["code"] for p in data["window_problems"]])
            pauses.clear()
            with self.subTest(command="collect", shift=shift), \
                    tempfile.TemporaryDirectory() as tmp:
                _, out, _, _ = run_cli(["collect", "--log-dir", tmp, "--interval", "10",
                                        "--duration", "40", "--json"],
                                       self._state_with_procs(), clock=clock)
                env = parse_stdout(out)
                self.assertEqual(pauses, [10.0] * 4)
                self.assertEqual((env["data"]["records_written"], env["window_s"]), (5, 40))

    def test_bad_arguments_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            for extra in (["--interval", "0"], ["--count", "0"], ["--duration", "-1"],
                          ["--keep-days", "0"], ["--top", "-1"]):
                code, _out, _err, _runner = run_cli(
                    ["collect", "--log-dir", tmp, *extra, "--json"]
                )
                with self.subTest(extra=extra):
                    self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()

"""A macOS build outside the verified list: `mmo calibrate-os` and `allowed_os_builds`."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from helpers import (
    BOOT,
    BUILD,
    DEFAULT_RESIDUAL,
    T0,
    FakeClock,
    SystemState,
    balanced_counters,
    make_point,
    parse_stdout,
    run_cli,
)
from mmo.config import ConfigError, load_policy
from mmo.metrics import RESIDUAL_TOLERANCE_PAGES, VERIFIED_BUILDS
from mmo.os_build import NEEDS_VERIFICATION, build_status

NEW = "26A100"
WINDOW = 61


def history(residuals: list[int], *, build: str = NEW, start: float = T0, step: float = 60.0,
            boot: int = BOOT) -> list[dict[str, Any]]:
    records = []
    for i, residual in enumerate(residuals):
        point = make_point(start + i * step, counters=balanced_counters(residual=residual),
                           build=build, boot=boot)
        records.append({"schema_version": 1, "profile": {"build": build}, "memory": point})
    return records


class OsBuildCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.logs = self.root / "logs"
        self.logs.mkdir()

    def write(self, records: list[dict[str, Any]], name: str = "mmo-20261218.jsonl") -> None:
        text = "".join(json.dumps(r) + "\n" for r in records)
        (self.logs / name).write_text(text, encoding="utf-8")

    def calibrate(self, *args: str, state: SystemState | None = None
                  ) -> tuple[int, dict[str, Any], str]:
        state = state or SystemState()
        if not args:
            state.build = NEW
        before = sorted(self.root.rglob("*"))
        code, out, _, runner = run_cli(
            ["calibrate-os", "--log-dir", str(self.logs), *args, "--json"], state)
        self.assertEqual(runner.forbidden_calls(), [])
        self.assertEqual(sorted(self.root.rglob("*")), before)  # read-only
        return code, parse_stdout(out), out

    def config(self, *, builds: str | None = f'["{NEW}"]', report: str | None = None) -> str:
        lines = ["[admission]"]
        if builds is not None:
            lines.append(f"allowed_os_builds = {builds}")
        if report is not None:
            path = self.root / "report.json"
            path.write_text(report, encoding="utf-8")
            lines.append(f'os_calibration = "{path}"')
        path = self.root / "mmo.toml"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(path)

    def admission(self, policy: str, command: str = "admission") -> tuple[int, dict[str, Any]]:
        state = SystemState()
        state.build = NEW
        code, out, _, _ = run_cli([command, "--policy", policy, "--json"], state)
        return code, parse_stdout(out)


class CalibrateOs(OsBuildCase):
    def test_three_clean_windows_make_the_build_ready(self):
        self.write(history([DEFAULT_RESIDUAL] * (3 * WINDOW + 5)))
        code, env, _ = self.calibrate()
        data = env["data"]
        self.assertEqual((code, data["status"], data["clean_windows"]), (0, "READY", 3))
        self.assertEqual((data["clean_streak"], data["points_outside_windows"]), (3, 5))
        self.assertIn(f'allowed_os_builds = ["{NEW}"]', data["config"])

    def test_fewer_windows_keep_needs_verification(self):
        self.write(history([DEFAULT_RESIDUAL] * (3 * WINDOW - 1)))
        code, env, _ = self.calibrate()
        self.assertEqual((code, env["data"]["status"]), (3, NEEDS_VERIFICATION))
        self.assertEqual((env["data"]["clean_streak"], env["data"]["config"]), (2, None))

    def test_one_point_out_of_range_restarts_the_count(self):
        for index, streak, status in ((0, 3, "READY"), (WINDOW, 2, NEEDS_VERIFICATION),
                                      (4 * WINDOW - 1, 0, NEEDS_VERIFICATION)):
            residuals = [DEFAULT_RESIDUAL] * (4 * WINDOW)
            residuals[index] = 701
            self.write(history(residuals))
            _, env, _ = self.calibrate()
            with self.subTest(index=index):
                self.assertEqual((env["data"]["clean_streak"], env["data"]["status"]),
                                 (streak, status))
                self.assertEqual(env["data"]["dirty_windows"], 1)

    def test_pause_reboot_and_other_builds_do_not_complete_a_window(self):
        half = [DEFAULT_RESIDUAL] * 31
        for second in ({"start": T0 + 31 * 60 + 200}, {"start": T0 + 31 * 60, "boot": BOOT + 900},
                       {"start": T0 + 31 * 60, "build": BUILD}):
            self.write(history(half) + history(half, **second))
            _, env, _ = self.calibrate()
            with self.subTest(second=second):
                self.assertEqual(env["data"]["windows"], [])
        # Two collectors at once do not make the window complete twice as fast.
        self.write(history(half) + history(half, start=T0 + 1))
        self.assertEqual(self.calibrate()[1]["data"]["windows"], [])

    def test_windows_continue_over_midnight_files_and_broken_lines_are_reported(self):
        records = history([DEFAULT_RESIDUAL] * (3 * WINDOW))
        self.write(records[:100])
        self.write(records[100:], "mmo-20261219.jsonl")
        with (self.logs / "mmo-20261219.jsonl").open("a") as fh:
            fh.write('{"torn\n[1]\n')
        (self.logs / "changes.jsonl").write_text("not history\n")
        code, env, _ = self.calibrate()
        self.assertEqual((code, env["data"]["unreadable_lines"]), (0, 1))
        self.assertIn("history_lines_skipped", [w["code"] for w in env["warnings"]])

    def test_verified_build_and_bad_arguments(self):
        code, env, _ = self.calibrate("--build", BUILD)
        self.assertEqual((code, env["data"]["status"]), (0, "VERIFIED"))
        self.assertEqual(self.calibrate("--build", "../x")[0], 2)
        code, _, _, _ = run_cli(["calibrate-os", "--log-dir", str(self.root / "absent"), "--json"])
        self.assertEqual(code, 2)


class AllowedBuild(OsBuildCase):
    def report(self, windows: int = 3) -> str:
        self.write(history([DEFAULT_RESIDUAL] * (windows * WINDOW)))
        return self.calibrate()[2]

    def test_configuration_with_three_clean_windows_allows_the_build(self):
        policy = self.config(report=self.report())
        code, env = self.admission(policy)
        self.assertEqual((code, env["data"]["decision"]), (0, "ALLOW"))
        self.assertEqual(env["data"]["os_build"]["status"], "ALLOWED_BY_CONFIG")
        self.assertIn("os_build_allowed_by_config", [w["code"] for w in env["warnings"]])
        self.assertEqual(self.admission(policy, "admit")[1]["data"]["reason"], "STABLE")

    def test_without_the_evidence_or_the_key_the_build_needs_verification(self):
        good = self.report()
        foreign = good.replace(NEW, "26A101")
        forged = json.loads(good)
        forged["data"]["clean_streak"] = 2
        wide = json.loads(good)
        wide["data"]["residual_range"] = [0, 99999]
        for name, kwargs in {
            "listed only": {},
            "not listed": {"builds": None, "report": good},
            "two windows": {"report": self.report(2)},
            "another build": {"report": foreign},
            "short streak": {"report": json.dumps(forged)},
            "wider range": {"report": json.dumps(wide)},
            "not a report": {"report": "{}"},
            "not JSON": {"report": "x"},
        }.items():
            with self.subTest(case=name):
                code, env = self.admission(self.config(**kwargs))
                data = env["data"]
                self.assertEqual((code, data["decision"]), (3, "UNKNOWN"))
                self.assertEqual(data["os_build"]["status"], NEEDS_VERIFICATION)
                self.assertTrue(data["os_build"]["reason"])

    def test_saved_window_is_judged_by_the_current_configuration(self):
        policy = self.config(report=self.report())
        clock, state = FakeClock(), SystemState()
        state.build = NEW
        _, measured, _, _ = run_cli(["measure", "--policy", policy, "--json"], state, clock=clock)
        path = self.root / "measure.json"
        path.write_text(measured, encoding="utf-8")
        for extra, decision in (["--policy", policy], "ALLOW"), ([], "UNKNOWN"):
            _, out, _, _ = run_cli(["admission", "--input", str(path), *extra, "--json"], state,
                                   clock=clock)
            self.assertEqual(parse_stdout(out)["data"]["decision"], decision)

    def test_service_plan_stays_read_only_on_the_allowed_build(self):
        # `plan` does not even read the admission configuration.
        self.assertNotIn(NEW, VERIFIED_BUILDS)
        state = SystemState()
        state.build = NEW
        _, out, _, _ = run_cli(["plan", "--json"], state)
        self.assertEqual(parse_stdout(out)["data"]["apply_status"], "BUILD_NOT_VERIFIED")


class Policy(OsBuildCase):
    def test_keys_are_validated(self):
        for builds in ('"26A100"', "[1]", '["x"]', '["26A100; rm"]', "true"):
            with self.subTest(builds=builds), self.assertRaises(ConfigError):
                load_policy(self.config(builds=builds), None)
        path = Path(self.config())
        path.write_text("[admission]\nos_calibration = 5\n")
        with self.assertRaises(ConfigError):
            load_policy(str(path), None)
        path.write_text('[admission]\nos_calibration = "~/r.json"\n')
        self.assertEqual(load_policy(str(path), str(self.root)).os_calibration,
                         f"{self.root}/r.json")

    def test_verified_builds_need_no_configuration(self):
        policy = load_policy(None, None)
        self.assertEqual(set(RESIDUAL_TOLERANCE_PAGES), set(VERIFIED_BUILDS))
        for build in VERIFIED_BUILDS:
            self.assertEqual(build_status(build, policy).status, "VERIFIED")
        self.assertEqual(build_status(None, policy).status, NEEDS_VERIFICATION)


if __name__ == "__main__":
    unittest.main()

"""Configured thresholds: Pageouts growth and the tolerance of kern.boottime shifts."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from helpers import BOOT, FakeClock, SystemState, make_window, parse_stdout, run_cli
from mmo.admission import evaluate
from mmo.config import DEFAULT_POLICY, ConfigError, Policy, load_policy
from mmo.series import compute_rates


class LoadPolicy(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, text: str, name: str = "mmo.toml") -> str:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_defaults_keep_the_approved_rule(self):
        policy = load_policy(None, str(self.root))
        self.assertEqual(policy, DEFAULT_POLICY)
        self.assertEqual(policy.pageouts_max_growth_pages, 0)
        self.assertFalse(policy.relaxed)

    def test_explicit_file_wins_over_the_home_file(self):
        self.write("[admission]\npageouts_max_growth_pages = 7\n", ".config/mmo/config.toml")
        self.assertEqual(load_policy(None, str(self.root)).pageouts_max_growth_pages, 7)
        path = self.write("[admission]\npageouts_max_growth_pages = 9\n")
        policy = load_policy(path, str(self.root))
        self.assertEqual((policy.pageouts_max_growth_pages, policy.source), (9, path))
        self.assertEqual(policy.boot_time_tolerance_s, DEFAULT_POLICY.boot_time_tolerance_s)

    def test_wrong_files_are_errors_not_defaults(self):
        for text in (
            "not toml",
            "[other]\nx = 1\n",
            "admission = 1\n",
            "[admission]\npageouts_max_grow_pages = 1\n",
            "[admission]\npageouts_max_growth_pages = -1\n",
            "[admission]\npageouts_max_growth_pages = true\n",
            '[admission]\npageouts_max_growth_pages = "5"\n',
            "[admission]\nboot_time_tolerance_s = 61\n",
            "[admission]\nswapouts_max_growth_pages = 5\n",
        ):
            with self.subTest(text=text), self.assertRaises(ConfigError):
                load_policy(self.write(text), None)
        with self.assertRaises(ConfigError):
            load_policy(str(self.root / "absent.toml"), None)

    def test_bad_policy_is_an_invalid_request(self):
        path = self.write("[admission]\ntypo = 1\n")
        for command in (["measure"], ["admission"], ["admit"], ["estimate", "qwen3.5:4b"]):
            code, out, _, runner = run_cli([*command, "--policy", path, "--json"])
            self.assertEqual((code, parse_stdout(out)["data"]), (2, None))
            self.assertEqual(runner.calls, [])

    def test_threshold_reaches_the_decision_and_is_reported(self):
        path = self.write("[admission]\npageouts_max_growth_pages = 5\n")
        for extra, decision, value in (([], "DEFER", 0), (["--policy", path], "ALLOW", 5)):
            state = SystemState()
            calls = {"n": 0}

            def one_small_burst(s: SystemState, calls: dict[str, int] = calls) -> None:
                calls["n"] += 1
                s.counters["pageouts"] = 1000 if calls["n"] < 30 else 1005

            state.on_vm_stat = one_small_burst
            _, out, _, _ = run_cli(["admission", *extra, "--json"], state)
            env = parse_stdout(out)
            with self.subTest(policy=extra):
                self.assertEqual(env["data"]["decision"], decision)
                self.assertEqual(env["data"]["policy_config"]["pageouts_max_growth_pages"], value)
                relaxed = "policy_relaxed" in [w["code"] for w in env["warnings"]]
                self.assertEqual(relaxed, bool(extra))


class PageoutsThreshold(unittest.TestCase):
    def decide(self, policy: Policy, **series: list) -> str:
        return evaluate(make_window(**series), policy=policy).decision

    def test_growth_per_interval_against_the_threshold(self):
        policy = Policy(pageouts_max_growth_pages=10)
        for growth, decision in ((10, "ALLOW"), (11, "DEFER")):
            pageouts = [1000] * 30 + [1000 + growth] * 31
            self.assertEqual(self.decide(policy, pageouts=pageouts), decision)
        self.assertEqual(self.decide(DEFAULT_POLICY, pageouts=[0] * 60 + [1]), "DEFER")

    def test_swap_and_swapouts_are_never_relaxed(self):
        policy = Policy(pageouts_max_growth_pages=100_000)
        self.assertEqual(self.decide(policy, swapouts=[0] * 60 + [1]), "DEFER")
        self.assertEqual(self.decide(policy, swap_mb=[512.0] * 60 + [512.01]), "DEFER")


class BootTimeTolerance(unittest.TestCase):
    def shifted(self, shift: int) -> list:
        points = make_window()
        for point in points[30:]:
            point["boot_time"] += shift
        return points

    def test_a_few_seconds_are_a_clock_correction(self):
        for shift in (1, -3, 5, -5):
            with self.subTest(shift=shift):
                result = evaluate(self.shifted(shift))
                self.assertEqual((result.decision, result.problems), ("ALLOW", []))

    def test_a_larger_shift_is_a_reboot(self):
        for shift in (6, -6, 100):
            with self.subTest(shift=shift):
                points = self.shifted(shift)
                breaks = compute_rates(points).breaks
                self.assertEqual(breaks, [{"index": 30, "reason": "reboot"}])
                self.assertEqual(evaluate(points).decision, "UNKNOWN")

    def test_tolerance_is_configurable(self):
        strict = Policy(boot_time_tolerance_s=0)
        self.assertEqual(evaluate(self.shifted(1), policy=strict).decision, "UNKNOWN")
        wide = Policy(boot_time_tolerance_s=60)
        self.assertEqual(evaluate(self.shifted(60), policy=wide).decision, "ALLOW")

    def test_input_from_the_same_boot_with_a_shifted_clock(self):
        clock = FakeClock()
        _, measured, _, _ = run_cli(["measure", "--json"], clock=clock)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "measure.json"
            path.write_text(measured, encoding="utf-8")
            for shift, decision in ((4, "ALLOW"), (6, "UNKNOWN")):
                state = SystemState()
                state.sysctl["kern.boottime"] = f"{{ sec = {BOOT + shift}, usec = 0 }}"
                argv = ["admission", "--input", str(path), "--json"]
                _, out, _, _ = run_cli(argv, state, clock=clock)
                with self.subTest(shift=shift):
                    self.assertEqual(parse_stdout(out)["data"]["decision"], decision)


if __name__ == "__main__":
    unittest.main()

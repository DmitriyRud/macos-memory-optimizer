"""Booleans, impossible numbers and contradictions close the admission (audit P0-2)."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

from helpers import (
    T0,
    FakeClock,
    balanced_counters,
    make_point,
    make_window,
    parse_stdout,
    run_cli,
)
from mmo.admission import evaluate
from mmo.consumer import admission_permits
from mmo.envelope import SchemaError, metric, validate_envelope
from mmo.series import compute_rates, summarize

Change = Callable[[dict[str, Any]], None]


def set_value(layer: str, key: str, value: Any) -> Change:
    def change(point: dict[str, Any]) -> None:
        point["levels"][layer][key]["value"] = value

    return change


def inconsistent(value: Any) -> Change:
    return lambda point: point.update(inconsistent_snapshot=value)


def without_flag(point: dict[str, Any]) -> None:
    del point["inconsistent_snapshot"]


# name -> (change of one point, problem code)
BROKEN: dict[str, tuple[Change, str]] = {
    "level true": (set_value("3", "pressure_level", True), "invalid_metric"),
    "level 1.0": (set_value("3", "pressure_level", 1.0), "unknown_pressure"),
    "level text": (set_value("3", "pressure_level", "1"), "unknown_pressure"),
    "swapouts false": (set_value("4", "swapouts", False), "invalid_metric"),
    "pageouts true": (set_value("4", "pageouts", True), "invalid_metric"),
    "swap negative": (set_value("4", "swap_used", -1), "invalid_metric"),
    "swap text": (set_value("4", "swap_used", "0"), "invalid_metric"),
    "swap nan": (set_value("4", "swap_used", float("nan")), "invalid_metric"),
    "swap infinite": (set_value("4", "swap_used", float("inf")), "invalid_metric"),
    "state of another level": (set_value("3", "pressure_state", "CRITICAL"), "pressure_conflict"),
    "no state": (set_value("3", "pressure_state", None), "pressure_conflict"),
    "inconsistent": (inconsistent(True), "inconsistent_snapshot"),
    "flag is 0": (inconsistent(0), "inconsistent_snapshot"),
    "no flag": (without_flag, "inconsistent_snapshot"),
    "residual outside the range": (set_value("1", "residual", 5000), "reconciliation_conflict"),
    "residual true": (set_value("1", "residual", True), "reconciliation_conflict"),
    "boot time true": (lambda p: p.update(boot_time=True), "discontinuity"),
}


class Window(unittest.TestCase):
    def test_one_broken_point_never_allows(self):
        for name, (change, code) in BROKEN.items():
            for index in (0, 30, 60):
                with self.subTest(change=name, index=index):
                    window = make_window()
                    change(window[index])
                    result = evaluate(window)
                    self.assertEqual((result.decision, result.reason),
                                     ("UNKNOWN", "INVALID_WINDOW"))
                    self.assertEqual((result.window_valid, result.exit_code), (False, 3))
                    self.assertIn(code, [p["code"] for p in result.problems])

    def test_all_booleans_do_not_look_like_a_stable_window(self):
        window = make_window()
        for point in window:
            set_value("3", "pressure_level", True)(point)
            set_value("4", "swapouts", False)(point)
        result = evaluate(window)
        self.assertEqual(result.decision, "UNKNOWN")
        self.assertEqual(result.pressure_levels, [None] * 61)
        self.assertEqual(set(result.trends["swapouts"]), {None})

    def test_a_contradiction_does_not_soften_a_reliable_warning(self):
        for level, decision in ((2, "DEFER"), (4, "DENY")):
            window = make_window(levels=[1] * 60 + [level])
            window[60]["levels"]["3"]["pressure_state"]["value"] = "NORMAL"
            result = evaluate(window)
            self.assertEqual((result.decision, result.exit_code), (decision, 3))

    def test_points_out_of_range_are_still_tolerated(self):
        window = make_window()
        window[10] = make_point(T0 + 100, swap_mb=512.0,
                                counters=balanced_counters(residual=1000))
        self.assertEqual(evaluate(window).problems, [])

    def test_summary_and_rates_skip_booleans(self):
        window = make_window(n=3)
        set_value("4", "swap_used", True)(window[0])
        self.assertEqual(summarize(window)["swap_used"]["n"], 2)
        self.assertEqual([u["index"] for u in compute_rates(window).unavailable], [1])


class Input(unittest.TestCase):
    def test_edited_measure_file_never_permits(self):
        clock = FakeClock()
        _, measured, _, _ = run_cli(["measure", "--json"], clock=clock)
        original = json.loads(measured)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "measure.json"

            def admission(env: dict[str, Any]) -> tuple[int, str]:
                path.write_text(json.dumps(env), encoding="utf-8")
                code, out, _, _ = run_cli(["admission", "--input", str(path), "--json"],
                                          clock=clock)
                return code, out

            code, out = admission(original)
            self.assertTrue(admission_permits(out, code))
            for name, (change, _) in BROKEN.items():
                with self.subTest(change=name):
                    env = copy.deepcopy(original)
                    for point in env["data"]["series"]:
                        change(point)
                    code, out = admission(env)
                    self.assertIn(code, (3, 5))
                    self.assertFalse(admission_permits(out, code))
                    data = parse_stdout(out)["data"]
                    self.assertNotEqual((data or {}).get("decision"), "ALLOW")


class Contract(unittest.TestCase):
    def test_a_metric_is_never_a_boolean_and_a_gauge_is_a_number(self):
        for value, kind in ((True, "gauge"), (False, "counter"), (True, "category"),
                            ("5", "gauge"), ("5", "counter"), (float("nan"), "gauge")):
            with self.subTest(value=value, kind=kind), self.assertRaises(SchemaError):
                metric(value, "pages", kind, "s", "MEASURED")
        self.assertEqual(metric("NORMAL", "category", "category", "s", "COMPUTED")["value"],
                         "NORMAL")

    def test_envelope_with_a_boolean_metric_is_invalid(self):
        _, out, _, _ = run_cli(["memory", "--json"])
        env = json.loads(out)
        self.assertEqual(validate_envelope(env), [])
        for layer, key, value in (("3", "pressure_level", True), ("4", "swapouts", False),
                                  ("4", "swap_used", "0")):
            broken = copy.deepcopy(env)
            broken["data"]["levels"][layer][key]["value"] = value
            self.assertEqual(len(validate_envelope(broken)), 1, key)
        self.assertTrue(validate_envelope({**env, "window_s": True}))


class Consumer(unittest.TestCase):
    def test_levels_of_the_window_must_agree_with_the_decision(self):
        code, out, _, _ = run_cli(["admission", "--json"])
        self.assertTrue(admission_permits(out, code))
        for levels in (None, [], [True] * 61, [1.0] * 61, [1] * 60 + [2], [1] * 60 + [None]):
            with self.subTest(levels=str(levels)[:20]):
                env = json.loads(out)
                env["data"]["pressure_levels"] = levels
                self.assertFalse(admission_permits(json.dumps(env), 0))


if __name__ == "__main__":
    unittest.main()

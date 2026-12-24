"""Invariant 7 (rates) and assumption M2 (window decision)."""

import os
import tempfile
import unittest

from helpers import (
    BOOT,
    BUILD,
    T0,
    FakeClock,
    SystemState,
    balanced_counters,
    make_point,
    make_window,
    parse_stdout,
    run_cli,
    spiking_state,
    sysctl_values,
    vm_stat_text,
)
from mmo.admission import evaluate
from mmo.consumer import admission_permits
from mmo.metrics import RawSnapshot, compute_snapshot, split_warnings
from mmo.series import compute_rates, quantile_r7


def pt(i, *, swap=512.0, pageouts=1000, swapouts=0, boot=BOOT, ts=None, level=1):
    return make_point(T0 + i * 10 if ts is None else ts,
                      counters=balanced_counters(pageouts=pageouts, swapouts=swapouts),
                      swap_mb=swap, boot=boot, level=level)


class Rates(unittest.TestCase):
    def test_first_point_is_base(self):
        r = compute_rates([pt(0)])
        self.assertEqual(r.rates["pageouts"], [])
        self.assertEqual(r.breaks, [])

    def test_rate_is_delta_over_dt(self):
        r = compute_rates([pt(0, pageouts=1000), pt(1, pageouts=1100)])
        self.assertEqual(r.rates["pageouts"], [10.0])

    def test_reboot_breaks_series(self):
        r = compute_rates([pt(0), pt(1, boot=BOOT + 100)])
        self.assertEqual(r.breaks[0]["reason"], "reboot")
        self.assertEqual(r.rates["swap_used"], [None])

    def test_counter_reset_breaks_series(self):
        r = compute_rates([pt(0, pageouts=1000), pt(1, pageouts=10)])
        self.assertEqual(r.breaks[0]["reason"], "counter_reset:pageouts")
        self.assertIsNone(r.rates["pageouts"][0])

    def test_repeated_time_gives_no_rate(self):
        r = compute_rates([pt(0), pt(1, ts=T0)])
        self.assertEqual(r.breaks[0]["reason"], "non_positive_dt")
        self.assertEqual(r.rates["pageouts"], [None])

    def test_negative_swap_used_delta_is_allowed(self):
        r = compute_rates([pt(0, swap=600.0), pt(1, swap=500.0)])
        self.assertEqual(r.breaks, [])
        self.assertLess(r.rates["swap_used"][0], 0)

    def test_missing_source_gives_no_false_rate(self):
        a, b = pt(0), pt(1)
        b["levels"]["4"]["swapouts"] = {"value": None, "unit": "pages", "kind": "counter",
                                        "source": "vm_stat", "provenance": "UNKNOWN",
                                        "reason": "permission denied"}
        r = compute_rates([a, b])
        self.assertIsNone(r.rates["swapouts"][0])
        self.assertEqual(r.unavailable[0]["signal"], "swapouts")

    def test_old_series_without_boot_time_is_not_joined(self):
        r = compute_rates([pt(0, boot=None), pt(1, boot=None)])
        self.assertEqual(r.breaks[0]["reason"], "boot_time_unknown")

    def test_quantile_r7(self):
        self.assertEqual(quantile_r7([1, 2, 3, 4], 0.5), 2.5)
        self.assertEqual(quantile_r7([1, 2, 3, 4], 0.25), 1.75)


class WindowDecision(unittest.TestCase):
    def test_61_normal_with_stable_nonzero_swap_allows(self):
        res = evaluate(make_window())
        self.assertEqual((res.decision, res.reason), ("ALLOW", "STABLE"))
        self.assertTrue(res.window_valid)
        self.assertEqual(res.exit_code, 0)

    def test_growth_of_each_signal_defers(self):
        for signal in ("swap_mb", "pageouts", "swapouts"):
            with self.subTest(signal=signal):
                if signal == "swap_mb":
                    w = make_window(swap_mb=[512.0] * 30 + [513.0] * 31)
                else:
                    w = make_window(**{signal: [1000] * 30 + [1001] * 31})
                res = evaluate(w)
                self.assertEqual((res.decision, res.reason), ("DEFER", "GROWTH"))
                self.assertEqual(res.exit_code, 0)

    def test_missing_point_is_unknown(self):
        w = make_window()
        del w[30]
        res = evaluate(w)
        self.assertEqual((res.decision, res.reason), ("UNKNOWN", "INVALID_WINDOW"))
        self.assertEqual(res.exit_code, 3)

    def test_unknown_level_code_is_unknown(self):
        res = evaluate(make_window(levels=[1] * 60 + [3]))
        self.assertEqual((res.decision, res.reason), ("UNKNOWN", "INVALID_WINDOW"))

    def test_warn_with_critical_denies(self):
        res = evaluate(make_window(levels=[1] * 20 + [2] * 20 + [4] + [1] * 20))
        self.assertEqual((res.decision, res.reason), ("DENY", "CRITICAL"))
        self.assertEqual(res.exit_code, 0)

    def test_warn_defers(self):
        res = evaluate(make_window(levels=[1] * 60 + [2]))
        self.assertEqual((res.decision, res.reason), ("DEFER", "WARN"))

    def test_partial_window_keeps_deny_with_exit_3(self):
        res = evaluate(make_window(n=20, levels=[4] * 20))
        self.assertEqual(res.decision, "DENY")
        self.assertEqual(res.exit_code, 3)

    def test_step_outside_9_11_is_invalid(self):
        w = make_window(step=12.0)
        res = evaluate(w)
        self.assertEqual(res.decision, "UNKNOWN")
        self.assertTrue(any(p["code"] == "step_out_of_range" for p in res.problems))

    def test_old_series_without_boot_time_is_not_continuous(self):
        res = evaluate(make_window(boot=None))
        self.assertEqual(res.decision, "UNKNOWN")

    def test_single_out_of_range_warns_without_invalidating(self):
        w = make_window()
        w[10] = make_point(T0 + 100, counters=balanced_counters(residual=1000), swap_mb=512.0)
        res = evaluate(w)
        self.assertEqual((res.decision, res.reason), ("ALLOW", "STABLE"))
        self.assertTrue(res.window_valid)
        self.assertEqual(res.problems, [])
        self.assertEqual(res.exit_code, 0)
        self.assertTrue(any(wrn["code"] == "layer1_residual_out_of_range"
                            for wrn in res.warnings))

    def test_single_out_of_range_via_cli_still_permits_consumer(self):
        state = SystemState()
        call = {"n": 0}

        def spike_once(s):
            s.counters = balanced_counters(residual=1000 if call["n"] == 10 else 400)
            call["n"] += 1

        state.on_vm_stat = spike_once
        code, out, _, _ = run_cli(["admission", "--json"], state)
        env = parse_stdout(out)
        self.assertEqual(code, 0)
        self.assertEqual((env["data"]["decision"], env["data"]["reason"]), ("ALLOW", "STABLE"))
        self.assertTrue(env["data"]["window_valid"])
        self.assertEqual(env["data"]["problems"], [])
        self.assertTrue(any(w["code"] == "layer1_residual_out_of_range"
                            for w in env["warnings"]))
        self.assertTrue(admission_permits(out, code))

    def test_two_out_of_range_warns_without_invalidating(self):
        w = make_window()
        for idx in (10, 20):
            w[idx] = make_point(T0 + idx * 10, counters=balanced_counters(residual=1000),
                                swap_mb=512.0)
        res = evaluate(w)
        self.assertEqual((res.decision, res.reason), ("ALLOW", "STABLE"))
        self.assertTrue(res.window_valid)
        self.assertEqual(res.problems, [])
        self.assertEqual(res.exit_code, 0)
        self.assertTrue(any(wrn["code"] == "layer1_residual_out_of_range"
                            for wrn in res.warnings))

    def test_three_out_of_range_invalidates_window(self):
        w = make_window()
        for idx in (10, 20, 30):
            w[idx] = make_point(T0 + idx * 10, counters=balanced_counters(residual=1000),
                                swap_mb=512.0)
        res = evaluate(w)
        self.assertEqual((res.decision, res.reason), ("UNKNOWN", "INVALID_WINDOW"))
        self.assertFalse(res.window_valid)
        self.assertEqual(res.exit_code, 3)
        self.assertTrue(any(p["code"] == "layer1_out_of_range" for p in res.problems))
        self.assertEqual([wrn["code"] for wrn in res.warnings], ["layer1_residual_out_of_range"])

    def test_out_of_range_points_via_cli_input(self):
        cases = (
            ({10: 1000}, 0, "ALLOW", []),
            ({10: 1000, 20: 50}, 0, "ALLOW", []),
            ({10: 1000, 20: 50, 30: 1001}, 3, "UNKNOWN", ["layer1_out_of_range"]),
        )
        for residuals, expected_code, decision, problems in cases:
            with self.subTest(points=len(residuals)), tempfile.TemporaryDirectory() as tmp:
                clock = FakeClock()
                measure_code, measured, _, _ = run_cli(["measure", "--json"],
                                                       spiking_state(residuals), clock=clock)
                self.assertEqual(measure_code, expected_code)
                path = os.path.join(tmp, "measure.json")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(measured)
                code, out, _, runner = run_cli(["admission", "--input", path, "--json"],
                                               clock=clock)
                env = parse_stdout(out)
                self.assertFalse(any(c[0] == "vm_stat" for c in runner.calls))
                self.assertEqual(env["data"]["source"], "input")
                self.assertEqual((code, env["exit_code"]), (expected_code, expected_code))
                self.assertEqual(env["data"]["decision"], decision)
                self.assertEqual([p["code"] for p in env["data"]["problems"]], problems)
                self.assertEqual(env["data"]["window_valid"], not problems)
                # The points were measured earlier, so only the window summary is reported.
                self.assertEqual([w["code"] for w in env["warnings"]],
                                 ["layer1_residual_out_of_range"])
                self.assertIn(f"{len(residuals)} point(s)", env["warnings"][0]["message"])
                self.assertEqual(admission_permits(out, code), decision == "ALLOW")

    def test_three_out_of_range_in_fresh_window_via_cli(self):
        code, out, _, _ = run_cli(["admission", "--json"],
                                  spiking_state({10: 1000, 20: 50, 30: 1001}))
        env = parse_stdout(out)
        self.assertEqual((code, env["data"]["decision"]), (3, "UNKNOWN"))
        self.assertEqual([p["code"] for p in env["data"]["problems"]], ["layer1_out_of_range"])
        codes = [w["code"] for w in env["warnings"]]
        self.assertEqual(codes.count("residual_out_of_range"), 3)
        self.assertEqual(codes.count("layer1_residual_out_of_range"), 1)
        self.assertFalse(admission_permits(out, code))

    def test_residual_over_one_percent_immediately_invalidates(self):
        for residual in (10000, -10000):
            with self.subTest(residual=residual):
                w = make_window()
                w[10] = make_point(T0 + 100, counters=balanced_counters(residual=residual),
                                   swap_mb=512.0)
                res = evaluate(w)
                self.assertEqual((res.decision, res.reason), ("UNKNOWN", "INVALID_WINDOW"))
                self.assertEqual(res.exit_code, 3)
                self.assertTrue(any(p["code"] == "layer1_invalid" for p in res.problems))

    def test_missing_component_immediately_invalidates(self):
        w = make_window()
        counters = balanced_counters()
        del counters["throttled"]
        w[10] = make_point(T0 + 100, counters=counters, swap_mb=512.0)
        res = evaluate(w)
        self.assertEqual((res.decision, res.reason), ("UNKNOWN", "INVALID_WINDOW"))
        self.assertTrue(any(p["code"] == "layer1_invalid" for p in res.problems))

    def test_page_size_conflict_immediately_invalidates(self):
        w = make_window()
        raw = RawSnapshot(
            timestamp=T0 + 100,
            sysctl=sysctl_values(4096, swap_mb=512.0),
            vm_stat_text=vm_stat_text(balanced_counters(), 16384),
            build=BUILD,
            boot_time=BOOT,
        )
        w[10], _ = split_warnings(compute_snapshot(raw))
        res = evaluate(w)
        self.assertEqual((res.decision, res.reason), ("UNKNOWN", "INVALID_WINDOW"))
        self.assertTrue(any(p["code"] == "layer1_invalid" for p in res.problems))

    def test_unknown_build_immediately_invalidates(self):
        res = evaluate(make_window(build="99Z999"))
        self.assertEqual((res.decision, res.reason), ("UNKNOWN", "INVALID_WINDOW"))
        self.assertEqual(res.exit_code, 3)
        self.assertTrue(any(p["code"] == "layer1_invalid" for p in res.problems))

    def test_build_25G429_in_range_allows(self):
        res = evaluate(make_window(build="25G429"))
        self.assertEqual((res.decision, res.reason), ("ALLOW", "STABLE"))
        self.assertTrue(res.window_valid)
        self.assertEqual(res.exit_code, 0)

    def test_build_25G450_in_range_allows(self):
        res = evaluate(make_window(build="25G450"))
        self.assertEqual((res.decision, res.reason), ("ALLOW", "STABLE"))
        self.assertTrue(res.window_valid)
        self.assertEqual(res.exit_code, 0)

    def test_trend_unavailable_invalidates(self):
        w = make_window()
        w[5]["levels"]["4"]["pageouts"] = {"value": None, "unit": "pages", "kind": "counter",
                                           "source": "vm_stat", "provenance": "UNKNOWN",
                                           "reason": "unavailable"}
        self.assertEqual(evaluate(w).decision, "UNKNOWN")

    def test_free_inactive_and_percent_do_not_vote(self):
        w = make_window()
        for p in w:
            p["levels"]["3"]["memorystatus_level"]["value"] = 5
            p["levels"]["1"]["free"]["value"] = 1
        self.assertEqual(evaluate(w).decision, "ALLOW")


if __name__ == "__main__":
    unittest.main()

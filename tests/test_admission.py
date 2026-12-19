"""Invariant 7 (rates) and assumption M2 (window decision)."""

import unittest

from helpers import BOOT, T0, balanced_counters, make_point, make_window
from mmo.admission import evaluate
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

    def test_inconsistent_layer1_invalidates(self):
        w = make_window()
        w[10] = make_point(T0 + 100, counters=balanced_counters(residual=1000), swap_mb=512.0)
        res = evaluate(w)
        self.assertEqual(res.decision, "UNKNOWN")
        self.assertTrue(any(p["code"] == "layer1_invalid" for p in res.problems))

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

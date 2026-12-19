"""Testing-Strategy.md, "Эталонные данные": replay saved research data (build 25G342)."""

import json
import statistics
import unittest

from helpers import BUILD, FIXTURES
from mmo.admission import evaluate
from mmo.envelope import metric_value
from mmo.metrics import RawSnapshot, compute_snapshot, split_warnings
from mmo.parsers import (
    MIB,
    parse_print_disabled,
    parse_print_domain,
    parse_series_file,
    parse_sys_footprint,
)
from mmo.series import compute_rates, quantile_r7

GIB = 1024 * MIB


def load_points(name):
    samples = parse_series_file((FIXTURES / name).read_text())
    points = []
    for s in samples:
        point, _ = split_warnings(compute_snapshot(RawSnapshot(
            timestamp=s.timestamp, sysctl=s.sysctl, vm_stat_text=s.vm_stat_text, build=BUILD)))
        points.append(point)
    return samples, points


def footprints(name):
    text = (FIXTURES / name).read_text()
    blocks = [b for b in text.split("=====") if "sys_footprint" in b] or [text]
    return [parse_sys_footprint(b)["sys_footprint"] for b in blocks]


def free_mib(points):
    return [metric_value(p["levels"]["1"]["free"]) * 16384 / MIB for p in points]


class Baseline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples, cls.points = load_points("baseline_series.txt")

    def test_62_points(self):
        self.assertEqual(len(self.points), 62)

    def test_median_pages_free(self):
        self.assertAlmostEqual(statistics.median(free_mib(self.points)), 4551.7, places=1)
        self.assertAlmostEqual(statistics.median(free_mib(self.points)[10:62]), 4556.5, places=1)
        self.assertAlmostEqual(quantile_r7(free_mib(self.points), 0.5), 4551.7, places=1)

    def test_m1_tolerance_against_saved_series(self):
        # Finding (docs/IMPLEMENTATION-NOTES.md): vm_stat residuals in the saved series reach
        # 547 pages, above the 446-page tolerance of assumption M1. The spec value is kept;
        # this test pins the consequence so a future recalibration is a visible change.
        residuals = [metric_value(p["levels"]["1"]["residual"]) for p in self.points]
        self.assertEqual((min(residuals), max(residuals)), (304, 547))
        flags = [metric_value(p["levels"]["1"]["reconciliation"]) for p in self.points]
        self.assertEqual(flags.count("INCONSISTENT"), 20)
        self.assertEqual(flags.count("VALID"), 42)

    def test_two_sys_footprint_points_are_not_a_series(self):
        start = footprints("baseline_sys_footprint_start.txt")
        end = footprints("baseline_sys_footprint_end.txt")
        self.assertEqual([v // MIB for v in start + end], [8429, 7852])
        self.assertLess(len(start + end), 4)

    def test_old_series_without_boot_time_gives_no_admission(self):
        res = evaluate(self.points[:61])
        self.assertEqual(res.decision, "UNKNOWN")
        self.assertEqual(res.exit_code, 3)

    def test_overrides_counts_and_all_26_entries(self):
        sys_t = parse_print_disabled((FIXTURES / "baseline_print_disabled_system.txt").read_text())
        gui_t = parse_print_disabled((FIXTURES / "baseline_print_disabled_gui.txt").read_text())
        self.assertTrue(sys_t.complete and gui_t.complete)

        def count(t):
            vals = list(t.entries.values())
            return vals.count("EXPLICIT_ENABLED"), vals.count("EXPLICIT_DISABLED")

        self.assertEqual(count(sys_t), (9, 5))
        self.assertEqual(count(gui_t), (7, 5))
        self.assertEqual(len(sys_t.entries) + len(gui_t.entries), 26)
        self.assertEqual(gui_t.entries["com.apple.Siri.agent"], "EXPLICIT_DISABLED")

    def test_service_listing_matches_regardless_of_pid(self):
        listing = parse_print_domain((FIXTURES / "baseline_print_gui_services.txt").read_text())
        self.assertTrue(listing.complete)
        self.assertEqual(listing.services["com.apple.syncdefaultsd"], 710)
        self.assertIsNone(listing.services["com.apple.DataDetectorsLocalSources"])
        gui_t = parse_print_disabled((FIXTURES / "baseline_print_disabled_gui.txt").read_text())
        # Siri.agent has an EXPLICIT_DISABLED override; its registration is independent.
        self.assertIn("com.apple.Siri.agent", gui_t.entries)


class LoadNormal(unittest.TestCase):
    def test_73_points_and_max_load_at_15(self):
        samples, _ = load_points("load_normal_series.txt")
        self.assertEqual(len(samples), 73)
        self.assertEqual(samples[0].index, 0)
        loads = [s.load_1m for s in samples]
        self.assertEqual(max(loads), 2.07)
        self.assertEqual(loads.index(2.07), 15)

    def test_sys_footprint_difference_with_baseline(self):
        b_start, b_end = (footprints("baseline_sys_footprint_start.txt")[0],
                          footprints("baseline_sys_footprint_end.txt")[0])
        l_start, l_end = (footprints("load_normal_sys_footprint_start.txt")[0],
                          footprints("load_normal_sys_footprint_end.txt")[0])
        self.assertEqual(round((l_start - b_start) / GIB, 2), 0.88)
        self.assertEqual(round((l_end - b_end) / GIB, 2), 1.31)
        self.assertNotEqual(round((l_start - b_start) / GIB, 1), 1.2)

    def test_binary_and_decimal_units_are_not_mixed(self):
        # VERIFICATION.md 6: 1801 MB (footprint's MB = MiB) is 1.76 GiB, not 1.6.
        self.assertEqual(round(1801 * MIB / GIB, 2), 1.76)


class LoadNormal3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples, cls.points = load_points("load_normal_3_series.txt")

    def test_61_warn_points(self):
        self.assertEqual(len(self.points), 61)
        levels = [metric_value(p["levels"]["3"]["pressure_level"]) for p in self.points]
        self.assertTrue(all(lv == 2 for lv in levels))

    def test_swapouts_growth(self):
        first = metric_value(self.points[0]["levels"]["4"]["swapouts"])
        last = metric_value(self.points[-1]["levels"]["4"]["swapouts"])
        self.assertEqual(last - first, 30236)

    def test_decision_defer_warn_even_if_percent_changes(self):
        res = evaluate(self.points)
        self.assertEqual((res.decision, res.reason), ("DEFER", "WARN"))
        self.assertEqual(res.exit_code, 3)  # no boot_time in the old series: not a valid window
        for p in self.points:
            p["levels"]["3"]["memorystatus_level"]["value"] = 99
        self.assertEqual(evaluate(self.points).decision, "DEFER")

    def test_m1_flags_in_working_load(self):
        flags = [metric_value(p["levels"]["1"]["reconciliation"]) for p in self.points]
        self.assertEqual(flags.count("INCONSISTENT"), 16)

    def test_no_invented_continuity(self):
        rates = compute_rates(self.points)
        self.assertTrue(all(b["reason"] == "boot_time_unknown" for b in rates.breaks))


class OtherSets(unittest.TestCase):
    def test_load_normal_2_has_only_precheck(self):
        manifest = json.loads((FIXTURES / "manifest.json").read_text())
        self.assertEqual(manifest["load_normal_2"], ["precheck.txt"])

    def test_zero_completed_pairs(self):
        manifest = json.loads((FIXTURES / "manifest.json").read_text())
        completed = [
            name for name, files in manifest["experiment_pairs"].items()
            if all(files.get(f, 0) > 0 for f in ("before_10min.txt", "after_10min.txt",
                                                 "before_footprint.txt", "after_footprint.txt"))
        ]
        self.assertEqual(completed, [])

    def test_control_2_footprint_drops_without_any_action(self):
        before = footprints("control_2_before_footprint.txt")
        after = footprints("control_2_after_footprint.txt")
        self.assertEqual(len(before), 4)
        self.assertEqual(len(after), 4)
        self.assertLess(statistics.median(after), statistics.median(before))
        # A drop in a control run means before/after differences cannot prove savings.
        from mmo.plan import RECOVERY_LIMITATIONS
        self.assertTrue(any("not established" in t for t in RECOVERY_LIMITATIONS))


if __name__ == "__main__":
    unittest.main()

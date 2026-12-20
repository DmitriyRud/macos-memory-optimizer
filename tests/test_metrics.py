"""Memory-Metrics.md: layers 0-5, the eight invariants, assumption M1."""

import unittest

from helpers import (
    BUILD,
    PAGE,
    T0,
    USABLE_BYTES,
    balanced_counters,
    make_point,
    make_window,
    sysctl_values,
    vm_stat_text,
)
from mmo import admission
from mmo.envelope import is_metric, metric_value
from mmo.metrics import RawSnapshot, compute_snapshot
from mmo.parsers import counters_from_mach


def walk_metrics(obj, path=""):
    if is_metric(obj):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_metrics(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_metrics(v, f"{path}[{i}]")


class LayerOneBalance(unittest.TestCase):
    def test_balanced_snapshot_is_valid(self):
        p = make_point()
        self.assertEqual(metric_value(p["levels"]["1"]["residual"]), 0)
        self.assertEqual(metric_value(p["levels"]["1"]["layer1_unexplained_pages"]), 0)
        self.assertEqual(metric_value(p["levels"]["1"]["reconciliation"]), "VALID")
        self.assertFalse(p["inconsistent_snapshot"])

    def test_layer1_unexplained_pages_matches_layer1_formula(self):
        counters = balanced_counters(residual=123)
        p = make_point(counters=counters)
        expected = USABLE_BYTES // PAGE - sum(counters[key] for key in (
            "free", "speculative", "active", "inactive", "throttled", "wired",
            "compressor_occupied"))
        diagnostic = p["levels"]["1"]["layer1_unexplained_pages"]
        self.assertEqual(metric_value(diagnostic), expected)
        self.assertEqual(metric_value(diagnostic), metric_value(p["levels"]["1"]["residual"]))
        self.assertEqual(diagnostic["unit"], "pages")
        self.assertEqual(diagnostic["provenance"], "COMPUTED")

    def test_residual_tolerance_446_valid_447_inconsistent(self):
        for residual, expected in ((446, "VALID"), (-446, "VALID"),
                                   (447, "INCONSISTENT"), (-447, "INCONSISTENT")):
            with self.subTest(residual=residual):
                p = make_point(counters=balanced_counters(residual=residual))
                self.assertEqual(metric_value(p["levels"]["1"]["residual"]), residual)
                self.assertEqual(
                    metric_value(p["levels"]["1"]["layer1_unexplained_pages"]), residual)
                self.assertEqual(metric_value(p["levels"]["1"]["reconciliation"]), expected)
                self.assertEqual(p["inconsistent_snapshot"], expected == "INCONSISTENT")

    def test_unverified_build_makes_reconciliation_unknown(self):
        p = make_point(build="99Z999")
        rec = p["levels"]["1"]["reconciliation"]
        self.assertEqual(rec["provenance"], "UNKNOWN")
        self.assertIn("99Z999", rec["reason"])
        self.assertEqual(p["levels"]["1"]["tolerance"]["provenance"], "UNKNOWN")

    def test_missing_component_makes_reconciliation_unknown(self):
        counters = balanced_counters()
        del counters["throttled"]
        p = make_point(counters=counters)
        self.assertEqual(p["levels"]["1"]["sum"]["provenance"], "UNKNOWN")
        self.assertEqual(p["levels"]["1"]["reconciliation"]["provenance"], "UNKNOWN")
        self.assertIsNone(p["levels"]["1"]["throttled"]["value"])

    def test_same_balance_through_mach_and_vm_stat_4k_and_16k(self):
        for page in (4096, 16384):
            with self.subTest(page=page):
                total = USABLE_BYTES // page
                c = balanced_counters(total)
                vm = make_point(counters=c, page_size=page)
                mach_fields = {
                    "free_count": c["free"] + c["speculative"],  # Mach includes speculative
                    "speculative_count": c["speculative"], "active_count": c["active"],
                    "inactive_count": c["inactive"], "throttled_count": c["throttled"],
                    "wire_count": c["wired"], "compressor_page_count": c["compressor_occupied"],
                    "external_page_count": c["file_backed"],
                    "internal_page_count": c["anonymous"], "purgeable_count": c["purgeable"],
                    "total_uncompressed_pages_in_compressor": c["compressor_stored"],
                    "pageouts": c["pageouts"], "swapouts": c["swapouts"],
                }
                raw = RawSnapshot(timestamp=T0, sysctl=sysctl_values(page),
                                  vm_counters=counters_from_mach(mach_fields), vm_page_size=page,
                                  vm_source="mach", build=BUILD)
                mach = compute_snapshot(raw)
                for key in ("free", "sum", "residual", "reconciliation"):
                    self.assertEqual(metric_value(vm["levels"]["1"][key]),
                                     metric_value(mach["levels"]["1"][key]), key)
                self.assertEqual(
                    metric_value(vm["levels"]["1"]["layer1_unexplained_pages"]),
                    metric_value(mach["levels"]["1"]["layer1_unexplained_pages"]),
                )
                self.assertEqual(metric_value(vm["levels"]["1"]["residual"]), 0)

    def test_page_size_conflict_marks_snapshot_inconsistent(self):
        raw = RawSnapshot(timestamp=T0, sysctl=sysctl_values(4096),
                          vm_stat_text=vm_stat_text(balanced_counters(), 16384), build=BUILD)
        p = compute_snapshot(raw)
        self.assertTrue(p["inconsistent_snapshot"])
        self.assertEqual(p["levels"]["0"]["page_size"]["provenance"], "UNKNOWN")
        self.assertEqual(metric_value(p["levels"]["1"]["reconciliation"]), "INCONSISTENT")
        self.assertTrue(any(w["code"] == "page_size_conflict" for w in p["_warnings"]))

    def test_usable_memory_not_whole_pages_is_inconsistent(self):
        raw = RawSnapshot(timestamp=T0, sysctl=sysctl_values(PAGE, usable=USABLE_BYTES + 1),
                          vm_stat_text=vm_stat_text(balanced_counters()), build=BUILD)
        p = compute_snapshot(raw)
        self.assertTrue(p["inconsistent_snapshot"])

    def test_immediately_free_is_free_plus_speculative_only(self):
        c = balanced_counters()
        p = make_point(counters=c)
        self.assertEqual(metric_value(p["levels"]["1"]["immediately_free"]),
                         (c["free"] + c["speculative"]) * PAGE)


class Invariants(unittest.TestCase):
    def test_inv1_2_8_rss_inactive_and_ui_estimates_do_not_change_decision(self):
        base = admission.evaluate(make_window())
        # Move pages between inactive and active while keeping the balance; the decision
        # must not depend on inactive (invariant 2) and there is no RSS/AM input at all.
        shifted = make_window()
        for p in shifted:
            p["levels"]["1"]["inactive"]["value"] += 50000
            p["levels"]["1"]["active"]["value"] -= 50000
            p["levels"]["5"]["app_memory"] = 123
        self.assertEqual(admission.evaluate(shifted).decision, base.decision)
        self.assertEqual(base.decision, "ALLOW")

    def test_inv2_inactive_never_counted_as_available(self):
        c = balanced_counters()
        p = make_point(counters=c)
        for path, m in walk_metrics(p):
            if m["unit"] == "bytes" and "available" in path:
                self.fail(f"unexpected availability metric {path}")
        self.assertNotIn("inactive", p["levels"]["1"]["immediately_free"]["source"])

    def test_gpu_and_stored_do_not_increase_physical_total(self):
        c = balanced_counters()
        bigger = dict(c, compressor_stored=c["compressor_stored"] * 10)
        a, b = make_point(counters=c), make_point(counters=bigger)
        self.assertEqual(metric_value(a["levels"]["1"]["sum"]),
                         metric_value(b["levels"]["1"]["sum"]))

    def test_inv4_percent_is_never_converted_to_bytes(self):
        p = make_point()
        self.assertEqual(p["levels"]["3"]["memorystatus_level"]["unit"], "percent")
        for path, m in walk_metrics(p):
            if "memorystatus_level" in m["source"]:
                self.assertEqual(m["unit"], "percent", path)

    def test_zero_occupied_gives_unknown_ratio(self):
        c = balanced_counters(compressor_stored=0)
        c["free"] += c["compressor_occupied"]
        c["compressor_occupied"] = 0
        p = make_point(counters=c)
        ratio = p["levels"]["2"]["compression_ratio"]
        self.assertEqual(ratio["provenance"], "UNKNOWN")
        self.assertIn("zero", ratio["reason"])

    def test_inv6_every_metric_has_source_and_provenance(self):
        p = make_point()
        for path, m in walk_metrics(p):
            self.assertTrue(m["source"], path)
            if m["provenance"] == "UNKNOWN":
                self.assertIsNone(m["value"], path)
                self.assertTrue(m["reason"], path)

    def test_inv6_unavailable_source_is_unknown_not_zero(self):
        raw = RawSnapshot(timestamp=T0, sysctl={}, vm_stat_text=None, build=BUILD)
        p = compute_snapshot(raw)
        for layer, key in (("1", "free"), ("3", "pressure_level"), ("4", "swap_used"),
                           ("4", "pageouts")):
            m = p["levels"][layer][key]
            self.assertEqual(m["provenance"], "UNKNOWN", key)
            self.assertIsNone(m["value"])

    def test_real_zero_is_measured(self):
        p = make_point(swap_mb=0.0)
        self.assertEqual(p["levels"]["4"]["swap_used"]["value"], 0)
        self.assertEqual(p["levels"]["4"]["swap_used"]["provenance"], "MEASURED")

    def test_unknown_pressure_code(self):
        p = make_point(level=3)
        self.assertEqual(p["levels"]["3"]["pressure_level"]["provenance"], "UNKNOWN")
        self.assertIn("3", p["levels"]["3"]["pressure_level"]["reason"])

    def test_pressure_mapping(self):
        for code, state in ((1, "NORMAL"), (2, "WARN"), (4, "CRITICAL")):
            p = make_point(level=code)
            self.assertEqual(metric_value(p["levels"]["3"]["pressure_state"]), state)

    def test_kinds_gauge_and_counter(self):
        p = make_point()
        self.assertEqual(p["levels"]["4"]["swap_used"]["kind"], "gauge")
        self.assertEqual(p["levels"]["4"]["pageouts"]["kind"], "counter")
        self.assertEqual(p["levels"]["4"]["swapouts"]["kind"], "counter")

    def test_layer5_is_omitted(self):
        self.assertTrue(make_point()["levels"]["5"]["omitted"])

    def test_layer2_mismatch_warns(self):
        c = balanced_counters(file_backed=1)
        raw = RawSnapshot(timestamp=T0, sysctl=sysctl_values(), vm_stat_text=vm_stat_text(c),
                          build=BUILD)
        p = compute_snapshot(raw)
        self.assertTrue(any(w["code"] == "layer2_mismatch" for w in p["_warnings"]))
        self.assertFalse(p["inconsistent_snapshot"])  # layer 2 never enters the layer 1 sum


if __name__ == "__main__":
    unittest.main()

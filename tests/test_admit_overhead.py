"""`mmo admit`: measured process overhead of qwen3.5:4b, and no change for other models."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from helpers import PAGE, SystemState, balanced_counters, make_window
from llm_helpers import DISK_4B, DISK_9B, QWEN_4B, QWEN_9B, config_4b, config_9b, write_store
from mmo import llm_estimate as le
from mmo.admission import evaluate
from mmo.config import DEFAULT_POLICY
from mmo.verdict import combine, measured_overhead
from test_estimate_cli import KV_4096, EstimateCase

SIZE_4B = DISK_4B + KV_4096  # 3.81 GiB
OVERHEAD = DEFAULT_POLICY.qwen3_5_4b_overhead_mib * le.MIB
MEASURED_MAX = 2_280_718_200  # the largest of the four runs
OTHER = "other:4b"  # the same files as qwen3.5:4b under a name without measurements
UNCALIBRATED = "engine_overhead_uncalibrated"


def with_available(num_bytes: int) -> SystemState:
    """A calm machine with this much free + file-backed memory."""
    pages = num_bytes // PAGE
    free = pages // 2
    state = SystemState()
    state.counters = balanced_counters(free=free, active=500_000 - free, file_backed=pages - free)
    return state


class OverheadCase(EstimateCase):
    def setUp(self) -> None:
        super().setUp()
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())
        write_store(self.root, OTHER, DISK_4B, config_4b())
        write_store(self.root, QWEN_9B, DISK_9B, config_9b())

    def admit(self, ref: str, available: int, *args: str) -> dict[str, Any]:
        _, env = self.estimate(ref, *args, state=with_available(available), command="admit")
        return env

    def policy(self, mib: int) -> tuple[str, str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "mmo.toml"
        path.write_text(f"[admission]\nqwen3_5_4b_overhead_mib = {mib}\n", encoding="utf-8")
        return "--policy", str(path)

    def warning_codes(self, env: dict[str, Any]) -> list[str]:
        return [w["code"] for w in env["warnings"]]


class CalibratedModel(OverheadCase):
    def test_default_covers_every_measured_run(self):
        self.assertGreaterEqual(OVERHEAD, MEASURED_MAX)
        self.assertLess(OVERHEAD - MEASURED_MAX, le.MIB)

    def test_less_than_size_plus_overhead_is_never_allowed(self):
        for available in (SIZE_4B, 5 * le.GIB, SIZE_4B + MEASURED_MAX, SIZE_4B + OVERHEAD - PAGE):
            with self.subTest(available=available):
                data = self.admit(QWEN_4B, available)["data"]
                self.assertEqual(data["window"]["decision"], "ALLOW")
                self.assertEqual(
                    (data["decision"], data["reason"]), ("DEFER", "NOT_ENOUGH_FREE_MEMORY")
                )

    def test_reserve_applies_to_the_whole_peak(self):
        edge = int((SIZE_4B + OVERHEAD) / le.DEFAULT_BORDERLINE_RATIO)
        self.assertEqual(self.admit(QWEN_4B, edge - 2 * PAGE)["data"]["reason"], "MODEL_TIGHT")
        env = self.admit(QWEN_4B, edge + 2 * PAGE)
        self.assertEqual(env["data"]["decision"], "ALLOW")
        report = env["data"]["estimate"]
        self.assertEqual(report["required"]["value"], SIZE_4B + OVERHEAD)
        self.assertEqual(report["engine_overhead"]["value"], OVERHEAD)
        self.assertTrue(report["engine_overhead_calibrated"])
        self.assertNotIn(UNCALIBRATED, self.warning_codes(env))

    def test_value_is_overridden_in_the_config(self):
        available = 5 * le.GIB
        self.assertEqual(self.admit(QWEN_4B, available)["data"]["decision"], "DEFER")
        env = self.admit(QWEN_4B, available, *self.policy(100))
        self.assertEqual(env["data"]["decision"], "ALLOW")
        self.assertEqual(env["data"]["policy_config"]["qwen3_5_4b_overhead_mib"], 100)
        self.assertEqual(env["data"]["estimate"]["engine_overhead"]["value"], 100 * le.MIB)
        self.assertIn(UNCALIBRATED, self.warning_codes(env))  # below the measured value
        available = 8 * le.GIB
        self.assertEqual(self.admit(QWEN_4B, available)["data"]["decision"], "ALLOW")
        env = self.admit(QWEN_4B, available, *self.policy(5000))
        self.assertEqual(env["data"]["decision"], "DEFER")

    def test_request_above_the_measured_conditions_is_marked(self):
        for args in (("--context", "8192"), ("--batch", "2")):
            with self.subTest(args=args):
                env = self.admit(QWEN_4B, 10 * le.GIB, *args)
                self.assertEqual(env["data"]["estimate"]["engine_overhead"]["value"], OVERHEAD)
                self.assertIn(UNCALIBRATED, self.warning_codes(env))

    def test_estimate_command_is_unchanged(self):
        _, env = self.estimate(QWEN_4B)
        self.assertEqual(env["data"]["required"]["value"], SIZE_4B)


class OtherModels(OverheadCase):
    def test_only_the_measured_model_has_an_overhead(self):
        for ref in (QWEN_4B, "library/qwen3.5:4b", "Qwen3.5:4B"):
            self.assertIsNotNone(measured_overhead(ref, 4096, 1), ref)
        for ref in (QWEN_9B, "qwen3.5", "qwen3.5:4b-q8", "someone/qwen3.5:4b", OTHER):
            self.assertIsNone(measured_overhead(ref, 4096, 1), ref)

    def test_decisions_are_the_same_as_without_the_overhead(self):
        window = evaluate(make_window())
        seen = set()
        for ref in (QWEN_9B, OTHER):
            for gib in (3, 4, 5, 6, 7, 8, 9, 10):
                with self.subTest(model=ref, gib=gib):
                    state = with_available(gib * le.GIB)
                    _, plain = self.estimate(ref, state=state)
                    fit = plain["data"]["fit"]
                    before = combine(
                        window,
                        {"code": fit["status"], "reason_codes": fit["reason_codes"]},
                        "",
                        True,
                    )
                    for args in ((), self.policy(9000)):
                        env = self.admit(ref, gib * le.GIB, *args)
                        data = env["data"]
                        self.assertEqual(
                            (data["decision"], data["reason"], env["exit_code"]),
                            (before.decision, before.reason, before.exit_code),
                        )
                        self.assertEqual(data["estimate"]["required"], plain["data"]["required"])
                        self.assertFalse(data["estimate"]["engine_overhead_calibrated"])
                        self.assertIn(UNCALIBRATED, self.warning_codes(env))
                    seen.add(before.decision)
        self.assertEqual(seen, {"ALLOW", "DEFER"})

    def test_known_thresholds_did_not_move(self):
        for ref, size in ((QWEN_9B, DISK_9B + KV_4096), (OTHER, SIZE_4B)):
            edge = int(size / le.DEFAULT_BORDERLINE_RATIO)
            for available, reason in (
                (size - PAGE, "NOT_ENOUGH_FREE_MEMORY"),
                (edge - 2 * PAGE, "MODEL_TIGHT"),
                (edge + 2 * PAGE, "FITS_AND_STABLE"),
            ):
                with self.subTest(model=ref, reason=reason):
                    self.assertEqual(self.admit(ref, available)["data"]["reason"], reason)


if __name__ == "__main__":
    unittest.main()

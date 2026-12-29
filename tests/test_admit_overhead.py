"""`mmo admit`: measured process overhead of qwen3.5:4b, and no ALLOW without a measured one."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from helpers import PAGE, SystemState, balanced_counters, make_window, run_cli
from llm_helpers import DISK_4B, DISK_9B, QWEN_4B, QWEN_9B, config_4b, config_9b, write_store
from mmo import llm_estimate as le
from mmo import model_sources as ms
from mmo.admission import evaluate
from mmo.config import DEFAULT_POLICY
from mmo.consumer import admission_permits
from mmo.overhead import CALIBRATION_PROFILE, CALIBRATION_RUNS, engine_overhead
from mmo.verdict import combine
from test_estimate_cli import KV_4096, EstimateCase

SIZE_4B = DISK_4B + KV_4096  # 3.81 GiB
OVERHEAD = DEFAULT_POLICY.qwen3_5_4b_overhead_mib * le.MIB
MEASURED_MAX = 2_280_718_200  # the largest of the four runs
LONG_MEASURED = 3_612_901_360
LONG_OVERHEAD = 3446 * le.MIB
OTHER = "other:4b"  # the same files as qwen3.5:4b under a name without measurements
UNCALIBRATED = "engine_overhead_uncalibrated"
NOT_MEASURED = ("UNKNOWN", "ENGINE_OVERHEAD_UNCALIBRATED")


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

    def policy(self, mib: int | str) -> tuple[str, str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "mmo.toml"
        path.write_text(f"[admission]\nqwen3_5_4b_overhead_mib = {mib}\n", encoding="utf-8")
        return "--policy", str(path)

    def warning_codes(self, env: dict[str, Any]) -> list[str]:
        return [w["code"] for w in env["warnings"]]

    def assert_not_measured(self, env: dict[str, Any]) -> None:
        data = env["data"]
        self.assertEqual((data["decision"], data["reason"]), NOT_MEASURED)
        self.assertEqual((data["answer"], env["exit_code"]), ("неизвестно", 3))
        self.assertIn(UNCALIBRATED, self.warning_codes(env))
        self.assertFalse(admission_permits(json.dumps(env), env["exit_code"]))


class CalibratedModel(OverheadCase):
    def test_default_covers_every_4096_run(self):
        self.assertEqual(OVERHEAD, 2176 * le.MIB)
        self.assertGreaterEqual(OVERHEAD, MEASURED_MAX)
        self.assertLess(OVERHEAD - MEASURED_MAX, le.MIB)

    def test_less_than_size_plus_overhead_is_never_allowed(self):
        for available in (SIZE_4B, 5 * le.GIB, SIZE_4B + MEASURED_MAX, SIZE_4B + OVERHEAD,
                          SIZE_4B + LONG_OVERHEAD - PAGE):
            with self.subTest(available=available):
                data = self.admit(QWEN_4B, available)["data"]
                self.assertEqual(data["window"]["decision"], "ALLOW")
                self.assertEqual(
                    (data["decision"], data["reason"]), ("DEFER", "NOT_ENOUGH_FREE_MEMORY")
                )

    def test_reserve_applies_to_the_whole_peak(self):
        edge = int((SIZE_4B + LONG_OVERHEAD) / le.DEFAULT_BORDERLINE_RATIO)
        self.assertEqual(self.admit(QWEN_4B, edge - 2 * PAGE)["data"]["reason"], "MODEL_TIGHT")
        env = self.admit(QWEN_4B, edge + 2 * PAGE)
        self.assertEqual(env["data"]["decision"], "ALLOW")
        report = env["data"]["estimate"]
        self.assertEqual(report["required"]["value"], SIZE_4B + LONG_OVERHEAD)
        self.assertEqual(report["engine_overhead"]["value"], LONG_OVERHEAD)
        self.assertTrue(report["engine_overhead_calibrated"])
        self.assertNotIn(UNCALIBRATED, self.warning_codes(env))

    def test_config_wins_only_when_it_is_larger_than_the_measurement(self):
        # A smaller value cannot open the admission: the measurement is counted instead.
        env = self.admit(QWEN_4B, 5 * le.GIB, *self.policy(100))
        self.assertEqual(env["data"]["reason"], "NOT_ENOUGH_FREE_MEMORY")
        self.assertEqual(env["data"]["policy_config"]["qwen3_5_4b_overhead_mib"], 100)
        self.assertEqual(env["data"]["estimate"]["engine_overhead"]["value"], LONG_MEASURED)
        self.assertIn("engine_overhead_config_ignored", self.warning_codes(env))
        self.assertNotIn(UNCALIBRATED, self.warning_codes(env))
        # 8 GiB no longer leaves the 15% reserve with the covering 8K measurement.
        self.assertEqual(self.admit(QWEN_4B, 8 * le.GIB)["data"]["reason"], "MODEL_TIGHT")
        available = 9 * le.GIB
        for value, decision, counted in (
            (100, "ALLOW", LONG_MEASURED),
            ('"measured"', "ALLOW", LONG_MEASURED),
            (2176, "ALLOW", LONG_OVERHEAD),
            (5000, "DEFER", 5000 * le.MIB),
        ):
            with self.subTest(value=value):
                env = self.admit(QWEN_4B, available, *self.policy(value))
                self.assertEqual(env["data"]["decision"], decision)
                self.assertEqual(env["data"]["estimate"]["engine_overhead"]["value"], counted)
        self.assertNotIn("engine_overhead_config_ignored", self.warning_codes(
            self.admit(QWEN_4B, available, *self.policy('"measured"'))))

    def test_request_above_the_measured_conditions_is_not_allowed(self):
        for args, expected in (
            (("--context", "16384"), LONG_MEASURED),
            (("--batch", "2"), LONG_MEASURED),
            (("--engine", "llama.cpp"), LONG_MEASURED),
        ):
            with self.subTest(args=args):
                env = self.admit(QWEN_4B, 10 * le.GIB, *args)
                self.assertEqual(env["data"]["estimate"]["engine_overhead"]["value"], expected)
                self.assert_not_measured(env)

    def test_long_context_works_from_files_and_packaged_snapshot(self):
        args = ("--context", "8192")
        env = self.admit(QWEN_4B, 10 * le.GIB, *args)
        self.assertEqual(env["data"]["decision"], "ALLOW")
        self.assertTrue(env["data"]["estimate"]["engine_overhead_calibrated"])
        measured = self.admit(QWEN_4B, 10 * le.GIB, *args, *self.policy('"measured"'))
        self.assertEqual(measured["data"]["estimate"]["engine_overhead"]["value"], LONG_MEASURED)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            le, "default_llm_runs_dir", return_value=Path(tmp)
        ):
            packaged = self.admit(QWEN_4B, 10 * le.GIB, *args)
            self.assertEqual(packaged["data"]["decision"], "ALLOW")
            self.assertEqual(
                packaged["data"]["estimate"]["engine_overhead"]["value"], LONG_OVERHEAD
            )
            self.assertTrue(packaged["data"]["estimate"]["engine_overhead_calibrated"])
            self.assert_not_measured(self.admit(QWEN_4B, 10 * le.GIB, "--context", "16384"))

    def test_estimate_and_admit_show_the_same_overhead(self):
        available = 8 * le.GIB
        for args, counted in (
            ((), LONG_OVERHEAD),
            (("--context", "2048"), LONG_OVERHEAD),
            (("--context", "4096"), LONG_OVERHEAD),
            (("--context", "8192"), LONG_OVERHEAD),
            (self.policy(5000), 5000 * le.MIB),
            (self.policy(100), LONG_MEASURED),
            (self.policy('"measured"'), LONG_MEASURED),
        ):
            with self.subTest(args=args[:1], counted=counted):
                _, plain = self.estimate(QWEN_4B, *args, state=with_available(available))
                report = self.admit(QWEN_4B, available, *args)["data"]["estimate"]
                self.assertEqual(plain["data"]["engine_overhead"]["value"], counted)
                for key in ("engine_overhead", "engine_overhead_calibrated", "required", "fit"):
                    self.assertEqual(plain["data"][key], report[key])

    def test_interruption_cannot_be_replaced_by_packaged_measurement_or_policy(self):
        run = {"model": QWEN_4B, "ctx": 4096, "batch": 1,
               "status": "aborted_warn", "measured_overhead_bytes": 100, "peak": 500}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            le, "default_llm_runs_dir", return_value=Path(tmp)
        ):
            (Path(tmp) / "run.json").write_text(json.dumps(run), "utf-8")
            for args in ((), ("--engine", "mlx"), self.policy(5000), self.policy('"measured"')):
                with self.subTest(args=args):
                    env = self.admit(QWEN_4B, 10 * le.GIB, *args)
                    self.assert_not_measured(env)
                    self.assertIsNone(env["data"]["estimate"]["engine_overhead"]["value"])

    def test_profile_conflict_cannot_fall_back_to_packaged_measurement(self):
        run = {"model": QWEN_4B, "engine": "mlx", "ctx": 4096, "batch": 1,
               "measured_overhead_bytes": 100, "engine_version": "v1",
               "weights_id": "a", "prefill_block": 512, "mtp": False}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            le, "default_llm_runs_dir", return_value=Path(tmp)
        ):
            (Path(tmp) / "run.json").write_text(json.dumps([run, dict(run, mtp=True)]), "utf-8")
            for args in ((), ("--weights-id", "wrong"), ("--engine-version", "v2"),
                         ("--prefill-block", "1024")):
                with self.subTest(args=args):
                    self.assert_not_measured(self.admit(QWEN_4B, 10 * le.GIB, *args))
            # One of the two profiles is selected, but it is not the build of this Mac.
            env = self.admit(QWEN_4B, 10 * le.GIB, "--mtp", "false")
            self.assert_not_measured(env)
            self.assertEqual(env["data"]["estimate"]["engine_overhead"]["value"], OVERHEAD)
        for args in (("--mtp", "true"), ("--engine-version", "v2"), ("--weights-id", "a"),
                     ("--prefill-block", "1024")):
            with self.subTest(args=args):
                self.assert_not_measured(self.admit(QWEN_4B, 10 * le.GIB, *args))
        for args in (
            ("--mtp", "false"),
            ("--engine-version", CALIBRATION_PROFILE["engine_version"]),
            ("--weights-id", CALIBRATION_PROFILE["weights_id"]),
            ("--prefill-block", str(CALIBRATION_PROFILE["prefill_block"])),
        ):
            with self.subTest(matching=args):
                env = self.admit(QWEN_4B, 10 * le.GIB, *args)
                self.assertEqual(env["data"]["decision"], "ALLOW")

    def test_legacy_profile_never_allows_even_when_covering_context_and_batch(self):
        complete = {
            "model": OTHER,
            "engine": "mlx",
            "engine_version": "Ollama 0.40.23",
            "weights_id": ms.artifact_id(OTHER, self.root),
            "prefill_block": 2048,
            "mtp": False,
            "ctx": 8192,
            "batch": 1,
            "measured_overhead_bytes": 1_000_000_000,
        }
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            le, "default_llm_runs_dir", return_value=Path(tmp)
        ):
            # Full profile allows in calm conditions.
            (Path(tmp) / "run.json").write_text(json.dumps(complete), "utf-8")
            ok = self.admit(OTHER, 10 * le.GIB)
            self.assertEqual(ok["data"]["decision"], "ALLOW")
            self.assertTrue(admission_permits(json.dumps(ok), ok["exit_code"]))

            # Missing or unknown profile field makes the run legacy: never ALLOW.
            for field, missing in (
                ("engine_version", None),
                ("engine_version", "unknown"),
                ("weights_id", None),
                ("weights_id", "unknown"),
                ("prefill_block", None),
                ("prefill_block", "unknown"),
                ("mtp", None),
                ("mtp", "unknown"),
            ):
                with self.subTest(field=field, missing=missing):
                    legacy_run = {**complete, field: missing}
                    (Path(tmp) / "run.json").write_text(json.dumps(legacy_run), "utf-8")
                    env = self.admit(OTHER, 10 * le.GIB)
                    self.assert_not_measured(env)
                    self.assertIn("профиль калибровки не полный", env["data"]["explanation"])
                    self.assertEqual(
                        env["data"]["estimate"]["engine_overhead"]["provenance"], "APPROXIMATE"
                    )
                    # Tight or short memory still defers using the legacy measurement.
                    tight = self.admit(OTHER, 5 * le.GIB)
                    self.assertEqual(tight["data"]["decision"], "DEFER")

            # Even for qwen3.5:4b with a larger configured overhead, legacy cannot give ALLOW.
            legacy_4b = {**complete, "model": QWEN_4B, "weights_id": "unknown"}
            (Path(tmp) / "run.json").write_text(json.dumps(legacy_4b), "utf-8")
            for args in ((), self.policy(5000), self.policy('"measured"')):
                with self.subTest(legacy_4b_args=args):
                    env = self.admit(QWEN_4B, 10 * le.GIB, *args)
                    self.assertNotEqual(env["data"]["decision"], "ALLOW")
                    if env["data"]["decision"] == "UNKNOWN":
                        self.assertIn("профиль калибровки не полный", env["data"]["explanation"])
                    self.assertFalse(admission_permits(json.dumps(env), env["exit_code"]))

    def test_verdict_blocks_legacy_or_incomplete_profile_even_if_calibrated_flag_set(self):
        window = evaluate(make_window())
        fit = {"code": "FITS", "reason_codes": []}
        incomplete_profile = {**CALIBRATION_PROFILE, "mtp": None}
        same = {"confirmed": True}
        for bad in (
            {"bytes": 1, "calibrated": True, "legacy": True, "note": None, "identity": same},
            {"bytes": 1, "calibrated": True, "legacy": False, "profile": incomplete_profile,
             "note": None, "identity": same},
        ):
            result = combine(window, fit, "ok", True, bad, None)
            self.assertEqual((result.decision, result.reason), NOT_MEASURED)
            self.assertIn("профиль калибровки не полный", result.explanation)

    def test_report_files_and_packaged_values_are_the_same_runs(self):
        # Verify each packaged run matches its report file and both contexts match repo behavior.
        report_files = (
            ("2026-12-26-calibration.json", CALIBRATION_RUNS[0]),
            ("2026-12-28-4b-long-context.json", CALIBRATION_RUNS[1]),
        )
        runs_dir = le.default_llm_runs_dir()
        for filename, packaged_run in report_files:
            with self.subTest(file=filename), tempfile.TemporaryDirectory() as tmp:
                runs = Path(tmp)
                src = runs_dir / filename
                (runs / filename).write_bytes(src.read_bytes())
                cal = le.calibrate_engine_overhead(
                    runs,
                    model=QWEN_4B,
                    engine=packaged_run["engine"],
                    context_tokens=packaged_run["context_tokens"],
                    batch=packaged_run["batch"],
                )
                self.assertEqual((cal["calibrated"], cal["legacy"]), (True, False))
                self.assertEqual(cal["bytes"], packaged_run["bytes"])
                self.assertEqual(cal["profile"], CALIBRATION_PROFILE)
        self.assertEqual(CALIBRATION_RUNS[0]["bytes"], MEASURED_MAX)
        self.assertEqual(CALIBRATION_RUNS[1]["bytes"], LONG_MEASURED)
        for context, batch, engine in (
            (2048, 1, None),
            (4096, 1, None),
            (4096, 1, "mlx"),
            (8192, 1, None),
            (8192, 1, "mlx"),
            (16384, 1, None),
            (4096, 2, None),
            (4096, 1, "llama.cpp"),
        ):
            with self.subTest(context=context, batch=batch, engine=engine):
                # An installed package has no docs directory: the answer stays the same.
                here = engine_overhead(QWEN_4B, context, batch, engine=engine, runs_dir=runs_dir)
                packaged = engine_overhead(QWEN_4B, context, batch, engine=engine,
                                           runs_dir=Path("/nonexistent"))
                for key in ("bytes", "calibrated", "provenance", "profile", "legacy",
                            "sample_count", "evidence_class"):
                    self.assertEqual(here[key], packaged[key], key)
                self.assertEqual(bool(here["note"]), not here["calibrated"])
                if context in (4096, 8192) and batch == 1 and engine in (None, "mlx"):
                    self.assertEqual(packaged["bytes"], LONG_OVERHEAD)
                    self.assertTrue(packaged["calibrated"])


class OtherModels(OverheadCase):
    def test_only_the_measured_model_has_an_overhead(self):
        for ref in (QWEN_4B, "library/qwen3.5:4b", "Qwen3.5:4B"):
            self.assertTrue(engine_overhead(ref, 4096, 1)["calibrated"], ref)
        for ref in (QWEN_9B, "qwen3.5", "qwen3.5:4b-q8", "someone/qwen3.5:4b", OTHER):
            self.assertIsNone(engine_overhead(ref, 4096, 1)["bytes"], ref)

    def test_9b_that_fits_with_8_6_gib_available_is_not_allowed(self):
        env = self.admit(QWEN_9B, int(8.6 * le.GIB))
        self.assertEqual(env["data"]["window"]["decision"], "ALLOW")
        self.assertEqual(env["data"]["estimate"]["fit"]["status"], "FITS")  # size alone fits
        self.assert_not_measured(env)
        self.assertEqual(env["data"]["evidence_class"], "interrupted")
        self.assertEqual(env["data"]["estimate"]["evidence_class"], "interrupted")
        self.assertEqual(env["data"]["risk_peak_lower_bound"]["value"], 11_880_536_712)
        self.assertIn("не измерен", env["data"]["explanation"])

    def test_evidence_classes_gate_allow_and_show_in_json_and_text(self):
        # 1. measured with full profile -> ALLOW in calm conditions with enough memory.
        measured_env = self.admit(QWEN_4B, 10 * le.GIB)
        self.assertEqual(measured_env["data"]["decision"], "ALLOW")
        self.assertEqual(measured_env["data"]["evidence_class"], "measured")
        self.assertTrue(measured_env["data"]["evidence_note"])
        self.assertIsNone(measured_env["data"]["risk_peak_lower_bound"])
        self.assertTrue(admission_permits(json.dumps(measured_env), measured_env["exit_code"]))

        # 2. advisory (unmeasured model and extrapolation) -> never ALLOW.
        for ref, args in ((OTHER, ()), (QWEN_4B, ("--context", "16384"))):
            with self.subTest(advisory=(ref, args)):
                adv_env = self.admit(ref, 10 * le.GIB, *args)
                self.assertEqual(adv_env["data"]["evidence_class"], "advisory")
                self.assertTrue(adv_env["data"]["evidence_note"])
                self.assert_not_measured(adv_env)

        # 3. interrupted (9b repo runs and synthetic swap growth) -> never ALLOW, risk peak saved.
        int_env = self.admit(QWEN_9B, 10 * le.GIB)
        self.assertEqual(int_env["data"]["evidence_class"], "interrupted")
        self.assertEqual(int_env["data"]["risk_peak_lower_bound"]["value"], 11_880_536_712)
        self.assertIsNone(int_env["data"]["estimate"]["engine_overhead"]["value"])
        self.assert_not_measured(int_env)

        swap_run = {
            "model": OTHER,
            "engine": "mlx",
            "engine_version": "Ollama 0.40.23",
            "weights_id": "sha256:other",
            "prefill_block": 2048,
            "mtp": False,
            "ctx": 4096,
            "batch": 1,
            "measured_overhead_bytes": 500_000_000,
            "swap_growth": True,
            "peak": 9_000_000_000,
        }
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            le, "default_llm_runs_dir", return_value=Path(tmp)
        ):
            (Path(tmp) / "swap.json").write_text(json.dumps(swap_run), encoding="utf-8")
            swap_env = self.admit(OTHER, 10 * le.GIB)
        self.assertEqual(swap_env["data"]["evidence_class"], "interrupted")
        self.assertEqual(swap_env["data"]["risk_peak_lower_bound"]["value"], 9_000_000_000)
        self.assertIsNone(swap_env["data"]["estimate"]["engine_overhead"]["value"])
        self.assert_not_measured(swap_env)

        # 4. Text output displays evidence_class and interrupted peak lower bound.
        for ref, expected_cls in ((QWEN_4B, "measured"), (OTHER, "advisory"),
                                  (QWEN_9B, "interrupted")):
            with self.subTest(text_model=ref):
                _, out, _, _ = run_cli(
                    ["admit", ref, "--models-dir", str(self.root)],
                    with_available(10 * le.GIB),
                    gpu_limit=(12_713_115_648, None),
                )
                self.assertIn(f"класс данных: {expected_cls}", out)
                if expected_cls == "interrupted":
                    self.assertIn("нижняя граница пика", out)

        # 5. Verdict and consumer reject advisory/interrupted even with forged calibrated=True.
        window = evaluate(make_window())
        fit = {"code": "FITS", "reason_codes": []}
        for cls in ("advisory", "interrupted"):
            forged = {"bytes": 1, "calibrated": True, "evidence_class": cls, "note": None,
                      "identity": {"confirmed": True}}
            res = combine(window, fit, "ok", True, forged, None)
            self.assertEqual((res.decision, res.reason), NOT_MEASURED)
            self.assertEqual(res.evidence_class, cls)
            tampered = {
                **measured_env,
                "data": {**measured_env["data"], "evidence_class": cls},
            }
            self.assertFalse(admission_permits(json.dumps(tampered), 0))

    def test_consumer_rejects_an_allow_without_a_measured_overhead(self):
        env = self.admit(QWEN_4B, 9 * le.GIB)
        self.assertTrue(admission_permits(json.dumps(env), 0))
        for code in ("engine_overhead_unknown", UNCALIBRATED):  # as printed by older versions
            warning = {"code": code, "field": "engine_overhead", "message": "x"}
            broken = {**env, "warnings": [*env["warnings"], warning]}
            self.assertFalse(admission_permits(json.dumps(broken), 0), code)
        for estimate in (
            None,
            {**env["data"]["estimate"], "engine_overhead_calibrated": False},
            {**env["data"]["estimate"], "engine_overhead_calibrated": 1},
        ):
            broken = {**env, "data": {**env["data"], "estimate": estimate}}
            self.assertFalse(admission_permits(json.dumps(broken), 0))

    def test_policy_of_4b_does_not_change_other_models(self):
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
                        weights_gap=None,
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
        self.assertEqual(seen, {"UNKNOWN", "DEFER"})

    def test_known_thresholds_did_not_move(self):
        for ref, size in ((QWEN_9B, DISK_9B + KV_4096), (OTHER, SIZE_4B)):
            edge = int(size / le.DEFAULT_BORDERLINE_RATIO)
            for available, reason in (
                (size - PAGE, "NOT_ENOUGH_FREE_MEMORY"),
                (edge - 2 * PAGE, "MODEL_TIGHT"),
                (edge + 2 * PAGE, "ENGINE_OVERHEAD_UNCALIBRATED"),
            ):
                with self.subTest(model=ref, reason=reason):
                    self.assertEqual(self.admit(ref, available)["data"]["reason"], reason)


if __name__ == "__main__":
    unittest.main()

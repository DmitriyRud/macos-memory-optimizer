"""`mmo admit`: one answer from the model size and the M2 window."""

from __future__ import annotations

import json
import unittest
from itertools import product
from typing import Any

from helpers import (
    ROOT,
    FakeClock,
    SystemState,
    balanced_counters,
    make_window,
    parse_stdout,
    run_cli,
)
from llm_helpers import DISK_4B, DISK_9B, QWEN_4B, QWEN_9B, config_4b, config_9b, write_store
from mmo import llm_estimate as le
from mmo.admission import evaluate
from mmo.consumer import admission_permits
from mmo.verdict import ANSWERS, check_false_allow, combine
from test_estimate_cli import GPU, EstimateCase, roomy


def growing(signal: str) -> SystemState:
    state = roomy()

    def grow(s: SystemState) -> None:
        s.counters[signal] += 1

    state.on_vm_stat = grow
    return state


class AdmitCase(EstimateCase):
    def setUp(self) -> None:
        super().setUp()
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())
        write_store(self.root, QWEN_9B, DISK_9B, config_9b())

    def admit(self, *args: str, **kwargs: Any) -> tuple[int, dict[str, Any]]:
        return self.estimate(*args, command="admit", **kwargs)

    def assert_answer(
        self, result: tuple[int, dict[str, Any]], code: int, decision: str, reason: str
    ) -> dict[str, Any]:
        data = result[1]["data"]
        self.assertEqual((data["decision"], data["reason"]), (decision, reason))
        self.assertEqual(data["answer"], ANSWERS[decision])
        self.assertTrue(data["explanation"])
        self.assertEqual(result[0], code)
        return data


class Verdicts(AdmitCase):
    def test_model_that_fits_in_a_calm_window_is_allowed(self):
        code, env = self.admit(QWEN_4B)
        data = self.assert_answer((code, env), 0, "ALLOW", "FITS_AND_STABLE")
        self.assertEqual(data["answer"], "можно")
        self.assertEqual((env["samples"], data["source"]), (61, "fresh_window"))
        self.assertEqual(data["estimate"]["fit"]["status"], "FITS")
        self.assertTrue(admission_permits(json.dumps(env), code))

    def test_warn_and_growth_defer_even_when_the_model_fits(self):
        warn = roomy()
        warn.sysctl["kern.memorystatus_vm_pressure_level"] = "2"
        self.assert_answer(self.admit(QWEN_4B, state=warn), 0, "DEFER", "WARN")
        for signal in ("pageouts", "swapouts"):
            result = self.admit(QWEN_4B, state=growing(signal))
            self.assert_answer(result, 0, "DEFER", "GROWTH")

    def test_critical_pressure_denies(self):
        state = roomy()
        state.sysctl["kern.memorystatus_vm_pressure_level"] = "4"
        self.assert_answer(self.admit(QWEN_4B, state=state), 0, "DENY", "CRITICAL")

    def test_too_large_model_is_denied_at_once_without_a_window(self):
        code, env = self.admit(QWEN_9B, gpu=(6 * le.GIB, None))
        data = self.assert_answer((code, env), 0, "DENY", "MODEL_TOO_LARGE")
        self.assertEqual((data["source"], data["window"], env["samples"]), ("skipped", None, 1))
        self.assertEqual(len(data["estimate"]["recommendations"]), 4)
        self.assertFalse(admission_permits(json.dumps(env), code))

    def test_memory_taken_by_other_applications_defers(self):
        state = SystemState()
        state.counters = balanced_counters(free=50000, active=450000, file_backed=250000)
        data = self.assert_answer(
            self.admit(QWEN_9B, state=state), 0, "DEFER", "NOT_ENOUGH_FREE_MEMORY"
        )
        self.assertEqual(data["window"]["decision"], "ALLOW")

    def test_tight_model_defers(self):
        result = self.admit(QWEN_9B, gpu=(8 * le.GIB, None))  # 7.22 of 8 GiB is over 85%
        self.assert_answer(result, 0, "DEFER", "MODEL_TIGHT")

    def test_unknown_gpu_limit_or_size_is_unknown(self):
        result = self.admit(QWEN_4B, gpu=(None, "Metal недоступен"))
        self.assert_answer(result, 3, "UNKNOWN", "GPU_LIMIT_UNKNOWN")
        self.assert_answer(self.admit("nosuch:1b"), 3, "UNKNOWN", "MODEL_SIZE_UNKNOWN")

    def test_unknown_size_keeps_a_defer_with_exit_3(self):
        result = self.admit("nosuch:1b", state=growing("pageouts"))
        self.assert_answer(result, 3, "DEFER", "GROWTH")

    def test_unverified_build_is_unknown(self):
        state = roomy()
        state.build = "99Z999"
        self.assert_answer(self.admit(QWEN_4B, state=state), 3, "UNKNOWN", "INVALID_WINDOW")


class CalibrationStatus(AdmitCase):
    """P1-1: the rule was not validated on independent runs, and the answer says so."""

    def test_status_and_reason_go_with_every_answer(self):
        warn = roomy()
        warn.sysctl["kern.memorystatus_vm_pressure_level"] = "2"
        for args, state, decision, status in (
            ((QWEN_4B,), roomy(), "ALLOW", "NOT_VALIDATED"),
            ((QWEN_4B,), warn, "DEFER", "NOT_VALIDATED"),
            ((QWEN_4B, "--context", "16384"), roomy(), "UNKNOWN", "NOT_CALIBRATED"),
            ((QWEN_9B,), roomy(), "UNKNOWN", "NOT_CALIBRATED"),
        ):
            with self.subTest(args=args, decision=decision):
                _, env = self.admit(*args, state=state)
                data = env["data"]
                self.assertEqual(data["decision"], decision)
                self.assertEqual(data["calibration"]["status"], status)
                self.assertIn("на независимых запусках не проверялось",
                              data["calibration"]["reason"])
                self.assertEqual(data["calibration"]["independent_runs"], 0)
                self.assertTrue((ROOT / data["calibration"]["source"]).is_file())

    def test_text_shows_the_status_next_to_an_allow(self):
        argv = ["admit", QWEN_4B, "--models-dir", str(self.root)]
        _, out, _, _ = run_cli(argv, roomy(), gpu_limit=GPU)
        self.assertIn("ALLOW", out)
        self.assertIn("калибровка: NOT_VALIDATED — ", out)


class SwiftFixture(AdmitCase):
    """The menu bar app tests its rules on a saved ALLOW; it must stay what the CLI prints."""

    def test_the_saved_answer_is_the_current_one(self):
        saved = ROOT / "swift/MMOApp/Tests/MMOCoreTests/Fixtures/admit-allow.json"
        text = saved.read_text(encoding="utf-8")
        self.assertTrue(admission_permits(text, 0))
        _, env = self.admit(QWEN_4B, "--context", "4096", state=roomy())
        self.assertEqual(json.loads(text), env)


class WithoutModel(AdmitCase):
    def test_conditions_are_judged_but_the_answer_stays_unknown(self):
        code, out, _, _ = run_cli(["admit", "--json"], roomy())
        env = parse_stdout(out)
        data = env["data"]
        self.assertEqual((code, data["decision"], data["reason"]), (0, "ALLOW", "STABLE"))
        self.assertEqual((data["answer"], data["model"]), ("неизвестно", None))
        self.assertEqual(data["calibration"]["status"], "NOT_VALIDATED")
        self.assertIn("model_not_specified", [w["code"] for w in env["warnings"]])
        self.assertFalse(admission_permits(out, code))

    def test_model_options_need_a_model(self):
        for args in (["--params", "5"], ["--context", "8192"], ["--config", "x.json"]):
            code, _, _, runner = run_cli(["admit", *args, "--json"])
            with self.subTest(args=args):
                self.assertEqual((code, runner.calls), (2, []))


class FromInput(AdmitCase):
    def saved_window(self, clock: FakeClock, state: SystemState | None = None) -> str:
        _, measured, _, _ = run_cli(["measure", "--json"], state or roomy(), clock=clock)
        path = self.root / "measure.json"
        path.write_text(measured, encoding="utf-8")
        return str(path)

    def run_admit(self, clock: FakeClock, *args: str) -> tuple[int, dict[str, Any]]:
        argv = ["admit", *args, "--models-dir", str(self.root), "--json"]
        code, out, _, _ = run_cli(argv, roomy(), clock=clock, gpu_limit=GPU)
        return code, parse_stdout(out)

    def test_fresh_input_and_the_current_memory_give_the_answer(self):
        clock = FakeClock()
        path = self.saved_window(clock)
        result = self.run_admit(clock, QWEN_4B, "--input", path)
        data = self.assert_answer(result, 0, "ALLOW", "FITS_AND_STABLE")
        self.assertEqual(data["source"], "input")

    def test_stale_or_broken_input_never_allows(self):
        clock = FakeClock()
        path = self.saved_window(clock)
        clock.now += 301
        result = self.run_admit(clock, QWEN_4B, "--input", path)
        data = self.assert_answer(result, 3, "UNKNOWN", "INVALID_WINDOW")
        self.assertIn("stale_input", [p["code"] for p in data["problems"]])
        (self.root / "measure.json").write_text("{", encoding="utf-8")
        code, env = self.run_admit(clock, QWEN_4B, "--input", path)
        self.assertEqual((code, env["errors"][0]["code"]), (5, "invalid_input"))
        code, _ = self.run_admit(clock, QWEN_4B, "--input", str(self.root / "absent"))
        self.assertEqual(code, 2)

    def test_text_mode_gives_the_answer_and_the_reason(self):
        clock = FakeClock()
        argv = ["admit", QWEN_4B, "--input", self.saved_window(clock)]
        argv += ["--models-dir", str(self.root)]
        _, out, _, _ = run_cli(argv, roomy(), clock=clock, gpu_limit=GPU)
        self.assertIn("ответ: можно (ALLOW / FITS_AND_STABLE)", out)


class NoFalseAllow(unittest.TestCase):
    """Exhaustive join: ALLOW needs a calm window, a known size and limit, a reserve, real
    weight files and an engine overhead measured on this very build."""

    def test_only_one_combination_allows(self):
        windows = {
            "ALLOW": make_window(),
            "WARN": make_window(levels=[1] * 60 + [2]),
            "CRITICAL": make_window(levels=[1] * 60 + [4]),
            "GROWTH": make_window(pageouts=[0] * 60 + [1]),
            "INVALID": make_window(n=60),
        }
        codes = ("FITS", "TIGHT", "DOES_NOT_FIT", "UNKNOWN")
        reasons = ([], ["GPU_LIMIT_UNKNOWN"], ["GPU_LIMIT_EXCEEDED"], ["SIZE_UNKNOWN"])
        same = {"confirmed": True}
        overheads = {
            "measured": {"bytes": 1, "calibrated": True, "note": None, "identity": same},
            "identity_not_checked": {"bytes": 1, "calibrated": True, "note": None},
            "another_build": {"bytes": 1, "calibrated": True, "note": None,
                              "identity": {"confirmed": False, "reason": "r"}},
            "identity_not_a_bool": {"bytes": 1, "calibrated": True, "note": None,
                                    "identity": {"confirmed": 1}},
            "legacy": {"bytes": 1, "calibrated": True, "legacy": True, "note": None,
                       "identity": same},
            "incomplete_profile": {
                "bytes": 1,
                "calibrated": True,
                "identity": same,
                "profile": {"engine": "mlx", "engine_version": "v1", "weights_id": None,
                            "prefill_block": 2048, "mtp": False},
                "note": None,
            },
            "uncalibrated": {"bytes": 1, "calibrated": False, "note": "n"},
            "unknown": {"bytes": None, "calibrated": False, "note": None},
            "missing": None,
        }
        allowed = set()
        for name, points in windows.items():
            window = evaluate(points)
            for code, reason_codes, (kind, overhead), gap in product(
                codes, reasons, overheads.items(), (None, "нет файлов")
            ):
                fit = {"code": code, "reason_codes": reason_codes}
                result = combine(window, fit, "x", True, overhead, gap)
                if result.decision == "ALLOW":
                    self.assertEqual(result.evidence_class, "measured")
                    allowed.add((name, code, kind, gap))
                if gap is not None:
                    self.assertNotEqual(result.evidence_class, "measured")
        self.assertEqual(allowed, {("ALLOW", "FITS", "measured", None)})

    def test_a_caller_that_does_not_vouch_for_the_weights_gets_no_allow(self):
        overhead = {"bytes": 1, "calibrated": True, "identity": {"confirmed": True}}
        result = combine(evaluate(make_window()), {"code": "FITS", "reason_codes": []}, "x", True,
                         overhead)
        self.assertEqual((result.decision, result.reason), ("UNKNOWN", "WEIGHTS_NOT_CONFIRMED"))


class FalseAllowDefinition(unittest.TestCase):
    def check(self, *, failed: bool = False, **window: Any) -> dict[str, Any]:
        return check_false_allow(make_window(**window), model_failed=failed)

    def test_each_criterion(self):
        self.assertEqual(self.check(), {"false_allow": False, "reasons": []})
        for window, reason in (
            ({"levels": [1] * 60 + [2]}, "PRESSURE_WARN"),
            ({"levels": [1] * 60 + [4]}, "PRESSURE_WARN"),
            ({"swap_mb": [0.0] * 60 + [1.0]}, "SWAP_GROWTH"),
            ({"swapouts": [0] * 60 + [1]}, "SWAPOUTS_GROWTH"),
            ({"failed": True}, "MODEL_FAILURE"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(self.check(**window), {"false_allow": True, "reasons": [reason]})

    def test_pageouts_alone_do_not_make_an_allow_false(self):
        self.assertIs(self.check(pageouts=[0] * 60 + [9])["false_allow"], False)

    def test_a_gap_between_the_points_hides_a_short_warn(self):
        window = make_window()
        for name, observed, expected in (
            ("every point", window, False),
            ("only the ends of ten minutes", [window[0], window[-1]], None),
            ("one missing point", window[:30] + window[31:], None),
            ("the same step as in a window", make_window(step=11.0), False),
            ("just above it", make_window(step=11.1), None),
            ("one point", window[:1], None),
        ):
            with self.subTest(case=name):
                result = check_false_allow(observed, model_failed=False)
                self.assertIs(result["false_allow"], expected)
        # What was seen still counts, whatever is missing around it.
        ends = [window[0], make_window(levels=[2] * 61)[-1]]
        self.assertIs(check_false_allow(ends, model_failed=False)["false_allow"], True)

    def test_a_boolean_is_not_a_pressure_level(self):
        window = make_window()
        window[7]["levels"]["3"]["pressure_level"]["value"] = True
        self.assertIsNone(check_false_allow(window, model_failed=False)["false_allow"])

    def test_missing_data_is_not_a_proof(self):
        self.assertIsNone(self.check(levels=[1] * 60 + [None])["false_allow"])
        self.assertIsNone(self.check(boot=None)["false_allow"])
        self.assertIsNone(check_false_allow([], model_failed=False)["false_allow"])
        self.assertIs(self.check(boot=None, failed=True)["false_allow"], True)


if __name__ == "__main__":
    unittest.main()

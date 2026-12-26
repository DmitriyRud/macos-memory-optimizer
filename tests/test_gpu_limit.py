"""GPU limit: sysctl value, Metal default, and no "fits" verdict without a limit."""

from __future__ import annotations

import ctypes
import unittest
from unittest import mock

from helpers import RecordingRunner, SystemState, balanced_counters, make_point
from mmo import llm_estimate as le
from mmo import procinfo

METAL_BYTES = 12_713_115_648  # 11.84 GiB: Metal default on the 16 GiB research machine


def limits(gpu: dict | None, **counters: int) -> dict:
    counters = counters or {"free": 200000, "file_backed": 300000}  # 8.19 GB available
    return le.extract_memory_limits(make_point(counters=balanced_counters(**counters)), gpu)


class LimitSource(unittest.TestCase):
    def test_metal_is_used_when_sysctl_is_default_or_absent(self):
        for text in ("iogpu.wired_limit_mb: 0\n", "0\n", None, "garbage: x\n"):
            with self.subTest(text=text):
                limit = le.parse_iogpu_wired_limit(text, (METAL_BYTES, None))
                self.assertEqual(limit["bytes"], METAL_BYTES)
                self.assertEqual(limit["gib"], 11.84)
                self.assertEqual(limit["provenance"], le.MEASURED)
                self.assertIn("Metal", limit["source"])
                self.assertTrue(limit["is_default"])

    def test_the_smaller_of_two_known_limits_wins(self):
        low = le.parse_iogpu_wired_limit("iogpu.wired_limit_mb: 8192", (METAL_BYTES, None))
        self.assertEqual(low["bytes"], 8192 * le.MIB)
        self.assertIn("sysctl", low["source"])
        high = le.parse_iogpu_wired_limit("iogpu.wired_limit_mb: 99999", (METAL_BYTES, None))
        self.assertEqual(high["bytes"], METAL_BYTES)

    def test_unknown_metal_keeps_the_reason(self):
        limit = le.parse_iogpu_wired_limit("iogpu.wired_limit_mb: 0", (None, "Metal недоступен"))
        self.assertIsNone(limit["bytes"])
        self.assertIn("Metal недоступен", limit["reason"])

    def test_read_uses_only_allowlisted_calls_and_the_given_metal_function(self):
        state = SystemState()
        state.sysctl["iogpu.wired_limit_mb"] = "0"
        runner = RecordingRunner(state.handle)
        limit = le.read_iogpu_wired_limit(runner, lambda: (METAL_BYTES, None))
        self.assertEqual(limit["bytes"], METAL_BYTES)
        self.assertEqual(runner.calls, [["sysctl", "iogpu.wired_limit_mb"]])


class MetalCall(unittest.TestCase):
    def test_missing_library_or_symbol_is_a_reason_not_an_error(self):
        for error in (OSError("no such library"), AttributeError("no symbol")):
            with (
                self.subTest(error=type(error).__name__),
                mock.patch.object(procinfo.ctypes, "CDLL", side_effect=error),
            ):
                self.assertEqual(procinfo.metal_working_set_bytes(), (None, "Metal недоступен"))

    def test_no_device_and_zero_limit_are_unknown(self):
        def send(result: int):
            return lambda *types: lambda symbol: lambda device, selector: result

        for device, value, expected in (
            (None, 5, (None, "Metal не нашёл устройство GPU")),
            (1, 0, (None, "Metal вернул нулевой лимит")),
            (1, METAL_BYTES, (METAL_BYTES, None)),
        ):
            library = mock.MagicMock()
            library.MTLCreateSystemDefaultDevice.return_value = device
            with (
                self.subTest(device=device, value=value),
                mock.patch.object(ctypes, "CDLL", return_value=library),
                mock.patch.object(ctypes, "CFUNCTYPE", send(value)),
            ):
                self.assertEqual(procinfo.metal_working_set_bytes(), expected)


class FitWithoutLimit(unittest.TestCase):
    def test_small_model_without_gpu_limit_is_not_reported_as_fitting(self):
        fit = le.classify_fit(1_000_000_000, limits(None), overhead_known=True)
        self.assertEqual((fit["status"], fit["code"]), (le.FIT_BORDERLINE, "TIGHT"))
        self.assertEqual(fit["memory_check"], le.FIT_OK)
        self.assertEqual(fit["reason_codes"], ["GPU_LIMIT_UNKNOWN"])

    def test_no_size_ever_fits_without_a_limit(self):
        for required in (0, 1, 10**9, 6 * 10**9, 8 * 10**9, 10**12, None):
            with self.subTest(required=required):
                self.assertNotEqual(le.classify_fit(required, limits(None))["code"], "FITS")

    def test_same_model_fits_once_the_limit_is_known(self):
        gpu = le.parse_iogpu_wired_limit(None, (METAL_BYTES, None))
        fit = le.classify_fit(1_000_000_000, limits(gpu), overhead_known=True)
        self.assertEqual((fit["code"], fit["reason"], fit["caveats"]), ("FITS", None, []))

    def test_too_large_model_does_not_fit_with_or_without_the_limit(self):
        gpu = le.parse_iogpu_wired_limit(None, (METAL_BYTES, None))
        for limit in (gpu, None):
            fit = le.classify_fit(20 * 10**9, limits(limit))
            self.assertEqual(fit["code"], "DOES_NOT_FIT")
            self.assertIn("USABLE_MEMORY_EXCEEDED", fit["reason_codes"])
        self.assertIn(
            "GPU_LIMIT_EXCEEDED", le.classify_fit(20 * 10**9, limits(gpu))["reason_codes"]
        )


if __name__ == "__main__":
    unittest.main()

"""`mmo estimate`: JSON v1, exit codes, sources for 4b and 9b, recommendations."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from helpers import BUILD, SystemState, balanced_counters, parse_stdout, run_cli
from llm_helpers import (
    DISK_4B,
    DISK_9B,
    PARAMS_4B,
    QWEN_4B,
    QWEN_4B_CONFIG,
    QWEN_9B,
    U32_4B,
    config_4b,
    config_9b,
    header_4b,
    measured_artifact,
    safetensors_bytes,
    write_store,
)
from mmo import llm_estimate as le
from mmo.envelope import validate_envelope
from mmo.overhead import CALIBRATION_PROFILE

GPU = (12_713_115_648, None)  # 11.84 GiB
KV_4096 = 134_217_728
OVERHEAD_4B = 3446 * le.MIB  # 8K covers 4K, rounded up to whole MiB
UNMEASURED = "other:4b"  # the files of qwen3.5:4b under a name without a measured overhead
CODES = ["LOWER_WEIGHT_QUANT", "REDUCE_CONTEXT", "QUANTIZE_KV_CACHE", "OFFLOAD_LAYERS"]


def roomy() -> SystemState:
    """~11.5 GB of free + file-backed memory (default test state has 8.2 GB)."""
    state = SystemState()
    state.counters = balanced_counters(free=400000, active=100000, file_backed=300000)
    return state


def huge() -> SystemState:
    """~28 GB of free + file-backed memory: only the GPU limit decides."""
    state = SystemState()
    state.counters = balanced_counters(free=1_500_000, active=100000, file_backed=200000)
    return state


class EstimateCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patcher = measured_artifact()
        patcher.start()
        self.addCleanup(patcher.stop)

    def estimate(
        self,
        *args: str,
        state: SystemState | None = None,
        gpu: tuple[int | None, str | None] = GPU,
        command: str = "estimate",
    ) -> tuple[int, dict[str, Any]]:
        argv = [command, *args, "--models-dir", str(self.root), "--json"]
        code, out, _, runner = run_cli(argv, state or roomy(), gpu_limit=gpu)
        env = parse_stdout(out)
        self.assertEqual(validate_envelope(env), [])
        self.assertEqual(env["exit_code"], code)
        self.assertEqual(runner.forbidden_calls(), [])
        self.assertNotIn(str(self.root), out)
        return code, env


class Sources(EstimateCase):
    def test_4b_and_9b_from_the_ollama_manifest(self):
        for ref, disk, config, overhead in (
            (QWEN_4B, DISK_4B, config_4b(), OVERHEAD_4B),
            (QWEN_9B, DISK_9B, config_9b(), 0),
        ):
            with self.subTest(model=ref):
                write_store(self.root, ref, disk, config)
                code, env = self.estimate(ref)
                data = env["data"]
                self.assertEqual((code, env["command"], env["build"]), (0, "estimate", BUILD))
                self.assertEqual(data["weights"]["value"], disk)
                self.assertEqual(data["kv_cache"]["value"], KV_4096)
                self.assertEqual(data["required"]["value"], disk + KV_4096 + overhead)
                self.assertEqual(data["required"]["provenance"], "COMPUTED")
                self.assertEqual(data["fit"]["status"], "FITS")
                self.assertEqual(data["recommendations"], [])
                self.assertEqual(data["limits"]["gpu_limit"]["value"], GPU[0])

    def test_4b_and_9b_from_a_config_given_by_hand(self):
        nine = self.root / "config-9b.json"
        nine.write_text(json.dumps(config_9b()), encoding="utf-8")
        for ref, disk, path in ((QWEN_4B, DISK_4B, QWEN_4B_CONFIG), (QWEN_9B, DISK_9B, nine)):
            with self.subTest(model=ref):
                code, env = self.estimate(ref, "--config", str(path), "--weight-bits", "4")
                self.assertEqual(code, 0)
                weights = env["data"]["weights"]
                self.assertGreaterEqual(weights["value"], disk)
                self.assertEqual(weights["provenance"], "APPROXIMATE")
                self.assertEqual(env["data"]["required"]["provenance"], "APPROXIMATE")
                self.assertIn("weights_approximate", [w["code"] for w in env["warnings"]])

    def test_manual_config_completes_a_manifest_without_config(self):
        write_store(self.root, QWEN_4B, DISK_4B)
        code, env = self.estimate(QWEN_4B)
        self.assertEqual((code, env["status"]), (3, "partial"))
        self.assertEqual(env["data"]["kv_cache"]["provenance"], "UNKNOWN")
        self.assertEqual(env["data"]["required_lower_bound"]["value"], DISK_4B + OVERHEAD_4B)
        code, env = self.estimate(QWEN_4B, "--config", str(QWEN_4B_CONFIG))
        self.assertEqual(code, 0)
        self.assertEqual(env["data"]["required"]["value"], DISK_4B + KV_4096 + OVERHEAD_4B)

    def test_safetensors_directory_brings_its_own_config(self):
        folder = self.root / "model"
        folder.mkdir()
        (folder / "model.safetensors").write_bytes(safetensors_bytes(header_4b()))
        (folder / "config.json").write_text(json.dumps(config_4b()), encoding="utf-8")
        code, env = self.estimate("local", "--safetensors", str(folder))
        self.assertEqual(code, 0)
        self.assertEqual(env["data"]["parameters"]["value"], PARAMS_4B)
        self.assertEqual(round(env["data"]["weights"]["value"] / le.GB, 2), 3.95)

    def test_params_and_bits_include_quantization_scales(self):
        args = ("x:8b", "--params", "8000000000", "--weight-bits", "4")
        _, env = self.estimate(*args, "--config", str(QWEN_4B_CONFIG))
        self.assertEqual(env["data"]["weights"]["value"], 4_500_000_000)

    def test_defaults_are_reported_as_assumed(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())
        _, env = self.estimate(QWEN_4B, "--context", "8192")
        assumed = [w["message"] for w in env["warnings"] if w["code"] == "inputs_assumed"]
        self.assertEqual(len(assumed), 1)
        self.assertNotIn("--context", assumed[0])
        self.assertIn("--kv-bits", assumed[0])
        self.assertEqual(env["data"]["inputs"]["context_tokens"], 8192)

    def test_4b_filled_profile_fields_match_files_and_packaged_for_4096_and_8192(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())
        profile_args = (
            "--engine", CALIBRATION_PROFILE["engine"],
            "--engine-version", CALIBRATION_PROFILE["engine_version"],
            "--weights-id", CALIBRATION_PROFILE["weights_id"],
            "--prefill-block", str(CALIBRATION_PROFILE["prefill_block"]),
            "--mtp", "false",
        )
        for ctx in ("4096", "8192"):
            with self.subTest(context=ctx):
                code, from_files = self.estimate(QWEN_4B, "--context", ctx, *profile_args)
                self.assertEqual(code, 0)
                self.assertTrue(from_files["data"]["engine_overhead_calibrated"])
                self.assertEqual(from_files["data"]["engine_overhead"]["value"], OVERHEAD_4B)
                with patch.object(le, "default_llm_runs_dir", return_value=Path("/nonexistent")):
                    code_pkg, packaged = self.estimate(QWEN_4B, "--context", ctx, *profile_args)
                self.assertEqual(code_pkg, 0)
                self.assertEqual(
                    packaged["data"]["engine_overhead"]["value"],
                    from_files["data"]["engine_overhead"]["value"],
                )
                self.assertEqual(
                    packaged["data"]["engine_overhead_calibrated"],
                    from_files["data"]["engine_overhead_calibrated"],
                )

    def test_legacy_run_is_uncalibrated_in_estimate_cli(self):
        write_store(self.root, UNMEASURED, DISK_4B, config_4b())
        legacy_run = {
            "model": UNMEASURED,
            "engine": "mlx",
            "engine_version": "Ollama 0.40.23",
            "ctx": 4096,
            "batch": 1,
            "measured_overhead_bytes": 500_000_000,
        }
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            le, "default_llm_runs_dir", return_value=Path(tmp)
        ):
            (Path(tmp) / "run.json").write_text(json.dumps(legacy_run), encoding="utf-8")
            _, env = self.estimate(UNMEASURED, "--context", "4096")
        self.assertFalse(env["data"]["engine_overhead_calibrated"])
        self.assertEqual(env["data"]["engine_overhead"]["provenance"], "APPROXIMATE")
        warn = next(w for w in env["warnings"] if w["code"] == "engine_overhead_uncalibrated")
        self.assertIn("профиль калибровки не полный", warn["message"])


class ExitCodes(EstimateCase):
    def test_unknown_model_is_partial_with_a_reason(self):
        code, env = self.estimate("nosuch:1b")
        self.assertEqual((code, env["data"]["fit"]["status"]), (3, "UNKNOWN"))
        self.assertIn("манифест модели не найден", env["data"]["fit"]["reason"])

    def test_unknown_gpu_limit_is_partial_and_never_fits(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())
        code, env = self.estimate(QWEN_4B, gpu=(None, "Metal недоступен"))
        self.assertEqual((code, env["data"]["fit"]["status"]), (3, "TIGHT"))
        self.assertEqual(env["data"]["limits"]["gpu_limit"]["provenance"], "UNKNOWN")
        self.assertIn("gpu_limit_unknown", [w["code"] for w in env["warnings"]])

    def test_bad_arguments_exit_2(self):
        for args in (
            ("../../etc:x",),
            (QWEN_4B, "--params", "0"),
            (QWEN_4B, "--context", "-1"),
            (QWEN_4B, "--weight-bits", "7"),
            (QWEN_4B, "--config", str(self.root / "absent.json")),
            (QWEN_4B, "--safetensors", str(self.root / "absent")),
        ):
            with self.subTest(args=args):
                code, env = self.estimate(*args)
                self.assertEqual((code, env["data"]), (2, None))
        code, _, _, _ = run_cli(["estimate", "--json"])
        self.assertEqual(code, 2)

    def test_broken_config_exits_5(self):
        path = self.root / "broken.json"
        for content in ("{not json", "[1, 2]"):
            path.write_text(content, encoding="utf-8")
            code, env = self.estimate(QWEN_4B, "--config", str(path))
            self.assertEqual((code, env["errors"][0]["code"]), (5, "invalid_input"))
            self.assertEqual(env["errors"][0]["field"], "--config")

    def test_text_output(self):
        write_store(self.root, QWEN_9B, DISK_9B, config_9b())
        argv = ["estimate", QWEN_9B, "--models-dir", str(self.root)]
        _, out, _, _ = run_cli(argv, gpu_limit=(6 * le.GIB, None))
        self.assertIn("не влезает", out)
        self.assertIn("экономия (оценка)", out)
        self.assertIn("класс данных: interrupted", out)
        self.assertIn("нижняя граница пика", out)

    def test_evidence_class_in_estimate_json_and_text_for_all_three_classes(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())
        write_store(self.root, QWEN_9B, DISK_9B, config_9b())
        write_store(self.root, UNMEASURED, DISK_4B, config_4b())

        cases = (
            (QWEN_4B, (), "measured", None, 0),
            (QWEN_4B, ("--context", "16384"), "advisory", None, 0),
            (UNMEASURED, (), "advisory", None, 0),
            (QWEN_9B, (), "interrupted", 11_880_536_712, 3),
        )
        for ref, extra, expected_cls, expected_peak, expected_runs in cases:
            with self.subTest(model=ref, extra=extra):
                _, env = self.estimate(ref, *extra)
                data = env["data"]
                self.assertEqual(data["evidence_class"], expected_cls)
                self.assertTrue(data["evidence_note"])
                self.assertEqual(data["interrupted_runs"], expected_runs)
                if expected_peak is None:
                    self.assertIsNone(data["risk_peak_lower_bound"])
                else:
                    self.assertEqual(data["risk_peak_lower_bound"]["value"], expected_peak)
                _, out, _, _ = run_cli(
                    ["estimate", ref, *extra, "--models-dir", str(self.root)],
                    roomy(),
                    gpu_limit=GPU,
                )
                self.assertIn(f"класс данных: {expected_cls}", out)
                if expected_peak is not None:
                    self.assertIn("нижняя граница пика", out)


class Recommendations(EstimateCase):
    def recs(self, *args: str, gpu: int = 6 * le.GIB) -> tuple[dict[str, Any], dict[str, Any]]:
        write_store(self.root, UNMEASURED, DISK_4B, config_4b(), header_4b())
        _, env = self.estimate(UNMEASURED, *args, gpu=(gpu, None))
        data = env["data"]
        self.assertEqual([r["code"] for r in data["recommendations"]], CODES)
        return data, {r["code"]: r for r in data["recommendations"]}

    def test_every_recommendation_is_a_marked_estimate_with_a_saving(self):
        data, recs = self.recs("--context", "131072")  # 3.95 GB + 4.29 GB > 6 GiB
        self.assertEqual(data["fit"]["status"], "DOES_NOT_FIT")
        required = data["required"]["value"]
        for code, rec in recs.items():
            with self.subTest(code=code):
                self.assertTrue(rec["applicable"])
                self.assertTrue(rec["estimate"])
                self.assertEqual(rec["savings"]["provenance"], "APPROXIMATE")
                self.assertGreater(rec["savings"]["value"], 0)
                self.assertLess(rec["savings"]["value"], required)
                self.assertEqual(rec["required_after"]["value"], required - rec["savings"]["value"])
                self.assertIn("не измерено", rec["savings"]["source"])

    def test_quantization_already_reached_is_not_advised_again(self):
        # The decoder of 4b is nvfp4 (4.5 bits with scales); only its embeddings are 16-bit.
        _, recs = self.recs("--context", "131072")
        rec = recs["LOWER_WEIGHT_QUANT"]
        self.assertEqual(rec["target"], {"weight_bits": 3})
        self.assertEqual(rec["savings"]["value"], 8 * U32_4B // 8)  # 1 bit per decoder weight
        path = self.root / "config.json"
        path.write_text(json.dumps(config_9b()), encoding="utf-8")
        for bits, target in ((16, 8), (8, 6), (4, 3)):
            with self.subTest(bits=bits):
                args = ("by-hand", "--config", str(path), "--weight-bits", str(bits))
                # Just below the need of this width, so that one mild step is enough.
                _, env = self.estimate(*args)
                need = env["data"]["required"]["value"]
                _, env = self.estimate(*args, gpu=(need - 1, None), state=huge())
                rec = env["data"]["recommendations"][0]
                self.assertTrue(rec["applicable"])
                self.assertLess(rec["target"]["weight_bits"], bits)
                self.assertLessEqual(rec["target"]["weight_bits"], target)

    def test_mildest_sufficient_context_is_chosen(self):
        _, recs = self.recs("--context", "131072")
        rec = recs["REDUCE_CONTEXT"]
        # 85% of 6 GiB leaves 1.52 GB for the KV cache: 32K (1.07 GB) fits, 64K does not.
        self.assertEqual(rec["target"], {"context_tokens": 32768})
        self.assertEqual(rec["fit_after"], "FITS")
        self.assertEqual(rec["savings"]["value"], 32 * KV_4096 - 8 * KV_4096)

    def test_kv_quantization_saving_counts_scales(self):
        _, recs = self.recs("--context", "131072")
        rec = recs["QUANTIZE_KV_CACHE"]
        self.assertEqual(rec["target"], {"kv_bits": 4})
        kv = 32 * KV_4096
        self.assertEqual(rec["savings"]["value"], kv - kv * 45 // 160)

    def test_offload_frees_the_gpu_limit_only(self):
        _, recs = self.recs("--context", "131072")
        rec = recs["OFFLOAD_LAYERS"]
        self.assertEqual(rec["savings_scope"], "gpu_limit_only")
        self.assertEqual(rec["target"]["layers_total"], 32)
        self.assertEqual(rec["fit_after"], "FITS")
        self.assertIn("не освобождается", rec["caveat"])
        # 8.25 GB in total against 8.19 GB available: offload does not help the memory.
        gpu = (6 * le.GIB, None)
        _, env = self.estimate(UNMEASURED, "--context", "131072", state=SystemState(), gpu=gpu)
        rec = env["data"]["recommendations"][3]
        self.assertEqual((rec["code"], rec["fit_after"]), ("OFFLOAD_LAYERS", "DOES_NOT_FIT"))

    def test_offload_is_not_advised_when_only_free_memory_is_short(self):
        state = SystemState()
        state.counters = balanced_counters(free=10000, active=490000, file_backed=200000)
        write_store(self.root, UNMEASURED, DISK_4B, config_4b(), header_4b())
        _, env = self.estimate(UNMEASURED, state=state)
        data = env["data"]
        self.assertEqual(data["fit"]["reason_codes"], ["AVAILABLE_MEMORY_EXCEEDED"])
        recs = {r["code"]: r for r in data["recommendations"]}
        self.assertFalse(recs["OFFLOAD_LAYERS"]["applicable"])
        self.assertTrue(recs["LOWER_WEIGHT_QUANT"]["applicable"])

    def test_unknown_inputs_give_unknown_savings_not_numbers(self):
        write_store(self.root, "big:70b", 40 * le.GB)  # no blob headers and no config.json
        code, env = self.estimate("big:70b")
        self.assertEqual((code, env["data"]["fit"]["status"]), (0, "DOES_NOT_FIT"))
        for rec in env["data"]["recommendations"]:
            with self.subTest(code=rec["code"]):
                self.assertEqual(rec["savings"]["provenance"], "UNKNOWN")
                self.assertTrue(rec["savings"]["reason"])

    def test_nothing_is_advised_below_the_smallest_steps(self):
        header = {
            "__metadata__": {"quant_type": "int3"},
            "model.layers.0.mlp.up_proj.weight": {"dtype": "U32", "shape": [3, 750_000_000]},
        }
        write_store(self.root, "tiny:q3", 9 * le.GB, config_4b(), header)
        args = ("tiny:q3", "--context", "2048", "--kv-bits", "4")
        _, env = self.estimate(*args, gpu=(6 * le.GIB, None))
        applicable = [r["code"] for r in env["data"]["recommendations"] if r["applicable"]]
        self.assertEqual(applicable, ["OFFLOAD_LAYERS"])


if __name__ == "__main__":
    unittest.main()

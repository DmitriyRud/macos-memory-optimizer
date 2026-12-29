"""`mmo matrix`: the same sizes as `mmo estimate`, for every weight width and context."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from helpers import run_cli
from llm_helpers import (
    DISK_4B,
    DISK_9B,
    PARAMS_4B,
    QWEN_4B,
    QWEN_4B_CONFIG,
    QWEN_9B,
    config_4b,
    config_9b,
    gguf_bytes,
    header_4b,
    write_store,
)
from mmo import llm_estimate as le
from mmo import matrix
from mmo import model_sources as ms
from test_estimate_cli import GPU, EstimateCase, huge, roomy
from test_gguf import DISK, KEYS, LLAMA


class Matrix(EstimateCase):
    def matrix(self, *args: str, **kwargs: Any) -> tuple[int, dict[str, Any]]:
        return self.estimate(*args, command="matrix", **kwargs)

    def codes(self, env: dict[str, Any]) -> list[str]:
        return [w["code"] for w in env["warnings"]]

    def test_rows_and_columns(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b(), header_4b())
        code, env = self.matrix(QWEN_4B)
        data = env["data"]
        self.assertEqual((code, env["command"]), (0, "matrix"))
        self.assertEqual([r["quant"] for r in data["rows"]],
                         ["disk", "bf16", "8bit", "6bit", "4bit", "3bit"])
        self.assertEqual(data["inputs"]["contexts"], [4096, 8192, 32768, 131072])
        for row in data["rows"]:
            self.assertEqual([c["context_tokens"] for c in row["cells"]],
                             data["inputs"]["contexts"])
        rows = {r["quant"]: r for r in data["rows"]}
        self.assertEqual(rows["disk"]["weights"]["value"], DISK_4B)
        self.assertEqual(rows["bf16"]["weights"]["value"], 2 * PARAMS_4B)
        # 3 bits need another file: the one on disk is not smaller than itself.
        self.assertTrue(rows["3bit"]["raised_to_disk_size"])
        self.assertEqual(rows["3bit"]["weights"]["value"], DISK_4B)
        self.assertLess(rows["3bit"]["nominal_weights"]["value"], DISK_4B)

    def test_disk_row_equals_the_estimate(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b(), header_4b())
        other = tempfile.TemporaryDirectory()  # its path is shown in policy_config
        self.addCleanup(other.cleanup)
        policy = Path(other.name) / "policy.toml"
        policy.write_text("[admission]\nqwen3_5_4b_overhead_mib = 5000\n", encoding="utf-8")
        for extra in ((), ("--policy", str(policy)), ("--batch", "2", "--kv-bits", "8")):
            _, env = self.matrix(QWEN_4B, *extra)
            for cell in env["data"]["rows"][0]["cells"]:
                with self.subTest(extra=extra[:1], context=cell["context_tokens"]):
                    _, one = self.estimate(QWEN_4B, "--context", str(cell["context_tokens"]),
                                           *extra)
                    for key in ("kv_cache", "engine_overhead", "required"):
                        self.assertEqual(cell[key]["value"], one["data"][key]["value"], key)
                        self.assertEqual(cell[key]["provenance"],
                                         one["data"][key]["provenance"], key)
                    self.assertEqual(cell["engine_overhead_calibrated"],
                                     one["data"]["engine_overhead_calibrated"])
                    self.assertEqual(cell["evidence_class"], one["data"]["evidence_class"])
                    self.assertEqual(cell["fit"]["status"], one["data"]["fit"]["status"])

    def test_overhead_is_marked_beyond_the_measured_context(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b(), header_4b())
        _, env = self.matrix(QWEN_4B, "--contexts", "8192,4096,16384")
        cells = env["data"]["rows"][0]["cells"]
        self.assertEqual([c["engine_overhead_calibrated"] for c in cells], [True, True, False])
        self.assertEqual(cells[0]["engine_overhead"]["value"], 3446 * le.MIB)
        self.assertEqual(cells[1]["engine_overhead"]["value"], 3446 * le.MIB)
        message = next(w["message"] for w in env["warnings"]
                       if w["code"] == "engine_overhead_uncalibrated")
        self.assertIn("16K", message)
        self.assertNotIn("8K", message)
        self.assertNotIn("4K", message)

    def test_each_column_uses_only_the_requested_profile_and_completed_runs(self):
        ref = "other:4b"
        write_store(self.root, ref, DISK_4B, config_4b(), header_4b())
        weights_id, engine_version = ms.artifact_id(ref, self.root), "Ollama 0.40.23"
        run = {"model": ref, "engine": "mlx", "ctx": 8192, "batch": 1,
               "engine_version": engine_version, "weights_id": weights_id,
               "prefill_block": 512, "mtp": False, "measured_overhead_bytes": 100}
        entries = [run, dict(run, measured_overhead_bytes=200),
                   dict(run, mtp=True, measured_overhead_bytes=300),
                   dict(run, status="interrupted", measured_overhead_bytes=400),
                   dict(run, weights_id=None, measured_overhead_bytes=500)]
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            le, "default_llm_runs_dir", return_value=Path(tmp)
        ):
            (Path(tmp) / "run.json").write_text(json.dumps(entries), "utf-8")
            _, env = self.matrix(ref, "--contexts", "4096,8192",
                                 "--engine-version", engine_version, "--weights-id", weights_id,
                                 "--prefill-block", "512", "--mtp", "false")
            for cell in env["data"]["rows"][0]["cells"]:
                self.assertTrue(cell["engine_overhead_calibrated"])
                self.assertEqual(cell["engine_overhead"]["value"], 200)

    def test_packaged_measurement_matches_files_for_4096_and_8192(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b(), header_4b())
        _, from_files = self.matrix(QWEN_4B, "--contexts", "4096,8192,16384")
        with patch.object(le, "default_llm_runs_dir", return_value=Path("/nonexistent")):
            _, packaged = self.matrix(QWEN_4B, "--contexts", "4096,8192,16384")
        file_cells = from_files["data"]["rows"][0]["cells"]
        pkg_cells = packaged["data"]["rows"][0]["cells"]
        self.assertEqual([c["engine_overhead_calibrated"] for c in pkg_cells], [True, True, False])
        for left, right in zip(file_cells, pkg_cells, strict=True):
            self.assertEqual(left["engine_overhead"]["value"], right["engine_overhead"]["value"])
            self.assertEqual(
                left["engine_overhead"]["provenance"], right["engine_overhead"]["provenance"]
            )
            self.assertEqual(
                left["engine_overhead_calibrated"], right["engine_overhead_calibrated"]
            )
        self.assertEqual(pkg_cells[0]["engine_overhead"]["value"], 3446 * le.MIB)
        self.assertEqual(pkg_cells[1]["engine_overhead"]["value"], 3446 * le.MIB)

    def test_legacy_profile_is_never_calibrated_in_matrix(self):
        ref = "other:4b"
        write_store(self.root, ref, DISK_4B, config_4b(), header_4b())
        legacy_run = {
            "model": ref,
            "engine": "mlx",
            "engine_version": "Ollama 0.40.23",
            "ctx": 8192,
            "batch": 1,
            "measured_overhead_bytes": 200,
        }
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            le, "default_llm_runs_dir", return_value=Path(tmp)
        ):
            (Path(tmp) / "run.json").write_text(json.dumps(legacy_run), "utf-8")
            _, env = self.matrix(ref, "--contexts", "4096,8192")
        cells = env["data"]["rows"][0]["cells"]
        self.assertEqual([c["engine_overhead_calibrated"] for c in cells], [False, False])
        self.assertEqual(
            [c["engine_overhead"]["provenance"] for c in cells], ["APPROXIMATE", "APPROXIMATE"]
        )
        message = next(w["message"] for w in env["warnings"]
                       if w["code"] == "engine_overhead_uncalibrated")
        self.assertIn("профиль калибровки не полный", message)

    def test_only_the_config_is_known(self):
        code, env = self.matrix("other:4b", "--config", str(QWEN_4B_CONFIG))
        data = env["data"]
        # Nothing on disk: no "disk" row, no lower bound from a file.
        self.assertEqual(data["rows"][0]["quant"], "bf16")
        self.assertFalse(any(r["raised_to_disk_size"] for r in data["rows"]))
        self.assertIn("engine_overhead_unknown", self.codes(env))
        self.assertEqual(data["rows"][0]["cells"][0]["engine_overhead"]["provenance"], "UNKNOWN")
        self.assertEqual(code, 0)

    def test_gguf_needs_the_number_of_parameters_for_other_widths(self):
        write_store(self.root, LLAMA, DISK, gguf=gguf_bytes(KEYS))
        code, env = self.matrix(LLAMA)
        rows = env["data"]["rows"]
        self.assertEqual((code, rows[0]["cells"][0]["fit"]["status"]), (3, "FITS"))
        self.assertEqual(rows[1]["cells"][0]["fit"]["status"], "UNKNOWN")
        self.assertEqual(rows[1]["weights"]["provenance"], "UNKNOWN")
        code, env = self.matrix(LLAMA, "--params", "3212749888")
        self.assertEqual(code, 0)
        self.assertEqual(env["data"]["rows"][1]["weights"]["value"], 2 * 3212749888)

    def test_unknown_model_and_gpu_limit_are_partial(self):
        code, env = self.matrix("nosuch:1b")
        self.assertEqual((code, env["status"]), (3, "partial"))
        write_store(self.root, QWEN_4B, DISK_4B, config_4b(), header_4b())
        code, env = self.matrix(QWEN_4B, gpu=(None, "Metal недоступен"), state=huge())
        self.assertEqual(code, 3)
        self.assertIn("gpu_limit_unknown", self.codes(env))

    def test_bad_arguments(self):
        for args in (("--contexts", ""), ("--contexts", "4096,x"), ("--contexts", "0"),
                     ("--contexts", "4096,4096"), ("--contexts", "1" + "0" * 9),
                     ("--contexts", ",".join(map(str, range(1, matrix.MAX_CONTEXTS + 2)))),
                     ("--context", "4096"), ("--weight-bits", "4"), ("--batch", "0"),
                     ("--prefill-block", "0"), ("--mtp", "yes")):
            with self.subTest(args=args):
                code, env = self.matrix(QWEN_4B, *args)
                self.assertEqual((code, env["status"]), (2, "invalid_request"))

    def test_text_is_a_table_that_does_not_claim_a_decision(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b(), header_4b())
        code, out, _, runner = run_cli(["matrix", QWEN_4B, "--models-dir", str(self.root)],
                                       roomy(), gpu_limit=GPU)
        self.assertEqual((code, runner.forbidden_calls()), (0, []))
        self.assertIn("| Квантование (Б/парам) | 4K | 8K | 32K | 128K |", out)
        self.assertIn("Не влияет на решение", out)
        self.assertIn("Класс данных: advisory", out)
        self.assertIn("[measured]", out)
        self.assertIn("[advisory]", out)
        required = DISK_4B + 134_217_728 + 3446 * le.MIB
        self.assertIn(f"{required / le.GB:.2f} GB ({required / le.GIB:.2f} GiB)", out)

    def test_evidence_classes_in_matrix_json_and_text_for_measured_advisory_and_interrupted(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b(), header_4b())
        write_store(self.root, QWEN_9B, DISK_9B, config_9b())
        write_store(self.root, "other:4b", DISK_4B, config_4b(), header_4b())

        # 4b: table is advisory; disk row is measured for 4K/8K and advisory for 32K/128K;
        # nominal quant rows are always advisory.
        _, env_4b = self.matrix(QWEN_4B)
        data_4b = env_4b["data"]
        self.assertEqual(data_4b["evidence_class"], "advisory")
        self.assertTrue(data_4b["evidence_note"])
        self.assertIsNone(data_4b["risk_peak_lower_bound"])
        self.assertEqual(
            [c["evidence_class"] for c in data_4b["rows"][0]["cells"]],
            ["measured", "measured", "advisory", "advisory"],
        )
        for row in data_4b["rows"][1:]:
            self.assertEqual([c["evidence_class"] for c in row["cells"]], ["advisory"] * 4)

        # 9b: disk row carries interrupted class and risk peak lower bound without calibrating.
        _, env_9b = self.matrix(QWEN_9B, "--contexts", "4096,8192")
        data_9b = env_9b["data"]
        self.assertEqual(data_9b["evidence_class"], "advisory")
        self.assertEqual(data_9b["interrupted_runs"], 3)
        self.assertEqual(data_9b["risk_peak_lower_bound"]["value"], 11_880_536_712)
        for cell in data_9b["rows"][0]["cells"]:
            self.assertEqual(cell["evidence_class"], "interrupted")
            self.assertFalse(cell["engine_overhead_calibrated"])
            self.assertIsNone(cell["engine_overhead"]["value"])
            self.assertEqual(cell["risk_peak_lower_bound"]["value"], 11_880_536_712)
        self.assertIn("[interrupted]", data_9b["table"])
        self.assertIn("Нижняя граница пика", data_9b["table"])

        # Unmeasured model: every cell is advisory with no risk peak.
        _, env_other = self.matrix("other:4b", "--contexts", "4096")
        self.assertEqual(env_other["data"]["evidence_class"], "advisory")
        self.assertIsNone(env_other["data"]["risk_peak_lower_bound"])
        self.assertEqual(env_other["data"]["rows"][0]["cells"][0]["evidence_class"], "advisory")

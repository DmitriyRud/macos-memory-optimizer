"""Packed weights: U32 words are not parameters, no estimate is below the file on disk."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from llm_helpers import (
    DISK_4B,
    DISK_9B,
    PARAMS_4B,
    QWEN_4B,
    QWEN_9B,
    config_4b,
    config_9b,
    header_4b,
    safetensors_bytes,
    write_store,
)
from mmo import llm_estimate as le
from mmo import model_sources as ms
from mmo.packed import quant_type_bits


class TempDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def model(self, header: dict[str, Any], config: Any = None) -> dict[str, Any]:
        path = self.root / "model.safetensors"
        path.write_bytes(safetensors_bytes(header))
        return le.read_safetensors_model(path, config)


class PackedParams(TempDir):
    def test_4b_estimate_is_3_95_gb_not_0_82(self):
        info = self.model(header_4b())
        self.assertEqual(info["total_params"], PARAMS_4B)
        self.assertEqual(info["on_disk"]["gb"], 3.95)
        matrix = le.build_quant_context_matrix(
            model_ref=QWEN_4B, config=config_4b(), safetensors_info=info
        )
        rows = {r["quant"]: r["weights"]["gb"] for r in matrix["rows"]}
        self.assertEqual(rows["disk"], 3.95)
        self.assertEqual(rows["4bit"], 3.95)
        self.assertEqual(rows["bf16"], 9.08)

    def test_no_matrix_cell_is_below_the_weights_on_disk(self):
        for source in ("safetensors_info", "weights_on_disk"):
            info = self.model(header_4b())
            kwargs = (
                {"safetensors_info": info}
                if source == "safetensors_info"
                else {"weights_on_disk": DISK_4B, "params": PARAMS_4B}
            )
            floor = info["on_disk"]["bytes"] if source == "safetensors_info" else DISK_4B
            matrix = le.build_quant_context_matrix(model_ref=QWEN_4B, config=config_4b(), **kwargs)
            for row in matrix["rows"]:
                with self.subTest(source=source, quant=row["quant"]):
                    self.assertGreaterEqual(row["weights"]["bytes"], floor)
                    for cell in row["cells"]:
                        self.assertGreaterEqual(cell["weights_plus_kv"]["bytes"], floor)
            raised = [r["quant"] for r in matrix["rows"] if r["raised_to_disk_size"]]
            self.assertEqual(raised, ["6bit", "4bit", "3bit"])
            self.assertIn("другим файлом весов", le.render_quant_context_matrix(matrix))

    def test_file_size_counts_when_it_exceeds_the_tensor_bytes(self):
        header = {"w": {"dtype": "F32", "shape": [2]}}
        info = self.model(header)
        self.assertEqual(info["total"]["bytes"], 8)
        self.assertEqual(info["on_disk"]["bytes"], len(safetensors_bytes(header)))

    def test_bits_from_mlx_config_with_module_override(self):
        header = {
            "model.layers.0.mlp.up_proj.weight": {"dtype": "U32", "shape": [16, 8]},
            "model.layers.0.mlp.up_proj.scales": {"dtype": "BF16", "shape": [16, 1]},
            "model.layers.0.mlp.up_proj.biases": {"dtype": "BF16", "shape": [16, 1]},
            "model.embed_tokens.weight": {"dtype": "U32", "shape": [16, 16]},
            "model.embed_tokens.scales": {"dtype": "BF16", "shape": [16, 1]},
        }
        quant = {"bits": 4, "group_size": 64, "model.embed_tokens": {"bits": 8, "group_size": 64}}
        info = self.model(header, {"quantization": quant})
        # 128 words x 8 weights + 256 words x 4 weights; scales and biases are not parameters.
        self.assertEqual(info["total_params"], 128 * 8 + 256 * 4)
        self.assertEqual(info["tensors"]["model.embed_tokens.weight"]["quant_bits"], 8)

    def test_bits_from_scale_shape_with_group_size(self):
        header = {
            "__metadata__": {"group_size": "32"},
            "a.weight": {"dtype": "U32", "shape": [4, 1024]},
            "a.weight.scale": {"dtype": "U8", "shape": [4, 128]},
        }
        info = self.model(header)
        self.assertEqual(info["tensors"]["a.weight"]["quant_bits"], 8)

    def test_unknown_bits_never_fall_back_to_element_count(self):
        header = {
            "model.layers.0.mlp.up_proj.weight": {"dtype": "U32", "shape": [16, 8]},
            "model.layers.0.mlp.up_proj.scales": {"dtype": "BF16", "shape": [16, 1]},
        }
        info = self.model(header)
        self.assertIsNone(info["total_params"])
        self.assertIn("U32", info["params_reason"])
        self.assertEqual(info["total"]["bytes"], 16 * 8 * 4 + 32)
        roles = le.classify_weights_by_role(info)
        self.assertIsNone(roles["roles"][le.ROLE_TEXT_DECODER]["params"])
        matrix = le.build_quant_context_matrix(
            model_ref=QWEN_4B, config=config_4b(), safetensors_info=info
        )
        self.assertEqual(matrix["rows"][0]["quant"], le.DISK_ROW)
        self.assertIsNotNone(matrix["rows"][0]["weights"]["bytes"])
        self.assertEqual(matrix["rows"][1]["weights"]["provenance"], le.UNKNOWN)
        self.assertIn("disk (?)", le.render_quant_context_matrix(matrix))

    def test_quant_type_names(self):
        for name, bits in {
            "nvfp4": 4,
            "mxfp8": 8,
            "int4": 4,
            "Q4_K_M": 4,
            "bf16": None,
            "fp16": None,
            "": None,
            None: None,
        }.items():
            with self.subTest(name=name):
                self.assertEqual(quant_type_bits(name), bits)


class OllamaStore(TempDir):
    def test_4b_and_9b_weights_match_the_manifest(self):
        for ref, disk, config in (
            (QWEN_4B, DISK_4B, config_4b()),
            (QWEN_9B, DISK_9B, config_9b()),
        ):
            with self.subTest(model=ref):
                write_store(self.root, ref, disk, config)
                self.assertEqual(le.estimate_weights(ref, self.root, None, None)["bytes"], disk)
                manifest, reason = ms.read_manifest(ref, self.root)
                self.assertIsNone(reason)
                self.assertEqual(ms.ollama_config(manifest, self.root), config)

    def test_params_from_blob_headers(self):
        write_store(self.root, QWEN_4B, DISK_4B, header=header_4b())
        manifest, _ = ms.read_manifest(QWEN_4B, self.root)
        info = ms.ollama_tensors(manifest, self.root)
        self.assertEqual(info["total_params"], PARAMS_4B)
        self.assertEqual(info["on_disk"]["bytes"], DISK_4B)

    def test_missing_blob_and_bad_digest_are_unknown(self):
        write_store(self.root, QWEN_4B, DISK_4B)
        manifest, _ = ms.read_manifest(QWEN_4B, self.root)
        assert manifest is not None
        self.assertEqual(ms.ollama_tensors(manifest, self.root)["provenance"], le.UNKNOWN)
        manifest["layers"][0]["digest"] = "sha256:../../etc/passwd"
        self.assertIn("digest", ms.ollama_tensors(manifest, self.root)["reason"])

    def test_vision_projector_layer_is_part_of_the_weights(self):
        layers = [
            {"mediaType": "application/vnd.ollama.image.model", "size": 100},
            {"mediaType": "application/vnd.ollama.image.projector", "size": 7},
        ]
        self.assertEqual(le.weights_from_manifest({"layers": layers}), (107, None))

    def test_model_ref_cannot_leave_the_store(self):
        for ref in ("qwen3.5:4b", "user/model:v2", "hf.co/user/model:Q4_K_M"):
            self.assertTrue(ms.valid_model_ref(ref), ref)
        for ref in ("../x", "a/../b", "/abs", "a:../b", "a b", "", "a/b/c/d", "-x"):
            self.assertFalse(ms.valid_model_ref(ref), ref)


class ConfigOnly(unittest.TestCase):
    def test_params_match_the_real_files(self):
        # Reference counts come from the blob headers of the published models.
        for config, decoder in ((config_4b(), 3_570_052_096), (config_9b(), 6_919_565_992)):
            groups, reason = ms.params_from_config(config)
            self.assertIsNone(reason)
            assert groups is not None
            self.assertAlmostEqual(groups["decoder"] / decoder, 1.0, delta=0.005)

    def test_missing_head_dim_is_derived_and_marked_approximate(self):
        config = {
            "num_hidden_layers": 32,
            "hidden_size": 4096,
            "intermediate_size": 14336,
            "num_attention_heads": 32,
            "num_key_value_heads": 8,
            "vocab_size": 128256,
        }
        groups, reason = ms.params_from_config(config)
        self.assertIsNone(reason)
        assert groups is not None
        # Llama 3.1 8B has 8 030 261 248 parameters, of which 65 × 4096 are norms.
        self.assertEqual(sum(groups.values()), 8_030_261_248 - 65 * 4096)
        kv = le.estimate_kv_cache(config, 4096, 1, 16)
        self.assertEqual(kv["bytes"], 2 * 8 * 128 * 32 * 4096 * 2)
        self.assertEqual(kv["provenance"], le.APPROXIMATE)
        self.assertIn("head_dim", kv["source"])
        explicit = le.estimate_kv_cache({**config, "head_dim": 128}, 4096, 1, 16)
        self.assertEqual((explicit["bytes"], explicit["provenance"]), (kv["bytes"], le.COMPUTED))
        for broken in ({"head_dim": 0}, {"num_attention_heads": 30}, {"hidden_size": None}):
            with self.subTest(broken=broken):
                self.assertIsNone(ms.params_from_config({**config, **broken})[0])
                self.assertIsNone(le.estimate_kv_cache({**config, **broken}, 4096, 1, 16)["bytes"])

    def test_4bit_estimate_is_not_below_the_file(self):
        for config, disk in ((config_4b(), DISK_4B), (config_9b(), DISK_9B)):
            weights, params = ms.weights_from_config(config, 4)
            self.assertGreaterEqual(weights["bytes"], disk)
            self.assertLess(weights["bytes"], disk * 1.25)
            self.assertEqual(weights["provenance"], le.APPROXIMATE)
            self.assertIsNotNone(params)

    def test_dtype_is_used_when_no_bits_are_given(self):
        weights, params = ms.weights_from_config(config_4b(), None)
        assert params is not None
        self.assertEqual(weights["bytes"], params * 2)

    def test_unsupported_architectures_are_unknown(self):
        for change, expected in (
            ({"num_experts": 8}, "MoE"),
            ({"hidden_size": None}, "hidden_size"),
            ({"layer_types": ["mamba"] * 32}, "mamba"),
            ({"layer_types": ["full_attention"] * 3}, "num_hidden_layers"),
        ):
            config = config_4b()
            config["text_config"].update(change)
            with self.subTest(change=change):
                weights, params = ms.weights_from_config(config, 4)
                self.assertIsNone(weights["bytes"])
                self.assertIsNone(params)
                self.assertIn(expected, weights["reason"])
        self.assertIn("config.json", ms.weights_from_config(None, 4)[0]["reason"])


class Provenance(TempDir):
    def test_sum_is_never_stronger_than_its_weakest_part(self):
        def part(provenance: str) -> dict[str, Any]:
            return {"provenance": provenance}

        self.assertEqual(le.sum_provenance(part(le.MEASURED)), le.COMPUTED)
        self.assertEqual(le.sum_provenance(part(le.APPROXIMATE), part(le.MEASURED)), le.APPROXIMATE)

    def test_approximate_weights_make_the_total_approximate(self):
        runs = self.root / "runs"
        runs.mkdir()
        (runs / "run.json").write_text(
            '{"model": "qwen3.5:4b", "engine": "mlx", "engine_version": "Ollama 0.40.23", '
            '"weights_id": "sha256:test", "prefill_block": 2048, "mtp": false, '
            '"ctx": 131072, "batch": 1, "measured_overhead_bytes": 500000000}',
            encoding="utf-8",
        )
        matrix = le.build_quant_context_matrix(
            model_ref=QWEN_4B, config=config_4b(), params=PARAMS_4B, runs_dir=runs
        )
        by_quant = {r["quant"]: r["cells"][0] for r in matrix["rows"]}
        for key in ("weights_plus_kv", "total_with_overhead"):
            self.assertEqual(by_quant["4bit"][key]["provenance"], le.APPROXIMATE)
            self.assertEqual(by_quant["bf16"][key]["provenance"], le.COMPUTED)

    def test_formula_weights_are_approximate_in_the_model_estimate(self):
        est = le.estimate_model_memory(
            QWEN_4B,
            models_dir=self.root,
            config=config_4b(),
            params=PARAMS_4B,
            weight_bits=4,
            context_tokens=4096,
            batch=1,
            kv_bits=16,
        )
        self.assertEqual(est["weights"]["provenance"], le.APPROXIMATE)
        self.assertEqual(est["weights_plus_kv"]["provenance"], le.APPROXIMATE)
        self.assertIn("[Приближённо]", le.render_protocol_block(est))


if __name__ == "__main__":
    unittest.main()

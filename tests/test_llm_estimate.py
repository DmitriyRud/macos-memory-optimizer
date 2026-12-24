"""llm_estimate: advisory memory estimate for LLM run protocol (not used by admission)."""

from __future__ import annotations

import inspect
import json
import tempfile
import unittest
from pathlib import Path

from mmo import admission
from mmo import llm_estimate as le

MODEL = "qwen3.5:4b"
TENSOR = "application/vnd.ollama.image.tensor"
JSON_LAYER = "application/vnd.ollama.image.json"
# Synthetic 32-layer hybrid stack with 8 full-attention layers (test data, not local facts).
QWEN_LIKE_TYPES = ["linear_attention", "linear_attention", "linear_attention", "full_attention"] * 8

QWEN_CONFIG_PATH = (Path(__file__).resolve().parents[1]
                    / "docs/research/llm-runs/qwen3.5-config/config.json")


def qwen_like_config() -> dict:
    return {"text_config": {"num_hidden_layers": 32, "layer_types": list(QWEN_LIKE_TYPES),
                            "num_key_value_heads": 4, "head_dim": 256}}


def write_manifest(models_dir: Path, layers: list[dict], model_ref: str = MODEL) -> None:
    name, _, tag = model_ref.partition(":")
    path = models_dir / "manifests" / "registry.ollama.ai" / "library" / name / tag
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schemaVersion": 2, "layers": layers}), encoding="utf-8")


class Weights(unittest.TestCase):
    def test_sums_only_tensor_layers_with_explicit_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp)
            write_manifest(models, [
                {"mediaType": TENSOR, "size": 1_000_000_000},
                {"mediaType": TENSOR, "size": 500_000_000},
                {"mediaType": JSON_LAYER, "size": 12_345},
            ])
            w = le.estimate_weights(MODEL, models, None, None)
        self.assertEqual(w["bytes"], 1_500_000_000)
        self.assertEqual(w["gb"], 1.5)
        self.assertEqual(w["gib"], round(1_500_000_000 / le.GIB, 2))
        self.assertEqual(w["provenance"], "COMPUTED")
        self.assertIn("манифест", w["source"])

    def test_missing_manifest_is_unavailable_with_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = le.estimate_weights(MODEL, Path(tmp), None, None)
        self.assertIsNone(w["bytes"])
        self.assertIsNone(w["gb"])
        self.assertEqual(w["provenance"], "UNKNOWN")
        self.assertIn("не найден", w["reason"])

    def test_tensor_without_valid_size_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp)
            write_manifest(models, [{"mediaType": TENSOR, "size": 0}])
            w = le.estimate_weights(MODEL, models, None, None)
        self.assertIsNone(w["bytes"])
        self.assertIn("известным размером", w["reason"])

    def test_formula_fallback_when_manifest_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = le.estimate_weights(MODEL, Path(tmp), 4_000_000_000, 4)
        self.assertEqual(w["bytes"], 2_000_000_000)
        self.assertIn("параметры × бит ÷ 8", w["source"])

    def test_manifest_path_for_namespaced_model(self):
        path = le.manifest_path("user/model:v2", Path("/m"))
        self.assertEqual(path, Path("/m/manifests/registry.ollama.ai/user/model/v2"))
        self.assertEqual(le.manifest_path("qwen3.5", Path("/m")).name, "latest")


class KvCache(unittest.TestCase):
    def test_counts_only_full_attention_layers(self):
        kv = le.estimate_kv_cache(qwen_like_config(), 4096, 1, 16)
        # 8 full layers x 2 x 4 KV heads x 256 x 4096 ctx x 1 batch x 16 bits / 8
        self.assertEqual(kv["bytes"], 134_217_728)
        self.assertEqual(kv["gib"], round(134_217_728 / le.GIB, 2))
        self.assertEqual(kv["provenance"], "COMPUTED")

    def test_linear_layers_do_not_contribute(self):
        all_full = {"num_hidden_layers": 32, "layer_types": ["full_attention"] * 32,
                    "num_key_value_heads": 4, "head_dim": 256}
        hybrid = le.estimate_kv_cache(qwen_like_config(), 4096, 1, 16)["bytes"]
        full = le.estimate_kv_cache(all_full, 4096, 1, 16)["bytes"]
        self.assertEqual(full, hybrid * 4)

    def test_scales_with_context_batch_and_bits(self):
        base = le.estimate_kv_cache(qwen_like_config(), 4096, 1, 16)["bytes"]
        self.assertEqual(le.estimate_kv_cache(qwen_like_config(), 8192, 1, 16)["bytes"], base * 2)
        self.assertEqual(le.estimate_kv_cache(qwen_like_config(), 4096, 2, 16)["bytes"], base * 2)
        self.assertEqual(le.estimate_kv_cache(qwen_like_config(), 4096, 1, 8)["bytes"], base // 2)

    def test_missing_config_is_unavailable(self):
        kv = le.estimate_kv_cache(None, 4096, 1, 16)
        self.assertIsNone(kv["bytes"])
        self.assertEqual(kv["provenance"], "UNKNOWN")
        self.assertIn("config.json", kv["reason"])

    def test_missing_layer_types_is_unavailable(self):
        cfg = {"num_hidden_layers": 32, "num_key_value_heads": 4, "head_dim": 256}
        kv = le.estimate_kv_cache(cfg, 4096, 1, 16)
        self.assertIsNone(kv["bytes"])
        self.assertIn("layer_types", kv["reason"])

    def test_layer_count_mismatch_is_unavailable(self):
        cfg = qwen_like_config()
        cfg["text_config"]["num_hidden_layers"] = 30
        self.assertIn("не совпадает", le.estimate_kv_cache(cfg, 4096, 1, 16)["reason"])

    def test_missing_context_batch_or_bits_are_named(self):
        kv = le.estimate_kv_cache(qwen_like_config(), None, None, None)
        self.assertIsNone(kv["bytes"])
        for phrase in ("контекст", "batch", "разрядность"):
            self.assertIn(phrase, kv["reason"])


class ConfigFile(unittest.TestCase):
    def test_reads_dict_and_rejects_missing_or_broken_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "config.json"
            good.write_text(json.dumps(qwen_like_config()), encoding="utf-8")
            broken = Path(tmp) / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            self.assertEqual(le.read_config_json(good), qwen_like_config())
            self.assertIsNone(le.read_config_json(broken))
            self.assertIsNone(le.read_config_json(Path(tmp) / "absent.json"))
        self.assertIsNone(le.read_config_json(None))

    def test_saved_qwen35_4b_config_has_8_full_attention_layers_of_32(self):
        profile, reason = le.attention_profile(le.read_config_json(QWEN_CONFIG_PATH))
        self.assertIsNone(reason)
        self.assertEqual(profile, {"layers": 32, "full_attention_layers": 8,
                                   "kv_heads": 4, "head_dim": 256})


class Total(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.models = Path(self._tmp.name)
        write_manifest(self.models, [{"mediaType": TENSOR, "size": 3_000_000_000}])

    def tearDown(self):
        self._tmp.cleanup()

    def test_total_is_weights_plus_kv_and_overhead_unknown(self):
        est = le.estimate_model_memory(MODEL, models_dir=self.models, config=qwen_like_config(),
                                       context_tokens=4096, batch=1, kv_bits=16)
        self.assertEqual(est["weights_plus_kv"]["bytes"], 3_000_000_000 + 134_217_728)
        self.assertIsNone(est["engine_overhead"]["bytes"])
        self.assertEqual(est["engine_overhead"]["provenance"], "UNKNOWN")
        self.assertIn("не измерены", est["engine_overhead"]["reason"])

    def test_total_unavailable_with_reason_when_kv_missing(self):
        est = le.estimate_model_memory(MODEL, models_dir=self.models, config=None)
        self.assertIsNone(est["weights_plus_kv"]["bytes"])
        self.assertIn("KV-кэш", est["weights_plus_kv"]["reason"])
        self.assertEqual(est["weights"]["bytes"], 3_000_000_000)

    def test_estimate_is_advisory_and_flagged_off_admission(self):
        est = le.estimate_model_memory(MODEL, models_dir=self.models)
        self.assertTrue(est["advisory"])
        self.assertFalse(est["affects_admission"])

    def test_admission_does_not_reference_estimate(self):
        self.assertNotIn("llm_estimate", inspect.getsource(admission))


class ProtocolBlock(unittest.TestCase):
    def test_block_states_units_class_and_unknown_overhead(self):
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp)
            write_manifest(models, [{"mediaType": TENSOR, "size": 3_000_000_000}])
            est = le.estimate_model_memory(MODEL, models_dir=models, config=qwen_like_config(),
                                           context_tokens=4096, batch=1, kv_bits=16)
            block = le.render_protocol_block(est)
        self.assertIn("GB (", block)
        self.assertIn("GiB)", block)
        self.assertIn("[Вычислено]", block)
        self.assertIn("[UNKNOWN]", block)
        self.assertIn("Не влияет на решение ALLOW/DEFER/DENY", block)
        self.assertNotIn(tmp, block)

    def test_unavailable_values_show_reason_not_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            est = le.estimate_model_memory(MODEL, models_dir=Path(tmp))
            block = le.render_protocol_block(est)
        self.assertIn("недоступно (", block)
        self.assertIn("не найден", block)
        self.assertNotIn(" 0.00 GB", block)


if __name__ == "__main__":
    unittest.main()

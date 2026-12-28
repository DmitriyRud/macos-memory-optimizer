"""llm_estimate: advisory memory estimate for LLM run protocol (not used by admission)."""

from __future__ import annotations

import inspect
import json
import re
import struct
import tempfile
import unittest
from pathlib import Path
from typing import Any

from helpers import RecordingRunner, SystemState, balanced_counters, make_point
from mmo import admission
from mmo import llm_estimate as le

MODEL = "qwen3.5:4b"
TENSOR = "application/vnd.ollama.image.tensor"
JSON_LAYER = "application/vnd.ollama.image.json"
# Synthetic 32-layer hybrid stack with 8 full-attention layers (test data, not local facts).
QWEN_LIKE_TYPES = ["linear_attention", "linear_attention", "linear_attention", "full_attention"] * 8

QWEN_CONFIG_PATH = (
    Path(__file__).resolve().parents[1] / "docs/research/llm-runs/qwen3.5-config/config.json"
)
LLM_RUNS_DIR = Path(__file__).resolve().parents[1] / "docs/research/llm-runs"
NO_RUNS_DIR = LLM_RUNS_DIR / "qwen3.5-config"  # holds a model config, no measured run


def qwen_like_config() -> dict[str, Any]:
    return {
        "text_config": {
            "num_hidden_layers": 32,
            "layer_types": list(QWEN_LIKE_TYPES),
            "num_key_value_heads": 4,
            "head_dim": 256,
        }
    }


def write_manifest(models_dir: Path, layers: list[dict[str, Any]], model_ref: str = MODEL) -> None:
    name, _, tag = model_ref.partition(":")
    path = models_dir / "manifests" / "registry.ollama.ai" / "library" / name / tag
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schemaVersion": 2, "layers": layers}), encoding="utf-8")


def write_safetensors(path: Path, header: dict[str, Any], payload: bytes = b"") -> Path:
    """Write a minimal .safetensors file (8-byte little-endian length + UTF-8 JSON header)."""
    raw_header = json.dumps(header).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(raw_header)) + raw_header + payload)
    return path


class Weights(unittest.TestCase):
    def test_sums_only_tensor_layers_with_explicit_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp)
            write_manifest(
                models,
                [
                    {"mediaType": TENSOR, "size": 1_000_000_000},
                    {"mediaType": TENSOR, "size": 500_000_000},
                    {"mediaType": JSON_LAYER, "size": 12_345},
                ],
            )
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


class SafetensorsHeaders(unittest.TestCase):
    def test_reads_all_common_dtypes_without_loading_weights(self):
        header = {
            "__metadata__": {"format": "pt"},
            "t_f32": {"dtype": "F32", "shape": [10, 4], "data_offsets": [0, 160]},
            "t_f16": {"dtype": "F16", "shape": [10, 4], "data_offsets": [160, 240]},
            "t_bf16": {"dtype": "BF16", "shape": [8, 8], "data_offsets": [240, 368]},
            "t_fp8_e4m3": {"dtype": "F8_E4M3", "shape": [16], "data_offsets": [368, 384]},
            "t_fp8_e5m2": {"dtype": "F8_E5M2", "shape": [16], "data_offsets": [384, 400]},
            "t_i8": {"dtype": "I8", "shape": [12], "data_offsets": [400, 412]},
            "t_u8": {"dtype": "U8", "shape": [12], "data_offsets": [412, 424]},
            "t_i32": {"dtype": "I32", "shape": [5], "data_offsets": [424, 444]},
            "t_i64": {"dtype": "I64", "shape": [3], "data_offsets": [444, 468]},
            "t_scalar": {"dtype": "F32", "shape": [], "data_offsets": [468, 472]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = write_safetensors(Path(tmp) / "model.safetensors", header)
            res = le.read_safetensors_model(path)
        expected_bytes = (
            40 * 4
            + 40 * 2
            + 64 * 2
            + 16 * 1
            + 16 * 1
            + 12 * 1
            + 12 * 1
            + 5 * 4
            + 3 * 8
            + 1 * 4
        )
        expected_params = 40 + 40 + 64 + 16 + 16 + 12 + 12 + 5 + 3 + 1
        self.assertEqual(res["provenance"], le.COMPUTED)
        self.assertEqual(res["total"]["bytes"], expected_bytes)
        self.assertEqual(res["total_params"], expected_params)
        self.assertEqual(res["tensor_count"], 10)
        self.assertEqual(res["dtypes"]["BF16"]["bytes"], 128)
        self.assertEqual(res["dtypes"]["F8_E4M3"]["bytes"], 16)
        self.assertEqual(res["dtypes"]["I64"]["bytes"], 24)

    def test_sharded_model_via_index_json_and_directory_autodetect(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_safetensors(
                root / "model-00001-of-00002.safetensors",
                {
                    "model.embed_tokens.weight": {"dtype": "BF16", "shape": [100, 16]},
                    "model.layers.0.self_attn.q_proj.weight": {
                        "dtype": "F8_E4M3",
                        "shape": [16, 16],
                    },
                },
            )
            write_safetensors(
                root / "model-00002-of-00002.safetensors",
                {
                    "lm_head.weight": {"dtype": "BF16", "shape": [100, 16]},
                },
            )
            index_path = root / "model.safetensors.index.json"
            index_path.write_text(
                json.dumps(
                    {
                        "metadata": {"total_size": 999999},
                        "weight_map": {
                            "model.embed_tokens.weight": "model-00001-of-00002.safetensors",
                            "model.layers.0.self_attn.q_proj.weight": (
                                "model-00001-of-00002.safetensors"
                            ),
                            "lm_head.weight": "model-00002-of-00002.safetensors",
                        },
                    }
                ),
                encoding="utf-8",
            )
            by_index = le.read_safetensors_model(index_path)
            by_dir = le.read_safetensors_model(root)
            est_w = le.estimate_weights(MODEL, root, None, None, safetensors_path=root)

        expected_bytes = 1600 * 2 + 256 * 1 + 1600 * 2
        self.assertEqual(by_index["provenance"], le.COMPUTED)
        self.assertEqual(by_index["total"]["bytes"], expected_bytes)
        self.assertEqual(by_index["total_params"], 3456)
        self.assertEqual(
            by_index["shards"],
            ["model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors"],
        )
        self.assertEqual(by_dir["total"]["bytes"], expected_bytes)
        self.assertEqual(est_w["bytes"], expected_bytes)

    def test_corrupt_truncated_unknown_dtype_and_missing_shard_are_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. Missing file
            missing = le.read_safetensors_model(root / "absent.safetensors")
            self.assertEqual(missing["provenance"], le.UNKNOWN)
            self.assertIsNone(missing["total"]["bytes"])
            self.assertNotIn(tmp, missing["reason"])

            # 2. Truncated length prefix (< 8 bytes)
            short = root / "short.safetensors"
            short.write_bytes(b"\x01\x02\x03")
            res_short = le.read_safetensors_model(short)
            self.assertEqual(res_short["provenance"], le.UNKNOWN)
            self.assertIn("8 байт", res_short["reason"])

            # 3. Truncated JSON header
            trunc = root / "trunc.safetensors"
            trunc.write_bytes(struct.pack("<Q", 200) + b'{"a":')
            res_trunc = le.read_safetensors_model(trunc)
            self.assertEqual(res_trunc["provenance"], le.UNKNOWN)
            self.assertIn("обрезан", res_trunc["reason"])

            # 4. Oversized header
            huge = root / "huge.safetensors"
            huge.write_bytes(struct.pack("<Q", le.MAX_SAFETENSORS_HEADER_BYTES + 1))
            res_huge = le.read_safetensors_model(huge)
            self.assertEqual(res_huge["provenance"], le.UNKNOWN)
            self.assertIn("лимит", res_huge["reason"])

            # 5. Unknown dtype
            bad_dtype = write_safetensors(
                root / "bad_dtype.safetensors",
                {"w": {"dtype": "FP9_MAGIC", "shape": [4, 4]}},
            )
            res_dtype = le.read_safetensors_model(bad_dtype)
            self.assertEqual(res_dtype["provenance"], le.UNKNOWN)
            self.assertIn("FP9_MAGIC", res_dtype["reason"])

            # 6. Index pointing to missing shard
            bad_idx = root / "broken.safetensors.index.json"
            bad_idx.write_text(
                json.dumps({"weight_map": {"w": "missing-shard.safetensors"}}),
                encoding="utf-8",
            )
            res_idx = le.read_safetensors_model(bad_idx)
            self.assertEqual(res_idx["provenance"], le.UNKNOWN)
            self.assertIn("missing-shard.safetensors", res_idx["reason"])

            # 7. Path traversal in index weight_map
            trav_idx = root / "trav.safetensors.index.json"
            trav_idx.write_text(
                json.dumps({"weight_map": {"w": "../outside.safetensors"}}),
                encoding="utf-8",
            )
            res_trav = le.read_safetensors_model(trav_idx)
            self.assertEqual(res_trav["provenance"], le.UNKNOWN)
            self.assertIn("пределы", res_trav["reason"])

            # 8. Tensor declared in weight_map missing from shard header
            write_safetensors(
                root / "shard1.safetensors",
                {"actual.weight": {"dtype": "F16", "shape": [2, 2]}},
            )
            mismatch_idx = root / "mismatch.safetensors.index.json"
            mismatch_idx.write_text(
                json.dumps({"weight_map": {"expected.weight": "shard1.safetensors"}}),
                encoding="utf-8",
            )
            res_mm = le.read_safetensors_model(mismatch_idx)
            self.assertEqual(res_mm["provenance"], le.UNKNOWN)
            self.assertIn("expected.weight", res_mm["reason"])


class WeightRolesAndMoE(unittest.TestCase):
    def test_classifies_all_roles_and_puts_unknown_into_other(self):
        cases = {
            "model.layers.0.self_attn.q_proj.weight": le.ROLE_TEXT_DECODER,
            "model.language_model.layers.3.mlp.gate_proj.weight": le.ROLE_TEXT_DECODER,
            "model.norm.weight": le.ROLE_TEXT_DECODER,
            "transformer.h.0.attn.c_attn.weight": le.ROLE_TEXT_DECODER,
            "vision_tower.vision_model.encoder.layers.0.weight": le.ROLE_VISION,
            "model.visual.blocks.0.attn.qkv.weight": le.ROLE_VISION,
            "multi_modal_projector.linear_1.weight": le.ROLE_VISION,
            "model.mm_projector.0.weight": le.ROLE_VISION,
            "model.embed_tokens.weight": le.ROLE_HOST_TABLES,
            "lm_head.weight": le.ROLE_HOST_TABLES,
            "model.embed_tokens_per_layer.weight": le.ROLE_HOST_TABLES,
            "model.layers.0.per_layer_embeddings.weight": le.ROLE_HOST_TABLES,
            "mtp.layers.0.self_attn.q_proj.weight": le.ROLE_DRAFTER_MTP,
            "mtp.fc.weight": le.ROLE_DRAFTER_MTP,
            "model.mtp.norm.weight": le.ROLE_DRAFTER_MTP,
            "drafter.layers.0.weight": le.ROLE_DRAFTER_MTP,
            "medusa_head.0.0.linear.weight": le.ROLE_DRAFTER_MTP,
            "audio_tower.layers.0.weight": le.ROLE_OTHER,
            "model.custom_sensor.weight": le.ROLE_OTHER,
            "unrecognized_blob": le.ROLE_OTHER,
        }
        for name, expected in cases.items():
            with self.subTest(tensor=name):
                self.assertEqual(le.classify_tensor_role(name), expected)

    def test_role_aggregation_and_moe_active_params_per_expert(self):
        header: dict[str, Any] = {
            "model.embed_tokens.weight": {"dtype": "BF16", "shape": [100, 10]},  # 1000
            "lm_head.weight": {"dtype": "BF16", "shape": [100, 10]},  # 1000
            "model.layers.0.self_attn.q_proj.weight": {"dtype": "BF16", "shape": [10, 10]},  # 100
            "model.layers.0.mlp.gate.weight": {"dtype": "BF16", "shape": [8, 10]},  # 80
            "model.layers.0.mlp.shared_expert.up_proj.weight": {
                "dtype": "BF16",
                "shape": [10, 20],
            },  # 200
            "model.visual.patch_embed.weight": {"dtype": "BF16", "shape": [50, 10]},  # 500
            "mtp.fc.weight": {"dtype": "BF16", "shape": [20, 10]},  # 200
            "audio_tower.conv.weight": {"dtype": "BF16", "shape": [30, 10]},  # 300
        }
        for idx in range(8):
            header[f"model.layers.0.mlp.experts.{idx}.w1.weight"] = {
                "dtype": "BF16",
                "shape": [10, 50],  # 500 each -> 4000 total routed
            }

        cfg = {"num_experts_per_tok": 2, "num_local_experts": 8}
        with tempfile.TemporaryDirectory() as tmp:
            st = le.read_safetensors_model(
                write_safetensors(Path(tmp) / "moe.safetensors", header)
            )
            roles = le.classify_weights_by_role(st, config=cfg)

        self.assertEqual(roles["provenance"], le.COMPUTED)
        self.assertEqual(roles["roles"][le.ROLE_HOST_TABLES]["params"], 2000)
        self.assertEqual(roles["roles"][le.ROLE_TEXT_DECODER]["params"], 4380)
        self.assertEqual(roles["roles"][le.ROLE_VISION]["params"], 500)
        self.assertEqual(roles["roles"][le.ROLE_DRAFTER_MTP]["params"], 200)
        self.assertEqual(roles["roles"][le.ROLE_OTHER]["params"], 300)
        self.assertEqual(roles["roles"][le.ROLE_OTHER]["unmatched_prefixes"], ["audio_tower"])

        moe = roles["moe"]
        self.assertTrue(moe["is_moe"])
        self.assertEqual(moe["provenance"], le.COMPUTED)
        self.assertEqual(moe["total_params"], 7380)
        self.assertEqual(moe["routed_expert_params"], 4000)
        self.assertEqual(moe["shared_and_dense_params"], 380)
        # Active routed = 2/8 of 4000 = 1000; decoder active = 380 + 1000 = 1380
        self.assertEqual(moe["active_decoder_params"], 1380)
        # Active text = host_tables (2000) + active_decoder (1380) = 3380
        self.assertEqual(moe["active_params"], 3380)
        self.assertEqual(moe["active_size"]["bytes"], 3380 * 2)

    def test_moe_fused_3d_expert_tensors_and_missing_config_unknown(self):
        header = {
            "model.layers.0.self_attn.q_proj.weight": {"dtype": "F16", "shape": [16, 16]},
            "model.layers.0.mlp.experts.gate_up_proj": {"dtype": "F16", "shape": [8, 32, 16]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            st = le.read_safetensors_model(
                write_safetensors(Path(tmp) / "fused.safetensors", header)
            )
            ok = le.classify_weights_by_role(
                st, config={"num_experts_per_tok": 2, "num_experts": 8}
            )
            missing_k = le.classify_weights_by_role(st, config={"num_experts": 8})
            bad_k = le.classify_weights_by_role(
                st, config={"num_experts_per_tok": 10, "num_experts": 8}
            )

        self.assertEqual(ok["moe"]["provenance"], le.COMPUTED)
        # 256 dense + (2/8)*(8*32*16 = 4096) = 256 + 1024 = 1280
        self.assertEqual(ok["moe"]["active_params"], 1280)
        self.assertEqual(missing_k["moe"]["provenance"], le.UNKNOWN)
        self.assertIsNone(missing_k["moe"]["active_params"])
        self.assertIn("num_experts_per_tok", missing_k["moe"]["reason"])
        self.assertEqual(bad_k["moe"]["provenance"], le.UNKNOWN)


class KvCache(unittest.TestCase):
    def test_counts_only_full_attention_layers(self):
        kv = le.estimate_kv_cache(qwen_like_config(), 4096, 1, 16)
        # 8 full layers x 2 x 4 KV heads x 256 x 4096 ctx x 1 batch x 16 bits / 8
        self.assertEqual(kv["bytes"], 134_217_728)
        self.assertEqual(kv["gib"], round(134_217_728 / le.GIB, 2))
        self.assertEqual(kv["provenance"], "COMPUTED")
        self.assertEqual(kv["details"]["recurrent_layers"], 24)
        self.assertEqual(kv["details"]["recurrent_state"]["scaling"], "O(1)")
        self.assertEqual(kv["details"]["recurrent_state"]["provenance"], "UNKNOWN")

    def test_linear_layers_do_not_contribute(self):
        all_full = {
            "num_hidden_layers": 32,
            "layer_types": ["full_attention"] * 32,
            "num_key_value_heads": 4,
            "head_dim": 256,
        }
        hybrid = le.estimate_kv_cache(qwen_like_config(), 4096, 1, 16)["bytes"]
        full = le.estimate_kv_cache(all_full, 4096, 1, 16)["bytes"]
        self.assertEqual(full, hybrid * 4)

    def test_standard_gqa_without_layer_types(self):
        llama_cfg = {"num_hidden_layers": 32, "num_key_value_heads": 8, "head_dim": 128}
        kv = le.estimate_kv_cache(llama_cfg, 8192, 1, 16)
        # 32 x 2 x 8 x 128 x 8192 x 1 x 16 / 8 = 1_073_741_824 (1 GiB)
        self.assertEqual(kv["bytes"], 1_073_741_824)
        self.assertEqual(kv["details"]["attention_mode"], "gqa")
        self.assertEqual(kv["details"]["full_attention_layers"], 32)

    def test_mla_formula_uses_kv_lora_rank_plus_qk_rope_head_dim(self):
        deepseek_cfg = {
            "num_hidden_layers": 61,
            "kv_lora_rank": 512,
            "qk_rope_head_dim": 64,
        }
        kv = le.estimate_kv_cache(deepseek_cfg, 8192, 1, 16)
        # 61 x (512 + 64) x 8192 x 1 x 16 / 8
        expected = 61 * (512 + 64) * 8192 * 2
        self.assertEqual(kv["bytes"], expected)
        self.assertEqual(kv["provenance"], le.COMPUTED)
        self.assertEqual(kv["details"]["attention_mode"], "mla")

    def test_mla_missing_pair_key_is_unknown(self):
        kv = le.estimate_kv_cache({"num_hidden_layers": 61, "kv_lora_rank": 512}, 8192, 1, 16)
        self.assertIsNone(kv["bytes"])
        self.assertEqual(kv["provenance"], le.UNKNOWN)
        self.assertIn("qk_rope_head_dim", kv["reason"])

    def test_sliding_window_caps_sliding_layers_at_min_context_window(self):
        gemma_like = {
            "num_hidden_layers": 6,
            "layer_types": [
                "sliding_attention",
                "sliding_attention",
                "full_attention",
                "sliding_attention",
                "sliding_attention",
                "full_attention",
            ],
            "sliding_window": 4096,
            "num_key_value_heads": 4,
            "head_dim": 256,
        }
        # context < sliding_window: all 6 layers use 2048
        short_kv = le.estimate_kv_cache(gemma_like, 2048, 1, 16)
        self.assertEqual(short_kv["bytes"], 6 * 2 * 4 * 256 * 2048 * 2)
        self.assertEqual(short_kv["details"]["effective_sliding_tokens"], 2048)

        # context > sliding_window: 2 full layers x 32768 + 4 sliding layers x 4096
        long_kv = le.estimate_kv_cache(gemma_like, 32768, 1, 16)
        expected_long = (2 * 32768 + 4 * 4096) * 2 * 4 * 256 * 2
        self.assertEqual(long_kv["bytes"], expected_long)
        self.assertEqual(long_kv["details"]["effective_sliding_tokens"], 4096)

    def test_sliding_window_without_window_size_is_unknown(self):
        cfg = {
            "num_hidden_layers": 2,
            "layer_types": ["sliding_attention", "full_attention"],
            "num_key_value_heads": 4,
            "head_dim": 256,
        }
        kv = le.estimate_kv_cache(cfg, 8192, 1, 16)
        self.assertIsNone(kv["bytes"])
        self.assertIn("sliding_window", kv["reason"])

    def test_pure_recurrent_layers_have_zero_growing_kv_and_o1_state(self):
        mamba_cfg = {"num_hidden_layers": 24, "layer_types": ["mamba2"] * 24}
        kv = le.estimate_kv_cache(mamba_cfg, 131072, 1, 16)
        self.assertEqual(kv["bytes"], 0)
        self.assertEqual(kv["provenance"], le.COMPUTED)
        self.assertEqual(kv["details"]["attention_mode"], "recurrent_only")
        self.assertEqual(kv["details"]["recurrent_state"]["scaling"], "O(1)")
        self.assertEqual(kv["details"]["recurrent_state"]["layers"], 24)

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

    def test_hybrid_config_without_layer_types_is_unavailable(self):
        cfg = {
            "num_hidden_layers": 32,
            "full_attention_interval": 4,
            "num_key_value_heads": 4,
            "head_dim": 256,
        }
        kv = le.estimate_kv_cache(cfg, 4096, 1, 16)
        self.assertIsNone(kv["bytes"])
        self.assertIn("layer_types", kv["reason"])

    def test_missing_required_keys_are_unknown(self):
        no_layers = le.estimate_kv_cache({"num_key_value_heads": 4, "head_dim": 256}, 4096, 1, 16)
        self.assertIsNone(no_layers["bytes"])
        no_head_dim = le.estimate_kv_cache(
            {"num_hidden_layers": 32, "num_key_value_heads": 4}, 4096, 1, 16
        )
        self.assertIsNone(no_head_dim["bytes"])
        bad_lt = le.estimate_kv_cache(
            {
                "num_hidden_layers": 2,
                "layer_types": ["full_attention", "mystery_layer"],
                "num_key_value_heads": 4,
                "head_dim": 128,
            },
            4096,
            1,
            16,
        )
        self.assertIsNone(bad_lt["bytes"])
        self.assertIn("mystery_layer", bad_lt["reason"])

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
        assert profile is not None
        self.assertEqual(profile["layers"], 32)
        self.assertEqual(profile["full_attention_layers"], 8)
        self.assertEqual(profile["sliding_attention_layers"], 0)
        self.assertEqual(profile["recurrent_layers"], 24)
        self.assertEqual(profile["kv_heads"], 4)
        self.assertEqual(profile["head_dim"], 256)
        self.assertEqual(profile["attention_mode"], "gqa")


class EngineOverheadCalibration(unittest.TestCase):
    def test_repo_reports_count_each_4b_run_once_and_keep_9b_peaks_as_risk_only(self):
        expected_profile = {
            "engine": "mlx",
            "engine_version": "Ollama 0.40.23",
            "weights_id": "sha256:3b6225ff07117608fdd54a729806671494c57980272eab2b7e7dd2b972423c1c",
            "prefill_block": 2048,
            "mtp": False,
        }
        for ctx in (4096, 8192):
            with self.subTest(ctx=ctx):
                cal = le.calibrate_engine_overhead(
                    LLM_RUNS_DIR, model=MODEL, context_tokens=ctx, batch=1
                )
                self.assertEqual((cal["calibrated"], cal["bytes"]), (True, 3_612_901_360))
                self.assertEqual((cal["sample_count"], cal["note"]), (2, None))
                self.assertEqual(cal["min_bytes"], 2_280_718_200)
                self.assertFalse(cal["legacy"])
                self.assertEqual(cal["evidence_class"], le.EVIDENCE_MEASURED)
                self.assertTrue(cal["evidence_note"])
                self.assertEqual(cal["profile"], expected_profile)
        cal = le.calibrate_engine_overhead(LLM_RUNS_DIR, model="qwen3.5:9b")
        self.assertFalse(cal["calibrated"])
        self.assertEqual(cal["evidence_class"], le.EVIDENCE_INTERRUPTED)
        self.assertTrue(cal["evidence_note"])
        self.assertEqual(cal["provenance"], le.UNKNOWN)
        self.assertIsNone(cal["bytes"])
        self.assertEqual(cal["sample_count"], 0)
        self.assertEqual(cal["interrupted_count"], 3)
        self.assertEqual(cal["risk_peak_lower_bound_bytes"], 11_880_536_712)
        self.assertIn("protocol.md", cal["files_checked"])
        self.assertIn("не измерены", cal["reason"])
        self.assertIn("константа не подставляется", cal["reason"])

    def test_a_run_counts_only_for_its_context_and_batch(self):
        profile = dict(engine="mlx", engine_version="v1", weights_id="a", prefill_block=2048,
                       mtp=False)

        def run(context: int | None, batch: int | None, mb: int) -> dict[str, Any]:
            entry = {**profile, "model": MODEL, "ctx": context, "batch": batch,
                     "measured_overhead_bytes": mb * 10**6}
            return {k: v for k, v in entry.items() if v is not None}

        runs = [run(4096, 1, 500), run(32768, 1, 3000)]
        for entries, context, batch, expected, calibrated in (
            (runs, 4096, 1, 3000, True),
            (runs, 2048, 1, 3000, True),      # a larger run is an upper bound
            (runs, 8192, 1, 3000, True),
            ([run(4096, 1, 900), run(4096, 2, 700)], 4096, 1, 900, True),
            ([run(4096, 1, 700), run(4096, 1, 900)], 4096, 1, 900, True),
            ([run(4096, 1, 900), run(4096, 1, 700)], 4096, 1, 900, True),
            ([run(4096, 1, 500), run(8192, 2, 700)], 4096, 2, 700, True),
            ([run(4096, 1, 900), run(8192, 1, 700)], 4096, 1, 900, True),
            (runs, 65536, 1, 3000, False),   # nothing covers it: a guide only
            (runs, 4096, 2, 3000, False),
            ([run(4096, 1, 900), run(8192, 1, 700)], 8192, 1, 900, True),  # never below a smaller
            ([run(None, 1, 500)], 4096, 1, 500, False),
            ([run(4096, None, 500)], 4096, 1, 500, False),
        ):
            with self.subTest(context=context, batch=batch), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "run.json").write_text(json.dumps({"runs": entries}), "utf-8")
                cal = le.calibrate_engine_overhead(
                    Path(tmp), model=MODEL, context_tokens=context, batch=batch
                )
                self.assertEqual((cal["bytes"], cal["calibrated"]), (expected * 10**6, calibrated))
                self.assertEqual(cal["note"] is None, calibrated)

    def test_profile_is_selected_before_the_maximum_or_smaller_run_floor(self):
        profile = dict(engine="mlx", engine_version="v1", weights_id="a", prefill_block=512,
                       mtp=False)
        run = dict(profile, model=MODEL, ctx=8192, batch=1, measured_overhead_bytes=100)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for key, other in (("engine_version", "v2"), ("weights_id", "b"),
                               ("prefill_block", 1024), ("mtp", True)):
                with self.subTest(key=key):
                    changed = {**profile, key: other}
                    entries = [run, {**run, **changed, "ctx": 4096, "measured_overhead_bytes": 900}]
                    (root / "runs.json").write_text(json.dumps(entries), "utf-8")
                    ambiguous = le.calibrate_engine_overhead(root, model=MODEL)
                    self.assertFalse(ambiguous["calibrated"])
                    self.assertIsNone(ambiguous["bytes"])
                    for selector, expected in ((profile, 100), (changed, 900)):
                        cal = le.calibrate_engine_overhead(
                            root, model=MODEL, context_tokens=4096, batch=1, **selector
                        )
                        self.assertEqual(cal["profile"], selector)
                        self.assertFalse(cal["legacy"])
                        self.assertEqual((cal["bytes"], cal["sample_count"]), (expected, 1))

    def test_legacy_builds_and_anonymous_records_with_no_engine_stay_separate(self):
        run = dict(model=MODEL, engine="mlx", engine_version="v1", ctx=4096, batch=1,
                   measured_overhead_bytes=100)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runs.json").write_text(json.dumps([
                run, dict(run, engine_version="v2", measured_overhead_bytes=200),
                {"measured_overhead_bytes": 900},
            ]), "utf-8")
            self.assertIsNone(le.calibrate_engine_overhead(root, model=MODEL)["bytes"])
            cal = le.calibrate_engine_overhead(root, model=MODEL, engine_version="v1")
            self.assertEqual((cal["bytes"], cal["sample_count"]), (100, 1))
            self.assertTrue(cal["legacy"])
            self.assertFalse(cal["calibrated"])
            self.assertEqual(cal["provenance"], le.APPROXIMATE)
            self.assertIn("профиль калибровки не полный", cal["note"])

    def test_legacy_profile_is_never_calibrated_for_any_missing_or_unknown_field(self):
        complete = dict(model=MODEL, engine="mlx", engine_version="v1", weights_id="a",
                        prefill_block=2048, mtp=False, ctx=8192, batch=1,
                        measured_overhead_bytes=500)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for key, missing in (
                ("engine", None),
                ("engine_version", None),
                ("engine_version", "unknown"),
                ("weights_id", None),
                ("weights_id", "unknown"),
                ("prefill_block", None),
                ("prefill_block", "unknown"),
                ("mtp", None),
                ("mtp", "unknown"),
            ):
                with self.subTest(key=key, missing=missing):
                    (root / "run.json").write_text(
                        json.dumps({**complete, key: missing}), "utf-8"
                    )
                    cal = le.calibrate_engine_overhead(
                        root, model=MODEL, context_tokens=4096, batch=1
                    )
                    self.assertTrue(cal["legacy"])
                    self.assertFalse(cal["calibrated"])
                    self.assertEqual(cal["provenance"], le.APPROXIMATE)
                    self.assertIn("профиль калибровки не полный", cal["note"])
                    self.assertIn(key, cal["note"])

    def test_legacy_cannot_inflate_or_extend_coverage_of_a_complete_profile(self):
        run = dict(model=MODEL, engine="mlx", engine_version="v1", weights_id="a",
                   prefill_block=512, mtp=False, ctx=4096, batch=1, measured_overhead_bytes=100)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for key, missing in (("engine_version", None), ("weights_id", ""),
                                 ("prefill_block", None), ("mtp", "unknown")):
                with self.subTest(key=key):
                    legacy = {**run, key: missing, "ctx": 8192, "measured_overhead_bytes": 900}
                    (root / "runs.json").write_text(json.dumps([legacy, run]), "utf-8")
                    for ctx, covered in ((4096, True), (8192, False)):
                        cal = le.calibrate_engine_overhead(root, model=MODEL, context_tokens=ctx)
                        self.assertEqual((cal["bytes"], cal["sample_count"]), (100, 1))
                        self.assertEqual(cal["calibrated"], covered)
                        self.assertFalse(cal["legacy"])

    def test_interrupted_entries_cannot_supply_direct_or_derived_overhead(self):
        run = dict(model=MODEL, engine="mlx", ctx=4096, batch=1,
                   peak_footprint_bytes=900, weights_plus_kv_bytes=400)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for signal in ({"outcome": "WARN"}, {"status": "CRITICAL"}, {"status": "aborted"},
                           {"outcome": "interrupted"}, {"outcome": "cancelled"},
                           {"status": "stopped_due_to_pressure"}, {"stop_reason": "pressure"},
                           {"pressure": 2}, {"pressure_level": 4}, {"done": False}):
                with self.subTest(signal=signal):
                    entries = [{**run, **signal}, {**run, **signal, "measured_overhead_bytes": 999},
                               {**run, **signal, "engine_overhead": {"bytes": 999,
                                                                     "provenance": "MEASURED"}}]
                    (root / "runs.json").write_text(json.dumps(entries), "utf-8")
                    cal = le.calibrate_engine_overhead(root, model=MODEL)
                    self.assertEqual((cal["bytes"], cal["sample_count"]), (None, 0))
                    self.assertEqual(cal["provenance"], le.UNKNOWN)
                    self.assertEqual(cal["risk_peak_lower_bound_bytes"], 900)
                    self.assertFalse(cal["calibrated"])

    def test_report_status_cannot_be_bypassed_by_its_markdown_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = dict(model=MODEL, ctx=4096, batch=1, measured_overhead_bytes=100, peak=500)
            report = {"source": "run.md", "outcome": "WARN", "runs": [run]}
            (root / "run.json").write_text(json.dumps(report), "utf-8")
            (root / "run.md").write_text(
                f"engine_overhead [MEASURED]: 100 bytes; model={MODEL}; ctx=4096; batch=1", "utf-8")
            cal = le.calibrate_engine_overhead(root, model=MODEL, context_tokens=4096, batch=1)
            self.assertEqual((cal["bytes"], cal["sample_count"]), (None, 0))
            self.assertEqual(cal["risk_peak_lower_bound_bytes"], 500)

    def test_jsonl_and_markdown_interruption_does_not_change_a_completed_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = dict(model=MODEL, engine="mlx", engine_version="v1", weights_id="a",
                       prefill_block=2048, mtp=False, ctx=4096, batch=1,
                       measured_overhead_bytes=100)
            (root / "runs.jsonl").write_text(json.dumps(run) + "\n" + json.dumps(
                dict(run, measured_overhead_bytes=900, status="aborted_warn", peak=1200)), "utf-8")
            (root / "run.md").write_text(
                f"engine_overhead [MEASURED]: 5 GiB; model={MODEL}; ctx=4096; batch=1; "
                "outcome=CRITICAL", "utf-8")
            cal = le.calibrate_engine_overhead(root, model=MODEL, context_tokens=4096, batch=1)
            self.assertEqual((cal["bytes"], cal["sample_count"]), (100, 1))
            self.assertEqual(cal["provenance"], le.MEASURED)
            self.assertEqual(cal["risk_peak_lower_bound_bytes"], 1200)
            self.assertEqual(cal["interrupted_count"], 2)

    def test_markdown_template_line_names_model_engine_context_and_batch(self):
        line = ("- Накладные расходы движка [Измерено]: 3 GiB; модель=qwen3.5:9b; движок=mlx; "
                "ctx=4096; batch=1; engine_version=Ollama 0.40.23; weights_id=sha256:9b; "
                "prefill_block=2048; mtp=true\n")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "9b.md").write_text(line, "utf-8")
            for model, context, engine, expected in (
                ("qwen3.5:9b", 4096, "mlx", (3 * le.GIB, True)),
                ("qwen3.5:9b", 8192, "mlx", (3 * le.GIB, False)),
                ("qwen3.5:9b", 4096, "llama.cpp", (None, False)),
                (MODEL, 4096, None, (None, False)),
            ):
                with self.subTest(model=model, context=context, engine=engine):
                    cal = le.calibrate_engine_overhead(
                        Path(tmp), model=model, engine=engine, context_tokens=context, batch=1
                    )
                    self.assertEqual((cal["bytes"], cal["calibrated"]), expected)
            # Without profile fields the same line is legacy and stays uncalibrated.
            (Path(tmp) / "9b.md").write_text(
                "- Накладные расходы движка [Измерено]: 3 GiB; модель=qwen3.5:9b; движок=mlx; "
                "ctx=4096; batch=1\n",
                "utf-8",
            )
            legacy_cal = le.calibrate_engine_overhead(
                Path(tmp), model="qwen3.5:9b", engine="mlx", context_tokens=4096, batch=1
            )
            self.assertEqual((legacy_cal["bytes"], legacy_cal["calibrated"]), (3 * le.GIB, False))
            self.assertTrue(legacy_cal["legacy"])

    def test_protocol_template_is_not_a_measurement_itself(self):
        text = (LLM_RUNS_DIR / "protocol.md").read_text(encoding="utf-8")
        self.assertEqual(le._run_entries_markdown(text), [])
        template = next(x for x in text.splitlines() if "[Измерено]: <число>" in x)
        values = iter(("3", "GiB", "qwen3.5:9b", "mlx", "8192", "2", "Ollama 1.2",
                       "weights-a", "512", "false"))
        filled = re.sub(r"<[^>]*>", lambda _: next(values), template)
        self.assertEqual(le._run_entries_markdown(filled), [{
            "measured_overhead_bytes": 3 * le.GIB, "model": "qwen3.5:9b", "engine": "mlx",
            "context_tokens": 8192, "batch": 2, "engine_version": "Ollama 1.2",
            "weights_id": "weights-a", "prefill_block": 512, "mtp": False,
        }])
        # The JSON form is a template too: empty values are not a measurement.
        form = next(x for x in text.splitlines() if x.startswith('{"runs"'))
        entry = le._run_entries_json(form)[0]
        self.assertIsNone(le._sample(entry, model=None, engine=None))
        entry |= {"model": MODEL, "context_tokens": 8192, "batch": 1}
        entry["engine_overhead"]["bytes"] = 5
        sample = le._sample(entry, model=MODEL, engine=None)
        self.assertEqual((sample.num_bytes, sample.context, sample.batch), (5, 8192, 1))

    def test_parses_measured_json_jsonl_and_markdown_runs(self):
        profile = dict(engine="ollama", engine_version="v1", weights_id="w1", prefill_block=2048,
                       mtp=False)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Model config must be ignored
            (root / "config.json").write_text(json.dumps(qwen_like_config()), encoding="utf-8")
            # Advisory / unmeasured run must be ignored
            (root / "protocol.md").write_text(
                "- Накладные расходы движка [UNKNOWN]: не измерены\n", encoding="utf-8"
            )
            # Measured JSON (peak - weights_plus_kv = 600 MiB)
            (root / "run1.json").write_text(
                json.dumps(
                    {
                        **profile,
                        "model": MODEL,
                        "peak_footprint_bytes": 4_600_000_000,
                        "weights_plus_kv_bytes": 4_000_000_000,
                    }
                ),
                encoding="utf-8",
            )
            # Measured JSONL (direct 800 MB + another model ignored when filtered)
            (root / "runs.jsonl").write_text(
                json.dumps(
                    {**profile, "model": MODEL, "measured_overhead_bytes": 800_000_000}
                )
                + "\n"
                + json.dumps(
                    {
                        **profile,
                        "model": "other:7b",
                        "measured_overhead_bytes": 5_000_000_000,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            # Measured Markdown line (700 MB)
            (root / "report.md").write_text(
                "- Накладные расходы движка [Измерено]: 700 MB; engine=ollama; "
                "engine_version=v1; weights_id=w1; prefill_block=2048; mtp=false\n",
                encoding="utf-8",
            )
            cal = le.calibrate_engine_overhead(root, model=MODEL, engine="ollama")

        self.assertTrue(cal["calibrated"])
        self.assertEqual(cal["sample_count"], 3)
        self.assertEqual(cal["min_bytes"], 600_000_000)
        self.assertEqual(cal["median_bytes"], 700_000_000)
        self.assertEqual(cal["max_bytes"], 800_000_000)
        self.assertEqual(cal["bytes"], 800_000_000)
        self.assertEqual(cal["provenance"], le.COMPUTED)


    def test_runs_without_a_model_name_are_marked_as_not_calibrated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "report.md").write_text(
                "- Накладные расходы движка [Измерено]: 700 MB\n", encoding="utf-8"
            )
            (root / "other.json").write_text(
                json.dumps({"model": "other:7b", "measured_overhead_bytes": 5_000_000_000}),
                encoding="utf-8",
            )
            cal = le.calibrate_engine_overhead(root, model=MODEL)
            matrix = le.build_quant_context_matrix(
                model_ref=MODEL, config=qwen_like_config(), params=4_000_000_000, runs_dir=root
            )
        self.assertFalse(cal["calibrated"])
        self.assertEqual((cal["bytes"], cal["provenance"]), (700_000_000, le.APPROXIMATE))
        self.assertEqual((cal["sample_count"], cal["unattributed_count"]), (1, 1))
        self.assertIn("не откалиброваны", cal["note"])
        cell = matrix["rows"][0]["cells"][0]  # bf16: exact weights, foreign overhead
        self.assertEqual(cell["total_with_overhead"]["provenance"], le.APPROXIMATE)
        self.assertIn(cal["note"], cell["fit"]["caveats"])
        self.assertIn("[Не откалибровано, n=1]", le.render_quant_context_matrix(matrix))

    def test_a_named_run_calibrates_only_its_own_model_and_engine(self):
        run = {
            "model": MODEL,
            "engine": "ollama",
            "engine_version": "v1",
            "weights_id": "w1",
            "prefill_block": 2048,
            "mtp": False,
            "measured_overhead_bytes": 300_000_000,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "run.json").write_text(json.dumps(run), encoding="utf-8")
            own = le.calibrate_engine_overhead(root, model=MODEL, engine="ollama")
            other_model = le.calibrate_engine_overhead(root, model="other:7b")
            other_engine = le.calibrate_engine_overhead(root, model=MODEL, engine="mlx")
            no_model = le.calibrate_engine_overhead(root)
            (root / "report.md").write_text(
                "engine_overhead [MEASURED]: 900 MB; engine=ollama; engine_version=v1; "
                "weights_id=w1; prefill_block=2048; mtp=false\n",
                "utf-8",
            )
            mixed = le.calibrate_engine_overhead(root, model=MODEL)
        self.assertEqual((own["calibrated"], own["provenance"]), (True, le.MEASURED))
        self.assertIsNone(own["note"])
        self.assertIsNone(other_model["bytes"])
        self.assertIsNone(other_engine["bytes"])
        self.assertFalse(no_model["calibrated"])
        # The larger, unnamed value is kept as the safe side, but not as a computed fact.
        self.assertEqual((mixed["bytes"], mixed["provenance"]), (900_000_000, le.APPROXIMATE))
        self.assertIn("1 из 2", mixed["note"])

    def test_evidence_class_rules_for_measured_interrupted_and_advisory_entries(self):
        full = {
            "model": MODEL,
            "engine": "mlx",
            "engine_version": "Ollama 0.40.23",
            "weights_id": "sha256:abc",
            "prefill_block": 2048,
            "mtp": False,
            "ctx": 4096,
            "batch": 1,
            "measured_overhead_bytes": 500_000_000,
        }
        self.assertEqual(le.classify_run_entry(full), le.EVIDENCE_MEASURED)
        for advisory_entry in (
            {**full, "advisory": True},
            {**full, "measured": False},
            {**full, "evidence_class": "advisory"},
            {**full, "weights_id": None},
            {**full, "mtp": "unknown"},
            {"model": MODEL, "engine": "mlx"},
        ):
            self.assertEqual(le.classify_run_entry(advisory_entry), le.EVIDENCE_ADVISORY)
        for interrupted_entry in (
            {**full, "status": "aborted_warn", "peak": 700},
            {**full, "outcome": "CRITICAL", "peak": 800},
            {**full, "swap_growth": True, "peak": 900},
            {**full, "status": "swap_growth", "peak": 950},
            {**full, "evidence_class": "interrupted", "peak": 990},
            {
                **full,
                "done": True,
                "pressure": 1,
                "before": [10_000, 0, "0.00M", 1],
                "after": [5_000, 12, "12.75M", 1],
                "peak": 1_000,
            },
        ):
            with self.subTest(entry=interrupted_entry):
                self.assertEqual(le.classify_run_entry(interrupted_entry), le.EVIDENCE_INTERRUPTED)
                with tempfile.TemporaryDirectory() as tmp:
                    (Path(tmp) / "run.json").write_text(json.dumps(interrupted_entry), "utf-8")
                    cal = le.calibrate_engine_overhead(
                        Path(tmp), model=MODEL, context_tokens=4096, batch=1
                    )
                self.assertEqual(cal["evidence_class"], le.EVIDENCE_INTERRUPTED)
                self.assertFalse(cal["calibrated"])
                self.assertIsNone(cal["bytes"])
                self.assertEqual(cal["risk_peak_lower_bound_bytes"], interrupted_entry["peak"])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "adv.json").write_text(
                json.dumps({"evidence_class": "advisory", "runs": [full]}), "utf-8"
            )
            cal = le.calibrate_engine_overhead(Path(tmp), model=MODEL, context_tokens=4096, batch=1)
        self.assertEqual(cal["evidence_class"], le.EVIDENCE_ADVISORY)
        self.assertFalse(cal["calibrated"])
        self.assertIsNone(cal["bytes"])


class QuantContextMatrix(unittest.TestCase):
    def test_iogpu_wired_limit_parsing_and_allowlisted_runner(self):
        zero = le.parse_iogpu_wired_limit("iogpu.wired_limit_mb: 0\n")
        self.assertEqual(zero["provenance"], le.UNKNOWN)
        self.assertIsNone(zero["bytes"])
        self.assertTrue(zero["is_default"])
        self.assertIn("default = recommendedMaxWorkingSetSize", zero["reason"])

        zero_n = le.parse_iogpu_wired_limit("0\n")
        self.assertEqual(zero_n["provenance"], le.UNKNOWN)
        self.assertIn("default = recommendedMaxWorkingSetSize", zero_n["reason"])

        absent = le.parse_iogpu_wired_limit(None)
        self.assertEqual(absent["provenance"], le.UNKNOWN)
        self.assertIn("default = recommendedMaxWorkingSetSize", absent["reason"])

        explicit = le.parse_iogpu_wired_limit("iogpu.wired_limit_mb: 12288\n")
        self.assertEqual(explicit["provenance"], le.MEASURED)
        self.assertEqual(explicit["raw_mb"], 12288)
        self.assertEqual(explicit["bytes"], 12288 * le.MIB)

        # Verify live read helper passes mmo's closed allowlist via RecordingRunner
        state = SystemState()
        state.sysctl["iogpu.wired_limit_mb"] = "10240"
        runner = RecordingRunner(state.handle)
        mem_state = le.read_current_memory_state(runner)
        self.assertEqual(mem_state["gpu_wired_limit"]["bytes"], 10240 * le.MIB)
        self.assertFalse(mem_state["snapshot"]["inconsistent_snapshot"])
        self.assertEqual(runner.forbidden_calls(), [])

    def test_matrix_dimensions_math_and_all_four_fit_statuses(self):
        # Synthetic 16 GiB Mac: free=200000, file_backed=300000 -> (free+file)*16KiB = 8.192 GB
        # (7.63 GiB). Set iogpu.wired_limit_mb = 6144 MiB (6.00 GiB = 6.442 GB).
        snap = make_point(counters=balanced_counters(free=200000, file_backed=300000))
        gpu_6g = le.parse_iogpu_wired_limit("iogpu.wired_limit_mb: 6144")
        cfg = qwen_like_config()

        matrix = le.build_quant_context_matrix(
            model_ref=MODEL,
            config=cfg,
            params=8_000_000_000,
            memory_snapshot=snap,
            gpu_wired_limit=gpu_6g,
            runs_dir=NO_RUNS_DIR,
        )
        self.assertTrue(matrix["advisory"])
        self.assertFalse(matrix["affects_admission"])
        self.assertEqual(
            [r["quant"] for r in matrix["rows"]], ["bf16", "8bit", "6bit", "4bit", "3bit"]
        )
        self.assertEqual([c["label"] for c in matrix["contexts"]], ["8K", "32K", "128K"])

        by_quant = {r["quant"]: {c["context_label"]: c for c in r["cells"]} for r in matrix["rows"]}
        # bf16 (16 GB) > 6 GiB -> не влезает
        self.assertEqual(by_quant["bf16"]["8K"]["fit"]["status"], le.FIT_NO)
        self.assertEqual(by_quant["bf16"]["8K"]["fit"]["gpu_limit_check"], le.FIT_NO)
        # 4bit weights = 4.0 GB; 8K KV = 268_435_456 (~0.27 GB) <= 85% of 6.442 GB -> влезает
        self.assertEqual(
            by_quant["4bit"]["8K"]["weights_plus_kv"]["bytes"], 4_000_000_000 + 268_435_456
        )
        self.assertEqual(by_quant["4bit"]["8K"]["fit"]["status"], le.FIT_OK)
        # 6bit weights = 6.0 GB; 8K KV = 0.27 GB -> 6.27 GB in 85%..100% of 6.442 GB -> на грани
        self.assertEqual(by_quant["6bit"]["8K"]["fit"]["status"], le.FIT_BORDERLINE)
        # 4bit @ 128K: 4.0 GB + 4.29 GB = 8.29 GB > 6.442 GB -> не влезает
        self.assertEqual(by_quant["4bit"]["128K"]["fit"]["status"], le.FIT_NO)

        rendered = le.render_quant_context_matrix(matrix)
        self.assertIn("| bf16 (2) |", rendered)
        self.assertIn("влезает", rendered)
        self.assertIn("на грани", rendered)
        self.assertIn("не влезает", rendered)
        self.assertIn("6144 MiB", rendered)
        self.assertIn("[UNKNOWN]", rendered)  # engine overhead uncalibrated

    def test_matrix_unknown_when_snapshot_missing_or_inconsistent_and_default_iogpu(self):
        cfg = qwen_like_config()
        gpu_default = le.parse_iogpu_wired_limit("iogpu.wired_limit_mb: 0")

        # 1. Missing snapshot + default iogpu -> all cells UNKNOWN
        m_no_snap = le.build_quant_context_matrix(
            model_ref=MODEL,
            config=cfg,
            params=4_000_000_000,
            memory_snapshot=None,
            gpu_wired_limit=gpu_default,
            runs_dir=NO_RUNS_DIR,
        )
        for row in m_no_snap["rows"]:
            for cell in row["cells"]:
                self.assertEqual(cell["fit"]["status"], le.FIT_UNKNOWN)

        # 2. Inconsistent snapshot + default iogpu -> all cells UNKNOWN
        bad_snap = make_point()
        bad_snap["inconsistent_snapshot"] = True
        m_bad_snap = le.build_quant_context_matrix(
            model_ref=MODEL,
            config=cfg,
            params=4_000_000_000,
            memory_snapshot=bad_snap,
            gpu_wired_limit=gpu_default,
            runs_dir=NO_RUNS_DIR,
        )
        self.assertEqual(m_bad_snap["rows"][3]["cells"][0]["fit"]["status"], le.FIT_UNKNOWN)

        # 3. Valid snapshot + default iogpu (0): gpu_limit_check stays UNKNOWN with explicit caveat
        valid_snap = make_point(counters=balanced_counters(free=200000, file_backed=300000))
        m_default_gpu = le.build_quant_context_matrix(
            model_ref=MODEL,
            config=cfg,
            params=4_000_000_000,
            memory_snapshot=valid_snap,
            gpu_wired_limit=gpu_default,
            runs_dir=NO_RUNS_DIR,
        )
        cell_4bit_8k = m_default_gpu["rows"][3]["cells"][0]
        # Without a GPU limit the status is at most "на грани", never "влезает".
        self.assertEqual(cell_4bit_8k["fit"]["status"], le.FIT_BORDERLINE)
        self.assertEqual(cell_4bit_8k["fit"]["gpu_limit_check"], le.FIT_UNKNOWN)
        caveats = cell_4bit_8k["fit"]["caveats"]
        self.assertTrue(any("default = recommendedMaxWorkingSetSize" in c for c in caveats))
        rendered = le.render_quant_context_matrix(m_default_gpu)
        self.assertIn("default = recommendedMaxWorkingSetSize", rendered)

    def test_warn_pressure_downgrades_fit_to_borderline(self):
        warn_snap = make_point(counters=balanced_counters(free=200000, file_backed=300000), level=2)
        gpu_12g = le.parse_iogpu_wired_limit("iogpu.wired_limit_mb: 12288")
        matrix = le.build_quant_context_matrix(
            model_ref=MODEL,
            config=qwen_like_config(),
            params=2_000_000_000,
            memory_snapshot=warn_snap,
            gpu_wired_limit=gpu_12g,
            runs_dir=NO_RUNS_DIR,
        )
        # 4bit @ 8K is ~1.27 GB (well under 8.19 GB), but WARN pressure -> на грани
        self.assertEqual(matrix["rows"][3]["cells"][0]["fit"]["status"], le.FIT_BORDERLINE)


class Total(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.models = Path(self._tmp.name)
        write_manifest(self.models, [{"mediaType": TENSOR, "size": 3_000_000_000}])

    def tearDown(self):
        self._tmp.cleanup()

    def test_total_is_weights_plus_kv_and_overhead_unknown(self):
        est = le.estimate_model_memory(
            MODEL,
            models_dir=self.models,
            config=qwen_like_config(),
            context_tokens=4096,
            batch=1,
            kv_bits=16,
            runs_dir=NO_RUNS_DIR,
        )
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
            est = le.estimate_model_memory(
                MODEL,
                models_dir=models,
                config=qwen_like_config(),
                context_tokens=4096,
                batch=1,
                kv_bits=16,
                runs_dir=NO_RUNS_DIR,
            )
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

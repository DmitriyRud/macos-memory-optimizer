"""GGUF headers and num_ctx of a local Ollama model: KV cache without config.json."""

from __future__ import annotations

import json
from typing import Any
from unittest import mock

from helpers import run_cli
from llm_helpers import (
    DISK_4B,
    QWEN_4B,
    QWEN_4B_CONFIG,
    config_4b,
    gguf_bytes,
    write_store,
)
from mmo import gguf
from mmo import llm_estimate as le
from test_estimate_cli import GPU, EstimateCase, roomy

LLAMA = "llama3.2:3b"
DISK = 2_019_377_376
KEYS: dict[str, Any] = {
    "general.architecture": "llama",
    "general.name": "Llama 3.2",
    "llama.block_count": 28,
    "llama.context_length": 131072,
    "llama.embedding_length": 3072,
    "llama.attention.head_count": 24,
    "llama.attention.head_count_kv": 8,
    "llama.attention.key_length": 128,
    "llama.attention.value_length": 128,
}
TOKENS = {"tokenizer.ggml.model": "gpt2", "tokenizer.ggml.tokens": ["слово"] * 10_000}
KV_4096 = 28 * 8 * 256 * 4096 * 2  # layers x kv heads x (key + value) x tokens x 16 bits


def without(*names: str, **changes: Any) -> dict[str, Any]:
    keys = {k: v for k, v in KEYS.items() if k.removeprefix("llama.") not in names}
    return keys | {f"llama.{k.replace('__', '.')}": v for k, v in changes.items()}


class Header(EstimateCase):
    def geometry(self, data: bytes) -> tuple[dict[str, Any] | None, str | None]:
        path = self.root / "model.gguf"
        path.write_bytes(data)
        return gguf.read_geometry(path)

    def test_reads_the_attention_keys_and_stops_at_the_tokenizer(self):
        data = gguf_bytes(KEYS | TOKENS)
        self.assertGreater(len(data), gguf.HEAD_BYTES)
        for version in gguf.SUPPORTED_VERSIONS:
            found, reason = self.geometry(gguf_bytes(KEYS | TOKENS, version=version))
            self.assertIsNone(reason)
            assert found is not None
            self.assertEqual((found["layers"], found["context_length"]), (28, 131072))
            self.assertEqual(found["elements_per_token"], 28 * 8 * 256)
            self.assertEqual(found["notes"], [])

    def test_only_the_first_kilobytes_are_read(self):
        path = self.root / "big.gguf"
        with path.open("wb") as fh:
            fh.write(gguf_bytes(KEYS | TOKENS))
            fh.truncate(4 * le.GIB)  # sparse: takes no space on disk
        sizes = []
        real = type(path).open

        def spying(self_path, *args, **kwargs):
            fh = real(self_path, *args, **kwargs)
            read = fh.read
            wrapper = mock.MagicMock(wraps=fh)
            wrapper.__enter__.return_value = wrapper
            wrapper.__exit__.side_effect = lambda *_: fh.close()
            wrapper.read.side_effect = lambda n: sizes.append(n) or read(n)
            return wrapper

        with mock.patch.object(type(path), "open", spying):
            found, _ = gguf.read_geometry(path)
        self.assertIsNotNone(found)
        self.assertEqual(sizes, [gguf.HEAD_BYTES])

    def test_defaults_and_arrays(self):
        per_layer = [8] * 20 + [0] * 8
        for keys, elements, noted in (
            (without("attention.key_length", "attention.value_length"), 28 * 8 * 256, True),
            (without("attention.head_count_kv"), 28 * 24 * 256, True),
            (without(attention__head_count_kv=per_layer), 20 * 8 * 256, False),
            (without(attention__sliding_window=4096), 28 * 8 * 256, True),
            (without(attention__key_length_swa=256), 28 * 8 * 384, True),
        ):
            with self.subTest(keys=sorted(set(keys) ^ set(KEYS))):
                found, reason = self.geometry(gguf_bytes(keys | TOKENS))
                self.assertIsNone(reason)
                assert found is not None
                self.assertEqual(found["elements_per_token"], elements)
                self.assertEqual(bool(found["notes"]), noted)

    def test_unrecognised_headers_name_the_reason(self):
        good = gguf_bytes(KEYS)
        for data, expected in (
            (gguf_bytes(KEYS, magic=b"GGML"), "не в формате GGUF"),
            (gguf_bytes(KEYS, version=1), "версия GGUF 1"),
            (gguf_bytes(KEYS, version=0x03000000), "не поддерживается"),
            (b"", "обрезан"),
            (good[:40], "обрезан"),
            (good[:-90], "обрезан"),  # head_count_kv is cut off: no default in its place
            (gguf_bytes({"general.name": "x"}), "general.architecture"),
            (gguf_bytes(without("block_count")), "llama.block_count"),
            (gguf_bytes(without(block_count=0)), "llama.block_count"),
            (gguf_bytes(without("attention.head_count", "attention.head_count_kv")),
             "head_count_kv"),
            (gguf_bytes(without("embedding_length", "attention.key_length")), "key_length"),
            (gguf_bytes(without(attention__head_count_kv=[8, 8])), "block_count"),
            (gguf_bytes(without(attention__causal=False)), "причинного"),
            (gguf_bytes(without(ssm__state_size=16)), "SSM"),
            (gguf_bytes(without(full_attention_interval=4)), "линейного"),
            (gguf_bytes(without(attention__kv_lora_rank=512)), "MLA"),
            (gguf_bytes({"general.architecture": "llama", "llama.note": "x" * 70_000}
                        | KEYS), "первые 64 КиБ"),
        ):
            with self.subTest(expected=expected):
                found, reason = self.geometry(data)
                self.assertIsNone(found)
                self.assertIn(expected, reason or "")
        bad_type = bytearray(good)
        bad_type[24 + 8 + len("general.architecture")] = 77
        self.assertIn("повреждён", self.geometry(bytes(bad_type))[1] or "")
        self.assertIn("не читается", gguf.read_geometry(self.root / "missing.gguf")[1] or "")


class Estimate(EstimateCase):
    def test_kv_cache_comes_from_the_gguf_header(self):
        write_store(self.root, LLAMA, DISK, gguf=gguf_bytes(KEYS | TOKENS))
        code, env = self.estimate(LLAMA)
        data = env["data"]
        self.assertEqual((code, data["fit"]["status"]), (0, "FITS"))
        self.assertEqual(data["kv_cache"]["value"], KV_4096)
        self.assertEqual(data["kv_cache"]["provenance"], "COMPUTED")
        self.assertIn("заголовок GGUF (llama)", data["kv_cache"]["source"])
        self.assertEqual(data["required"]["value"], DISK + KV_4096)
        _, env = self.estimate(LLAMA, "--context", "8192", "--kv-bits", "8", "--batch", "2")
        self.assertEqual(env["data"]["kv_cache"]["value"], KV_4096 * 2)

    def test_derived_head_size_is_approximate(self):
        keys = without("attention.key_length", "attention.value_length")
        write_store(self.root, LLAMA, DISK, gguf=gguf_bytes(keys | TOKENS))
        _, env = self.estimate(LLAMA)
        self.assertEqual(env["data"]["kv_cache"]["value"], KV_4096)
        self.assertEqual(env["data"]["kv_cache"]["provenance"], "APPROXIMATE")
        self.assertIn("key_length не задан", env["data"]["kv_cache"]["source"])

    def test_unrecognised_header_stays_unknown_with_a_reason(self):
        write_store(self.root, LLAMA, DISK, gguf=gguf_bytes(without(ssm__state_size=16)))
        code, env = self.estimate(LLAMA)
        self.assertEqual((code, env["data"]["fit"]["status"]), (3, "UNKNOWN"))
        self.assertEqual(env["data"]["kv_cache"]["provenance"], "UNKNOWN")
        self.assertIn("SSM", env["data"]["kv_cache"]["reason"])
        self.assertEqual(env["data"]["required_lower_bound"]["value"], DISK)

    def test_a_config_given_by_hand_wins(self):
        write_store(self.root, LLAMA, DISK, gguf=gguf_bytes(KEYS))
        _, env = self.estimate(LLAMA, "--config", str(QWEN_4B_CONFIG))
        self.assertIn("GQA", env["data"]["kv_cache"]["source"])

    def test_smaller_context_is_recommended_for_a_gguf_model(self):
        write_store(self.root, LLAMA, DISK, gguf=gguf_bytes(KEYS))
        _, env = self.estimate(LLAMA, "--context", "131072", "--batch", "2")
        advice = {r["code"]: r for r in env["data"]["recommendations"]}
        self.assertEqual(env["data"]["fit"]["status"], "DOES_NOT_FIT")
        self.assertTrue(advice["REDUCE_CONTEXT"]["applicable"])


class NumCtx(EstimateCase):
    def assumed(self, env: dict[str, Any]) -> str:
        return " ".join(w["message"] for w in env["warnings"] if w["code"] == "inputs_assumed")

    def test_argument_then_ollama_then_assumption(self):
        for params, args, context, source in (
            ({"num_ctx": 8192, "top_k": 20}, (), 8192, "ollama_params"),
            ({"num_ctx": 8192}, ("--context", "2048"), 2048, "argument"),
            ({"top_k": 20}, (), 4096, "assumed"),
            ({"num_ctx": "8192"}, (), 4096, "assumed"),
            ({"num_ctx": True}, (), 4096, "assumed"),
            ({"num_ctx": -1}, (), 4096, "assumed"),
            (None, (), 4096, "assumed"),
        ):
            with self.subTest(params=params, args=args):
                write_store(self.root, LLAMA, DISK, gguf=gguf_bytes(KEYS), params=params)
                _, env = self.estimate(LLAMA, *args)
                inputs = env["data"]["inputs"]
                self.assertEqual((inputs["context_tokens"], inputs["context_source"]),
                                 (context, source))
                self.assertEqual("--context" in self.assumed(env), source == "assumed")
                self.assertEqual(env["data"]["kv_cache"]["value"], KV_4096 * context // 4096)

    def test_text_marks_the_assumption(self):
        for params, expected in ((None, "допущение: контекст не задан"),
                                 ({"num_ctx": 8192}, "контекст 8192, num_ctx из манифеста")):
            write_store(self.root, LLAMA, DISK, gguf=gguf_bytes(KEYS), params=params)
            _, out, _, _ = run_cli(["estimate", LLAMA, "--models-dir", str(self.root)],
                                   roomy(), gpu_limit=GPU)
            self.assertIn(expected, out)

    def test_overhead_is_judged_at_the_context_of_the_model(self):
        write_store(self.root, QWEN_4B, DISK_4B, config_4b(), params={"num_ctx": 32768})
        _, env = self.estimate(QWEN_4B)
        self.assertFalse(env["data"]["engine_overhead_calibrated"])
        _, env = self.estimate(QWEN_4B, "--context", "4096")
        self.assertTrue(env["data"]["engine_overhead_calibrated"])

    def test_context_above_the_limit_of_the_model_is_reported(self):
        write_store(self.root, LLAMA, DISK, gguf=gguf_bytes(KEYS))
        write_store(self.root, QWEN_4B, DISK_4B, config_4b())
        qwen_limit = json.loads(QWEN_4B_CONFIG.read_text("utf-8"))["text_config"][
            "max_position_embeddings"]
        for ref, limit in ((LLAMA, 131072), (QWEN_4B, qwen_limit)):
            for context, expected in ((limit, False), (limit + 1, True)):
                with self.subTest(ref=ref, context=context):
                    _, env = self.estimate(ref, "--context", str(context))
                    codes = [w["code"] for w in env["warnings"]]
                    self.assertEqual("context_above_model_limit" in codes, expected)

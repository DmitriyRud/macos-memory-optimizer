"""Synthetic model files with the real totals of qwen3.5:4b and qwen3.5:9b (no payloads)."""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path
from typing import Any

from helpers import ROOT

TENSOR = "application/vnd.ollama.image.tensor"
JSON_LAYER = "application/vnd.ollama.image.json"
QWEN_4B, QWEN_9B = "qwen3.5:4b", "qwen3.5:9b"
QWEN_4B_CONFIG = ROOT / "docs/research/llm-runs/qwen3.5-config/config.json"
# Sum of the tensor layers in the Ollama manifests: the weight files on disk.
DISK_4B, DISK_9B = 3_953_741_896, 7_619_594_552
# Element counts of the 4b blobs: BF16, packed U32 (8 weights per word) and U8 scales.
BF16_4B, U32_4B, SCALE_4B = 974_106_368, 445_644_800, 222_822_400
PARAMS_4B = BF16_4B + 8 * U32_4B
NVFP4 = {"quant_type": "nvfp4", "group_size": "16"}


def config_4b() -> dict[str, Any]:
    return json.loads(QWEN_4B_CONFIG.read_text(encoding="utf-8"))


def config_9b() -> dict[str, Any]:
    """The keys of the 9b config that differ from 4b (SOURCE.md)."""
    config = config_4b()
    config["tie_word_embeddings"] = False
    config["text_config"].update(
        hidden_size=4096, intermediate_size=12288, tie_word_embeddings=False
    )
    config["vision_config"].update(
        depth=27, hidden_size=1152, intermediate_size=4304, out_hidden_size=4096
    )
    return config


def header_4b() -> dict[str, Any]:
    return {
        "__metadata__": NVFP4,
        "model.embed_tokens.weight": {"dtype": "BF16", "shape": [BF16_4B]},
        "model.layers.0.mlp.up_proj.weight": {"dtype": "U32", "shape": [1, U32_4B]},
        "model.layers.0.mlp.up_proj.weight.scale": {"dtype": "U8", "shape": [1, SCALE_4B]},
    }


def safetensors_bytes(header: dict[str, Any]) -> bytes:
    raw = json.dumps(header).encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def write_store(
    models_dir: Path,
    model_ref: str,
    disk_bytes: int,
    config: dict[str, Any] | None = None,
    header: dict[str, Any] | None = None,
) -> Path:
    """Ollama store with one tensor layer; blobs are written only for given content."""

    def layer(content: bytes | None, media: str, size: int, name: str) -> dict[str, Any]:
        digest = hashlib.sha256(content or name.encode()).hexdigest()
        if content is not None:
            blob = models_dir / "blobs" / f"sha256-{digest}"
            blob.parent.mkdir(parents=True, exist_ok=True)
            blob.write_bytes(content)
        return {"mediaType": media, "digest": f"sha256:{digest}", "size": size, "name": name}

    tensor = safetensors_bytes(header) if header else None
    layers = [layer(tensor, TENSOR, disk_bytes, "model.weight")]
    if config is not None:
        raw = json.dumps(config).encode("utf-8")
        layers.append(layer(raw, JSON_LAYER, len(raw), "config.json"))
    name, _, tag = model_ref.partition(":")
    path = models_dir / "manifests" / "registry.ollama.ai" / "library" / name / tag
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schemaVersion": 2, "layers": layers}), encoding="utf-8")
    return models_dir

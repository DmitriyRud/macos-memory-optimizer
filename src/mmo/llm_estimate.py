"""Advisory memory estimate for an LLM run protocol (not used by admission).

Weights: sum of the tensor layers in the local Ollama manifest (on-disk size);
the formula parameters x bits / 8 is used only when the manifest is unusable.
KV cache: full-attention layers only; layer types come from a local config.json.
Engine overhead is always UNKNOWN. Units are explicit: GB = 10**9 bytes,
GiB = 2**30 bytes. A missing input gives "недоступно" with a reason, never a guess.
Reads local files only; no network access. Nothing here feeds ALLOW/DEFER/DENY.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

GB = 10**9
GIB = 2**30
COMPUTED = "COMPUTED"
UNKNOWN = "UNKNOWN"
TENSOR_MEDIA_TYPES = frozenset({"application/vnd.ollama.image.tensor",
                                "application/vnd.ollama.image.model"})
FULL_ATTENTION = "full_attention"
OVERHEAD_REASON = "накладные расходы движка не измерены (буферы графа, рантайм)"


def default_models_dir() -> Path:
    env = os.environ.get("OLLAMA_MODELS")
    return Path(env) if env else Path.home() / ".ollama" / "models"


def read_config_json(path: Path | None) -> dict[str, Any] | None:
    """Local config.json of the model, or None when it is not given or unreadable."""
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _is_pos_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _size(num_bytes: int | None, source: str | None, reason: str | None) -> dict[str, Any]:
    if num_bytes is None:
        return {"bytes": None, "gb": None, "gib": None, "provenance": UNKNOWN,
                "source": None, "reason": reason or "недоступно"}
    return {"bytes": num_bytes, "gb": round(num_bytes / GB, 2),
            "gib": round(num_bytes / GIB, 2), "provenance": COMPUTED,
            "source": source, "reason": None}


def manifest_path(model_ref: str, models_dir: Path) -> Path:
    name, _, tag = model_ref.partition(":")
    parts = name.split("/")
    if len(parts) == 1:
        parts = ["library", *parts]
    return models_dir.joinpath("manifests", "registry.ollama.ai", *parts, tag or "latest")


def weights_from_manifest(manifest: Any) -> tuple[int | None, str | None]:
    layers = manifest.get("layers") if isinstance(manifest, dict) else None
    if not isinstance(layers, list):
        return None, "в манифесте нет списка слоёв"
    sizes = [layer.get("size") for layer in layers
             if isinstance(layer, dict) and layer.get("mediaType") in TENSOR_MEDIA_TYPES]
    if not sizes or not all(_is_pos_int(s) for s in sizes):
        return None, "в манифесте нет слоёв-тензоров с известным размером"
    return sum(sizes), None


def estimate_weights(model_ref: str, models_dir: Path, params: int | None,
                     weight_bits: int | None) -> dict[str, Any]:
    path = manifest_path(model_ref, models_dir)
    reason = "манифест модели не найден локально"
    if path.is_file():
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            reason = "манифест модели не читается"
        else:
            total, reason = weights_from_manifest(manifest)
            if total is not None:
                return _size(total, "локальный манифест Ollama: сумма слоёв-тензоров", None)
    if _is_pos_int(params) and _is_pos_int(weight_bits):
        return _size(math.ceil(params * weight_bits / 8),
                     "параметры × бит ÷ 8 (формула, манифест не использован)", None)
    return _size(None, None, f"{reason}; нет параметров и разрядности для формулы")


def attention_profile(config: Any) -> tuple[dict[str, int] | None, str | None]:
    if not isinstance(config, dict):
        return None, "config.json не задан или не читается"
    cfg = config["text_config"] if isinstance(config.get("text_config"), dict) else config
    layer_types = cfg.get("layer_types")
    if not isinstance(layer_types, list) or not layer_types:
        return None, "в config.json нет списка layer_types (типы слоёв неизвестны)"
    declared = cfg.get("num_hidden_layers")
    if declared is not None and declared != len(layer_types):
        return None, "layer_types не совпадает с num_hidden_layers"
    kv_heads = cfg.get("num_key_value_heads")
    head_dim = cfg.get("head_dim")
    if not (_is_pos_int(kv_heads) and _is_pos_int(head_dim)):
        return None, "в config.json нет num_key_value_heads или head_dim"
    return {"layers": len(layer_types),
            "full_attention_layers": sum(1 for t in layer_types if t == FULL_ATTENTION),
            "kv_heads": kv_heads, "head_dim": head_dim}, None


def estimate_kv_cache(config: Any, context_tokens: int | None, batch: int | None,
                      kv_bits: int | None) -> dict[str, Any]:
    profile, reason = attention_profile(config)
    if profile is None:
        return _size(None, None, reason)
    missing = []
    if not _is_pos_int(context_tokens):
        missing.append("контекст не задан протоколом")
    if not _is_pos_int(batch):
        missing.append("число параллельных запросов (batch) не задано")
    if not _is_pos_int(kv_bits):
        missing.append("разрядность KV-кэша не задана")
    if missing:
        return _size(None, None, "; ".join(missing))
    bits = (profile["full_attention_layers"] * 2 * profile["kv_heads"] * profile["head_dim"]
            * context_tokens * batch * kv_bits)
    return _size(math.ceil(bits / 8),
                 "слои полного внимания × 2 × KV-головы × размер головы × контекст × batch "
                 "× бит ÷ 8 (layer_types из config.json; без масштабов квантования)", None)


def estimate_model_memory(model_ref: str, *, models_dir: Path | None = None,
                          config: Any = None, params: int | None = None,
                          weight_bits: int | None = None, context_tokens: int | None = None,
                          batch: int | None = None, kv_bits: int | None = None
                          ) -> dict[str, Any]:
    weights = estimate_weights(model_ref, models_dir or default_models_dir(),
                               params, weight_bits)
    kv = estimate_kv_cache(config, context_tokens, batch, kv_bits)
    if weights["bytes"] is not None and kv["bytes"] is not None:
        total = _size(weights["bytes"] + kv["bytes"],
                      "веса + KV-кэш (без накладных расходов движка)", None)
    else:
        parts = []
        if weights["bytes"] is None:
            parts.append(f"веса: {weights['reason']}")
        if kv["bytes"] is None:
            parts.append(f"KV-кэш: {kv['reason']}")
        total = _size(None, None, "; ".join(parts))
    return {"advisory": True, "affects_admission": False, "model": model_ref,
            "weights": weights, "kv_cache": kv, "weights_plus_kv": total,
            "engine_overhead": _size(None, None, OVERHEAD_REASON)}


def _fmt(size: dict[str, Any]) -> str:
    if size["bytes"] is None:
        return f"недоступно ({size['reason']})"
    return f"{size['gb']:.2f} GB ({size['gib']:.2f} GiB)"


def render_protocol_block(estimate: dict[str, Any]) -> str:
    lines = [
        "### Оценка памяти модели (справочная)",
        "Не влияет на решение ALLOW/DEFER/DENY и не используется в admission.",
        f"- Модель: {estimate['model']}",
        f"- Веса, размер на диске [Вычислено]: {_fmt(estimate['weights'])}",
        f"- KV-кэш, только слои с полным вниманием [Вычислено]: {_fmt(estimate['kv_cache'])}",
        f"- Веса + KV-кэш [Вычислено]: {_fmt(estimate['weights_plus_kv'])}",
        f"- Накладные расходы движка [UNKNOWN]: {estimate['engine_overhead']['reason']}",
    ]
    return "\n".join(lines)

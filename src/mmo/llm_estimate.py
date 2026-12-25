"""Advisory memory estimate for an LLM run protocol (not used by admission).

Weights:
- Local .safetensors headers (single file, directory, or sharded via
  model.safetensors.index.json), reading only the 8-byte little-endian header
  length and UTF-8 JSON metadata without loading tensor payloads.
- Or sum of tensor layers in the local Ollama manifest (on-disk size).
- Or fallback formula parameters x bits / 8 when neither header nor manifest is
  usable.
Weights from safetensors are split by tensor name prefixes into explicit roles:
text_decoder, vision, host_tables, drafter_mtp, and other (unmatched names go
to other, never into text_decoder). For MoE models, active_params (using
num_experts_per_tok from config.json) is tracked separately from total_params.

KV cache:
- Standard GQA (num_key_value_heads, head_dim).
- MLA (kv_lora_rank + qk_rope_head_dim per layer).
- Sliding window (min(context, sliding_window) for sliding layers in
  layer_types).
- Recurrent / linear-attention layers tracked as O(1) state, not growing KV.
Missing required keys always yield UNKNOWN with an explicit reason.

Quantization x Context matrix:
- Rows: bf16, 8bit, 6bit, 4bit, 3bit (nominal bytes per parameter).
- Columns: 8K, 32K, 128K context tokens.
- Compared against current mmo memory snapshot and Apple Silicon
  iogpu.wired_limit_mb (via allowlisted read-only sysctl; 0 or absent is
  explicitly UNKNOWN as 'default = recommendedMaxWorkingSetSize').

Engine overhead:
- Calibrated only from measured run files under docs/research/llm-runs.
- When no measured runs exist, remains UNKNOWN with an explicit reason; no
  constant is silently substituted.

Units are explicit: GB = 10**9 bytes, GiB = 2**30 bytes, MiB = 2**20 bytes.
Reads local files and read-only allowlisted tools only; no network access.
Nothing here feeds ALLOW/DEFER/DENY.
"""

from __future__ import annotations

import json
import math
import os
import re
import statistics
import struct
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mmo.collect import Collector
from mmo.envelope import metric_value
from mmo.parsers import parse_int, parse_sysctl
from mmo.runner import Runner, SubprocessRunner

GB = 10**9
GIB = 2**30
MIB = 2**20

COMPUTED = "COMPUTED"
MEASURED = "MEASURED"
APPROXIMATE = "APPROXIMATE"
UNKNOWN = "UNKNOWN"

TENSOR_MEDIA_TYPES = frozenset({
    "application/vnd.ollama.image.tensor",
    "application/vnd.ollama.image.model",
})

FULL_ATTENTION = "full_attention"
FULL_ATTENTION_TYPES = frozenset({
    "full_attention",
    "attention",
    "global_attention",
    "standard_attention",
    "mla",
    "gqa",
    "mha",
})
SLIDING_ATTENTION_TYPES = frozenset({
    "sliding_attention",
    "sliding_window",
    "sliding_window_attention",
    "local_attention",
})
RECURRENT_LAYER_TYPES = frozenset({
    "linear_attention",
    "recurrent",
    "mamba",
    "mamba2",
    "ssm",
    "rwkv",
    "gated_delta_net",
    "deltanet",
    "conv",
    "short_conv",
    "hyena",
    "retnet",
    "gla",
})
HYBRID_HINT_KEYS = (
    "full_attention_interval",
    "linear_num_key_heads",
    "linear_num_value_heads",
    "ssm_state_size",
    "mamba_d_state",
    "hybrid_override_pattern",
    "sliding_window_pattern",
    "attn_layer_offset",
    "attn_layer_period",
)

OVERHEAD_REASON = "накладные расходы движка не измерены (буферы графа, рантайм)"
IOGPU_DEFAULT_LABEL = "default = recommendedMaxWorkingSetSize"

# Official safetensors dtypes in bits per element.
SAFETENSORS_DTYPE_BITS: dict[str, int] = {
    "BOOL": 8,
    "U8": 8,
    "I8": 8,
    "F8_E4M3": 8,
    "F8_E5M2": 8,
    "F8_E8M0": 8,
    "U16": 16,
    "I16": 16,
    "F16": 16,
    "BF16": 16,
    "U32": 32,
    "I32": 32,
    "F32": 32,
    "U64": 64,
    "I64": 64,
    "F64": 64,
    "C64": 64,
    "F4": 4,
    "F6_E2M3": 6,
    "F6_E3M2": 6,
}
SAFETENSORS_DTYPE_BYTES: dict[str, int] = {
    k: v // 8 for k, v in SAFETENSORS_DTYPE_BITS.items() if v % 8 == 0
}
# Matches upstream safetensors MAX_HEADER_SIZE (100 MB) to avoid runaway reads.
MAX_SAFETENSORS_HEADER_BYTES = 100 * 1000 * 1000

ROLE_TEXT_DECODER = "text_decoder"
ROLE_VISION = "vision"
ROLE_HOST_TABLES = "host_tables"
ROLE_DRAFTER_MTP = "drafter_mtp"
ROLE_OTHER = "other"
WEIGHT_ROLES = (
    ROLE_TEXT_DECODER,
    ROLE_VISION,
    ROLE_HOST_TABLES,
    ROLE_DRAFTER_MTP,
    ROLE_OTHER,
)

# Role classification prefixes (checked in strict priority order:
# drafter_mtp -> vision -> host_tables -> text_decoder -> other).
DRAFTER_MTP_PREFIXES = (
    "mtp",
    "model.mtp",
    "language_model.mtp",
    "language_model.model.mtp",
    "model.language_model.mtp",
    "drafter",
    "model.drafter",
    "draft_model",
    "model.draft_model",
    "draft",
    "eagle",
    "model.eagle",
    "medusa",
    "medusa_head",
    "model.medusa_head",
)
VISION_PREFIXES = (
    "vision_tower",
    "model.vision_tower",
    "vision_model",
    "model.vision_model",
    "vision_encoder",
    "model.vision_encoder",
    "visual",
    "model.visual",
    "multi_modal_projector",
    "model.multi_modal_projector",
    "mm_projector",
    "model.mm_projector",
    "vision_projector",
    "model.vision_projector",
    "vision_proj",
    "model.vision_proj",
    "visual_projector",
    "model.visual_projector",
    "image_encoder",
    "model.image_encoder",
    "image_newline",
    "model.image_newline",
)
HOST_TABLE_PREFIXES = (
    "embed_tokens",
    "model.embed_tokens",
    "language_model.embed_tokens",
    "language_model.model.embed_tokens",
    "model.language_model.embed_tokens",
    "lm_head",
    "model.lm_head",
    "language_model.lm_head",
    "transformer.wte",
    "transformer.wpe",
    "gpt_neox.embed_in",
    "embed_out",
    "embeddings",
    "model.embeddings",
    "embed_tokens_per_layer",
    "model.embed_tokens_per_layer",
    "language_model.embed_tokens_per_layer",
    "language_model.model.embed_tokens_per_layer",
    "model.language_model.embed_tokens_per_layer",
    "per_layer_embeddings",
    "model.per_layer_embeddings",
    "language_model.per_layer_embeddings",
    "language_model.model.per_layer_embeddings",
    "model.language_model.per_layer_embeddings",
    "per_layer_model_projection",
    "model.per_layer_model_projection",
    "per_layer_projection_norm",
    "model.per_layer_projection_norm",
    "ple",
    "model.ple",
)
TEXT_DECODER_PREFIXES = (
    "model.layers",
    "model.norm",
    "model.rotary_emb",
    "language_model.layers",
    "language_model.norm",
    "language_model.rotary_emb",
    "language_model.model.layers",
    "language_model.model.norm",
    "language_model.model.rotary_emb",
    "model.language_model.layers",
    "model.language_model.norm",
    "model.language_model.rotary_emb",
    "decoder.layers",
    "decoder.norm",
    "model.decoder.layers",
    "model.decoder.norm",
    "text_model.layers",
    "text_model.norm",
    "model.text_model.layers",
    "model.text_model.norm",
    "transformer.h",
    "transformer.ln_f",
    "transformer.layers",
    "transformer.norm",
    "gpt_neox.layers",
    "gpt_neox.final_layer_norm",
    "layers",
    "norm",
)
_LAYER_HOST_TABLE_RE = re.compile(
    r"^(?:(?:model|language_model|transformer|decoder|text_model)\.)*"
    r"layers\.\d+\.(?:per_layer_embeddings|embed_tokens_per_layer|embed_tokens)(?:\.|$)"
)
_EXPERT_INDEX_RE = re.compile(r"(?:^|\.)experts\.(\d+)(?:\.|$)")

# Nominal bytes per parameter (bits / 8, without format-specific quant scales).
DEFAULT_QUANT_LEVELS: tuple[dict[str, Any], ...] = (
    {"name": "bf16", "bits": 16, "bytes_per_param": 2.0},
    {"name": "8bit", "bits": 8, "bytes_per_param": 1.0},
    {"name": "6bit", "bits": 6, "bytes_per_param": 0.75},
    {"name": "4bit", "bits": 4, "bytes_per_param": 0.5},
    {"name": "3bit", "bits": 3, "bytes_per_param": 0.375},
)
DEFAULT_CONTEXT_TOKENS: tuple[int, ...] = (8192, 32768, 131072)

FIT_OK = "влезает"
FIT_BORDERLINE = "на грани"
FIT_NO = "не влезает"
FIT_UNKNOWN = "UNKNOWN"
DEFAULT_BORDERLINE_RATIO = 0.85

_MD_MEASURED_OVERHEAD_RE = re.compile(
    r"(?:Накладные расходы движка|engine_overhead)\s*\[(?:Измерено|MEASURED)\]\s*:\s*"
    r"(\d+(?:\.\d+)?)\s*(bytes|B|KB|KiB|MB|MiB|GB|GiB)\b",
    re.IGNORECASE,
)
_UNIT_MULTIPLIERS: dict[str, int] = {
    "bytes": 1,
    "b": 1,
    "kb": 10**3,
    "kib": 1024,
    "mb": 10**6,
    "mib": MIB,
    "gb": GB,
    "gib": GIB,
}
_IGNORED_RUN_FILENAMES = frozenset({"config.json", "source.md"})


def default_models_dir() -> Path:
    env = os.environ.get("OLLAMA_MODELS")
    return Path(env) if env else Path.home() / ".ollama" / "models"


def default_llm_runs_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "docs" / "research" / "llm-runs"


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


def _is_non_neg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _size(
    num_bytes: int | None,
    source: str | None,
    reason: str | None,
    provenance: str = COMPUTED,
) -> dict[str, Any]:
    if num_bytes is None:
        return {
            "bytes": None,
            "gb": None,
            "gib": None,
            "provenance": UNKNOWN,
            "source": None,
            "reason": reason or "недоступно",
        }
    return {
        "bytes": num_bytes,
        "gb": round(num_bytes / GB, 2),
        "gib": round(num_bytes / GIB, 2),
        "provenance": provenance,
        "source": source,
        "reason": None,
    }


def _text_cfg(config: dict[str, Any]) -> dict[str, Any]:
    return config["text_config"] if isinstance(config.get("text_config"), dict) else config


# ------------------------------------------------------------ 1. Safetensors


def read_safetensors_header(path: Path) -> tuple[dict[str, dict[str, Any]] | None, str | None]:
    """Read only the 8-byte length prefix and JSON header of a .safetensors file.

    Does not read weight payloads. Returns (tensors, None) on success or
    (None, reason) on any error, malformed header, or unknown dtype.
    """
    name = path.name
    try:
        with open(path, "rb") as fh:
            raw_len = fh.read(8)
            if len(raw_len) < 8:
                return None, f"файл {name} обрезан: меньше 8 байт длины заголовка safetensors"
            header_len = struct.unpack("<Q", raw_len)[0]
            if header_len == 0:
                return None, f"файл {name}: нулевая длина заголовка safetensors"
            if header_len > MAX_SAFETENSORS_HEADER_BYTES:
                return (
                    None,
                    f"файл {name}: длина заголовка safetensors ({header_len} байт) "
                    f"превышает лимит {MAX_SAFETENSORS_HEADER_BYTES} байт",
                )
            raw_header = fh.read(header_len)
            if len(raw_header) < header_len:
                return (
                    None,
                    f"файл {name}: заголовок safetensors обрезан "
                    f"({len(raw_header)} из {header_len} байт)",
                )
    except (OSError, struct.error):
        return None, f"файл {name} не найден или не читается"

    try:
        header = json.loads(raw_header.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, f"файл {name}: заголовок safetensors не является корректным UTF-8 JSON"
    if not isinstance(header, dict):
        return None, f"файл {name}: заголовок safetensors не является JSON-объектом"

    tensors: dict[str, dict[str, Any]] = {}
    for tensor_name, meta in header.items():
        if tensor_name == "__metadata__":
            continue
        if not isinstance(tensor_name, str) or not isinstance(meta, dict):
            return None, f"файл {name}: некорректная запись тензора {tensor_name!r}"
        dtype_raw = meta.get("dtype")
        if not isinstance(dtype_raw, str) or not dtype_raw.strip():
            return None, f"файл {name}: отсутствует dtype у тензора {tensor_name}"
        dtype = dtype_raw.strip().upper()
        bits = SAFETENSORS_DTYPE_BITS.get(dtype)
        if bits is None:
            return None, f"файл {name}: неизвестный dtype {dtype_raw!r} у тензора {tensor_name}"
        shape = meta.get("shape")
        if not isinstance(shape, list) or not all(_is_non_neg_int(d) for d in shape):
            return None, f"файл {name}: некорректная форма shape у тензора {tensor_name}"
        num_elements = math.prod(shape)
        num_bytes = math.ceil(num_elements * bits / 8)
        tensors[tensor_name] = {
            "dtype": dtype,
            "shape": list(shape),
            "params": num_elements,
            "bytes": num_bytes,
            "shard": name,
        }

    if not tensors:
        return None, f"файл {name}: в заголовке safetensors нет тензоров"
    return tensors, None


def _unknown_safetensors(reason: str) -> dict[str, Any]:
    return {
        "provenance": UNKNOWN,
        "source": None,
        "reason": reason,
        "total": _size(None, None, reason),
        "total_params": None,
        "tensor_count": 0,
        "shards": [],
        "dtypes": {},
        "tensors": {},
    }


def _read_safetensors_index(index_path: Path) -> dict[str, Any]:
    name = index_path.name
    try:
        raw = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _unknown_safetensors(f"индекс {name} не читается или содержит некорректный JSON")
    if not isinstance(raw, dict):
        return _unknown_safetensors(f"индекс {name} не является JSON-объектом")
    weight_map = raw.get("weight_map")
    if not isinstance(weight_map, dict) or not weight_map:
        return _unknown_safetensors(f"в индексе {name} отсутствует непустой weight_map")
    for tensor_name, shard_rel in weight_map.items():
        if not isinstance(tensor_name, str) or not tensor_name:
            return _unknown_safetensors(f"в индексе {name} некорректное имя тензора")
        if not isinstance(shard_rel, str) or not shard_rel:
            return _unknown_safetensors(
                f"в индексе {name} некорректное имя шарда для {tensor_name}"
            )

    base_dir = index_path.parent.resolve()
    shard_names = sorted(set(weight_map.values()))
    shard_headers: dict[str, dict[str, dict[str, Any]]] = {}
    for shard_rel in shard_names:
        rel_path = Path(shard_rel)
        if rel_path.is_absolute():
            return _unknown_safetensors(
                f"в индексе {name} указан абсолютный путь к шарду {rel_path.name}"
            )
        shard_path = (index_path.parent / rel_path).resolve()
        if not shard_path.is_relative_to(base_dir):
            return _unknown_safetensors(
                f"в индексе {name} шард {rel_path.name} выходит за пределы каталога модели"
            )
        parsed, reason = read_safetensors_header(shard_path)
        if parsed is None:
            return _unknown_safetensors(reason or f"не удалось прочитать шард {rel_path.name}")
        shard_headers[shard_rel] = parsed

    tensors: dict[str, dict[str, Any]] = {}
    for tensor_name, shard_rel in weight_map.items():
        info = shard_headers[shard_rel].get(tensor_name)
        if info is None:
            return _unknown_safetensors(
                f"тензор {tensor_name} из {name} не найден в шарде {Path(shard_rel).name}"
            )
        tensors[tensor_name] = dict(info)

    return _summarize_safetensors(
        tensors,
        shards=[Path(s).name for s in shard_names],
        source=f"заголовки safetensors по индексу {name} ({len(shard_names)} шард.)",
    )


def _summarize_safetensors(
    tensors: dict[str, dict[str, Any]],
    *,
    shards: list[str],
    source: str,
) -> dict[str, Any]:
    total_bytes = sum(t["bytes"] for t in tensors.values())
    total_params = sum(t["params"] for t in tensors.values())
    dtypes: dict[str, dict[str, int]] = {}
    for info in tensors.values():
        entry = dtypes.setdefault(info["dtype"], {"tensors": 0, "params": 0, "bytes": 0})
        entry["tensors"] += 1
        entry["params"] += info["params"]
        entry["bytes"] += info["bytes"]
    return {
        "provenance": COMPUTED,
        "source": source,
        "reason": None,
        "total": _size(total_bytes, source, None),
        "total_params": total_params,
        "tensor_count": len(tensors),
        "shards": shards,
        "dtypes": dtypes,
        "tensors": tensors,
    }


def read_safetensors_model(path: Path) -> dict[str, Any]:
    """Read safetensors metadata for a single file, index.json, or model directory."""
    if not path.exists():
        return _unknown_safetensors(f"путь {path.name} не найден")

    if path.is_dir():
        default_index = path / "model.safetensors.index.json"
        if default_index.is_file():
            return _read_safetensors_index(default_index)
        indices = sorted(path.glob("*.safetensors.index.json"))
        if len(indices) == 1:
            return _read_safetensors_index(indices[0])
        if len(indices) > 1:
            return _unknown_safetensors(
                "в каталоге найдено несколько *.safetensors.index.json; укажите конкретный файл"
            )
        single = path / "model.safetensors"
        if single.is_file():
            parsed, reason = read_safetensors_header(single)
            if parsed is None:
                return _unknown_safetensors(reason or f"не удалось прочитать {single.name}")
            return _summarize_safetensors(
                parsed,
                shards=[single.name],
                source=f"заголовок safetensors ({single.name})",
            )
        shards = sorted(path.glob("*.safetensors"))
        if not shards:
            return _unknown_safetensors(
                "в каталоге нет файлов .safetensors и нет model.safetensors.index.json"
            )
        combined: dict[str, dict[str, Any]] = {}
        for shard in shards:
            parsed, reason = read_safetensors_header(shard)
            if parsed is None:
                return _unknown_safetensors(reason or f"не удалось прочитать {shard.name}")
            overlap = set(combined) & set(parsed)
            if overlap:
                dup = sorted(overlap)[0]
                return _unknown_safetensors(
                    f"дублирующийся тензор {dup} в шарде {shard.name} без index.json"
                )
            combined.update(parsed)
        return _summarize_safetensors(
            combined,
            shards=[s.name for s in shards],
            source=f"заголовки safetensors ({len(shards)} шард., без index.json)",
        )

    if path.name.endswith(".safetensors.index.json") or path.suffix.lower() == ".json":
        return _read_safetensors_index(path)

    parsed, reason = read_safetensors_header(path)
    if parsed is None:
        return _unknown_safetensors(reason or f"не удалось прочитать {path.name}")
    return _summarize_safetensors(
        parsed,
        shards=[path.name],
        source=f"заголовок safetensors ({path.name})",
    )


# -------------------------------------------------- 2. Weight roles & MoE


def _matches_prefix(name: str, prefixes: Sequence[str]) -> bool:
    return any(name == p or name.startswith(p + ".") for p in prefixes)


def classify_tensor_role(tensor_name: str) -> str:
    """Classify a tensor into an explicit weight role strictly by name prefixes.

    Unrecognised names always map to ROLE_OTHER, never to ROLE_TEXT_DECODER.
    """
    name = tensor_name.strip()
    if not name:
        return ROLE_OTHER
    if _matches_prefix(name, DRAFTER_MTP_PREFIXES):
        return ROLE_DRAFTER_MTP
    if _matches_prefix(name, VISION_PREFIXES):
        return ROLE_VISION
    if _matches_prefix(name, HOST_TABLE_PREFIXES) or _LAYER_HOST_TABLE_RE.match(name):
        return ROLE_HOST_TABLES
    if _matches_prefix(name, TEXT_DECODER_PREFIXES):
        return ROLE_TEXT_DECODER
    return ROLE_OTHER


def _is_routed_expert_tensor(tensor_name: str) -> bool:
    """True for routed MoE expert tensors (excludes shared_expert/shared_experts/gate)."""
    return "experts" in tensor_name.split(".")


def _extract_moe_config(config: Any) -> dict[str, Any]:
    if not isinstance(config, dict):
        return {"declared": False, "num_experts_per_tok": None, "total_experts": None}
    cfg = _text_cfg(config)
    per_tok = cfg.get("num_experts_per_tok")
    total_experts = None
    for key in ("num_local_experts", "num_experts", "n_routed_experts"):
        val = cfg.get(key)
        if val is not None:
            total_experts = val
            break
    declared = per_tok is not None or total_experts is not None
    return {
        "declared": declared,
        "num_experts_per_tok": per_tok if _is_pos_int(per_tok) else None,
        "total_experts": total_experts if _is_pos_int(total_experts) else None,
        "raw_per_tok": per_tok,
        "raw_total_experts": total_experts,
    }


def classify_weights_by_role(
    safetensors_data: dict[str, Any],
    config: Any = None,
) -> dict[str, Any]:
    """Group parsed safetensors tensors by role and compute MoE active_params."""
    if not isinstance(safetensors_data, dict):
        reason = "данные safetensors не переданы"
        return {"provenance": UNKNOWN, "reason": reason, "roles": {}, "moe": None}
    if safetensors_data.get("provenance") == UNKNOWN:
        reason = safetensors_data.get("reason") or "safetensors недоступны"
        return {"provenance": UNKNOWN, "reason": reason, "roles": {}, "moe": None}
    tensors = safetensors_data.get("tensors")
    if not isinstance(tensors, dict) or not tensors:
        return {
            "provenance": UNKNOWN,
            "reason": "нет списка тензоров для разделения по ролям",
            "roles": {},
            "moe": None,
        }

    role_acc: dict[str, dict[str, Any]] = {
        role: {"params": 0, "bytes": 0, "tensor_count": 0} for role in WEIGHT_ROLES
    }
    other_prefixes: set[str] = set()
    routed_expert_params = 0
    routed_expert_bytes = 0
    non_routed_decoder_params = 0
    non_routed_decoder_bytes = 0
    expert_indices: set[int] = set()

    for tname, info in tensors.items():
        role = classify_tensor_role(tname)
        t_params = int(info["params"])
        t_bytes = int(info["bytes"])
        role_acc[role]["params"] += t_params
        role_acc[role]["bytes"] += t_bytes
        role_acc[role]["tensor_count"] += 1
        if role == ROLE_OTHER:
            other_prefixes.add(tname.split(".", 1)[0])
        elif role == ROLE_TEXT_DECODER:
            if _is_routed_expert_tensor(tname):
                routed_expert_params += t_params
                routed_expert_bytes += t_bytes
                match = _EXPERT_INDEX_RE.search(tname)
                if match:
                    expert_indices.add(int(match.group(1)))
            else:
                non_routed_decoder_params += t_params
                non_routed_decoder_bytes += t_bytes

    total_params = sum(r["params"] for r in role_acc.values())
    total_bytes = sum(r["bytes"] for r in role_acc.values())

    roles_out: dict[str, dict[str, Any]] = {}
    for role in WEIGHT_ROLES:
        acc = role_acc[role]
        entry: dict[str, Any] = {
            "params": acc["params"],
            "tensor_count": acc["tensor_count"],
            "size": _size(acc["bytes"], f"safetensors: роль {role}", None),
            "share_of_bytes": round(acc["bytes"] / total_bytes, 4) if total_bytes else 0.0,
        }
        if role == ROLE_OTHER:
            entry["unmatched_prefixes"] = sorted(other_prefixes)
        roles_out[role] = entry

    moe_cfg = _extract_moe_config(config)
    has_routed_tensors = routed_expert_params > 0
    is_moe = bool(moe_cfg["declared"] or has_routed_tensors)

    if not is_moe:
        moe_out: dict[str, Any] = {
            "is_moe": False,
            "provenance": COMPUTED,
            "reason": None,
            "num_experts_per_tok": None,
            "total_experts": None,
            "total_params": total_params,
            "active_params": total_params,
            "active_decoder_params": role_acc[ROLE_TEXT_DECODER]["params"],
            "routed_expert_params": 0,
            "shared_and_dense_params": non_routed_decoder_params,
            "active_size": _size(total_bytes, "dense-модель: все параметры активны", None),
            "ram_note": "в RAM загружаются все веса модели",
        }
    else:
        per_tok = moe_cfg["num_experts_per_tok"]
        total_experts = moe_cfg["total_experts"]
        inferred_from_names = False
        if total_experts is None and expert_indices:
            expected = set(range(len(expert_indices)))
            if expert_indices == expected:
                total_experts = len(expert_indices)
                inferred_from_names = True

        moe_reason: str | None = None
        if per_tok is None:
            moe_reason = "для MoE в config.json отсутствует корректный num_experts_per_tok"
        elif total_experts is None:
            moe_reason = (
                "для MoE не задано общее число экспертов "
                "(num_local_experts / num_experts / n_routed_experts)"
            )
        elif per_tok > total_experts:
            moe_reason = (
                f"некорректный MoE-конфиг: num_experts_per_tok ({per_tok}) "
                f"> total_experts ({total_experts})"
            )
        elif not has_routed_tensors:
            moe_reason = (
                "в config.json указан MoE, но среди тензоров text_decoder не найдены "
                "тензоры экспертов (*.experts.*)"
            )

        if moe_reason is not None:
            moe_out = {
                "is_moe": True,
                "provenance": UNKNOWN,
                "reason": moe_reason,
                "num_experts_per_tok": per_tok,
                "total_experts": total_experts,
                "total_params": total_params,
                "active_params": None,
                "active_decoder_params": None,
                "routed_expert_params": routed_expert_params,
                "shared_and_dense_params": non_routed_decoder_params,
                "active_size": _size(None, None, moe_reason),
                "ram_note": "в RAM загружаются все веса (total), а не только active_params",
            }
        else:
            assert per_tok is not None and total_experts is not None
            active_routed_params = (
                (routed_expert_params // total_experts) * per_tok
                if routed_expert_params % total_experts == 0
                else round(routed_expert_params * per_tok / total_experts)
            )
            active_routed_bytes = (
                (routed_expert_bytes // total_experts) * per_tok
                if routed_expert_bytes % total_experts == 0
                else round(routed_expert_bytes * per_tok / total_experts)
            )
            active_decoder_params = non_routed_decoder_params + active_routed_params
            active_params = role_acc[ROLE_HOST_TABLES]["params"] + active_decoder_params
            active_bytes = (
                role_acc[ROLE_HOST_TABLES]["bytes"]
                + non_routed_decoder_bytes
                + active_routed_bytes
            )
            src_total = (
                f"индексы .experts.0..{total_experts - 1}"
                if inferred_from_names
                else "config.json"
            )
            moe_out = {
                "is_moe": True,
                "provenance": COMPUTED,
                "reason": None,
                "num_experts_per_tok": per_tok,
                "total_experts": total_experts,
                "total_params": total_params,
                "active_params": active_params,
                "active_decoder_params": active_decoder_params,
                "routed_expert_params": routed_expert_params,
                "shared_and_dense_params": non_routed_decoder_params,
                "active_size": _size(
                    active_bytes,
                    f"MoE active ({per_tok}/{total_experts} routed-экспертов из {src_total} "
                    f"+ shared/dense + host_tables; vision/drafter_mtp/other отдельно)",
                    None,
                ),
                "ram_note": (
                    "в RAM загружаются все веса (total), active_params влияет на вычисления"
                ),
            }

    return {
        "provenance": COMPUTED,
        "reason": None,
        "total_params": total_params,
        "total": _size(total_bytes, safetensors_data.get("source"), None),
        "roles": roles_out,
        "moe": moe_out,
    }


# ----------------------------------------------------------- Ollama / weights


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
    sizes = [
        layer.get("size")
        for layer in layers
        if isinstance(layer, dict) and layer.get("mediaType") in TENSOR_MEDIA_TYPES
    ]
    if not sizes or not all(_is_pos_int(s) for s in sizes):
        return None, "в манифесте нет слоёв-тензоров с известным размером"
    return sum(sizes), None


def estimate_weights(
    model_ref: str,
    models_dir: Path,
    params: int | None,
    weight_bits: int | None,
    *,
    safetensors_path: Path | None = None,
) -> dict[str, Any]:
    if safetensors_path is not None:
        st = read_safetensors_model(safetensors_path)
        if st["provenance"] == COMPUTED:
            return dict(st["total"])
        return _size(None, None, st["reason"])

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
        return _size(
            math.ceil(params * weight_bits / 8),
            "параметры × бит ÷ 8 (формула, манифест не использован)",
            None,
        )
    return _size(None, None, f"{reason}; нет параметров и разрядности для формулы")


# ------------------------------------------------------------- 3. KV cache


def _classify_layer_types(cfg: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    layer_types = cfg.get("layer_types")
    declared = cfg.get("num_hidden_layers")

    if layer_types is not None:
        if not isinstance(layer_types, list) or not layer_types:
            return None, "в config.json некорректный или пустой список layer_types"
        if declared is not None and (not _is_pos_int(declared) or declared != len(layer_types)):
            return None, "layer_types не совпадает с num_hidden_layers"
        full_layers = 0
        sliding_layers = 0
        recurrent_layers = 0
        for raw_type in layer_types:
            if not isinstance(raw_type, str) or not raw_type.strip():
                return None, f"некорректный элемент в layer_types: {raw_type!r}"
            lt = raw_type.strip().lower()
            if lt in FULL_ATTENTION_TYPES:
                full_layers += 1
            elif lt in SLIDING_ATTENTION_TYPES:
                sliding_layers += 1
            elif lt in RECURRENT_LAYER_TYPES:
                recurrent_layers += 1
            else:
                return None, f"неизвестный тип слоя в layer_types: {raw_type!r}"
        sliding_window: int | None = None
        if sliding_layers > 0:
            sw = cfg.get("sliding_window")
            if not _is_pos_int(sw):
                return None, "в config.json нет sliding_window для слоёв со скользящим окном"
            sliding_window = sw
        return {
            "layers": len(layer_types),
            "full_attention_layers": full_layers,
            "sliding_attention_layers": sliding_layers,
            "recurrent_layers": recurrent_layers,
            "sliding_window": sliding_window,
            "from_layer_types": True,
        }, None

    # No layer_types: refuse to guess if hybrid-architecture keys are present.
    present_hints = [k for k in HYBRID_HINT_KEYS if cfg.get(k) not in (None, False, "", [])]
    if present_hints:
        return (
            None,
            "в config.json есть признаки гибридной архитектуры "
            f"({', '.join(present_hints)}), но нет списка layer_types (типы слоёв неизвестны)",
        )
    if not _is_pos_int(declared):
        return None, "в config.json нет num_hidden_layers и нет layer_types"

    if cfg.get("use_sliding_window") is True:
        if cfg.get("max_window_layers") is not None:
            return (
                None,
                "в config.json задан use_sliding_window с max_window_layers, но нет layer_types "
                "(распределение типов слоёв не определено однозначно)",
            )
        sw = cfg.get("sliding_window")
        if not _is_pos_int(sw):
            return None, "в config.json задан use_sliding_window=true, но нет sliding_window"
        return {
            "layers": declared,
            "full_attention_layers": 0,
            "sliding_attention_layers": declared,
            "recurrent_layers": 0,
            "sliding_window": sw,
            "from_layer_types": False,
        }, None

    return {
        "layers": declared,
        "full_attention_layers": declared,
        "sliding_attention_layers": 0,
        "recurrent_layers": 0,
        "sliding_window": None,
        "from_layer_types": False,
    }, None


def attention_profile(config: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Extract attention & layer profile (GQA, MLA, sliding window, recurrent O(1))."""
    if not isinstance(config, dict):
        return None, "config.json не задан или не читается"
    cfg = _text_cfg(config)
    layers_info, reason = _classify_layer_types(cfg)
    if layers_info is None:
        return None, reason

    attention_layers = (
        layers_info["full_attention_layers"] + layers_info["sliding_attention_layers"]
    )
    if attention_layers == 0 and layers_info["recurrent_layers"] > 0:
        return {
            **layers_info,
            "attention_mode": "recurrent_only",
            "kv_heads": None,
            "head_dim": None,
            "kv_lora_rank": None,
            "qk_rope_head_dim": None,
        }, None

    has_mla_key = cfg.get("kv_lora_rank") is not None or cfg.get("qk_rope_head_dim") is not None
    if has_mla_key:
        kv_lora_rank = cfg.get("kv_lora_rank")
        qk_rope_head_dim = cfg.get("qk_rope_head_dim")
        if not (_is_pos_int(kv_lora_rank) and _is_pos_int(qk_rope_head_dim)):
            return None, "в config.json для MLA нужны положительные kv_lora_rank и qk_rope_head_dim"
        return {
            **layers_info,
            "attention_mode": "mla",
            "kv_heads": None,
            "head_dim": None,
            "kv_lora_rank": kv_lora_rank,
            "qk_rope_head_dim": qk_rope_head_dim,
        }, None

    kv_heads = cfg.get("num_key_value_heads")
    head_dim = cfg.get("head_dim")
    if not (_is_pos_int(kv_heads) and _is_pos_int(head_dim)):
        return None, "в config.json нет num_key_value_heads или head_dim"
    return {
        **layers_info,
        "attention_mode": "gqa",
        "kv_heads": kv_heads,
        "head_dim": head_dim,
        "kv_lora_rank": None,
        "qk_rope_head_dim": None,
    }, None


def estimate_kv_cache(
    config: Any,
    context_tokens: int | None,
    batch: int | None,
    kv_bits: int | None,
) -> dict[str, Any]:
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

    assert context_tokens is not None and batch is not None and kv_bits is not None
    mode = profile["attention_mode"]
    full_layers = profile["full_attention_layers"]
    sliding_layers = profile["sliding_attention_layers"]
    recurrent_layers = profile["recurrent_layers"]
    sliding_window = profile["sliding_window"]
    effective_sliding_tokens = (
        min(context_tokens, sliding_window) if sliding_window is not None else None
    )

    if mode == "recurrent_only":
        total_bits = 0
        source = (
            "только рекуррентные/linear-attention слои (O(1) состояние, "
            "растущего по контексту KV-кэша нет)"
        )
    elif mode == "mla":
        per_token_elems = profile["kv_lora_rank"] + profile["qk_rope_head_dim"]
        full_tokens = full_layers * context_tokens
        sliding_tokens = (
            sliding_layers * effective_sliding_tokens
            if effective_sliding_tokens is not None
            else 0
        )
        total_bits = (full_tokens + sliding_tokens) * per_token_elems * batch * kv_bits
        parts = ["MLA: (kv_lora_rank + qk_rope_head_dim) × слои × токены × batch × бит ÷ 8"]
        if sliding_layers:
            parts.append(
                f"sliding_window={sliding_window} "
                f"(эффективно {effective_sliding_tokens} токенов на {sliding_layers} слоях)"
            )
        if recurrent_layers:
            parts.append(f"{recurrent_layers} рекуррентных слоёв учтены как O(1) состояние")
        source = "; ".join(parts) + " (без масштабов квантования)"
    else:
        per_token_elems = 2 * profile["kv_heads"] * profile["head_dim"]
        full_tokens = full_layers * context_tokens
        sliding_tokens = (
            sliding_layers * effective_sliding_tokens
            if effective_sliding_tokens is not None
            else 0
        )
        total_bits = (full_tokens + sliding_tokens) * per_token_elems * batch * kv_bits
        parts = ["GQA: 2 × KV-головы × размер головы × слои × токены × batch × бит ÷ 8"]
        if sliding_layers:
            parts.append(
                f"sliding_window={sliding_window} "
                f"(эффективно {effective_sliding_tokens} токенов на {sliding_layers} слоях)"
            )
        if recurrent_layers:
            parts.append(f"{recurrent_layers} рекуррентных слоёв учтены как O(1) состояние")
        if profile["from_layer_types"]:
            parts.append("layer_types из config.json")
        source = "; ".join(parts) + " (без масштабов квантования)"

    recurrent_state = (
        {
            "scaling": "O(1)",
            "layers": recurrent_layers,
            "bytes": None,
            "provenance": UNKNOWN,
            "reason": (
                "состояние рекуррентных/linear-attention слоёв O(1) по контексту "
                "(не растёт с длиной контекста; точный размер зависит от движка)"
            ),
        }
        if recurrent_layers > 0
        else None
    )

    result = _size(math.ceil(total_bits / 8), source, None)
    result["details"] = {
        "attention_mode": mode,
        "layers": profile["layers"],
        "full_attention_layers": full_layers,
        "sliding_attention_layers": sliding_layers,
        "recurrent_layers": recurrent_layers,
        "sliding_window": sliding_window,
        "effective_sliding_tokens": effective_sliding_tokens,
        "recurrent_state": recurrent_state,
    }
    return result


# -------------------------------------------- 5. Engine overhead calibration


def _extract_overhead_from_run_dict(
    entry: dict[str, Any],
    *,
    model: str | None,
    engine: str | None,
) -> tuple[int, str] | None:
    if entry.get("measured") is False or entry.get("advisory") is True:
        return None
    if model is not None and entry.get("model") not in (None, model):
        return None
    if engine is not None and entry.get("engine") not in (None, engine):
        return None

    # Direct measured overhead object, e.g. {"engine_overhead": {"bytes": ..., "provenance": ...}}
    eo = entry.get("engine_overhead")
    if isinstance(eo, dict):
        prov = str(eo.get("provenance") or "").upper()
        val = eo.get("bytes")
        if prov in (MEASURED, COMPUTED) and _is_non_neg_int(val):
            return val, MEASURED if prov == MEASURED else COMPUTED

    # Direct measured overhead scalar
    for key in ("measured_overhead_bytes", "engine_overhead_bytes"):
        val = entry.get(key)
        prov = str(entry.get("provenance") or MEASURED).upper()
        if prov not in (UNKNOWN, "ASSUMED") and _is_non_neg_int(val):
            return val, MEASURED

    # Derived from measured peak minus weights+kv
    peak = None
    for key in ("peak_footprint_bytes", "measured_peak_bytes", "delta_footprint_bytes"):
        if _is_pos_int(entry.get(key)):
            peak = entry[key]
            break
    if peak is not None:
        base = entry.get("weights_plus_kv_bytes")
        if not _is_pos_int(base):
            w_b = entry.get("weights_bytes")
            kv_b = entry.get("kv_cache_bytes")
            if _is_pos_int(w_b) and _is_non_neg_int(kv_b):
                base = w_b + kv_b
        if _is_pos_int(base) and peak >= base:
            return peak - base, COMPUTED

    return None


def _parse_run_json_file(
    path: Path,
    *,
    model: str | None,
    engine: str | None,
) -> list[tuple[int, str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries: list[dict[str, Any]] = []
    if isinstance(data, dict):
        if isinstance(data.get("runs"), list):
            entries = [e for e in data["runs"] if isinstance(e, dict)]
        elif "architectures" not in data and "text_config" not in data:
            entries = [data]
    elif isinstance(data, list):
        entries = [e for e in data if isinstance(e, dict)]
    out: list[tuple[int, str]] = []
    for entry in entries:
        sample = _extract_overhead_from_run_dict(entry, model=model, engine=engine)
        if sample is not None:
            out.append(sample)
    return out


def _parse_run_jsonl_file(
    path: Path,
    *,
    model: str | None,
    engine: str | None,
) -> list[tuple[int, str]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[tuple[int, str]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            sample = _extract_overhead_from_run_dict(obj, model=model, engine=engine)
            if sample is not None:
                out.append(sample)
    return out


def _parse_run_markdown_file(path: Path) -> list[tuple[int, str]]:
    """Extract only explicitly [Измерено]/[MEASURED] overhead values from Markdown."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[tuple[int, str]] = []
    for line in text.splitlines():
        if "[UNKNOWN]" in line or "не измерены" in line or "недоступно" in line:
            continue
        match = _MD_MEASURED_OVERHEAD_RE.search(line)
        if match:
            amount = float(match.group(1))
            mult = _UNIT_MULTIPLIERS[match.group(2).lower()]
            if math.isfinite(amount) and amount >= 0:
                out.append((round(amount * mult), MEASURED))
    return out


def calibrate_engine_overhead(
    runs_dir: Path | None = None,
    *,
    model: str | None = None,
    engine: str | None = None,
) -> dict[str, Any]:
    """Calibrate engine overhead from measured runs in docs/research/llm-runs.

    Never silently falls back to a constant when no measured runs exist.
    """
    target_dir = runs_dir if runs_dir is not None else default_llm_runs_dir()
    if not target_dir.is_dir():
        reason = (
            f"{OVERHEAD_REASON}; каталог замеров docs/research/llm-runs не найден, "
            "константа не подставляется"
        )
        return {
            **_size(None, None, reason),
            "calibrated": False,
            "sample_count": 0,
            "min_bytes": None,
            "median_bytes": None,
            "max_bytes": None,
            "files_checked": [],
        }

    files_checked: list[str] = []
    samples: list[dict[str, Any]] = []
    for path in sorted(target_dir.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        if path.name.lower() in _IGNORED_RUN_FILENAMES:
            continue
        suffix = path.suffix.lower()
        if suffix not in (".json", ".jsonl", ".md"):
            continue
        rel_name = str(path.relative_to(target_dir))
        files_checked.append(rel_name)
        if suffix == ".json":
            found = _parse_run_json_file(path, model=model, engine=engine)
        elif suffix == ".jsonl":
            found = _parse_run_jsonl_file(path, model=model, engine=engine)
        else:
            found = _parse_run_markdown_file(path)
        for val_bytes, prov in found:
            samples.append({"bytes": val_bytes, "provenance": prov, "file": rel_name})

    if not samples:
        checked_desc = ", ".join(files_checked) if files_checked else "файлов замеров нет"
        reason = (
            f"{OVERHEAD_REASON}; в docs/research/llm-runs нет фактических замеров прогонов "
            f"(проверено: {checked_desc}), константа не подставляется"
        )
        return {
            **_size(None, None, reason),
            "calibrated": False,
            "sample_count": 0,
            "min_bytes": None,
            "median_bytes": None,
            "max_bytes": None,
            "files_checked": files_checked,
        }

    values = [s["bytes"] for s in samples]
    min_b = min(values)
    med_b = round(statistics.median(values))
    max_b = max(values)
    prov = (
        MEASURED
        if len(samples) == 1 and samples[0]["provenance"] == MEASURED
        else COMPUTED
    )
    source = (
        f"калибровка по замерам в docs/research/llm-runs "
        f"(замеров: {len(samples)}, берётся консервативный максимум)"
    )
    return {
        **_size(max_b, source, None, provenance=prov),
        "calibrated": True,
        "sample_count": len(samples),
        "min_bytes": min_b,
        "median_bytes": med_b,
        "max_bytes": max_b,
        "files_checked": files_checked,
    }


# -------------------------------- 4. Memory state, iogpu limit & matrix


def parse_iogpu_wired_limit(text: str | None) -> dict[str, Any]:
    """Parse sysctl output for iogpu.wired_limit_mb (both `name: value` and `-n` form).

    0 or absent means Apple Silicon default (MTLDevice.recommendedMaxWorkingSetSize),
    which is returned explicitly as UNKNOWN rather than guessed.
    """
    if not text or not text.strip():
        reason = (
            f"iogpu.wired_limit_mb недоступен ({IOGPU_DEFAULT_LABEL}; "
            "точное значение не определено)"
        )
        return {
            **_size(None, None, reason),
            "raw_mb": None,
            "is_default": True,
            "default_label": IOGPU_DEFAULT_LABEL,
        }
    parsed_map = parse_sysctl(text)
    raw_val = parsed_map.get("iogpu.wired_limit_mb")
    if raw_val is None:
        stripped = text.strip()
        raw_val = stripped if len(stripped.splitlines()) == 1 else None
    mb = parse_int(raw_val)
    if mb is None or mb < 0:
        reason = f"не удалось разобрать iogpu.wired_limit_mb ({IOGPU_DEFAULT_LABEL})"
        return {
            **_size(None, None, reason),
            "raw_mb": None,
            "is_default": False,
            "default_label": IOGPU_DEFAULT_LABEL,
        }
    if mb == 0:
        reason = (
            f"iogpu.wired_limit_mb = 0 ({IOGPU_DEFAULT_LABEL}; "
            "значение Metal recommendedMaxWorkingSetSize не запрашивается)"
        )
        return {
            **_size(None, None, reason),
            "raw_mb": 0,
            "is_default": True,
            "default_label": IOGPU_DEFAULT_LABEL,
        }
    return {
        **_size(mb * MIB, "sysctl iogpu.wired_limit_mb (MiB)", None, provenance=MEASURED),
        "raw_mb": mb,
        "is_default": False,
        "default_label": None,
    }


def read_iogpu_wired_limit(runner: Runner | None = None) -> dict[str, Any]:
    """Read iogpu.wired_limit_mb through the allowlisted read-only Runner."""
    active_runner = runner or SubprocessRunner()
    res = active_runner.run(["sysctl", "iogpu.wired_limit_mb"])
    if res.returncode != 0:
        return parse_iogpu_wired_limit(None)
    return parse_iogpu_wired_limit(res.stdout)


def read_current_memory_state(runner: Runner | None = None) -> dict[str, Any]:
    """Collect current mmo memory snapshot and iogpu.wired_limit_mb (read-only)."""
    active_runner = runner or SubprocessRunner()
    collector = Collector(active_runner)
    info = collector.build_info()
    snapshot = collector.snapshot(info.build, with_footprint=False)
    gpu_limit = read_iogpu_wired_limit(active_runner)
    return {
        "snapshot": snapshot,
        "gpu_wired_limit": gpu_limit,
        "warnings": list(collector.warnings),
    }


def extract_memory_limits(
    snapshot: dict[str, Any] | None,
    gpu_wired_limit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract reference memory bounds from an mmo snapshot without violating invariants.

    Respects Memory-Metrics.md: never converts percent to bytes, never counts
    inactive wholly as available, and never sums overlapping file_backed and
    purgeable (or speculative + file_backed).
    """
    gpu = gpu_wired_limit or parse_iogpu_wired_limit(None)
    gpu_bytes = gpu.get("bytes") if isinstance(gpu, dict) else None

    if not isinstance(snapshot, dict):
        return {
            "snapshot_valid": False,
            "snapshot_reason": "снимок памяти mmo не передан",
            "usable_bytes": None,
            "wired_bytes": None,
            "non_wired_usable_bytes": None,
            "immediately_free_bytes": None,
            "file_backed_upper_bound_bytes": None,
            "free_plus_file_bytes": None,
            "pressure_state": None,
            "gpu_wired_limit": gpu,
            "gpu_wired_limit_bytes": gpu_bytes,
        }

    if snapshot.get("inconsistent_snapshot") is True:
        return {
            "snapshot_valid": False,
            "snapshot_reason": "снимок памяти mmo помечен как inconsistent_snapshot",
            "usable_bytes": None,
            "wired_bytes": None,
            "non_wired_usable_bytes": None,
            "immediately_free_bytes": None,
            "file_backed_upper_bound_bytes": None,
            "free_plus_file_bytes": None,
            "pressure_state": None,
            "gpu_wired_limit": gpu,
            "gpu_wired_limit_bytes": gpu_bytes,
        }

    levels = snapshot.get("levels")
    if not isinstance(levels, dict):
        return {
            "snapshot_valid": False,
            "snapshot_reason": "в снимке памяти mmo отсутствует структура levels",
            "usable_bytes": None,
            "wired_bytes": None,
            "non_wired_usable_bytes": None,
            "immediately_free_bytes": None,
            "file_backed_upper_bound_bytes": None,
            "free_plus_file_bytes": None,
            "pressure_state": None,
            "gpu_wired_limit": gpu,
            "gpu_wired_limit_bytes": gpu_bytes,
        }

    l0 = levels.get("0") or {}
    l1 = levels.get("1") or {}
    l2 = levels.get("2") or {}
    l3 = levels.get("3") or {}

    usable = metric_value(l0.get("memsize_usable"))
    page_size = metric_value(l0.get("page_size"))
    free_pages = metric_value(l1.get("free"))
    wired_pages = metric_value(l1.get("wired"))
    imm_free = metric_value(l1.get("immediately_free"))
    file_backed_pages = metric_value(l2.get("file_backed"))
    file_backed_ub = metric_value(l2.get("file_backed_upper_bound"))
    pressure_state = metric_value(l3.get("pressure_state"))

    wired_bytes = (
        wired_pages * page_size
        if _is_non_neg_int(wired_pages) and _is_pos_int(page_size)
        else None
    )
    non_wired_usable = (
        max(0, usable - wired_bytes)
        if _is_pos_int(usable) and wired_bytes is not None
        else None
    )
    # free is disjoint from active+inactive+speculative == file_backed+anonymous.
    free_plus_file = (
        (free_pages + file_backed_pages) * page_size
        if _is_non_neg_int(free_pages)
        and _is_non_neg_int(file_backed_pages)
        and _is_pos_int(page_size)
        else None
    )

    missing_parts = []
    if not _is_pos_int(usable):
        missing_parts.append("memsize_usable")
    if wired_bytes is None:
        missing_parts.append("wired")
    if free_plus_file is None:
        missing_parts.append("free/file_backed")
    if pressure_state is None:
        missing_parts.append("pressure_state")

    return {
        "snapshot_valid": not missing_parts,
        "snapshot_reason": (
            f"в снимке памяти mmo недоступны поля: {', '.join(missing_parts)}"
            if missing_parts
            else None
        ),
        "usable_bytes": usable if _is_pos_int(usable) else None,
        "wired_bytes": wired_bytes,
        "non_wired_usable_bytes": non_wired_usable,
        "immediately_free_bytes": imm_free if _is_non_neg_int(imm_free) else None,
        "file_backed_upper_bound_bytes": (
            file_backed_ub if _is_non_neg_int(file_backed_ub) else None
        ),
        "free_plus_file_bytes": free_plus_file,
        "pressure_state": pressure_state if isinstance(pressure_state, str) else None,
        "gpu_wired_limit": gpu,
        "gpu_wired_limit_bytes": gpu_bytes if _is_pos_int(gpu_bytes) else None,
    }


def classify_fit(
    required_bytes: int | None,
    limits: dict[str, Any],
    *,
    overhead_known: bool = False,
    borderline_ratio: float = DEFAULT_BORDERLINE_RATIO,
) -> dict[str, Any]:
    """Classify a memory cell into влезает / на грани / не влезает / UNKNOWN."""
    caveats: list[str] = []
    if not overhead_known:
        caveats.append("накладные расходы движка UNKNOWN и не включены в оценку")

    gpu_limit = limits.get("gpu_wired_limit") or {}
    gpu_bytes = limits.get("gpu_wired_limit_bytes")
    if gpu_bytes is None:
        caveats.append(
            gpu_limit.get("reason")
            or f"iogpu.wired_limit_mb не задан ({IOGPU_DEFAULT_LABEL}, UNKNOWN)"
        )

    if required_bytes is None:
        return {
            "status": FIT_UNKNOWN,
            "memory_check": FIT_UNKNOWN,
            "gpu_limit_check": FIT_UNKNOWN,
            "limiting_factor": None,
            "reason": "требуемый объём памяти (веса + KV-кэш) неизвестен",
            "caveats": caveats,
        }

    # 1. Check GPU wired limit independently
    gpu_check = FIT_UNKNOWN
    gpu_reason: str | None = None
    if gpu_bytes is not None:
        if required_bytes > gpu_bytes:
            gpu_check = FIT_NO
            gpu_reason = "превышает iogpu.wired_limit_mb"
        elif required_bytes > gpu_bytes * borderline_ratio:
            gpu_check = FIT_BORDERLINE
            gpu_reason = f"более {int(borderline_ratio * 100)}% от iogpu.wired_limit_mb"
        else:
            gpu_check = FIT_OK

    # 2. Check current mmo memory snapshot independently
    mem_check = FIT_UNKNOWN
    mem_reason: str | None = None
    usable = limits.get("usable_bytes")
    non_wired = limits.get("non_wired_usable_bytes")
    free_plus_file = limits.get("free_plus_file_bytes")
    imm_free = limits.get("immediately_free_bytes")
    pressure = limits.get("pressure_state")

    if usable is not None and required_bytes > usable:
        mem_check = FIT_NO
        mem_reason = "превышает hw.memsize_usable"
    elif non_wired is not None and required_bytes > non_wired:
        mem_check = FIT_NO
        mem_reason = "превышает hw.memsize_usable − wired"
    elif free_plus_file is not None and required_bytes > free_plus_file:
        mem_check = FIT_NO
        mem_reason = "превышает (free + file_backed) × page_size (вытеснение анонимной памяти)"
    elif limits.get("snapshot_valid"):
        assert free_plus_file is not None and non_wired is not None
        mem_ceiling = min(free_plus_file, non_wired)
        if pressure == "CRITICAL" and (imm_free is None or required_bytes > imm_free):
            mem_check = FIT_NO
            mem_reason = "давление памяти CRITICAL и объём превышает immediately_free"
        elif pressure in ("WARN", "CRITICAL"):
            mem_check = FIT_BORDERLINE
            mem_reason = f"давление памяти {pressure}"
        elif required_bytes > mem_ceiling * borderline_ratio:
            mem_check = FIT_BORDERLINE
            mem_reason = (
                f"более {int(borderline_ratio * 100)}% от доступного ориентира "
                "(free + file_backed)"
            )
        else:
            mem_check = FIT_OK
    else:
        mem_reason = limits.get("snapshot_reason") or "состояние памяти mmo неизвестно"

    # 3. Combine verdicts conservatively
    if gpu_check == FIT_NO or mem_check == FIT_NO:
        reasons = [r for r in (gpu_reason if gpu_check == FIT_NO else None,
                               mem_reason if mem_check == FIT_NO else None) if r]
        factor = (
            "iogpu.wired_limit_mb"
            if gpu_check == FIT_NO and mem_check != FIT_NO
            else "mmo_memory"
            if mem_check == FIT_NO and gpu_check != FIT_NO
            else "iogpu.wired_limit_mb + mmo_memory"
        )
        return {
            "status": FIT_NO,
            "memory_check": mem_check,
            "gpu_limit_check": gpu_check,
            "limiting_factor": factor,
            "reason": "; ".join(reasons),
            "caveats": caveats,
        }

    if mem_check == FIT_UNKNOWN:
        return {
            "status": FIT_UNKNOWN,
            "memory_check": mem_check,
            "gpu_limit_check": gpu_check,
            "limiting_factor": None,
            "reason": mem_reason or "состояние памяти mmo неизвестно",
            "caveats": caveats,
        }

    if gpu_check == FIT_BORDERLINE or mem_check == FIT_BORDERLINE:
        reasons = [r for r in (gpu_reason if gpu_check == FIT_BORDERLINE else None,
                               mem_reason if mem_check == FIT_BORDERLINE else None) if r]
        factor = (
            "iogpu.wired_limit_mb"
            if gpu_check == FIT_BORDERLINE and mem_check != FIT_BORDERLINE
            else "mmo_memory"
            if mem_check == FIT_BORDERLINE and gpu_check != FIT_BORDERLINE
            else "iogpu.wired_limit_mb + mmo_memory"
        )
        return {
            "status": FIT_BORDERLINE,
            "memory_check": mem_check,
            "gpu_limit_check": gpu_check,
            "limiting_factor": factor,
            "reason": "; ".join(reasons),
            "caveats": caveats,
        }

    return {
        "status": FIT_OK,
        "memory_check": mem_check,
        "gpu_limit_check": gpu_check,
        "limiting_factor": None,
        "reason": None,
        "caveats": caveats,
    }


def _context_label(tokens: int) -> str:
    if tokens % 1024 == 0:
        return f"{tokens // 1024}K"
    return str(tokens)


def build_quant_context_matrix(
    *,
    model_ref: str,
    config: Any,
    params: int | None = None,
    safetensors_path: Path | None = None,
    quant_levels: Sequence[dict[str, Any]] = DEFAULT_QUANT_LEVELS,
    contexts: Sequence[int] = DEFAULT_CONTEXT_TOKENS,
    batch: int | None = 1,
    kv_bits: int | None = 16,
    memory_snapshot: dict[str, Any] | None = None,
    gpu_wired_limit: dict[str, Any] | None = None,
    runner: Runner | None = None,
    runs_dir: Path | None = None,
    engine: str | None = None,
    borderline_ratio: float = DEFAULT_BORDERLINE_RATIO,
) -> dict[str, Any]:
    """Build a quantization x context advisory memory matrix."""
    effective_params = params
    params_source = "переданное число параметров" if _is_pos_int(params) else None
    params_reason: str | None = None
    safetensors_info: dict[str, Any] | None = None
    role_summary: dict[str, Any] | None = None

    if safetensors_path is not None:
        safetensors_info = read_safetensors_model(safetensors_path)
        if safetensors_info["provenance"] == COMPUTED:
            effective_params = safetensors_info["total_params"]
            params_source = safetensors_info["source"]
            role_summary = classify_weights_by_role(safetensors_info, config=config)
        elif not _is_pos_int(effective_params):
            params_reason = safetensors_info["reason"]
    elif not _is_pos_int(effective_params):
        params_reason = "число параметров модели не задано"

    if runner is not None:
        if memory_snapshot is None and gpu_wired_limit is None:
            state = read_current_memory_state(runner)
            memory_snapshot = state["snapshot"]
            gpu_wired_limit = state["gpu_wired_limit"]
        elif memory_snapshot is None:
            col = Collector(runner)
            memory_snapshot = col.snapshot(col.build_info().build, with_footprint=False)
        elif gpu_wired_limit is None:
            gpu_wired_limit = read_iogpu_wired_limit(runner)

    limits = extract_memory_limits(memory_snapshot, gpu_wired_limit)
    overhead = calibrate_engine_overhead(runs_dir, model=model_ref, engine=engine)
    overhead_bytes = overhead["bytes"] if overhead["calibrated"] else None

    context_list = list(contexts)
    kv_by_context = {
        ctx: estimate_kv_cache(config, ctx, batch, kv_bits) for ctx in context_list
    }

    rows: list[dict[str, Any]] = []
    for q in quant_levels:
        q_name = str(q["name"])
        bpp = float(q["bytes_per_param"])
        q_bits = q.get("bits")
        if _is_pos_int(effective_params) and math.isfinite(bpp) and bpp > 0:
            assert effective_params is not None
            w_bytes = math.ceil(effective_params * bpp)
            w_size = _size(
                w_bytes,
                f"параметры × {bpp:g} Б/парам ({q_name}, номинально без масштабов квантования)",
                None,
                provenance=APPROXIMATE if q_name != "bf16" else COMPUTED,
            )
        else:
            w_size = _size(None, None, params_reason or "некорректные параметры квантования")

        cells: list[dict[str, Any]] = []
        for ctx in context_list:
            kv = kv_by_context[ctx]
            if w_size["bytes"] is not None and kv["bytes"] is not None:
                base_bytes = w_size["bytes"] + kv["bytes"]
                w_plus_kv = _size(
                    base_bytes,
                    "веса + KV-кэш (без накладных расходов движка)",
                    None,
                    provenance=w_size["provenance"],
                )
            else:
                parts = []
                if w_size["bytes"] is None:
                    parts.append(f"веса: {w_size['reason']}")
                if kv["bytes"] is None:
                    parts.append(f"KV-кэш: {kv['reason']}")
                w_plus_kv = _size(None, None, "; ".join(parts))

            if w_plus_kv["bytes"] is not None and overhead_bytes is not None:
                total_with_overhead = _size(
                    w_plus_kv["bytes"] + overhead_bytes,
                    "веса + KV-кэш + калиброванный оверхед движка",
                    None,
                )
                required = total_with_overhead["bytes"]
            else:
                total_with_overhead = _size(
                    None,
                    None,
                    overhead["reason"] if w_plus_kv["bytes"] is not None else w_plus_kv["reason"],
                )
                required = w_plus_kv["bytes"]

            fit = classify_fit(
                required,
                limits,
                overhead_known=overhead_bytes is not None,
                borderline_ratio=borderline_ratio,
            )
            cells.append({
                "context_tokens": ctx,
                "context_label": _context_label(ctx),
                "weights": w_size,
                "kv_cache": kv,
                "weights_plus_kv": w_plus_kv,
                "total_with_overhead": total_with_overhead,
                "fit": fit,
            })

        rows.append({
            "quant": q_name,
            "bits": q_bits,
            "bytes_per_param": bpp,
            "weights": w_size,
            "cells": cells,
        })

    return {
        "advisory": True,
        "affects_admission": False,
        "model": model_ref,
        "params": effective_params,
        "params_source": params_source,
        "batch": batch,
        "kv_bits": kv_bits,
        "contexts": [{"tokens": c, "label": _context_label(c)} for c in context_list],
        "quant_levels": [dict(q) for q in quant_levels],
        "rows": rows,
        "memory_limits": limits,
        "engine_overhead": overhead,
        "weight_roles": role_summary,
    }


def render_quant_context_matrix(matrix: dict[str, Any]) -> str:
    """Render the quantization x context matrix as a readable Russian Markdown block."""
    ctx_headers = [c["label"] for c in matrix["contexts"]]
    lines = [
        f"### Матрица памяти «квантование × контекст» (справочная): {matrix['model']}",
        "Не влияет на решение ALLOW/DEFER/DENY и не используется в admission.",
    ]
    limits = matrix["memory_limits"]
    gpu = limits["gpu_wired_limit"]
    if limits["snapshot_valid"]:
        usable_gib = limits["usable_bytes"] / GIB
        free_file_gib = limits["free_plus_file_bytes"] / GIB
        imm_gib = (limits["immediately_free_bytes"] or 0) / GIB
        lines.append(
            f"- Память mmo: usable={usable_gib:.2f} GiB, immediately_free={imm_gib:.2f} GiB, "
            f"free+file_backed={free_file_gib:.2f} GiB, pressure={limits['pressure_state']}"
        )
    else:
        lines.append(f"- Память mmo [UNKNOWN]: {limits['snapshot_reason']}")

    if gpu["bytes"] is not None:
        lines.append(
            f"- Лимит GPU wired (iogpu.wired_limit_mb): "
            f"{gpu['raw_mb']} MiB ({gpu['gib']:.2f} GiB)"
        )
    else:
        lines.append(f"- Лимит GPU wired [UNKNOWN]: {gpu['reason']}")

    overhead = matrix["engine_overhead"]
    if overhead["bytes"] is not None:
        lines.append(
            f"- Накладные расходы движка [Измерено, n={overhead['sample_count']}]: "
            f"{_fmt(overhead)}"
        )
    else:
        lines.append(f"- Накладные расходы движка [UNKNOWN]: {overhead['reason']}")

    lines.append("")
    header = "| Квантование (Б/парам) | " + " | ".join(ctx_headers) + " |"
    sep = "|---|" + "|".join("---" for _ in ctx_headers) + "|"
    lines.extend([header, sep])
    for row in matrix["rows"]:
        label = f"{row['quant']} ({row['bytes_per_param']:g})"
        cols = []
        for cell in row["cells"]:
            val_obj = (
                cell["total_with_overhead"]
                if cell["total_with_overhead"]["bytes"] is not None
                else cell["weights_plus_kv"]
            )
            status = cell["fit"]["status"]
            if val_obj["bytes"] is None:
                cols.append(f"недоступно [{status}]")
            else:
                cols.append(f"{val_obj['gb']:.2f} GB ({val_obj['gib']:.2f} GiB) — {status}")
        lines.append(f"| {label} | " + " | ".join(cols) + " |")
    return "\n".join(lines)


# ----------------------------------------------------------- Top-level API


def estimate_model_memory(
    model_ref: str,
    *,
    models_dir: Path | None = None,
    config: Any = None,
    params: int | None = None,
    weight_bits: int | None = None,
    context_tokens: int | None = None,
    batch: int | None = None,
    kv_bits: int | None = None,
    safetensors_path: Path | None = None,
    runs_dir: Path | None = None,
    engine: str | None = None,
) -> dict[str, Any]:
    safetensors_info = (
        read_safetensors_model(safetensors_path) if safetensors_path is not None else None
    )
    weight_roles = (
        classify_weights_by_role(safetensors_info, config=config)
        if safetensors_info is not None
        else None
    )
    if safetensors_info is not None:
        weights = (
            dict(safetensors_info["total"])
            if safetensors_info["provenance"] == COMPUTED
            else _size(None, None, safetensors_info["reason"])
        )
    else:
        weights = estimate_weights(
            model_ref, models_dir or default_models_dir(), params, weight_bits
        )

    kv = estimate_kv_cache(config, context_tokens, batch, kv_bits)
    if weights["bytes"] is not None and kv["bytes"] is not None:
        total = _size(
            weights["bytes"] + kv["bytes"],
            "веса + KV-кэш (без накладных расходов движка)",
            None,
        )
    else:
        parts = []
        if weights["bytes"] is None:
            parts.append(f"веса: {weights['reason']}")
        if kv["bytes"] is None:
            parts.append(f"KV-кэш: {kv['reason']}")
        total = _size(None, None, "; ".join(parts))

    overhead = calibrate_engine_overhead(runs_dir, model=model_ref, engine=engine)
    return {
        "advisory": True,
        "affects_admission": False,
        "model": model_ref,
        "weights": weights,
        "weight_roles": weight_roles,
        "kv_cache": kv,
        "weights_plus_kv": total,
        "engine_overhead": overhead,
    }


def _fmt(size: dict[str, Any]) -> str:
    if size["bytes"] is None:
        return f"недоступно ({size['reason']})"
    return f"{size['gb']:.2f} GB ({size['gib']:.2f} GiB)"


def render_protocol_block(estimate: dict[str, Any]) -> str:
    overhead = estimate["engine_overhead"]
    if overhead["bytes"] is None:
        overhead_line = f"- Накладные расходы движка [UNKNOWN]: {overhead['reason']}"
    else:
        overhead_line = (
            f"- Накладные расходы движка [Измерено, n={overhead.get('sample_count', 1)}]: "
            f"{_fmt(overhead)}"
        )

    kv = estimate["kv_cache"]
    kv_details = kv.get("details") if isinstance(kv, dict) else None
    if isinstance(kv_details, dict) and kv_details.get("attention_mode") == "mla":
        kv_label = "KV-кэш (MLA)"
    elif isinstance(kv_details, dict) and kv_details.get("sliding_attention_layers"):
        kv_label = "KV-кэш (full + sliding window)"
    elif isinstance(kv_details, dict) and kv_details.get("attention_mode") == "recurrent_only":
        kv_label = "KV-кэш (рекуррентные слои O(1))"
    else:
        kv_label = "KV-кэш, только слои с полным вниманием"

    lines = [
        "### Оценка памяти модели (справочная)",
        "Не влияет на решение ALLOW/DEFER/DENY и не используется в admission.",
        f"- Модель: {estimate['model']}",
        f"- Веса, размер на диске [Вычислено]: {_fmt(estimate['weights'])}",
        f"- {kv_label} [Вычислено]: {_fmt(kv)}",
        f"- Веса + KV-кэш [Вычислено]: {_fmt(estimate['weights_plus_kv'])}",
        overhead_line,
    ]
    roles = estimate.get("weight_roles")
    if isinstance(roles, dict) and roles.get("provenance") == COMPUTED:
        role_parts = [
            f"{r}: {_fmt(roles['roles'][r]['size'])}"
            for r in WEIGHT_ROLES
            if roles["roles"][r]["tensor_count"] > 0
        ]
        if role_parts:
            lines.append(f"- Роли весов [Вычислено]: {'; '.join(role_parts)}")
        moe = roles.get("moe")
        if isinstance(moe, dict) and moe.get("is_moe"):
            if moe.get("provenance") == COMPUTED:
                lines.append(
                    f"- MoE параметры [Вычислено]: active={moe['active_params']:,} "
                    f"из total={moe['total_params']:,} "
                    f"({moe['num_experts_per_tok']}/{moe['total_experts']} экспертов)"
                )
            else:
                lines.append(f"- MoE active_params [UNKNOWN]: {moe['reason']}")
    return "\n".join(lines)

"""Where the size of a model comes from: local Ollama store, safetensors or config.json.

Read-only and local: manifests, blob headers and config.json. Tensor payloads
are never loaded and nothing is downloaded.
"""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any

from mmo import gguf
from mmo import llm_estimate as le
from mmo.packed import config_quant

MODEL_REF_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._\-]*(/[A-Za-z0-9][A-Za-z0-9._\-]*){0,2}(:[A-Za-z0-9._\-]+)?$"
)
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
CONFIG_LAYER = "config.json"
GGUF_LAYER = "application/vnd.ollama.image.model"
PARAMS_LAYER = "application/vnd.ollama.image.params"  # PARAMETER lines of the Modelfile
MAX_CONFIG_BYTES = 8 * 1024 * 1024
MAX_CONTEXT = 10**8
# Group scales stored next to quantised weights: at most 8 bits per group of 16 weights.
QUANT_SCALE_BITS = 0.5
FLOAT_BITS = {"bfloat16": 16, "float16": 16, "float32": 32}


def valid_model_ref(ref: str) -> bool:
    """Closed character set, so a reference can never leave the manifests directory."""
    return bool(MODEL_REF_RE.match(ref)) and ".." not in ref


def read_manifest(model_ref: str, models_dir: Path) -> tuple[dict[str, Any] | None, str | None]:
    path = le.manifest_path(model_ref, models_dir)
    if not path.is_file():
        return None, "манифест модели не найден локально"
    data = le.read_config_json(path)
    return (data, None) if data is not None else (None, "манифест модели не читается")


def artifact_id(model_ref: str, models_dir: Path) -> str | None:
    """SHA-256 of the local manifest: the `weights_id` of the calibration runs.

    The manifest lists the digest of every weight file, so another set of weights always has
    another id. None when the model is not in the store.
    """
    try:
        raw = le.manifest_path(model_ref, models_dir).read_bytes()
    except OSError:
        return None
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def absent_weight_files(manifest: dict[str, Any] | None, models_dir: Path) -> int:
    """Number of weight files of the manifest that are missing or have another size."""
    absent = 0
    for layer in _layers(manifest):
        if layer.get("mediaType") not in le.TENSOR_MEDIA_TYPES:
            continue
        path = _blob_path(layer, models_dir)
        try:
            present = path is not None and path.stat().st_size == layer.get("size")
        except OSError:
            present = False
        absent += not present
    return absent


def _blob_path(layer: dict[str, Any], models_dir: Path) -> Path | None:
    digest = layer.get("digest")
    if not isinstance(digest, str) or not _DIGEST_RE.match(digest):
        return None
    return models_dir / "blobs" / digest.replace(":", "-")


def _layers(manifest: dict[str, Any] | None) -> list[dict[str, Any]]:
    layers = manifest.get("layers") if manifest else None
    return [x for x in layers if isinstance(x, dict)] if isinstance(layers, list) else []


def _small_json(layer: dict[str, Any], models_dir: Path) -> dict[str, Any] | None:
    path = _blob_path(layer, models_dir)
    try:
        if path is not None and path.stat().st_size <= MAX_CONFIG_BYTES:
            return le.read_config_json(path)
    except OSError:
        pass
    return None


def ollama_config(manifest: dict[str, Any] | None, models_dir: Path) -> dict[str, Any] | None:
    """config.json stored as a layer of the manifest (safetensors models only)."""
    for layer in _layers(manifest):
        if layer.get("name") == CONFIG_LAYER:
            return _small_json(layer, models_dir)
    return None


def ollama_gguf(manifest: dict[str, Any] | None, models_dir: Path) -> dict[str, Any] | None:
    """{"gguf": geometry} in place of config.json, {"gguf": {"reason": ...}} when the header
    is not recognised, None when the model is not stored as GGUF."""
    for layer in _layers(manifest):
        if layer.get("mediaType") != GGUF_LAYER:
            continue
        path = _blob_path(layer, models_dir)
        found, reason = (gguf.read_geometry(path) if path is not None
                         else (None, "в манифесте некорректный digest файла весов"))
        return {"gguf": found if found is not None else {"reason": reason}}
    return None


def ollama_num_ctx(manifest: dict[str, Any] | None, models_dir: Path) -> int | None:
    """num_ctx from the Modelfile parameters, which Ollama stores as a JSON layer."""
    for layer in _layers(manifest):
        if layer.get("mediaType") == PARAMS_LAYER:
            value = (_small_json(layer, models_dir) or {}).get("num_ctx")
            return value if type(value) is int and 0 < value <= MAX_CONTEXT else None
    return None


def ollama_tensors(
    manifest: dict[str, Any] | None, models_dir: Path, config: Any = None
) -> dict[str, Any]:
    """Headers of all tensor blobs of a manifest, in the read_safetensors_model() format."""
    layers = [x for x in _layers(manifest) if x.get("mediaType") in le.TENSOR_MEDIA_TYPES]
    if not layers:
        return le.unknown_safetensors("в манифесте нет слоёв-тензоров")
    tensors: dict[str, dict[str, Any]] = {}
    disk_bytes = 0
    for layer in layers:
        path = _blob_path(layer, models_dir)
        if path is None:
            return le.unknown_safetensors("в манифесте некорректный digest слоя-тензора")
        parsed, reason = le.read_safetensors_header(path)
        if parsed is None:
            return le.unknown_safetensors(f"блоб Ollama не в формате safetensors: {reason}")
        if set(parsed) & set(tensors):
            return le.unknown_safetensors("повторяющееся имя тензора в блобах Ollama")
        tensors.update(parsed)
        disk_bytes += layer["size"] if isinstance(layer.get("size"), int) else 0
    return le.summarize_safetensors(
        tensors,
        shards=[],
        source=f"заголовки safetensors блобов Ollama ({len(layers)} шт.)",
        disk_bytes=disk_bytes,
        config=config,
    )


# ------------------------------------------------------- config.json only


def _int(cfg: dict[str, Any], key: str) -> int:
    value = cfg.get(key)
    if type(value) is not int or value <= 0:
        raise KeyError(key)
    return value


def _linear_attention_params(cfg: dict[str, Any], hidden: int) -> int:
    """Gated delta net: in_proj_qkv, in_proj_z, out_proj and the short convolution."""
    keys = _int(cfg, "linear_num_key_heads") * _int(cfg, "linear_key_head_dim")
    values = _int(cfg, "linear_num_value_heads") * _int(cfg, "linear_value_head_dim")
    qkv = 2 * keys + values
    return hidden * (qkv + 2 * values) + qkv * _int(cfg, "linear_conv_kernel_dim")


def _full_attention_params(cfg: dict[str, Any], hidden: int) -> int:
    head_dim, _ = le.head_dim_of(cfg)
    if head_dim is None:
        raise KeyError("head_dim")
    heads = _int(cfg, "num_attention_heads") * head_dim
    kv = _int(cfg, "num_key_value_heads") * head_dim
    query = 2 * heads if cfg.get("attn_output_gate") is True else heads
    return hidden * (query + 2 * kv + heads)


def _vision_params(vision: dict[str, Any]) -> int:
    hidden = _int(vision, "hidden_size")
    merged = hidden * _int(vision, "spatial_merge_size") ** 2
    blocks = _int(vision, "depth") * hidden * (4 * hidden + 2 * _int(vision, "intermediate_size"))
    patch = 3 * _int(vision, "patch_size") ** 2 * _int(vision, "temporal_patch_size") * hidden
    positions = _int(vision, "num_position_embeddings") * hidden
    return blocks + merged * (merged + _int(vision, "out_hidden_size")) + patch + positions


def params_from_config(config: Any) -> tuple[dict[str, int] | None, str | None]:
    """Parameters by group from the architecture keys, or (None, reason).

    Covers dense decoders with full, sliding or linear (gated delta net) attention.
    Norms and biases (well under 1%) are left out.
    """
    if not isinstance(config, dict):
        return None, "config.json не задан или не читается"
    cfg = config["text_config"] if isinstance(config.get("text_config"), dict) else config
    if any(
        cfg.get(k)
        for k in (
            "num_experts_per_tok",
            "num_experts",
            "num_local_experts",
            "n_routed_experts",
            "kv_lora_rank",
        )
    ):
        return None, "число параметров MoE/MLA по config.json не вычисляется"
    try:
        hidden = _int(cfg, "hidden_size")
        layer_count = _int(cfg, "num_hidden_layers")
        types = cfg.get("layer_types") or ["full_attention"] * layer_count
        mlp = 3 * hidden * _int(cfg, "intermediate_size")
        full = _full_attention_params(cfg, hidden)
        decoder = 0
        for layer_type in types:
            if layer_type == "linear_attention":
                decoder += mlp + _linear_attention_params(cfg, hidden)
            elif layer_type in le.FULL_ATTENTION_TYPES | le.SLIDING_ATTENTION_TYPES:
                decoder += mlp + full
            else:
                return None, f"тип слоя {layer_type!r} не поддерживается расчётом по config.json"
        tied = cfg.get("tie_word_embeddings", config.get("tie_word_embeddings")) is True
        embeddings = _int(cfg, "vocab_size") * hidden * (1 if tied else 2)
        mtp_layers = cfg.get("mtp_num_hidden_layers") or 0
        mtp = mtp_layers * (mlp + full + 2 * hidden * hidden)
        vision_cfg = config.get("vision_config")
        vision = _vision_params(vision_cfg) if isinstance(vision_cfg, dict) else 0
    except KeyError as exc:
        return None, f"в config.json нет ключа {exc.args[0]} для расчёта числа параметров"
    if len(types) != layer_count:
        return None, "layer_types не совпадает с num_hidden_layers"
    return {"decoder": decoder, "embeddings": embeddings, "mtp": mtp, "vision": vision}, None


def weights_from_config(config: Any, weight_bits: int | None) -> tuple[dict[str, Any], int | None]:
    """(size, params) from config.json alone, always APPROXIMATE.

    Only the decoder is taken at the quantised width (bits + group scales). Embeddings,
    vision and MTP are taken at 16 bits: quantised files often keep them unpacked, and
    a too large estimate is safer than a too small one.
    """
    groups, reason = params_from_config(config)
    if groups is None:
        return le.size(None, None, reason), None
    params = sum(groups.values())
    bits = weight_bits or config_quant(config)[0]
    if bits is None:
        if config.get("quantization_config") or config.get("quantization"):
            return le.size(
                None, None, "разрядность весов в config.json не определена; укажите --weight-bits"
            ), params
        cfg = config["text_config"] if isinstance(config.get("text_config"), dict) else config
        dtype = cfg.get("dtype") or cfg.get("torch_dtype") or config.get("torch_dtype")
        bits = FLOAT_BITS.get(dtype) if isinstance(dtype, str) else None
    if bits is None:
        return le.size(None, None, "в config.json нет dtype; укажите --weight-bits"), params
    decoder_bits = bits + QUANT_SCALE_BITS if bits < 16 else bits
    rest = params - groups["decoder"]
    num_bytes = math.ceil((groups["decoder"] * decoder_bits + rest * max(bits, 16)) / 8)
    source = (
        f"config.json: слои декодера × {decoder_bits:g} бит, эмбеддинги, зрение и MTP × "
        f"{max(bits, 16)} бит ÷ 8 (файл весов не проверялся)"
    )
    result = le.size(num_bytes, source, None, provenance=le.APPROXIMATE)
    decoder_bytes = math.ceil(groups["decoder"] * decoder_bits / 8)
    result["decoder"] = {"bytes": decoder_bytes, "params": groups["decoder"]}
    return result, params

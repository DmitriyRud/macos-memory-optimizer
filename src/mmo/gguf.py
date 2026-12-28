"""Attention geometry of a GGUF file, read from the first kilobytes of its header.

Only the metadata before the tokenizer is parsed; tensors and the vocabulary are never read.
Anything the format allows but this parser does not understand gives None and a reason,
so that the KV cache stays UNKNOWN instead of being guessed.

Layout (little-endian): "GGUF", u32 version, u64 tensor count, u64 key count, then
key (u64 length + UTF-8), u32 value type, value.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

MAGIC = b"GGUF"
SUPPORTED_VERSIONS = (2, 3)
HEAD_BYTES = 64 * 1024
MAX_KEY_BYTES = 1024
MAX_LAYERS = 4096
STRING, ARRAY = 8, 9
_SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?",
            10: "<Q", 11: "<q", 12: "<d"}

# Keys of layouts whose cache is not "heads x head size x tokens" for every layer.
_OTHER_LAYOUTS = (
    ("ssm.", "рекуррентные слои (SSM)"),
    ("rwkv.", "рекуррентные слои (RWKV)"),
    ("wkv.", "рекуррентные слои (RWKV)"),
    ("full_attention_interval", "гибрид полного и линейного внимания"),
    ("hybrid", "гибридная архитектура"),
    ("attention.recurrent_layers", "гибридная архитектура"),
    ("attention.kv_lora_rank", "сжатый KV-кэш (MLA)"),
    ("attention.key_length_mla", "сжатый KV-кэш (MLA)"),
    ("attention.cross_attention_layers", "слои перекрёстного внимания"),
    ("decoder_block_count", "архитектура «кодировщик — декодер»"),
)


class _Truncated(Exception):
    """The value does not end inside the bytes that were read."""


class _Malformed(Exception):
    """The header breaks the format."""


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.pos = data, 0

    def take(self, count: int) -> bytes:
        end = self.pos + count
        if end > len(self.data):
            raise _Truncated
        chunk, self.pos = self.data[self.pos:end], end
        return chunk

    def number(self, fmt: str) -> Any:
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self, limit: int = HEAD_BYTES) -> str:
        length = self.number("<Q")
        if length > limit:
            raise _Truncated
        try:
            return self.take(length).decode("utf-8")
        except UnicodeDecodeError:
            raise _Malformed("строка не в UTF-8") from None

    def value(self, kind: int) -> Any:
        if kind in _SCALARS:
            return self.number(_SCALARS[kind])
        if kind == STRING:
            return self.string()
        if kind != ARRAY:
            raise _Malformed(f"неизвестный тип значения {kind}")
        item = self.number("<I")
        count = self.number("<Q")
        if item == ARRAY or (item != STRING and item not in _SCALARS):
            raise _Malformed(f"неизвестный тип элементов массива {item}")
        if count > len(self.data):  # every element takes at least one byte
            raise _Truncated
        return [self.value(item) for _ in range(count)]


def parse_metadata(data: bytes) -> tuple[dict[str, Any] | None, str | None]:
    """(keys before the tokenizer, None) or (None, reason)."""
    reader = _Reader(data)
    keys: dict[str, Any] = {}
    try:
        if reader.take(4) != MAGIC:
            return None, "файл весов не в формате GGUF"
        version = reader.number("<I")
        if version not in SUPPORTED_VERSIONS:
            return None, f"версия GGUF {version} не поддерживается"
        reader.number("<Q")  # tensor count
        for _ in range(reader.number("<Q")):
            key = reader.string(MAX_KEY_BYTES)
            kind = reader.number("<I")
            if key.startswith("tokenizer."):
                break  # the vocabulary: megabytes, and nothing about the cache
            keys[key] = reader.value(kind)
    except _Truncated:
        # A key beyond this point could change the answer, so nothing is assumed about it.
        return None, ("заголовок GGUF обрезан или не поместился в первые "
                      f"{HEAD_BYTES // 1024} КиБ файла")
    except _Malformed as exc:
        return None, f"заголовок GGUF повреждён: {exc}"
    return keys, None


def _positive(value: Any) -> bool:
    return type(value) is int and value > 0


def _per_layer(value: Any, layers: int, name: str) -> tuple[list[int] | None, str | None]:
    """A key may hold one number for all layers or an array with one number per layer."""
    if _positive(value):
        return [value] * layers, None
    if isinstance(value, list):
        if len(value) != layers:
            return None, f"длина массива {name} не совпадает с block_count"
        if all(type(x) is int and x >= 0 for x in value) and any(value):
            return value, None
    return None, f"некорректное значение {name}"


def geometry(keys: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """KV cache elements per token of context, or (None, reason)."""
    arch = keys.get("general.architecture")
    if not isinstance(arch, str) or not arch:
        return None, "в заголовке GGUF нет general.architecture"
    cfg = {k[len(arch) + 1:]: v for k, v in keys.items() if k.startswith(f"{arch}.")}
    for prefix, meaning in _OTHER_LAYOUTS:
        if any(key.startswith(prefix) for key in cfg):
            return None, f"GGUF {arch}: {meaning}; расчёт KV-кэша для неё не проверен"
    if cfg.get("attention.causal") is False:
        return None, f"GGUF {arch}: модель без причинного внимания, KV-кэша нет"

    def missing(name: str) -> tuple[None, str]:
        return None, f"в заголовке GGUF нет {arch}.{name}"

    layers = cfg.get("block_count")
    if not _positive(layers) or layers > MAX_LAYERS:
        return missing("block_count")
    notes = []
    heads: list[int] | None = None
    if "attention.head_count" in cfg:
        heads, reason = _per_layer(cfg["attention.head_count"], layers, "head_count")
        if heads is None:
            return None, reason
    kv_heads = heads
    if "attention.head_count_kv" in cfg:
        kv_heads, reason = _per_layer(cfg["attention.head_count_kv"], layers, "head_count_kv")
        if kv_heads is None:
            return None, reason
    elif heads is not None:
        notes.append("head_count_kv не задан, принят head_count")
    if kv_heads is None:
        return missing("attention.head_count_kv")

    sizes = {}
    for name in ("key_length", "value_length"):
        size = cfg.get(f"attention.{name}")
        if size is None:
            embedding = cfg.get("embedding_length")
            if heads is None or not _positive(embedding) or min(heads) <= 0:
                return missing(f"attention.{name}")
            size = max(-(-embedding // h) for h in heads)
            notes.append(f"{name} не задан, принят embedding_length ÷ head_count")
        elif not _positive(size):
            return None, f"некорректное значение {name}"
        other = cfg.get(f"attention.{name}_swa")
        if _positive(other):
            size = max(size, other)
            notes.append(f"{name}: взято большее из значений для полного и скользящего внимания")
        sizes[name] = size
    if cfg.get("attention.sliding_window"):
        notes.append("скользящее окно не учтено: оценка сверху")
    if cfg.get("attention.shared_kv_layers"):
        notes.append("общие для слоёв кэши не учтены: оценка сверху")
    limit = cfg.get("context_length")
    return {
        "architecture": arch,
        "layers": layers,
        "attention_layers": sum(1 for h in kv_heads if h),
        "elements_per_token": sum(kv_heads) * (sizes["key_length"] + sizes["value_length"]),
        "context_length": limit if _positive(limit) else None,
        "notes": notes,
    }, None


def read_geometry(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Geometry of the GGUF file at `path`; reads at most HEAD_BYTES bytes."""
    try:
        with path.open("rb") as fh:
            data = fh.read(HEAD_BYTES)
    except OSError:
        return None, "файл весов GGUF не читается"
    keys, reason = parse_metadata(data)
    return geometry(keys) if keys is not None else (None, reason)

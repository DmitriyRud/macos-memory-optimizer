"""Logical parameter count of packed (quantised) weight tensors.

A quantised tensor is stored as U32 words: one element holds 32 / bits weights
(8 weights at 4 bits, 4 weights at 8 bits), next to auxiliary scale tensors.
The element count of the file is therefore not the parameter count. Bits come,
in this order, from the safetensors metadata (`quant_type`), from config.json
(`quantization` / `quantization_config`) and from the shape of the scale tensor
with a known group size. When none of them settles it, the count is None: it is
never replaced by the element count.
"""

from __future__ import annotations

import re
from typing import Any

WORD_BITS = 32
VALID_BITS = frozenset({2, 3, 4, 5, 6, 8})

_QUANT_TYPE_RE = re.compile(r"(?:nvfp|mxfp|nf|fp|uint|int|iq|q|w)([2-8])(?!\d)", re.IGNORECASE)
# Auxiliary tensors named after the weight ("x.weight.scale") or its module ("x.scales").
_WEIGHT_AUX = (".scale", ".scales", ".bias", ".biases", ".global_scale", ".zero_point")
_MODULE_AUX = (".scales", ".biases", ".qzeros", ".g_idx")
_PACKED_NAMES = {"U32": ".weight", "I32": ".qweight"}


def quant_type_bits(quant_type: Any) -> int | None:
    """Bits per weight from a quantisation name such as nvfp4, mxfp8, int4, Q4_K_M."""
    match = _QUANT_TYPE_RE.search(quant_type) if isinstance(quant_type, str) else None
    bits = int(match.group(1)) if match else None
    return bits if bits in VALID_BITS else None


def _positive_int(value: Any) -> int | None:
    if isinstance(value, str) and value.isdecimal():
        value = int(value)
    return value if type(value) is int and value > 0 else None


def metadata_quant(metadata: Any) -> tuple[int | None, int | None]:
    """(bits, group_size) declared in the `__metadata__` entry of a safetensors header."""
    if not isinstance(metadata, dict):
        return None, None
    return quant_type_bits(metadata.get("quant_type")), _positive_int(metadata.get("group_size"))


def config_quant(config: Any, module: str | None = None) -> tuple[int | None, int | None]:
    """(bits, group_size) from config.json, with an MLX per-module override when present."""
    if not isinstance(config, dict):
        return None, None
    for key in ("quantization", "quantization_config"):
        section = config.get(key)
        if not isinstance(section, dict):
            continue
        override = section.get(module) if module else None
        for source in (override, section):
            if isinstance(source, dict):
                bits = _positive_int(source.get("bits"))
                if bits in VALID_BITS:
                    group = source.get("group_size", section.get("group_size"))
                    return bits, _positive_int(group)
    return None, None


def _aux_names(name: str) -> tuple[list[str], str]:
    module = name.removesuffix(".qweight").removesuffix(".weight")
    return [name + s for s in _WEIGHT_AUX] + [module + s for s in _MODULE_AUX], module


def _bits_from_scales(name: str, tensors: dict[str, Any], group: int | None) -> int | None:
    """words_per_row * 32 / (groups_per_row * group_size), when it is a whole valid number."""
    shape = tensors[name]["shape"]
    if group is None or not shape:
        return None
    for aux in _aux_names(name)[0]:
        if not aux.endswith((".scale", ".scales")) or aux not in tensors:
            continue
        aux_shape = tensors[aux]["shape"]
        if len(aux_shape) == len(shape) and aux_shape[-1] > 0:
            bits, rest = divmod(shape[-1] * WORD_BITS, aux_shape[-1] * group)
            if rest == 0 and bits in VALID_BITS:
                return bits
    return None


def annotate_params(tensors: dict[str, dict[str, Any]], config: Any = None) -> str | None:
    """Set `params` and `quant_bits` on every tensor; return a reason if a count is unknown."""
    packed: dict[str, int | None] = {}
    auxiliary: set[str] = set()
    for name, info in tensors.items():
        suffix = _PACKED_NAMES.get(info["dtype"])
        aux, module = _aux_names(name)
        present = [a for a in aux if a in tensors]
        declared = info.get("declared_bits")
        if suffix is None or not (name.endswith(suffix) or present):
            continue
        cfg_bits, cfg_group = config_quant(config, module)
        group = info.get("declared_group_size") or cfg_group
        packed[name] = declared or cfg_bits or _bits_from_scales(name, tensors, group)
        auxiliary.update(present)

    unknown: list[str] = []
    for name, info in tensors.items():
        info["quant_bits"] = None
        if name in packed:
            bits = packed[name]
            weights, rest = divmod(info["elements"] * WORD_BITS, bits) if bits else (None, 0)
            info["quant_bits"] = bits
            info["params"] = weights if rest == 0 else None
            if info["params"] is None:
                unknown.append(name)
        else:
            info["params"] = 0 if name in auxiliary else info["elements"]
    if unknown:
        return (
            f"разрядность упакованных весов неизвестна для {len(unknown)} тензоров "
            f"(например, {unknown[0]}); число элементов U32 не равно числу параметров"
        )
    return None

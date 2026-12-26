"""What to change when a model does not fit. Every saving is an estimate, not a measurement.

Four options, always in the same order: lower weight quantisation, shorter context,
quantised KV cache, layer offload to the CPU. Each names the mildest step that makes
the model fit, or the strongest one when none is enough. Nothing is applied.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from mmo import llm_estimate as le
from mmo.envelope import metric, unknown
from mmo.model_sources import QUANT_SCALE_BITS

WEIGHT_BITS = (8, 6, 4, 3)
KV_BITS = (8, 4)
MIN_CONTEXT = 2048
# A file less than half a bit wider than the target already has about that quantisation.
MIN_STEP_BITS = 0.5
_RANK = {"FITS": 2, "TIGHT": 1}
_SOURCE = "оценка по формуле, не измерено"


@dataclass(frozen=True)
class Situation:
    """What is needed now and what it is compared with."""

    required: int  # bytes: weights + KV cache + known overhead
    decoder_bytes: int  # layers of the decoder: what quantisation and offload act on
    decoder_params: int | None
    kv: int | None
    kv_reason: str | None
    kv_at_context: Callable[[int], int | None]
    context: int
    kv_bits: int
    layers: int | None
    limits: dict[str, Any]


def _fit_code(s: Situation, required: int, gpu_required: int | None = None) -> str:
    return le.classify_fit(required, s.limits, gpu_required_bytes=gpu_required)["code"]


def _saving(value: int | None, reason: str | None = None) -> dict[str, Any]:
    if value is None:
        return unknown("bytes", "gauge", _SOURCE, reason or "экономия неизвестна")
    return metric(value, "bytes", "gauge", _SOURCE, le.APPROXIMATE)


def _entry(
    code: str,
    action: str,
    caveat: str,
    *,
    saving: int | None = None,
    reason: str | None = None,
    after: int | None = None,
    fit_after: str | None = None,
    target: dict[str, int] | None = None,
    applicable: bool = True,
    scope: str = "total_memory",
) -> dict[str, Any]:
    return {
        "code": code,
        "action": action,
        "applicable": applicable,
        "estimate": True,
        "target": target,
        "savings": _saving(saving, reason),
        "savings_scope": scope,
        "required_after": _saving(after, reason),
        "fit_after": fit_after,
        "caveat": caveat,
    }


def _pick(s: Situation, options: Sequence[tuple[int, int]]) -> tuple[int, int, str]:
    """Best (target, saving, fit code): the mildest among the best results."""
    codes = [_fit_code(s, s.required - saving) for _, saving in options]
    ranks = [_RANK.get(code, 0) for code in codes]
    index = ranks.index(max(ranks)) if max(ranks) > 0 else len(options) - 1
    return (*options[index], codes[index])


def _lower_quant(s: Situation) -> dict[str, Any]:
    code = "LOWER_WEIGHT_QUANT"
    caveat = (
        "нужен другой файл весов; качество ответов может снизиться; эмбеддинги и зрение "
        "в расчёте не меняются"
    )
    if not s.decoder_params:
        return _entry(
            code,
            "Взять файл весов с меньшей разрядностью",
            caveat,
            reason="число параметров модели неизвестно (можно задать --params)",
        )
    now_bits = s.decoder_bytes * 8 / s.decoder_params
    options = [
        (bits, s.decoder_bytes - math.ceil(s.decoder_params * (bits + QUANT_SCALE_BITS) / 8))
        for bits in WEIGHT_BITS
        if bits + QUANT_SCALE_BITS + MIN_STEP_BITS <= now_bits
    ]
    if not options:
        reason = f"слои уже занимают {now_bits:.1f} бит на параметр, меньшего шага нет"
        return _entry(code, "Квантование весов не поможет", reason, reason=reason, applicable=False)
    bits, saving, fit = _pick(s, options)
    return _entry(
        code,
        f"Взять файл весов с квантованием {bits} бит (сейчас в среднем {now_bits:.1f})",
        caveat,
        saving=saving,
        after=s.required - saving,
        fit_after=fit,
        target={"weight_bits": bits},
    )


def _shorter_context(s: Situation) -> dict[str, Any]:
    code = "REDUCE_CONTEXT"
    caveat = "модель будет помнить меньше текста диалога и документов"
    if s.kv is None:
        return _entry(code, "Уменьшить контекст", caveat, reason=s.kv_reason)
    options = []
    context = s.context // 2
    while context >= MIN_CONTEXT:
        kv = s.kv_at_context(context)
        if kv is not None and kv < s.kv:
            options.append((context, s.kv - kv))
        context //= 2
    if not options:
        reason = f"контекст {s.context} уже не больше разумного минимума или не влияет на KV-кэш"
        return _entry(
            code, "Уменьшение контекста не поможет", reason, reason=reason, applicable=False
        )
    context, saving, fit = _pick(s, options)
    return _entry(
        code,
        f"Уменьшить контекст с {s.context} до {context} токенов",
        caveat,
        saving=saving,
        after=s.required - saving,
        fit_after=fit,
        target={"context_tokens": context},
    )


def _quantized_kv(s: Situation) -> dict[str, Any]:
    code = "QUANTIZE_KV_CACHE"
    caveat = (
        "поддержка зависит от движка и архитектуры; точность длинных контекстов может снизиться"
    )
    if s.kv is None:
        return _entry(code, "Квантовать KV-кэш", caveat, reason=s.kv_reason)
    options = [
        (bits, s.kv - math.ceil(s.kv * (bits + QUANT_SCALE_BITS) / s.kv_bits))
        for bits in KV_BITS
        if bits + QUANT_SCALE_BITS < s.kv_bits
    ]
    if not options or s.kv == 0:
        reason = "KV-кэш уже квантован до 4 бит или не растёт с контекстом"
        return _entry(
            code, "Квантование KV-кэша не поможет", reason, reason=reason, applicable=False
        )
    bits, saving, fit = _pick(s, options)
    return _entry(
        code,
        f"Хранить KV-кэш в {bits} битах вместо {s.kv_bits}",
        caveat,
        saving=saving,
        after=s.required - saving,
        fit_after=fit,
        target={"kv_bits": bits},
    )


def _offload(s: Situation) -> dict[str, Any]:
    """On unified memory offload frees the GPU limit only; total memory use stays."""
    code = "OFFLOAD_LAYERS"
    caveat = (
        "снижает только нагрузку на лимит GPU: общая память Mac не освобождается, генерация "
        "заметно медленнее; нужна поддержка движка (llama.cpp, GGUF в Ollama)"
    )
    scope = "gpu_limit_only"
    if s.layers is None:
        reason = "число слоёв неизвестно (нужен config.json)"
        return _entry(code, "Выгрузить часть слоёв на CPU", caveat, reason=reason, scope=scope)
    per_layer = (s.decoder_bytes + (s.kv or 0)) // s.layers
    gpu_limit = s.limits.get("gpu_wired_limit_bytes")
    excess = s.required - int(gpu_limit * le.DEFAULT_BORDERLINE_RATIO) if gpu_limit else 0
    if excess <= 0:
        why = "лимит GPU не превышен" if gpu_limit else "лимит GPU неизвестен"
        return _entry(
            code,
            f"Выгрузка слоёв на CPU сейчас не нужна: {why}; указана экономия на один слой",
            caveat,
            saving=per_layer,
            after=s.required,
            target={"layers_on_cpu": 1, "layers_total": s.layers},
            applicable=False,
            scope=scope,
        )
    count = min(s.layers, math.ceil(excess / per_layer)) if per_layer else s.layers
    saving = count * per_layer
    return _entry(
        code,
        f"Выгрузить {count} из {s.layers} слоёв на CPU",
        caveat,
        saving=saving,
        after=s.required - saving,
        fit_after=_fit_code(s, s.required, s.required - saving),
        target={"layers_on_cpu": count, "layers_total": s.layers},
        scope=scope,
    )


def recommend(situation: Situation) -> list[dict[str, Any]]:
    return [
        _lower_quant(situation),
        _shorter_context(situation),
        _quantized_kv(situation),
        _offload(situation),
    ]

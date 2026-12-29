"""Does this model fit into the memory of this Mac: data of `mmo estimate`.

Joins the size of a model (weights, KV cache, engine overhead) with the GPU limit and
the current memory snapshot. The estimate describes sizes only; whether the machine is
calm enough to load the model now is decided by mmo.verdict.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mmo import identity
from mmo import llm_estimate as le
from mmo import model_sources as ms
from mmo.envelope import issue, metric, unknown
from mmo.recommend import Situation, recommend

DEFAULT_CONTEXT = 4096
DEFAULT_BATCH = 1
DEFAULT_KV_BITS = 16
# Where the context of the estimate comes from.
CONTEXT_ARGUMENT, CONTEXT_OLLAMA, CONTEXT_ASSUMED = "argument", "ollama_params", "assumed"


@dataclass(frozen=True)
class ModelRequest:
    ref: str
    models_dir: Path
    config: dict[str, Any] | None = None
    safetensors: Path | None = None
    params: int | None = None
    weight_bits: int | None = None
    context: int = DEFAULT_CONTEXT
    context_source: str = CONTEXT_ARGUMENT
    batch: int = DEFAULT_BATCH
    kv_bits: int = DEFAULT_KV_BITS
    engine: str | None = None
    overhead: dict[str, Any] | None = None  # from mmo.overhead; None: calibrated from the runs


@dataclass(frozen=True)
class ModelSize:
    request: ModelRequest
    config: dict[str, Any] | None
    weights: dict[str, Any]
    params: int | None
    kv: dict[str, Any]
    overhead: dict[str, Any]
    total: dict[str, Any]
    lower_bound: dict[str, Any]  # known parts only; decides nothing but "does not fit"
    roles: dict[str, Any] | None
    # Why the size does not describe files on this Mac; None when it does. Blocks ALLOW.
    weights_gap: str | None


def _weights(
    req: ModelRequest, manifest: dict[str, Any] | None, config: dict[str, Any] | None
) -> tuple[dict[str, Any], int | None, dict[str, Any] | None]:
    """(size, params, tensor headers) from the best available source."""
    if req.safetensors is not None:  # an explicit path is never replaced by another source
        info = le.read_safetensors_model(req.safetensors, config)
        return dict(info["on_disk"]), info["total_params"] or req.params, info
    from_manifest, manifest_reason = le.weights_from_manifest(manifest)
    if from_manifest is not None:
        info = ms.ollama_tensors(manifest, req.models_dir, config)
        source = "локальный манифест Ollama: сумма слоёв-тензоров"
        return le.size(from_manifest, source, None), info["total_params"] or req.params, info
    if req.params is not None and req.weight_bits is not None:
        bits = req.weight_bits + (ms.QUANT_SCALE_BITS if req.weight_bits < 16 else 0)
        nominal = le.size(
            math.ceil(req.params * bits / 8),
            f"--params × {bits:g} бит ÷ 8 с масштабами квантования (файл весов не найден)",
            None,
            provenance=le.nominal_provenance(req.weight_bits),
        )
        return nominal, req.params, None
    if config is not None:
        weights, params = ms.weights_from_config(config, req.weight_bits)
        return weights, req.params or params, None
    reason = manifest_reason if manifest else "манифест модели не найден локально"
    hint = "; передайте --safetensors, --config или --params вместе с --weight-bits"
    return le.size(None, None, f"{reason}{hint}"), req.params, None


def _weights_gap(
    req: ModelRequest,
    manifest: dict[str, Any] | None,
    weights: dict[str, Any],
    own_config: dict[str, Any] | None,
) -> str | None:
    """Why the size is a calculation and not the size of files on this Mac; None when it is."""
    if req.safetensors is not None:
        if weights["bytes"] is None:
            return weights["reason"]
    elif le.weights_from_manifest(manifest)[0] is None:
        return "файлы весов не найдены: размер рассчитан по формуле, а не прочитан"
    elif absent := ms.absent_weight_files(manifest, req.models_dir):
        return f"файлов весов из манифеста нет на диске или у них другой размер: {absent}"
    if req.config is not None and req.config != own_config:
        return "config.json задан вручную и не совпадает с конфигурацией файлов модели"
    return None


def resolve_context(ref: str, models_dir: Path, given: int | None) -> tuple[int, str]:
    """(tokens, source): the argument, then num_ctx of the local Ollama model, then the default."""
    if given is not None:
        return given, CONTEXT_ARGUMENT
    manifest, _ = ms.read_manifest(ref, models_dir)
    num_ctx = ms.ollama_num_ctx(manifest, models_dir)
    if num_ctx is not None:
        return num_ctx, CONTEXT_OLLAMA
    return DEFAULT_CONTEXT, CONTEXT_ASSUMED


def size_model(req: ModelRequest) -> ModelSize:
    manifest, _ = ms.read_manifest(req.ref, req.models_dir)
    own_config = ms.ollama_config(manifest, req.models_dir)
    if own_config is None and req.safetensors is not None:
        folder = req.safetensors if req.safetensors.is_dir() else req.safetensors.parent
        own_config = le.read_config_json(folder / ms.CONFIG_LAYER)
    if own_config is None and req.safetensors is None:
        own_config = ms.ollama_gguf(manifest, req.models_dir)
    config = req.config or own_config
    weights, params, info = _weights(req, manifest, config)
    weights_gap = _weights_gap(req, manifest, weights, own_config)
    kv = le.estimate_kv_cache(config, req.context, req.batch, req.kv_bits)
    overhead = req.overhead or le.calibrate_engine_overhead(
        model=req.ref, engine=req.engine, context_tokens=req.context, batch=req.batch
    )
    if weights_gap is not None and overhead["evidence_class"] == le.EVIDENCE_MEASURED:
        # A measured overhead on top of calculated weights is not a measured answer.
        overhead = {
            **overhead,
            "evidence_class": le.EVIDENCE_ADVISORY,
            "evidence_note": f"веса не подтверждены: {weights_gap}; не даёт ALLOW",
        }
    known = [part for part in (weights, kv, overhead) if part["bytes"] is not None]
    known_sum = sum(part["bytes"] for part in known)
    missing = [
        f"{name}: {part['reason']}"
        for name, part in (("веса", weights), ("KV-кэш", kv))
        if part["bytes"] is None
    ]
    label = "веса + KV-кэш" + (" + оверхед движка" if overhead["bytes"] is not None else "")
    if missing:
        total = le.size(None, None, "; ".join(missing))
    else:
        total = le.size(known_sum, label, None, provenance=le.sum_provenance(*known))
    if weights["bytes"] is None:
        lower_bound = le.size(None, None, weights["reason"])
    else:
        source = "сумма известных частей"
        lower_bound = le.size(known_sum, source, None, provenance=le.sum_provenance(*known))
    roles = le.classify_weights_by_role(info, config) if info is not None else None
    return ModelSize(
        req, config, weights, params, kv, overhead, total, lower_bound, roles, weights_gap
    )


def classify(model: ModelSize, limits: dict[str, Any]) -> dict[str, Any]:
    """classify_fit() for the model; a partly known size can only prove "does not fit"."""
    known = {
        "overhead_known": model.overhead["bytes"] is not None,
        "overhead_note": model.overhead["note"],
    }
    fit = le.classify_fit(model.total["bytes"], limits, **known)
    if model.total["bytes"] is not None:
        return fit
    if model.lower_bound["bytes"] is not None:
        bound = le.classify_fit(model.lower_bound["bytes"], limits, **known)
        if bound["status"] == le.FIT_NO:
            bound["caveats"].append(f"уже известная часть не помещается; {model.total['reason']}")
            return bound
    return {**fit, "reason": model.total["reason"]}


def _decoder(model: ModelSize) -> tuple[int, int | None]:
    """(bytes, params) of the decoder layers; the whole model when the split is unknown."""
    if model.roles and model.roles["roles"]:
        role = model.roles["roles"][le.ROLE_TEXT_DECODER]
        if role["size"]["bytes"]:
            return role["size"]["bytes"], role["params"]
    split = model.weights.get("decoder")
    if split:
        return split["bytes"], split["params"]
    return model.weights["bytes"], model.params


def _situation(model: ModelSize, limits: dict[str, Any]) -> Situation:
    req = model.request
    profile, _ = le.attention_profile(model.config)
    decoder_bytes, decoder_params = _decoder(model)
    return Situation(
        required=model.lower_bound["bytes"],
        decoder_bytes=decoder_bytes,
        decoder_params=decoder_params,
        kv=model.kv["bytes"],
        kv_reason=model.kv["reason"],
        kv_at_context=lambda tokens: le.estimate_kv_cache(
            model.config, tokens, req.batch, req.kv_bits
        )["bytes"],
        context=req.context,
        kv_bits=req.kv_bits,
        layers=profile["layers"] if profile else None,
        limits=limits,
    )


def size_metric(size: dict[str, Any], source: str) -> dict[str, Any]:
    if size["bytes"] is None:
        return unknown("bytes", "gauge", source, size["reason"])
    return metric(size["bytes"], "bytes", "gauge", size["source"], size["provenance"])


def risk_peak_metric(overhead: dict[str, Any]) -> dict[str, Any] | None:
    """Interrupted run peak as a separate lower-bound risk metric (never calibrates overhead)."""
    peak = overhead.get("risk_peak_lower_bound_bytes")
    if peak is None:
        return None
    count = overhead.get("interrupted_count") or 0
    source = (
        f"пик прерванного прогона (прервано: {count}; "
        "только нижняя граница риска, не калибрует оверхед)"
    )
    return metric(peak, "bytes", "gauge", source, le.MEASURED)


def limit_metrics(limits: dict[str, Any]) -> dict[str, Any]:
    reason = limits["snapshot_reason"] or "недоступно"

    def memory(key: str, source: str, provenance: str = le.COMPUTED) -> dict[str, Any]:
        unit, kind = ("category",) * 2 if key == "pressure_state" else ("bytes", "gauge")
        value = limits[key]
        if value is None:
            return unknown(unit, kind, source, reason)
        return metric(value, unit, kind, source, provenance)

    return {
        "gpu_limit": size_metric(limits["gpu_wired_limit"], "sysctl iogpu.wired_limit_mb, Metal"),
        "usable_memory": memory("usable_bytes", "sysctl hw.memsize_usable", le.MEASURED),
        "available_memory": memory("free_plus_file_bytes", "(free + file_backed) * page_size"),
        "pressure_state": memory("pressure_state", "sysctl kern.memorystatus_vm_pressure_level"),
    }


def _gib(value: int | None) -> str:
    return "неизвестно" if value is None else f"{value / le.GIB:.2f} GiB"


def _summary(model: ModelSize, fit: dict[str, Any], limits: dict[str, Any]) -> str:
    known = model.total["bytes"] or model.lower_bound["bytes"]
    prefix = "" if model.total["bytes"] is not None else "не меньше "
    sizes = (
        f"нужно {prefix if known else ''}{_gib(known)}, лимит GPU "
        f"{_gib(limits['gpu_wired_limit_bytes'])}, доступно сейчас "
        f"{_gib(limits['free_plus_file_bytes'])}"
    )
    return f"{fit['status']}: {sizes}" + (f"; {fit['reason']}" if fit["reason"] else "")


def warnings_for(model: ModelSize, fit: dict[str, Any]) -> list[dict[str, str]]:
    out = []
    overhead = model.overhead
    if overhead["bytes"] is None:
        out.append(issue("engine_overhead_unknown", "engine_overhead", overhead["reason"]))
    elif not overhead["calibrated"]:
        out.append(issue("engine_overhead_uncalibrated", "engine_overhead", overhead["note"]))
    if overhead.get("config_ignored"):
        out.append(issue("engine_overhead_config_ignored", "policy_config.qwen3_5_4b_overhead_mib",
                         overhead["config_ignored"]))
    if model.weights["provenance"] == le.APPROXIMATE:
        out.append(issue("weights_approximate", "weights", model.weights["source"]))
    if model.weights_gap is not None and model.weights["bytes"] is not None:
        out.append(issue("weights_not_confirmed", "weights", model.weights_gap))
    if fit["gpu_limit_check"] == le.FIT_UNKNOWN and model.total["bytes"] is not None:
        out.append(
            issue(
                "gpu_limit_unknown",
                "limits.gpu_limit",
                "лимит GPU неизвестен: статус не выше TIGHT",
            )
        )
    limit = le.model_context_limit(model.config)
    if limit is not None and model.request.context > limit:
        out.append(issue("context_above_model_limit", "inputs.context_tokens",
                         f"контекст {model.request.context} больше предела модели {limit}"))
    details = model.kv.get("details") or {}
    if details.get("recurrent_layers"):
        out.append(
            issue(
                "recurrent_state_unknown",
                "kv_cache",
                "состояние рекуррентных слоёв не учтено (не растёт с контекстом)",
            )
        )
    return out


def is_complete(fit: dict[str, Any]) -> bool:
    """The answer rests on every mandatory number (or already proves that nothing fits)."""
    return fit["code"] == "DOES_NOT_FIT" or le.FIT_UNKNOWN not in (
        fit["code"],
        fit["gpu_limit_check"],
    )


def build_report(model: ModelSize, limits: dict[str, Any], fit: dict[str, Any]) -> dict[str, Any]:
    """JSON-ready `data` of `mmo estimate` (every number is a metric object)."""
    req = model.request
    needs_advice = fit["code"] in ("DOES_NOT_FIT", "TIGHT") and model.lower_bound["bytes"]
    params_source = "заголовки тензоров, config.json или --params"
    return {
        "model": req.ref,
        "evidence_class": model.overhead["evidence_class"],
        "evidence_note": model.overhead["evidence_note"],
        "interrupted_runs": model.overhead["interrupted_count"],
        "risk_peak_lower_bound": risk_peak_metric(model.overhead),
        "fit": {
            "status": fit["code"],
            "label": fit["status"],
            "reason": _summary(model, fit, limits),
            "reason_codes": fit["reason_codes"],
            "limiting_factor": fit["limiting_factor"],
            "gpu_check": le.FIT_CODES[fit["gpu_limit_check"]],
            "memory_check": le.FIT_CODES[fit["memory_check"]],
            "caveats": fit["caveats"],
        },
        "required": size_metric(model.total, "веса + KV-кэш + оверхед движка"),
        "required_lower_bound": size_metric(model.lower_bound, "сумма известных частей"),
        "weights": size_metric(model.weights, "веса модели"),
        "weights_confirmed": model.weights_gap is None,
        "weights_note": model.weights_gap,
        "kv_cache": size_metric(model.kv, "KV-кэш"),
        "engine_overhead": size_metric(model.overhead, "замеры прогонов движка"),
        "engine_overhead_calibrated": model.overhead["calibrated"],
        "calibration_identity": model.overhead.get("identity") or identity.unchecked(),
        "parameters": (
            metric(model.params, "count", "gauge", params_source, le.COMPUTED)
            if model.params is not None
            else unknown("count", "gauge", params_source, "число параметров неизвестно")
        ),
        "inputs": {
            "context_tokens": req.context,
            "context_source": req.context_source,
            "batch": req.batch,
            "kv_bits": req.kv_bits,
            "weight_bits": req.weight_bits,
            "engine": req.engine,
        },
        "limits": limit_metrics(limits),
        "borderline_ratio": le.DEFAULT_BORDERLINE_RATIO,
        "recommendations": recommend(_situation(model, limits)) if needs_advice else [],
        "limitations": [
            "Оценка размера, а не замер: пиковое потребление движка может быть выше.",
            "Экономия в recommendations рассчитана по формулам и не измерена.",
        ],
    }

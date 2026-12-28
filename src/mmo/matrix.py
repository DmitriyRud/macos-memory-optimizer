"""`mmo matrix`: quantisation x context table for one model. Arithmetic only, no model is run.

The rows and cells come from llm_estimate.build_quant_context_matrix(); here they get the
overhead rule shared with `estimate` and `admit` (mmo.overhead) and the JSON v1 form.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from mmo import llm_estimate as le
from mmo import llm_fit
from mmo.envelope import issue

DEFAULT_CONTEXTS = (llm_fit.DEFAULT_CONTEXT, *le.DEFAULT_CONTEXT_TOKENS)
MAX_CONTEXTS = 16


def parse_contexts(text: str) -> tuple[int, ...]:
    """Comma-separated tokens in ascending order; ValueError on anything else."""
    values = tuple(sorted(int(part) for part in text.split(",")))
    if len(set(values)) != len(values) or len(values) > MAX_CONTEXTS:
        raise ValueError(text)
    if values[0] < 1 or values[-1] > 10**8:
        raise ValueError(text)
    return values


def build(model: llm_fit.ModelSize, contexts: Sequence[int], snapshot: dict[str, Any],
          gpu_limit: dict[str, Any], overhead_at: Callable[[int], dict[str, Any]]
          ) -> dict[str, Any]:
    req = model.request
    return le.build_quant_context_matrix(
        model_ref=req.ref,
        config=model.config,
        params=model.params,
        # Sizes computed from --params or config.json describe no file on disk.
        weights_on_disk=model.weights["bytes"] if model.roles is not None else None,
        contexts=contexts,
        batch=req.batch,
        kv_bits=req.kv_bits,
        memory_snapshot=snapshot,
        gpu_wired_limit=gpu_limit,
        overhead_at=overhead_at,
    )


def _cell(cell: dict[str, Any]) -> dict[str, Any]:
    fit, overhead = cell["fit"], cell["engine_overhead"]
    known = overhead["bytes"] is not None
    return {
        "context_tokens": cell["context_tokens"],
        "evidence_class": cell["evidence_class"],
        "evidence_note": cell["evidence_note"],
        "kv_cache": llm_fit.size_metric(cell["kv_cache"], "KV-кэш"),
        "engine_overhead": llm_fit.size_metric(overhead, "замеры прогонов движка"),
        "engine_overhead_calibrated": overhead["calibrated"],
        "risk_peak_lower_bound": llm_fit.risk_peak_metric(overhead),
        "required": llm_fit.size_metric(
            cell["total_with_overhead"] if known else cell["weights_plus_kv"],
            "веса + KV-кэш + оверхед движка"),
        "fit": {
            "status": fit["code"],
            "label": fit["status"],
            "limiting_factor": fit["limiting_factor"],
            "reason_codes": fit["reason_codes"],
        },
    }


def to_data(matrix: dict[str, Any], engine: str | None) -> dict[str, Any]:
    """JSON-ready `data`: every size is a metric object."""
    return {
        "model": matrix["model"],
        "advisory": True,
        "evidence_class": matrix["evidence_class"],
        "evidence_note": matrix["evidence_note"],
        "interrupted_runs": matrix["interrupted_count"],
        "risk_peak_lower_bound": llm_fit.risk_peak_metric({
            "risk_peak_lower_bound_bytes": matrix["risk_peak_lower_bound_bytes"],
            "interrupted_count": matrix["interrupted_count"],
        }),
        "inputs": {
            "contexts": [c["tokens"] for c in matrix["contexts"]],
            "batch": matrix["batch"],
            "kv_bits": matrix["kv_bits"],
            "engine": engine,
        },
        "limits": llm_fit.limit_metrics(matrix["memory_limits"]),
        "rows": [
            {
                "quant": row["quant"],
                "weight_bits": row["bits"],
                "weights": llm_fit.size_metric(row["weights"], "веса модели"),
                "nominal_weights": llm_fit.size_metric(row["nominal_weights"], "номинал"),
                "raised_to_disk_size": row["raised_to_disk_size"],
                "cells": [_cell(cell) for cell in row["cells"]],
            }
            for row in matrix["rows"]
        ],
        "limitations": [
            "Только расчёт: модель не запускалась, пиковое потребление может быть выше.",
            "Строки кроме disk описывают другие файлы весов; масштабы квантования не учтены.",
            "Таблица не является допуском: решение даёт mmo admit.",
        ],
    }


def is_complete(matrix: dict[str, Any]) -> bool:
    return all(llm_fit.is_complete(cell["fit"]) for row in matrix["rows"] for cell in row["cells"])


def warnings_for(matrix: dict[str, Any]) -> list[dict[str, str]]:
    cells = matrix["rows"][0]["cells"]
    unknown = [c for c in cells if c["engine_overhead"]["bytes"] is None]
    guides = [c for c in cells if c not in unknown and not c["engine_overhead"]["calibrated"]]
    out = []
    if unknown:
        out.append(issue("engine_overhead_unknown", "rows.cells.engine_overhead",
                         unknown[0]["engine_overhead"]["reason"]))
    if guides:
        labels = ", ".join(c["context_label"] for c in guides)
        detail = (
            " (профиль калибровки не полный)"
            if any(c["engine_overhead"].get("legacy") for c in guides)
            else ""
        )
        out.append(issue("engine_overhead_uncalibrated", "rows.cells.engine_overhead",
                         f"оверхед не измерен для контекста {labels}: значение — ориентир{detail}"))
    if matrix["memory_limits"]["gpu_wired_limit"]["bytes"] is None:
        out.append(issue("gpu_limit_unknown", "limits.gpu_limit",
                         "лимит GPU неизвестен: статус не выше TIGHT"))
    return out

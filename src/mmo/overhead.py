"""One rule for the engine overhead, shared by `mmo estimate`, `mmo admit` and `mmo matrix`.

  1. The measurement comes from the runs in docs/research/llm-runs that name the model and
     cover the requested context and batch.
  2. The default budget rounds a covered measurement up to whole MiB.
  3. The configuration (`qwen3_5_4b_overhead_mib`) replaces it only when it is larger.
  4. `qwen3_5_4b_overhead_mib = "measured"` takes the measurement as it is.

So a setting can make the answer more careful but never less. Only qwen3.5:4b has a setting.
Whether the value covers the request is decided by the measurement alone.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mmo import llm_estimate as le
from mmo.config import DEFAULT_POLICY, MEASURED_KEYWORD, Policy

CALIBRATED_MODEL = "qwen3.5:4b"
CALIBRATION_PROFILE: dict[str, Any] = {
    "engine": "mlx",
    "engine_version": "Ollama 0.40.23",
    "weights_id": "sha256:3b6225ff07117608fdd54a729806671494c57980272eab2b7e7dd2b972423c1c",
    "prefill_block": 2048,
    "mtp": False,
}
# The runs in docs/research/llm-runs/2026-12-26-calibration.json (4096) and
# 2026-12-28-4b-long-context.json (8192), for an installed package without the docs
# directory. A test keeps both equal.
CALIBRATION_RUNS: tuple[dict[str, Any], ...] = (
    {
        **CALIBRATION_PROFILE,
        "model": CALIBRATED_MODEL,
        "context_tokens": 4096,
        "batch": 1,
        "bytes": 2_280_718_200,
    },
    {
        **CALIBRATION_PROFILE,
        "model": CALIBRATED_MODEL,
        "context_tokens": 8192,
        "batch": 1,
        "bytes": 3_612_901_360,
    },
)


def _packaged_samples() -> list[le.RunSample]:
    samples: list[le.RunSample] = []
    for run in CALIBRATION_RUNS:
        entry = {
            **run,
            "engine_overhead": {"bytes": run["bytes"], "provenance": le.COMPUTED},
        }
        sample = le._sample(entry, model=CALIBRATED_MODEL, engine=None)
        if sample is not None:
            samples.append(sample)
    return samples


def _packaged_measurement(
    context: int,
    batch: int,
    engine: str | None,
    requested: le.CalibrationProfile,
) -> dict[str, Any]:
    result = le._summarize_samples(
        _packaged_samples(),
        model=CALIBRATED_MODEL,
        requested=requested,
        context_tokens=context,
        batch=batch,
        source_label=f"во встроенном пакете {CALIBRATED_MODEL}",
    )
    actual_engine = (result.get("profile") or {}).get("engine")
    if engine not in (None, actual_engine):
        mismatch = f"оверхед измерен на движке {actual_engine}, а не {engine}"
        note = "; ".join(filter(None, (result["note"], mismatch)))
        source = (
            f"неоткалиброванный ориентир во встроенном пакете {CALIBRATED_MODEL} "
            f"(замеров: {result['sample_count']}, берётся консервативный максимум)"
            + (" [legacy]" if result["legacy"] else "")
        )
        return {
            **result,
            **le.size(result["bytes"], source, None, provenance=le.APPROXIMATE),
            "evidence_class": le.EVIDENCE_ADVISORY,
            "evidence_note": (
                f"оверхед измерен на движке {actual_engine}, а не {engine}: "
                "аналитический ориентир (advisory), не даёт ALLOW"
            ),
            "calibrated": False,
            "note": note,
        }
    return result


def _enforce_legacy_rule(measured: dict[str, Any]) -> dict[str, Any]:
    """Legacy runs never calibrate ALLOW and never upgrade provenance above APPROXIMATE."""
    if not measured.get("legacy"):
        return measured
    note = measured.get("note") or le.LEGACY_PROFILE_NOTE
    if le.LEGACY_PROFILE_NOTE not in note:
        note = f"{le.LEGACY_PROFILE_NOTE}; {note}"
    ev_class = (
        le.EVIDENCE_INTERRUPTED
        if measured.get("evidence_class") == le.EVIDENCE_INTERRUPTED
        else le.EVIDENCE_ADVISORY
    )
    ev_note = measured.get("evidence_note") or (
        f"{le.LEGACY_PROFILE_NOTE} (legacy): аналитический ориентир (advisory), "
        "не калибрует оверхед и не даёт ALLOW"
    )
    if ev_class == le.EVIDENCE_ADVISORY and le.LEGACY_PROFILE_NOTE not in ev_note:
        ev_note = f"{le.LEGACY_PROFILE_NOTE}: {ev_note}"
    return {
        **measured,
        "evidence_class": ev_class,
        "evidence_note": ev_note,
        "calibrated": False,
        "provenance": le.APPROXIMATE if measured["bytes"] is not None else le.UNKNOWN,
        "note": note,
    }


def engine_overhead(
    model_ref: str,
    context: int,
    batch: int,
    policy: Policy = DEFAULT_POLICY,
    *,
    engine: str | None = None,
    engine_version: str | None = None,
    weights_id: str | None = None,
    prefill_block: int | None = None,
    mtp: bool | None = None,
    runs_dir: Path | None = None,
) -> dict[str, Any]:
    """Size with `calibrated` and `note`; bytes is None when nothing was ever measured."""
    measured = le.calibrate_engine_overhead(
        runs_dir, model=model_ref, engine=engine, context_tokens=context, batch=batch,
        engine_version=engine_version, weights_id=weights_id, prefill_block=prefill_block, mtp=mtp,
    )
    if le.normalize_model_ref(model_ref) != CALIBRATED_MODEL:
        return _enforce_legacy_rule(measured)
    if measured["bytes"] is None:
        # A missing report may use the packaged snapshot. Rejected evidence must stay rejected.
        requested = le.CalibrationProfile(None, engine_version, weights_id, prefill_block, mtp)
        if (
            measured["interrupted_count"]
            or measured["profile_conflict"]
            or not any(le.CalibrationProfile.from_entry(r).matches(requested)
                       for r in CALIBRATION_RUNS)
        ):
            return measured
        measured = _packaged_measurement(context, batch, engine, requested)
    measured = _enforce_legacy_rule(measured)
    configured = policy.qwen3_5_4b_overhead_mib
    if configured == MEASURED_KEYWORD:
        return measured
    assert isinstance(configured, int)
    # The default budget is in whole MiB. Round a larger measurement up, never down.
    if (
        measured["calibrated"]
        and configured == DEFAULT_POLICY.qwen3_5_4b_overhead_mib
        and measured["bytes"] > configured * le.MIB
    ):
        budget = (measured["bytes"] + le.MIB - 1) // le.MIB * le.MIB
        source = f"{measured['source']}, округлено вверх до MiB"
        return {**measured, **le.size(budget, source, None)}
    if configured * le.MIB <= measured["bytes"]:
        note = (
            f"оверхед из конфигурации ({configured} MiB) не больше замера "
            f"({measured['bytes'] / le.MIB:.0f} MiB), взят замер"
        )
        both = "; ".join(filter(None, (measured["note"], note)))
        return {**measured, "note": both, "config_ignored": note}
    source = f"оверхед процесса {CALIBRATED_MODEL}: [admission] qwen3_5_4b_overhead_mib"
    if measured["legacy"]:
        source += " [legacy]"
    provenance = le.COMPUTED if measured["calibrated"] else le.APPROXIMATE
    return {**measured, **le.size(configured * le.MIB, source, None, provenance=provenance)}

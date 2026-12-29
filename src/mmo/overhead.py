"""One rule for the engine overhead, shared by `mmo estimate`, `mmo admit` and `mmo matrix`.

  1. The measurement comes from the runs in docs/research/llm-runs that name the model and
     cover the requested context and batch.
  2. The default budget rounds a covered measurement up to whole MiB.
  3. The configuration (`qwen3_5_4b_overhead_mib`) replaces it only when it is larger.
  4. `qwen3_5_4b_overhead_mib = "measured"` takes the measurement as it is.

  5. The measurement supports an ALLOW only for the artifact and the engine build it was made
     with (mmo.identity). On any other build it stays a guide for the size.

So a setting can make the answer more careful but never less. Only qwen3.5:4b has a setting.
Whether the value covers the request is decided by the measurement alone.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from mmo import identity
from mmo import llm_estimate as le
from mmo.config import DEFAULT_POLICY, MEASURED_KEYWORD, Policy

CALIBRATED_MODEL = "qwen3.5:4b"
CALIBRATION_KV_BITS = 16  # KV width in `weights_plus_kv_bytes` of the reports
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
# Runs stopped by WARN: docs/research/llm-runs/2026-12-28-9b-calibration.json and
# 2026-12-28-9b-calibration-rerun.json. `peak` is a lower bound of the process peak before the
# stop, never an overhead. A test keeps them equal to the reports.
INTERRUPTED_RUNS: tuple[dict[str, Any], ...] = tuple(
    {"model": "qwen3.5:9b", "engine": "mlx", "context_tokens": 4096, "batch": 1, "peak": peak,
     "status": "aborted_warn"}
    for peak in (6_917_609_136, 8_097_716_824, 11_880_536_712)
)


def _with_packaged_interruptions(measured: dict[str, Any], model_ref: str,
                                 requested: le.CalibrationProfile) -> dict[str, Any]:
    """The known interrupted runs count even when the reports are not installed.

    The reports hold the same runs, so the larger number wins and nothing is counted twice.
    """
    peaks = [run["peak"] for run in INTERRUPTED_RUNS
             if le.same_model(run["model"], model_ref)
             and le.CalibrationProfile.from_entry(run).matches(requested, risk=True)]
    if len(peaks) <= measured["interrupted_count"]:
        return measured
    if measured["bytes"] is None:
        return le._no_overhead(
            f"{le.OVERHEAD_REASON}; завершённых замеров нет, сведения о прерванных запусках "
            "взяты из пакета",
            measured["files_checked"], interrupted=peaks,
            profile_conflict=measured["profile_conflict"])
    known = measured["risk_peak_lower_bound_bytes"]
    return {**measured, "interrupted_count": len(peaks),
            "risk_peak_lower_bound_bytes": max(filter(None, (known, *peaks)))}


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
    observed: identity.Observed | None = None,
    kv_bits: int = CALIBRATION_KV_BITS,
) -> dict[str, Any]:
    """Size with `calibrated`, `note` and `identity`; bytes is None when nothing was measured.

    `observed` is what this Mac really has. Without it the measurement is only looked up: its
    identity stays unconfirmed, and mmo.verdict does not answer ALLOW.

    The overhead is the measured peak minus the weights and a cache of CALIBRATION_KV_BITS.
    With a smaller `kv_bits` the total would fall below that very peak, so it does not count
    as measured either.
    """
    given = le.CalibrationProfile(engine, engine_version, weights_id, prefill_block, mtp)
    found = _lookup(model_ref, context, batch, policy, given, runs_dir)
    if observed is None:
        return {**found, "identity": identity.unchecked()}
    # The observed build selects its own profile when the runs of several builds are on file.
    exact = replace(
        given,
        engine_version=engine_version or observed.engine_version,
        weights_id=weights_id or observed.weights_id,
    )
    if exact != given:
        narrowed = _lookup(model_ref, context, batch, policy, exact, runs_dir)
        if narrowed["calibrated"]:
            found = narrowed
    if found["profile"] is None:
        return {**found, "identity": identity.unchecked(identity.NO_PROFILE)}
    result = identity.check(le.CalibrationProfile(**found["profile"]), given, observed)
    if not found["calibrated"] or (result["confirmed"] and kv_bits >= CALIBRATION_KV_BITS):
        return {**found, "identity": result}
    # The number stays: it makes the size larger, so the answer more careful.
    note = (
        f"оверхед измерен при KV {CALIBRATION_KV_BITS} бит, для KV {kv_bits} бит замера нет"
        if result["confirmed"]
        else f"замер относится к другой сборке или она не подтверждена: {result['reason']}"
    )
    return {
        **found,
        "identity": result,
        "calibrated": False,
        "provenance": le.APPROXIMATE,
        "evidence_class": le.EVIDENCE_ADVISORY,
        "evidence_note": f"{note}; аналитический ориентир (advisory), не даёт ALLOW",
        "note": "; ".join(filter(None, (note, found["note"]))),
    }


def _lookup(
    model_ref: str,
    context: int,
    batch: int,
    policy: Policy,
    requested: le.CalibrationProfile,
    runs_dir: Path | None,
) -> dict[str, Any]:
    """The measurement for this profile joined with the configuration."""
    engine = requested.engine
    measured = le.calibrate_engine_overhead(
        runs_dir, model=model_ref, context_tokens=context, batch=batch, **vars(requested)
    )
    measured = _with_packaged_interruptions(measured, model_ref, requested)
    if le.normalize_model_ref(model_ref) != CALIBRATED_MODEL:
        return _enforce_legacy_rule(measured)
    if measured["bytes"] is None:
        # A missing report may use the packaged snapshot. Rejected evidence must stay rejected.
        any_engine = replace(requested, engine=None)
        if (
            measured["interrupted_count"]
            or measured["profile_conflict"]
            or not any(le.CalibrationProfile.from_entry(r).matches(any_engine)
                       for r in CALIBRATION_RUNS)
        ):
            return measured
        measured = _packaged_measurement(context, batch, engine, any_engine)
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

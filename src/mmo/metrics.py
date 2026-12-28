"""Memory accounting model, layers 0-5 (Memory-Metrics.md).

Pressure values belong to layer 3 only. Activity Monitor style estimates
(layer 5) are omitted because they have not been reconciled. Nothing here
converts a percent into bytes, sums RSS, or counts inactive pages as free.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mmo.envelope import metric, rfc3339, unknown
from mmo.parsers import (
    ParseError,
    parse_boottime,
    parse_int,
    parse_swapusage,
    parse_vm_stat,
)

# Builds whose tool output the parsers were checked against. 25G429 (26.7.4) was
# checked on live read-only output.
VERIFIED_BUILDS = frozenset({"25G342", "25G429", "25G450"})
# Assumption M1: calibrated residual tolerance range (min, max) in pages per build.
# A build that is not listed here stays UNKNOWN unless the configuration allows it with a
# report of three clean windows (mmo.os_build): then the same range applies.
CALIBRATED_RESIDUAL_RANGE = (100, 700)
RESIDUAL_TOLERANCE_PAGES: dict[str, tuple[int, int]] = {
    "25G342": CALIBRATED_RESIDUAL_RANGE,
    "25G429": CALIBRATED_RESIDUAL_RANGE,
    "25G450": CALIBRATED_RESIDUAL_RANGE,
}
# Hard inconsistency threshold: |residual| > 1% of usable_pages (~9960 pages on 16 GiB).
RESIDUAL_HARD_LIMIT_DIVISOR = 100
OUT_OF_RANGE_REJECT_COUNT = 3

PRESSURE_STATES = {1: "NORMAL", 2: "WARN", 4: "CRITICAL"}

LAYER1_PARTS = ("free", "speculative", "active", "inactive", "throttled", "wired",
                "compressor_occupied")
LAYER2_PARTS = ("file_backed", "anonymous", "purgeable", "compressor_stored")
DIAGNOSTIC_COUNTERS = {
    "compressions": "count",
    "decompressions": "count",
    "pageins": "pages",
    "swapins": "pages",
    "faults": "count",
    "purged": "pages",
}

SYSCTL_NAMES = (
    "hw.memsize",
    "hw.memsize_usable",
    "hw.pagesize",
    "kern.memorystatus_vm_pressure_level",
    "kern.memorystatus_level",
    "vm.swapusage",
    "kern.boottime",
)


@dataclass
class RawSnapshot:
    """Inputs for one snapshot. vm_counters may come from vm_stat or Mach."""

    timestamp: float
    sysctl: dict[str, str]
    vm_stat_text: str | None = None
    vm_counters: dict[str, int] | None = None  # alternative to vm_stat_text (Mach source)
    vm_page_size: int | None = None  # page size reported with vm_counters
    vm_source: str = "vm_stat"
    build: str | None = None
    boot_time: int | None = None  # overrides sysctl kern.boottime when set
    sys_footprint: dict[str, int] | None = None
    # Residual range for a build outside RESIDUAL_TOLERANCE_PAGES (mmo.os_build).
    tolerance: tuple[int, int] | None = None


def _m_pages(counters: dict[str, int], key: str, source: str, kind: str = "gauge") -> dict:
    if key in counters:
        return metric(counters[key], "pages", kind, source, "MEASURED")
    return unknown("pages", kind, source, f"{key} not reported by {source}")


def compute_snapshot(raw: RawSnapshot) -> dict[str, Any]:
    """Return one JSON-ready snapshot: timestamp, boot_time, levels 0-5 and consistency flags."""
    warnings: list[dict[str, str]] = []
    sysctl = raw.sysctl
    inconsistent = False

    # ---- counters and page size (invariant 5)
    counters: dict[str, int] = {}
    vm_page_size: int | None = None
    vm_source = raw.vm_source
    vm_error: str | None = None
    if raw.vm_counters is not None:
        counters = dict(raw.vm_counters)
        vm_page_size = raw.vm_page_size
    elif raw.vm_stat_text:
        try:
            parsed = parse_vm_stat(raw.vm_stat_text)
            counters, vm_page_size = parsed.counters, parsed.page_size
        except ParseError as exc:
            vm_error = str(exc)
    else:
        vm_error = "VM counters unavailable"
    src_vm = "vm_stat" if vm_source == "vm_stat" else "host_statistics64(HOST_VM_INFO64)"

    hw_page_size = parse_int(sysctl.get("hw.pagesize"))
    page_size: int | None
    page_size_m: dict
    if any(size is not None and size <= 0 for size in (hw_page_size, vm_page_size)):
        inconsistent = True
        page_size = None
        page_size_m = unknown("bytes", "gauge", "hw.pagesize|" + src_vm,
                              f"page size is not positive: hw.pagesize={hw_page_size}, "
                              f"{src_vm}={vm_page_size}")
    elif hw_page_size and vm_page_size and hw_page_size != vm_page_size:
        inconsistent = True
        page_size = None
        page_size_m = unknown("bytes", "gauge", "hw.pagesize|" + src_vm,
                              f"page size conflict: hw.pagesize={hw_page_size}, "
                              f"{src_vm}={vm_page_size}")
        warnings.append({"code": "page_size_conflict", "field": "levels.0.page_size",
                         "message": page_size_m["reason"]})
    elif hw_page_size or vm_page_size:
        page_size = hw_page_size or vm_page_size
        page_size_m = metric(page_size, "bytes", "gauge",
                             "sysctl hw.pagesize" if hw_page_size else f"{src_vm} header",
                             "MEASURED")
    else:
        page_size = None
        page_size_m = unknown("bytes", "gauge", "hw.pagesize", "page size unavailable")

    # ---- layer 0
    memsize = parse_int(sysctl.get("hw.memsize"))
    usable = parse_int(sysctl.get("hw.memsize_usable"))
    layer0: dict[str, Any] = {
        "memsize": metric(memsize, "bytes", "gauge", "sysctl hw.memsize", "MEASURED")
        if memsize is not None else unknown("bytes", "gauge", "sysctl hw.memsize", "unavailable"),
        "memsize_usable": metric(usable, "bytes", "gauge", "sysctl hw.memsize_usable", "MEASURED")
        if usable is not None
        else unknown("bytes", "gauge", "sysctl hw.memsize_usable", "unavailable"),
        "page_size": page_size_m,
    }
    if memsize is not None and usable is not None:
        layer0["reserved"] = metric(memsize - usable, "bytes", "gauge",
                                    "hw.memsize - hw.memsize_usable", "COMPUTED")
    else:
        layer0["reserved"] = unknown("bytes", "gauge", "hw.memsize - hw.memsize_usable",
                                     "a component is unavailable")
    usable_pages: int | None = None
    if usable is not None and usable <= 0:
        inconsistent = True
        layer0["usable_pages"] = unknown("pages", "gauge", "hw.memsize_usable / page_size",
                                         f"hw.memsize_usable is not positive: {usable}")
    elif usable is not None and page_size:
        if usable % page_size == 0:
            usable_pages = usable // page_size
            layer0["usable_pages"] = metric(usable_pages, "pages", "gauge",
                                            "hw.memsize_usable / page_size", "COMPUTED")
        else:
            inconsistent = True
            layer0["usable_pages"] = unknown("pages", "gauge", "hw.memsize_usable / page_size",
                                             "hw.memsize_usable is not a whole number of pages")
    else:
        layer0["usable_pages"] = unknown("pages", "gauge", "hw.memsize_usable / page_size",
                                         "a component is unavailable")
    fp = raw.sys_footprint or {}
    layer0["boot_carveout"] = (
        metric(fp["boot_carveout"], "bytes", "gauge", "footprint --sysFootprint (MB read as MiB)",
               "MEASURED")
        if "boot_carveout" in fp
        else unknown("bytes", "gauge", "footprint --sysFootprint",
                     "not collected for this snapshot")
    )

    # ---- layer 1 (invariants 2, 3)
    layer1: dict[str, Any] = {}
    for key in LAYER1_PARTS:
        layer1[key] = (_m_pages(counters, key, src_vm) if not vm_error
                       else unknown("pages", "gauge", src_vm, vm_error))
    missing = [k for k in LAYER1_PARTS if k not in counters]
    tolerance = RESIDUAL_TOLERANCE_PAGES.get(raw.build or "", raw.tolerance)
    reconciliation_reason: str | None = None
    out_of_range = False
    if missing or vm_error:
        layer1["sum"] = unknown("pages", "gauge", "sum of layer 1 parts",
                                "missing component: " + ", ".join(missing or ["all"]))
        layer1["residual"] = unknown("pages", "gauge", "usable_pages - sum",
                                     "sum unavailable")
        layer1["layer1_unexplained_pages"] = unknown(
            "pages", "gauge", "usable_pages - sum of layer 1 parts",
            "sum unavailable")
        reconciliation_reason = "a layer 1 component is missing"
    else:
        total = sum(counters[k] for k in LAYER1_PARTS)
        layer1["sum"] = metric(total, "pages", "gauge", "sum of layer 1 parts", "COMPUTED")
        if usable_pages is None:
            layer1["residual"] = unknown("pages", "gauge", "usable_pages - sum",
                                         "usable_pages unavailable")
            layer1["layer1_unexplained_pages"] = unknown(
                "pages", "gauge", "usable_pages - sum of layer 1 parts",
                "usable_pages unavailable")
            reconciliation_reason = "usable_pages unavailable"
        else:
            residual = usable_pages - total
            layer1["residual"] = metric(residual, "pages", "gauge", "usable_pages - sum",
                                        "COMPUTED")
            layer1["layer1_unexplained_pages"] = metric(
                residual, "pages", "gauge", "usable_pages - sum of layer 1 parts",
                "COMPUTED")
            if abs(residual) * RESIDUAL_HARD_LIMIT_DIVISOR > usable_pages:
                inconsistent = True
            elif tolerance is None:
                reconciliation_reason = f"no verified residual tolerance for build {raw.build}"
            elif not (tolerance[0] <= residual <= tolerance[1]):
                out_of_range = True
                warnings.append({
                    "code": "residual_out_of_range",
                    "field": "levels.1.residual",
                    "message": (
                        f"layer 1 residual {residual} pages is outside calibrated range "
                        f"{tolerance[0]}..{tolerance[1]}"
                    ),
                })
    # JSON v1: "tolerance" stays one integer for existing consumers (the upper bound);
    # the check itself uses the range in tolerance_min and tolerance_max.
    bounds = tolerance or (None, None)
    for key, bound, label in (("tolerance", bounds[1], "upper bound"),
                              ("tolerance_min", bounds[0], "lower bound"),
                              ("tolerance_max", bounds[1], "upper bound")):
        layer1[key] = (
            metric(bound, "pages", "gauge", f"assumption M1 (calibrated range, {label})",
                   "ASSUMED")
            if bound is not None
            else unknown("pages", "gauge", "assumption M1",
                         f"no verified tolerance for build {raw.build}")
        )
    if inconsistent:
        layer1["reconciliation"] = metric("INCONSISTENT", "category", "category",
                                          "layer 1 balance", "COMPUTED")
    elif reconciliation_reason:
        layer1["reconciliation"] = unknown("category", "category", "layer 1 balance",
                                           reconciliation_reason)
    elif out_of_range:
        layer1["reconciliation"] = metric("OUT_OF_RANGE", "category", "category",
                                          "layer 1 balance", "COMPUTED")
    else:
        layer1["reconciliation"] = metric("VALID", "category", "category",
                                          "layer 1 balance", "COMPUTED")
    if page_size and "free" in counters and "speculative" in counters:
        layer1["immediately_free"] = metric(
            (counters["free"] + counters["speculative"]) * page_size, "bytes", "gauge",
            "(free + speculative) * page_size", "COMPUTED")
    else:
        layer1["immediately_free"] = unknown("bytes", "gauge", "(free + speculative) * page_size",
                                             "a component is unavailable")

    # ---- layer 2 (overlapping properties; never added to layer 1)
    layer2: dict[str, Any] = {k: _m_pages(counters, k, src_vm) for k in LAYER2_PARTS}
    pageable_keys = ("active", "inactive", "speculative")
    if all(k in counters for k in pageable_keys + ("file_backed", "anonymous")):
        pageable = sum(counters[k] for k in pageable_keys)
        backing = counters["file_backed"] + counters["anonymous"]
        layer2["pageable_minus_backing"] = metric(
            pageable - backing, "pages", "gauge",
            "(active + inactive + speculative) - (file_backed + anonymous)", "COMPUTED")
        if pageable != backing:
            # Architecture review 2, M1: flag instead of silently ignoring.
            warnings.append({"code": "layer2_mismatch", "field": "levels.2",
                             "message": f"pageable {pageable} != file_backed + anonymous "
                                        f"{backing}"})
    else:
        layer2["pageable_minus_backing"] = unknown(
            "pages", "gauge", "(active + inactive + speculative) - (file_backed + anonymous)",
            "a component is unavailable")
    occupied = counters.get("compressor_occupied")
    stored = counters.get("compressor_stored")
    if occupied and stored is not None:
        layer2["compression_ratio"] = metric(round(stored / occupied, 6), "ratio", "gauge",
                                             "compressor_stored / compressor_occupied", "COMPUTED")
    else:
        layer2["compression_ratio"] = unknown(
            "ratio", "gauge", "compressor_stored / compressor_occupied",
            "compressor_occupied is zero" if occupied == 0 else "a component is unavailable")
    for key, label in (("file_backed", "file_backed_upper_bound"),
                       ("purgeable", "purgeable_upper_bound")):
        if page_size and key in counters:
            layer2[label] = metric(counters[key] * page_size, "bytes", "gauge",
                                   f"{key} * page_size (separate bound, never summed)", "COMPUTED")
        else:
            layer2[label] = unknown("bytes", "gauge", f"{key} * page_size",
                                    "a component is unavailable")

    # ---- layer 3 (pressure)
    level = parse_int(sysctl.get("kern.memorystatus_vm_pressure_level"))
    src_lvl = "sysctl kern.memorystatus_vm_pressure_level"
    if level is None:
        pressure_level = unknown("level", "category", src_lvl, "unavailable")
        pressure_state = unknown("category", "category", src_lvl, "unavailable")
    elif level in PRESSURE_STATES:
        pressure_level = metric(level, "level", "category", src_lvl, "MEASURED")
        pressure_state = metric(PRESSURE_STATES[level], "category", "category", src_lvl,
                                "COMPUTED")
    else:
        pressure_level = unknown("level", "category", src_lvl, f"unrecognised level code {level}")
        pressure_state = unknown("category", "category", src_lvl,
                                 f"unrecognised level code {level}")
    ms_level = parse_int(sysctl.get("kern.memorystatus_level"))
    layer3 = {
        "pressure_level": pressure_level,
        "pressure_state": pressure_state,
        # Invariant 4: percent only, never converted to bytes.
        "memorystatus_level": metric(ms_level, "percent", "gauge", "sysctl kern.memorystatus_level",
                                     "MEASURED")
        if ms_level is not None
        else unknown("percent", "gauge", "sysctl kern.memorystatus_level", "unavailable"),
    }

    # ---- layer 4 (dynamics)
    swap = parse_swapusage(sysctl.get("vm.swapusage"))
    layer4: dict[str, Any] = {
        "swap_used": metric(swap["used"], "bytes", "gauge",
                            "sysctl vm.swapusage (0.01M resolution)",
                            "MEASURED")
        if swap
        else unknown("bytes", "gauge", "sysctl vm.swapusage", "unavailable"),
        "pageouts": _m_pages(counters, "pageouts", src_vm, "counter") if not vm_error
        else unknown("pages", "counter", src_vm, vm_error),
        "swapouts": _m_pages(counters, "swapouts", src_vm, "counter") if not vm_error
        else unknown("pages", "counter", src_vm, vm_error),
        "diagnostics": {},
    }
    for key, unit in DIAGNOSTIC_COUNTERS.items():
        layer4["diagnostics"][key] = (
            metric(counters[key], unit, "counter", src_vm, "MEASURED")
            if key in counters
            else unknown(unit, "counter", src_vm, f"{key} not reported")
        )

    layer5 = {
        "omitted": True,
        "reason": "App Memory, Cached Files and Memory Used are omitted: no reconciliation with "
                  "Activity Monitor (Memory-Metrics.md, layer 5, invariant 8)",
    }

    boot_time = raw.boot_time if raw.boot_time is not None else parse_boottime(
        sysctl.get("kern.boottime"))
    sys_fp = (
        metric(fp["sys_footprint"], "bytes", "gauge", "footprint --sysFootprint (MB read as MiB)",
               "MEASURED")
        if "sys_footprint" in fp else None
    )
    return {
        "timestamp": rfc3339(raw.timestamp),
        "boot_time": boot_time,
        "levels": {"0": layer0, "1": layer1, "2": layer2, "3": layer3, "4": layer4, "5": layer5},
        "inconsistent_snapshot": inconsistent,
        "sys_footprint": sys_fp,
        "_warnings": warnings,
    }


def split_warnings(point: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Remove the internal '_warnings' key from a snapshot and return it separately."""
    point = dict(point)
    warnings = point.pop("_warnings", [])
    return point, warnings


REQUIRED_PATHS = (
    ("1", "reconciliation"),
    ("3", "pressure_level"),
    ("4", "swap_used"),
    ("4", "pageouts"),
    ("4", "swapouts"),
)

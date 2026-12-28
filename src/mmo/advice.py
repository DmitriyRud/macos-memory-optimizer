"""What to free when `mmo admit` answers DEFER or DENY: the missing memory and its consumers.

Advice only: nothing here closes, stops or unloads anything, the user decides. The missing
amount is a calculation. That closing a program returns its whole footprint is not proven
(docs/research/SUMMARY.md, 7.2), so no saving is promised.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from mmo import llm_estimate as le
from mmo.envelope import metric, unknown
from mmo.llm_fit import ModelSize
from mmo.parsers import ProcessRow
from mmo.services import is_remote_access

DEFAULT_CONSUMERS = 5
FOOTPRINT_SOURCE = "proc_pid_rusage ri_phys_footprint"
MISSING_SOURCE = "нужный объём − min(free + file_backed, usable − wired)"
RESERVE_PERCENT = round((1 - le.DEFAULT_BORDERLINE_RATIO) * 100)
SYSTEM_PREFIXES = ("/System/", "/usr/", "/bin/", "/sbin/", "/Library/Apple/")
NOT_SYSTEM = ("/usr/local/", "/System/Volumes/Data/")
PERMANENT_LIMITS = {"gpu_limit": "лимит GPU", "usable_memory": "вся доступная системе память"}
NOTES = [
    "mmo ничего не закрывает и не выгружает: решение и действие за пользователем.",
    "Возврат всего footprint после закрытия программы не доказан: общая и сжатая память "
    "может освободиться частично.",
]

ProcessesFn = Callable[[], Mapping[int, ProcessRow] | None]
FootprintFn = Callable[[int], tuple[int | None, str | None]]
PathFn = Callable[[int], str | None]


def program_of(path: str) -> tuple[str, bool]:
    """(name of the application or program, whether it is a part of macOS)."""
    parts = path.split("/")
    bundle = next((part for part in parts if part.endswith(".app")), None)
    system = (
        path.startswith(SYSTEM_PREFIXES)
        and not path.startswith(NOT_SYSTEM)
        and "/Applications/" not in path  # Safari, Mail and others are closed like any program
    )
    return (bundle.removesuffix(".app") if bundle else parts[-1]), system


def _group_metric(total: int, processes: int) -> dict[str, Any]:
    # Footprints of several processes may share pages, so their sum is only approximate.
    provenance = "MEASURED" if processes == 1 else "APPROXIMATE"
    return metric(total, "bytes", "gauge", FOOTPRINT_SOURCE, provenance)


def largest_consumers(
    read_processes: ProcessesFn,
    footprint_fn: FootprintFn,
    path_fn: PathFn,
    self_pid: int,
    limit: int = DEFAULT_CONSUMERS,
) -> dict[str, Any] | None:
    """Largest programs by footprint; helper processes are counted with their application.

    Parts of macOS are only summed: they must not be closed. None when `ps` failed.
    """
    before = read_processes()
    if before is None:
        return None
    footprints = {pid: footprint_fn(pid)[0] for pid in before if pid != self_pid}
    paths = {pid: path_fn(pid) for pid, value in footprints.items() if value is not None}
    after = read_processes() or {}
    groups: dict[str, dict[str, Any]] = {}
    system_bytes = system_count = covered = 0
    for pid, value in footprints.items():
        if value is None or pid not in after:
            continue
        if after[pid].start_epoch != before[pid].start_epoch:
            continue  # another process took this pid during the read
        covered += 1
        path = paths[pid]
        name, system = program_of(path) if path else (None, False)
        if system:
            system_bytes += value
            system_count += 1
            continue
        group = groups.setdefault(
            name or f"pid {pid}", {"name": name, "pids": [], "bytes": 0, "remote": False}
        )
        group["pids"].append(pid)
        group["remote"] |= is_remote_access("", path)
        group["bytes"] += value
    ranked = sorted(groups.values(), key=lambda g: (-g["bytes"], g["pids"][0]))
    return {
        "consumers": [
            {
                "name": group["name"],
                "pids": sorted(group["pids"]),
                "processes": len(group["pids"]),
                "footprint": _group_metric(group["bytes"], len(group["pids"])),
                "remote_access": group["remote"],
            }
            for group in ranked[:limit]
        ],
        "system_components": {
            "processes": system_count,
            "footprint": _group_metric(system_bytes, system_count),
        },
        "coverage": {"processes": len(footprints), "footprint_available": covered},
    }


def _permanent_limit(required: int, limits: dict[str, Any]) -> str | None:
    """The limit that stays exceeded (or tight) even when every program is closed."""
    for name, key in (("gpu_limit", "gpu_wired_limit_bytes"), ("usable_memory", "usable_bytes")):
        value = limits[key]
        if value is not None and required > value * le.DEFAULT_BORDERLINE_RATIO:
            return name
    return None


def _missing(needed: int, available: int, provenance: str) -> dict[str, Any]:
    value = max(0, needed - available)
    return metric(value, "bytes", "gauge", MISSING_SOURCE, provenance)


def _gib(value: int) -> str:
    return f"{value / le.GIB:.2f} GiB"


def missing_memory(
    model: ModelSize | None, limits: dict[str, Any], conditions: str
) -> dict[str, Any]:
    """How much memory is short: to hold the model at all, and to keep the 85% reserve."""
    size = None
    if model is not None:
        size = model.total if model.total["bytes"] is not None else model.lower_bound
    known = [limits.get(k) for k in ("free_plus_file_bytes", "non_wired_usable_bytes")]
    reason = None
    if size is None:
        reason = "модель не указана"
    elif size["bytes"] is None:
        reason = f"размер модели неизвестен: {size['reason']}"
    elif None in known:
        reason = limits.get("snapshot_reason") or "доступная память неизвестна"
    if reason is not None or size is None or model is None:
        gap = unknown("bytes", "gauge", MISSING_SOURCE, reason or "модель не указана")
        summary = f"недостающий объём неизвестен ({reason}); {conditions}"
        return {
            "summary": summary,
            "missing_to_fit": gap,
            "missing_to_allow": gap,
            "permanent_limit": None,
        }
    required, available = size["bytes"], min(v for v in known if v is not None)
    with_reserve = math.ceil(required / le.DEFAULT_BORDERLINE_RATIO)
    provenance = le.sum_provenance(size)
    to_fit = _missing(required, available, provenance)
    to_allow = _missing(with_reserve, available, provenance)
    permanent = _permanent_limit(required, limits)
    if permanent:
        key = "gpu_wired_limit_bytes" if permanent == "gpu_limit" else "usable_bytes"
        summary = (
            f"освобождение памяти не поможет: с запасом {RESERVE_PERCENT}% нужно "
            f"{_gib(with_reserve)}, а {PERMANENT_LIMITS[permanent]} — {_gib(limits[key])}"
        )
    elif to_allow["value"] == 0:
        summary = (
            f"по оценке места для модели достаточно; {conditions}, "
            "нужный для этого объём рассчитать нельзя"
        )
    else:
        summary = (
            f"не хватает {_gib(to_fit['value'])}, с запасом {RESERVE_PERCENT}% — "
            f"{_gib(to_allow['value'])}"
        )
    incomplete = model.total["bytes"] is None or model.overhead["bytes"] is None
    if incomplete and not permanent:
        summary += "; размер модели известен не полностью, реально нужно больше"
    return {
        "summary": summary,
        "missing_to_fit": to_fit,
        "missing_to_allow": to_allow,
        "permanent_limit": permanent,
    }


def build(missing: dict[str, Any], processes: dict[str, Any] | None) -> dict[str, Any]:
    """JSON-ready `data.free_memory` of `mmo admit`."""
    empty = {"consumers": [], "system_components": None, "coverage": None}
    return {**missing, **(processes or empty), "automatic": False, "notes": NOTES}


def text_lines(advice: dict[str, Any]) -> list[str]:
    lines = [f"что освободить: {advice['summary']}"]
    if advice["permanent_limit"]:
        return lines
    for item in advice["consumers"]:
        name = item["name"] or f"pid {item['pids'][0]}"
        count = f", процессов: {item['processes']}" if item["processes"] > 1 else ""
        size = f"{_gib(item['footprint']['value'])} [{item['footprint']['provenance']}]"
        remote = "; удалённый доступ: закрытие оборвёт сеанс" if item["remote_access"] else ""
        lines.append(f"  {name}: {size}{count}{remote}")
    if not advice["consumers"]:
        lines.append("  потребители памяти: UNKNOWN (footprint процессов недоступен)")
    lines.append("  закрывать программы нужно самому: mmo ничего не закрывает")
    return lines

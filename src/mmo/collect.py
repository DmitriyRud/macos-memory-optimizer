"""Live collection through the allowlisted Runner. No daemon, no archive.

measure/admission block in the foreground for the whole window (~600 s for
61 points at 10 s). Sample times follow an absolute schedule so a slow call
does not accumulate drift. The schedule runs on the monotonic clock: a correction of the
wall clock neither stretches the window nor fires the points in a burst. Timestamps of the
points stay wall-clock times.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mmo.metrics import SYSCTL_NAMES, RawSnapshot, compute_snapshot, split_warnings
from mmo.parsers import (
    parse_boottime,
    parse_sw_vers,
    parse_sys_footprint,
    parse_sysctl,
)
from mmo.runner import Runner

FOOTPRINT_INDICES = (0, 20, 40, 60)  # review item L2 / assumption T1 grid


@dataclass
class BuildInfo:
    product_version: str | None
    build: str | None


@dataclass
class Collector:
    runner: Runner
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic  # intervals only, never a timestamp
    warnings: list[dict[str, str]] = field(default_factory=list)
    tolerance: tuple[int, int] | None = None  # for a build allowed by the configuration

    def build_info(self) -> BuildInfo:
        res = self.runner.run(["sw_vers"])
        info = parse_sw_vers(res.stdout) if res.returncode == 0 else {}
        if not info.get("BuildVersion"):
            self.warnings.append({"code": "build_unknown", "field": "build",
                                  "message": "sw_vers did not report BuildVersion"})
        return BuildInfo(info.get("ProductVersion"), info.get("BuildVersion"))

    def sysctl(self, names: tuple[str, ...] = SYSCTL_NAMES) -> dict[str, str]:
        res = self.runner.run(["sysctl", *names])
        values = parse_sysctl(res.stdout)
        missing = [n for n in names if n not in values]
        if missing:
            self.warnings.append({"code": "sysctl_missing", "field": "sysctl",
                                  "message": "unavailable: " + ", ".join(missing)})
        return values

    def boot_time(self) -> int | None:
        return parse_boottime(self.sysctl(("kern.boottime",)).get("kern.boottime"))

    def sys_footprint(self) -> dict[str, int] | None:
        res = self.runner.run(["footprint", "--sysFootprint"])
        parsed = parse_sys_footprint(res.stdout) if res.returncode == 0 else None
        if parsed is None:
            self.warnings.append({"code": "sys_footprint_unavailable", "field": "sys_footprint",
                                  "message": "footprint --sysFootprint gave no usable result"})
        return parsed

    def raw_snapshot(self, build: str | None, with_footprint: bool = False) -> RawSnapshot:
        sysctl = self.sysctl()
        vm = self.runner.run(["vm_stat"])
        if vm.returncode != 0:
            self.warnings.append({"code": "vm_stat_failed", "field": "levels.1",
                                  "message": "vm_stat failed"})
        taken_at = self.clock()  # before footprint, so its latency does not skew the grid
        footprint = self.sys_footprint() if with_footprint else None
        return RawSnapshot(
            timestamp=taken_at,
            sysctl=sysctl,
            vm_stat_text=vm.stdout if vm.returncode == 0 else None,
            build=build,
            sys_footprint=footprint,
            tolerance=self.tolerance,
        )

    def snapshot(self, build: str | None, with_footprint: bool = False) -> dict[str, Any]:
        point, warns = split_warnings(compute_snapshot(self.raw_snapshot(build, with_footprint)))
        self.warnings.extend(warns)
        return point

    def series(self, build: str | None, count: int, interval_s: float) -> list[dict[str, Any]]:
        start = self.monotonic()
        points: list[dict[str, Any]] = []
        for i in range(count):
            target = start + i * interval_s
            delay = target - self.monotonic()
            if delay > 0:
                self.sleep(delay)
            points.append(self.snapshot(build, with_footprint=i in FOOTPRINT_INDICES))
        return points

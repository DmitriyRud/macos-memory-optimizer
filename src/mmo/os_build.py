"""May the memory admission trust the page accounting of this macOS build.

A build is trusted when it is in VERIFIED_BUILDS, or when both are true: the owner listed it in
`allowed_os_builds` and a saved report of `mmo calibrate-os` shows three clean windows in a
row. Otherwise it stays NEEDS_VERIFICATION and `admission` and `admit` never answer ALLOW.

This affects the memory admission only. The service plan stays read-only on every build outside
VERIFIED_BUILDS: clean windows say nothing about the output of launchctl.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mmo.admission import WINDOW_POINTS
from mmo.config import Policy
from mmo.envelope import metric_value, parse_rfc3339, validate_envelope
from mmo.history import DAILY_LOG_RE
from mmo.metrics import CALIBRATED_RESIDUAL_RANGE, RESIDUAL_TOLERANCE_PAGES, VERIFIED_BUILDS

VERIFIED = "VERIFIED"
ALLOWED_BY_CONFIG = "ALLOWED_BY_CONFIG"
READY = "READY"
NEEDS_VERIFICATION = "NEEDS_VERIFICATION"

COMMAND = "calibrate-os"
REQUIRED_CLEAN_WINDOWS = 3
# `collect` writes a point every 60 s by default. A longer pause ends the window; a point that
# is closer than the minimum comes from a second collector and is not an independent one.
MAX_GAP_S = 150.0
MIN_STEP_S = 5.0
MAX_EVIDENCE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class BuildStatus:
    build: str | None
    status: str
    reason: str
    tolerance: tuple[int, int] | None  # residual range for a build outside the verified table

    @property
    def trusted(self) -> bool:
        return self.status in (VERIFIED, ALLOWED_BY_CONFIG)

    def to_data(self) -> dict[str, Any]:
        return {"build": self.build, "status": self.status, "reason": self.reason}


# ------------------------------------------------------------------ history


@dataclass(frozen=True)
class Point:
    epoch: float
    timestamp: str
    boot_time: int
    residual: int | None
    clean: bool


def _point(record: Any, build: str) -> Point | None:
    """One history record of this build; None when it belongs to another build or is broken."""
    try:
        if record["profile"]["build"] != build:
            return None
        memory = record["memory"]
        stamp, boot = memory["timestamp"], memory["boot_time"]
        epoch = parse_rfc3339(stamp)
        residual = metric_value(memory["levels"]["1"]["residual"])
        inconsistent = memory["inconsistent_snapshot"]
    except (KeyError, TypeError, ValueError):
        return None
    if type(boot) is not int:
        return None
    low, high = CALIBRATED_RESIDUAL_RANGE
    clean = inconsistent is False and type(residual) is int and low <= residual <= high
    return Point(epoch, stamp, boot, residual, clean)


def read_points(log_dir: Path, build: str) -> tuple[list[Point], int]:
    """(points of this build in time order, number of unreadable lines). Read-only."""
    points, broken = [], 0
    for path in sorted(p for p in log_dir.iterdir() if DAILY_LOG_RE.match(p.name)):
        with open(path, "rb") as fh:
            for line in fh:
                try:
                    record = json.loads(line)
                except ValueError:
                    broken += 1
                    continue
                point = _point(record, build)
                if point is not None:
                    points.append(point)
    points.sort(key=lambda p: p.epoch)
    return points, broken


def _windows(points: list[Point], boot_tolerance_s: int) -> Iterator[list[Point]]:
    """Full windows of 61 points without a pause or a reboot, one after another."""
    window: list[Point] = []
    for point in points:
        if window:
            step = point.epoch - window[-1].epoch
            if step < MIN_STEP_S:
                continue
            if step > MAX_GAP_S or abs(point.boot_time - window[-1].boot_time) > boot_tolerance_s:
                window = []
        window.append(point)
        if len(window) == WINDOW_POINTS:
            yield window
            window = []


def _window_data(window: list[Point]) -> dict[str, Any]:
    residuals = [p.residual for p in window if p.residual is not None]
    dirty = sum(1 for p in window if not p.clean)
    return {
        "start": window[0].timestamp,
        "end": window[-1].timestamp,
        "points": len(window),
        "clean": dirty == 0,
        "points_out_of_range": dirty,
        "residual_min": min(residuals, default=None),
        "residual_max": max(residuals, default=None),
    }


def calibrate(log_dir: Path, build: str, boot_tolerance_s: int) -> dict[str, Any]:
    """JSON-ready `data` of `mmo calibrate-os`: counts clean windows, decides nothing else."""
    points, broken = read_points(log_dir, build)
    windows = [_window_data(w) for w in _windows(points, boot_tolerance_s)]
    streak = 0
    for window in windows:
        streak = streak + 1 if window["clean"] else 0
    ready = streak >= REQUIRED_CLEAN_WINDOWS
    status = VERIFIED if build in RESIDUAL_TOLERANCE_PAGES else (
        READY if ready else NEEDS_VERIFICATION)
    if status == VERIFIED:
        next_step = "сборка уже проверена, настройка не нужна"
    elif status == READY:
        next_step = (
            "сохраните этот вывод с --json в файл и добавьте строки из config в [admission] "
            "файла ~/.config/mmo/config.toml"
        )
    else:
        next_step = (
            f"нужно {REQUIRED_CLEAN_WINDOWS} чистых окна подряд, есть {streak}: продолжайте "
            "сбор истории командой mmo collect"
        )
    used = sum(w["points"] for w in windows)
    return {
        "build": build,
        "status": status,
        "required_clean_windows": REQUIRED_CLEAN_WINDOWS,
        "clean_windows": sum(1 for w in windows if w["clean"]),
        "dirty_windows": sum(1 for w in windows if not w["clean"]),
        "clean_streak": streak,
        "window_points": WINDOW_POINTS,
        "residual_range": list(CALIBRATED_RESIDUAL_RANGE),
        "points": len(points),
        "points_outside_windows": len(points) - used,
        "unreadable_lines": broken,
        "windows": windows,
        "next_step": next_step,
        "config": (f'allowed_os_builds = ["{build}"]\nos_calibration = "~/.config/mmo/'
                   f'os-{build}.json"') if status == READY else None,
    }


# ------------------------------------------------------------------ decision


def _evidence_problem(path: str, build: str) -> str | None:
    """Why the saved calibration report does not vouch for the build; None when it does."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_EVIDENCE_BYTES + 1)
        report = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_EVIDENCE_BYTES else None
    except OSError:
        return "файл os_calibration не читается"
    except ValueError:
        return "файл os_calibration не является JSON"
    if validate_envelope(report) or report["command"] != COMMAND or report["exit_code"] != 0 \
            or not isinstance(report["data"], dict):
        return "файл os_calibration не является успешным отчётом mmo calibrate-os --json"
    data = report["data"]
    if data.get("build") != build:
        return f"отчёт os_calibration относится к сборке {data.get('build')}"
    streak = data.get("clean_streak")
    if data.get("status") != READY or type(streak) is not int \
            or streak < REQUIRED_CLEAN_WINDOWS or data.get("window_points") != WINDOW_POINTS \
            or data.get("residual_range") != list(CALIBRATED_RESIDUAL_RANGE):
        return f"в отчёте os_calibration нет {REQUIRED_CLEAN_WINDOWS} чистых окон подряд"
    return None


def build_status(build: str | None, policy: Policy) -> BuildStatus:
    if build is None:
        return BuildStatus(None, NEEDS_VERIFICATION, "сборка macOS неизвестна", None)
    if build in VERIFIED_BUILDS and build in RESIDUAL_TOLERANCE_PAGES:
        return BuildStatus(build, VERIFIED, "сборка проверена", None)
    if build not in policy.allowed_os_builds:
        reason = "сборки нет в allowed_os_builds; сначала запустите mmo calibrate-os"
        return BuildStatus(build, NEEDS_VERIFICATION, reason, None)
    if policy.os_calibration is None:
        problem: str | None = "в конфигурации нет os_calibration с отчётом mmo calibrate-os"
    else:
        problem = _evidence_problem(policy.os_calibration, build)
    if problem is not None:
        return BuildStatus(build, NEEDS_VERIFICATION, problem, None)
    return BuildStatus(build, ALLOWED_BY_CONFIG,
                       f"конфигурация и {REQUIRED_CLEAN_WINDOWS} чистых окна подряд",
                       CALIBRATED_RESIDUAL_RANGE)

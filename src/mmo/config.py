"""User configuration of the admission window (TOML, read-only).

Source order: --policy FILE, then <HOME>/.config/mmo/config.toml, then the defaults
below. A wrong file is an error and never falls back to the defaults silently.

    [admission]
    pageouts_max_growth_pages = 0  # allowed growth per interval; 0: any growth is DEFER
    boot_time_tolerance_s = 5      # smaller shifts of kern.boottime are clock corrections
    qwen3_5_4b_overhead_mib = 2176 # peak of the qwen3.5:4b process above weights + KV cache
    allowed_os_builds = ["26A100"] # macOS builds outside the verified list
    os_calibration = "~/.config/mmo/os-26A100.json"  # their `mmo calibrate-os --json` report

A build in allowed_os_builds is trusted only together with its report (mmo.os_build).

Growth of swap.used and Swapouts is not configurable: it is part of the definition of
a false ALLOW (docs/decisions/owner-decisions.md).

The overhead is used for qwen3.5:4b only and never makes the answer less careful than the
measurement: it counts only when it is larger (mmo.overhead). "measured" takes the measurement
as it is. The default is the largest of four measured long prompts without the prompt cache
(2 280 718 200 bytes, 2.12 GiB) rounded up to a whole MiB:
docs/research/llm-runs/2026-12-26-calibration.md.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SECTION = "admission"
DEFAULT_LOCATION = Path(".config/mmo/config.toml")
MAX_CONFIG_BYTES = 64 * 1024
# A real reboot moves kern.boottime by the whole previous uptime, so 60 s is a safe cap.
BOUNDS = {
    "pageouts_max_growth_pages": (0, 100_000),
    "boot_time_tolerance_s": (0, 60),
    "qwen3_5_4b_overhead_mib": (0, 1024 * 1024),
}
MEASURED_KEYWORD = "measured"
BUILD_RE = re.compile(r"^\d{2}[A-Z]\d{1,5}[a-z]?$")
MAX_ALLOWED_BUILDS = 32


class ConfigError(ValueError):
    """The configuration file cannot be read or has a wrong key or value."""


@dataclass(frozen=True)
class Policy:
    pageouts_max_growth_pages: int = 0
    boot_time_tolerance_s: int = 5
    qwen3_5_4b_overhead_mib: int | str = 2176  # a number of MiB or MEASURED_KEYWORD
    allowed_os_builds: tuple[str, ...] = ()
    os_calibration: str | None = None
    source: str = "defaults"

    @property
    def relaxed(self) -> bool:
        """True when the window accepts more than the approved default does."""
        return self.pageouts_max_growth_pages > DEFAULT_POLICY.pageouts_max_growth_pages

    def to_data(self) -> dict[str, Any]:
        return {
            "pageouts_max_growth_pages": self.pageouts_max_growth_pages,
            "boot_time_tolerance_s": self.boot_time_tolerance_s,
            "qwen3_5_4b_overhead_mib": self.qwen3_5_4b_overhead_mib,
            "allowed_os_builds": list(self.allowed_os_builds),
            "os_calibration": self.os_calibration,
            "source": self.source,
        }


DEFAULT_POLICY = Policy()


def valid_build(value: object) -> bool:
    return isinstance(value, str) and bool(BUILD_RE.match(value))


def _value(key: str, value: Any, home: str | None) -> Any:
    """The checked value of one key; ConfigError when it is unknown or wrong."""
    if key == "allowed_os_builds":
        if not isinstance(value, list) or len(value) > MAX_ALLOWED_BUILDS \
                or not all(valid_build(v) for v in value):
            raise ConfigError(f"{SECTION}.{key} must be a list of macOS builds such as \"26A100\"")
        return tuple(value)
    if key == "os_calibration":
        if not isinstance(value, str) or not value:
            raise ConfigError(f"{SECTION}.{key} must be a path to a saved calibrate-os report")
        return f"{home}/{value[2:]}" if home and value.startswith("~/") else value
    if key == "qwen3_5_4b_overhead_mib" and value == MEASURED_KEYWORD:
        return value
    if key not in BOUNDS:
        raise ConfigError(f"unknown configuration key {SECTION}.{key}")
    low, high = BOUNDS[key]
    if type(value) is not int or not low <= value <= high:
        raise ConfigError(f"{SECTION}.{key} must be an integer from {low} to {high}")
    return value


def _parse(raw: bytes, home: str | None) -> dict[str, Any]:
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ConfigError("configuration is not valid UTF-8 TOML") from None
    unknown = set(data) - {SECTION}
    section = data.get(SECTION, {})
    if unknown or not isinstance(section, dict):
        raise ConfigError(f"configuration may contain only the [{SECTION}] section")
    return {key: _value(key, value, home) for key, value in section.items()}


def load_policy(path: str | None, home: str | None) -> Policy:
    if path is not None:
        source = Path(path)
    elif home and (Path(home) / DEFAULT_LOCATION).is_file():
        source = Path(home) / DEFAULT_LOCATION
    else:
        return DEFAULT_POLICY
    try:
        with open(source, "rb") as fh:
            raw = fh.read(MAX_CONFIG_BYTES + 1)
    except OSError:
        raise ConfigError("configuration file cannot be read") from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise ConfigError("configuration file is too large")
    return Policy(**_parse(raw, home), source=str(source))

"""User configuration of the admission window (TOML, read-only).

Source order: --policy FILE, then <HOME>/.config/mmo/config.toml, then the defaults
below. A wrong file is an error and never falls back to the defaults silently.

    [admission]
    pageouts_max_growth_pages = 0  # allowed growth per interval; 0: any growth is DEFER
    boot_time_tolerance_s = 5      # smaller shifts of kern.boottime are clock corrections
    qwen3_5_4b_overhead_mib = 2176 # peak of the qwen3.5:4b process above weights + KV cache

Growth of swap.used and Swapouts is not configurable: it is part of the definition of
a false ALLOW (docs/decisions/owner-decisions.md).

The overhead is used by `mmo admit` for qwen3.5:4b only. The default is the largest of four
measured long prompts without the prompt cache (2 280 718 200 bytes, 2.12 GiB) rounded up to
a whole MiB: docs/research/llm-runs/2026-12-26-calibration.md.
"""

from __future__ import annotations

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


class ConfigError(ValueError):
    """The configuration file cannot be read or has a wrong key or value."""


@dataclass(frozen=True)
class Policy:
    pageouts_max_growth_pages: int = 0
    boot_time_tolerance_s: int = 5
    qwen3_5_4b_overhead_mib: int = 2176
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
            "source": self.source,
        }


DEFAULT_POLICY = Policy()


def _parse(raw: bytes) -> dict[str, int]:
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ConfigError("configuration is not valid UTF-8 TOML") from None
    unknown = set(data) - {SECTION}
    section = data.get(SECTION, {})
    if unknown or not isinstance(section, dict):
        raise ConfigError(f"configuration may contain only the [{SECTION}] section")
    for key, value in section.items():
        if key not in BOUNDS:
            raise ConfigError(f"unknown configuration key {SECTION}.{key}")
        low, high = BOUNDS[key]
        if type(value) is not int or not low <= value <= high:
            raise ConfigError(f"{SECTION}.{key} must be an integer from {low} to {high}")
    return section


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
    return Policy(**_parse(raw), source=str(source))

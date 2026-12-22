"""Parsers for the text output of read-only macOS tools.

Formats were checked against saved output of build 25G342 (docs/research) and
live read-only output of build 25G429.
Parsers never guess: an unrecognised layout raises ParseError or reports the
result as incomplete, so callers can mark the value UNKNOWN.
"""

from __future__ import annotations

import calendar
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

MIB = 1024 * 1024


class ParseError(ValueError):
    pass


# ---------------------------------------------------------------- sysctl


def parse_sysctl(text: str) -> dict[str, str]:
    """Parse 'name: value' lines from `sysctl name ...`."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+): (.*)$", line.strip())
        if match:
            out[match.group(1)] = match.group(2).strip()
    return out


def parse_int(text: str | None) -> int | None:
    if text is None:
        return None
    text = text.strip()
    return int(text) if re.fullmatch(r"-?\d+", text) else None


def parse_boottime(text: str | None) -> int | None:
    """kern.boottime: '{ sec = 1797590667, usec = 133981 } Fri Dec 18 ...' -> seconds."""
    if not text:
        return None
    match = re.search(r"sec = (\d+)", text)
    return int(match.group(1)) if match else None


_SWAP_UNITS = {"K": 1024, "M": MIB, "G": 1024 * MIB, "T": 1024 * 1024 * MIB}


def parse_swapusage(text: str | None) -> dict[str, int] | None:
    """vm.swapusage: 'total = 2048.00M  used = 1352.25M  free = 695.75M' -> bytes."""
    if not text:
        return None
    out: dict[str, int] = {}
    for name, number, unit in re.findall(r"(total|used|free) = ([\d.]+)([KMGT])", text):
        out[name] = round(float(number) * _SWAP_UNITS[unit])
    return out if "used" in out else None


# ---------------------------------------------------------------- vm_stat

VM_STAT_KEYS = {
    "Pages free": "free",
    "Pages active": "active",
    "Pages inactive": "inactive",
    "Pages speculative": "speculative",
    "Pages throttled": "throttled",
    "Pages wired down": "wired",
    "Pages purgeable": "purgeable",
    "Translation faults": "faults",
    "Pages copy-on-write": "copy_on_write",
    "Pages zero filled": "zero_filled",
    "Pages reactivated": "reactivated",
    "Pages purged": "purged",
    "File-backed pages": "file_backed",
    "Anonymous pages": "anonymous",
    "Pages stored in compressor": "compressor_stored",
    "Pages occupied by compressor": "compressor_occupied",
    "Decompressions": "decompressions",
    "Compressions": "compressions",
    "Pageins": "pageins",
    "Pageouts": "pageouts",
    "Swapins": "swapins",
    "Swapouts": "swapouts",
}


@dataclass
class VmStat:
    page_size: int
    counters: dict[str, int]
    unrecognised: list[str] = field(default_factory=list)


def parse_vm_stat(text: str) -> VmStat:
    header = re.search(r"Mach Virtual Memory Statistics: \(page size of (\d+) bytes\)", text)
    if not header:
        raise ParseError("vm_stat header with page size not found")
    counters: dict[str, int] = {}
    unrecognised: list[str] = []
    for line in text[header.end():].splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r'^"?([^":]+?)"?:\s+(\d+)\.?$', line)
        if match and match.group(1) in VM_STAT_KEYS:
            counters[VM_STAT_KEYS[match.group(1)]] = int(match.group(2))
        else:
            unrecognised.append(line)
    if not counters:
        raise ParseError("vm_stat contained no counters")
    return VmStat(int(header.group(1)), counters, unrecognised)


def counters_from_mach(vm64: dict[str, int]) -> dict[str, int]:
    """Normalise HOST_VM_INFO64 field names to the vm_stat keys used by the model.

    Mach free_count includes speculative pages; vm_stat's "Pages free" does not
    (Memory-Metrics.md, layer 1). The subtraction happens here, once.
    """
    mapping = {
        "active_count": "active",
        "inactive_count": "inactive",
        "speculative_count": "speculative",
        "throttled_count": "throttled",
        "wire_count": "wired",
        "purgeable_count": "purgeable",
        "external_page_count": "file_backed",
        "internal_page_count": "anonymous",
        "total_uncompressed_pages_in_compressor": "compressor_stored",
        "compressor_page_count": "compressor_occupied",
        "pageouts": "pageouts",
        "swapouts": "swapouts",
        "pageins": "pageins",
        "swapins": "swapins",
        "compressions": "compressions",
        "decompressions": "decompressions",
        "faults": "faults",
        "purges": "purged",
    }
    out = {dst: int(vm64[src]) for src, dst in mapping.items() if src in vm64}
    if "free_count" in vm64 and "speculative_count" in vm64:
        out["free"] = int(vm64["free_count"]) - int(vm64["speculative_count"])
    return out


# ---------------------------------------------------------------- sw_vers / footprint


def parse_sw_vers(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^(ProductName|ProductVersion|BuildVersion):\s+(\S.*)$", line.strip())
        if match:
            out[match.group(1)] = match.group(2).strip()
    return out


def parse_sys_footprint(text: str) -> dict[str, int] | None:
    """`footprint --sysFootprint` -> bytes. The tool's 'MB' is read as MiB (2^20).

    VERIFICATION.md section 6 confirms this reading (1801 MB = 1.76 GiB).
    """
    out: dict[str, int] = {}
    for name in ("boot_carveout", "sys_wired", "sys_unwired", "sys_footprint"):
        match = re.search(rf"{name}:\s+(\d+)\s+MB", text)
        if match:
            out[name] = int(match.group(1)) * MIB
    return out if "sys_footprint" in out else None


# ---------------------------------------------------------------- launchctl


@dataclass
class OverrideTable:
    entries: dict[str, str]  # label -> EXPLICIT_ENABLED | EXPLICIT_DISABLED
    complete: bool


def parse_print_disabled(text: str) -> OverrideTable:
    """`launchctl print-disabled <domain>`; complete only if the block opens and closes cleanly."""
    entries: dict[str, str] = {}
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.strip() == "disabled services = {"), None)
    if start is None:
        return OverrideTable({}, False)
    complete = False
    for line in lines[start + 1:]:
        stripped = line.strip()
        if stripped == "}":
            complete = True
            break
        match = re.match(r'^"(.+)" => (enabled|disabled)$', stripped)
        if not match:
            return OverrideTable(entries, False)
        label, state = match.groups()
        if label in entries:  # duplicate key: contradictory input
            return OverrideTable(entries, False)
        entries[label] = "EXPLICIT_ENABLED" if state == "enabled" else "EXPLICIT_DISABLED"
    return OverrideTable(entries, complete)


@dataclass
class DomainServices:
    services: dict[str, int | None]  # label -> pid (None when not running)
    complete: bool


def parse_print_domain(text: str) -> DomainServices:
    """`launchctl print <domain>`: the 'services = {' table of 'PID  STATUS  LABEL' rows."""
    services: dict[str, int | None] = {}
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.strip() == "services = {"), None)
    if start is None:
        return DomainServices({}, False)
    for line in lines[start + 1:]:
        stripped = line.strip()
        if stripped == "}":
            return DomainServices(services, True)
        match = re.match(r"^(-|\d+)\s+(\S+)\s+(\S+)$", stripped)
        if not match:
            return DomainServices(services, False)
        pid_text, _status, label = match.groups()
        pid = int(pid_text) if pid_text.isdigit() and int(pid_text) > 0 else None
        services[label] = pid
    return DomainServices(services, False)


# ---------------------------------------------------------------- ps / codesign

_LSTART_RE = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\w{3} \w{3}\s+\d{1,2} \d\d:\d\d:\d\d \d{4})\s*$")


def _local_to_epoch(text: str) -> float:
    return time.mktime(time.strptime(" ".join(text.split()), "%a %b %d %H:%M:%S %Y"))


@dataclass(frozen=True)
class ProcessRow:
    pid: int
    rss_bytes: int
    start_epoch: float


def parse_ps(text: str, to_epoch: Callable[[str], float] = _local_to_epoch
             ) -> dict[int, ProcessRow]:
    """`ps -axo pid=,rss=,lstart=` (C locale). RSS is in KiB."""
    rows: dict[int, ProcessRow] = {}
    for line in text.splitlines():
        match = _LSTART_RE.match(line)
        if match:
            pid = int(match.group(1))
            rows[pid] = ProcessRow(pid, int(match.group(2)) * 1024, to_epoch(match.group(3)))
    return rows


def utc_lstart_to_epoch(text: str) -> float:
    """Test helper: interpret an lstart string as UTC (deterministic across time zones)."""
    return float(calendar.timegm(time.strptime(" ".join(text.split()), "%a %b %d %H:%M:%S %Y")))


@dataclass(frozen=True)
class Signature:
    team_id: str | None
    platform_binary: bool | None
    error: str | None = None


def parse_codesign(text: str, returncode: int) -> Signature:
    """`codesign -dvvv <path>` prints to stderr; a failure leaves the signature unknown."""
    if returncode != 0:
        return Signature(None, None, "codesign could not read the signature")
    team = re.search(r"^TeamIdentifier=(.+)$", text, re.MULTILINE)
    team_id = team.group(1).strip() if team else None
    if team_id == "not set":
        team_id = None
    platform = re.search(r"^Platform identifier=\d+", text, re.MULTILINE) is not None
    if team is None and not platform:
        return Signature(None, None, "codesign output not recognised")
    return Signature(team_id, platform)


# ---------------------------------------------------------------- research series files


@dataclass
class SeriesSample:
    index: int
    timestamp: float | None
    sysctl: dict[str, str]
    vm_stat_text: str | None
    load_1m: float | None


_SAMPLE_A = re.compile(r"^=== SAMPLE (\d+) \| TS=(\S+) \| EPOCH=(\d+) ===$")
_SAMPLE_B = re.compile(r"^===== SAMPLE (\d+) =====$")


def _section(lines: list[str], names: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    inside = False
    for line in lines:
        header = re.match(r"^--- ?(.+?) ?---$", line.strip())
        if header:
            inside = header.group(1).strip().lower() in names
            continue
        if inside:
            out.append(line)
    return out


def parse_series_file(text: str) -> list[SeriesSample]:
    """Parse the two `series_10s.txt` layouts saved under docs/research.

    These historical series carry no per-point boot_time; callers must not
    invent one (Testing-Strategy.md, M2 checks).
    """
    blocks: list[tuple[int, float | None, list[str]]] = []
    current: tuple[int, float | None, list[str]] | None = None
    for line in text.splitlines():
        a = _SAMPLE_A.match(line.strip())
        b = _SAMPLE_B.match(line.strip())
        if a or b:
            if current:
                blocks.append(current)
            if a:
                current = (int(a.group(1)), float(a.group(3)), [])
            else:
                assert b is not None
                current = (int(b.group(1)), None, [])
            continue
        if current is None:
            continue
        utc = re.match(r"^UTC: (\S+Z)$", line.strip())
        if utc and current[1] is None:
            ts = calendar.timegm(time.strptime(utc.group(1), "%Y-%m-%dT%H:%M:%SZ"))
            current = (current[0], float(ts), current[2])
            continue
        current[2].append(line)
    if current:
        blocks.append(current)

    samples: list[SeriesSample] = []
    for index, ts, lines in blocks:
        sysctl = parse_sysctl("\n".join(_section(lines, ("sysctl",))))
        vm_lines = _section(lines, ("vm_stat",))
        load = None
        loadavg = sysctl.get("vm.loadavg")
        if loadavg:
            match = re.search(r"\{\s*([\d.]+)", loadavg)
            load = float(match.group(1)) if match else None
        samples.append(
            SeriesSample(index, ts, sysctl, "\n".join(vm_lines) if vm_lines else None, load)
        )
    return samples

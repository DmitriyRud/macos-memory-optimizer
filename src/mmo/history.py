"""Foreground JSON Lines history collector, daily log rotation and the journal of changes.

This is the only module in the package that writes files, and it writes strictly inside the
user-supplied --log-dir or to the user-supplied --journal file and the lock file next to it,
all outside the repository.
The files are readable by their owner only (Safety-Policy.md: local report files have mode
0600).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import platform
import re
import resource
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from mmo.collect import Collector
from mmo.envelope import SCHEMA_VERSION, metric_value, rfc3339, unknown
from mmo.metrics import VERIFIED_BUILDS
from mmo.parsers import ProcessRow
from mmo.redact import Redactor

DAILY_LOG_RE = re.compile(r"^mmo-(\d{8})\.jsonl$")
DEFAULT_INTERVAL_S = 60.0
DEFAULT_TOP_PROCESSES = 15
DEFAULT_KEEP_DAYS = 14
LOG_FILE_MODE = 0o600
# One lock for all journals of a directory. The file stays: deleting it would race.
CHANGE_LOCK_NAME = ".mmo-changes.lock"
SHORT_MASK = "****"
TOKEN_MASK_EDGE = 4
TRANSACTION_ID_LEN = 16


def mask_token(token: str) -> str:
    """Mask a confirmation token for journal storage: first 4 + '…' + last 4, or '****' if <= 8."""
    if len(token) <= TOKEN_MASK_EDGE * 2:
        return SHORT_MASK
    return f"{token[:TOKEN_MASK_EDGE]}\u2026{token[-TOKEN_MASK_EDGE:]}"


def transaction_id(token: str) -> str:
    """Stable non-secret identifier for linking journal phases (16-char SHA-256 prefix)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:TRANSACTION_ID_LEN]


class LogWriteError(OSError):
    """Unrecoverable error while writing or rotating history logs."""


class JournalBusy(Exception):
    """Another process is applying or rolling back a plan with a journal in this directory."""


def repo_root() -> Path:
    """Return the repository root (parent of src/mmo)."""
    return Path(__file__).resolve().parents[2]


def is_inside_repo(log_dir: Path, root: Path | None = None) -> bool:
    """Return True if log_dir resolves to root or any path inside root."""
    base = (root or repo_root()).resolve()
    target = log_dir.expanduser().resolve()
    try:
        target.relative_to(base)
        return True
    except ValueError:
        return False


def iso8601_local(epoch: float) -> str:
    """Local ISO 8601 timestamp with millisecond precision and timezone offset."""
    millis = round(epoch * 1000)
    dt = datetime.fromtimestamp(millis // 1000).astimezone()
    tz = dt.strftime("%z")
    tz_fmt = f"{tz[:3]}:{tz[3:]}" if len(tz) == 5 else tz
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + f".{millis % 1000:03d}{tz_fmt}"


def local_day_stamp(epoch: float) -> str:
    """Local YYYYMMDD string for daily log file naming."""
    return datetime.fromtimestamp(epoch).astimezone().strftime("%Y%m%d")


def self_resource_usage(
    self_pid: int,
    footprint_fn: Callable[[int], tuple[int | None, str | None]],
) -> dict[str, Any]:
    """Return the collector's own RSS, footprint and CPU time."""
    ru = resource.getrusage(resource.RUSAGE_SELF)
    # On macOS (darwin) ru_maxrss is in bytes; on Linux it is in KiB.
    rss_bytes = int(ru.ru_maxrss) if sys.platform == "darwin" else int(ru.ru_maxrss) * 1024
    fp_val, fp_err = footprint_fn(self_pid)
    return {
        "pid": self_pid,
        "rss_bytes": rss_bytes,
        "footprint_bytes": fp_val,
        "footprint_error": fp_err,
        "cpu_user_s": round(float(ru.ru_utime), 6),
        "cpu_system_s": round(float(ru.ru_stime), 6),
    }


def build_profile_block(col: Collector, info: Any) -> dict[str, Any]:
    """Static machine/OS profile block for a history record."""
    hw = col.sysctl(("hw.model", "hw.ncpu"))
    cpu_count: int | None = None
    if "hw.ncpu" in hw and hw["hw.ncpu"].isdigit():
        cpu_count = int(hw["hw.ncpu"])
    else:
        cpu_count = os.cpu_count()
    return {
        "os_version": info.product_version,
        "build": info.build,
        "build_verified": info.build in VERIFIED_BUILDS,
        "arch": platform.machine() or None,
        "model_name": hw.get("hw.model"),
        "cpu_count": cpu_count,
    }


def build_top_processes(
    before: dict[int, ProcessRow] | None,
    after: dict[int, ProcessRow] | None,
    footprint_fn: Callable[[int], tuple[int | None, str | None]],
    self_pid: int,
    top_n: int,
) -> dict[str, Any]:
    """Return top N processes by footprint (falling back to RSS) plus coverage."""
    if before is None:
        return {
            "top": [],
            "limit": top_n,
            "coverage": {"processes": 0, "footprint_available": 0, "percent": 0.0},
            "unavailable": True,
        }
    after_map = after or {}
    items: list[dict[str, Any]] = []
    covered = 0
    for pid, row in before.items():
        val, err = footprint_fn(pid)
        same = pid in after_map and after_map[pid].start_epoch == row.start_epoch
        if val is not None and same:
            fp_bytes: int | None = int(val)
            fp_err: str | None = None
            covered += 1
        else:
            fp_bytes = None
            fp_err = err or ("process instance changed" if not same else "unavailable")
        items.append({
            "pid": pid,
            "start": rfc3339(row.start_epoch),
            "footprint_bytes": fp_bytes,
            "footprint_error": fp_err,
            "rss_bytes": row.rss_bytes,
            "self": pid == self_pid,
        })
    items.sort(
        key=lambda x: (
            x["footprint_bytes"] if x["footprint_bytes"] is not None else -1,
            x["rss_bytes"],
            -x["pid"],
        ),
        reverse=True,
    )
    total = len(items)
    pct = round(100.0 * covered / total, 2) if total else 0.0
    return {
        "top": items[:top_n],
        "limit": top_n,
        "coverage": {
            "processes": total,
            "footprint_available": covered,
            "percent": pct,
        },
    }


def summarize_services(domain_records: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Aggregate service counts per domain and per state (no full service list)."""
    by_domain: dict[str, dict[str, Any]] = {}
    total = 0
    for domain, records in domain_records.items():
        loaded_counts: dict[str, int] = {}
        running_counts: dict[str, int] = {}
        protection_counts: dict[str, int] = {}
        for rec in records:
            loaded_key = str(rec.get("loaded", "UNKNOWN"))
            loaded_counts[loaded_key] = loaded_counts.get(loaded_key, 0) + 1
            run_state = str(rec.get("running", {}).get("state", "UNKNOWN"))
            running_counts[run_state] = running_counts.get(run_state, 0) + 1
            prot_cls = str(rec.get("protection", {}).get("class", "UNKNOWN"))
            protection_counts[prot_cls] = protection_counts.get(prot_cls, 0) + 1
        by_domain[domain] = {
            "total": len(records),
            "loaded": loaded_counts,
            "running": running_counts,
            "protection": protection_counts,
        }
        total += len(records)
    return {"total": total, "by_domain": by_domain}


def memory_payload_from_point(point: dict[str, Any]) -> dict[str, Any]:
    """Format a Collector.snapshot() result for a history record."""
    return {
        "timestamp": point["timestamp"],
        "boot_time": point["boot_time"],
        "levels": point["levels"],
        "inconsistent_snapshot": point["inconsistent_snapshot"],
        "sys_footprint": point["sys_footprint"] or unknown(
            "bytes", "gauge", "footprint --sysFootprint", "unavailable"),
    }


def _open_private(path: str, flags: int) -> int:
    """Opener for open(): a new file gets 0600, an older wider one is tightened first."""
    fd = os.open(path, flags, LOG_FILE_MODE)
    try:
        os.fchmod(fd, LOG_FILE_MODE)
    except OSError:
        os.close(fd)
        raise
    return fd


class LogWriter:
    """Appends redacted JSON Lines records to daily files in log_dir and rotates old files."""

    def __init__(self, log_dir: Path, keep_days: int = DEFAULT_KEEP_DAYS,
                 redactor: Redactor | None = None) -> None:
        self.log_dir = log_dir.expanduser().resolve()
        self.keep_days = keep_days
        self.redactor = redactor or Redactor.from_environment()
        self.written_files: set[Path] = set()
        self.deleted_files: list[Path] = []

    def ensure_dir(self) -> None:
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise LogWriteError(f"cannot create log directory: {exc.strerror or exc}") from exc

    def daily_path(self, epoch: float) -> Path:
        return self.log_dir / f"mmo-{local_day_stamp(epoch)}.jsonl"

    def write_record(self, record: dict[str, Any], epoch: float) -> Path:
        self.ensure_dir()
        clean = self.redactor.tree(record)
        line = json.dumps(clean, ensure_ascii=False, allow_nan=False) + "\n"
        path = self.daily_path(epoch)
        try:
            with open(path, "a", encoding="utf-8", opener=_open_private) as fh:
                fh.write(line)
                fh.flush()
        except OSError as exc:
            raise LogWriteError(f"cannot write log record: {exc.strerror or exc}") from exc
        self.written_files.add(path)
        self.rotate()
        return path

    def rotate(self) -> list[Path]:
        """Keep at most keep_days newest mmo-YYYYMMDD.jsonl files in log_dir only."""
        try:
            entries = list(self.log_dir.iterdir())
        except OSError as exc:
            raise LogWriteError(f"cannot list log directory: {exc.strerror or exc}") from exc
        daily: list[tuple[str, Path]] = []
        for entry in entries:
            if not entry.is_file():
                continue
            match = DAILY_LOG_RE.match(entry.name)
            if match:
                daily.append((match.group(1), entry))
        daily.sort(key=lambda item: item[0])
        removed: list[Path] = []
        excess = len(daily) - self.keep_days
        if excess > 0:
            for _, old_path in daily[:excess]:
                try:
                    old_path.unlink()
                except OSError as exc:
                    raise LogWriteError(
                        f"cannot remove old log file: {exc.strerror or exc}") from exc
                removed.append(old_path)
                self.deleted_files.append(old_path)
        return removed


class ChangeJournal:
    """Append-only JSON Lines journal of the changes made by mmo itself (never rotated).

    A record reaches the disk (fsync) before the change it announces. Labels are redacted like
    in every other output; a rollback finds its job by the hash of the full label.
    """

    def __init__(self, path: Path, redactor: Redactor) -> None:
        self.path = path.expanduser().resolve()
        self.redactor = redactor

    @contextmanager
    def lock(self) -> Iterator[None]:
        """Hold the directory of the journal for one whole change, from the check of the token
        to the last record. Never waits: a preview confirmed before another change is stale.

        The kernel drops the lock with the process, so a crash leaves nothing to clean up.
        """
        path = self.path.parent / CHANGE_LOCK_NAME
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = _open_private(str(path), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW)
        except OSError as exc:
            raise LogWriteError(f"cannot lock the journal: {exc.strerror or exc}") from exc
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise JournalBusy("another change is in progress") from None
            except OSError as exc:
                raise LogWriteError(f"cannot lock the journal: {exc.strerror or exc}") from exc
            yield
        finally:
            os.close(fd)

    def append(self, record: dict[str, Any]) -> None:
        out = {"schema_version": SCHEMA_VERSION, **record}
        raw_tx = out.get("transaction")
        if isinstance(raw_tx, str):
            out["transaction"] = mask_token(raw_tx)
            if "transaction_id" not in out:
                out["transaction_id"] = transaction_id(raw_tx)
        clean = self.redactor.tree(out)
        line = json.dumps(clean, ensure_ascii=False, allow_nan=False) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a+b", opener=_open_private) as fh:
                if fh.seek(0, os.SEEK_END) > 0:
                    fh.seek(-1, os.SEEK_END)
                    if fh.read(1) != b"\n":  # a torn last line must not swallow this record
                        fh.write(b"\n")
                fh.write(line.encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            raise LogWriteError(f"cannot write the journal: {exc.strerror or exc}") from exc

    def read(self) -> tuple[list[dict[str, Any]], int]:
        """(records, number of unreadable lines); a missing file is an empty journal."""
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return [], 0
        except (OSError, UnicodeDecodeError) as exc:
            raise LogWriteError("cannot read the journal") from exc
        records, broken = [], 0
        for line in filter(str.strip, lines):
            try:
                record = json.loads(line)
            except ValueError:
                record = None
            if isinstance(record, dict) and record.get("schema_version") == SCHEMA_VERSION:
                records.append(record)
            else:
                broken += 1
        return records, broken


def build_history_record(
    *,
    epoch: float,
    sequence: int,
    profile: dict[str, Any],
    point: dict[str, Any],
    processes: dict[str, Any],
    services_summary: dict[str, Any],
    collector_self: dict[str, Any],
    warnings: list[dict[str, str]],
) -> dict[str, Any]:
    """Assemble one history JSONL record."""
    return {
        "schema_version": SCHEMA_VERSION,
        "collected_at": iso8601_local(epoch),
        "boot_time": point.get("boot_time"),
        "sequence": sequence,
        "profile": profile,
        "memory": memory_payload_from_point(point),
        "processes": processes,
        "services_summary": services_summary,
        "collector_self": collector_self,
        "warnings": warnings,
    }


def pressure_summary(point: dict[str, Any]) -> str:
    """Short human-readable pressure summary for stderr progress."""
    lvl3 = point.get("levels", {}).get("3", {})
    state = metric_value(lvl3.get("pressure_state")) or "UNKNOWN"
    level = metric_value(lvl3.get("pressure_level"))
    return f"{state}({level})" if level is not None else str(state)

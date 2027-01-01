#!/usr/bin/env python3
"""One run of the optimisation-effect experiment for qwen3.5:4b.

Protocol: docs/research/llm-runs/2026-12-29-optimization-effect-protocol-DRAFT.md (sections 5, 6).
Phases: "pre" window 180 s, manual action by the owner, settling 120 s, "post" window 180 s,
the verdict of `mmo admit` (a fresh M2 window, about 600 s; recorded, it does not gate the probe;
memory is polled meanwhile, CRITICAL or swap growth over the limits ends the command and the run),
one cold probe, then a pause of 120 s before the script exits.
Do not start it without the owner's approval (section 9 of the protocol).

--level names the state in which the probe runs, that is the state AFTER the action:
  L0 nothing closed; L1 browser; L2 browser + IDE; L3 browser + IDE + OrbStack.
--action close --app browser: the browser must run at the start and be closed by the owner.
--action open  --app ide:     the IDE must be closed at the start and be opened by the owner.
--action none:                the state must match the level already; an idle pause of 60 s.
--action-timeout-s N:         how long close/open waits for the owner, whole seconds, 1–900,
                              default 120. The request is stored in the JSON and JSONL results.

The script never closes or opens a program. The only change it makes to the system is its own
request to Ollama and `ollama stop` of the tested model. It never starts the Ollama server.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import hashlib
import http.client
import json
import os
import re
import signal
import socket
import statistics
import subprocess  # noqa: S404 - only AdmitProcess, guarded by check_argv
import sys
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from mmo import procinfo  # noqa: E402
from mmo.advice import program_of  # noqa: E402
from mmo.envelope import validate_envelope  # noqa: E402
from mmo.parsers import (  # noqa: E402
    ParseError,
    parse_int,
    parse_ps,
    parse_swapusage,
    parse_sys_footprint,
    parse_sysctl,
    parse_vm_stat,
)
from mmo.runner import (  # noqa: E402
    ABSOLUTE_PATHS,
    PS_ARGV,
    PolicyViolation,
    Result,
    Runner,
    SubprocessRunner,
    check_argv,
)

MIB = 1024 * 1024
GIB = 1024 * MIB

MODEL = "qwen3.5:4b"
OLLAMA_ADDRESS = ("127.0.0.1", 11434)

WINDOW_S = 180
IDLE_ACTION_S = 60  # protocol 5.4 step 3: L0 waits as long as a manual action takes
ACTION_TIMEOUT_S = 120  # the owner reads the request, saves work and quits; then helpers exit
ACTION_TIMEOUT_MAX_S = 900
SETTLE_S = 120
RETRY_WAIT_S = 180
SAMPLE_PERIOD_S = 1.0
FOOTPRINT_OFFSETS_S = (0, 60, 120, 180)  # required points; a failed one ends the run
# In the last seconds of a window sys_footprint is also read with every sample. These points are
# kept apart: they neither replace a required point nor shift statistics to the window's end.
FOOTPRINT_TAIL_S = 30
PROCESS_CHECK_PERIOD_S = 10
# Protocol 5.4 and 6: pressure is polled every 0.2-1 s. Stricter than the 11 s row of section 6.
MAX_GAP_S = 1.0
# Windows: full samples at 1 Hz; pressure alone is read in between, so that ordinary scheduling
# delays of a 1 Hz loop do not exceed MAX_GAP_S. The probe samples faster (PROBE_SAMPLE_PERIOD_S).
PRESSURE_POLL_S = 0.5
POST_RUN_PAUSE_S = 120  # protocol 5.4 step 7: 120-180 s

PROBE_TICK_S = 0.25
# During the probe, full samples (available, free, compressor counters) and sys_footprint are read
# at the same rate as peak and phys_footprint. Process records stay at SAMPLE_PERIOD_S: each one
# runs ps and reads the footprint of every process.
PROBE_SAMPLE_PERIOD_S = PROBE_TICK_S
PEAK_NEAR_RATIO = 0.01  # within 1% of lifetime peak_bytes
CONTEXT_POLL_S = 0.5
UNLOAD_TIMEOUT_S = 30
PROBE_TIMEOUT_S = {4096: 90, 8192: 180}
# `mmo admit` collects 61 points at 10 s steps (600 s) before it answers.
ADMIT_TIMEOUT_S = 660
# Memory is polled while the command runs (protocol 6: CRITICAL stops the block at any moment).
ADMIT_POLL_S = 5.0
ADMIT_TERMINATE_S = 5.0  # wait after SIGTERM; a command still running is logged, never killed

NORMAL, WARN, CRITICAL = 1, 2, 4
MAX_SWAP_GROWTH = 128 * MIB
MAX_SWAPOUTS = 1000
MIN_AVAILABLE = 3 * GIB // 2
MIN_FREE = 64 * MIB

# Protocol 5.3, items 1-3.
STATIONARY_SWAP = 32 * MIB
STATIONARY_MEDIAN_SHIFT = 256 * MIB
STATIONARY_IQR = 384 * MIB
STATIONARY_PROCESS = 250 * MIB
FOREIGN_PROCESS = 300 * MIB

# Helpers live inside the bundle, so the path prefix covers them. The anchor keeps out system
# processes with similar names (CursorUIViewService) and OrbStack's privileged helper.
APP_PATTERNS = {
    "browser": r"^(/Users/[^/]+)?/Applications/Google Chrome\.app/",
    "ide": r"^(/Users/[^/]+)?/Applications/(Cursor|Visual Studio Code)\.app/",
    "orbstack": r"^(/Users/[^/]+)?/Applications/OrbStack\.app/",
}
LEVELS: dict[str, tuple[str, ...]] = {
    "L0": (),
    "L1": ("browser",),
    "L2": ("browser", "ide"),
    "L3": ("browser", "ide", "orbstack"),
}
SERVE_PATTERN = r"(^|/)ollama serve$"
# macOS runs one loginwindow per graphical session, a session in the background included.
SESSION_PATH = "/System/Library/CoreServices/loginwindow.app/Contents/MacOS/loginwindow"

SENTENCE = "The quick brown fox jumps over the lazy dog. "  # about 10 tokens


@dataclass(frozen=True)
class ProbeType:
    context: int
    sentences: int
    num_predict: int
    prompt_tokens: tuple[int, int]  # range required by protocol 4.2


PROBES = {
    "4096-short": ProbeType(4096, 14, 32, (100, 250)),
    "4096-long": ProbeType(4096, 365, 16, (3520, 3900)),
    "8192-short": ProbeType(8192, 14, 32, (100, 250)),
    "8192-long": ProbeType(8192, 795, 16, (7900, 8095)),
}

EXIT_OK, EXIT_NOT_OK, EXIT_REFUSED = 0, 1, 2


# ---------------------------------------------------------------- external programs


OLLAMA_PS = ("ollama", "ps")
OLLAMA_STOP = ("ollama", "stop", MODEL)
OLLAMA_VERSION = ("ollama", "--version")


BATCH, KV_BITS = 1, 16


def admit_argv(context: int) -> tuple[str, ...]:
    return ("mmo", "admit", MODEL, "--context", str(context), "--batch", str(BATCH),
            "--kv-bits", str(KV_BITS), "--json")


ADMIT_DECISIONS = ("ALLOW", "DEFER", "DENY", "UNKNOWN")
# Codes of mmo.runner for a program that gave no answer; mmo itself never exits with them.
ADMIT_START_ERRORS = {124: "timeout", 126: "not_executable", 127: "not_found"}


def parse_admit(res: Result) -> tuple[str, str | None]:
    """(verdict, its reason) of `mmo admit --json`, or ("admit_error:<cause>", None)."""
    def failed(cause: str) -> tuple[str, None]:
        return f"admit_error:{cause}", None

    if res.returncode in ADMIT_START_ERRORS:
        return failed(ADMIT_START_ERRORS[res.returncode])
    try:
        env = json.loads(res.stdout)
    except ValueError:
        return failed(f"invalid_json_exit_{res.returncode}")
    if validate_envelope(env) or env["command"] != "admit" \
            or env["exit_code"] != res.returncode:
        return failed(f"invalid_envelope_exit_{res.returncode}")
    if env["errors"]:
        return failed(env["errors"][0]["code"])
    data = env["data"] if isinstance(env["data"], dict) else {}
    if data.get("model") != MODEL or data.get("decision") not in ADMIT_DECISIONS:
        return failed("unexpected_data")
    return data["decision"], data.get("reason")


class AdmitCall(Protocol):
    """`mmo admit` in flight. The caller polls memory between waits and may cancel it."""

    def wait(self, seconds: float) -> Result | None: ...
    def cancel(self) -> bool: ...


class AdmitProcess:
    """Starts the command as SubprocessRunner does (same allowlist, paths and environment, no
    shell, no stdin), but without blocking: Runner.run() cannot be stopped halfway."""

    def __init__(self, argv: Sequence[str]) -> None:
        check_argv(argv)
        self._result: Result | None = None
        self._proc: subprocess.Popen[str] | None = None
        try:
            self._proc = subprocess.Popen(  # noqa: S603 - argv validated above, no shell
                [ABSOLUTE_PATHS[argv[0]], *argv[1:]],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
        except FileNotFoundError:
            self._result = Result(127, "", f"{argv[0]}: not found")
        except OSError as exc:
            self._result = Result(126, "", f"{argv[0]}: {exc.strerror or 'os error'}")

    def wait(self, seconds: float) -> Result | None:
        """The result as soon as the command ends, or None after this many seconds."""
        if self._result is None and self._proc is not None:
            try:
                out, err = self._proc.communicate(timeout=seconds)
            except subprocess.TimeoutExpired:
                return None
            self._result = Result(self._proc.returncode, out, err)
        return self._result

    def cancel(self) -> bool:
        """Ask our own child to end with SIGTERM, the only signal ever sent to it.

        False: it still runs after ADMIT_TERMINATE_S. Does nothing once it has finished.
        """
        if self._result is not None or self._proc is None:
            return True
        self._proc.terminate()
        return self.wait(ADMIT_TERMINATE_S) is not None


def pgrep_argv(pattern: str) -> tuple[str, ...]:
    # -a: macOS pgrep hides its own ancestors, for example an IDE whose terminal runs this script.
    return ("pgrep", "-a", "-f", pattern)


def runners_argv(serve_pid: int) -> tuple[str, ...]:
    return ("pgrep", "-P", str(serve_pid), "-f", "runner")


def lifetime_max_footprint(pid: int) -> int | None:
    """ri_lifetime_max_phys_footprint of rusage_info_v4: 16 bytes of UUID, then u64 number 28."""
    try:
        lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    except OSError:
        return None
    buffer = ctypes.create_string_buffer(1024)
    if lib.proc_pid_rusage(ctypes.c_int(pid), ctypes.c_int(4), buffer) != 0:
        return None
    offset = 16 + 28 * 8
    return int.from_bytes(buffer.raw[offset:offset + 8], "little")


class Generation(Protocol):
    """A request in flight. The monitor polls it and may cancel it at any moment."""

    ttft_s: float | None
    final: dict[str, Any] | None
    error: str | None

    def done(self) -> bool: ...
    def cancel(self) -> None: ...


class OllamaGeneration:
    """POST /api/generate on a worker thread, so that a silent server cannot block the monitor."""

    def __init__(self, body: dict[str, Any], timeout_s: float,
                 address: tuple[str, int] = OLLAMA_ADDRESS) -> None:
        self.ttft_s: float | None = None
        self.final: dict[str, Any] | None = None
        self.error: str | None = None
        self._body = json.dumps(body).encode()
        # The socket limit is a fallback: the monitor cancels at its own deadline first.
        self._conn = http.client.HTTPConnection(*address, timeout=timeout_s + 10)
        self._sock: socket.socket | None = None
        self._cancelled = threading.Event()
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    def _work(self) -> None:
        try:
            self._stream()
        except Exception as exc:  # noqa: BLE001 - any failure is a result of the probe
            self.error = self.error or type(exc).__name__
        finally:
            self._conn.close()

    def _stream(self) -> None:
        self._conn.connect()
        self._sock = self._conn.sock  # http.client drops its reference once a response starts
        if self._cancelled.is_set():
            return
        started = time.monotonic()
        self._conn.request("POST", "/api/generate", self._body,
                           {"Content-Type": "application/json"})
        response = self._conn.getresponse()
        if response.status != 200:
            self.error = f"http_{response.status}"
            return
        for line in response:
            item = json.loads(line)
            if item.get("error"):
                self.error = "engine_error"
                return
            if self.ttft_s is None and item.get("response"):
                self.ttft_s = time.monotonic() - started
            if item.get("done"):
                self.final = {k: v for k, v in item.items() if k not in ("response", "context")}
                return
        self.error = "stream_ended_early"

    def done(self) -> bool:
        return not self._thread.is_alive()

    def cancel(self) -> None:
        self._cancelled.set()
        if self._sock is not None:
            # shutdown wakes a blocked read; close() would wait for that read to finish
            with contextlib.suppress(OSError):  # already closed
                self._sock.shutdown(socket.SHUT_RDWR)
        self._thread.join(5)


class _ContextCheck:
    """Runs one `ollama ps` poll on a daemon thread so it cannot block the sampling loop."""

    def __init__(self, read: Callable[[], list[dict[str, str]]]) -> None:
        self.rows: list[dict[str, str]] = []
        self.error: BaseException | None = None
        self._done = threading.Event()
        self._read = read
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        try:
            self.rows = self._read()
        except BaseException as exc:  # noqa: BLE001 - propagated to the monitor thread
            self.error = exc
        finally:
            self._done.set()

    def done(self, wait_s: float = 0.0) -> bool:
        return self._done.wait(wait_s) if wait_s > 0 else self._done.is_set()


@dataclass
class Deps:
    """Everything that touches the outside world; tests replace all of it."""

    runner: Runner = field(default_factory=lambda: SubprocessRunner(5.0))
    admit: Callable[[Sequence[str]], AdmitCall] = AdmitProcess
    generate: Callable[[dict[str, Any], float], Generation] = OllamaGeneration
    footprint: Callable[[int], int | None] = lambda pid: procinfo.phys_footprint(pid)[0]
    peak: Callable[[int], int | None] = lifetime_max_footprint
    path: Callable[[int], str | None] = procinfo.executable_path
    monotonic: Callable[[], float] = time.monotonic
    wall: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    announce: Callable[[str], None] = lambda text: print(text, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- log files


class OutDirError(Exception):
    pass


def prepare_out_dir(path: Path) -> Path:
    """Create the directory with 0700. An existing one must already be private."""
    resolved = path.expanduser().resolve()
    for forbidden in (Path.home() / "Library" / "Logs", ROOT):
        if resolved.is_relative_to(forbidden.resolve()):
            raise OutDirError(f"каталог журнала не может быть внутри {forbidden.name}")
    try:
        resolved.mkdir(mode=0o700)
        resolved.chmod(0o700)  # umask could only have removed bits
    except FileExistsError:
        if not resolved.is_dir():
            raise OutDirError("путь журнала не каталог") from None
        info = resolved.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o777 != 0o700:
            raise OutDirError("каталог журнала должен быть вашим и иметь права 0700") from None
    except OSError as exc:
        raise OutDirError(f"каталог журнала не создан: {exc.strerror}") from None
    return resolved


def create_private(path: Path) -> Any:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.fchmod(fd, 0o600)
    return os.fdopen(fd, "w", encoding="utf-8")


# ---------------------------------------------------------------- samples


ProcessSet = dict[tuple[int, float], int | None]  # (pid, start time) -> footprint


@dataclass(frozen=True)
class Sample:
    mono: float
    wall: float
    pressure: int
    memory_level: int | None  # kern.memorystatus_level, percent, for reference
    available: int
    free: int
    file_backed: int
    wired: int
    compressor: int
    compressor_stored_pages: int  # vm_stat "Pages stored in compressor": a raw counter, in pages
    swap: int
    swapins: int
    swapouts: int
    pageouts: int
    compressions: int
    decompressions: int


COUNTERS = ("swapins", "swapouts", "pageouts", "compressions", "decompressions")
# Fields of `footprint --sysFootprint`, in bytes; every probe measurement keeps all four.
SYS_FOOTPRINT_FIELDS = ("boot_carveout", "sys_wired", "sys_unwired", "sys_footprint")
SYSCTLS = ("kern.memorystatus_vm_pressure_level", "kern.memorystatus_level", "vm.swapusage",
           "hw.memsize_usable")


class Stop(Exception):
    """Ends the run with an outcome of protocol 4.3.

    interrupt is the short code of a hard condition; it marks the run as interrupted.
    """

    def __init__(self, outcome: str, reason: str, interrupt: str | None = None) -> None:
        super().__init__(f"{outcome}: {reason}")
        self.outcome = outcome
        self.reason = reason
        self.interrupt = interrupt


@dataclass
class Phase:
    name: str
    samples: list[Sample] = field(default_factory=list)
    footprints: list[dict[str, Any]] = field(default_factory=list)
    footprint_tail: list[dict[str, float]] = field(default_factory=list)
    baseline: ProcessSet | None = None  # processes that were running when the phase began
    sessions: list[int] = field(default_factory=list)
    appeared: list[dict[str, Any]] = field(default_factory=list)
    disappeared: list[dict[str, Any]] = field(default_factory=list)
    max_gap: float = 0.0
    max_pressure: int = 0
    last_read: tuple[float, float] | None = None  # monotonic and wall time
    peak_bytes: int | None = None
    peak_elapsed_s: float | None = None
    peak_wall_t: float | None = None
    peak_near_duration_s: float | None = None

    def saw_pressure(self, mono: float, wall: float, pressure: int) -> None:
        if self.last_read is not None:
            # The monotonic clock stops while the Mac sleeps, the wall clock does not.
            self.max_gap = max(self.max_gap, mono - self.last_read[0], wall - self.last_read[1])
        self.last_read = (mono, wall)
        self.max_pressure = max(self.max_pressure, pressure)

    def add(self, sample: Sample) -> None:
        self.saw_pressure(sample.mono, sample.wall, sample.pressure)
        self.samples.append(sample)

    def summary(self) -> dict[str, Any]:
        first, last = self.samples[0], self.samples[-1]
        available = [s.available for s in self.samples]
        summary: dict[str, Any] = {
            "samples": len(self.samples),
            "duration_s": round(last.mono - first.mono, 3),
            "max_gap_s": round(self.max_gap, 3),
            "available_median_bytes": int(statistics.median(available)),
            "available_min_bytes": min(available),
            "max_pressure_level": self.max_pressure,
            "swap_start_mb": first.swap / MIB,
            "swap_end_mb": last.swap / MIB,
            "delta_swap_mb": (max(s.swap for s in self.samples) - first.swap) / MIB,
            **{f"delta_{c}": getattr(last, c) - getattr(first, c) for c in COUNTERS},
            "active_user_sessions_min": min(self.sessions, default=None),
            "active_user_sessions_max": max(self.sessions, default=None),
            "processes_appeared": self.appeared,
            "processes_disappeared": self.disappeared,
        }
        if self.name == "probe":
            summary.update(
                peak_bytes=self.peak_bytes,
                peak_elapsed_s=self.peak_elapsed_s,
                peak_wall_t=self.peak_wall_t,
                peak_near_duration_s=self.peak_near_duration_s,
            )
        return summary


def non_stationary(phase: Phase) -> list[str]:
    """Protocol 5.3; an empty list means the window is stationary."""
    first, last = phase.samples[0], phase.samples[-1]
    available = [s.available for s in phase.samples]
    half = len(available) // 2
    q1, _, q3 = statistics.quantiles(available, n=4, method="inclusive")
    problems = []
    if abs(last.swap - first.swap) > STATIONARY_SWAP:
        problems.append("swap")
    if last.swapouts != first.swapouts:
        problems.append("swapouts")
    if abs(statistics.median(available[:half]) - statistics.median(available[half:])) \
            > STATIONARY_MEDIAN_SHIFT:
        problems.append("available_median_shift")
    if q3 - q1 > STATIONARY_IQR:
        problems.append("available_iqr")
    if phase.appeared or phase.disappeared:
        problems.append("process_set")
    return problems


def parse_ollama_ps(text: str) -> list[dict[str, str]]:
    """Rows of `ollama ps`; columns are separated by two or more spaces."""
    lines = [re.split(r"\s{2,}|\t+", ln.strip()) for ln in text.splitlines() if ln.strip()]
    if not lines or "NAME" not in lines[0] or "CONTEXT" not in lines[0]:
        raise ParseError("ollama ps header not recognised")
    return [dict(zip(lines[0], row, strict=False)) for row in lines[1:]]


# ---------------------------------------------------------------- the run


@dataclass(frozen=True)
class Config:
    level: str
    action: str
    apps: tuple[str, ...]
    probe_type: str
    block: str
    action_timeout_s: int = ACTION_TIMEOUT_S

    def initial_closed(self) -> frozenset[str]:
        closed = frozenset(LEVELS[self.level])
        if self.action == "close":
            return closed - set(self.apps)
        if self.action == "open":
            return closed | set(self.apps)
        return closed

    def problem(self) -> str | None:
        """Reason why the action cannot lead to the level, or None."""
        if self.action == "none":
            return "--app задаётся только вместе с --action close или open" if self.apps else None
        if self.level == "L0":
            return "L0 — контроль: допускается только --action none"
        if not self.apps:
            return f"--action {self.action} требует --app"
        closed = set(LEVELS[self.level])
        if self.action == "close" and not set(self.apps) <= closed:
            return f"на уровне {self.level} закрываются только: {', '.join(LEVELS[self.level])}"
        if self.action == "open" and set(self.apps) & closed:
            return f"на уровне {self.level} эти программы должны быть закрыты"
        return None


class Experiment:
    def __init__(self, config: Config, deps: Deps, log: Callable[[dict[str, Any]], None]) -> None:
        self.config = config
        self.deps = deps
        self._log = log
        self.probe = PROBES[config.probe_type]
        self.limit_base: Sample | None = None  # swap limits are counted from this sample
        self.phases: dict[str, Phase] = {}
        self._phase_history: list[Phase] = []
        self._last_vm_stat_raw: str | None = None
        self._last_footprint_raw: str | None = None
        self.peak_vm_stat_raw: str | None = None
        self.peak_footprint_raw: str | None = None
        self.result: dict[str, Any] = {
            "advisory": True,  # mixed levels must never feed the overhead calibration (section 7)
            "block_id": config.block,
            "level": config.level,
            "closed_apps": list(LEVELS[config.level]),
            "action": config.action,
            "action_apps": list(config.apps),
            "action_timeout_s": config.action_timeout_s,
            "action_prompt": None,  # {text, wall}: the request shown to the owner
            "model": MODEL,
            "engine": "mlx",
            "engine_version": None,
            "batch": BATCH,
            "keep_alive": 0,
            "probe_type": config.probe_type,
            "context_tokens": self.probe.context,
            "context_observed": None,
            "outcome": None,
            "reason": None,
            "evidence_class": "advisory",
            "interrupt_reason": None,  # sampling_gap or non_stationary
            "refusal_code": None,  # set when a hard condition forbids starting the probe
            "post_run_pause_s": None,  # stays null when no probe was started
            "stationarity": [],
            "pre_attempts": [],
            "available_pre_action_bytes": None,
            "available_post_action_bytes": None,
            "delta_available_bytes": None,
            "closed_apps_footprint_bytes": None,
            "recovery_ratio": None,
            "sys_footprint_pre_samples": [],
            "sys_footprint_post_samples": [],
            "sys_footprint_pre_tail_samples": [],
            "sys_footprint_post_tail_samples": [],
            # {offset_s, wall, boot_carveout, sys_wired, sys_unwired, sys_footprint (bytes),
            #  compressor_stored_pages}; one per probe sample, at PROBE_SAMPLE_PERIOD_S
            "sys_footprint_probe_samples": [],
            # ALLOW, DEFER, DENY, UNKNOWN, admit_error:<cause> or admit_aborted:<cause>;
            # null: the run ended before it
            "admit_decision_pre": None,
            "active_user_sessions": None,  # last known count; per sample in the log
            "max_pressure_level": None,
            "delta_swap_mb": None,
            "delta_swapouts": None,
            "peak_bytes": None,
            "peak_elapsed_s": None,
            "peak_wall_t": None,
            "peak_near_duration_s": None,
            "wall_s": None,
            "load_duration_s": None,
            "ttft_cold_s": None,
            "prompt_eval_duration_s": None,
            "prompt_eval_count": None,
            "prompt_tokens_in_range": None,
            "eval_duration_s": None,
            "eval_count": None,
            "unload_confirmed": None,
        }

    # ------------------------------------------------ reads

    def log(self, event: str, **fields: Any) -> None:
        self._log({"event": event, "t": self.deps.wall(), **fields})

    def _pgrep(self, argv: Sequence[str]) -> list[int]:
        res = self.deps.runner.run(argv)
        if res.returncode == 1:
            return []  # nothing matched; any other failure must not look like "closed"
        if res.returncode != 0:
            raise Stop("env_invalid", "pgrep_failed")
        return [int(p) for p in res.stdout.split()]

    def _app_pids(self) -> dict[str, list[int]]:
        return {app: self._pgrep(pgrep_argv(pattern)) for app, pattern in APP_PATTERNS.items()}

    def _closed(self) -> frozenset[str]:
        return frozenset(app for app, pids in self._app_pids().items() if not pids)

    def _require_state(self, expected: frozenset[str], reason: str) -> None:
        actual = self._closed()
        if actual != expected:
            self.log("state_mismatch", expected_closed=sorted(expected),
                     actual_closed=sorted(actual))
            raise Stop("env_invalid", reason)

    def _serve_pid(self) -> int:
        pids = self._pgrep(pgrep_argv(SERVE_PATTERN))
        if len(pids) != 1:
            raise Stop("env_invalid", "ollama_serve_not_running" if not pids
                       else "several_ollama_servers")
        return pids[0]

    def _loaded_models(self) -> list[dict[str, str]]:
        # `ollama ps` starts the Ollama app when no server answers, so check for the server first.
        self._serve_pid()
        res = self.deps.runner.run(OLLAMA_PS)
        if res.returncode != 0:
            raise Stop("env_invalid", "ollama_ps_failed")
        try:
            return parse_ollama_ps(res.stdout)
        except ParseError:
            raise Stop("env_invalid", "ollama_ps_format") from None

    def _sample(self, phase: Phase) -> Sample:
        ctl_res = self.deps.runner.run(("sysctl", *SYSCTLS))
        vm_res = self.deps.runner.run(("vm_stat",))
        self._last_vm_stat_raw = vm_res.stdout if vm_res.returncode == 0 else None
        ctl = parse_sysctl(ctl_res.stdout)
        pressure = parse_int(ctl.get(SYSCTLS[0]))
        usable = parse_int(ctl.get("hw.memsize_usable"))
        swap = parse_swapusage(ctl.get("vm.swapusage"))
        if vm_res.returncode != 0 or pressure is None or usable is None or swap is None:
            raise Stop("env_invalid", "memory_metrics_unavailable")
        try:
            vm = parse_vm_stat(vm_res.stdout)
            c = vm.counters
            page = vm.page_size
            sample = Sample(
                mono=self.deps.monotonic(), wall=self.deps.wall(), pressure=pressure,
                memory_level=parse_int(ctl.get("kern.memorystatus_level")),
                available=min((c["free"] + c["file_backed"]) * page, usable - c["wired"] * page),
                free=c["free"] * page, file_backed=c["file_backed"] * page,
                wired=c["wired"] * page, compressor=c["compressor_occupied"] * page,
                compressor_stored_pages=c["compressor_stored"],
                swap=swap["used"], **{name: c[name] for name in COUNTERS})
        except (ParseError, KeyError):
            raise Stop("env_invalid", "memory_metrics_unavailable") from None
        prev = phase.samples[-1] if phase.samples else None
        phase.add(sample)
        self.log("sample", phase=phase.name, **vars(sample))
        if prev is not None:
            d_comp = sample.compressions - prev.compressions
            d_decomp = sample.decompressions - prev.decompressions
            if d_comp != 0 or d_decomp != 0:
                self.log(
                    "compressor_event",
                    phase=phase.name,
                    mono=sample.mono,
                    wall=sample.wall,
                    delta_compressions=d_comp,
                    delta_decompressions=d_decomp,
                    compressions=sample.compressions,
                    decompressions=sample.decompressions,
                )
        return sample

    def _poll_pressure(self, phase: Phase) -> int:
        res = self.deps.runner.run(("sysctl", SYSCTLS[0]))
        pressure = parse_int(parse_sysctl(res.stdout).get(SYSCTLS[0]))
        if pressure is None:
            raise Stop("env_invalid", "memory_metrics_unavailable")
        mono, wall = self.deps.monotonic(), self.deps.wall()
        phase.saw_pressure(mono, wall, pressure)
        self.log("pressure", phase=phase.name, mono=mono, wall=wall, pressure=pressure)
        return pressure

    def _limit_reason(self, sample: Sample) -> str | None:
        base = self.limit_base
        if base is None:
            return None
        if sample.swap - base.swap > MAX_SWAP_GROWTH:
            return "swap_growth"
        if sample.swapouts - base.swapouts > MAX_SWAPOUTS:
            return "swapouts_growth"
        return None

    # ------------------------------------------------ process set

    def _process_set(self) -> ProcessSet:
        """(pid, start time) -> footprint; the start time tells a reused pid apart."""
        res = self.deps.runner.run(PS_ARGV)
        rows = parse_ps(res.stdout) if res.returncode == 0 else {}
        if not rows:
            raise Stop("env_invalid", "ps_failed")
        return {(pid, row.start_epoch): self.deps.footprint(pid) for pid, row in rows.items()}

    def _set_baseline(self, phase: Phase, processes: ProcessSet) -> None:
        phase.baseline = processes
        rows = []
        for (pid, started), size in processes.items():
            path = self.deps.path(pid)
            rows.append({"pid": pid, "start_epoch": started, "footprint_bytes": size,
                         "name": program_of(path)[0] if path else None})
        self.log("process_baseline", phase=phase.name, processes=rows)

    def _record_processes(self, phase: Phase, sample: Sample) -> None:
        """Footprints of the baseline processes still running, and the number of sessions.

        Called after the stop conditions of the sample, so that it never delays them. This is a
        record only: a failed read is logged as null and does not end the run.
        """
        try:
            now = self._process_set()
        except Stop:
            self.log("processes", phase=phase.name, mono=sample.mono,
                     active_user_sessions=None, footprints=None)
            return
        if phase.baseline is None:
            self._set_baseline(phase, now)
        baseline = phase.baseline or {}
        # loginwindow always runs, so zero means that it could not be recognised.
        sessions = sum(self.deps.path(pid) == SESSION_PATH for pid, _ in now) or None
        if sessions is not None:
            phase.sessions.append(sessions)
            self.result["active_user_sessions"] = sessions
        # Processes of other users never give a footprint; the baseline lists them with null.
        footprints = {str(key[0]): size for key, size in now.items()
                      if key in baseline and (size is not None or baseline[key] is not None)}
        self.log("processes", phase=phase.name, mono=sample.mono,
                 active_user_sessions=sessions, footprints=footprints)

    def _describe(self, key: tuple[int, float], size: int) -> dict[str, Any]:
        path = self.deps.path(key[0])
        return {"pid": key[0], "footprint_bytes": size,
                "name": program_of(path)[0] if path else None}

    def _compare_processes(self, phase: Phase, before: ProcessSet,
                           limit: int, ignored: set[int]) -> None:
        now = self._process_set()
        seen = {p["pid"] for p in phase.appeared}
        gone = {p["pid"] for p in phase.disappeared}
        for key, size in now.items():
            if key not in before and (size or 0) > limit and key[0] not in ignored | seen:
                phase.appeared.append(self._describe(key, size or 0))
        for key, size in before.items():
            if key not in now and (size or 0) > limit and key[0] not in ignored | gone:
                phase.disappeared.append(self._describe(key, size or 0))

    # ------------------------------------------------ phases without the model

    def _record_phase(self, phase: Phase) -> Phase:
        self.phases[phase.name] = phase
        self._phase_history.append(phase)
        return phase

    def _watch(self, name: str, seconds: float, *, window: bool = False,
               process_limit: int = FOREIGN_PROCESS,
               until: Callable[[], bool] | None = None) -> Phase:
        """Sample at 1 Hz on an absolute grid, with a pressure poll in between.

        Late ticks are skipped, never fired in a burst.
        """
        phase = self._record_phase(Phase(name))
        self.log("phase", name=name, seconds=seconds)
        before: ProcessSet = {}
        ignored: set[int] = set()
        offsets = list(FOOTPRINT_OFFSETS_S) if window else []
        next_check = float(PROCESS_CHECK_PERIOD_S)
        start = self.deps.monotonic()
        if window:
            ignored = {pid for pids in self._app_pids().values() for pid in pids}
            before = self._process_set()
            self._set_baseline(phase, before)

        def stop_if_critical(pressure: int) -> None:
            if pressure >= CRITICAL:
                raise Stop("blocked_pre_critical", f"critical_in_{name}")

        while True:
            sample = self._sample(phase)
            elapsed = self.deps.monotonic() - start
            stop_if_critical(sample.pressure)
            limit = self._limit_reason(sample)
            if limit:
                raise Stop("aborted_swap", f"{limit}_in_{name}")
            required = bool(offsets) and elapsed >= offsets[0]
            tail = window and elapsed >= seconds - FOOTPRINT_TAIL_S
            if required or tail:
                point = self._read_sys_footprint(elapsed)
                if required:
                    offsets.pop(0)
                    phase.footprints += point
                if tail:
                    phase.footprint_tail += point
            self._record_processes(phase, sample)
            finished = elapsed >= seconds
            if window and (elapsed >= next_check or finished):
                next_check += PROCESS_CHECK_PERIOD_S
                ignored |= {pid for pids in self._app_pids().values() for pid in pids}
                self._compare_processes(phase, before, process_limit, ignored)
            if finished or (until is not None and until()):
                break
            elapsed = self.deps.monotonic() - start
            tick = min((int(elapsed / SAMPLE_PERIOD_S) + 1) * SAMPLE_PERIOD_S, seconds)
            while tick - elapsed > PRESSURE_POLL_S:
                self.deps.sleep(PRESSURE_POLL_S)
                stop_if_critical(self._poll_pressure(phase))
                elapsed = self.deps.monotonic() - start
            self.deps.sleep(max(0.0, tick - elapsed))
        self.log("phase_summary", name=name, **phase.summary())
        if phase.max_gap > MAX_GAP_S:
            raise Stop("env_invalid", f"sampling_gap_in_{name}", "sampling_gap")
        if window and len(phase.footprints) < len(FOOTPRINT_OFFSETS_S):
            raise Stop("env_invalid", f"sys_footprint_sparse_in_{name}")
        return phase

    def _footprint_read(self) -> dict[str, int] | None:
        """`footprint --sysFootprint` parsed to bytes; None when the read or the parse failed."""
        res = self.deps.runner.run(("footprint", "--sysFootprint"))
        self._last_footprint_raw = res.stdout if res.returncode == 0 else None
        return parse_sys_footprint(res.stdout) if res.returncode == 0 else None

    def _read_sys_footprint(self, elapsed: float) -> list[dict[str, float]]:
        """One point, or an empty list when the read failed."""
        value = self._footprint_read()
        if value is None:
            return []
        return [{"offset_s": round(elapsed, 3), "bytes": value["sys_footprint"]}]

    @staticmethod
    def _probe_point(elapsed: float, sample: Sample,
                     value: dict[str, int]) -> dict[str, float | int | None]:
        """One probe measurement: all sysFootprint fields and the compressor counter, taken with
        the same sample. A field missing from the tool's output is stored as None."""
        return {
            "offset_s": round(elapsed, 3),
            "wall": sample.wall,
            **{name: value.get(name) for name in SYS_FOOTPRINT_FIELDS},
            "compressor_stored_pages": sample.compressor_stored_pages,
        }

    def _pre_window(self) -> Phase:
        expected = self.config.initial_closed()
        for attempt in (1, 2):
            phase = self._watch("pre", WINDOW_S, window=True, process_limit=STATIONARY_PROCESS)
            problems = non_stationary(phase)
            if self._closed() != expected:
                problems.append("target_apps")
            self.result["stationarity"].append({"attempt": attempt, "problems": problems})
            self.log("stationarity", attempt=attempt, problems=problems)
            if not problems:
                return phase
            if attempt == 1:
                self._watch("stationarity_wait", RETRY_WAIT_S)
        self.result["refusal_code"] = "non_stationary_before"
        raise Stop("env_invalid", "not_stationary", "non_stationary")

    def _action(self) -> None:
        cfg = self.config
        target = frozenset(LEVELS[cfg.level])
        if cfg.action == "none":
            self._watch("action", IDLE_ACTION_S)
            return
        verb = "Закройте штатно (Cmd+Q)" if cfg.action == "close" else "Откройте"
        text = f"{verb}: {', '.join(cfg.apps)}. Ожидание до {cfg.action_timeout_s} с."
        prompt = {"text": text, "wall": self.deps.wall()}
        self.result["action_prompt"] = prompt
        self.log("action_prompt_event", **prompt)
        self.deps.announce(text)
        self._watch("action", cfg.action_timeout_s, until=lambda: self._closed() == target)
        self._require_state(target, "action_not_completed")

    def _measure_effect(self) -> None:
        r = self.result
        pre = self._pre_window()
        r["available_pre_action_bytes"] = pre.summary()["available_median_bytes"]
        r["sys_footprint_pre_samples"] = pre.footprints
        r["sys_footprint_pre_tail_samples"] = pre.footprint_tail
        self.limit_base = pre.samples[-1]
        if self.config.action == "close":
            pids = self._app_pids()
            sizes = [self.deps.footprint(p) for app in self.config.apps for p in pids[app]]
            if sizes and None not in sizes:
                r["closed_apps_footprint_bytes"] = sum(s for s in sizes if s is not None)
        self._action()
        self._watch("settle", SETTLE_S)
        target = frozenset(LEVELS[self.config.level])
        self._require_state(target, "level_changed_in_settle")
        post = self._watch("post", WINDOW_S, window=True)
        r["sys_footprint_post_samples"] = post.footprints
        r["sys_footprint_post_tail_samples"] = post.footprint_tail
        r["available_post_action_bytes"] = post.summary()["available_median_bytes"]
        delta = r["available_post_action_bytes"] - r["available_pre_action_bytes"]
        r["delta_available_bytes"] = delta
        if r["closed_apps_footprint_bytes"]:
            r["recovery_ratio"] = delta / r["closed_apps_footprint_bytes"]
        self._require_state(target, "level_changed_in_post")
        if post.appeared:
            raise Stop("env_invalid", "foreign_process_in_post")

    def _record_admit(self) -> None:
        """Verdict of `mmo admit` for the conditions of the probe. Recorded only, never a gate.

        Memory is polled for the whole M2 window; CRITICAL or the swap limits of protocol 6 end
        the command and the run. The level is checked again here, and pressure, swap and free
        memory in _check_before_probe.
        """
        argv = admit_argv(self.probe.context)
        start = self.deps.monotonic()
        phase = self._record_phase(Phase("admit"))
        self.log("phase", name="admit", seconds=ADMIT_TIMEOUT_S)
        stop: Stop | None = None
        try:
            call = self.deps.admit(argv)
        except PolicyViolation:
            decision, reason = "admit_error:policy_violation", None
        else:
            try:
                decision, reason = parse_admit(self._wait_admit(call, phase, start))
            except Stop as exc:
                stop = exc
                decision, reason = f"admit_aborted:{exc.reason.removesuffix('_in_admit')}", None
            finally:
                if not call.cancel():  # also on Ctrl-C and on the time limit
                    # No further signals: the process is left as it is and may still be alive.
                    self.log("admit_still_running", waited_s=ADMIT_TERMINATE_S,
                             process_may_be_alive=True, signals_sent=["SIGTERM"])
                    still_running = True
                else:
                    still_running = False
            if still_running:
                # A hung `mmo admit` ends the run before the probe and its preconditions.
                self.log("admit_still_running_stop", superseded_decision=decision,
                         superseded_reason=stop.reason if stop is not None else None)
                decision, reason = "admit_aborted:still_running", None
                stop = Stop(stop.outcome if stop is not None else "env_invalid",
                            "admit_still_running")
        self.result["admit_decision_pre"] = decision
        self.log("admit", argv=list(argv), decision=decision, reason=reason,
                 duration_s=round(self.deps.monotonic() - start, 3))
        if stop is not None:
            raise stop
        self._require_state(frozenset(LEVELS[self.config.level]), "level_changed_in_admit")

    def _wait_admit(self, call: AdmitCall, phase: Phase, start: float) -> Result:
        """Wait for the command on a grid of ADMIT_POLL_S; raise Stop on a hard condition."""
        while True:
            self._poll_admit(phase)
            elapsed = self.deps.monotonic() - start
            if elapsed >= ADMIT_TIMEOUT_S:
                return Result(124, "", "mmo: timed out")
            tick = min((int(elapsed / ADMIT_POLL_S) + 1) * ADMIT_POLL_S, ADMIT_TIMEOUT_S)
            result = call.wait(tick - elapsed)
            if result is not None:
                return result

    def _poll_admit(self, phase: Phase) -> None:
        """One look at memory. A failed read is logged and is no reason to stop the command."""
        sample: Sample | None = None
        try:
            sample = self._sample(phase)
            pressure = sample.pressure
        except Stop:
            try:  # vm_stat may have failed alone: the pressure level still matters
                pressure = self._poll_pressure(phase)
            except Stop as exc:
                self.log("admit_poll_failed", reason=exc.reason, pressure=None)
                return
            self.log("admit_poll_failed", reason="memory_metrics_unavailable", pressure=pressure)
        if pressure >= CRITICAL:
            raise Stop("blocked_pre_critical", "critical_in_admit")
        limit = self._limit_reason(sample) if sample is not None else None
        if limit:
            raise Stop("aborted_swap", f"{limit}_in_admit")

    # ------------------------------------------------ the probe

    def _check_before_probe(self, phase: Phase) -> None:
        if self._loaded_models():
            raise Stop("env_invalid", "model_already_loaded")
        base = self._sample(phase)
        if base.pressure >= CRITICAL:
            raise Stop("blocked_pre_critical", "critical_before_probe")
        if base.pressure >= WARN \
                or self.phases["post"].max_pressure >= WARN:
            raise Stop("blocked_pre_warn", "warn_before_probe")
        limit = self._limit_reason(base)
        if limit:
            raise Stop("aborted_swap", f"{limit}_before_probe")
        swapouts_grew = self.limit_base is not None and base.swapouts > self.limit_base.swapouts
        if base.available < MIN_AVAILABLE or (base.free < MIN_FREE and swapouts_grew):
            raise Stop("blocked_low_memory", "low_memory_before_probe")
        self.limit_base = base
        self._record_processes(phase, base)

    def _request_body(self) -> dict[str, Any]:
        prefix = f"run-{self.config.block}-{self.config.level}-{self.probe.context}-{uuid.uuid4()}"
        prompt = f"{prefix}: {SENTENCE * self.probe.sentences}\nSummarize in one sentence."
        return {"model": MODEL, "prompt": prompt, "raw": True, "stream": True, "keep_alive": 0,
                "options": {"num_ctx": self.probe.context, "temperature": 0, "seed": 42,
                            "num_predict": self.probe.num_predict}}

    def _run_probe(self) -> None:
        phase = Phase("probe")
        self._check_before_probe(phase)
        self._record_phase(phase)
        serve = self._serve_pid()
        before = self._process_set()
        timeout = PROBE_TIMEOUT_S[self.probe.context]
        self.log("phase", name="probe", seconds=timeout)
        start = self.deps.monotonic()
        generation = self.deps.generate(self._request_body(), timeout)
        completed = False
        try:
            self._monitor(generation, phase, serve, before, start, timeout)
            completed = True
        finally:
            # Also on Ctrl-C and on a failed read: the model must not stay loaded unwatched.
            self.result["wall_s"] = self.deps.monotonic() - start
            self.result["sys_footprint_probe_samples"] = phase.footprints
            if not completed:
                generation.cancel()
            self._unload(force=not completed)
        gap = phase.max_gap  # waiting for the unload is not a gap in the watch over the probe
        sample = self._sample(phase)
        phase.max_gap = gap
        self._record_processes(phase, sample)
        self._judge(generation, phase)

    def _monitor(self, generation: Generation, phase: Phase, serve: int,
                 before: ProcessSet, start: float, timeout: float) -> None:
        runners: set[int] = set()
        footprint_trace: list[tuple[float, int]] = []
        next_sample = next_record = next_context = 0.0
        next_check = float(PROCESS_CHECK_PERIOD_S)
        context_check: _ContextCheck | None = None
        pending_peak_capture = False

        def collect_context(wait_s: float = 0.0) -> None:
            nonlocal context_check
            if context_check is None or not context_check.done(wait_s):
                return
            check, context_check = context_check, None
            if check.error is not None:
                raise check.error
            self._apply_context(check.rows)

        try:
            while True:
                finished = generation.done()  # read first: the last look at the peak comes after it
                runners |= set(self._pgrep(runners_argv(serve)))
                mono = self.deps.monotonic()
                wall = self.deps.wall()
                peaks = [p for p in map(self.deps.peak, runners) if p]
                if peaks:
                    candidate = max(peaks)
                    if phase.peak_bytes is None or candidate > phase.peak_bytes:
                        phase.peak_bytes = candidate
                        phase.peak_elapsed_s = round(mono - start, 3)
                        phase.peak_wall_t = wall
                        pending_peak_capture = True
                        self.result["peak_bytes"] = phase.peak_bytes
                        self.result["peak_elapsed_s"] = phase.peak_elapsed_s
                        self.result["peak_wall_t"] = phase.peak_wall_t
                        self.log(
                            "runner_peak",
                            phase=phase.name,
                            peak_bytes=phase.peak_bytes,
                            elapsed_s=phase.peak_elapsed_s,
                            mono=mono,
                            wall=wall,
                        )
                footprints = [f for f in map(self.deps.footprint, runners) if f]
                if footprints:
                    footprint_trace.append((mono, max(footprints)))
                elapsed = mono - start
                if elapsed >= next_sample or finished:
                    next_sample = int(elapsed / PROBE_SAMPLE_PERIOD_S + 1) * PROBE_SAMPLE_PERIOD_S
                    sample = self._sample(phase)
                    if pending_peak_capture:
                        self.peak_vm_stat_raw = self._last_vm_stat_raw
                    self._check_probe_sample(sample)
                    if elapsed >= next_record or finished:
                        next_record = int(elapsed / SAMPLE_PERIOD_S + 1) * SAMPLE_PERIOD_S
                        self._record_processes(phase, sample)
                    # Stop conditions come first; a failed read is a gap in the series, not an end.
                    value = self._footprint_read()
                    if pending_peak_capture:
                        self.peak_footprint_raw = self._last_footprint_raw
                        pending_peak_capture = False
                    if value is not None:
                        phase.footprints.append(self._probe_point(elapsed, sample, value))
                else:
                    self._check_probe_pressure(self._poll_pressure(phase))
                collect_context()
                if finished:
                    self._compare_processes(phase, before, FOREIGN_PROCESS, runners)
                    return
                if elapsed > timeout:
                    raise Stop("model_failure", "probe_timeout")
                if self.result["context_observed"] is None and context_check is None \
                        and elapsed >= next_context:
                    next_context = elapsed + CONTEXT_POLL_S
                    context_check = _ContextCheck(self._loaded_models)
                    collect_context(0.005)
                if elapsed >= next_check:
                    next_check += PROCESS_CHECK_PERIOD_S
                    self._compare_processes(phase, before, FOREIGN_PROCESS, runners)
                self.deps.sleep(PROBE_TICK_S)
        finally:
            if phase.peak_bytes is not None:
                threshold = phase.peak_bytes * (1.0 - PEAK_NEAR_RATIO)
                near_s = 0.0
                for (t0, fp0), (t1, _) in zip(footprint_trace, footprint_trace[1:], strict=False):
                    if fp0 >= threshold and t1 > t0:
                        near_s += t1 - t0
                phase.peak_near_duration_s = round(near_s, 3)
                self.result["peak_near_duration_s"] = phase.peak_near_duration_s
            self.log(
                "runner_peak_summary",
                phase=phase.name,
                peak_bytes=phase.peak_bytes,
                peak_elapsed_s=phase.peak_elapsed_s,
                peak_wall_t=phase.peak_wall_t,
                peak_near_duration_s=phase.peak_near_duration_s,
                near_threshold_ratio=PEAK_NEAR_RATIO,
            )

    def _check_probe_pressure(self, pressure: int) -> None:
        if pressure >= CRITICAL:
            raise Stop("aborted_critical", "critical_in_probe")
        if pressure >= WARN:
            raise Stop("aborted_warn", "warn_in_probe")

    def _check_probe_sample(self, sample: Sample) -> None:
        self._check_probe_pressure(sample.pressure)
        limit = self._limit_reason(sample)
        if limit:
            raise Stop("aborted_swap", f"{limit}_in_probe")

    def _apply_context(self, rows: list[dict[str, str]]) -> None:
        for row in rows:
            if row.get("NAME") != MODEL:
                raise Stop("env_invalid", "another_model_loaded")
            self.result["context_observed"] = parse_int(row.get("CONTEXT"))
            if self.result["context_observed"] not in (None, self.probe.context):
                raise Stop("env_invalid", "context_mismatch")

    def _unload(self, force: bool) -> None:
        """Wait for keep_alive=0 to unload the model; stop it after an abort or when it stays."""
        confirmed = False
        try:
            for stop in ((True,) if force else (False, True)):
                if stop:
                    self._serve_pid()  # `ollama stop` would start a missing server too
                    self.deps.runner.run(OLLAMA_STOP)
                deadline = self.deps.monotonic() + UNLOAD_TIMEOUT_S
                while not confirmed and self.deps.monotonic() < deadline:
                    confirmed = not self._loaded_models()
                    if not confirmed:
                        self.deps.sleep(1.0)
                if confirmed:
                    break
        except Stop as exc:  # must not hide the outcome that led here
            self.log("unload_check_failed", reason=exc.reason)
        self.result["unload_confirmed"] = confirmed
        self.log("unload", confirmed=confirmed)

    def _judge(self, generation: Generation, phase: Phase) -> None:
        final = generation.final
        if final is not None:
            def seconds(key: str) -> float | None:
                value = final.get(key)
                return None if value is None else value / 1e9

            count = final.get("prompt_eval_count")
            low, high = self.probe.prompt_tokens
            self.result.update(
                load_duration_s=seconds("load_duration"),
                ttft_cold_s=generation.ttft_s,
                prompt_eval_duration_s=seconds("prompt_eval_duration"),
                prompt_eval_count=count,
                prompt_tokens_in_range=None if count is None else low <= count <= high,
                eval_duration_s=seconds("eval_duration"),
                eval_count=final.get("eval_count"))
        if generation.error or final is None:
            raise Stop("model_failure", generation.error or "no_final_object")
        summary = phase.summary()
        if summary["max_pressure_level"] >= CRITICAL:
            raise Stop("aborted_critical", "critical_after_probe")
        if summary["max_pressure_level"] >= WARN:
            raise Stop("aborted_warn", "warn_after_probe")
        if summary["delta_swap_mb"] > 0 or summary["delta_swapouts"] > 0:
            raise Stop("aborted_swap", "any_swap_growth_in_probe")
        if phase.appeared:
            raise Stop("env_invalid", "foreign_process_in_probe")
        if phase.max_gap > MAX_GAP_S:
            raise Stop("env_invalid", "sampling_gap_in_probe", "sampling_gap")
        if not self.result["unload_confirmed"]:
            raise Stop("env_invalid", "model_not_unloaded")

    # ------------------------------------------------ entry

    def run(self) -> dict[str, Any]:
        r = self.result
        try:
            # Nothing is measured until the state of the Mac matches the requested level.
            self._require_state(self.config.initial_closed(), "level_mismatch")
            if self._loaded_models():
                raise Stop("env_invalid", "model_already_loaded")
            version = re.search(r"\d+\.\d+\.\d+", self.deps.runner.run(OLLAMA_VERSION).stdout)
            r["engine_version"] = version.group(0) if version else None
            build = self.deps.runner.run(("sysctl", "kern.osversion"))
            r["os_build"] = parse_sysctl(build.stdout).get("kern.osversion")
            r["script_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
            self._measure_effect()
            self._record_admit()
            self._run_probe()
            r["outcome"] = "ok"
            if r["context_observed"] is None:
                r["reason"] = "context_not_observed"  # the answer came before `ollama ps` saw it
        except Stop as stop:
            r["outcome"], r["reason"] = stop.outcome, stop.reason
            r["interrupt_reason"] = stop.interrupt
        except KeyboardInterrupt:
            r["outcome"], r["reason"] = "env_invalid", "interrupted_by_user"
        if r["interrupt_reason"] or ("probe" in self.phases and r["outcome"] != "ok"):
            r["evidence_class"] = "interrupted"
        summaries: dict[str, dict[str, Any]] = {}
        for phase in self._phase_history:
            if phase.samples:
                summaries.pop(phase.name, None)
                summaries[phase.name] = phase.summary()
        r["phases"] = summaries
        r["pre_attempts"] = [
            {"attempt": i, **phase.summary()}
            for i, phase in enumerate(
                (p for p in self._phase_history if p.name == "pre" and p.samples),
                start=1,
            )
        ]
        aborted = (r["admit_decision_pre"] or "").startswith("admit_aborted:")
        ending = [v for name, v in summaries.items() if name != "admit" or aborted]
        if ending:
            last = ending[-1]  # the probe, or the phase that ended the run
            for key in ("max_pressure_level", "delta_swap_mb", "delta_swapouts"):
                r[key] = last[key]
        return r

    def pause_after_run(self) -> None:
        """Protocol 5.4 step 7. Records the time really spent; Ctrl-C cuts the pause short."""
        r = self.result
        if "probe" not in self.phases or r["reason"] == "interrupted_by_user":
            return
        # The outcome goes to the log first: it must survive a kill during the pause.
        self.log("phase", name="post_run_pause", seconds=POST_RUN_PAUSE_S,
                 outcome=r["outcome"], reason=r["reason"])
        self.deps.announce(f"Пауза после прогона: {POST_RUN_PAUSE_S} с.")
        start = self.deps.monotonic()
        try:
            self.deps.sleep(POST_RUN_PAUSE_S)
        except KeyboardInterrupt:
            self.deps.announce("Пауза прервана: до следующей пробы выдержите 120–180 с.")
        r["post_run_pause_s"] = round(self.deps.monotonic() - start, 3)


# ---------------------------------------------------------------- command line


def _action_timeout(text: str) -> int:
    if not re.fullmatch(r"[0-9]{1,4}", text) or not 0 < int(text) <= ACTION_TIMEOUT_MAX_S:
        raise argparse.ArgumentTypeError(
            f"нужно целое число секунд от 1 до {ACTION_TIMEOUT_MAX_S}")
    return int(text)


def parse_args(argv: Sequence[str] | None) -> tuple[Config, Path]:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--level", required=True, choices=sorted(LEVELS),
                        help="состояние, в котором выполняется проба (после действия)")
    parser.add_argument("--action", default="none", choices=("none", "close", "open"),
                        help="что владелец сделает вручную между окнами")
    parser.add_argument("--app", action="append", default=[], choices=sorted(APP_PATTERNS),
                        help="программа действия; можно повторять")
    parser.add_argument("--action-timeout-s", type=_action_timeout, default=ACTION_TIMEOUT_S,
                        metavar="N",
                        help="сколько секунд ждать действия close/open, целое от 1 до "
                             f"{ACTION_TIMEOUT_MAX_S} (по умолчанию {ACTION_TIMEOUT_S})")
    parser.add_argument("--probe-type", default="4096-short", choices=sorted(PROBES))
    parser.add_argument("--block", required=True, help="номер или имя блока")
    parser.add_argument("--out-dir", required=True, type=Path,
                        help="каталог журналов вне репозитория, права 0700")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", args.block):
        parser.error("--block: 1–32 символа из A-Z, a-z, 0-9, _ и -")
    config = Config(args.level, args.action, tuple(dict.fromkeys(args.app)), args.probe_type,
                    args.block, args.action_timeout_s)
    problem = config.problem()
    if problem:
        parser.error(problem)
    return config, args.out_dir


def _interrupt(_signum: int, _frame: Any) -> None:
    raise KeyboardInterrupt


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    config, out_dir = parse_args(argv)
    deps = deps or Deps()
    try:
        directory = prepare_out_dir(out_dir)
    except OutDirError as exc:
        deps.announce(f"Отказ: {exc}")
        return EXIT_REFUSED
    stem = "-".join((config.block, config.level, config.probe_type,
                     time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(deps.wall())),
                     uuid.uuid4().hex[:8]))
    with create_private(directory / f"{stem}.jsonl") as stream:
        def log(record: dict[str, Any]) -> None:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()

        experiment = Experiment(config, deps, log)
        result = experiment.run()
        # Warnings that need the owner come before the pause, not two minutes later.
        if result["outcome"] in ("blocked_pre_critical", "aborted_critical"):
            deps.announce("CRITICAL: остановите весь блок, продолжение — в другой день (§6).")
        if result["unload_confirmed"] is False:
            deps.announce("Выгрузка модели не подтверждена: проверьте ollama ps и выгрузите "
                          f"{MODEL}.")
        experiment.pause_after_run()
        experiment.log("result", **result)
    with create_private(directory / f"{stem}.json") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    if experiment.peak_footprint_raw is not None:
        with create_private(directory / f"{stem}.peak-footprint.txt") as stream:
            stream.write(experiment.peak_footprint_raw)
    if experiment.peak_vm_stat_raw is not None:
        with create_private(directory / f"{stem}.peak-vm_stat.txt") as stream:
            stream.write(experiment.peak_vm_stat_raw)
    reason = result["refusal_code"] or result["reason"] or "без замечаний"
    deps.announce(f"Итог: {result['outcome']} ({reason}); "
                  f"журнал: {stem}.json")
    if result["outcome"] == "ok":
        return EXIT_OK
    refused = result["refusal_code"] or not result["phases"]
    return EXIT_REFUSED if refused else EXIT_NOT_OK


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _interrupt)  # unload the model on termination as well
    sys.exit(main())

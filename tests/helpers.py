"""Shared test helpers: call recorder, fake file system, synthetic snapshots.

No test touches the live system: every external program goes through
RecordingRunner, which still enforces the production allowlist.
"""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mmo.cli import Context, main  # noqa: E402
from mmo.identity import OLLAMA_INFO_PLIST  # noqa: E402
from mmo.metrics import SYSCTL_NAMES, RawSnapshot, compute_snapshot, split_warnings  # noqa: E402
from mmo.redact import Redactor  # noqa: E402
from mmo.runner import Result, check_argv, check_change_argv  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "research"
BUILD = "25G342"
PAGE = 16384
USABLE_BYTES = 16321478656
USABLE_PAGES = USABLE_BYTES // PAGE  # 996184
DEFAULT_RESIDUAL = 400
BOOT = 1797590667
T0 = 1797597426.0
FAKE_USER = "testuser"
FAKE_HOME = "/Users/testuser"
# The engine build of the calibration runs, installed on the fake Mac.
OLLAMA_APP = {OLLAMA_INFO_PLIST: {"CFBundleShortVersionString": "0.40.23"}}

FORBIDDEN_PREFIXES = (
    ("sudo",), ("kill",), ("pkill",), ("killall",),
    ("launchctl", "disable"), ("launchctl", "bootout"), ("launchctl", "enable"),
    ("launchctl", "bootstrap"), ("launchctl", "unload"), ("launchctl", "load"),
    ("launchctl", "kickstart"), ("launchctl", "remove"), ("pluginkit", "-e"),
    ("defaults", "write"), ("memory_pressure",), ("purge",),
)

VM_LABELS = {
    "free": "Pages free", "active": "Pages active", "inactive": "Pages inactive",
    "speculative": "Pages speculative", "throttled": "Pages throttled",
    "wired": "Pages wired down", "purgeable": "Pages purgeable",
    "faults": '"Translation faults"', "copy_on_write": "Pages copy-on-write",
    "zero_filled": "Pages zero filled", "reactivated": "Pages reactivated",
    "purged": "Pages purged", "file_backed": "File-backed pages",
    "anonymous": "Anonymous pages", "compressor_stored": "Pages stored in compressor",
    "compressor_occupied": "Pages occupied by compressor", "decompressions": "Decompressions",
    "compressions": "Compressions", "pageins": "Pageins", "pageouts": "Pageouts",
    "swapins": "Swapins", "swapouts": "Swapouts",
}


def balanced_counters(total_pages: int = USABLE_PAGES, residual: int = DEFAULT_RESIDUAL,
                      **overrides: int) -> dict[str, int]:
    c = {"free": 200000, "speculative": 50000, "active": 300000, "inactive": 250000,
         "throttled": 0, "wired": 120000}
    c["compressor_occupied"] = total_pages - residual - sum(c.values())
    c.update(file_backed=300000, anonymous=300000, purgeable=10000, compressor_stored=150000,
             faults=1000, copy_on_write=10, zero_filled=10, reactivated=10, purged=10,
             decompressions=10, compressions=20, pageins=100, pageouts=1000, swapins=0,
             swapouts=0)
    c.update(overrides)
    return c


def vm_stat_text(counters: dict[str, int], page_size: int = PAGE) -> str:
    lines = [f"Mach Virtual Memory Statistics: (page size of {page_size} bytes)"]
    for key, label in VM_LABELS.items():
        if key in counters:
            lines.append(f"{label + ':':<44}{counters[key]:>12}.")
    return "\n".join(lines) + "\n"


def sysctl_values(page_size: int | None = PAGE, usable: int = USABLE_BYTES, level: Any = 1,
                  swap_mb: float = 0.0, ms_level: int = 80, boot: int = BOOT) -> dict[str, str]:
    values = {
        "hw.memsize": "17179869184",
        "hw.memsize_usable": str(usable),
        "kern.memorystatus_vm_pressure_level": str(level),
        "kern.memorystatus_level": str(ms_level),
        "vm.swapusage": f"total = 2048.00M  used = {swap_mb:.2f}M  free = 0.00M  (encrypted)",
        "kern.boottime": f"{{ sec = {boot}, usec = 0 }} Fri Dec 18 11:44:27 2026",
    }
    if page_size is not None:
        values["hw.pagesize"] = str(page_size)
    if level is None:
        del values["kern.memorystatus_vm_pressure_level"]
    return values


def make_point(ts: float = T0, *, counters: dict[str, int] | None = None, level: Any = 1,
               swap_mb: float = 0.0, boot: int | None = BOOT, build: str | None = BUILD,
               page_size: int = PAGE) -> dict[str, Any]:
    counters = counters or balanced_counters(USABLE_BYTES // page_size)
    raw = RawSnapshot(timestamp=ts, sysctl=sysctl_values(page_size, level=level, swap_mb=swap_mb),
                      vm_stat_text=vm_stat_text(counters, page_size), build=build, boot_time=boot)
    point, _ = split_warnings(compute_snapshot(raw))
    if boot is None:
        point["boot_time"] = None
    return point


def make_window(n: int = 61, step: float = 10.0, *, levels: Sequence[Any] | None = None,
                swap_mb: Sequence[float] | None = None, pageouts: Sequence[int] | None = None,
                swapouts: Sequence[int] | None = None, boot: int | None = BOOT,
                build: str | None = BUILD,
                ) -> list[dict[str, Any]]:
    points = []
    for i in range(n):
        counters = balanced_counters(
            pageouts=pageouts[i] if pageouts else 1000,
            swapouts=swapouts[i] if swapouts else 0,
        )
        points.append(make_point(
            T0 + i * step, counters=counters,
            level=levels[i] if levels else 1,
            swap_mb=swap_mb[i] if swap_mb else 512.0,  # stable non-zero swap
            boot=boot,
            build=build,
        ))
    return points


class RecordingRunner:
    """Replaces system calls. Records every argv; enforces the production allowlist."""

    def __init__(self, handler: Callable[[list[str]], Result | None] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.handler = handler

    def run(self, argv: Sequence[str]) -> Result:
        argv = list(argv)
        self.calls.append(argv)
        check_argv(argv)
        if self.handler:
            res = self.handler(argv)
            if res is not None:
                return res
        return Result(1, "", "not mocked")

    def forbidden_calls(self) -> list[list[str]]:
        return [c for c in self.calls
                if any(tuple(c[:len(p)]) == p for p in FORBIDDEN_PREFIXES)]


class FakeClock:
    """Wall clock (call it or set `now`) and a monotonic one that only sleep() moves."""

    def __init__(self, start: float = T0) -> None:
        self.now = start
        self.elapsed = 0.0

    def __call__(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.elapsed += seconds


class FakeFS:
    def __init__(self, files: dict[str, Any] | None = None) -> None:
        self.files = files or {}

    def listdir(self, path: str) -> list[str]:
        prefix = path.rstrip("/") + "/"
        names = sorted({p[len(prefix):].split("/")[0] for p in self.files if p.startswith(prefix)})
        if not names:
            raise FileNotFoundError(path)
        return names

    def load_plist(self, path: str) -> Any:
        value = self.files[path]
        if isinstance(value, Exception):
            raise value
        return value

    def stat_key(self, path: str) -> tuple[int, int] | None:
        return (hash(path) & 0xFFFF, 1) if path.startswith("/") else None


class SystemState:
    """Mutable fake of the read-only command outputs used by the CLI."""

    def __init__(self) -> None:
        self.sysctl = sysctl_values()
        self.counters = balanced_counters()
        self.build = BUILD
        self.vm_ok = True
        self.print_disabled = {"gui/501": "\n\tdisabled services = {\n\t}\n",
                               "system": "\n\tdisabled services = {\n\t}\n"}
        self.print_domain = {"gui/501": "gui/501 = {\n\tservices = {\n\t}\n}\n",
                             "system": "system = {\n\tservices = {\n\t}\n}\n"}
        self.ps = "    1     1000 Fri Dec 18 11:44:27 2026\n"
        self.codesign: dict[str, str] = {}
        self.footprint = ("System auxiliary data:\n    boot_carveout:   819 MB\n"
                          "    sys_footprint:   8429 MB\n")
        self.on_vm_stat: Callable[[SystemState], None] | None = None

    def handle(self, argv: list[str]) -> Result | None:
        prog = argv[0]
        if prog == "sw_vers":
            return Result(0, f"ProductName:\tmacOS\nProductVersion:\t26.7.3\n"
                             f"BuildVersion:\t{self.build}\n", "")
        if prog == "sysctl":
            out = "".join(f"{n}: {self.sysctl[n]}\n" for n in argv[1:] if n in self.sysctl)
            return Result(0 if out else 1, out, "")
        if prog == "vm_stat":
            if self.on_vm_stat:
                self.on_vm_stat(self)
            return Result(0, vm_stat_text(self.counters), "") if self.vm_ok else Result(1, "", "x")
        if prog == "footprint":
            return Result(0, self.footprint, "")
        if prog == "launchctl" and argv[1] == "print-disabled":
            text = self.print_disabled.get(argv[2])
            return Result(0, text, "") if text is not None else Result(113, "", "no domain")
        if prog == "launchctl" and argv[1] == "print":
            text = self.print_domain.get(argv[2])
            return Result(0, text, "") if text is not None else Result(113, "", "no domain")
        if prog == "ps":
            return Result(0, self.ps, "")
        if prog == "codesign":
            text = self.codesign.get(argv[2])
            return Result(0, "", text) if text is not None else Result(1, "", "not signed")
        return None


class FakeChanger:
    """Replaces LaunchctlChanger: changes only the overrides of a SystemState.

    Enforces the production allowlist. `codes` gives the exit code of the n-th call.
    """

    def __init__(self, state: SystemState | None = None, codes: Sequence[int] = ()) -> None:
        self.state = state
        self.codes = list(codes)
        self.calls: list[list[str]] = []

    def run(self, argv: Sequence[str]) -> Result:
        argv = list(argv)
        self.calls.append(argv)
        check_change_argv(argv, 501)
        if self.state is None:
            raise AssertionError(f"a change was not expected: {argv}")
        code = self.codes.pop(0) if self.codes else 0
        if code == 0:
            domain, label = argv[2].rsplit("/", 1)
            lines = [line for line in self.state.print_disabled[domain].splitlines()
                     if f'"{label}"' not in line]
            word = "disabled" if argv[1] == "disable" else "enabled"
            lines.insert(2, f'\t\t"{label}" => {word}')
            self.state.print_disabled[domain] = "\n".join(lines) + "\n"
        return Result(code, "", "" if code == 0 else "x")


def spiking_state(residuals: dict[int, int]) -> SystemState:
    """State whose n-th vm_stat call reports residuals[n]; other calls stay balanced."""
    state = SystemState()
    calls = {"n": 0}

    def on_vm_stat(s: SystemState) -> None:
        s.counters = balanced_counters(residual=residuals.get(calls["n"], DEFAULT_RESIDUAL))
        calls["n"] += 1

    state.on_vm_stat = on_vm_stat
    return state


def run_cli(argv: list[str], state: SystemState | None = None, *, fs: FakeFS | None = None,
            clock: FakeClock | None = None,
            footprint_fn: Callable[[int], tuple[int | None, str | None]] | None = None,
            gpu_limit: tuple[int | None, str | None] = (None, "not queried in tests"),
            process_paths: dict[int, str] | None = None,
            changer: FakeChanger | None = None,
            ) -> tuple[int, str, str, RecordingRunner]:
    state = state or SystemState()
    runner = RecordingRunner(state.handle)
    clock = clock or FakeClock()
    out, err = io.StringIO(), io.StringIO()
    ctx = Context(runner=runner, changer=changer or FakeChanger(), clock=clock, sleep=clock.sleep,
                  monotonic=clock.monotonic, redactor=Redactor(FAKE_HOME, FAKE_USER),
                  uid=501, home=FAKE_HOME, fs=fs or FakeFS(dict(OLLAMA_APP)),
                  footprint_fn=footprint_fn or (lambda pid: (None, "denied")),
                  gpu_limit_fn=lambda: gpu_limit, process_path_fn=(process_paths or {}).get,
                  self_pid=4242, stdout=out, stderr=err)
    code = main(argv, ctx)
    return code, out.getvalue(), err.getvalue(), runner


def parse_stdout(text: str) -> dict[str, Any]:
    """stdout must be exactly one JSON object followed by a newline."""
    assert text.endswith("\n") and text.count("\n") == 1, "stdout must hold one JSON line"
    return json.loads(text)


SYSCTL_ALL = SYSCTL_NAMES

"""The only place that starts external programs.

Every call passes check_argv(), a closed allowlist of read-only commands
(Safety-Policy.md: "Разрешённые операции выбираются из закрытого перечисления").
Anything else raises PolicyViolation before a process is created. There is
no shell, no sudo and no state-changing subcommand in the allowlist.
"""

from __future__ import annotations

import re
import subprocess  # noqa: S404 - the single sanctioned use, guarded by check_argv
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


class PolicyViolation(Exception):
    """A requested operation is outside the read-only allowlist."""


ABSOLUTE_PATHS = {
    "sysctl": "/usr/sbin/sysctl",
    "vm_stat": "/usr/bin/vm_stat",
    "sw_vers": "/usr/bin/sw_vers",
    "footprint": "/usr/bin/footprint",
    "launchctl": "/bin/launchctl",
    "ps": "/bin/ps",
    "codesign": "/usr/bin/codesign",
}

PS_ARGV = ("ps", "-axo", "pid=,rss=,lstart=")
SYSCTL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
LAUNCHCTL_TARGET_RE = re.compile(r"^(system|gui/\d+)(/[A-Za-z0-9._@\-]+)?$")
LAUNCHCTL_DOMAIN_RE = re.compile(r"^(system|gui/\d+)$")
SAFE_PATH_RE = re.compile(r"^/[^\x00\n]*$")


def check_argv(argv: Sequence[str]) -> None:
    """Raise PolicyViolation unless argv is one of the allowed read-only invocations."""
    if not argv or not all(isinstance(a, str) for a in argv):
        raise PolicyViolation("empty or non-string argv")
    prog, args = argv[0], list(argv[1:])
    if prog not in ABSOLUTE_PATHS:
        raise PolicyViolation(f"program not in read-only allowlist: {prog}")
    if prog == "sysctl":
        if not args or not all(SYSCTL_NAME_RE.match(a) for a in args):
            raise PolicyViolation("sysctl accepts only variable names (no -w, no assignment)")
        return
    if prog in ("vm_stat", "sw_vers"):
        if args:
            raise PolicyViolation(f"{prog} takes no arguments here")
        return
    if prog == "footprint":
        if args != ["--sysFootprint"]:
            raise PolicyViolation("footprint is allowed only as 'footprint --sysFootprint'")
        return
    if prog == "launchctl":
        if len(args) != 2:
            raise PolicyViolation("launchctl takes exactly a read subcommand and a target")
        sub, target = args
        if sub == "print" and LAUNCHCTL_TARGET_RE.match(target):
            return
        if sub == "print-disabled" and LAUNCHCTL_DOMAIN_RE.match(target):
            return
        raise PolicyViolation(f"launchctl subcommand not allowed: {sub}")
    if prog == "ps":
        if tuple(argv) != PS_ARGV:
            raise PolicyViolation("ps is allowed only with fixed columns (no arguments)")
        return
    if prog == "codesign":
        if len(args) == 2 and args[0] == "-dvvv" and SAFE_PATH_RE.match(args[1]):
            return
        raise PolicyViolation("codesign is allowed only as 'codesign -dvvv <absolute path>'")
    raise PolicyViolation(f"no rule for {prog}")  # pragma: no cover


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str
    stderr: str


class Runner(Protocol):
    def run(self, argv: Sequence[str]) -> Result: ...


class SubprocessRunner:
    """Runs allowlisted commands with a fixed environment, no shell and no stdin."""

    def __init__(self, timeout_s: float = 30.0) -> None:
        self._timeout = timeout_s

    def run(self, argv: Sequence[str]) -> Result:
        check_argv(argv)
        full = [ABSOLUTE_PATHS[argv[0]], *argv[1:]]
        try:
            proc = subprocess.run(  # noqa: S603 - argv validated by check_argv, no shell
                full,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                stdin=subprocess.DEVNULL,
                env={"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
                check=False,
            )
        except FileNotFoundError:
            return Result(127, "", f"{argv[0]}: not found")
        except subprocess.TimeoutExpired:
            return Result(124, "", f"{argv[0]}: timed out")
        except OSError as exc:
            return Result(126, "", f"{argv[0]}: {exc.strerror or 'os error'}")
        return Result(proc.returncode, proc.stdout, proc.stderr)

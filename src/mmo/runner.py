"""The only place that starts external programs.

Every read passes check_argv(), a closed allowlist of read-only commands
(Safety-Policy.md: "Разрешённые операции выбираются из закрытого перечисления").
Anything else raises PolicyViolation before a process is created. There is
no shell, no sudo and no state-changing subcommand in the allowlist.

A change goes through a separate class, LaunchctlChanger, with its own allowlist of two
operations: `launchctl disable` and `launchctl enable` of one job in gui/<uid> of the caller.
Only mmo.executor uses it, after a preview and a confirmation (`plan --apply`, `rollback`).
"""

from __future__ import annotations

import os
import re
import subprocess  # noqa: S404 - the single sanctioned use, guarded by the allowlists
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


class PolicyViolation(Exception):
    """A requested operation is outside the allowlist."""


ABSOLUTE_PATHS = {
    "sysctl": "/usr/sbin/sysctl",
    "vm_stat": "/usr/bin/vm_stat",
    "sw_vers": "/usr/bin/sw_vers",
    "footprint": "/usr/bin/footprint",
    "launchctl": "/bin/launchctl",
    "ps": "/bin/ps",
    "codesign": "/usr/bin/codesign",
    "pgrep": "/usr/bin/pgrep",
    "ollama": "/usr/local/bin/ollama",
    "mmo": "/usr/local/bin/mmo",
}

PS_ARGV = ("ps", "-axo", "pid=,rss=,lstart=")
SYSCTL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
LAUNCHCTL_TARGET_RE = re.compile(r"^(system|gui/\d+)(/[A-Za-z0-9._@\-]+)?$")
LAUNCHCTL_DOMAIN_RE = re.compile(r"^(system|gui/\d+)$")
SAFE_PATH_RE = re.compile(r"^/[^\x00\n]*$")
OLLAMA_MODEL = "qwen3.5:4b"
OLLAMA_ALLOWED_ARGV = frozenset({
    ("ollama", "ps"),
    ("ollama", "--version"),
    ("ollama", "stop", OLLAMA_MODEL),
})
# The tool itself, for the experiment probe: only the read-only verdict on the tested model.
MMO_ALLOWED_ARGV = frozenset(
    ("mmo", "admit", OLLAMA_MODEL, "--context", context, "--batch", "1", "--kv-bits", "16",
     "--json")
    for context in ("4096", "8192")
)
PGREP_FIXED_PATTERNS = frozenset({
    r"^(/Users/[^/]+)?/Applications/Google Chrome\.app/",
    r"^(/Users/[^/]+)?/Applications/(Cursor|Visual Studio Code)\.app/",
    r"^(/Users/[^/]+)?/Applications/OrbStack\.app/",
    r"(^|/)ollama serve$",
})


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
    if prog == "pgrep":
        if (
            len(args) == 3
            and args[0] == "-a"
            and args[1] == "-f"
            and args[2] in PGREP_FIXED_PATTERNS
        ):
            return
        if (
            len(args) == 4
            and args[0] == "-P"
            and args[1].isascii()
            and args[1].isdigit()
            and args[2] == "-f"
            and args[3] == "runner"
        ):
            return
        raise PolicyViolation(
            "pgrep is allowed only with fixed experiment patterns or runner lookup")
    if prog == "ollama":
        if tuple(argv) in OLLAMA_ALLOWED_ARGV:
            return
        raise PolicyViolation(
            "ollama is allowed only for ps, --version, or stop of the tested model")
    if prog == "mmo":
        if tuple(argv) in MMO_ALLOWED_ARGV:
            return
        raise PolicyViolation("mmo is allowed only for admit of the tested model, fixed options")
    raise PolicyViolation(f"no rule for {prog}")  # pragma: no cover


CHANGE_SUBCOMMANDS = frozenset({"disable", "enable"})
CHANGE_TARGET_RE = re.compile(r"^gui/(\d+)/([A-Za-z0-9._@\-]+)$")


def check_change_argv(argv: Sequence[str], uid: int) -> None:
    """Raise PolicyViolation unless argv changes the launch of one own third-party job."""
    if len(argv) != 3 or argv[0] != "launchctl" or argv[1] not in CHANGE_SUBCOMMANDS:
        raise PolicyViolation("only 'launchctl disable|enable <target>' may change state")
    match = CHANGE_TARGET_RE.match(argv[2])
    if match is None or match.group(1) != str(uid) or uid == 0:
        raise PolicyViolation("a change is allowed only in gui/<uid> of the current user")
    if match.group(2).startswith("com.apple."):
        raise PolicyViolation("Apple jobs are never changed")


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str
    stderr: str


class Runner(Protocol):
    def run(self, argv: Sequence[str]) -> Result: ...


def _execute(argv: Sequence[str], timeout_s: float) -> Result:
    full = [ABSOLUTE_PATHS[argv[0]], *argv[1:]]
    env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
    if argv[0] == "ollama":
        env["HOME"] = os.path.expanduser("~")
    try:
        proc = subprocess.run(  # noqa: S603 - argv validated by the callers, no shell
            full,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            stdin=subprocess.DEVNULL,
            env=env,
            check=False,
        )
    except FileNotFoundError:
        return Result(127, "", f"{argv[0]}: not found")
    except subprocess.TimeoutExpired:
        return Result(124, "", f"{argv[0]}: timed out")
    except OSError as exc:
        return Result(126, "", f"{argv[0]}: {exc.strerror or 'os error'}")
    return Result(proc.returncode, proc.stdout, proc.stderr)


class SubprocessRunner:
    """Runs allowlisted read-only commands with a fixed environment, no shell and no stdin."""

    def __init__(self, timeout_s: float = 30.0) -> None:
        self._timeout = timeout_s

    def run(self, argv: Sequence[str]) -> Result:
        check_argv(argv)
        return _execute(argv, self._timeout)


class LaunchctlChanger:
    """Turns the background launch of one job off or on. Never stops a running process."""

    def __init__(self, timeout_s: float = 30.0) -> None:
        self._timeout = timeout_s

    def run(self, argv: Sequence[str]) -> Result:
        check_change_argv(argv, os.getuid())
        return _execute(argv, self._timeout)

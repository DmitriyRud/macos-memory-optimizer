"""Read-only launchd service inventory (Service-Management.md).

The job key is (domain, Label). Layers (definition, launch policy,
registration, execution, protection, memory) are kept independent. The
identity tuple is (domain, Label, plist_path, executable_path, team_id,
apple_platform_binary). graph_complete is always false.
"""

from __future__ import annotations

import fnmatch
import os
import plistlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from mmo.envelope import metric, rfc3339, unknown
from mmo.parsers import ProcessRow, Signature

# ------------------------------------------------------------------ sources

APPLE_SOURCE_CLASSES = frozenset({"SSV", "CRYPTEX", "APPLE_LIBRARY"})
S1_SOURCE_CLASSES = frozenset({"LOCAL", "USER"})  # /Library/LaunchAgents, <HOME>/Library/...

SYSTEM_DIRS = (
    "/System/Library/LaunchDaemons",
    "/System/Cryptexes/App/System/Library/LaunchDaemons",
    "/System/Cryptexes/OS/System/Library/LaunchDaemons",
    "/Library/Apple/System/Library/LaunchDaemons",
    "/Library/LaunchDaemons",
)
GUI_DIRS = (
    "/System/Library/LaunchAgents",
    "/System/Cryptexes/App/System/Library/LaunchAgents",
    "/System/Cryptexes/OS/System/Library/LaunchAgents",
    "/Library/Apple/System/Library/LaunchAgents",
    "/Library/LaunchAgents",
)

LIMITATIONS = [
    "graph_complete=false: IPC consumers are unknown; links by name are presumptive.",
    "BTM (Background Task Management) is UNKNOWN without the consented read-only root mode, "
    "which is not shipped in this MVP.",
    "LoginItems, SMAppService helpers, PlugInKit/ExtensionKit extensions, LaunchAngels and XPC "
    "services inside bundles are not inventoried in this MVP.",
    "A loaded job without a PID may be waiting for a trigger; that is an inference, "
    "not proof that it is disabled.",
]


def source_class(path: str, home: str | None) -> str:
    if path.startswith("/System/Cryptexes/"):
        return "CRYPTEX"
    if path.startswith("/System/"):
        return "SSV"
    if path.startswith("/Library/Apple/"):
        return "APPLE_LIBRARY"
    if path.startswith("/Library/"):
        return "LOCAL"
    if home and path.startswith(home.rstrip("/") + "/"):
        return "USER"
    return "OTHER"


class FileSystem(Protocol):
    def listdir(self, path: str) -> list[str]: ...
    def load_plist(self, path: str) -> Any: ...
    def stat_key(self, path: str) -> tuple[int, int] | None: ...


class RealFileSystem:
    """Read-only file access. Nothing is ever written."""

    def listdir(self, path: str) -> list[str]:
        return sorted(os.listdir(path))

    def load_plist(self, path: str) -> Any:
        with open(path, "rb") as fh:
            return plistlib.load(fh)

    def stat_key(self, path: str) -> tuple[int, int] | None:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return st.st_ino, st.st_mtime_ns


# ------------------------------------------------------------------ definitions


@dataclass
class Definition:
    plist_path: str
    source_class: str
    label: str | None = None
    executable: str | None = None
    disabled_key: bool | None = None
    keep_alive: Any = None
    run_at_load: bool | None = None
    mach_services: list[str] = field(default_factory=list)
    launch_events: list[str] = field(default_factory=list)
    associated_bundle_ids: list[str] = field(default_factory=list)
    other_triggers: list[str] = field(default_factory=list)
    read_error: str | None = None


def definition_from_plist(path: str, data: Any, home: str | None) -> Definition:
    defn = Definition(plist_path=path, source_class=source_class(path, home))
    if not isinstance(data, dict):
        defn.read_error = "plist root is not a dictionary"
        return defn
    label = data.get("Label")
    defn.label = label if isinstance(label, str) and label else None
    program = data.get("Program")
    args = data.get("ProgramArguments")
    if isinstance(program, str):
        defn.executable = program
    elif isinstance(args, list) and args and isinstance(args[0], str):
        defn.executable = args[0]
    disabled = data.get("Disabled")
    defn.disabled_key = disabled if isinstance(disabled, bool) else None
    defn.keep_alive = data.get("KeepAlive") if isinstance(data.get("KeepAlive"),
                                                         (bool, dict)) else None
    rat = data.get("RunAtLoad")
    defn.run_at_load = rat if isinstance(rat, bool) else None
    mach = data.get("MachServices")
    defn.mach_services = sorted(mach.keys()) if isinstance(mach, dict) else []
    events = data.get("LaunchEvents")
    defn.launch_events = sorted(events.keys()) if isinstance(events, dict) else []
    assoc = data.get("AssociatedBundleIdentifiers")
    if isinstance(assoc, str):
        defn.associated_bundle_ids = [assoc]
    elif isinstance(assoc, list):
        defn.associated_bundle_ids = [a for a in assoc if isinstance(a, str)]
    defn.other_triggers = [k for k in ("StartInterval", "StartCalendarInterval", "WatchPaths",
                                       "QueueDirectories", "Sockets", "StartOnMount")
                           if k in data]
    if defn.label is None:
        defn.read_error = "Label missing"
    return defn


def discover_definitions(fs: FileSystem, domain: str, home: str | None
                         ) -> tuple[list[Definition], list[dict[str, str]]]:
    dirs = list(SYSTEM_DIRS if domain == "system" else GUI_DIRS)
    if domain != "system" and home:
        dirs.append(os.path.join(home, "Library", "LaunchAgents"))
    defs: list[Definition] = []
    warnings: list[dict[str, str]] = []
    for d in dirs:
        try:
            names = fs.listdir(d)
        except FileNotFoundError:
            continue
        except OSError:
            warnings.append({"code": "definition_dir_unreadable", "field": "definition",
                             "message": f"cannot list {d}"})
            continue
        for name in names:
            if not name.endswith(".plist"):
                continue
            path = f"{d}/{name}"
            try:
                data = fs.load_plist(path)
            except Exception:  # noqa: BLE001 - any parse failure makes the entry UNKNOWN
                defs.append(Definition(plist_path=path, source_class=source_class(path, home),
                                       read_error="plist unreadable"))
                continue
            defs.append(definition_from_plist(path, data, home))
    return defs, warnings


# ------------------------------------------------------------------ knowledge base


@dataclass(frozen=True)
class KBEntry:
    pattern: str  # fnmatch pattern over Label
    classification: str  # CRITICAL
    note: str
    last_verified_build: str | None  # None: the labels were never seen on a live system


# Conservative: third-party security, device-management and remote-access agents are never
# planned. Losing remote access can lock the owner out of the machine (owner decision, Q3).
# Only RealVNC was seen on the owner's machine. The labels of the other programs come from
# their public names, so they give NEEDS_VERIFICATION on every build, never CRITICAL.
KNOWLEDGE_BASE: tuple[KBEntry, ...] = (
    KBEntry("com.crowdstrike.*", "CRITICAL", "endpoint security", "25G342"),
    KBEntry("com.sentinelone.*", "CRITICAL", "endpoint security", "25G342"),
    KBEntry("com.jamf*", "CRITICAL", "device management", "25G342"),
    KBEntry("com.microsoft.intune*", "CRITICAL", "device management", "25G342"),
    KBEntry("com.kandji.*", "CRITICAL", "device management", "25G342"),
    KBEntry("com.objective-see.*", "CRITICAL", "security tool", "25G342"),
    KBEntry("com.malwarebytes.*", "CRITICAL", "security tool", "25G342"),
    KBEntry("com.realvnc.*", "CRITICAL", "remote access", "25G450"),
    KBEntry("com.teamviewer.*", "CRITICAL", "remote access", None),
    KBEntry("com.philandro.anydesk*", "CRITICAL", "remote access", None),
    KBEntry("com.anydesk*", "CRITICAL", "remote access", None),
    KBEntry("org.chromium.chromoting*", "CRITICAL", "remote access", None),
    KBEntry("com.google.chromeremotedesktop*", "CRITICAL", "remote access", None),
    KBEntry("com.edovia.*", "CRITICAL", "remote access", None),  # Screens, Screens Connect
)

# Second line of defence: a remote-access program under a label the table does not know.
# It looks at the label and the program path; a false match only keeps one more job enabled.
REMOTE_ACCESS_RE = re.compile(
    r"teamviewer|anydesk|vnc|chromoting|remote[ ._-]?desktop|screens[ ._-]?connect|edovia"
    r"|/screens[ 0-9]*\.app/|rustdesk|splashtop|nomachine|logmein|jump[ ._-]?desktop|parsec"
    r"|screen[ ._-]?sharing",
    re.IGNORECASE,
)

# The LaunchAgent of `mmo collect` (README, "Optional manual scheduling"). It is not protected,
# but a plan that turns off the measurements it is based on makes no sense.
OWN_LABELS = frozenset({"local.mmo.collect"})


def is_remote_access(label: str, executable: str | None) -> bool:
    return bool(REMOTE_ACCESS_RE.search(label) or REMOTE_ACCESS_RE.search(executable or ""))


SECURITY_COMPONENT_RE = re.compile(r"(xprotect|\bmrt\b|com\.apple\.mrt)", re.IGNORECASE)


# ------------------------------------------------------------------ classification


@dataclass
class Protection:
    # PROTECTED | CRITICAL | IDENTITY_MISMATCH | UNKNOWN | NEEDS_VERIFICATION | UNPROTECTED
    cls: str
    reasons: list[str]


def classify(label: str, defs: list[Definition], signature: Signature | None,
             build: str | None, verified_builds: frozenset[str],
             kb: tuple[KBEntry, ...] = KNOWLEDGE_BASE) -> Protection:
    if not defs:
        return Protection("UNKNOWN", ["definition_not_found"])
    if len(defs) > 1:
        return Protection("UNKNOWN", ["definition_conflict"])
    defn = defs[0]
    if defn.read_error:
        return Protection("UNKNOWN", [f"definition_unreadable: {defn.read_error}"])
    apple_label = label.startswith("com.apple.")
    apple_source = defn.source_class in APPLE_SOURCE_CLASSES
    if SECURITY_COMPONENT_RE.search(label) and apple_source:
        return Protection("PROTECTED", ["security_component", f"source:{defn.source_class}"])
    if apple_label and not apple_source:
        return Protection("IDENTITY_MISMATCH",
                          ["com.apple label outside SSV/Cryptex//Library/Apple"])
    if apple_source:
        if signature and signature.error is None and signature.platform_binary is False \
                and signature.team_id is not None:
            return Protection("IDENTITY_MISMATCH",
                              ["Apple location but executable is not an Apple platform binary"])
        return Protection("PROTECTED", [f"source:{defn.source_class}"])
    if defn.executable is None or not defn.executable.startswith("/"):
        return Protection("UNKNOWN", ["executable_unresolved"])
    if signature is None or signature.error:
        return Protection("UNKNOWN", ["signature_unavailable"])
    if signature.platform_binary:
        # Includes a third-party plist that runs an Apple platform binary (for example a
        # shell): PROTECTED by signature, per Service-Management.md.
        return Protection("PROTECTED", ["apple_platform_binary"])
    for entry in kb:
        if fnmatch.fnmatchcase(label, entry.pattern):
            if entry.last_verified_build is None:
                return Protection("NEEDS_VERIFICATION",
                                  [f"kb:{entry.note} (label not verified on a live system)"])
            if entry.last_verified_build == build:
                return Protection(entry.classification, [f"kb:{entry.note}"])
            return Protection("NEEDS_VERIFICATION",
                              [f"kb entry verified on {entry.last_verified_build}, not {build}"])
    if is_remote_access(label, defn.executable):
        return Protection("NEEDS_VERIFICATION", ["remote access by label or program path"])
    if build not in verified_builds:
        return Protection("NEEDS_VERIFICATION", [f"unverified build {build}"])
    return Protection("UNPROTECTED", ["third-party background job"])


# ------------------------------------------------------------------ inventory


@dataclass
class DomainInputs:
    domain: str
    definitions: list[Definition]
    overrides: dict[str, str]
    overrides_complete: bool
    loaded: dict[str, int | None]
    loaded_complete: bool


SignatureFn = Callable[[str], Signature]
FootprintFn = Callable[[int], tuple[int | None, str | None]]
ProcessFn = Callable[[], dict[int, ProcessRow] | None]


def _override_state(label: str, inputs: DomainInputs) -> str:
    if not inputs.overrides_complete:
        return "UNKNOWN"
    return inputs.overrides.get(label, "ABSENT")


def _effective_policy(override: str, defn: Definition | None) -> str:
    if override in ("EXPLICIT_ENABLED", "EXPLICIT_DISABLED"):
        return override
    if override == "ABSENT" and defn is not None and not defn.read_error:
        return "DISABLED_BY_DEFINITION" if defn.disabled_key else "ENABLED_BY_DEFAULT"
    return "UNKNOWN"


def _triggers(defn: Definition | None) -> list[str]:
    if defn is None:
        return []
    out: list[str] = []
    if defn.run_at_load:
        out.append("RunAtLoad")
    if defn.keep_alive:
        out.append("KeepAlive")
    if defn.mach_services:
        out.append(f"MachServices({len(defn.mach_services)})")
    out.extend(f"LaunchEvents:{e}" for e in defn.launch_events)
    out.extend(defn.other_triggers)
    return out


def _restart(defn: Definition | None) -> Any:
    if defn is None:
        return None
    if isinstance(defn.keep_alive, bool):
        return "always" if defn.keep_alive else "never"
    if isinstance(defn.keep_alive, dict):
        return "conditional:" + ",".join(sorted(defn.keep_alive.keys()))
    return "not set"


def build_inventory(inputs: DomainInputs, *, build: str | None, verified_builds: frozenset[str],
                    signature_fn: SignatureFn, footprint_fn: FootprintFn,
                    processes: ProcessFn) -> list[dict[str, Any]]:
    # Definitions without a Label have no job key; the CLI reports them as a warning.
    by_label: dict[str, list[Definition]] = {}
    for d in inputs.definitions:
        if d.label:
            by_label.setdefault(d.label, []).append(d)
    labels = sorted(set(by_label) | set(inputs.overrides) | set(inputs.loaded))
    procs_before = processes()
    records = []
    for label in labels:
        defs = by_label.get(label, [])
        defn = defs[0] if len(defs) == 1 else None
        sig: Signature | None = None
        if defn and not defn.read_error and defn.source_class not in APPLE_SOURCE_CLASSES \
                and defn.executable and defn.executable.startswith("/"):
            sig = signature_fn(defn.executable)
        prot = classify(label, defs, sig, build, verified_builds)
        override = _override_state(label, inputs)

        if label in inputs.loaded:
            loaded: bool | None = True
        elif inputs.loaded_complete:
            loaded = False
        else:
            loaded = None
        pid = inputs.loaded.get(label)
        running: dict[str, Any]
        footprint = unknown("bytes", "gauge", "proc_pid_rusage ri_phys_footprint",
                            "service is not running")
        if loaded is None:
            running = {"state": "UNKNOWN", "pid": None, "start": None,
                       "note": "registration listing incomplete"}
            footprint = unknown("bytes", "gauge", "proc_pid_rusage ri_phys_footprint",
                                "registration listing incomplete")
        elif pid is None:
            running = {"state": "NOT_RUNNING", "pid": None, "start": None,
                       "note": "loaded without PID may be waiting for an event (inference)"
                       if loaded else None}
        else:
            row = (procs_before or {}).get(pid)
            start = rfc3339(row.start_epoch) if row else None
            running = {"state": "RUNNING", "pid": pid, "start": start, "note": None}
            footprint = _bound_footprint(pid, row, footprint_fn, processes)

        identity = {
            "domain": inputs.domain,
            "label": label,
            "plist_path": defn.plist_path if defn else None,
            "executable_path": defn.executable if defn else None,
            "team_id": sig.team_id if sig and not sig.error else None,
            "apple_platform_binary": (sig.platform_binary if sig and not sig.error
                                      else (True if defn and defn.source_class
                                            in APPLE_SOURCE_CLASSES else None)),
        }
        # F-06: say how apple_platform_binary was obtained. For SSV/Cryptex//Library/Apple
        # locations the signature is not read, so `true` is an assumption from the path.
        basis = ("signature" if sig and not sig.error
                 else ("ASSUMED_FROM_PATH" if defn and defn.source_class in APPLE_SOURCE_CLASSES
                       else "UNKNOWN"))
        records.append({
            "domain": inputs.domain,
            "label": label,
            "identity": identity,
            "apple_platform_binary_basis": basis,
            "definition": _definition_json(defn, defs),
            "override": override,
            "effective_policy": _effective_policy(override, defn),
            "loaded": loaded,
            "running": running,
            "triggers": _triggers(defn),
            "restart": _restart(defn),
            "protection": {"class": prot.cls, "reasons": prot.reasons},
            "footprint": footprint,
        })
    return records


def _bound_footprint(pid: int, row: ProcessRow | None, footprint_fn: FootprintFn,
                     processes: ProcessFn) -> dict[str, Any]:
    src = "proc_pid_rusage ri_phys_footprint"
    if row is None:
        return unknown("bytes", "gauge", src, "process start time unavailable")
    value, err = footprint_fn(pid)
    if err or value is None:
        return unknown("bytes", "gauge", src, err or "unavailable")
    after = (processes() or {}).get(pid)
    if after is None or after.start_epoch != row.start_epoch:
        return unknown("bytes", "gauge", src, "process instance changed during read")
    return metric(value, "bytes", "gauge", src, "MEASURED")


def _definition_json(defn: Definition | None, defs: list[Definition]) -> dict[str, Any]:
    if not defs:
        return {"status": "NOT_FOUND", "sources": []}
    if defn is None:
        return {"status": "CONFLICT", "sources": [d.plist_path for d in defs]}
    if defn.read_error:
        return {"status": "UNREADABLE", "sources": [defn.plist_path], "reason": defn.read_error}
    return {
        "status": "FOUND",
        "sources": [defn.plist_path],
        "source_class": defn.source_class,
        "executable_path": defn.executable,
        "disabled_key": defn.disabled_key,
        "keep_alive": defn.keep_alive if isinstance(defn.keep_alive, bool)
        else (sorted(defn.keep_alive) if isinstance(defn.keep_alive, dict) else None),
        "run_at_load": defn.run_at_load,
        "mach_services": defn.mach_services,
        "launch_events": defn.launch_events,
        "associated_bundle_ids": defn.associated_bundle_ids,
    }


def instance_changed(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """A new (pid, start) pair for the same job means a new instance.

    Reserved for the future executor (F-16): no CLI command calls it in this MVP, which only
    takes a single snapshot. It is covered by unit tests only.
    """
    b, a = before.get("running", {}), after.get("running", {})
    return (b.get("pid"), b.get("start")) != (a.get("pid"), a.get("start"))

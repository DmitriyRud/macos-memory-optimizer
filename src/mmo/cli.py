"""Command-line interface, contract in docs/spec/CLI-Specification.md.

All commands only read, except `plan --apply` and `rollback --apply`: after a preview and a
confirmation they turn the background launch of third-party jobs off or on (mmo.executor).
Checks run in this order: arguments, permission, result. With --json, stdout carries exactly
one JSON v1 object (also for handled errors); hints and sanitised diagnostics go to stderr.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, TextIO

from mmo import admission as adm
from mmo import (
    advice,
    history,
    identity,
    llm_estimate,
    llm_fit,
    matrix,
    model_sources,
    os_build,
    procinfo,
    verdict,
)
from mmo import executor as ex
from mmo.collect import FOOTPRINT_INDICES, Collector
from mmo.config import ConfigError, Policy, load_policy, valid_build
from mmo.envelope import (
    EXIT_ERROR,
    EXIT_INVALID,
    EXIT_OK,
    EXIT_PARTIAL,
    EXIT_REFUSED,
    build_envelope,
    dumps,
    issue,
    metric,
    metric_value,
    parse_rfc3339,
    rfc3339,
    unknown,
    validate_envelope,
)
from mmo.metrics import REQUIRED_PATHS, RESIDUAL_TOLERANCE_PAGES, VERIFIED_BUILDS
from mmo.overhead import engine_overhead
from mmo.parsers import (
    ProcessRow,
    Signature,
    parse_codesign,
    parse_print_disabled,
    parse_print_domain,
    parse_ps,
)
from mmo.plan import build_plan, confirmation, forbidden_items, recheck, token_problem
from mmo.redact import Redactor
from mmo.runner import PS_ARGV, LaunchctlChanger, PolicyViolation, Runner, SubprocessRunner
from mmo.series import same_boot, summarize
from mmo.services import (
    LIMITATIONS,
    DomainInputs,
    FileSystem,
    RealFileSystem,
    build_inventory,
    discover_definitions,
)

COMMANDS = ("profile", "memory", "processes", "services", "explain", "measure", "admission",
            "plan", "rollback", "collect", "estimate", "admit", "matrix", "calibrate-os")
LABEL_RE = re.compile(r"^[A-Za-z0-9._@\-]+$")
MAX_INPUT_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_AGE_S = 300


@dataclass
class Context:
    runner: Runner = field(default_factory=SubprocessRunner)
    changer: Runner = field(default_factory=LaunchctlChanger)  # used by mmo.executor only
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic  # intervals only, never a timestamp
    redactor: Redactor = field(default_factory=Redactor.from_environment)
    uid: int = field(default_factory=os.getuid)
    home: str | None = field(default_factory=lambda: os.path.expanduser("~"))
    fs: FileSystem = field(default_factory=RealFileSystem)
    footprint_fn: Callable[[int], tuple[int | None, str | None]] = procinfo.phys_footprint
    gpu_limit_fn: Callable[[], tuple[int | None, str | None]] = procinfo.metal_working_set_bytes
    process_path_fn: Callable[[int], str | None] = procinfo.executable_path
    self_pid: int = field(default_factory=os.getpid)
    stdout: TextIO = field(default_factory=lambda: sys.stdout)
    stderr: TextIO = field(default_factory=lambda: sys.stderr)


@dataclass
class Outcome:
    exit_code: int
    data: Any
    build: str | None = None
    samples: int = 0
    window_s: float = 0
    warnings: list[dict[str, str]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)


class ArgError(Exception):
    pass


class InputError(Exception):
    """A readable input file with unusable content (exit code 5)."""

    def __init__(self, message: str, field_name: str = "--input") -> None:
        super().__init__(message)
        self.field_name = field_name


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)  # F-13: no prefix matching of options
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:  # type: ignore[override]
        raise ArgError(message)


# Options that make sense only together with MODEL.
MODEL_OPTIONS = ("config", "safetensors", "params", "weight_bits", "context", "batch", "kv_bits",
                 "engine", "engine_version", "weights_id", "prefill_block", "mtp", "models_dir")


def _add_policy_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--policy", metavar="FILE",
                        help="TOML with the [admission] thresholds "
                             "(default: ~/.config/mmo/config.toml when it exists)")


def _add_window_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", help="JSON output of 'mmo measure --json'")
    parser.add_argument("--max-age", type=int, default=DEFAULT_MAX_AGE_S,
                        help="maximum age of --input in seconds (default 300)")
    _add_policy_option(parser)


def _add_model_options(parser: argparse.ArgumentParser, table: bool = False) -> None:
    """`table`: contexts and weight widths are the axes of `matrix`, not options of one size."""
    parser.add_argument("--config", metavar="FILE",
                        help="config.json of the model (default: from the Ollama manifest)")
    parser.add_argument("--safetensors", metavar="PATH",
                        help="weights: a .safetensors file, its index or the model directory")
    parser.add_argument("--params", type=int, help="number of parameters")
    if table:
        parser.set_defaults(weight_bits=None)
        parser.add_argument("--contexts", metavar="N,N,...",
                            default=",".join(map(str, matrix.DEFAULT_CONTEXTS)),
                            help="columns of the table in tokens (default %(default)s)")
    else:
        parser.add_argument("--weight-bits", type=int, choices=(3, 4, 5, 6, 8, 16, 32),
                            help="bits per weight when the weights are not on disk")
        parser.add_argument("--context", type=int,
                            help="context in tokens (default: num_ctx of the local Ollama "
                                 f"model, else {llm_fit.DEFAULT_CONTEXT})")
    parser.add_argument("--batch", type=int,
                        help=f"parallel requests (default {llm_fit.DEFAULT_BATCH})")
    parser.add_argument("--kv-bits", type=int, choices=(4, 8, 16, 32),
                        help=f"bits per KV cache value (default {llm_fit.DEFAULT_KV_BITS})")
    parser.add_argument("--engine", help="engine name for the measured overhead")
    parser.add_argument("--engine-version", help="engine build of the calibration run")
    parser.add_argument("--weights-id", help="weights digest or artifact ID of the calibration run")
    parser.add_argument("--prefill-block", type=int, help="prefill block size in tokens")
    parser.add_argument("--mtp", choices=("true", "false"), help="MTP mode of the calibration run")
    parser.add_argument("--models-dir", metavar="DIR",
                        help="Ollama store (default: $OLLAMA_MODELS or ~/.ollama/models)")


def _add_change_options(parser: argparse.ArgumentParser, action: str) -> None:
    parser.add_argument("--dry-run", action="store_true", help="preview only (the default)")
    parser.add_argument("--apply", action="store_true",
                        help=f"{action}; needs --yes, --token and --journal")
    parser.add_argument("--yes", action="store_true", help="confirm this very run")
    parser.add_argument("--token", metavar="TOKEN", help="token printed by a fresh preview")
    parser.add_argument("--journal", metavar="FILE",
                        help="JSON Lines journal of the changes (must be outside the repository)")


def _build_parser() -> _Parser:
    parser = _Parser(prog="mmo", description="macOS memory and service observer.")
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    sub.add_parser("profile", help="OS build, page size, usable memory, source availability")
    sub.add_parser("memory", help="one snapshot of layers 0-5 (no admission)")
    p = sub.add_parser("processes", help="per-process footprint coverage")
    p.add_argument("--sudo-read", action="store_true", help="not available in this MVP")
    s = sub.add_parser("services", help="launchd service inventory with identity checks")
    s.add_argument("--domain", help="system or gui/<uid> of the current session")
    s.add_argument("--sudo-read", action="store_true", help="not available in this MVP")
    e = sub.add_parser("explain", help="layers, evidence and limitations for one job")
    e.add_argument("domain")
    e.add_argument("label")
    m = sub.add_parser("measure", help="VM series (blocking; 61 x 10 s by default)")
    m.add_argument("--samples", type=int, default=adm.WINDOW_POINTS)
    m.add_argument("--interval", type=float, default=adm.STEP_TARGET_S)
    _add_policy_option(m)
    a = sub.add_parser("admission", help="M2 window decision (fresh window or --input)")
    _add_window_options(a)
    es = sub.add_parser("estimate", help="does a local LLM fit: size, limits, recommendations")
    es.add_argument("model", metavar="MODEL", help="Ollama name (qwen3.5:4b) or any label")
    _add_model_options(es)
    _add_policy_option(es)
    ad = sub.add_parser("admit", help="one answer: may this model be started now")
    ad.add_argument("model", metavar="MODEL", nargs="?",
                    help="model to check; without it only the conditions are judged")
    _add_model_options(ad)
    _add_window_options(ad)
    mx = sub.add_parser("matrix", help="sizes of a local LLM by weight width and context")
    mx.add_argument("model", metavar="MODEL", help="Ollama name (qwen3.5:4b) or any label")
    _add_model_options(mx, table=True)
    _add_policy_option(mx)
    pl = sub.add_parser("plan", help="disable plan under rule S1 (a preview by default)")
    pl.add_argument("--keep", action="append", default=[], metavar="LABEL",
                    help="keep this job enabled (opt-out of S1); repeatable")
    _add_change_options(pl, "turn off the background launch of the listed jobs")
    rb = sub.add_parser("rollback", help="turn on again what 'plan --apply' turned off")
    rb.add_argument("--label", action="append", default=[], metavar="LABEL",
                    help="only this job; repeatable (default: every job in the journal)")
    _add_change_options(rb, "turn on the background launch of the listed jobs")
    c = sub.add_parser("collect", help="foreground JSONL history collector (read-only)")
    c.add_argument("--log-dir", required=True,
                   help="directory for mmo-YYYYMMDD.jsonl files (must be outside repo)")
    c.add_argument("--interval", type=float, default=history.DEFAULT_INTERVAL_S,
                   help="seconds between samples (default 60)")
    c.add_argument("--count", type=int, default=None, help="stop after N records")
    c.add_argument("--duration", type=float, default=None, help="stop after SEC seconds")
    c.add_argument("--top", type=int, default=history.DEFAULT_TOP_PROCESSES,
                   help="top N processes by footprint (default 15)")
    c.add_argument("--keep-days", type=int, default=history.DEFAULT_KEEP_DAYS,
                   help="keep at most N daily mmo-*.jsonl files (default 14)")
    co = sub.add_parser("calibrate-os",
                        help="count clean windows of a macOS build in the collected history")
    co.add_argument("--log-dir", required=True, help="directory written by 'mmo collect'")
    co.add_argument("--build", help="macOS build such as 26A100 (default: the current one)")
    _add_policy_option(co)
    return parser


# ------------------------------------------------------------------ helpers


def _dedupe(entries: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str, str]] = set()
    out = []
    for e in entries:
        key = (e["code"], e["field"], e["message"])
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


def _collector(ctx: Context) -> Collector:
    return Collector(ctx.runner, ctx.clock, ctx.sleep, ctx.monotonic)


def _gui_domain(ctx: Context) -> str:
    return f"gui/{ctx.uid}"


def _signature_fn(ctx: Context) -> Callable[[str], Signature]:
    cache: dict[tuple[str, int, int], Signature] = {}

    def lookup(path: str) -> Signature:
        key = ctx.fs.stat_key(path)
        if key is None:
            return Signature(None, None, "executable not found")
        ck = (path, *key)  # cached by (inode, mtime)
        if ck not in cache:
            res = ctx.runner.run(["codesign", "-dvvv", path])
            cache[ck] = parse_codesign(res.stderr + res.stdout, res.returncode)
        return cache[ck]

    return lookup


def _processes_fn(ctx: Context) -> Callable[[], dict[int, ProcessRow] | None]:
    def read() -> dict[int, ProcessRow] | None:
        res = ctx.runner.run(list(PS_ARGV))
        return parse_ps(res.stdout) if res.returncode == 0 else None

    return read


def _collect_domain(ctx: Context, domain: str, build: str | None
                    ) -> tuple[list[dict[str, Any]], list[dict[str, str]], bool, list[str]]:
    """Return (records, warnings, complete, evidence) for one domain."""
    warnings: list[dict[str, str]] = []
    evidence: list[str] = []
    dis = ctx.runner.run(["launchctl", "print-disabled", domain])
    overrides = parse_print_disabled(dis.stdout) if dis.returncode == 0 else None
    if overrides is None or not overrides.complete:
        warnings.append(issue("overrides_unknown", f"{domain}.override",
                              "print-disabled failed or was incomplete; override is UNKNOWN"))
    evidence.append(f"launchctl print-disabled {domain}: "
                    f"{'complete' if overrides and overrides.complete else 'unavailable'}")
    reg = ctx.runner.run(["launchctl", "print", domain])
    listing = parse_print_domain(reg.stdout) if reg.returncode == 0 else None
    if listing is None or not listing.complete:
        warnings.append(issue("registration_incomplete", f"{domain}.loaded",
                              "launchctl print listing failed or was incomplete"))
    evidence.append(f"launchctl print {domain}: "
                    f"{'complete' if listing and listing.complete else 'unavailable'}")
    defs, def_warn = discover_definitions(ctx.fs, domain,
                                          ctx.home if domain != "system" else None)
    warnings.extend(def_warn)
    unlabeled = [d for d in defs if d.label is None]
    if unlabeled:
        warnings.append(issue("definition_unlabeled", f"{domain}.definition",
                              f"{len(unlabeled)} plist files without a readable Label"))
    evidence.append(f"plist definitions read: {len(defs)}")
    inputs = DomainInputs(
        domain=domain,
        definitions=defs,
        overrides=overrides.entries if overrides else {},
        overrides_complete=bool(overrides and overrides.complete),
        loaded=listing.services if listing else {},
        loaded_complete=bool(listing and listing.complete),
    )
    records = build_inventory(inputs, build=build, verified_builds=VERIFIED_BUILDS,
                              signature_fn=_signature_fn(ctx), footprint_fn=ctx.footprint_fn,
                              processes=_processes_fn(ctx))
    complete = inputs.overrides_complete and inputs.loaded_complete
    return records, warnings, complete, evidence


def _refuse_sudo() -> Outcome:
    return Outcome(EXIT_REFUSED, None, errors=[issue(
        "privileged_mode_unavailable", "--sudo-read",
        "The consented read-only root collection (full footprint, BTM) is not shipped in this "
        "MVP. No privileged collection was started. Run without --sudo-read.")])


# ------------------------------------------------------------------ commands


def cmd_profile(ctx: Context, args: argparse.Namespace) -> Outcome:
    col = _collector(ctx)
    info = col.build_info()
    sysctl = col.sysctl(("hw.memsize", "hw.memsize_usable", "hw.pagesize", "kern.boottime"))
    point = col.snapshot(info.build, with_footprint=True)
    vm_ok = ctx.runner.run(["vm_stat"]).returncode == 0
    gui = _gui_domain(ctx)
    caps = {
        "sysctl": bool(sysctl),
        "vm_stat": vm_ok,
        "host_vm_info64": False,
        "footprint_sysFootprint": point["sys_footprint"] is not None,
        "launchctl_print_gui": ctx.runner.run(["launchctl", "print", gui]).returncode == 0,
        "launchctl_print_disabled": ctx.runner.run(
            ["launchctl", "print-disabled", gui]).returncode == 0,
        "proc_pid_rusage_self": ctx.footprint_fn(ctx.self_pid)[1] is None,
        "btm": False,
        "sudo_read": False,
    }
    lvl0 = point["levels"]["0"]
    data = {
        "os_version": info.product_version,
        "build": info.build,
        "build_verified": info.build in VERIFIED_BUILDS,
        "page_size": lvl0["page_size"],
        "usable_memory": lvl0["memsize_usable"],
        "boot_time": point["boot_time"],
        "boot_carveout": lvl0["boot_carveout"],
        "capabilities": caps,
        "capability_notes": {
            "host_vm_info64": "not used: binding not verified; vm_stat parser is used",
            "btm": "UNKNOWN without consented root mode (not shipped in MVP)",
            "sudo_read": "not shipped in MVP",
        },
        "self_pid": ctx.self_pid,
    }
    warnings = list(col.warnings)
    if info.build not in VERIFIED_BUILDS:
        warnings.append(issue("unverified_build", "build",
                              "parsers are verified only for "
                              + ", ".join(sorted(VERIFIED_BUILDS))))
    if info.build not in RESIDUAL_TOLERANCE_PAGES:
        warnings.append(issue("unverified_tolerance", "levels.1.tolerance",
                              "no layer 1 residual tolerance for this build; admission cannot "
                              "return ALLOW until 'mmo calibrate-os' shows three clean windows "
                              "and the configuration allows the build"))
    ok = info.build is not None and metric_value(lvl0["page_size"]) is not None \
        and metric_value(lvl0["memsize_usable"]) is not None
    return Outcome(EXIT_OK if ok else EXIT_PARTIAL, data, build=info.build, samples=1,
                   warnings=warnings)


def _required_missing(point: dict[str, Any]) -> list[str]:
    missing = []
    for layer, key in REQUIRED_PATHS:
        if key == "reconciliation":
            continue
        if metric_value(point["levels"][layer].get(key)) is None:
            missing.append(f"levels.{layer}.{key}")
    for key in ("free", "active", "inactive", "wired", "compressor_occupied"):
        if metric_value(point["levels"]["1"].get(key)) is None:
            missing.append(f"levels.1.{key}")
    return missing


def cmd_memory(ctx: Context, args: argparse.Namespace) -> Outcome:
    col = _collector(ctx)
    info = col.build_info()
    point = col.snapshot(info.build, with_footprint=True)
    warnings = list(col.warnings)
    missing = _required_missing(point)
    if len(missing) >= 8:
        return Outcome(EXIT_ERROR, None, build=info.build, warnings=warnings,
                       errors=[issue("collection_failed", "levels", "sysctl and vm_stat failed")])
    if point["inconsistent_snapshot"]:
        warnings.append(issue("inconsistent_snapshot", "levels.1",
                              "layer 1 balance or page size is inconsistent"))
    if metric_value(point["levels"]["1"]["reconciliation"]) is None:
        warnings.append(issue("reconciliation_unknown", "levels.1.reconciliation",
                              point["levels"]["1"]["reconciliation"]["reason"]))
    errors = [issue("required_metric_missing", m, "required metric is UNKNOWN") for m in missing]
    data = {
        "timestamp": point["timestamp"],
        "boot_time": point["boot_time"],
        "levels": point["levels"],
        "inconsistent_snapshot": point["inconsistent_snapshot"],
        "sys_footprint": point["sys_footprint"] or unknown(
            "bytes", "gauge", "footprint --sysFootprint", "unavailable"),
        "notes": ["sys_footprint change does not prove the effect of any action"],
    }
    return Outcome(EXIT_PARTIAL if missing else EXIT_OK, data, build=info.build, samples=1,
                   warnings=warnings, errors=errors)


def cmd_processes(ctx: Context, args: argparse.Namespace) -> Outcome:
    if args.sudo_read:
        return _refuse_sudo()
    info = Collector(ctx.runner).build_info()
    read = _processes_fn(ctx)
    before = read()
    if before is None:
        return Outcome(EXIT_ERROR, None, build=info.build,
                       errors=[issue("collection_failed", "processes", "ps failed")])
    after_fp: dict[int, tuple[int | None, str | None]] = {
        pid: ctx.footprint_fn(pid) for pid in before}
    after = read() or {}
    items = []
    covered = 0
    src = "proc_pid_rusage ri_phys_footprint"
    observer = unknown("bytes", "gauge", src, "own process not listed")
    for pid, row in sorted(before.items()):
        value, err = after_fp[pid]
        same = pid in after and after[pid].start_epoch == row.start_epoch
        if value is not None and same:
            fp = metric(value, "bytes", "gauge", src, "MEASURED")
            covered += 1
        else:
            fp = unknown("bytes", "gauge", src,
                         err or ("process instance changed" if not same else "unavailable"))
        if pid == ctx.self_pid:
            observer = fp
        items.append({
            "pid": pid,
            "start": rfc3339(row.start_epoch),
            "footprint": fp,
            "rss": metric(row.rss_bytes, "bytes", "gauge", "ps rss (secondary, never summed)",
                          "MEASURED"),
            "self": pid == ctx.self_pid,
        })
    total = len(items)
    data = {
        "items": items,
        "coverage": {
            "processes": total,
            "footprint_available": covered,
            "percent": metric(round(100.0 * covered / total, 2) if total else 0.0, "percent",
                              "gauge", "footprint_available / processes", "COMPUTED"),
        },
        "self_pid": ctx.self_pid,
        "observer_footprint": observer,
        "notes": ["Sum of RSS is not published as consumption.",
                  "Group sums of footprint would be approximate and are not published."],
    }
    warnings = []
    if covered < total:
        warnings.append(issue("footprint_partial", "items.footprint",
                              f"footprint unavailable for {total - covered} of {total} processes "
                              "without root (consented root mode not shipped)"))
    return Outcome(EXIT_OK, data, build=info.build, samples=1, warnings=warnings)


def _validate_domain(ctx: Context, domain: str) -> str | None:
    if domain in ("system", _gui_domain(ctx)):
        return None
    return f"domain must be 'system' or '{_gui_domain(ctx)}' (current session)"


def cmd_services(ctx: Context, args: argparse.Namespace) -> Outcome:
    if args.domain is not None and (msg := _validate_domain(ctx, args.domain)):
        raise ArgError(msg)
    if args.sudo_read:
        return _refuse_sudo()
    info = Collector(ctx.runner).build_info()
    domains = [args.domain] if args.domain else [_gui_domain(ctx), "system"]
    items: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    complete = True
    for domain in domains:
        records, warns, ok, _ = _collect_domain(ctx, domain, info.build)
        items.extend(records)
        warnings.extend(warns)
        complete = complete and ok
    warnings.append(issue("btm_unknown", "btm", "BTM is UNKNOWN without consented root mode"))
    if info.build not in VERIFIED_BUILDS:
        warnings.append(issue("unverified_build", "build",
                              "classification downgraded to NEEDS_VERIFICATION"))
    counts: dict[str, int] = {}
    for rec in items:
        counts[rec["protection"]["class"]] = counts.get(rec["protection"]["class"], 0) + 1
    data = {
        "items": items,
        "graph_complete": False,
        "protection_counts": counts,
        "limitations": LIMITATIONS,
    }
    return Outcome(EXIT_OK if complete else EXIT_PARTIAL, data, build=info.build, samples=1,
                   warnings=warnings)


def cmd_explain(ctx: Context, args: argparse.Namespace) -> Outcome:
    if msg := _validate_domain(ctx, args.domain):
        raise ArgError(msg)
    if not LABEL_RE.match(args.label):
        raise ArgError("label contains unsupported characters")
    info = Collector(ctx.runner).build_info()
    records, warnings, complete, evidence = _collect_domain(ctx, args.domain, info.build)
    record = next((r for r in records if r["label"] == args.label), None)
    limitations = list(LIMITATIONS)
    if record is None:
        limitations.insert(0, "No definition, override or registration found for this key in "
                              "this domain. Same labels in other domains are not merged.")
        return Outcome(EXIT_PARTIAL, {"service": None, "evidence": evidence,
                                      "limitations": limitations, "graph_complete": False},
                       build=info.build, samples=1, warnings=warnings)
    return Outcome(EXIT_OK if complete else EXIT_PARTIAL,
                   {"service": record, "evidence": evidence, "limitations": limitations,
                    "graph_complete": False},
                   build=info.build, samples=1, warnings=warnings)


def _window_seconds(points: list[dict[str, Any]]) -> float:
    if len(points) < 2:
        return 0
    try:
        span = parse_rfc3339(points[-1]["timestamp"]) - parse_rfc3339(points[0]["timestamp"])
        # Negative when the wall clock was set back: the steps of the window show it.
        return round(max(0.0, span), 3)
    except (KeyError, ValueError):
        return 0


def _series_payload(points: list[dict[str, Any]]) -> dict[str, Any]:
    fps = [{"index": i, "timestamp": p["timestamp"], "boot_time": p["boot_time"],
            "sys_footprint": p["sys_footprint"]}
           for i, p in enumerate(points) if p.get("sys_footprint") is not None]
    series = [{k: v for k, v in p.items() if k != "sys_footprint"} for p in points]
    return {"series": series, "summary": summarize(points), "sys_footprint": fps,
            "sys_footprint_schedule": list(FOOTPRINT_INDICES)}


def cmd_measure(ctx: Context, args: argparse.Namespace) -> Outcome:
    if not 1 <= args.samples <= adm.WINDOW_POINTS:
        raise ArgError(f"--samples must be between 1 and {adm.WINDOW_POINTS}")
    if not 1 <= args.interval <= 60:
        raise ArgError("--interval must be between 1 and 60 seconds")
    policy = _load_policy(ctx, args)
    col = _collector(ctx)
    info = col.build_info()
    gate = _trust_build(col, info.build, policy)
    ctx.stderr.write(ctx.redactor.text(
        f"mmo: collecting {args.samples} samples every {args.interval:g} s "
        f"(~{(args.samples - 1) * args.interval:.0f} s, blocking, no background process)\n"))
    points = col.series(info.build, args.samples, args.interval)
    result = adm.evaluate(points, policy=policy)
    payload = _series_payload(points)
    payload["self_pid"] = ctx.self_pid
    payload["window_problems"] = result.problems
    payload["os_build"] = gate.to_data()
    warnings = list(col.warnings) + list(result.warnings) + _build_warnings(gate)
    if len(payload["sys_footprint"]) < 4:
        warnings.append(issue("sys_footprint_sparse", "sys_footprint",
                              "fewer than 4 sys_footprint points; no series is formed"))
    code = EXIT_OK if result.window_valid else EXIT_PARTIAL
    return Outcome(code, payload, build=info.build, samples=len(points),
                   window_s=_window_seconds(points), warnings=warnings)


def _load_measure_input(ctx: Context, path: str, max_age: int, current_boot: int | None,
                        current_build: str | None, policy: Policy
                        ) -> tuple[list[dict[str, Any]] | None, list[dict[str, Any]], str | None]:
    """Return (points, freshness_problems, fatal_error)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_INPUT_BYTES + 1)
    except OSError:
        raise ArgError("--input file cannot be read") from None
    if len(raw) > MAX_INPUT_BYTES:
        return None, [], "input file too large"
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, [], "input is not valid UTF-8 JSON"
    if validate_envelope(obj):
        return None, [], "input is not a valid JSON v1 envelope"
    if obj["command"] != "measure" or not isinstance(obj["data"], dict) \
            or not isinstance(obj["data"].get("series"), list):
        return None, [], "input is not the output of 'mmo measure'"
    problems: list[dict[str, Any]] = []
    try:
        age = ctx.clock() - parse_rfc3339(obj["collected_at"])
    except (TypeError, ValueError):
        age = None
    if age is None:
        problems.append({"code": "stale_input", "detail": "collected_at missing or invalid"})
    elif age > max_age:
        problems.append({"code": "stale_input", "detail": f"age {age:.0f} s > {max_age} s"})
    elif age < -60:
        problems.append({"code": "stale_input", "detail": "collected_at is in the future"})
    points = obj["data"]["series"]
    if not all(isinstance(p, dict) for p in points):
        return None, [], "input series contains non-object points"
    _check_point_times(points, obj["collected_at"], max_age, ctx.clock(), problems)
    if current_boot is None:
        problems.append({"code": "boot_time_mismatch", "detail": "current boot_time unknown"})
    elif not all(type(p.get("boot_time")) is int
                 and same_boot(p["boot_time"], current_boot, policy.boot_time_tolerance_s)
                 for p in points):
        problems.append({"code": "boot_time_mismatch", "detail": "input from another boot"})
    if current_build is None or obj.get("build") is None:
        # None == None must not pass: an unknown build cannot vouch for the input.
        problems.append({"code": "build_mismatch", "detail": "build unknown on one side"})
    elif obj["build"] != current_build:
        problems.append({"code": "build_mismatch", "detail": "input from another build"})
    return points, problems, None


TIME_SKEW_S = 1.0


def _check_point_times(points: list[dict[str, Any]], collected_at: Any, max_age: int,
                       now: float, problems: list[dict[str, Any]]) -> None:
    """F-09: the points' own timestamps must agree with the envelope's collected_at."""
    stamps: list[float] = []
    for p in points:
        try:
            stamps.append(parse_rfc3339(p["timestamp"]))
        except (KeyError, TypeError, ValueError):
            problems.append({"code": "stale_input", "detail": "point timestamp missing or invalid"})
            return
    if not stamps:
        return
    last = max(stamps)
    if now - last > max_age:
        problems.append({"code": "stale_input",
                         "detail": f"last point age {now - last:.0f} s > {max_age} s"})
    try:
        collected = parse_rfc3339(collected_at)
    except (TypeError, ValueError):
        return  # already reported by the collected_at check
    if last > collected + TIME_SKEW_S:
        problems.append({"code": "stale_input",
                         "detail": "last point is later than collected_at"})


def _load_policy(ctx: Context, args: argparse.Namespace) -> Policy:
    try:
        return load_policy(args.policy, ctx.home)
    except ConfigError as exc:
        raise ArgError(str(exc)) from None


def _trust_build(col: Collector, build: str | None, policy: Policy) -> os_build.BuildStatus:
    """Decide once per command whether the page accounting of this build is trusted."""
    gate = os_build.build_status(build, policy)
    col.tolerance = gate.tolerance
    return gate


def _build_warnings(gate: os_build.BuildStatus) -> list[dict[str, str]]:
    if gate.status == os_build.VERIFIED:
        return []
    code = "os_build_allowed_by_config" if gate.trusted else "os_build_needs_verification"
    return [issue(code, "os_build", gate.reason)]


def _evaluate_input(ctx: Context, args: argparse.Namespace, col: Collector, build: str | None,
                    policy: Policy) -> tuple[list[dict[str, Any]], adm.AdmissionResult]:
    boot = col.boot_time()
    points, fresh_problems, fatal = _load_measure_input(ctx, args.input, args.max_age, boot, build,
                                                        policy)
    if fatal or points is None:
        raise InputError(fatal or "unusable input")
    gate = os_build.build_status(build, policy)
    # The file may come from a run with another configuration: the build is judged again here.
    build_problems = [] if gate.trusted else [
        {"code": "os_build_needs_verification", "detail": gate.reason}]
    result = adm.evaluate(points, [*fresh_problems, *build_problems], policy)
    if fresh_problems:
        # H2: a stale or mismatching snapshot is UNKNOWN / INVALID_WINDOW, whatever it shows.
        result.decision, result.reason = "UNKNOWN", "INVALID_WINDOW"
    return points, result


def _evaluate_window(ctx: Context, args: argparse.Namespace, col: Collector, build: str | None,
                     policy: Policy) -> tuple[list[dict[str, Any]], adm.AdmissionResult]:
    """M2 window from --input or freshly collected (~600 s)."""
    if args.input:
        return _evaluate_input(ctx, args, col, build, policy)
    ctx.stderr.write("mmo: collecting a fresh M2 window: 61 samples x 10 s (~600 s, "
                     "blocking, no background process)\n")
    points = col.series(build, adm.WINDOW_POINTS, adm.STEP_TARGET_S)
    return points, adm.evaluate(points, policy=policy)


def _check_max_age(args: argparse.Namespace) -> None:
    if not 1 <= args.max_age <= 3600:
        raise ArgError("--max-age must be between 1 and 3600 seconds")


def cmd_admission(ctx: Context, args: argparse.Namespace) -> Outcome:
    _check_max_age(args)
    policy = _load_policy(ctx, args)
    col = _collector(ctx)
    info = col.build_info()
    gate = _trust_build(col, info.build, policy)
    points, result = _evaluate_window(ctx, args, col, info.build, policy)
    data = result.to_data()
    data["os_build"] = gate.to_data()
    data["source"] = "input" if args.input else "fresh_window"
    return Outcome(result.exit_code, data, build=info.build, samples=len(points),
                   window_s=_window_seconds(points),
                   warnings=list(col.warnings) + list(result.warnings) + _build_warnings(gate))


def _read_model_config(path: str) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_INPUT_BYTES + 1)
    except OSError:
        raise ArgError("--config file cannot be read") from None
    if len(raw) > MAX_INPUT_BYTES:
        raise InputError("model config is too large", "--config")
    try:
        config = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise InputError("model config is not valid UTF-8 JSON", "--config") from None
    if not isinstance(config, dict):
        raise InputError("model config is not a JSON object", "--config")
    return config


def _model_request(args: argparse.Namespace) -> llm_fit.ModelRequest:
    if not model_sources.valid_model_ref(args.model):
        raise ArgError("MODEL must look like name:tag or user/name:tag")
    for option, low, high in (("params", 1, 10**14), ("context", 1, 10**8), ("batch", 1, 1024)):
        value = getattr(args, option)
        if value is not None and not low <= value <= high:
            raise ArgError(f"--{option} must be between {low} and {high}")
    if args.prefill_block is not None and args.prefill_block <= 0:
        raise ArgError("--prefill-block must be positive")
    if args.safetensors is not None and not Path(args.safetensors).exists():
        raise ArgError("--safetensors path does not exist")
    given = {name: value for name, value in (("batch", args.batch), ("kv_bits", args.kv_bits))
             if value is not None}
    models_dir = Path(args.models_dir) if args.models_dir else llm_estimate.default_models_dir()
    context, context_source = llm_fit.resolve_context(args.model, models_dir, args.context)
    return llm_fit.ModelRequest(
        ref=args.model,
        models_dir=models_dir,
        context=context,
        context_source=context_source,
        config=_read_model_config(args.config) if args.config is not None else None,
        safetensors=Path(args.safetensors) if args.safetensors is not None else None,
        params=args.params,
        weight_bits=args.weight_bits,
        engine=args.engine,
        **given,
    )


def _assumed_inputs(args: argparse.Namespace, request: llm_fit.ModelRequest
                    ) -> list[dict[str, str]]:
    names = [f"--{n.replace('_', '-')}" for n in ("context", "batch", "kv_bits")
             if getattr(args, n) is None]
    if request.context_source == llm_fit.CONTEXT_OLLAMA:
        names.remove("--context")
    return [issue("inputs_assumed", "inputs",
                  f"значения по умолчанию, движок не проверялся: {', '.join(names)}")
            ] if names else []


def _gpu_limit(ctx: Context) -> dict[str, Any]:
    return llm_estimate.read_iogpu_wired_limit(ctx.runner, ctx.gpu_limit_fn)


def _observed_build(ctx: Context, request: llm_fit.ModelRequest) -> identity.Observed:
    """The artifact and the engine of this Mac, to compare with the calibration profile."""
    # The digest describes the weights in the Ollama store, not the files of --safetensors.
    weights_id = None if request.safetensors is not None else model_sources.artifact_id(
        request.ref, request.models_dir)
    return identity.Observed(weights_id, identity.installed_engine_version(ctx.fs, ctx.home))


def _model_overhead(ctx: Context, args: argparse.Namespace, request: llm_fit.ModelRequest,
                    policy: Policy) -> Callable[[int], dict[str, Any]]:
    """The engine overhead as a function of the context."""
    observed = _observed_build(ctx, request)
    return lambda context: engine_overhead(
        request.ref, context, request.batch, policy, engine=request.engine,
        engine_version=args.engine_version, weights_id=args.weights_id,
        prefill_block=args.prefill_block, mtp=None if args.mtp is None else args.mtp == "true",
        observed=observed, kv_bits=request.kv_bits,
    )


def _sized_model(ctx: Context, args: argparse.Namespace, policy: Policy) -> llm_fit.ModelSize:
    """One size for `estimate` and `admit`: both count the same engine overhead."""
    request = _model_request(args)
    overhead = _model_overhead(ctx, args, request, policy)(request.context)
    return llm_fit.size_model(replace(request, overhead=overhead))


def cmd_estimate(ctx: Context, args: argparse.Namespace) -> Outcome:
    model = _sized_model(ctx, args, _load_policy(ctx, args))
    col = _collector(ctx)
    info = col.build_info()
    limits = llm_estimate.extract_memory_limits(col.snapshot(info.build), _gpu_limit(ctx))
    fit = llm_fit.classify(model, limits)
    return Outcome(EXIT_OK if llm_fit.is_complete(fit) else EXIT_PARTIAL,
                   llm_fit.build_report(model, limits, fit), build=info.build, samples=1,
                   warnings=list(col.warnings) + llm_fit.warnings_for(model, fit)
                   + _assumed_inputs(args, model.request))


def cmd_matrix(ctx: Context, args: argparse.Namespace) -> Outcome:
    try:
        contexts = matrix.parse_contexts(args.contexts)
    except ValueError:
        raise ArgError(f"--contexts must be 1 to {matrix.MAX_CONTEXTS} different numbers of "
                       "tokens separated by commas") from None
    args.context = contexts[0]
    policy = _load_policy(ctx, args)
    model = _sized_model(ctx, args, policy)
    request = model.request
    col = _collector(ctx)
    info = col.build_info()
    table = matrix.build(
        model, contexts, col.snapshot(info.build), _gpu_limit(ctx),
        _model_overhead(ctx, args, request, policy))
    data = matrix.to_data(table, request.engine)
    data["policy_config"] = policy.to_data()
    data["table"] = llm_estimate.render_quant_context_matrix(table)
    return Outcome(EXIT_OK if matrix.is_complete(table) else EXIT_PARTIAL, data,
                   build=info.build, samples=1,
                   warnings=list(col.warnings) + matrix.warnings_for(table)
                   + _assumed_inputs(args, request))


def _free_memory(ctx: Context, model: llm_fit.ModelSize | None, limits: dict[str, Any],
                 window: adm.AdmissionResult | None
                 ) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """What to free after a DEFER or DENY. Only reads the process list; closes nothing."""
    conditions = "окно не собиралось"
    if window is not None:
        conditions = f"условия: {verdict.WINDOW_TEXT[window.reason]}"
    missing = advice.missing_memory(model, limits, conditions)
    processes = advice.largest_consumers(_processes_fn(ctx), ctx.footprint_fn,
                                         ctx.process_path_fn, ctx.self_pid)
    warnings = [] if processes is not None else [issue(
        "processes_unavailable", "free_memory.consumers", "ps failed; consumers are UNKNOWN")]
    return advice.build(missing, processes), warnings


def cmd_admit(ctx: Context, args: argparse.Namespace) -> Outcome:
    _check_max_age(args)
    policy = _load_policy(ctx, args)
    if args.model is None and any(getattr(args, name) is not None for name in MODEL_OPTIONS):
        raise ArgError("model options need MODEL")
    model = _sized_model(ctx, args, policy) if args.model is not None else None
    col = _collector(ctx)
    info = col.build_info()
    gate = _trust_build(col, info.build, policy)
    warnings = _build_warnings(gate)
    points: list[dict[str, Any]] = []
    window: adm.AdmissionResult | None = None
    fit: dict[str, Any] | None = None
    limits: dict[str, Any] = {}
    if model is not None:
        gpu = _gpu_limit(ctx)
        limits = llm_estimate.extract_memory_limits(col.snapshot(info.build), gpu)
        fit = llm_fit.classify(model, limits)
    # A model above the permanent limits is refused at once: no window can change that.
    if fit is None or args.input or not verdict.is_too_large(fit):
        points, window = _evaluate_window(ctx, args, col, info.build, policy)
        warnings += window.warnings
        if model is not None and not args.input:  # compare with the memory after the window
            limits = llm_estimate.extract_memory_limits(points[-1], gpu)
            fit = llm_fit.classify(model, limits)
    report = None
    if model is None or fit is None:
        warnings.append(issue("model_not_specified", "model",
                              "размер модели не проверялся: названы только условия"))
        result = verdict.combine(window, None)
    else:
        report = llm_fit.build_report(model, limits, fit)
        warnings += llm_fit.warnings_for(model, fit) + _assumed_inputs(args, model.request)
        if model.overhead["bytes"] is None:
            warnings.append(issue("engine_overhead_uncalibrated", "engine_overhead",
                                  "оверхед процесса для этой модели не измерен: "
                                  "ответ ALLOW невозможен"))
        result = verdict.combine(window, fit, report["fit"]["reason"], llm_fit.is_complete(fit),
                                 model.overhead, model.weights_gap)
    free_memory = None
    if result.decision in ("DEFER", "DENY"):
        free_memory, advice_warnings = _free_memory(ctx, model, limits, window)
        warnings += advice_warnings
    data = {
        "decision": result.decision,
        "reason": result.reason,
        "answer": result.answer,
        "explanation": result.explanation,
        "evidence_class": result.evidence_class,
        "evidence_note": result.evidence_note,
        "calibration": verdict.calibration(result, args.model is not None),
        "risk_peak_lower_bound": report["risk_peak_lower_bound"] if report else None,
        "model": args.model,
        "window_valid": window.window_valid if window is not None else None,
        "problems": window.problems if window is not None else [],
        "source": "input" if args.input else "fresh_window" if window is not None else "skipped",
        "policy_config": policy.to_data(),
        "os_build": gate.to_data(),
        "false_allow_criteria": list(verdict.FALSE_ALLOW_CRITERIA),
        "free_memory": free_memory,
        "estimate": report,
        "window": window.to_data() if window is not None else None,
    }
    return Outcome(result.exit_code, data, build=info.build, samples=len(points) or 1,
                   window_s=_window_seconds(points), warnings=list(col.warnings) + warnings)


class Refusal(Exception):
    """A requested change is not allowed; nothing was changed (exit code 4)."""

    def __init__(self, code: str, field_name: str, message: str, build: str | None = None,
                 warnings: list[dict[str, str]] | None = None) -> None:
        super().__init__(message)
        self.outcome = Outcome(EXIT_REFUSED, None, build=build, warnings=warnings or [],
                               errors=[issue(code, field_name, message)])


# (inventory, records of the journal) -> plan
PlanFn = Callable[[list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]]


def _check_change_args(ctx: Context, args: argparse.Namespace) -> None:
    """Arguments first, then the permission; nothing is collected before both are fine."""
    if args.apply and args.dry_run:
        raise ArgError("--apply and --dry-run exclude each other")
    if not args.apply and (args.yes or args.token is not None):
        raise ArgError("--yes and --token need --apply")
    if args.journal is not None and history.is_inside_repo(Path(args.journal)):
        raise ArgError("--journal must not be inside the repository directory")
    if not args.apply:
        return
    if not args.yes or not args.token:
        raise Refusal("confirmation_required", "--apply",
                      "Nothing was changed. Run the preview without --apply, read it, then repeat "
                      "the command with --apply --yes --token TOKEN --journal FILE.")
    if args.journal is None:
        raise ArgError("--apply needs --journal FILE: every change is written down first")
    if ctx.uid == 0:
        raise Refusal("root_not_allowed", "--apply", "changes are never made as root")


def _change_inventory(ctx: Context, build: str | None
                      ) -> tuple[list[dict[str, Any]], list[dict[str, str]], bool]:
    # The system domain is never planned.
    records, warnings, complete, _ = _collect_domain(ctx, _gui_domain(ctx), build)
    return records, warnings, complete


def _preview(ctx: Context, kind: str, plan: dict[str, Any], build: str | None, complete: bool,
             warnings: list[dict[str, str]]) -> Outcome:
    """A preview changes nothing. It carries a token only when it could be applied."""
    if build not in VERIFIED_BUILDS:
        plan["apply_status"] = "BUILD_NOT_VERIFIED"
        warnings.append(issue("unverified_build", "build",
                              "read-only enforced; candidates downgraded to NEEDS_VERIFICATION"))
    elif not complete:
        plan["apply_status"] = "INVENTORY_INCOMPLETE"
    elif plan["items"]:
        plan.update(apply_available=True, apply_status="CONFIRMATION_REQUIRED",
                    confirmation=confirmation(kind, plan, build, ctx.clock()))
    return Outcome(EXIT_OK if complete else EXIT_PARTIAL, plan, build=build, samples=1,
                   warnings=warnings)


def _change(ctx: Context, args: argparse.Namespace, kind: str, build_items: PlanFn,
            journal: history.ChangeJournal, build: str | None,
            keep: frozenset[str] = frozenset()) -> Outcome:
    """Confirmed change: token, lock, second inventory, protections, journal, change, check."""
    records, warnings, complete = _change_inventory(ctx, build)
    plan = build_items(records, journal.read()[0])

    def refuse(code: str, message: str, field_name: str = "--apply") -> Refusal:
        return Refusal(code, field_name, message, build, warnings)

    if build not in VERIFIED_BUILDS:
        raise refuse("unverified_build", "read-only is enforced on a build that was not verified")
    if not complete:
        raise refuse("inventory_incomplete", "the state of the jobs could not be read completely")
    problem = token_problem(args.token, kind, plan, build, ctx.clock())
    if problem is not None:
        raise refuse(*problem, "--token")
    if not plan["items"]:
        raise refuse("nothing_to_apply", "the plan has no items")
    try:
        # Nobody else may use this token or change a job from here to the last record.
        with journal.lock():
            return _locked_change(ctx, args, kind, build_items, plan, journal, build, keep,
                                  warnings, refuse)
    except history.JournalBusy:
        raise refuse("change_in_progress", "another plan --apply or rollback is running; nothing "
                     "was changed, run the preview again after it") from None


def _locked_change(ctx: Context, args: argparse.Namespace, kind: str, build_items: PlanFn,
                   plan: dict[str, Any], journal: history.ChangeJournal, build: str | None,
                   keep: frozenset[str], warnings: list[dict[str, str]],
                   refuse: Callable[..., Refusal]) -> Outcome:
    """The part of a change that only one process may run at a time."""
    entries = journal.read()[0]
    tx_mask = history.mask_token(args.token)
    tx_id = history.transaction_id(args.token)
    used = ex.transactions(entries)
    if tx_id in used or args.token in used:
        raise refuse("token_already_used", "one token confirms one run; run the preview again",
                     "--token")
    fresh, _, complete = _change_inventory(ctx, build)
    found = (forbidden_items(plan["items"], fresh, keep) if kind == ex.APPLY
             else ex.lost_rollback_items(plan, build_items(fresh, entries)))
    if found:
        raise refuse("protected_item", "must not be changed: " + ", ".join(
            f"{f['label']} ({f['reason']})" for f in found))
    if not complete or recheck(plan, fresh):
        raise refuse("state_changed", "the state changed after the preview; run it again")

    report = ex.run_changes(kind, plan, transaction=args.token, build=build, journal=journal,
                            changer=ctx.changer, clock=ctx.clock)
    after, _, complete = _change_inventory(ctx, build)
    check = ex.verify(plan, report, after)
    if not complete:
        check["verified"] = False
        check["problems"].append({"label": None, "reason": "inventory after the change is partial"})
    errors = [issue("change_failed", item["label"], f"launchctl exit code {code}")
              for item in plan["items"] if (code := report.returncodes.get(item["label"], 0))]
    try:
        journal.append({"kind": kind, "phase": "verify", "transaction": tx_mask,
                        "at": rfc3339(ctx.clock()), **check,
                        "jobs": ex.confirmed_jobs(plan, report, check),
                        "transaction_id": tx_id})
    except history.LogWriteError as exc:
        report.journal_error = report.journal_error or str(exc)
    if report.journal_error:
        errors.append(issue("log_write_failed", "--journal", report.journal_error))
    if not check["verified"]:
        warnings.append(issue("change_not_verified", "verification",
                              f"{len(check['problems'])} difference(s) after the change"))
    data = {
        "dry_run": False,
        "kind": kind,
        "domain": plan["domain"],
        "transaction": args.token,
        "journal": str(journal.path),
        "items": [{"domain": item["domain"], "label": item["label"], "action": item["action"],
                   "state": report.states[item["label"]], "change": item["change"]}
                  for item in plan["items"]],
        "changed": len(report.changed),
        "verification": check,
        "limitations": plan["limitations"],
    }
    if kind == ex.ROLLBACK:
        data["manual_review"] = plan["manual_review"]
        warnings += _review_warnings(plan)
    if not report.changed:
        code = EXIT_ERROR
    else:
        code = EXIT_PARTIAL if errors or not check["verified"] else EXIT_OK
    return Outcome(code, data, build=build, samples=1, warnings=warnings, errors=errors)


def _review_warnings(plan: dict[str, Any]) -> list[dict[str, str]]:
    found = plan.get("manual_review")
    return [issue("manual_review_required", "manual_review",
                  f"{len(found)} job(s) from the journal need a check by hand")] if found else []


def _change_command(ctx: Context, args: argparse.Namespace, kind: str, build_items: PlanFn,
                    journal: history.ChangeJournal | None,
                    keep: frozenset[str] = frozenset()) -> Outcome:
    build = Collector(ctx.runner).build_info().build
    if args.apply:
        assert journal is not None
        return _change(ctx, args, kind, build_items, journal, build, keep)
    records, warnings, complete = _change_inventory(ctx, build)
    entries = journal.read()[0] if journal is not None and kind == ex.ROLLBACK else []
    plan = build_items(records, entries)
    return _preview(ctx, kind, plan, build, complete, warnings + _review_warnings(plan))


def cmd_plan(ctx: Context, args: argparse.Namespace) -> Outcome:
    for label in args.keep:
        if not LABEL_RE.match(label):
            raise ArgError("--keep label contains unsupported characters")
    _check_change_args(ctx, args)
    keep = frozenset(args.keep)
    journal = history.ChangeJournal(Path(args.journal), ctx.redactor) if args.journal else None
    return _change_command(ctx, args, ex.APPLY,
                           lambda records, _: build_plan(records, domain=_gui_domain(ctx),
                                                         keep=keep),
                           journal, keep)


def cmd_rollback(ctx: Context, args: argparse.Namespace) -> Outcome:
    for label in args.label:
        if not LABEL_RE.match(label):
            raise ArgError("--label contains unsupported characters")
    _check_change_args(ctx, args)
    if args.journal is None:
        raise ArgError("rollback needs --journal FILE written by 'plan --apply'")
    if not Path(args.journal).expanduser().is_file():
        raise ArgError("--journal file does not exist")
    journal = history.ChangeJournal(Path(args.journal), ctx.redactor)
    broken = journal.read()[1]
    outcome = _change_command(
        ctx, args, ex.ROLLBACK,
        lambda records, entries: ex.build_rollback(entries, records, domain=_gui_domain(ctx),
                                                   labels=frozenset(args.label)),
        journal)
    if broken:
        outcome.warnings.append(issue("journal_lines_skipped", "--journal",
                                      f"{broken} unreadable line(s) in the journal"))
    return outcome


def cmd_collect(ctx: Context, args: argparse.Namespace) -> Outcome:
    if args.interval <= 0:
        raise ArgError("--interval must be greater than 0")
    if args.count is not None and args.count < 1:
        raise ArgError("--count must be at least 1")
    if args.duration is not None and args.duration <= 0:
        raise ArgError("--duration must be greater than 0")
    if args.top < 0:
        raise ArgError("--top must be at least 0")
    if args.keep_days < 1:
        raise ArgError("--keep-days must be at least 1")
    log_dir = Path(args.log_dir)
    if history.is_inside_repo(log_dir):
        raise ArgError("--log-dir must not be inside the repository directory")

    writer = history.LogWriter(log_dir, keep_days=args.keep_days, redactor=ctx.redactor)
    try:
        writer.ensure_dir()
    except history.LogWriteError as exc:
        return Outcome(EXIT_ERROR, None,
                       errors=[issue("log_write_failed", "--log-dir", str(exc))])

    col = _collector(ctx)
    info = col.build_info()
    profile = history.build_profile_block(col, info)
    base_warnings = list(col.warnings)
    read_procs = _processes_fn(ctx)
    domains = [_gui_domain(ctx), "system"]

    def take_and_write(seq: int) -> None:
        step_col = _collector(ctx)
        point = step_col.snapshot(info.build, with_footprint=True)
        epoch = ctx.clock()
        step_warnings = list(base_warnings) + list(step_col.warnings)

        before = read_procs()
        after = read_procs() if before is not None else None
        procs = history.build_top_processes(
            before, after, ctx.footprint_fn, ctx.self_pid, args.top)

        domain_records: dict[str, list[dict[str, Any]]] = {}
        for dom in domains:
            recs, warns, _, _ = _collect_domain(ctx, dom, info.build)
            domain_records[dom] = recs
            step_warnings.extend(warns)
        svc_summary = history.summarize_services(domain_records)
        self_usage = history.self_resource_usage(ctx.self_pid, ctx.footprint_fn)

        record = history.build_history_record(
            epoch=epoch,
            sequence=seq,
            profile=profile,
            point=point,
            processes=procs,
            services_summary=svc_summary,
            collector_self=self_usage,
            warnings=_dedupe(step_warnings),
        )
        writer.write_record(record, epoch)

    start = ctx.monotonic()
    seq = 0
    interrupted = False
    try:
        while True:
            seq += 1
            try:
                take_and_write(seq)
            except KeyboardInterrupt:
                interrupted = True
                take_and_write(seq)
                break
            if args.count is not None and seq >= args.count:
                break
            if args.duration is not None and (ctx.monotonic() - start) >= args.duration:
                break
            target = start + seq * args.interval
            delay = target - ctx.monotonic()
            if delay > 0:
                try:
                    ctx.sleep(delay)
                except KeyboardInterrupt:
                    interrupted = True
                    seq += 1
                    take_and_write(seq)
                    break
    except history.LogWriteError as exc:
        return Outcome(EXIT_ERROR, None, build=info.build, samples=seq,
                       window_s=round(ctx.monotonic() - start, 3),
                       errors=[issue("log_write_failed", "--log-dir", str(exc))])

    data = {
        "log_dir": str(writer.log_dir),
        "records_written": seq,
        "files": sorted(str(p) for p in writer.written_files),
        "interrupted": interrupted,
        "keep_days": args.keep_days,
    }
    return Outcome(EXIT_OK, data, build=info.build, samples=seq,
                   window_s=round(ctx.monotonic() - start, 3))


def cmd_calibrate_os(ctx: Context, args: argparse.Namespace) -> Outcome:
    policy = _load_policy(ctx, args)
    if args.build is not None and not valid_build(args.build):
        raise ArgError("--build must look like 26A100")
    log_dir = Path(args.log_dir).expanduser()
    if not log_dir.is_dir():
        raise ArgError("--log-dir does not exist")
    col = _collector(ctx)
    build = args.build or col.build_info().build
    if build is None:
        return Outcome(EXIT_ERROR, None, warnings=col.warnings, errors=[issue(
            "build_unknown", "build", "the current build is unknown; pass --build")])
    try:
        data = os_build.calibrate(log_dir, build, policy.boot_time_tolerance_s)
    except OSError:
        return Outcome(EXIT_ERROR, None, build=build, errors=[issue(
            "log_read_failed", "--log-dir", "the history files cannot be read")])
    warnings = list(col.warnings)
    if data["unreadable_lines"]:
        warnings.append(issue("history_lines_skipped", "--log-dir",
                              f"{data['unreadable_lines']} unreadable line(s) in the history"))
    ready = data["status"] != os_build.NEEDS_VERIFICATION
    return Outcome(EXIT_OK if ready else EXIT_PARTIAL, data, build=build, samples=data["points"],
                   warnings=warnings)


HANDLERS: dict[str, Callable[[Context, argparse.Namespace], Outcome]] = {
    "profile": cmd_profile,
    "memory": cmd_memory,
    "processes": cmd_processes,
    "services": cmd_services,
    "explain": cmd_explain,
    "measure": cmd_measure,
    "admission": cmd_admission,
    "plan": cmd_plan,
    "rollback": cmd_rollback,
    "collect": cmd_collect,
    "estimate": cmd_estimate,
    "admit": cmd_admit,
    "matrix": cmd_matrix,
    os_build.COMMAND: cmd_calibrate_os,
}


# ------------------------------------------------------------------ output


def _gib(obj: dict[str, Any]) -> str:
    value = metric_value(obj)
    return "UNKNOWN" if value is None else f"{value / 2**30:.2f} GiB [{obj['provenance']}]"


def _recommendation_lines(estimate: dict[str, Any]) -> list[str]:
    return [f"  совет: {r['action']}; экономия (оценка): {_gib(r['savings'])}; "
            f"после этого: {r['fit_after'] or 'UNKNOWN'}"
            for r in estimate["recommendations"] if r["applicable"]]


CONTEXT_TEXT = {
    llm_fit.CONTEXT_ARGUMENT: "задан --context",
    llm_fit.CONTEXT_OLLAMA: "num_ctx из манифеста Ollama",
    llm_fit.CONTEXT_ASSUMED: "допущение: контекст не задан",
}


def _estimate_lines(data: dict[str, Any]) -> list[str]:
    lines = [
        f"{data['model']}: {data['fit']['reason']}",
        f"  класс данных: {data['evidence_class']} — {data['evidence_note']}",
        f"  веса: {_gib(data['weights'])}",
        f"  KV-кэш: {_gib(data['kv_cache'])} "
        f"(контекст {data['inputs']['context_tokens']}, "
        f"{CONTEXT_TEXT[data['inputs']['context_source']]})",
        f"  оверхед движка: {_gib(data['engine_overhead'])}",
    ]
    if data.get("risk_peak_lower_bound") is not None:
        lines.append(
            f"  нижняя граница пика (прервано прогонов: {data['interrupted_runs']}): "
            f"{_gib(data['risk_peak_lower_bound'])}"
        )
    lines.extend(_recommendation_lines(data))
    return lines


def _review_lines(data: dict[str, Any]) -> list[str]:
    return [f"  check by hand: {r['label']} ({r['reason']}): {r['message']}"
            for r in data.get("manual_review", [])]


def _change_lines(cmd: str, data: dict[str, Any]) -> list[str]:
    verb = "disable" if cmd == "plan" else "enable"
    if not data["dry_run"]:
        lines = [f"changed: {data['changed']} of {len(data['items'])}. Domain {data['domain']}"]
        lines += [f"  {item['state']}: {verb} background launch: {item['label']}"
                  for item in data["items"]]
        lines += [f"  problem: {p['label']}: {p['reason']}"
                  for p in data["verification"]["problems"]]
        lines += _review_lines(data)
        lines.append(f"  journal: {data['journal']}")
        if cmd == "plan":
            lines.append("  undo: mmo rollback --journal FILE (preview first)")
        return lines
    lines = [f"DRY RUN: nothing was changed. Domain {data['domain']}"]
    lines += [f"  would {verb} background launch: {item['label']}" for item in data["items"]]
    lines += _review_lines(data)
    lines.append(f"  excluded: {len(data['excluded'])}")
    lines.append(f"  apply: {data['apply_status']}")
    if data["confirmation"]:
        lines.append(f"  to apply within {data['confirmation']['valid_s']} s, repeat this command "
                     f"with --apply --yes --token {data['confirmation']['token']} "
                     "--journal ~/Library/Logs/mmo/changes.jsonl")
    return lines


def _text(env: dict[str, Any]) -> str:
    lines = [f"mmo {env['command'] or '?'}: {env['status']} (exit {env['exit_code']})"]
    data = env["data"]
    cmd = env["command"]
    if isinstance(data, dict):
        if cmd == "memory":
            l1, l3, l4 = data["levels"]["1"], data["levels"]["3"], data["levels"]["4"]
            lines.append(f"pressure: {metric_value(l3['pressure_state'])} "
                         f"(level {metric_value(l3['pressure_level'])})")
            lines.append(f"swap used: {metric_value(l4['swap_used'])} bytes")
            lines.append(f"immediately free: {metric_value(l1['immediately_free'])} bytes")
            lines.append(f"layer 1 residual: {metric_value(l1['residual'])} pages, "
                         f"reconciliation {metric_value(l1['reconciliation']) or 'UNKNOWN'}")
        elif cmd == "admission":
            lines.append(f"decision: {data['decision']} / {data['reason']}")
            for p in data.get("problems", []):
                lines.append(f"  problem: {p['code']} {p['detail']}")
        elif cmd == "estimate":
            lines.extend(_estimate_lines(data))
        elif cmd == "matrix":
            lines.append(data["table"])
        elif cmd == "admit":
            lines.append(f"ответ: {data['answer']} ({data['decision']} / {data['reason']})")
            lines.append(f"  {data['explanation']}")
            lines.append(f"  класс данных: {data['evidence_class']} — {data['evidence_note']}")
            lines.append(f"  калибровка: {data['calibration']['status']} — "
                         f"{data['calibration']['reason']}")
            if data.get("risk_peak_lower_bound") is not None:
                count = (data.get("estimate") or {}).get("interrupted_runs", 0)
                lines.append(
                    f"  нижняя граница пика (прервано прогонов: {count}): "
                    f"{_gib(data['risk_peak_lower_bound'])}"
                )
            for p in data["problems"]:
                lines.append(f"  problem: {p['code']} {p['detail']}")
            if data["free_memory"]:
                lines.extend(advice.text_lines(data["free_memory"]))
            if data["estimate"]:
                lines.extend(_recommendation_lines(data["estimate"]))
        elif cmd == "services":
            lines.append(f"jobs: {len(data['items'])}, graph_complete=false")
            for cls, n in sorted(data["protection_counts"].items()):
                lines.append(f"  {cls}: {n}")
        elif cmd in ("plan", "rollback"):
            lines.extend(_change_lines(cmd, data))
        elif cmd == "explain" and data.get("service"):
            svc = data["service"]
            lines.append(f"{svc['domain']} {svc['label']}: protection "
                         f"{svc['protection']['class']}, override {svc['override']}, "
                         f"loaded {svc['loaded']}, running {svc['running']['state']}")
        elif cmd == os_build.COMMAND:
            lines.append(f"build {data['build']}: {data['status']}")
            lines.append(f"  clean windows: {data['clean_windows']}, in a row: "
                         f"{data['clean_streak']} of {data['required_clean_windows']}, "
                         f"with points out of range: {data['dirty_windows']}")
            lines.append(f"  {data['next_step']}")
            lines += [f"    {line}" for line in (data["config"] or "").splitlines()]
        elif cmd == "collect":
            lines.append(f"records written: {data['records_written']} "
                         f"(interrupted={data['interrupted']})")
            lines.append(f"log dir: {data['log_dir']}")
        else:
            lines.append("use --json for full details")
    for w in env["warnings"]:
        lines.append(f"warning: {w['code']}: {w['message']}")
    for e in env["errors"]:
        lines.append(f"error: {e['code']}: {e['message']}")
    return "\n".join(lines) + "\n"


def _emit(ctx: Context, env: dict[str, Any], as_json: bool) -> int:
    env = ctx.redactor.tree(env)
    problems = validate_envelope(env)
    if problems:
        env = build_envelope(env.get("command"), EXIT_ERROR, None, collected_at=None, build=None,
                             errors=[issue("internal_schema_error", "envelope", problems[0])])
    if as_json:
        ctx.stdout.write(dumps(env) + "\n")
    else:
        ctx.stdout.write(_text(env))
    return int(env["exit_code"])


def _redacting_excepthook(redactor: Redactor) -> Callable[..., None]:
    """Last line of defence (F-02): an uncaught error never prints a raw path or user name."""
    def hook(exc_type: type[BaseException], exc: BaseException, tb: Any) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        sys.stderr.write(redactor.text(text))
    return hook


def main(argv: Sequence[str] | None = None, ctx: Context | None = None) -> int:
    ctx = ctx or Context()
    if argv is None:  # a real process entry, not a test call
        sys.excepthook = _redacting_excepthook(ctx.redactor)
    args_list = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in args_list
    args_list = [a for a in args_list if a != "--json"]
    command = args_list[0] if args_list and args_list[0] in COMMANDS else None
    parser = _build_parser()

    def finish(outcome: Outcome) -> int:
        env = build_envelope(
            command, outcome.exit_code, outcome.data, collected_at=rfc3339(ctx.clock()),
            build=outcome.build, samples=outcome.samples, window_s=outcome.window_s,
            warnings=_dedupe(outcome.warnings), errors=outcome.errors)
        return _emit(ctx, env, as_json)

    try:
        args = parser.parse_args(args_list)
    except ArgError as exc:
        return finish(Outcome(EXIT_INVALID, None,
                              errors=[issue("invalid_arguments", "argv", str(exc))]))
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    if args.command is None:
        return finish(Outcome(EXIT_INVALID, None,
                              errors=[issue("missing_command", "argv",
                                            "a command is required: " + ", ".join(COMMANDS))]))
    try:
        outcome = HANDLERS[args.command](ctx, args)
    except KeyboardInterrupt:
        # F-02: Ctrl-C in a blocking window must still end with one redacted JSON object.
        ctx.stderr.write(ctx.redactor.text("mmo: interrupted; no result\n"))
        message = "interrupted by the user before a result was produced"
        if getattr(args, "apply", False):
            message += "; some changes may have been made, see the journal and run a rollback"
        outcome = Outcome(EXIT_ERROR, None, errors=[issue("interrupted", "command", message)])
    except ArgError as exc:
        outcome = Outcome(EXIT_INVALID, None, errors=[issue("invalid_arguments", "argv", str(exc))])
    except InputError as exc:
        outcome = Outcome(EXIT_ERROR, None,
                          errors=[issue("invalid_input", exc.field_name, str(exc))])
    except Refusal as exc:
        outcome = exc.outcome
    except history.LogWriteError as exc:
        outcome = Outcome(EXIT_ERROR, None, errors=[issue("log_write_failed", "--journal",
                                                          f"nothing was changed: {exc}")])
    except PolicyViolation as exc:
        outcome = Outcome(EXIT_REFUSED, None,
                          errors=[issue("policy_violation", "runner", str(exc))])
    except Exception as exc:  # noqa: BLE001 - always answer with one JSON object
        ctx.stderr.write(ctx.redactor.text(f"mmo: internal error: {type(exc).__name__}\n"))
        outcome = Outcome(EXIT_ERROR, None, errors=[issue("internal_error", "command",
                                                          type(exc).__name__)])
    return finish(outcome)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

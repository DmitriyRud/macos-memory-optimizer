"""Regenerate the anonymised fixtures in tests/fixtures/research from docs/research.

Keeps only the fields the tests need (sample headers, sysctl and vm_stat
sections, launchctl override tables, the service listing, sys_footprint
blocks, build metadata). Process tables, environments, host names and any
home path are dropped or redacted. Run from the repository root:

    python3 tests/fixtures/make_fixtures.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / "docs" / "research"
OUT = Path(__file__).resolve().parent / "research"

sys.path.insert(0, str(ROOT / "src"))
from mmo.redact import Redactor  # noqa: E402

REDACTOR = Redactor.from_environment()
KEEP_SECTIONS = {"sysctl", "vm_stat"}


def clean(text: str) -> str:
    text = REDACTOR.text(text)
    text = re.sub(r"/Users/[^/\s]+", "<HOME>", text)
    return text


def strip_series(text: str) -> str:
    out: list[str] = []
    keep = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("=== SAMPLE") or s.startswith("===== SAMPLE") or s.startswith("UTC: "):
            out.append(line)
            keep = False
            continue
        header = re.match(r"^--- ?(.+?) ?---$", s)
        if header:
            keep = header.group(1).strip().lower() in KEEP_SECTIONS
            if keep:
                out.append(line)
            continue
        if keep:
            out.append(line)
    return "\n".join(out) + "\n"


def services_block(text: str) -> str:
    lines = text.splitlines()
    out = [lines[0]] if lines and lines[0].startswith("TS=") else []
    out.append("gui/<uid> = {")
    inside = False
    for line in lines:
        if line.strip() == "services = {":
            inside = True
        if inside:
            out.append(line)
            if line.strip() == "}":
                break
    out.append("}")
    return "\n".join(out) + "\n"


def metadata(text: str) -> str:
    keep = ("TS=", "ProductVersion", "BuildVersion", "hw.memsize", "hw.pagesize", "kern.boottime")
    return "\n".join(ln for ln in text.splitlines() if ln.startswith(keep)) + "\n"


def footprint_blocks(text: str) -> str:
    keep = [ln for ln in text.splitlines()
            if re.match(r"^(=====|TS=|\d{4}-|\s+(boot_carveout|sys_wired|sys_unwired|"
                        r"sys_footprint):)", ln)]
    return "\n".join(keep) + "\n"


KEEP_SERVICE_KEYS = ("path", "type", "state", "program", "domain", "runs", "pid",
                     "last exit code", "job state")


def service_sample(text: str) -> str:
    """Single-service `launchctl print` sample: top-level scalar fields only.

    Environment, endpoints and event blocks are dropped (they carry session tokens).
    """
    out: list[str] = []
    for line in text.splitlines():
        if line.startswith(("TS=", "gui/", "system/")) or line == "}":
            out.append(line)
            continue
        match = re.match(r"^\t([a-z ]+?) = ", line)
        if match and match.group(1) in KEEP_SERVICE_KEYS:
            out.append(line)
    return "\n".join(out) + "\n"


def write(name: str, content: str) -> None:
    path = OUT / name
    path.write_text(clean(content), encoding="utf-8")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    raw = RESEARCH / "baseline" / "raw"
    write("baseline_series.txt", strip_series((raw / "series_10s.txt").read_text()))
    write("baseline_print_disabled_gui.txt", (raw / "launchctl_print_disabled_gui.txt").read_text())
    write("baseline_print_disabled_system.txt",
          (raw / "launchctl_print_disabled_system.txt").read_text())
    write("baseline_print_gui_services.txt",
          services_block((raw / "launchctl_print_gui.txt").read_text()))
    write("launchctl_print_service_sample.txt",
          service_sample((raw / "launchctl_print_service_sample.txt").read_text()))
    write("plist_samples_plutil.txt", (raw / "plist_samples_plutil.txt").read_text())
    write("baseline_system_metadata.txt", metadata((raw / "system_metadata.txt").read_text()))
    write("baseline_sys_footprint_start.txt",
          footprint_blocks((raw / "footprint_sysFootprint.txt").read_text()))
    write("baseline_sys_footprint_end.txt", footprint_blocks((raw / "end_check.txt").read_text()))

    ln = RESEARCH / "load_normal" / "raw"
    write("load_normal_series.txt", strip_series((ln / "series_10s.txt").read_text()))
    write("load_normal_sys_footprint_start.txt",
          footprint_blocks((ln / "footprint_sysFootprint_start.txt").read_text()))
    write("load_normal_sys_footprint_end.txt",
          footprint_blocks((ln / "footprint_sysFootprint_end.txt").read_text()))

    ln3 = RESEARCH / "load_normal_3" / "raw"
    write("load_normal_3_series.txt", strip_series((ln3 / "series_10s.txt").read_text()))

    c2 = RESEARCH / "experiment_chrome_control_2" / "raw"
    write("control_2_before_footprint.txt", footprint_blocks((c2 / "before_footprint.txt")
                                                             .read_text()))
    write("control_2_after_footprint.txt", footprint_blocks((c2 / "after_footprint.txt")
                                                            .read_text()))

    manifest = {
        "load_normal_2": sorted(p.name for p in (RESEARCH / "load_normal_2" / "raw").iterdir()),
        "experiment_pairs": {
            pair.name: {f.name: f.stat().st_size for f in sorted((pair / "raw").iterdir())}
            for pair in sorted((RESEARCH / "experiment_pairs").iterdir())
            if pair.is_dir() and (pair / "raw").is_dir()
        },
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()

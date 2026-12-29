<p align="center"><img src="docs/logo.png" width="128" alt="macOS Memory Optimizer logo"></p>

# macos-memory-optimizer (`mmo`)

Will this local LLM fit into this Mac, and is now a good moment to load it? macOS
memory-pressure analysis, LLM size estimates and service planning with a preview first.

`mmo` observes memory pressure, estimates the memory a local model needs, inventories launchd
services and evaluates whether the machine currently has headroom for a large local workload
(called `LOCAL_AI` here). **It changes nothing on the system without your confirmation**, and the
only thing it can change is the background launch of third-party jobs of your own user session.

> Status: **0.2.0, unreleased.** The last release, 0.1.0, is a read-only MVP. The apply path is
> tested with fakes only and was not run on a live system yet. See
> [Known limitations](#known-limitations).

![Menu bar popover](docs/screenshot-popover.png)

## Screenshots

The screenshots show 0.1.0; the texts and buttons of 0.2.0 differ.

**Decisions and plan S1.** Admission rules, diagnostic findings and the preview of the S1 plan. In 0.2.0 "Apply" is unlocked by a preview with a confirmation token.

![Decisions and plan S1 window](docs/screenshot-plan.png)

**History.** Synchronized pressure, swap/pageouts and Layer 1 charts over the last two hours, with memory accounting 0-5 and the top processes.

![History window](docs/screenshot-history.png)

## The problem and the approach

Memory numbers on macOS are easy to misread. "Free" memory is not the quantity that matters,
different tools report overlapping figures, and many "optimizer" tools promise savings from
disabling background services without ever measuring the effect. In the research phase of this
project (see [`docs/research/SUMMARY.md`](docs/research/SUMMARY.md)) none of the reviewed tools
published a measurement that proved such savings.

`mmo` therefore starts from evidence instead of actions:

- **Accounting without double counting.** One snapshot is split into layers 0-5, the
  reconciliation residual of the page balance is checked, and inconsistent snapshots are
  flagged ([`docs/spec/Memory-Metrics.md`](docs/spec/Memory-Metrics.md)).
- **Admission decision from pressure and trends**, not from `free + inactive`: a window of 61
  `vm_stat` samples (10 s apart) is reduced to a decision `ALLOW`, `DEFER`, `DENY` or `UNKNOWN`.
- **Model size from the files, not from the name.** Weights are read from the safetensors headers
  or the local Ollama manifest, the KV cache is computed from the model configuration, and every
  number says whether it is measured, computed or approximate.
- **Service inventory with identity checks.** A launchd job is identified by the tuple
  `(domain, label, plist path, executable path, team id, apple platform binary)`; protected and
  unverifiable services are never candidates
  ([`docs/spec/Service-Management.md`](docs/spec/Service-Management.md)).
- **Preview first.** `plan` shows what rule S1 would propose to disable and why. Nothing is
  executed until you confirm that very preview.

## Quick start

Requirements: macOS, Python 3.11 or newer, **standard library only** (no third-party packages).

```sh
git clone https://github.com/DmitriyRud/macos-memory-optimizer.git && cd macos-memory-optimizer

PYTHONPATH=src python3 -m mmo profile
PYTHONPATH=src python3 -m mmo memory --json
PYTHONPATH=src python3 -m mmo services --domain gui/$(id -u)
PYTHONPATH=src python3 -m mmo plan --dry-run

PYTHONPATH=src python3 -m mmo estimate qwen3.5:4b   # does the model fit? (instant)
PYTHONPATH=src python3 -m mmo matrix qwen3.5:4b     # sizes by weight width and context
PYTHONPATH=src python3 -m mmo admit qwen3.5:4b      # may I load it now? (about 600 s)
```

Optionally install the console script `mmo` with `pip install -e .` and run `mmo <command>`.

With `--json`, stdout contains exactly one JSON v1 object; hints and diagnostics go to stderr.

## macOS app (Swift, in progress)

The native Swift menu bar app in `swift/MMOApp` is under development. "Run M2 (10 min)" only reads
and does not depend on the plan of services; "Apply…" stays locked until the CLI returns a plan
preview with a confirmation token. The model and the context for `admit` are set in Settings
(default `qwen3.5:4b`, 4096); an empty model checks the memory conditions only. After a full window
the app shows the answer, its calibration status and what to free. `estimate` and `matrix` are
available only in the command line. The app uses the CLI copy inside its bundle or the one chosen
in Settings and does not search the disk for a source checkout. See the
[Swift app README](swift/README.md) for build and run instructions.

The app is **not signed with a Developer ID and not notarised**: that needs a paid Apple Developer
certificate, which this project does not have. A copy downloaded from the internet is blocked by
Gatekeeper, so build the app from source.

## Commands

Contract: [`docs/spec/CLI-Specification.md`](docs/spec/CLI-Specification.md).

| Command | What it does |
|---|---|
| `profile` | Build, page size, usable memory, boot time, availability of data sources. |
| `memory` | One snapshot of layers 0-5, `inconsistent_snapshot`, `sys_footprint`. |
| `processes` | pid, start time, footprint (`proc_pid_rusage`), rss, coverage, own footprint. |
| `estimate MODEL` | Does a local LLM fit: weights, KV cache, engine overhead, GPU limit, recommendations. |
| `admit [MODEL]` | One answer, `можно` (yes) / `нельзя` (no) / `неизвестно` (unknown), with a reason: model size joined with the M2 window. After `DEFER` or `DENY` also what to free. |
| `matrix MODEL [--contexts N,N,...]` | Table of sizes and fit status by weight width and context. Arithmetic only, no model is run. |
| `services [--domain D]` | launchd inventory for `gui/<uid>` and `system`, identity tuple, protection class, `graph_complete=false`. |
| `explain DOMAIN LABEL` | Layers, evidence and limitations for one `(domain, label)` pair. |
| `measure [--samples N] [--interval S]` | VM series (default 61 x 10 s, **blocks for about 600 s**), median and R-7 quartiles, `sys_footprint` at points 0/20/40/60. |
| `admission [--input FILE] [--max-age S]` | Decision M2: a fresh window (about 600 s) or a fresh `measure` JSON, checked for `collected_at`, `boot_time` and build. |
| `plan [--dry-run] [--keep LABEL]...` | Disable plan under rule S1, **a preview by default**. |
| `plan --apply --yes --token T --journal FILE` | Turns off the background launch of the jobs in the confirmed preview. |
| `rollback --journal FILE [--label LABEL]...` | Turns it on again for the jobs `plan --apply` turned off; the same preview and confirmation. |
| `calibrate-os --log-dir DIR` | Counts clean windows of a new macOS build in the collected history, read-only. |
| `collect --log-dir DIR [--interval S] [--count N] [--duration S]` | Foreground JSONL history collector (daily files, rotation, read-only). |

Exit codes: `0` ok, `2` invalid_request, `3` partial, `4` refused, `5` error.
A consumer must open an admission result only when `schema_version=1`, the exit code is `0` and
`decision=ALLOW`; for `admit` a model must be named, `answer` must be `можно`, and the weights and
the calibration must be confirmed. The exit code of the process counts, not only the one in the JSON
(reference implementation: `mmo.consumer.admission_permits`).

## Will a local LLM fit?

```sh
mmo estimate qwen3.5:4b --json                          # model pulled by Ollama
mmo estimate my-model --config config.json --weight-bits 4   # only a config.json at hand
mmo estimate some:70b --params 70000000000 --weight-bits 4   # only the parameter count
mmo admit qwen3.5:4b --json                             # size and current conditions together
```

`estimate` adds the weights and the KV cache, plus the engine overhead if it was measured, and
compares the total with the GPU limit reported by Metal (no `sudo`) and with the memory available
now:

| Status | Meaning |
|---|---|
| `FITS` | At most 85% of the GPU limit and of the available memory, normal pressure. |
| `TIGHT` | Within the last 15% of a limit, raised pressure, or the GPU limit is unknown. |
| `DOES_NOT_FIT` | A limit is exceeded; `reason` says which one. |
| `UNKNOWN` | The model size or the memory state could not be determined. |

The context is `--context`, else `num_ctx` of the local Ollama model, else 4096 as an assumption
that is marked in the output. The KV cache comes from `config.json` or, for GGUF models, from the
first 64 KiB of the weights file; a header that is not recognised gives `UNKNOWN` with a reason.

For `TIGHT` and `DOES_NOT_FIT` it lists four options: lower weight quantisation, a shorter
context, a quantised KV cache and layer offload. Each has a calculated saving, marked as an
estimate. Layer offload relieves only the GPU limit: on Apple Silicon the CPU and the GPU share
the same memory.

`admit` never starts, stops or unloads a model. It answers `DENY` at once if the model exceeds a
permanent limit; otherwise it collects the 600 s window first. `ALLOW` needs two things besides a
calm window and enough memory:

- **Real weights.** The files of the model are on the disk with the size their manifest names. A size
  calculated from `--params` or a `config.json` ends in `UNKNOWN / WEIGHTS_NOT_CONFIRMED`.
- **An engine overhead measured on this very artifact and engine version.** Today only `qwen3.5:4b`
  with a context up to 8192, batch 1 and a 16-bit KV cache has one, on Ollama 0.40.23. `admit`
  compares the Ollama manifest and the version of the installed application with the measured ones.
  Another model, another version or a larger request that would otherwise pass gets
  `UNKNOWN / ENGINE_OVERHEAD_UNCALIBRATED` and exit code `3`.

Every answer carries `calibration`: today `NOT_VALIDATED` or `NOT_CALIBRATED`. The rule comes from 12
pairs of runs of one model on one Mac and was never checked on independent runs, so an `ALLOW` is a
careful estimate and not a guarantee. It says nothing about the quality or the speed of the model.

### What to free

When the answer is `DEFER` or `DENY`, `admit` adds the block `free_memory`: how many GiB are missing
(to fit at all, and with the 15% reserve that `ALLOW` needs) and the largest programs by footprint,
helpers counted with their application. Parts of macOS are only summed and never listed. If a
permanent limit is exceeded, it says that freeing memory will not help. Remote-access programs are
marked: closing one ends the session. **`mmo` closes nothing**, and it does not promise that closing
a program frees exactly its footprint: that effect was not measured.

### Admission thresholds

`measure`, `admission`, `estimate`, `admit` and `matrix` read an optional TOML file,
`<HOME>/.config/mmo/config.toml` or the one given with `--policy FILE`:

```toml
[admission]
pageouts_max_growth_pages = 0  # default: any growth of Pageouts means DEFER
boot_time_tolerance_s = 5      # a smaller kern.boottime shift is not a reboot
qwen3_5_4b_overhead_mib = 2176 # MiB, or "measured"
# allowed_os_builds = ["26A100"]                       # a build that is not in the built-in list
# os_calibration = "~/.config/mmo/os-26A100.json"      # its saved `mmo calibrate-os --json` report
```

An unknown key or a value out of range is an error (exit code `2`).

**Engine overhead.** One rule for `estimate`, `admit` and `matrix`: the measured value of the model
counts, and `qwen3_5_4b_overhead_mib` replaces it only when it is larger. `"measured"` takes the
measurement as it is. A smaller number is ignored with the warning `engine_overhead_config_ignored`,
so a setting can make the answer more careful but never less. A measurement covers requests up to its
own context and batch; beyond them the value is only a guide and `admit` does not answer `ALLOW`.
New measurements follow the template in
[`docs/research/llm-runs/protocol.md`](docs/research/llm-runs/protocol.md).

### A new macOS build

The M1 range is known for three builds. After an update of macOS the new build stays
`NEEDS_VERIFICATION`, and `ALLOW` is impossible, until it is checked:

```sh
mmo collect --log-dir "<HOME>/Library/Logs/mmo"               # about 3 hours at the default 60 s
mmo calibrate-os --log-dir "<HOME>/Library/Logs/mmo" --json > "<HOME>/.config/mmo/os-26A100.json"
```

`calibrate-os` needs three clean windows of 61 points in a row. It prints the two configuration keys
to add. The key `allowed_os_builds` alone is not enough, and a report with fewer clean windows is not
accepted. An allowed build opens only the memory window: `plan --apply` stays refused on it.

## Turning off background launch

```sh
mmo plan                          # preview: jobs, risks, exclusions, and a token valid for 10 minutes
mmo plan --apply --yes --token TOKEN --journal "<HOME>/Library/Logs/mmo/changes.jsonl"
mmo rollback --journal "<HOME>/Library/Logs/mmo/changes.jsonl"     # preview of the undo, with its own token
```

- The only action is `launchctl disable gui/<uid>/<label>` for the jobs of the preview. Running
  processes are not stopped, and an application opened by you keeps working.
- The token stands for exactly this list in this state. If the state, the list or `--keep` changed,
  the run is refused (exit code `4`) and nothing is changed. One token confirms one run.
- Only one `plan --apply` or `rollback` runs at a time for a journal directory (a lock file next to
  the journal); the second one is refused with `change_in_progress`.
- Right before the change the inventory is read again and the protections are checked a second time:
  the `system` domain, Apple components, original overrides, `local.mmo.collect` and remote access
  (RealVNC, TeamViewer, AnyDesk, Chrome Remote Desktop, Screens and similar) are never touched.
- The journal is written before each change. After the run the state is read again and compared.
- `rollback` touches only a job that `mmo` turned off for certain and that is still the same
  unprotected program. Anything doubtful (a timeout, a lost result, another program under the same
  label, a new protection) is listed under `manual_review` with the command to run by hand.
- `rollback` sets the job to "enabled" explicitly. It works the same as before, but it is not an
  exact return to "no override", and `plan` does not list such a job again.
- **No memory saving is promised.** Nobody has measured one, including this project.

## Collecting history

`collect` runs in the foreground and appends one detailed JSON object per line (JSON Lines) to
daily log files (`<DIR>/mmo-YYYYMMDD.jsonl`) for later offline analysis. It uses only the
read-only allowlist, never runs `sudo`, never daemonises, and stops cleanly on `Ctrl-C` (exit
code `0`) after writing a final record.

```sh
PYTHONPATH=src python3 -m mmo collect \
  --log-dir "<HOME>/Library/Logs/mmo" \
  --interval 60 \
  --keep-days 14
```

Optional flags: `--count N` (stop after `N` records), `--duration SEC` (stop after `SEC`
seconds), `--top N` (top `N` processes by footprint, default `15`), `--keep-days DAYS` (default
`14`).

### Example record (placeholder values)

```json
{
  "schema_version": 1,
  "collected_at": "2026-12-19T15:00:00.123+01:00",
  "boot_time": 1797590667,
  "sequence": 1,
  "profile": {
    "os_version": "26.7.3",
    "build": "<BUILD>",
    "build_verified": true,
    "arch": "arm64",
    "model_name": "<MODEL>",
    "cpu_count": 10
  },
  "memory": {
    "timestamp": "2026-12-19T14:00:00.100Z",
    "boot_time": 1797590667,
    "levels": {
      "0": {"memsize": {"value": 17179869184, "unit": "bytes", "kind": "gauge", "source": "sysctl hw.memsize", "provenance": "MEASURED", "reason": null}},
      "1": {"free": {"value": 200000, "unit": "pages", "kind": "gauge", "source": "vm_stat", "provenance": "MEASURED", "reason": null}},
      "2": {"file_backed": {"value": 300000, "unit": "pages", "kind": "gauge", "source": "vm_stat", "provenance": "MEASURED", "reason": null}},
      "3": {
        "pressure_level": {"value": 1, "unit": "level", "kind": "category", "source": "sysctl kern.memorystatus_vm_pressure_level", "provenance": "MEASURED", "reason": null},
        "pressure_state": {"value": "NORMAL", "unit": "category", "kind": "category", "source": "sysctl kern.memorystatus_vm_pressure_level", "provenance": "COMPUTED", "reason": null},
        "memorystatus_level": {"value": 80, "unit": "percent", "kind": "gauge", "source": "sysctl kern.memorystatus_level", "provenance": "MEASURED", "reason": null}
      },
      "4": {"swap_used": {"value": 0, "unit": "bytes", "kind": "gauge", "source": "sysctl vm.swapusage (0.01M resolution)", "provenance": "MEASURED", "reason": null}},
      "5": {"omitted": true, "reason": "App Memory, Cached Files and Memory Used are omitted"}
    },
    "inconsistent_snapshot": false,
    "sys_footprint": {"value": 8838447104, "unit": "bytes", "kind": "gauge", "source": "footprint --sysFootprint (MB read as MiB)", "provenance": "MEASURED", "reason": null}
  },
  "processes": {
    "top": [
      {"pid": 1234, "start": "2026-12-19T10:00:00.000Z", "footprint_bytes": 524288000, "footprint_error": null, "rss_bytes": 262144000, "self": false}
    ],
    "limit": 15,
    "coverage": {"processes": 320, "footprint_available": 140, "percent": 43.75}
  },
  "services_summary": {
    "total": 420,
    "by_domain": {
      "gui/501": {"total": 180, "loaded": {"true": 160, "false": 20}, "running": {"RUNNING": 90, "NOT_RUNNING": 90}, "protection": {"PROTECTED": 150, "CANDIDATE": 30}},
      "system": {"total": 240, "loaded": {"true": 220, "false": 20}, "running": {"RUNNING": 110, "NOT_RUNNING": 130}, "protection": {"PROTECTED": 240}}
    }
  },
  "collector_self": {
    "pid": 4242,
    "rss_bytes": 24117248,
    "footprint_bytes": 18874368,
    "footprint_error": null,
    "cpu_user_s": 0.125,
    "cpu_system_s": 0.045
  },
  "warnings": []
}
```

### Interval, log location, retention and privacy

- **Recommended interval:** `60` seconds for normal daily work. A 60 s cadence captures pressure
  transitions, swap growth and workload shifts while keeping disk usage small (~1440 lines/day)
  and keeping the collector's own CPU and memory footprint negligible (recorded in
  `collector_self` on every line).
- **File mode:** log files are created with mode `0600`; an existing file for the current day is
  tightened to `0600`. Files from earlier days keep their mode until rotation deletes them.
- **Log location:** always store logs **outside** the repository, for example
  `<HOME>/Library/Logs/mmo`. `collect` refuses to run with exit code `2` if `--log-dir` resolves
  inside the repository directory.
- **Retention:** `--keep-days` defaults to `14`. After each write, older `mmo-YYYYMMDD.jsonl`
  files in `--log-dir` are deleted so at most `keep-days` daily files remain; other files in the
  directory are untouched.
- **Privacy:** home paths are replaced with `<HOME>` and the username with `[REDACTED]`, and
  command arguments and environment variables are never collected. However, logs still contain
  process identifiers/names, service counts, and resource figures from your machine — **keep
  them local and do not publish or commit them.**

### Optional manual scheduling (`launchd` or `cron`)

`mmo` never installs background jobs. If you want continuous collection, you can schedule it
manually yourself.

**Python 3.11 or newer is required.** The system Python 3.9 that ships with macOS
(`/usr/bin/python3`) will not work. Use a newer interpreter by its absolute path, for example
`/opt/homebrew/bin/python3.12` (Homebrew on Apple Silicon); `launchd` and `cron` do not expand
`~` or search your shell `PATH`, so give the full path.

- **Option A — `launchd` LaunchAgent (recommended on macOS):** create
  `<HOME>/Library/LaunchAgents/local.mmo.collect.plist` with `ProgramArguments` running
  `/opt/homebrew/bin/python3.12 -m mmo collect --log-dir <HOME>/Library/Logs/mmo --interval 60 --keep-days 14`,
  `EnvironmentVariables` setting `PYTHONPATH` to `<HOME>/PROJECTS/macos-memory-optimizer/src`,
  `RunAtLoad=true`, and `KeepAlive=true`, then load it manually with
  `launchctl bootstrap gui/$(id -u) <HOME>/Library/LaunchAgents/local.mmo.collect.plist`.
- **Option B — `cron` (periodic finite runs):** run `crontab -e` and add an entry that runs a
  1-hour foreground batch every hour, for example:
  `0 * * * * PYTHONPATH=<HOME>/PROJECTS/macos-memory-optimizer/src /opt/homebrew/bin/python3.12 -m mmo collect --log-dir <HOME>/Library/Logs/mmo --interval 60 --duration 3540 --keep-days 14`

## Safety model

- **Reads go through a closed allowlist.** All external programs that read go through
  `mmo.runner.check_argv` (`sysctl <names>`, `vm_stat`, `sw_vers`, `footprint --sysFootprint`,
  `launchctl print|print-disabled`, `ps` with fixed columns, `codesign -dvvv`). No shell, no `sudo`,
  no process arguments. The GPU limit is one read-only Metal property; no limit is ever changed.
- **One kind of change.** A separate allowlist, `mmo.runner.check_change_argv`, accepts only
  `launchctl disable` and `launchctl enable` for one job in your own `gui/<uid>` domain. Only
  `plan --apply` and `rollback --apply` use it. It refuses `com.apple.*` labels and runs as root.
- **No silent changes.** A change needs a preview, `--yes`, the token of that preview and a journal
  for every single run. Without them the command is refused with exit code `4`. `--sudo-read` is
  always refused. The binding rules are in
  [`docs/spec/Safety-Policy.md`](docs/spec/Safety-Policy.md).
- **Protected scope.** The `system` domain never enters a plan. `PROTECTED`, `CRITICAL`,
  `UNKNOWN`, `IDENTITY_MISMATCH` and `NEEDS_VERIFICATION` services are excluded. Original
  overrides are never rewritten.
- **Privacy.** Home directories are replaced by `<HOME>` and the user name by `[REDACTED]` in
  all output. Only `collect` (history) and `--apply` (journal) write files, where you name them.

## Known limitations

- **The engine overhead is measured for one model only.** For `qwen3.5:4b` (batch 1, one machine) the
  process peaks at up to 2176 MiB above weights and KV cache with a context of 4096
  ([calibration](docs/research/llm-runs/2026-12-26-calibration.md)) and at up to 3446 MiB with 8192
  ([long context](docs/research/llm-runs/2026-12-28-4b-long-context.md)); the larger value counts for
  both. `qwen3.5:9b` was started three times and stopped each time at memory pressure WARN, so there
  is only a lower bound of its peak, 11.06 GiB. For every model without a completed run the overhead
  (Metal and graph buffers) is `UNKNOWN` and is not part of the total, so real use is higher than the
  estimate. The effect of the counted overhead on new admissions was not measured either. The current
  state of all runs is in [OPEN-TASKS](docs/research/llm-runs/OPEN-TASKS.md). The state of recurrent layers is not counted
  for any model. Estimates from `--params` or a `config.json` are approximate. The 85% reserve is
  an assumption.
- **F-01: the M1 tolerance is known only for three builds.** M1 is the name of this tolerance, not
  a chip: it was measured on one Mac14,9 (Apple M2 Pro). By owner decision the layer-1 residual
  must lie in the range 100-700 pages on builds 25G342, 25G429 and 25G450. One or two
  points of a 61-point window outside the range give a warning (exit code 0); three or more make
  the window invalid (exit code 3).
  A window is rejected at once if a layer-1 component is missing, page sizes conflict, usable
  memory or the page size is not positive, the build is not in the list, or the residual exceeds
  1% of usable memory. Any other build stays `NEEDS_VERIFICATION` until `calibrate-os` finds three
  clean windows in a row and the configuration allows the build. That procedure was not tried on a
  real new build yet. The saved series have no `boot_time`, so
  replaying them still gives no `ALLOW`. The M2 policy (an admission
  rule, not a chip) is calibrated with `qwen3.5:4b` only: 12 pairs on one machine, a small sample.
  It is not confirmed for `qwen3.5:9b` or any other model.
- **`plan --apply` was never run on a live system.** Its tests replace `launchctl` with a fake. It
  covers only the background launch in `gui/<uid>`, and a disabled job that is already running stays
  until you log out or quit it.
- Labels of remote-access programs except RealVNC come from public sources and were not checked on a
  real installation. They are excluded from every plan as `NEEDS_VERIFICATION`.
- GGUF: hybrid, recurrent, MLA and encoder-decoder models give `UNKNOWN`; the parser was tested on
  synthetic headers only.
- The Swift app is not signed with a Developer ID and not notarised.
- There is no `sudo` read: `--sudo-read` is refused with exit code 4, so footprints of other
  users' processes and the Background Task Management (BTM) database stay `UNKNOWN`.
- Inventory of LoginItems, SMAppService, PlugInKit and XPC is not implemented;
  `graph_complete=false`.
- Signatures of definitions under SSV, Cryptex and `/Library/Apple` are not read;
  `apple_platform_binary` is assumed from the path.

## Measurements are from one machine

All numbers in `docs/research` come from **one Apple Silicon Mac (16 GiB) on a single macOS
build, in a few short sessions**. They document the method and the behaviour of that machine.
They are **not general claims** about macOS, about other hardware, or about the effect of
disabling any service.

## Research data and privacy

The raw dumps under `docs/research/*/raw` and the fixtures in `tests/fixtures/research` were
sanitised before publication: home directories are `<HOME>`, the user name `<USER>`, the host
name `<HOST>` and device-specific UUIDs `<UUID>`; process arguments were never collected. The
scan that was run, with counts per category, is in
[`docs/research/PUBLICATION-SCAN.md`](docs/research/PUBLICATION-SCAN.md). No raw file had to be
removed. Most research notes and the specifications are written in Russian.

## Tests

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -t tests
uvx ruff check src tests                  # lint (optional, needs uv)
cd swift/MMOApp && swift build && swift run MMOCoreTests   # Swift app and its tests
python3 tests/fixtures/make_fixtures.py   # rebuild the anonymised fixtures from docs/research
```

The Python tests run against fixtures and fakes and do not touch the live system. GitHub Actions
([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs the Python tests, the linter and the
Swift build with its tests.

## Repository layout

```text
src/mmo/                 package (standard library only)
  cli.py                 command-line interface and exit codes
  collect.py runner.py   live collection and the two command allowlists
  history.py             JSONL history, daily log rotation, journal of changes
  parsers.py             parsers for sysctl, vm_stat, launchctl, footprint output
  metrics.py series.py   memory accounting (layers 0-5), window statistics
  admission.py           LOCAL_AI admission decision (M2)
  config.py              admission thresholds from TOML
  os_build.py            is a macOS build trusted, clean windows from the history
  llm_estimate.py        weights, KV cache, GPU limit, fit status, measured runs
  overhead.py            the one rule for the engine overhead
  gguf.py                attention keys from the header of a GGUF file
  packed.py              parameter count of packed 3-8 bit weights
  model_sources.py       local Ollama manifest and config.json as size sources
  llm_fit.py recommend.py   `estimate` report and its recommendations
  matrix.py              `matrix`: weight width x context table
  verdict.py             `admit`: size and window joined, false ALLOW check
  advice.py              what to free after DEFER or DENY
  services.py plan.py    launchd inventory, the plan (S1) and its token
  executor.py            confirmed changes: journal, check, rollback
  envelope.py            JSON v1 envelope
  redact.py              output redaction
  consumer.py            reference check for admission consumers
tests/                   unit tests, helpers, anonymised fixtures
swift/                   native menu bar app (in progress)
docs/spec/               contracts: CLI, memory metrics, service management, safety, testing
docs/research/           research notes, reviews, measurement reports, raw data
docs/IMPLEMENTATION-NOTES.md   deferred work and implementation assumptions
CONTRIBUTING.md  SECURITY.md  CHANGELOG.md  LICENSE
```

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Report vulnerabilities
privately through GitHub private vulnerability reporting.

## License

MIT. See [LICENSE](LICENSE).

---

## Краткое резюме (по-русски)

**Что это.** `mmo` наблюдает давление памяти macOS, оценивает, поместится ли локальная LLM,
инвентаризирует службы launchd и оценивает окно допуска `LOCAL_AI` (можно ли сейчас загружать
тяжёлую локальную модель). Без вашего подтверждения ничего в системе не меняет. Подход: сначала
измерения и доказательства, а не «оптимизация» отключением служб.

**Статус.** Версия 0.2.0, не выпущена; последний выпуск - 0.1.0, только для чтения. Применение плана
проверено на подменных командах и ни разу не запускалось на живой системе. `--sudo-read` всегда
отклоняется.

**Запуск.** Python 3.11+, только стандартная библиотека:
`PYTHONPATH=src python3 -m mmo <команда> [--json]`. Команды: `profile`, `memory`, `processes`,
`services`, `explain`, `measure` (блокирует ~600 с), `admission`, `plan`, `rollback`, `collect`,
`calibrate-os`, `estimate`, `admit`, `matrix`. Коды выхода: 0 ok, 2 invalid_request, 3 partial, 4 refused, 5 error.

**Оценка LLM.** `mmo estimate <модель>` складывает веса и KV-кэш и сравнивает сумму с лимитом GPU
из Metal и доступной памятью: влезает, на грани, не влезает или `UNKNOWN`. Если модель не
помещается, выводятся четыре рекомендации с расчётной экономией. `mmo admit <модель>` добавляет
окно M2 (~600 с) и отвечает «можно», «нельзя» или «неизвестно» с причиной; модель он не запускает.
Накладные расходы движка измерены только для `qwen3.5:4b` (batch 1: до 2176 MiB при контексте 4096
и до 3446 MiB при 8192, в расчёт идёт большее). `qwen3.5:9b` запускалась трижды и прервана по WARN;
для неё и остальных моделей они неизвестны, поэтому реальный расход выше оценки. «Можно» возможно
только для тех же весов и той же версии Ollama, на которых сделан замер. Правило допуска на
независимых запусках не проверялось: поле `calibration` в ответе `admit` говорит об этом прямо.
Значение из конфигурации заменяет замер, только если оно больше. `mmo matrix <модель>` показывает
размеры по разрядности весов и контексту.

**Что освободить.** Если ответ DEFER или DENY, `admit` называет недостающий объём в GiB и крупнейшие
программы по footprint. Закрываете их вы: `mmo` ничего не закрывает.

**Применение плана.** `mmo plan` показывает список и выдаёт токен на 10 минут. `mmo plan --apply
--yes --token ТОКЕН --journal ФАЙЛ` отключает автозапуск служб из этого списка в `gui/<uid>`;
запущенные процессы не останавливаются. Обратно - `mmo rollback --journal ФАЙЛ`, с таким же
подтверждением. Экономия памяти не обещана: её никто не измерил.

**Безопасность.** Закрытый allowlist команд чтения и отдельный - для `launchctl disable|enable` одной
службы, без shell и sudo, без аргументов процессов; удалённый доступ защищён; домен `system` никогда не попадает в план; домашний каталог в выводе заменяется на
`<HOME>`, имя пользователя - на `[REDACTED]`; тихих изменений нет.

**Ограничения.** F-01: по решению владельца остаток слоя 1 должен лежать в диапазоне 100–700
страниц; диапазон задан только для сборок 25G342, 25G429 и 25G450. Одна или две точки из 61 вне
диапазона дают предупреждение (код 0), три и более - брак окна (код 3). Остальные сборки остаются
`NEEDS_VERIFICATION`, пока `mmo calibrate-os` не найдёт три чистых окна подряд, а сборка не
разрешена в конфигурации. Политика M2 откалибрована только на `qwen3.5:4b` (12 пар, одна машина),
для других моделей не подтверждена. Не реализованы чтение с `sudo` и инвентаризация LoginItems /
SMAppService / PlugInKit / XPC. Приложение Swift не подписано Developer ID и не нотаризовано:
сертификата Apple Developer у проекта нет.

**Данные.** Все измерения сняты на одной машине и не являются общими утверждениями. Сырые дампы
обезличены (`<HOME>`, `<USER>`, `<HOST>`, `<UUID>`), отчёт проверки -
`docs/research/PUBLICATION-SCAN.md`. Спецификации и большинство исследовательских заметок -
на русском языке. Лицензия MIT.

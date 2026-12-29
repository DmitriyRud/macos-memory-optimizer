# mmo Native macOS App (Swift)

Thin native macOS menu bar and diagnostics wrapper over the Python `mmo` core (`src/mmo`).

## macOS App

Build and package the native `.app` bundle (recommended so macOS Dock, App Switcher, and menu bar use `AppIcon.icns` and the display name `macOS Memory Optimizer`):

```sh
./swift/scripts/make-app.sh
open "swift/build/macOS Memory Optimizer.app"
```

Pass `--release` to `./swift/scripts/make-app.sh --release` for an optimized build.

The script copies the Python package `mmo` into `Contents/Resources/mmo-cli`, so the app brings its own CLI. Python 3.11+ is still needed on the Mac. The bundle is **not signed with a Developer ID and not notarised**: the project has no Apple Developer certificate. Gatekeeper blocks a downloaded copy, so build it yourself.

For quick development or preview screenshots without packaging, name the checkout explicitly:

```sh
cd swift/MMOApp
swift build
MMO_REPO="$(cd ../.. && pwd)" swift run MMOApp
MMO_REPO="$(cd ../.. && pwd)" swift run MMOApp --preview popover-dark
```

Settings provides the path to the `mmo` CLI and a text-size scale from XS through XL; Popover, History, Plan, and Settings resize to fit their content and only enable scrolling when content exceeds the current screen's `visibleFrame`.

The app uses the Pressure gauge logo (logo A) for its Dock icon. `swift/scripts/make-app.sh` embeds `Sources/MMOApp/Resources/AppIcon.icns` and `Contents/Info.plist` (`CFBundleName` / `CFBundleDisplayName` = `macOS Memory Optimizer`, `CFBundleIconFile` = `AppIcon`, `LSUIElement` = `true`), and `MMOAppDelegate` also reapplies `NSApp.applicationIconImage` after switching activation policy to `.regular`. To replace the icon, resize the new 1024×1024 PNG into the standard files in `Resources/AppIcon.iconset`, regenerate `AppIcon.icns` with `iconutil -c icns`, and replace `Resources/AppIcon-1024.png`.

- **Architecture:** SwiftUI + AppKit (`NSStatusItem` + `NSPopover` + `NSMenu` via `StatusItemController`, replacing `MenuBarExtra`), Swift Charts, SwiftPM (`swift/MMOApp`). Implemented targets: `MMOCore` (`CLIBridge`, `CLICommand`, `JSONLTail`, JSON v1 models), `MMOApp` (Menu Bar popover, History window, Decisions M2 & Plan S1 window, Settings, About), and `MMOCoreTests`. Locked controls: `Apply…` opens only while the last `plan` preview carries a confirmation token the CLI still accepts (`apply_available=true`, exit 0, younger than `valid_s`). The full 10-minute `Run M2 (10 min)` window only reads, so it does not depend on the plan; it is locked only while another window or a plan change is running (`FullWindowGate`). `Apply…` in turn waits for a running window.
- **Data access:** Direct `Process` invocation of `mmo <subcommand> --json` or `python3 -m mmo <subcommand> --json` (no shell, strict enum allowlist, 20 s timeout; 720 s for the full M2 window, 180 s for apply) and passive read-only tailing of daily `mmo-YYYYMMDD.jsonl` files produced by `mmo collect`. An answer is used only when the exit code of the process equals `exit_code` of its JSON; otherwise `CLIBridge` throws `exitCodeMismatch`. A process ended by a signal gets the code 128 + signal, so that a signal never looks like a code of the CLI.
- **Where the CLI is:** `CLILocator` looks at three named places and never searches the disk: `MMO_REPO` (only when set, for development), the path from Settings (the `mmo` program or a folder with `src/mmo`), the copy in the bundle. A given path that does not work is an error, not a reason to use another copy.
- **Safety:** The only change the app can request is `mmo plan --apply`: it turns off the background launch of the listed jobs. `Apply…` takes a fresh preview with the current `--keep` labels, shows the whole list in a dialog, and after "Turn off" sends the token of exactly that preview. The CLI then checks everything again. The journal is `~/Library/Logs/mmo/changes.jsonl`; undo with `mmo rollback --journal …` in the command line. Everything else is read-only (never runs `sudo`, never writes inside the CLI folder, passes only labels returned by the CLI, never sums RSS, never converts `memorystatus_level` to GB, and shows `UNKNOWN`, never `0`, for unreadable foreign processes). **Local file writes to be aware of:** (1) `CLIBridge.fetchAdmissionPreview(...)` and `runFullWindow(...)` write a temporary `measure.json` / `measure-full.json` (`0600`) inside an app-owned scratch directory in `FileManager.default.temporaryDirectory` (`0700`) to feed `admission --input`; (2) `CLIBridge.runCollectProbe(logDir:count:intervalSeconds:keepDays:)` (public in `MMOCore`, not called by the `MMOApp` UI) can invoke `mmo collect`, which creates/appends daily `mmo-YYYYMMDD.jsonl` log files in `--log-dir` (strictly outside the repository) and rotates (deletes) older `mmo-YYYYMMDD.jsonl` files in that directory beyond `keepDays` (default `1` in `runCollectProbe`).

## Build & Run

```sh
cd swift/MMOApp
swift build
swift run MMOCoreTests
swift run MMOApp
```

Note: `swift test` finds no tests here. `MMOCoreTests` is a zero-dependency executable test runner so unit tests execute cleanly on macOS Command Line Tools without requiring full Xcode.app (`XCTest.framework`).

Environment variables (optional):
- `MMO_REPO`: path to the `macos-memory-optimizer` repository root, for development. It has priority over Settings and the bundled CLI; without it no checkout is searched for.
- `MMO_PYTHON`: path to Python 3.11+ interpreter (defaults to searching `/opt/homebrew/bin/python3`, `/usr/local/bin/python3`, or `python3` in PATH).
- `MMO_LOG_DIR`: directory containing `mmo-YYYYMMDD.jsonl` files (defaults to `~/Library/Logs/mmo`).

---

## JSON v1 Data Contract

Every CLI invocation runs with `--json` and returns exactly one JSON v1 envelope on `stdout`. Diagnostics go to `stderr`.

### Envelope (`schema_version = 1`)

| Field | Type | UI Usage |
|---|---|---|
| `schema_version` | `Int` (`1`) | Verified before accepting any payload; required for `admission_permits()`. |
| `command` | `String?` | Identifies the subcommand that produced the envelope. |
| `status` | `String` | `"ok"`, `"invalid_request"`, `"partial"`, `"refused"`, `"error"`. |
| `exit_code` | `Int` | `0` ok, `2` invalid_request, `3` partial, `4` refused, `5` error. Displayed in badges (e.g., `exit 3`). |
| `collected_at` | `String?` | UTC RFC 3339 timestamp with ms precision. Used for snapshot time and diagnostic window range. |
| `build` | `String?` | macOS build string (e.g. `25G342`). Shown in popover header, History sidebar, and Plan diagnostics. |
| `samples` | `Int` | Sample count (e.g., `2` for short admission window, `1` for snapshot). |
| `window_s` | `Double` | Window duration in seconds (used in Plan diagnostic window range and Collector sidebar). |
| `data` | `Object?` | Subcommand-specific payload (null on fatal/refused errors). |
| `warnings` | `[Issue]` | Array of `{ code, field, message }`. |
| `errors` | `[Issue]` | Array of `{ code, field, message }`. |

### Metric Object

Metrics inside `data` follow the 6-key JSON v1 metric contract:

```json
{
  "value": 80,
  "unit": "percent",
  "kind": "gauge",
  "source": "sysctl kern.memorystatus_level",
  "provenance": "MEASURED",
  "reason": null
}
```

- `provenance`: `"MEASURED"`, `"COMPUTED"`, `"APPROXIMATE"`, `"ASSUMED"`, or `"UNKNOWN"`.
- **UNKNOWN rule:** When `provenance == "UNKNOWN"`, `value` is `null` and `reason` is non-empty. The UI must render `UNKNOWN` (never `0`).

---

## Allowed Subcommands & UI Field Mapping

Only the following 11 subcommands are in the Swift allowlist. Each subcommand is represented by a closed Swift enum (`CLICommand`); privileged flags, `rollback` and any change other than `plan --apply` with a token are unrepresentable by construction. The invocations below list the arguments after the program; with the Python package they are preceded by `-m mmo`. `collect` writes and rotates daily JSONL log files in the caller-supplied `--log-dir` outside the repository.

### 1. `profile --json`
- **Invocation:** `["profile", "--json"]`
- **Expected exit codes:** `0` (ok), `3` (partial)
- **Fields consumed by UI:**
  - `data.os_version` (`String?`): OS version metadata.
  - `data.build` (`String?`): Build label in popover header (`16 GiB · 25G342 · read-only`) and History sidebar.
  - `data.build_verified` (`Bool`): Verified / unverified indicator in header and History sidebar.
  - `data.page_size` (`Metric<Int>`): Page size in bytes.
  - `data.usable_memory` (`Metric<Int>`): Usable physical RAM in bytes.
  - `data.boot_time` (`Int?`): Current boot epoch seconds (for filtering history to the same boot).
  - `data.boot_carveout` (`Metric<Int>`): Boot carveout bytes.
  - `data.capabilities.btm` (`Bool`): Shown as `BTM=UNKNOWN` when `false` in History sidebar and Plan banner.
  - `data.capabilities.sudo_read` (`Bool`): Confirms read-only non-privileged mode.
  - `data.self_pid` (`Int`): CLI helper PID.

### 2. `memory --json`
- **Invocation:** `["memory", "--json"]`
- **Expected exit codes:** `0` (ok), `3` (partial), `5` (error)
- **Fields consumed by UI:**
  - `data.timestamp` (`String`): Snapshot RFC 3339 timestamp (popover tab bar, Layers 0–5 header, session history points).
  - `data.boot_time` (`Int?`): Same-boot filtering for history points.
  - `data.inconsistent_snapshot` (`Bool`): F-01 consistency badge (`inconsistent` / `consistent`) and Layers 0–5 footer.
  - `data.sys_footprint` (`Metric<Int>`): Popover `sys_footprint + compression` tile, History KPI strip, Process table footer.
  - `data.levels["0"]` (Layer 0 — Physical):
    - `memsize` (`Metric<Int>`): Popover header total GiB and Layers 0–5 table (`hw.memsize`).
    - `memsize_usable` (`Metric<Int>`): Layer 1 header (`15.20 GiB usable`) and Layers 0–5 table.
    - `page_size` (`Metric<Int>`): Layer 1 header (`16 KiB/page`) and page-to-GiB conversion.
    - `usable_pages` (`Metric<Int>`): Stacked Layer 1 chart normalization and Layers 0–5 table.
    - `reserved` (`Metric<Int>`): Layers 0–5 table.
    - `boot_carveout` (`Metric<Int>`): Physical carveout.
  - `data.levels["1"]` (Layer 1 — Resident `S`):
    - `wired`, `compressor_occupied`, `active`, `inactive`, `throttled`, `speculative`, `free` (`Metric<Int>` pages): Popover segmented resident bar & legend, History Track 3 stacked chart, Layers 0–5 table.
    - `sum` (`Metric<Int>` pages): Resident bar total and Layers 0–5 table (`S = ... pages`).
    - `residual` (`Metric<Int>` pages): F-01 residual callout, History sidebar track pill, Layers 0–5 table & footer.
    - `tolerance` (`Metric<Int>` pages): Upper bound of the M1 range as one number (`700`), kept for JSON v1 compatibility.
    - `tolerance_min`, `tolerance_max` (`Metric<Int>?` pages): F-01 range (`100–700 pages`, inclusive) used for the within/outside check. Optional: older JSON has no such fields, then the UI falls back to `|residual| <= tolerance`. `null` value for a build without a range.
    - `reconciliation` (`Metric<String>`): `"VALID"`, `"OUT_OF_RANGE"` (outside the range but within 1% of usable memory; a warning), `"INCONSISTENT"`, or `UNKNOWN`.
    - `immediately_free` (`Metric<Int>` bytes): Popover `Immediately free` tile and History KPI (`free + speculative`, without `inactive`).
  - `data.levels["2"]` (Layer 2 — Properties outside `S`):
    - `file_backed`, `anonymous` (`Metric<Int>` pages): Layers 0–5 table.
    - `purgeable_upper_bound` (`Metric<Int>` bytes): Layers 0–5 table.
    - `compression_ratio` (`Metric<Double>`): Popover `sys_footprint + compression` subtitle, History KPI, Layers 0–5 table.
  - `data.levels["3"]` (Layer 3 — Pressure):
    - `pressure_level` (`Metric<Int>`): `1` (NORMAL), `2` (WARN), `4` (CRITICAL). Menu bar dot, Popover status box, History Track 1 & KPI.
    - `pressure_state` (`Metric<String>`): `"NORMAL"`, `"WARN"`, `"CRITICAL"`. Menu bar title, Popover status box, History sidebar.
    - `memorystatus_level` (`Metric<Int>`): Displayed strictly in `%` (never converted to GB). Menu bar percentage, Popover tile, Sparkline, History Track 1.
  - `data.levels["4"]` (Layer 4 — Trend / Dynamics):
    - `swap_used` (`Metric<Int>` bytes): Popover Swap tile, Sparkline, History Track 2 & KPI, Layers 0–5 table.
    - `pageouts`, `swapouts` (`Metric<Int>` counter pages): Popover Swap subtitle, History Track 2 rate bars (delta/s), Layers 0–5 table.
    - `diagnostics.compressions` (`Metric<Int>` counter): Layers 0–5 table.
  - `data.levels["5"]` (Layer 5 — UI Estimates):
    - `omitted` (`Bool`), `reason` (`String`): Observation limits and Layers 0–5 row (`OMITTED`).

### 3. `processes --json`
- **Invocation:** `["processes", "--json"]`
- **Expected exit codes:** `0` (ok), `5` (error)
- **Fields consumed by UI:**
  - `data.items[]`:
    - `pid` (`Int`): Process ID; cross-referenced with `services` running PIDs to show launchd label when owned, otherwise `name not collected`.
    - `start` (`String`): RFC 3339 process start time.
    - `footprint` (`Metric<Int>` bytes): Primary sort key and display value (`ri_phys_footprint`). When `provenance == "UNKNOWN"`, rendered as `UNKNOWN` (never `0`).
    - `rss` (`Metric<Int>` bytes): Secondary column in History process table and tie-breaker/ordering for UNKNOWN-footprint rows. **Never summed.**
    - `self` (`Bool`): Identifies the `mmo processes` observer process.
  - `data.coverage`:
    - `processes` (`Int`), `footprint_available` (`Int`), `percent` (`Metric<Double>`): Coverage badge (`coverage 55.3% (372/673)`) in Popover, History table, and Plan diagnostics.
  - `data.self_pid` (`Int`), `data.observer_footprint` (`Metric<Int>`).

### 4. `services --json`
- **Invocation:** `["services", "--json"]`
- **Expected exit codes:** `0` (ok), `3` (partial)
- **Fields consumed by UI:**
  - `data.items[]`:
    - `domain` (`String`), `label` (`String`): Job key and sole allowlisted source of `(domain, label)` pairs for `explain`.
    - `protection.class` (`String`), `protection.reasons` (`[String]`): Domain summary counts, Popover Services sample (one per class), badges.
    - `definition.status` (`String`), `definition.source_class` (`String?`): Subtitle in Popover Services sample.
    - `override` (`String`), `loaded` (`Bool?`), `running.state` (`String`), `running.pid` (`Int?`): PID-to-label lookup for Top Processes and service row metadata.
  - `data.graph_complete` (`Bool`): Always `false`; shown in Services pill (`partial graph`) and limits.
  - `data.protection_counts` (`[String: Int]`): Protection distribution.
  - `data.limitations` (`[String]`): Shown in Popover Services tab.

### 5. `plan --dry-run [--keep LABEL]... --json` and `plan --apply`
- **Invocation:** `["plan", "--dry-run", "--json"]`
- **Expected exit codes:** `0` (ok), `3` (partial)
- **Fields consumed by UI:**
  - `data.dry_run` (`Bool`), `data.apply_available` (`Bool`), `data.apply_status` (`String`): Plan diagnostics and the Apply bar.
  - `data.confirmation` (`token`, `valid_s`, or null): Unlocks `Apply…`.
  - `data.domain` (`String`): User session domain (`gui/<uid>`); `system` is never planned.
  - `data.graph_complete` (`Bool`): Popover plan strip and Plan limits banner.
  - `data.items[]`:
    - `domain`, `label`, `action`
    - `initial_state` (`override`, `effective_policy`, `loaded`, `running`, `plist_path`)
    - `change.override` (`from`, `to`), `change.running_process`
    - `risk` (`String`), `recovery` (`method`, `exact_rollback`), `state_fingerprint` (`String`)
    - UI `--keep` switches update the shown command, the status pills (`DISABLE` / `USER_KEEP`) and the preview that `Apply…` takes. Only labels returned by the CLI are sent, after a format check.
  - `data.excluded[]` (`domain`, `label`, `reason`): Exclusion breakdown summary and exclusion example chips in `mmo explain` inspector.
  - `data.limitations` (`[String]`).

- **Apply:** `["plan", "--apply", "--yes", "--token", token, "--journal", path, "--keep", label..., "--json"]`. Fields: `data.items[].state` (`changed`, `failed`, `not_attempted`), `data.changed`, `data.verification` (`verified`, `problems`), `data.journal`. Exit codes: `0` all changed and verified, `3` partly, `4` refused, `5` nothing changed.

### 6. `explain <domain> <label> --json`
- **Invocation:** `["explain", domain, label, "--json"]`
- **Security rule:** `domain` and `label` are taken **exclusively** from previously parsed CLI `services`/`plan` output and validated against `^(system|gui/\d{1,10})$` and `^[A-Za-z0-9][A-Za-z0-9._@\-]{0,254}$` (no leading `-`). No free-text user input ever enters `argv`.
- **Expected exit codes:** `0` (ok), `3` (partial), `2` (invalid_request)
- **Fields consumed by UI:**
  - `data.service`:
    - `domain`, `label`, `apple_platform_binary_basis`, `override`, `effective_policy`, `loaded`, `triggers`, `restart`
    - `identity`: `plist_path`, `executable_path`, `team_id`, `apple_platform_binary`
    - `definition`: `status`, `source_class`, `run_at_load`, `keep_alive`
    - `running`: `state`, `pid`, `start`, `note`
    - `protection`: `class`, `reasons`
    - `footprint` (`Metric<Int>`): Rendered as bytes or `UNKNOWN (<reason>)`.
  - `data.graph_complete` (`Bool`), `data.limitations` (`[String]`), `data.evidence` (`[String]`).

### 7. `measure --samples 2 --interval 10 --json` (short preview window)
- **Invocation:** `["measure", "--samples", "2", "--interval", "10", "--json"]` (default preview in `CLIBridge.fetchAdmissionPreview` / `AppState`; bounds enforced as `samples` 1..6, `interval` 1..10, `(samples - 1) * interval <= 12` s to fit inside the 20 s timeout). The full window is `["measure", "--samples", "61", "--interval", "10", "--json"]`, started only by `Run M2 (10 min)`.
- **Expected exit codes:** `3` (partial — incomplete window by design for short probe), `0` (ok for complete valid 61-sample window)
- **Fields consumed by UI:**
  - `data.series[]`, `data.summary`, `data.sys_footprint[]`, `data.window_problems[]`
  - Written to an app-owned temporary file outside the repo (mode `0600`) to feed `admission --input`.

### 8. `admission --input <temp_measure_json> --json`
- **Invocation:** `["admission", "--input", tempPath, "--json"]`
- **Expected exit codes:** `0` (ok — complete valid window and non-UNKNOWN decision), `3` (partial — incomplete/invalid window or UNKNOWN)
- **Fields consumed by UI:**
  - `data.decision` (`String`): `"ALLOW"`, `"DEFER"`, `"DENY"`, `"UNKNOWN"`.
  - `data.reason` (`String`): `"STABLE"`, `"GROWTH"`, `"WARN"`, `"CRITICAL"`, `"INVALID_WINDOW"`.
  - `data.window_valid` (`Bool`).
  - `data.problems[]` (`code`, `detail`): Displayed in Popover M2 card, History KPI, Plan limits banner (`F-01`), and M2 cascade step 3.
  - `data.pressure_levels` (`[Int?]`): Per-step counts in M2 cascade and diagnostic findings.
  - `data.trends` (`[String: [Double?]]`): Growth check in Plan diagnostics.
  - `data.policy`, `data.limitations`, `data.source`.
  - `admission_permits()`: exit code 0 of the process and of the JSON, `schema_version == 1`, `data.decision == "ALLOW"`, `window_valid`, no `problems`, and pressure level 1 in every sample.

### 9. `collect --log-dir <dir> --count 1 --interval 1 --keep-days 1 --json`
- **Invocation (public `MMOCore` API `CLIBridge.runCollectProbe(...)`, not called by the `MMOApp` UI):** `["collect", "--log-dir", dir, "--count", "1", "--interval", "1", "--keep-days", "1", "--json"]` (strictly outside the repository).
- **Side effects (file writes & rotation):** Unlike passive `JSONLTail` reading, `runCollectProbe()` runs `mmo collect`, which **writes** a daily `mmo-YYYYMMDD.jsonl` record into `logDir` and **rotates** (deletes) older `mmo-YYYYMMDD.jsonl` files in `logDir` beyond `keepDays` (default `1` in `runCollectProbe()`). Do not point `runCollectProbe()` with `keepDays: 1` at a directory whose older `mmo-YYYYMMDD.jsonl` logs you want to preserve. The `MMOApp` UI does not invoke `runCollectProbe()` and only tails existing logs passively via `JSONLTail`.
- **Expected exit codes:** `0` (ok), `2` (invalid_request), `5` (error)
- **Fields decoded in `MMOCore` (`CollectData`):**
  - `data.log_dir`, `data.records_written`, `data.files`, `data.interrupted`, `data.keep_days`.

### 10. `admit [MODEL] [--context N] --input <temp_measure_json> --json`
- **Invocation:** `["admit", model, "--context", N, "--input", tempPath, "--json"]` after the full M2 window. The model and the context come from Settings (default `qwen3.5:4b`, 4096). With an empty model only the conditions are judged.
- **Expected exit codes:** `0` (ok), `3` (partial)
- **Fields consumed by UI:** `data.free_memory.summary` and `data.free_memory.consumers[]` (`name`, `pids`, `footprint`, `remote_access`): the card "What to free" in the plan window. The app closes nothing.
- **Also decoded:** `decision`, `reason`, `answer`, `explanation`, `window_valid`, `problems`, `window`, `estimate`, `calibration` (`status`, `reason`; shown next to the data class, optional).
- **`admission_permits()`:** the rule of `mmo.consumer.admission_permits`. Besides the exit codes, `ALLOW` and `можно` it needs a named model, a window that permits, `estimate.weights_confirmed`, weights with the provenance `MEASURED` or `COMPUTED`, `estimate.calibration_identity.confirmed`, and none of the warnings about the weights or the overhead. Answers of older CLI versions have no such fields and stay closed. `Fixtures/admit-allow.json` is a saved answer of the CLI; a Python test keeps it current.
- **Data class (optional in `estimate`, `admit`, `matrix`):** `evidence_class`, `evidence_note`, `risk_peak_lower_bound`, `interrupted_runs` (not in top-level `admit`); shown on the card of the full window (“What to free” or “Model check”). `matrix` is decoded (`MatrixData`) but not called.

### 11. `estimate MODEL [--context N] --json`
- **Invocation (public `MMOCore` API `CLIBridge.fetchEstimate(...)`, not called by the `MMOApp` UI yet):** `["estimate", model, "--json"]`. The model name must match the character set of the CLI (`name:tag`, `user/name:tag`).
- **Expected exit codes:** `0` (ok), `2` (invalid_request), `3` (partial), `5` (error)
- **Fields decoded:** `data.fit`, `required`, `weights`, `kv_cache`, `engine_overhead`, `engine_overhead_calibrated`, `inputs`.

---

## Passive JSONL History Format (`mmo-YYYYMMDD.jsonl`)

`JSONLTail` passively reads daily files matching `^mmo-(\d{8})\.jsonl$` from `~/Library/Logs/mmo` (or `MMO_LOG_DIR`) without launching any write command, watching the directory with `DispatchSourceFileSystemObject` plus a periodic poll timer.

Each line is a JSON object written by `mmo collect`:

| Field | Type | UI Usage |
|---|---|---|
| `schema_version` | `Int` (`1`) | Record validation. |
| `collected_at` | `String` | Local ISO 8601 timestamp with timezone offset (`YYYY-MM-DDTHH:MM:SS.mmm±HH:MM`). |
| `boot_time` | `Int?` | Filters history points to the active boot. |
| `sequence` | `Int` | Record sequence number. |
| `profile` | `Object` | `os_version`, `build`, `build_verified`, `arch`, `model_name`, `cpu_count`. |
| `memory` | `Object` | Same structure as `memory --json` (`timestamp`, `boot_time`, `levels["0".."5"]`, `inconsistent_snapshot`, `sys_footprint`). Feeds Popover 2 h sparkline and History 3-track Swift Charts (`15 min`, `1 h`, `2 h`). |
| `processes` | `Object` | `top[]` (`pid`, `start`, `footprint_bytes`, `footprint_error`, `rss_bytes`, `self`), `limit`, `coverage`. |
| `services_summary` | `Object` | `total`, `by_domain`. |
| `collector_self` | `Object` | `pid`, `rss_bytes`, `footprint_bytes`, `footprint_error`, `cpu_user_s`, `cpu_system_s`. Shown in History Collector sidebar card when JSONL records are present. |
| `warnings` | `[Issue]` | Per-sample warnings. |

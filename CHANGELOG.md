# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

Changes after the tag `v0.2.0`, from an audit of the admission and the rollback.

### Added

- `estimate`, `admit`: `weights_confirmed`, `weights_note` and `calibration_identity` in the estimate;
  warning `weights_not_confirmed`; reason `WEIGHTS_NOT_CONFIRMED`.
- `mmo admit` reports `calibration` (`NOT_VALIDATED` or `NOT_CALIBRATED`, with the reason) in JSON and
  in the text, next to an `ALLOW` as well.
- `rollback` lists the jobs it does not touch under `manual_review`, with the reason and the command to
  run by hand; warning `manual_review_required`.
- Items of `plan` carry `identity_fingerprint`; the journal keeps it apart from the override.
- Window problems `invalid_metric`, `pressure_conflict`, `inconsistent_snapshot` and
  `reconciliation_conflict`.
- A protocol for measuring answer quality and speed (`docs/research/llm-runs/OPEN-TASKS.md`, section 8).
  Nothing was measured yet.

### Changed

- `mmo admit` answers `ALLOW` only for the measured artifact on the measured engine version. It compares
  the digest of the Ollama manifest and the version of the installed application with the calibration
  profile; options such as `--weights-id` cannot replace what is found on the Mac.
- `mmo.consumer.admission_permits` also needs the confirmed weights and identity and pressure level 1 in
  every sample. Answers of older versions stay closed.
- `rollback` undoes only a change with a recorded and verified result, for the same unprotected program.
  Journals without an identity go to `manual_review`.
- Only one `plan --apply` or `rollback` runs at a time for a journal directory; the other one is refused
  with `change_in_progress` (exit code `4`).
- Swift app: "Run M2 (10 min)" no longer depends on the plan of services; "Apply…" still needs a preview
  with a token. The calibration status is shown with the answer.

### Fixed

- `ALLOW` was possible for weights calculated from `--params` or a `config.json`, for a manifest without
  its files, and for another model build under the same name.
- `--kv-bits` below 16 lowered the size below the measured peak and could still end in `ALLOW`.
- A boolean counted as the number 1 in pressure levels and metrics; a snapshot that contradicts itself
  could be part of a valid window.
- `rollback` could turn on a job that `mmo` had not turned off for certain, another program under the
  same label, or a job that is protected now.
- An installed package without the `docs` directory did not show the interrupted runs of `qwen3.5:9b`.
- `check_false_allow` returned `False` for observations with gaps in which a WARN could have passed; it
  returns `None` when the step is longer than 11 s.
- Swift app: an answer whose exit code differs from the code of the process is no longer used, and a
  process ended by a signal is not taken for a code of the CLI.

## [0.2.0] - Unreleased

The first version that can change something: after a preview and a confirmation it turns the
background launch of third-party jobs off, and on again. The apply path was tested with fakes only.

### Added

- Explicit data-evidence classification (`evidence_class`: `advisory`, `interrupted`, `measured`) with
  `evidence_note` and separate `risk_peak_lower_bound` (for interrupted peaks) across calibration,
  `mmo estimate`, `mmo admit` and `mmo matrix` (JSON v1 additive fields and text output). Only
  `measured` full-profile completed runs can calibrate overhead and support `ALLOW`; `advisory`
  estimates/extrapolations/legacy profiles and `interrupted` runs (including WARN, CRITICAL,
  cancellation, pressure stop and swap/Swapouts growth) never produce `ALLOW`.
- The menu bar app decodes the data class fields of `estimate`, `admit` and `matrix` JSON and shows the
  data class and the peak lower bound of `admit` on the “What to free” card.
- `mmo admit` says what to free after `DEFER` or `DENY`: the missing volume in GiB and the largest
  programs by footprint (`data.free_memory`). Nothing is closed automatically.
- `mmo plan --apply --yes --token T --journal FILE` turns off the background launch of the jobs in the
  confirmed preview, in `gui/<uid>` only. The token is valid for 10 minutes and for one run; the
  inventory and the protections are checked again before the change, and the state after it.
- `mmo rollback --journal FILE`: turns the same jobs on again, with its own preview and token.
- `mmo calibrate-os --log-dir DIR` counts clean windows of a macOS build in the collected history. With
  three in a row the build can be allowed by `allowed_os_builds` and `os_calibration` in the
  configuration. New field `os_build` in `measure`, `admission` and `admit`.
- `mmo matrix MODEL`: sizes and fit status by weight width and context.
- KV cache of GGUF models from the first 64 KiB of the weights file; it was `UNKNOWN` before.
- The context defaults to `num_ctx` of the local Ollama model. `inputs.context_source` and the text
  output say whether it was given, read or assumed. Warning `context_above_model_limit`.
- Measured runs carry the context and the batch; `docs/research/llm-runs/protocol.md` has a template.
- Swift app: "Run M2 (10 min)" and "Apply…" are unlocked by a plan preview with a confirmation token;
  a path to the CLI in Settings; the CLI is copied into the app bundle.
- `mmo estimate MODEL`: does a local LLM fit into this Mac. Sums weights, KV cache and measured
  engine overhead, compares them with the GPU limit and the memory available now, and returns
  `FITS`, `TIGHT`, `DOES_NOT_FIT` or `UNKNOWN`. Sources: safetensors headers, the local Ollama
  manifest, `--params` with `--weight-bits`, or a `config.json` given by hand.
- Four recommendations when a model does not fit (lower weight quantisation, shorter context,
  quantised KV cache, layer offload), each with a saving marked as an estimate.
- `mmo admit [MODEL]`: one answer (`можно` / `нельзя` / `неизвестно`) with `ALLOW`, `DEFER`,
  `DENY` or `UNKNOWN` and a reason, joining the model size with the M2 window. A model above the
  permanent limits is refused without collecting a window.
- GPU limit from Metal (`recommendedMaxWorkingSetSize`) without `sudo` when
  `iogpu.wired_limit_mb` is not set.
- Admission thresholds in TOML (`--policy FILE` or `<HOME>/.config/mmo/config.toml`):
  `pageouts_max_growth_pages` (default `0`: any growth is `DEFER`) and `boot_time_tolerance_s`
  (default `5`).
- `mmo admit` adds the measured process overhead of `qwen3.5:4b` to its size
  (`qwen3_5_4b_overhead_mib`, default `2176`). `mmo estimate` counts the same value and accepts
  `--policy FILE`.
- `mmo.verdict.check_false_allow`: the owner's definition of a false `ALLOW` for the M2
  calibration.
- M2 calibration driver samples memory pressure once per second across the `control`, `decision`
  and `observe` windows.
- M2 calibration results for `qwen3.5:4b`: 12 of 12 valid pairs collected on 2026-12-26
  (`docs/research/llm-runs/2026-12-26-calibration.md`); the M2 rule is unchanged (`pageouts`
  growth above 0 pages remains `DEFER`).
- macOS build 25G450 in the verified builds, with the M1 residual range of 100-700 pages.
- Native Swift menu bar app in `swift/MMOApp` (in progress).
- GitHub Actions workflow: Python tests, `ruff check`, Swift build and tests.
- Foreground history collector command `mmo collect` (`src/mmo/cli.py`, `src/mmo/history.py`):
  read-only observation of macOS. Appends redacted
  JSON Lines records (`schema_version`, local ISO 8601 `collected_at` with ms precision and
  timezone offset, `boot_time`, `sequence`, `profile`, `memory`, top-N `processes` with coverage,
  `services_summary`, `collector_self`, `warnings`) to daily `mmo-YYYYMMDD.jsonl` files strictly
  inside a user-supplied `--log-dir` outside the repository.
- `collect` flags `--log-dir` (required, rejected with exit code `2` if inside the repository),
  `--interval` (seconds `> 0`, default `60`), `--count` (`>= 1`), `--duration` (seconds `> 0`),
  `--top` (`>= 0`, default `15`), and `--keep-days` (`>= 1`, default `14`, rotating out the
  oldest daily `mmo-YYYYMMDD.jsonl` files in `--log-dir` on each write). Handles
  `KeyboardInterrupt` by writing one final record (`interrupted=true`, exit code `0`); returns
  exit code `5` (`log_write_failed`) on directory, write or rotation errors.

### Changed

- The engine overhead follows one rule in `estimate`, `admit` and `matrix`: the measurement counts, and
  `qwen3_5_4b_overhead_mib` replaces it only when it is larger; `"measured"` takes the measurement. A
  smaller value is ignored with the warning `engine_overhead_config_ignored`.
- `plan --apply` without a confirmation is refused with `confirmation_required` instead of
  `apply_not_available`; the exit code is still `4`. `apply_status` has new values.
- `mmo plan` also excludes TeamViewer, AnyDesk, Chrome Remote Desktop and Screens
  (`NEEDS_VERIFICATION`).
- `measure` and `collect` count intervals with the monotonic clock.
- The Swift app no longer searches the disk for a source checkout. For development set `MMO_REPO`.
- `mmo admit` answers `ALLOW` only when the engine overhead is measured for the request. Otherwise
  a model that would fit gets `UNKNOWN / ENGINE_OVERHEAD_UNCALIBRATED` and exit code `3`. This
  includes requests beyond the measured context or batch. `mmo.consumer.admission_permits`
  checks it too.
- `mmo plan` never lists RealVNC (`com.realvnc.*`, `CRITICAL`: remote access) or the project's own
  agent `local.mmo.collect` (`OWN_SERVICE`).
- The M1 residual tolerance is a range of 100-700 pages for builds 25G342, 25G429 and 25G450;
  one or two of 61 points outside it are a warning, three or more reject the window.
- A shift of `kern.boottime` by a few seconds is a clock correction and no longer breaks a
  window or rejects `admission --input`.
- `mmo.consumer.admission_permits` also accepts `mmo admit`, only with a model and the answer
  `можно`.

### Fixed

- Engine overhead now uses the largest covering measurement within one profile. Engine version,
  weights ID, prefill block size and MTP mode distinguish profiles. Legacy records (missing or
  `unknown` profile fields) stay separate and never justify `ALLOW` (`DEFER` or `UNKNOWN` with
  «профиль калибровки не полный»). Interrupted runs and WARN or CRITICAL peaks only indicate risk
  and cannot justify ALLOW.
- The packaged overhead snapshot (`src/mmo/overhead.py`) now includes both `qwen3.5:4b` runs
  (4096 and 8192, `batch=1`) with verified full-profile fields matching the JSON reports
  (3446 MiB for both contexts in repository and installed package).
- A wall clock set back during a window gave a negative `window_s` and exit code `5`; `measure` now
  returns the window as invalid with exit code `3`.
- Packed 4-bit and 8-bit weights were counted by U32 elements, so a 3.95 GB model was estimated
  at 0.82 GB. Parameters are now unpacked, and no estimate is lower than the weights on disk.
- A model was reported as fitting while the GPU limit was unknown; the status is now at most
  `TIGHT`.
- A total built on `APPROXIMATE` weights was reported as `COMPUTED`.
- Engine overhead measured on an unnamed model was presented as calibrated for any model.
- The weights of an Ollama vision projector or adapter were left out of the model size.

### Security

- `collect` creates log files with mode `0600` and tightens the current day's existing file.

## [0.1.0] - 2026-12-19

First public release: a **read-only MVP**. Nothing in this version changes the system.

### Added

- Command-line interface `mmo` (`python3 -m mmo`, or the `mmo` script after `pip install -e .`)
  with the commands `profile`, `memory`, `processes`, `services`, `explain`, `measure`,
  `admission` and `plan`; JSON v1 output with `--json`; exit codes `0` ok, `2` invalid_request,
  `3` partial, `4` refused, `5` error.
- Memory accounting in layers 0-5 with reconciliation of the page balance and
  `inconsistent_snapshot` detection; `sys_footprint` reading.
- Series statistics over 61 `vm_stat` samples (median and R-7 quartiles) and the LOCAL_AI
  admission decision (`ALLOW`, `DEFER`, `DENY`, `UNKNOWN`) with freshness checks on
  `collected_at`, `boot_time` and build.
- Read-only launchd service inventory for `gui/<uid>` and `system` with an identity tuple,
  protection classes and `graph_complete=false`.
- Dry-run disable plan under rule S1; `plan --apply` and `--sudo-read` are always refused
  with exit code 4.
- A closed allowlist of read-only external commands; no shell, no `sudo`, no process arguments.
- Output redaction of home directories and user names.
- Specifications in `docs/spec/`, research notes and measurement reports in `docs/research/`,
  and an automated test suite using anonymised fixtures.
- Documentation for contributors and security reporting, and a publication scan report
  (`docs/research/PUBLICATION-SCAN.md`).

### Known limitations

- The M1 residual tolerance (446 pages) is not calibrated against saved series (F-01), so
  `ALLOW` cannot be reached on the saved data.
- No apply path, no `sudo` read, and no inventory of LoginItems, SMAppService, PlugInKit or XPC.
- Measurements come from a single machine and are not general claims.

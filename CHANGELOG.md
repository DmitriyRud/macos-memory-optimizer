# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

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
  (`qwen3_5_4b_overhead_mib`, default `2176`). Other models are decided as before and get the
  warning `engine_overhead_uncalibrated`.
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
  read-only observation of macOS that is the only command writing local files. Appends redacted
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

- The M1 residual tolerance is a range of 100-700 pages for builds 25G342, 25G429 and 25G450;
  one or two of 61 points outside it are a warning, three or more reject the window.
- A shift of `kern.boottime` by a few seconds is a clock correction and no longer breaks a
  window or rejects `admission --input`.
- `mmo.consumer.admission_permits` also accepts `mmo admit`, only with a model and the answer
  `можно`.

### Fixed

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

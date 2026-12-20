# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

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

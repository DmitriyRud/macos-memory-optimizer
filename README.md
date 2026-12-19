# macos-memory-optimizer (`mmo`)

Read-only macOS memory-pressure analysis and dry-run service planning.

`mmo` observes memory pressure, inventories launchd services and evaluates whether the machine
currently has headroom for a large local workload (for example a local LLM, called `LOCAL_AI`
here). **It never changes anything on the system.**

> Status: **0.1.0, read-only MVP.** There is no apply path. Everything that could change the
> system is a preview only. See [Known limitations](#known-limitations).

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
- **Service inventory with identity checks.** A launchd job is identified by the tuple
  `(domain, label, plist path, executable path, team id, apple platform binary)`; protected and
  unverifiable services are never candidates
  ([`docs/spec/Service-Management.md`](docs/spec/Service-Management.md)).
- **Dry-run plan only.** `plan` shows what rule S1 would propose to disable and why. Nothing is
  executed.

## Quick start

Requirements: macOS, Python 3.11 or newer, **standard library only** (no third-party packages).

```sh
git clone https://github.com/DmitriyRud/macos-memory-optimizer.git && cd macos-memory-optimizer

PYTHONPATH=src python3 -m mmo profile
PYTHONPATH=src python3 -m mmo memory --json
PYTHONPATH=src python3 -m mmo services --domain gui/$(id -u)
PYTHONPATH=src python3 -m mmo plan --dry-run
```

Optionally install the console script `mmo` with `pip install -e .` and run `mmo <command>`.

With `--json`, stdout contains exactly one JSON v1 object; hints and diagnostics go to stderr.

## Commands

Contract: [`docs/spec/CLI-Specification.md`](docs/spec/CLI-Specification.md).

| Command | What it does |
|---|---|
| `profile` | Build, page size, usable memory, boot time, availability of data sources. |
| `memory` | One snapshot of layers 0-5, `inconsistent_snapshot`, `sys_footprint`. |
| `processes` | pid, start time, footprint (`proc_pid_rusage`), rss, coverage, own footprint. |
| `services [--domain D]` | launchd inventory for `gui/<uid>` and `system`, identity tuple, protection class, `graph_complete=false`. |
| `explain DOMAIN LABEL` | Layers, evidence and limitations for one `(domain, label)` pair. |
| `measure [--samples N] [--interval S]` | VM series (default 61 x 10 s, **blocks for about 600 s**), median and R-7 quartiles, `sys_footprint` at points 0/20/40/60. |
| `admission [--input FILE] [--max-age S]` | Decision M2: a fresh window (about 600 s) or a fresh `measure` JSON, checked for `collected_at`, `boot_time` and build. |
| `plan [--dry-run] [--keep LABEL]...` | Disable plan under rule S1, **preview only**. |

Exit codes: `0` ok, `2` invalid_request, `3` partial, `4` refused, `5` error.
A consumer must open an admission result only when `schema_version=1`, the exit code is `0` and
`decision=ALLOW` (reference implementation: `mmo.consumer.admission_permits`).

## Safety model

- **Read-only by construction.** All external programs go through `mmo.runner.check_argv`, a
  closed allowlist of read-only commands (`sysctl <names>`, `vm_stat`, `sw_vers`,
  `footprint --sysFootprint`, `launchctl print|print-disabled`, `ps` with fixed columns,
  `codesign -dvvv`). No shell, no `sudo`, no process arguments.
- **Dry-run by default, no apply path.** `plan` is always a preview. `plan --apply` is refused
  with exit code `4` before any data is collected (`mmo.plan.APPLY_SHIPPED = False`).
  `--sudo-read` is refused as well.
- **No silent changes.** A future executor would need an explicit per-run confirmation on top of
  a dry-run; this is a binding rule in [`docs/spec/Safety-Policy.md`](docs/spec/Safety-Policy.md).
- **Protected scope.** The `system` domain never enters a plan. `PROTECTED`, `CRITICAL`,
  `UNKNOWN`, `IDENTITY_MISMATCH` and `NEEDS_VERIFICATION` services are excluded. Original
  overrides are never rewritten.
- **Privacy.** Home directories are replaced by `<HOME>` and the user name by `[REDACTED]` in
  all output. No report files are written.

## Known limitations

- **F-01: the M1 tolerance is not calibrated.** The layer-1 residual tolerance (446 pages) was
  not reconciled with the saved series: the residual is positive in all 196 saved points, so
  `ALLOW` cannot be reached on saved data (a window with at least one point outside the
  tolerance is `UNKNOWN / INVALID_WINDOW`; `measure` returns exit code 3 as well). Calibrating
  M1 and M2 needs new measurements; this is an open owner decision
  ([`docs/research/MVP-REVIEW.md`](docs/research/MVP-REVIEW.md), section 9, Q1). The thresholds
  were not changed.
- There is no apply path: `plan --apply` is always refused with exit code 4.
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
python3 tests/fixtures/make_fixtures.py   # rebuild the anonymised fixtures from docs/research
```

The tests run against fixtures and fakes and do not touch the live system.

## Repository layout

```text
src/mmo/                 package (standard library only)
  cli.py                 command-line interface and exit codes
  collect.py runner.py   live collection through the read-only allowlist
  parsers.py             parsers for sysctl, vm_stat, launchctl, footprint output
  metrics.py series.py   memory accounting (layers 0-5), window statistics
  admission.py           LOCAL_AI admission decision (M2)
  services.py plan.py    launchd inventory and the dry-run plan (S1)
  envelope.py            JSON v1 envelope
  redact.py              output redaction
  consumer.py            reference check for admission consumers
tests/                   unit tests, helpers, anonymised fixtures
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

**Что это.** `mmo` - инструмент **только для чтения**: наблюдает давление памяти macOS,
инвентаризирует службы launchd и оценивает окно допуска `LOCAL_AI` (можно ли сейчас загружать
тяжёлую локальную модель). Ничего не изменяет в системе. Подход: сначала измерения и
доказательства, а не «оптимизация» отключением служб.

**Статус.** Версия 0.1.0, MVP. Пути применения нет: `plan` - только предпросмотр,
`plan --apply` всегда отклоняется с кодом 4, `--sudo-read` тоже отклоняется.

**Запуск.** Python 3.11+, только стандартная библиотека:
`PYTHONPATH=src python3 -m mmo <команда> [--json]`. Команды: `profile`, `memory`, `processes`,
`services`, `explain`, `measure` (блокирует ~600 с), `admission`, `plan`. Коды выхода: 0 ok,
2 invalid_request, 3 partial, 4 refused, 5 error.

**Безопасность.** Закрытый allowlist команд только для чтения, без shell и sudo, без аргументов
процессов; домен `system` никогда не попадает в план; домашний каталог в выводе заменяется на
`<HOME>`, имя пользователя - на `[REDACTED]`; тихих изменений нет.

**Ограничения.** F-01: допуск M1 (446 страниц) не откалиброван, `ALLOW` на сохранённых данных
недостижим; нужны новые измерения и решение владельца. Не реализованы путь применения, чтение с
`sudo` и инвентаризация LoginItems / SMAppService / PlugInKit / XPC.

**Данные.** Все измерения сняты на одной машине и не являются общими утверждениями. Сырые дампы
обезличены (`<HOME>`, `<USER>`, `<HOST>`, `<UUID>`), отчёт проверки -
`docs/research/PUBLICATION-SCAN.md`. Спецификации и большинство исследовательских заметок -
на русском языке. Лицензия MIT.

# Оценка предложенной архитектуры — раздел 6 ТЗ

Дата: 18.12.2026. Основание: [authoritative-sources.md](authoritative-sources.md) (источники и эксперименты E1–E17), [comparison.md](comparison.md), отчёты 4.1–4.4. Архитектура **не принимается автоматически**. Ниже для каждого модуля даны вердикт, проблемы, улучшения и альтернативы. Код не писался.

## 0. Итог

**Вердикт: принять декомпозицию с существенными изменениями.** Разделение на профилирование, анализ памяти, процессов и служб, базу знаний, зависимости, риск и рекомендации концептуально верно. При этом ТЗ упускает или недооценивает шесть вещей:

1. **Граница привилегий определяет, какие метрики вообще доступны.** Без root `proc_pid_rusage` и `proc_pidinfo` для процессов других UID возвращают `EPERM`, а `footprint` по чужим процессам требует root (E4, E6). Около 44% процессов (≈281 из ≈639) принадлежат root и системным учётным записям. Нужен явный модуль «возможности и привилегии».
2. **Memory Analyzer нужна формальная модель категорий**, иначе двойной учёт неизбежен. Модель предложена в § 2 и проверена на этом Mac: 7 категорий разбивают `hw.memsize_usable` с остатком ≈ 6.6 MiB (E2); file-backed + anonymous = active + inactive + speculative ровно (E3).
3. **Перечень источников Service Inventory неполон для Tahoe.** Нет `/System/Library/LaunchAngels`, `/Library/Apple/System/Library/Launch*` (XProtect, MRT) и Cryptex-каталога, где живут агенты Safari (E12). Перепутать домен `gui/<uid>` с `user/<uid>` — реальная ошибка: 427 служб против 69 (E7).
4. **Dependency Analyzer по определению даст неполный граф:** «launchd has no explicit dependency model» ([launchd.plist(5)](/usr/share/man/man5/launchd.plist.5)). Модуль надо сузить.
5. **Не хватает трёх модулей:** Baseline/State Snapshot (на машине уже есть 12 + 14 явных override неизвестного происхождения, включая `com.apple.Siri.agent`, E8), Measurement Harness (измерения — ядро, а не дополнение) и слоя парсеров с фикстурами по сборкам (вывод `launchctl print` — «NOT API»; подписи `vm_stat` расходятся с man, E13).
6. **MVP слишком велик.** Рекомендуется MVP только для чтения (AUDIT + EXPLAIN + MEASURE). Исполнитель — после накопления измерений и отдельного одобрения.

## 1. Сквозные факторы

| Фактор | Доказательство | Следствие для архитектуры |
|---|---|---|
| Привилегии | E4: `EPERM` для чужих UID; `/bin/ps` и `/usr/bin/top` — setuid root. E6: `footprint --sysFootprint` работает без root, по процессам — нет | Три уровня доступа: (a) без root — свои процессы точно, чужие через `top` с ограниченной точностью; (b) опциональный одноразовый read-only сбор с правами root только с объяснением и разрешением (ТЗ § 11); (c) недоступно → UNKNOWN |
| Изменчивость | E17: Pages free за полчаса выросли с 0.23 до 6.12 GiB | Никаких выводов по одному снимку: серия, медиана, разброс, время после загрузки (`kern.boottime`) |
| Вывод не является API | launchctl(1) CAVEATS; E13 | Парсеры изолированы, версионированы по build, покрыты фикстурами. Неизвестный формат → UNKNOWN, а не пустой список |
| Уже существующие изменения | E8 | Baseline фиксирует исходные override. Rollback откатывает только свои транзакции |
| Эффект наблюдателя | — | Собственный footprint инструмента измеряется и исключается. Python-процесс сам занимает память, оценить при реализации |
| Нестабильность форматов между версиями | Отчёт 4.1 (mac-os-debloat § 8), E12 | KB и парсеры привязаны к `ProductVersion` и `BuildVersion`. Неизвестная сборка → режим только чтения |

## 2. Memory Analyzer (§ 6.2) — главный модуль

### 2.1 Вердикт

**Принять с переработкой модели данных.** Список метрик в ТЗ верный, но смешивает четыре разных типа величин: текущие значения (gauge), накопительные счётчики, производные скорости и приближения Activity Monitor. Без явной типизации запреты ТЗ невыполнимы.

### 2.2 Модель категорий без двойного учёта

**Уровень 0 — физическая память:**

```
hw.memsize = boot_carveout (+ прочие резервы ядра) + hw.memsize_usable
```

E16/E6: 16 GiB − 15.20 GiB ≈ 818.6 MiB = `boot_carveout` 819 MB.

**Уровень 1 — разбиение usable-памяти** (каждая страница ровно в одной категории; E2, остаток ≤ 446 страниц):

| Категория | Источник | Примечание |
|---|---|---|
| free | `host_statistics64.free_count − speculative_count` или `vm_stat` «Pages free» | В Mach-структуре free **включает** speculative (vm_statistics.h), а `vm_stat` их вычитает |
| speculative | `speculative_count` | Свободные страницы с данными упреждающего чтения |
| active | `active_count` | |
| inactive | `inactive_count` | **Не считать целиком доступной:** часть — грязные анонимные страницы, их нужно сжать или выгрузить |
| throttled | `throttled_count` | |
| wired | `wire_count` | Включает GPU-память в использовании (footprint(1), «(Wired)») |
| compressor (физически) | `compressor_page_count` («Pages occupied by compressor») | Сколько RAM занимает компрессор |
| residual | `usable − Σ` | Показывать, а не скрывать. Если больше допуска — флаг несогласованности снимка |

**Уровень 2 — атрибуты** (пересекаются с уровнем 1, **не складываются** с ним):

- `pageable = active + inactive + speculative = file_backed + anonymous` (E3: 379449 = 379449). File-backed и anonymous — второе разбиение тех же страниц.
- `purgeable` — подмножество резидентных страниц. Часть volatile дёшево освобождается, но `vm_stat` не различает volatile и nonvolatile → неизвестно.
- Компрессор: `stored` (логические несжатые страницы) против `occupied` (физические); коэффициент = stored / occupied. В E2 ≈ 2.63. Логический объём `stored` **не занимает** RAM в таком размере. Складывать его с footprint или «App Memory» нельзя.

**Уровень 3 — давление:**

- `pressure_level` = `sysctl kern.memorystatus_vm_pressure_level`: 1 normal, 2 warn, 4 critical (XNU, SDK; E15). Основной сигнал.
- `memorystatus_level_percent` = `sysctl kern.memorystatus_level`. Это **то же число**, что печатает `memory_pressure -Q` (E1). Формула для macOS: `(active + inactive + free + speculative) / usable_pages`, то есть доля «не wired и не в компрессоре», **включая активные страницы**. Тип поля — процент. **Функции перевода в байты в коде быть не должно.**
- `memory_pressure` вызывать не нужно: значение доступно через sysctl без запуска процесса, а остальные флаги утилиты меняют систему ([memory_pressure(1)](/usr/share/man/man1/memory_pressure.1)).

**Уровень 4 — счётчики и скорости:**

- Накопительные: compressions, decompressions, pageins, pageouts, swapins, swapouts, faults, purges, `vm.compressor.swapper.*`.
- Скорость = Δсчётчика / Δt между двумя выборками **одной загрузки** (сверка `kern.boottime`). Первая выборка — только база.
- Swap: `vm.swapusage` (текст: total/used/free и флаг encrypted). Рост swap = Δused / Δt. Плюс `swapouts` из счётчиков.

**Уровень 5 — приближения Activity Monitor** (только с меткой «вычислено, приближение»):

Apple публикует определения, но **не формулы** App Memory, Cached Files и Memory Used ([Activity Monitor](https://support.apple.com/guide/activity-monitor/view-memory-usage-actmntr1004/mac)). Популярные формулы вроде «App = anonymous − purgeable» и «Used = App + Wired + Compressed» в проекте допустимы только как приближения: с указанием формулы и сверкой с Activity Monitor на фикстурах. Они не используются в политике допуска.

### 2.3 «Доступная память»: вместо одного числа — модель с границами

Формула `free + inactive` из внешнего скрипта (ТЗ § 3) ошибочна в обе стороны:

- **Недооценка:** вытесняемы и file-backed страницы, в том числе веса модели при mmap в llama.cpp. Компрессор сжимает анонимную память примерно в 2–3 раза (E2: 2.63). Поэтому модели запускаются, хотя проверка отказывает (ТЗ § 3).
- **Переоценка:** грязные анонимные inactive-страницы освобождаются только ценой сжатия или swap.

Предлагаемая структура ответа `getAvailableMemoryEstimate()`:

| Поле | Значение | Класс достоверности |
|---|---|---|
| `immediately_free_bytes` | (free + speculative) × page_size | Измерено |
| `reclaimable_file_backed_bytes_upper` | Верхняя граница: file-backed страницы. Чистота неизвестна, часть — рабочий набор активных приложений | Приблизительно (верхняя граница) |
| `purgeable_bytes_upper` | purgeable × page_size | Приблизительно |
| `headroom_estimate_bytes` | Диапазон [нижняя, верхняя], без точечного значения | Предполагаемо |
| `pressure_level`, `memorystatus_level_percent`, тренды swap и компрессии | См. уровни 3–4 | Измерено |
| `confidence`, `method`, `samples`, `window_s` | | — |

Решение о допуске LLM принимается не по `headroom`, а по политике: давление, тренды и контролируемый пробный запуск с аварийной выгрузкой (ТЗ § 10). Конкретные пороги нужно обосновать измерениями, а не задавать заранее.

### 2.4 Уровень процесса

| Метрика | Свои процессы (без root) | Чужие процессы (без root) | С root (по разрешению) |
|---|---|---|---|
| Physical footprint | `proc_pid_rusage(RUSAGE_INFO_V4).ri_phys_footprint` через ctypes (проверено, E4) или `task_info(TASK_VM_INFO).phys_footprint` | Разбор `top -l 2 -stats pid,mem,cmprs,purg` (MEM = footprint по top(1)); точность — единицы вывода (K/M/G) | `footprint -a -j` (дедупликация общих объектов; Summary TOTAL ненадёжен) |
| Peak footprint | `ri_lifetime_max_phys_footprint` | UNKNOWN | `footprint` aux `phys_footprint_peak` |
| RSS | `ri_resident_size` / `ps -o rss` | `ps -o rss` (setuid) | то же |
| Compressed | `task_vm_info.compressed` | `top` CMPRS | `footprint --swapped` |
| Private / Shared | `vmmap -summary` (тяжело, только точечно) | UNKNOWN | `footprint`/`vmmap` |

Правила:

- **Сумма RSS не выводится как потребление.** Если сумма показывается, то с подписью «сумма RSS, содержит многократный учёт разделяемых страниц». RSS ≠ footprint в обе стороны: WindowServer — RSS ≈ 80 MiB против footprint 674 MiB (E5); в ТЗ — SafariWidgetExtension 126.6 MB против 13 MB.
- Сумма footprint по группе — приближение. Общая грязная память учитывается одному владельцу, а «(nofootprint)» и неотображённая память распределены неочевидно (footprint(1)). Системный итог — `sys_footprint` (`footprint --sysFootprint`, без root, E6), а не сумма по процессам.
- GPU: footprint уже включает graphics sub-ledgers (task_info.h). Отдельная колонка «GPU» к footprint не прибавляется. Системные GPU-метрики: `MTLDevice.recommendedMaxWorkingSetSize` (требует Swift/ObjC — опциональный хелпер) и `iogpu.wired_limit_mb` (только чтение, сейчас 0). Посистемного учёта GPU-памяти по процессам публичный API не даёт → UNKNOWN.

### 2.5 Источники: достоверность и переносимость

| Источник | Достоверность | Переносимость | Роль |
|---|---|---|---|
| `host_statistics64(HOST_VM_INFO64)` через ctypes | Высокая, структурировано, без процесса | macOS 10.6+ (Apple Developer) | **Основной** для уровня 1–4. Вызов через ctypes в этом исследовании **не проверялся** (проверен только `proc_pid_rusage`) |
| `sysctl` (`kern.memorystatus_*`, `vm.swapusage`, `hw.*`, `vm.compressor.*`) | Высокая | Набор ключей меняется по версиям (например, нет `vm.compressor_mode`) | Давление, swap, оборудование. Отсутствие ключа → UNKNOWN |
| `vm_stat` | Высокая, но текстовая; подписи меняются (E13) | Хорошая | Fallback и сверка |
| `proc_pid_rusage` / `task_info` | Высокая | Только свои UID без root | Footprint своих процессов |
| `top -l N` | Средняя: округление, первая выборка CPU невалидна | setuid, работает без root | Footprint чужих процессов |
| `footprint` | Высокая (ledger + разбивка) | Без root — свои процессы и системные aux | Глубокий анализ, `--sysFootprint` |
| `vmmap` | Высокая, но дорогая | Один процесс | Только по запросу `mmo explain --deep` |
| `memory_pressure -Q` | То же, что sysctl (E1) | — | **Не использовать** (sysctl надёжнее и не меняет систему) |
| `os_proc_available_memory` | — | **Нет на macOS** | Не использовать |

### 2.6 Инварианты для тестов (выполнение запретов ТЗ)

1. Нет кода, который суммирует RSS в поле с семантикой «потребление».
2. Inactive не входит ни в одно поле «доступно» целиком.
3. Σ(уровень 1) сверяется с `usable_pages`. Расхождение больше допуска → флаг `inconsistent_snapshot`.
4. `memorystatus_level` имеет тип `Percent`. Преобразования `Percent → Bytes` в доменной модели нет.
5. `page_size` берётся из `hw.pagesize` или заголовка `vm_stat` и не зашит. Тесты на 4096 и 16384 байт.
6. Каждое значение несёт `provenance ∈ {MEASURED, COMPUTED, APPROXIMATE, ASSUMED, UNKNOWN}` и `source`. Недоступное значение — `UNKNOWN` с причиной, никогда `0`.
7. Gauge и counter различаются типами. Скорость считается только по двум выборкам одной загрузки.
8. Приближения Activity Monitor не участвуют в политике допуска.

## 3. System Profiler (§ 6.1)

**Вердикт: принять, расширить.**

- Добавить `hw.memsize_usable` и `boot_carveout` (E6, E16), `kern.boottime` (uptime и сброс счётчиков), `BuildVersion`, признак MTE (vm_stat выводит MTE-поля только на поддерживающих системах), список доступных sysctl-ключей.
- Размер страницы: `hw.pagesize`, сверка с заголовком `vm_stat`.
- SIP: `csrutil status` выдаёт текст на английском (`enabled.`). Разбирать защитно: неизвестный текст → UNKNOWN. Наличие **кастомной конфигурации** (`--without fs`) отражать отдельно, а не как «enabled».
- Дисплеи и GPU: `system_profiler SPDisplaysDataType -json` медленный — кэшировать и запускать по требованию. Число ядер GPU в этом исследовании не проверялось.
- **Новое: детектор возможностей и привилегий.** Какие источники доступны в этом запуске (root или нет, Full Disk Access, доступ к BTM). Результат попадает в каждый отчёт, чтобы UNKNOWN был объясним.
- **Новое: детектор исходного состояния.** Явные override в `gui/<uid>` и `system` (E8). Без этого нельзя ни честно объяснить текущую ситуацию, ни безопасно откатывать.

## 4. Process Analyzer (§ 6.3)

**Вердикт: принять с изменениями.**

- **Идентичность процесса** = (PID, время старта). PID переиспользуются: mac-os-debloat слал SIGKILL без перепроверки (отчёт 4.1). Время старта брать из `ps -o lstart` (setuid) или `ri_proc_start_abstime` для своих процессов.
- **Группировка по приложениям.** Работает по PPID для дочерних процессов (Chrome renderer/GPU/helpers). **Не работает** для XPC-служб с PPID 1 (launchd). Нужны: путь исполняемого файла внутри `*.app/Contents/`, `AssociatedBundleIdentifiers` из plist и опционально «responsible PID» через приватный API, как в macmon и Activity Monitor (вне MVP, помечено как приватное). Неразрешённые — группа «не атрибутировано», без догадок.
- **«Измеренный эффект завершения группы»** — только экспериментом: мягкое завершение по одному приложению, затем системные метрики через 0, 60 и 300 с против контрольной серии без действия. Footprint группы ≠ освобождённая память: часть страниц была в компрессоре или общей, а запуск может вызвать перезапуск по требованию.
- Подпись: `codesign -dv` медленный — кэш по (inode, mtime). Сохранять Team ID и признак Apple platform binary.
- Причина запуска: конфигурация plist (Confirmed) плюс `launchctl blame` (Observed, только для отладки по man; E9).
- Приватность: аргументы командной строки по умолчанию **не собирать** (ТЗ § 16).

## 5. Service Inventory (§ 6.4)

**Вердикт: принять, расширить источники и модель состояния.**

Добавить источники (E12):

- `/System/Library/LaunchAngels` (Tahoe).
- `/Library/Apple/System/Library/LaunchDaemons|LaunchAgents` (XProtect, MRT) — всегда PROTECTED.
- `/System/Cryptexes/App/System/Library/LaunchAgents` → `/System/Volumes/Preboot/Cryptexes/App/...`. Здесь SafariLaunchAgent, SafariBookmarksSyncAgent, PasswordBreachAgent.
- Службы внутри бандлов приложений (`Contents/Library/LaunchAgents|LaunchDaemons|LoginItems`, `XPCServices`), зарегистрированные через SMAppService (macOS 13+).
- Расширения PlugInKit/ExtensionKit: `pluginkit -m` (42 WidgetKit, E11).
- BTM: `sfltool dumpbtm` требует прав администратора (E10) → UNKNOWN без них.
- Категории из KnockKnock, которых нет в ТЗ: Spotlight Importers, QuickLook Plugins, Authorization Plugins, periodic, cron.

Модель состояния — по слоям, как в LD Manager:

| Слой | Значения | Источник |
|---|---|---|
| Определение | plist path, `Label` (а не имя файла), ключи | Чтение plist |
| Домен | `gui/<uid>`, `user/<uid>`, `system` | **Пользовательские агенты — `gui/<uid>`** (E7) |
| Override | explicit enabled / explicit disabled / absent | `launchctl print-disabled`; сверка с `/private/var/db/com.apple.xpc.launchd/disabled*.plist` (файлы читаемы, но это деталь реализации; расхождение → UNKNOWN) |
| Загружено | да / нет / UNKNOWN | `launchctl print <domain>` |
| Запущено | PID + время старта | `launchctl print <service>` / `ps` |
| Ожидает события | on-demand, не запущено | Сочетание слоёв |
| Перезапуск | наблюдаемая смена (PID, start) после остановки | Серия выборок |
| Защита | PROTECTED, если путь на SSV или Cryptex, Apple platform binary или категория безопасности | Путь и подпись, **без «пробы»** |
| Потребление | footprint (измерено / UNKNOWN) | Process Analyzer |

Состояние «absent» и «explicit enabled» различаются: штатной команды удалить override нет (отчёт 4.3), поэтому точный откат возможен только до функционально эквивалентного состояния. Это нужно отражать в журнале.

## 6. Service Knowledge Base (§ 6.5)

**Вердикт: принять поля, изменить структуру.**

- Разделить **факты** (что делает служба, триггеры, наблюдения по сборкам) и **политику** (риск и допустимость по профилям).
- `evidence[]` — типизированные записи: {type: DOC | MAN | XNU | MEASURED | OBSERVED | INFERRED, source_url, macos_build, date}.
- `measured_memory_saving` — статистика (n, медиана, IQR, условия: сборка, uptime, приложения), а не одно число. `estimated_memory_saving` по умолчанию UNKNOWN.
- Привязка идентичности: `label` + путь программы + Team ID / platform binary. Защищает от сторонних plist с меткой `com.apple.*` (ТЗ § 16, подмена конфигурации).
- `disable_method` и `restore_method` — **перечисление поддерживаемых действий** (например, `launchctl_disable_gui_domain`, `pluginkit_election_ignore`), а не строки shell. ТЗ § 16 запрещает исполнение команд из YAML/JSON.
- `kb_schema_version`, `last_verified_build`. Запись, проверенная на другой сборке, понижается до «требует проверки» и не применяется автоматически.
- Начальное наполнение: блок-лист безопасности (Safe Browsing, PasswordBreachAgent, XProtect, MRT, softwareupdate, TCC и т. п.) и только подтверждённые факты. Перенос каталогов из mac-os-debloat и macos-debloater **не рекомендуется**: их классификации — мнения авторов без измерений.

## 7. Dependency Analyzer (§ 6.6)

**Вердикт: сузить.**

- Confirmed (статически из plist): `MachServices`, которые служба **предоставляет**; `LaunchEvents` (типы событий); `KeepAlive` (включая `OtherJobEnabled` — прямую зависимость между заданиями), `RunAtLoad`; `AssociatedBundleIdentifiers`.
- Observed: `launchctl blame` после перезапуска; перезапуск в окне наблюдения после остановки.
- Inferred: по именам и бандлам, с явной меткой.
- Unknown: **потребители** Mach-служб статически не определяются публичными средствами. Журнал (`log show`) шумный и дорогой — вне MVP.
- В UI и JSON всегда флаг `graph_complete: false`.

## 8. Risk Assessment Engine (§ 6.7)

**Вердикт: принять, уточнить правило решения.**

- **Лексикографические ворота:** PROTECTED / UNKNOWN / CRITICAL исключаются из любого автоматического применения. Затем риск не выше максимума профиля. Только после этого сортировка по `нижняя граница измеренной пользы / риск`. Высокая польза не компенсирует риск (ТЗ).
- **PROTECTED определяется без попыток.** Подходы вроде `--attempt-protected` (macos-debloat-zh) исключены.
- Учитывать возраст и сборку доказательств: проверено на другой сборке → не выше «требует проверки».
- Отдельная ось — «конфликт с предпочтениями пользователя» (экосистема Apple, ТЗ § 7).
- Гипотеза для проверки: у on-demand служб без `KeepAlive` польза в простое часто близка к нулю (blessed0x, не проверено). Это повод требовать измерение, а не повод для оценки.

## 9. Recommendation Engine (§ 6.8)

**Вердикт: принять, добавить «ничего не делать» и приоритет временных действий.**

- Если давление normal, swap не растёт и компрессия стабильна, честная рекомендация — «изменений не требуется» (принцип из macos-optimizer-skill). Baseline из ТЗ (Green, swap 0) и снимки E15/E16 укладываются в этот случай, но baseline ещё не снят.
- Для LOCAL_AI в первую очередь предлагать **временные и обратимые действия пользовательского уровня**: мягкое закрытие согласованных приложений, Chrome Memory Saver, лимит памяти VM Docker или Colima, выгрузку лишних моделей (`ollama stop`, `keep_alive: 0`), параметры модели (контекст, параллелизм, тип KV-кэша — Ollama и llama.cpp документируют их влияние). Постоянное отключение служб Apple — последний и самый слабый по ожидаемой пользе рычаг. **Это гипотеза, требующая измерений.**
- Каждое число в рекомендации — с классом достоверности (Измерено / Вычислено / Приблизительно / Предполагаемо / Неизвестно) и источником.

## 10. Недостающие компоненты и альтернативы

### 10.1 Добавить

| Компонент | Зачем |
|---|---|
| Capability & Privilege Detector | Объяснимые UNKNOWN; выбор источников (§ 1) |
| Baseline & State Snapshot | Исходные override (E8), сборка, uptime; основа отката |
| Measurement Harness | ТЗ § 12: серии, стабилизация, A/B против контроля. Без него рекомендации не имеют доказательств |
| Parser layer + fixtures | Форматы не API; регрессии между сборками |

### 10.2 Сравнение двух подходов

| Критерий | A. Полный конвейер по ТЗ сразу (включая исполнитель) | B. Сначала аудит и доказательства (рекомендуется) |
|---|---|---|
| MVP | Все модули 6.1–6.8, план, исполнитель, откат | Profiler, Memory, Process, Service Inventory (только чтение), `explain`, Measurement Harness, JSON API |
| Риск для системы | Есть изменения с первого релиза | Нулевой: только чтение |
| Ценность | Обещает экономию до появления данных | Даёт верную диагностику и данные для решения, какие действия вообще стоят исполнителя |
| Сложность | Высокая: транзакции, crash recovery, перезагрузки | Средняя |
| Следующий шаг | — | Исполнитель только для доказанно полезных действий пользовательского домена (`gui/<uid>`, закрытие приложений, `pluginkit` elections после эксперимента). Системный домен — отдельное решение |

**Допущения подхода B:** (1) экономия от отключения служб Apple на этой машине может оказаться небольшой — это не проверено; (2) пользователю ценнее корректная политика допуска LLM, чем максимальное отключение служб; (3) пользователь готов к фазе только чтения до исполнителя. Все три нужно подтвердить на approval gate.

Отклонённая альтернатива **C** — «тонкий скилл над существующими инструментами»: не закрывает учёт без двойного счёта, измерение эффекта, транзакционный откат и политику допуска ([comparison.md](comparison.md), последний раздел).

### 10.3 Стек: что следует из исследования

- Python stdlib + ctypes покрывает `sysctl`, `proc_pid_rusage` (проверено) и, вероятно, `host_statistics64` (не проверено). Подпроцессы нужны для `top`, `ps`, `launchctl`, `pluginkit`, `footprint`.
- Swift или ObjC нужен только для Metal (`recommendedMaxWorkingSetSize`) и, возможно, BTM или SMAppService-статусов. Это опциональный хелпер вне MVP.
- Intel Mac: другой размер страницы (поэтому он не зашит), нет Unified Memory (`hasUnifiedMemory = false` на дискретных GPU), другие каталоги и службы. Перспективная поддержка через тот же слой возможностей. Не проверялось.

## 11. Проверено и не проверено

**Проверено на этом Mac (только чтение):** разбиение памяти и атрибуты (E2, E3), формула `memorystatus_level` (E1), границы привилегий (E4, E6), RSS ≠ footprint (E5), домены launchd (E7), исходные override (E8), `blame` (E9), BTM требует администратора (E10), PlugInKit (E11), каталоги Tahoe (E12).

**Не проверено:** вызов `host_statistics64` через ctypes; точность разбора `top` на всех процессах; формулы Activity Monitor; влияние `pluginkit -e ignore` и `launchctl disable` на память на этой машине; поведение llama.cpp и Ollama под Metal (wired или file-backed); фактическая экономия любых действий — эксперименты не проводились, ТЗ требует отдельного разрешения; собственный footprint будущего инструмента.

отчёт создан

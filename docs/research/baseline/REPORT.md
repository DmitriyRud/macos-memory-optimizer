# PHASE 2 — Read-only Baseline и фикстуры для парсеров

Дата: 18.12.2026. Режим: строго **только чтение** (никакие службы, процессы, настройки и файлы системы не изменялись; Ollama и llama.cpp не запускались).
Цель: зафиксировать базовую картину текущего состояния Mac (медианы и разброс по серии, исходные override, инвентаризация служб) и собрать сырые фикстуры для слоя парсеров PHASE 3.

---

## 1. Методика и условия съёмки

### 1.1 Конфигурация системы (измерено)

| Параметр | Значение | Источник |
|---|---|---|
| Модель | `Mac14,9` (Apple M2 Pro, 8P + 4E, `hw.ncpu = 12`) | `sysctl hw.model hw.ncpu hw.perflevel*` |
| ОС и сборка | macOS `26.7.3`, Build `25G342`, Darwin `25.6.0` | `sw_vers`, `uname -a` |
| Физическая память (`hw.memsize`) | `17 179 869 184` Б (16.00 GiB) | `sysctl hw.memsize` |
| Доступная ядру (`hw.memsize_usable`) | `16 321 478 656` Б (15.20 GiB; 996 184 стр.) | `sysctl hw.memsize_usable` |
| Резерв загрузки (`boot_carveout`) | 819 MB (разница `memsize − usable` ≈ 818.6 MiB) | `footprint --sysFootprint` |
| Размер страницы (`hw.pagesize`) | `16 384` Б (16 KiB), совпадает с заголовком `vm_stat` | `sysctl hw.pagesize`, `vm_stat` |
| SIP | `enabled.` | `csrutil status` |
| Время загрузки (`kern.boottime`) | `2026-12-18 11:44:27 CET` (uptime ≈ 52 мин до начала серии) | `sysctl kern.boottime` |
| UID пользователя | `501` | `id -u` |

### 1.2 Протокол сбора

- **Серия замеров (`raw/series_10s.txt`):** 62 выборки (`00`–`61`) с шагом 10 с в окне `2026-12-18T12:37:06Z` – `2026-12-18T12:47:16Z` (фактическая длительность `610 с` ≈ 10 мин 10 с; фактический шаг `Δt`: min 9 с, медиана 10 с, max 11 с). В каждой выборке: `uptime`, `sysctl kern.memorystatus_level kern.memorystatus_vm_pressure_level vm.swapusage hw.memsize_usable vm.loadavg`, `vm_stat`, `top -l 1 -o mem -stats pid,command,mem,cpu -n 30`.
- **Точечные снимки (начало и конец окна):** `memory_pressure -Q`, `footprint --sysFootprint`, `footprint <pid>` для 4 собственных процессов (`cfprefsd`, `Dock`, `Finder`, `ControlCenter`), `top -l 1 -stats pid,command,mem,cpu -n 30`, `launchctl print-disabled` (`system`, `gui/501`), `launchctl print` (`system`, `gui/501`, образец службы `gui/501/com.apple.Dock.agent`), инвентаризация plist (`ls -1`, `plutil -p` для 4 системных plist), `pluginkit -m`.
- **Команды с `sudo`:** проверялись однократно строго через `sudo -n` (без запроса и ввода пароля).
- **Приватность:** аргументы процессов не собирались; пути домашнего каталога маскированы (`$HOME` / `<HOME>`); локальный хост в `uname -a` заменён на `<HOST>`. Проверка `grep` по каталогу `docs/research/baseline/raw/` подтвердила отсутствие имени пользователя и личных путей.

---

## 2. Таблица медиан и разброса по метрикам (n = 62, 610 с)

### 2.1 Нагрузка, давление и swap

| Метрика | Класс | Min | Q1 | Медиана | Q3 | IQR | Max |
|---|---|---:|---:|---:|---:|---:|---:|
| `vm.loadavg` (1 мин) | Измерено | 0.86 | 1.04 | **1.08** | 1.16 | 0.12 | 1.35 |
| `vm.loadavg` (5 мин) | Измерено | 1.11 | 1.13 | **1.16** | 1.18 | 0.05 | 1.26 |
| `vm.loadavg` (15 мин) | Измерено | 1.37 | 1.42 | **1.49** | 1.57 | 0.16 | 1.67 |
| `kern.memorystatus_level` (%) | Измерено | 83 | 83 | **83** | 83 | 0 | 83 |
| `kern.memorystatus_vm_pressure_level` | Измерено | 1 | 1 | **1** (normal) | 1 | 0 | 1 |
| `vm.swapusage` total / used / free (MB) | Измерено | 0.00 | 0.00 | **0.00** | 0.00 | 0.00 | 0.00 |

**Сверка `memory_pressure -Q` (инвариант E1):** в начале окна (`12:37:07Z`) и в конце (`12:47:42Z`) `memory_pressure -Q` вернул `System-wide memory free percentage: 83%`, что точно совпадает с `sysctl kern.memorystatus_level: 83`. Напомним (архитектурный обзор § 2.2): это процентная доля `(active + inactive + free + speculative) / usable`, не переводимая в байты.

### 2.2 Разбиение usable-памяти (Уровень 1) и атрибуты (Уровень 2), MiB

Пересчёт из страниц выполнен по `page_size = 16 384 Б` (1 страница = 16 KiB = `1/64` MiB). Категории Уровня 1 не пересекаются; атрибуты Уровня 2 пересекаются с Уровнем 1 и с ним не складываются.

| Категория / атрибут | Уровень | Min | Q1 | Медиана | Q3 | IQR | Max |
|---|---|---:|---:|---:|---:|---:|---:|
| `Pages free` | L1 | 4045.6 | 4514.6 | **4551.7** | 4610.9 | 96.3 | 4615.6 |
| `Pages speculative` | L1 | 945.3 | 945.8 | **956.0** | 960.1 | 14.3 | 969.8 |
| `Pages active` | L1 | 3853.6 | 3884.8 | **3939.0** | 3969.3 | 84.5 | 4258.9 |
| `Pages inactive` | L1 | 3572.9 | 3574.6 | **3580.4** | 3584.4 | 9.8 | 3739.9 |
| `Pages throttled` | L1 | 0.0 | 0.0 | **0.0** | 0.0 | 0.0 | 0.0 |
| `Pages wired down` | L1 | 1769.6 | 1796.5 | **1798.6** | 1801.2 | 4.7 | 1840.3 |
| `Pages occupied by compressor` | L1 | 732.1 | 734.7 | **741.4** | 741.9 | 7.2 | 742.9 |
| **Residual** (`usable − Σ L1`) | L1-проверка | 4.75 | — | **6.66** | — | — | 8.55 |
| `File-backed pages` | L2 | 4640.6 | 4641.1 | **4657.8** | 4660.6 | 19.5 | 4672.2 |
| `Anonymous pages` | L2 | 3738.7 | 3769.9 | **3811.5** | 3842.4 | 72.5 | 4302.1 |
| `Pages purgeable` | L2 | 280.0 | 280.0 | **280.6** | 286.0 | 6.0 | 295.8 |
| `Pages stored in compressor` (логич.) | L2 | 2227.1 | 2238.6 | **2259.1** | 2260.5 | 21.9 | 2263.3 |
| Коэффициент сжатия (`stored / occupied`) | Вычислено | 3.04× | — | **3.05×** | — | — | 3.05× |

**Проверка инвариантов на всех 62 выборках:**
- **Инвариант E2 (полнота L1):** остаток `usable_pages − Σ(L1)` составил `304..547` страниц (`4.75..8.55 MiB`, медиана `6.66 MiB`, < 0.06% от `hw.memsize_usable`). Ни одного несогласованного снимка.
- **Инвариант E3 (тождество pageable):** `(File-backed + Anonymous) − (Active + Inactive + Speculative) = 0` ровно во всех 62 выборках.
- **Переходный участок в начале серии:** в выборках `00`–`07` (первые 70 с) `Pages free` держался на уровне `4046–4136 MiB`, затем в выборке `08` (t = 80 с) скачком вырос до `4611 MiB` (освободилось ≈492 MiB после завершения кратковременного дочернего `node`-процесса `PID 67061`), после чего в выборках `10`–`61` оставался на стабильном плато `4483.6–4615.6 MiB` (медиана `4556.5 MiB` на выборках `10`–`61`, n = 52; медиана по всей серии, n = 62, — `4551.7 MiB`, как в таблице выше).

### 2.3 Накопительные счётчики и скорости (Уровень 4, Δ за 610 с одной загрузки)

| Счётчик (`vm_stat`) | Начало (`00`) | Конец (`61`) | Δ за 610 с | Скорость (Δ/с) |
|---|---:|---:|---:|---:|
| `Compressions` | 2 474 768 | 2 474 768 | **0** | 0.00/с |
| `Decompressions` | 1 221 585 | 1 223 887 | +2 302 | +3.77/с |
| `Pageins` | 1 155 077 | 1 157 865 | +2 788 | +4.57/с |
| `Pageouts` | 1 750 | 1 750 | **0** | 0.00/с |
| `Swapins` | 0 | 0 | **0** | 0.00/с |
| `Swapouts` | 0 | 0 | **0** | 0.00/с |
| `"Translation faults"` | 73 112 401 | 73 702 507 | +590 106 | +967.39/с |
| `Pages copy-on-write` | 5 058 496 | 5 137 357 | +78 861 | +129.28/с |
| `Pages zero filled` | 36 873 599 | 37 068 696 | +195 097 | +319.83/с |
| `Pages reactivated` | 2 910 271 | 2 910 367 | +96 | +0.16/с |
| `Pages purged` | 439 987 | 444 251 | +4 264 | +6.99/с |

За всё 10-минутное окно не было ни одного нового сжатия (`Compressions Δ = 0`), ни одной выгрузки на диск (`Pageouts Δ = 0`) и ни одной операции swap (`Swapins/Swapouts = 0`).

### 2.4 Системный footprint и выборочные процессы (`footprint` без root)

| Источник / процесс | Начало окна (`12:37:07Z`) | Конец окна (`12:47:42Z`) | Примечание |
|---|---:|---:|---|
| `footprint --sysFootprint`: `boot_carveout` | 819 MB | 819 MB | Постоянный резерв |
| `footprint --sysFootprint`: `sys_wired` | 1815 MB | 1820 MB | Согласуется с `vm_stat` wired (~1799 MiB) |
| `footprint --sysFootprint`: `sys_unwired` | 5796 MB | 5213 MB | Снижение −583 MB отражает освобождение после выборки `07` |
| `footprint --sysFootprint`: **`sys_footprint`** | **8429 MB** | **7852 MB** | Сумма компонентов `819+1815+5796=8430` (округление 1 MB) |

**Точечная сверка `footprint <pid>` (без root, UID 501) против `top` MEM (`12:37:30Z`):**
- `cfprefsd [626]`: `Footprint: 3808 KB` (Dirty 3808 KB, Clean 96 KB, Reclaimable 2160 KB)
- `Dock [653]`: `Footprint: 46 MB` — совпадает с медианой `top` (`46.0 MiB`)
- `Finder [661]`: `Footprint: 70 MB` — совпадает с медианой `top` (`70.0 MiB`)
- `ControlCenter [654]`: `Footprint: 37 MB` — совпадает с медианой `top` (`37.0 MiB`)

### 2.5 Топ-процессы по footprint за серию (`top -l 1 -o mem`, n = 62)

Ниже — топ-15 устойчивых процессов (присутствовали во всех 62 выборках) по медиане колонки `MEM` (`top` physical footprint):

| # | PID | Команда (`top`, до 16 симв.) | n | Min (MiB) | Медиана (MiB) | IQR (MiB) | Max (MiB) |
|---:|---:|---|---:|---:|---:|---:|---:|
| 1 | 410 | `WindowServer` | 62 | 414.0 | **414.0** | 2.0 | 416.0 |
| 2 | 2365 | `T3 Code (Beta) H` | 62 | 278.0 | **296.0** | 3.0 | 296.0 |
| 3 | 2396 | `T3 Code (Beta)` | 62 | 282.0 | **289.0** | 7.0 | 302.0 |
| 4 | 2387 | `T3 Code (Beta) H` | 62 | 283.0 | **286.5** | 4.0 | 310.0 |
| 5 | 67669 | `node` | 62 | 225.0 | **226.0** | 0.0 | 333.0 |
| 6 | 67640 | `antigravity` | 62 | 136.0 | **136.0** | 20.5 | 169.0 |
| 7 | 2363 | `T3 Code (Beta)` | 62 | 109.0 | **110.0** | 1.0 | 112.0 |
| 8 | 778 | `Spotlight` | 62 | 91.0 | **91.0** | 0.0 | 91.0 |
| 9 | 661 | `Finder` | 62 | 70.0 | **70.0** | 0.0 | 70.0 |
| 10 | 494 | `syspolicyd` | 62 | 48.0 | **48.0** | 0.0 | 48.0 |
| 11 | 653 | `Dock` | 62 | 46.0 | **46.0** | 0.0 | 46.0 |
| 12 | 67650 | `node` | 62 | 44.0 | **44.0** | 0.0 | 44.0 |
| 13 | 413 | `loginwindow` | 62 | 43.0 | **43.0** | 0.0 | 43.0 |
| 14 | 5319 | `DockHelper` | 62 | 38.0 | **38.0** | 0.0 | 38.0 |
| 15 | 654 | `ControlCenter` | 62 | 37.0 | **37.0** | 0.0 | 37.0 |

Далее в топ-20: `com.apple.Driver` (31 MiB), `NotificationCent` (28 MiB), `corespotlightd` (26 MiB), `T3 Code (Beta)` `[67691]` (24 MiB), `sirittsd` (24 MiB). Полные списки топ-30 по каждой из 62 выборок сохранены в `raw/series_10s.txt`.

**Срезы топ-5 в контрольных точках:**
- Выборка `00` (`12:37:06Z`): `WindowServer` 414M, `node[67669]` 333M, `T3 Code H[2387]` 309M, `T3 Code H[2365]` 296M, `T3 Code[2396]` 289M (+ `node[67061]` 243M, завершившийся к выборке `08`).
- Выборка `30` (`12:42:06Z`): `WindowServer` 414M, `T3 Code H[2365]` 296M, `T3 Code H[2387]` 286M, `T3 Code[2396]` 283M, `node[67669]` 226M.
- Выборка `61` (`12:47:16Z`): `WindowServer` 416M, `T3 Code H[2365]` 293M, `T3 Code[2396]` 288M, `T3 Code H[2387]` 284M, `node[67669]` 226M.

---

## 3. Исходные 26 override (неприкосновенное базовое состояние)

Зафиксированы через `launchctl print-disabled system` и `launchctl print-disabled gui/501` (`12:37:07Z`). Эти 26 записей существовали **до** начала работы инструмента (происхождение неизвестно). **Инструмент не должен изменять их, удалять или включать в транзакции отката.**

### 3.1 Домен `system` (14 записей: 9 `enabled`, 5 `disabled`)

| # | Метка службы (`Label`) | Исходный override |
|---:|---|---|
| 1 | `com.rogueamoeba.aceagent.label` | `enabled` |
| 2 | `com.adobe.ARMDC.Communicator` | `enabled` |
| 3 | `com.apple.CSCSupportd` | `disabled` |
| 4 | `com.apple.ftpd` | `disabled` |
| 5 | `com.apple.mdmclient.daemon.runatboot` | `disabled` |
| 6 | `com.rogueamoeba.acetool.label` | `enabled` |
| 7 | `com.apple.smbd` | `disabled` |
| 8 | `postgresql-15` | `enabled` |
| 9 | `com.logitech.LogiRightSight` | `enabled` |
| 10 | `com.apple.bootpd` | `disabled` |
| 11 | `com.apple.locate` | `enabled` |
| 12 | `com.adobe.ARMDC.SMJobBlessHelper` | `enabled` |
| 13 | `com.apple.ftp-proxy` | `enabled` |
| 14 | `dev.orbstack.OrbStack.privhelper` | `enabled` |

### 3.2 Домен `gui/501` (12 записей: 7 `enabled`, 5 `disabled`)

| # | Метка службы (`Label`) | Исходный override |
|---:|---|---|
| 1 | `com.google.keystone.user.xpcservice` | `enabled` |
| 2 | `com.apple.ManagedClientAgent.enrollagent` | `disabled` |
| 3 | `com.ollama.ollama` | `enabled` |
| 4 | `homebrew.mxcl.postgresql@15` | `enabled` |
| 5 | `com.apple.Siri.agent` | `disabled` |
| 6 | `com.spotify.client.startuphelper` | `enabled` |
| 7 | `com.apple.FolderActionsDispatcher` | `disabled` |
| 8 | `com.todesktop.230313mzl4w4u92.BackgroundActivityCheck` | `enabled` |
| 9 | `com.adobe.ARMDCHelper.cc24aef4a1b90ed56a725c38014c95072f92651fb65e1bf9c8e43c37a23d420d` | `enabled` |
| 10 | `com.apple.appleseed.seedusaged.postinstall` | `disabled` |
| 11 | `com.apple.ScriptMenuApp` | `disabled` |
| 12 | `com.google.keystone.user.agent` | `enabled` |

---

## 4. Инвентаризация служб и расширений (read-only)

### 4.1 Каталоги plist (`ls -1`, `raw/plist_inventory_ls.txt`)

| Каталог | Количество записей | Примечание |
|---|---:|---|
| `/System/Library/LaunchDaemons` | 422 | SSV, системные |
| `/System/Library/LaunchAgents` | 465 | SSV, системные |
| `/System/Library/LaunchAngels` | 3 | Специфика macOS Tahoe |
| `/Library/LaunchDaemons` | 12 | Сторонние / системные |
| `/Library/LaunchAgents` | 6 | Сторонние / системные |
| `$HOME/Library/LaunchAgents` | 5 | Пользовательские (путь `$HOME` маскирован) |
| `/Library/Apple/System/Library/LaunchDaemons` | 7 | XProtect / MRT и др. (PROTECTED) |
| `/Library/Apple/System/Library/LaunchAgents` | 5 | Защищённые компоненты Apple |
| `/System/Cryptexes/App/System/Library/LaunchAgents` | 9 | Агенты Safari и др. в Cryptex |
| `/System/Cryptexes/App/System/Library/LaunchDaemons` | нет каталога | Отсутствует на данной сборке |

### 4.2 Активные домены `launchctl` и расширения `pluginkit`

- `launchctl print gui/501` (`raw/launchctl_print_gui.txt`): **426** служб в секции `services`, из них **194** с ненулевым PID.
- `launchctl print system` (`raw/launchctl_print_system.txt`): **421** служба в секции `services`, из них **200** с ненулевым PID.
- `pluginkit -m` (`raw/pluginkit_m.txt`): **435** расширений; маркеры выбора: `+` — 33, `-` — 1 (`com.apple.siri.parsec.HashtagImagesApp.HashtagImagesExtension(1.0)`), `!` — 0, по умолчанию — 401; расширений с подстрокой `widget` — 34.

---

## 5. Статус команд с `sudo`

| Команда | Статус | Детали |
|---|---|---|
| `sudo -n footprint -a` (агент) | не выполнено: нужен пароль | Код возврата `1`, `sudo: a password is required` (`raw/sudo_footprint_a.txt`). `-n` не даёт вводить пароль, поэтому агент не мог его ввести. |
| `sudo -n sfltool dumpbtm` (агент) | не выполнено: нужен пароль | Код возврата `1`, `sudo: a password is required` (`raw/sudo_sfltool_dumpbtm.txt`). Та же причина. |
| `sudo footprint -a` (вручную, владельцем Mac) | выполнено | Вывод: `raw/footprint_all_sudo.txt` (83 606 строк, ~3.7 MB). Пароль вводил владелец в своём терминале, в отчёт и в проект он не попадал. |
| `sudo sfltool dumpbtm` (вручную, владельцем Mac) | выполнено | Вывод: `raw/btm_dump_sudo.txt` (1 025 строк). В файле пути домашнего каталога заменены на `<HOME>`. |

Ручные запуски выполнены владельцем Mac после одобрения разового read-only запуска с sudo. Агент не запускал ни одну команду с sudo. Это подтверждает архитектурное требование: базовый режим инструмента обязан работать без прав администратора и честно помечать недоступные источники (`BTM`, дедуплицированный системный `footprint -a`) как `UNKNOWN`.

---

## 6. Фикстуры для парсеров (macOS 26.7.3 / 25G342)

Все сырые файлы сохранены в `docs/research/baseline/raw/` с временными метками UTC:

| Файл | Назначение фикстуры | Выявленные особенности формата для PHASE 3 |
|---|---|---|
| `series_10s.txt` | Серия из 62 выборок (`uptime`, `sysctl`, `vm_stat`, `top -o mem`) | В `vm_stat` ключ `"Translation faults":` заключён в двойные кавычки (наивный парсер без снятия кавычек его потеряет); MTE-полей на M2 Pro нет; значения оканчиваются точкой `.`. В `top` колонка `COMMAND` обрезается до 16 символов и содержит пробелы (`T3 Code (Beta) H`), `MEM` имеет суффиксы `+`/`-` (`414M+`), `%CPU` в `-l 1` всегда `0.0`. |
| `top_default_30.txt` | Вывод `top -l 1 -stats pid,command,mem,cpu -n 30` без `-o mem` | Фикстура сортировки по умолчанию (отличается от сортировки по footprint). |
| `memory_pressure_Q.txt` | Вывод `memory_pressure -Q` + парный `sysctl` | Проверка тождества `memory_pressure -Q == kern.memorystatus_level`. |
| `footprint_sysFootprint.txt` | Вывод `footprint --sysFootprint` без root | Сумма строк (`boot_carveout + sys_wired + sys_unwired`) может отличаться от `sys_footprint` на ±1 MB из-за округления. |
| `footprint_own_procs.txt` | Вывод `footprint <pid>` для 4 процессов UID 501 | Разбивка по категориям (`Dirty`, `Clean`, `Reclaimable`, `Regions`), разные единицы (`B`, `KB`, `MB`). |
| `end_check.txt` | Закрывающий снимок `memory_pressure -Q` и `footprint --sysFootprint` | Сверка состояния в конце 10-минутного окна. |
| `launchctl_print_disabled_system.txt`, `launchctl_print_disabled_gui.txt` | Формат `disabled services = { "label" => enabled\|disabled }` | Парсинг 26 исходных override по доменам. |
| `launchctl_print_gui.txt`, `launchctl_print_system.txt` | Полный дамп доменов `launchctl print` | Таблица `services = { PID status label }`, `0` = не запущено. |
| `launchctl_print_service_sample.txt` | Дамп одной службы (`gui/501/com.apple.Dock.agent`) | Формат карточки службы `launchctl print <domain>/<label>`. |
| `plist_inventory_ls.txt` | Списки файлов по 10 каталогам Tahoe | Включает `LaunchAngels`, `/Library/Apple/...`, `Cryptexes/App/...`. |
| `plist_samples_plutil.txt` | Вывод `plutil -p` для 4 системных plist | Текстовый формат `plutil -p` (включая `MachServices`, `KeepAlive`, `ProgramArguments`). |
| `pluginkit_m.txt` | Полный вывод `pluginkit -m` | Префиксы выбора `+`, `-`, `!` или пробелы; имена с версией в скобках. |
| `system_metadata.txt` | `sw_vers`, `uname -a`, `sysctl`, `csrutil status` | Метаданные профиля и привязка фикстур к `26.7.3` / `25G342`. |
| `sudo_footprint_a.txt`, `sudo_sfltool_dumpbtm.txt` | Негативные фикстуры `sudo -n` | Обработка отказа прав (`sudo: a password is required`) → `UNKNOWN`. |

---

## 7. Ограничения текущего замера

1. **Эффект наблюдателя (среда агента):** в топ-7 процессов по footprint входят `T3 Code (Beta)` (4 процесса: 296 + 289 + 286.5 + 110 + 24 MiB), `node` (226 + 44 MiB) и `antigravity` (136 MiB) — суммарно порядка `~1.4 GiB` footprint. Это не «пустая» система после перезагрузки, а система с открытой агентской средой.
2. **Начальный переходный процесс (0–80 с):** в первые 70 с завершился кратковременный `node`-процесс (`243 MiB`), что дало сдвиг `Pages free` на `+492 MiB` и `sys_footprint` на `−577 MB` между началом и концом окна. Медиана и IQR по всей серии устойчивы к этому сдвигу, но сравнение по одному снимку в момент `t = 0` было бы смещено.
3. **Отсутствие рабочей нагрузки пользователя:** в окне не были открыты тяжёлый браузер, Docker/OrbStack, IDE-сборки или локальные LLM (load avg 1.08, swap 0, pressure normal).
4. **Данные с правами `root` получены вручную, отдельно от агента:** `footprint -a` и `sfltool dumpbtm` выполнены владельцем Mac (см. § 5). Они относятся к моменту ручного запуска, а не к окну серии, и не входят в медианы § 2.
5. **Округление и обрезка в `top`:** `top -l 1` даёт `MEM` с округлением до целых `M`, обрезает имена процессов до 16 символов и не даёт валидный `%CPU` за одну выборку.

---

## 8. Вывод: что можно и нельзя считать baseline

### Можно считать baseline
- **Инварианты модели памяти на macOS 26.7.3 (25G342):** разбиение Уровня 1 с остатком `4.75–8.55 MiB`, точное тождество Уровня 2 (`file_backed + anonymous == active + inactive + speculative`), совпадение `memory_pressure -Q == kern.memorystatus_level`.
- **Спокойный (idle / low-load) профиль системы:** при load avg ≈ 1.1 и без тяжёлых пользовательских приложений система находится в `pressure_level = 1 (normal)`, `memorystatus_level = 83%`, `swap = 0`, `Compressions Δ = 0`, `Pages free` медиана ≈ 4551.7 MiB (n = 62), `sys_footprint` ≈ 7852 MB в конце окна (единицы `footprint --sysFootprint` в raw — MB; включая ~1.4 GiB среды T3 Code/Antigravity).
- **Исходное состояние служб и расширений:** 26 существующих override (14 `system` + 12 `gui/501`), инвентаризация 10 каталогов plist, 426/421 служб в `launchctl print`, 435 расширений `pluginkit -m`.
- **Набор парсерных фикстур** для сборки `26.7.3 (25G342)` в `docs/research/baseline/raw/`.

### Нельзя считать baseline
- **Профиль типичной рабочей нагрузки или `LOCAL_AI`:** для оценки допуска LLM и реального давления памяти потребуется отдельная серия при обычных рабочих приложениях (браузер, IDE, Docker/OrbStack) и/или под контролируемой нагрузкой LLM.
- **Полную картину BTM и дедуплицированного footprint чужих процессов по этой серии:** данные есть только в разовых ручных снимках (§ 5). Они не сопоставлялись с окном серии и требуют отдельного разбора.
- **Доказательство экономии от отключения служб:** никаких действий не выполнялось; на данном спокойном профиле давление отсутствует (`normal`, `swap = 0`), поэтому немедленная оптимизация памяти не требуется.

---

отчёт создан

### Список выполненных и невыполненных команд

**Выполнено (read-only, без root):**
- `sw_vers`, `uname -a`, `sysctl hw.model hw.memsize hw.memsize_usable hw.pagesize kern.boottime hw.ncpu hw.perflevel0.logicalcpu hw.perflevel1.logicalcpu`, `csrutil status`, `id -u`
- Серия 62 выборок (интервал 10 с, 610 с): `uptime`, `sysctl kern.memorystatus_level kern.memorystatus_vm_pressure_level vm.swapusage hw.memsize_usable vm.loadavg`, `vm_stat`, `top -l 1 -o mem -stats pid,command,mem,cpu -n 30`
- `top -l 1 -stats pid,command,mem,cpu -n 30` (однократно, сортировка по умолчанию)
- `memory_pressure -Q` (в начале и конце окна)
- `footprint --sysFootprint` (в начале и конце окна)
- `footprint <pid>` для 4 собственных процессов (`cfprefsd`, `Dock`, `Finder`, `ControlCenter`)
- `launchctl print-disabled system`, `launchctl print-disabled gui/501`
- `launchctl print system`, `launchctl print gui/501`, `launchctl print gui/501/com.apple.Dock.agent`
- `ls -1` по 10 каталогам plist (`LaunchDaemons`, `LaunchAgents`, `LaunchAngels`, `/Library/Apple/...`, `/System/Cryptexes/App/...`, `$HOME/Library/LaunchAgents`)
- `plutil -p` для 4 системных plist (`com.apple.Siri.agent.plist`, `com.apple.metadata.mds.plist`, `com.apple.SafariLaunchAgent.plist`, `com.apple.XProtect.daemon.scan.plist`)
- `pluginkit -m`

**Выполнено вручную владельцем Mac (с паролем, в его терминале):**
- `sudo footprint -a` → `raw/footprint_all_sudo.txt`
- `sudo sfltool dumpbtm` → `raw/btm_dump_sudo.txt` (пути домашнего каталога заменены на `<HOME>`)

**Не выполнено агентом:**
- `sudo -n footprint -a` и `sudo -n sfltool dumpbtm` — `sudo: a password is required`, exit code 1 (агент работал без терминала, `-n` не даёт ввести пароль)

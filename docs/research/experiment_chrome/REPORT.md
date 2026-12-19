# A/B-эксперимент калибровки методики: мягкое закрытие Google Chrome (`experiment_chrome`)

Дата: 18.12.2026. Режим: без `sudo`, одно обратимое действие по явному разрешению владельца (мягкое закрытие только Google Chrome), без принудительного завершения процессов, без запуска LLM и без повторного открытия Chrome.

Цель эксперимента — не «сэкономить память», а откалибровать саму методику A/B-замера (precheck → короткий ряд «до» → штатное действие → 10-минутный контрольный ряд «после» → финальный `footprint`).

---

## 1. Precheck и сравнение с `load_normal_3`

Precheck выполнен в `2026-12-18T15:41:56Z`; сырые данные сохранены в [`raw/precheck.txt`](raw/precheck.txt).

| Проверка | `load_normal_3` (контроль) | `experiment_chrome` (текущий precheck) |
|---|---|---|
| IDE (`Cursor` / `Code`) | **есть:** `Cursor`, `Code` | **нет** |
| Браузер (`Google Chrome`) | **есть:** `Google Chrome` | **есть:** `Google Chrome` (`running = true`, 7 процессов в top-40) |
| Docker / OrbStack | **есть:** `OrbStack` | **нет** |
| T3 Code | **есть:** `T3 Code (Beta)` | **есть:** `T3 Code (Beta)` |
| Прочие открытые приложения | `Finder`, `Ollama`, `Activity Monitor` | `Finder`, `Commander One` |
| `load avg` за 1 мин | `4.40` | `2.05` (`2.05 1.58 1.32`) |

Google Chrome был запущен, поэтому эксперимент продолжен по протоколу. При этом исходные условия **не эквивалентны** `load_normal_3`: отсутствовали IDE и OrbStack, исходная нагрузка и давление памяти были существенно ниже (`pressure level = 1` вместо `2`).

---

## 2. Ход эксперимента и результат закрытия Chrome

1. **Замер «до»** ([`raw/before_2min.txt`](raw/before_2min.txt)): `2026-12-18T15:42:11Z`–`2026-12-18T15:44:12Z`, `n = 13` выборок (`00`–`12`), шаг 10 с, длительность 121 с, Google Chrome запущен (5–6 процессов в top-30, суммарно 849–1008 MB по колонке `MEM`).
2. **Точечный снимок «до»** ([`raw/before_snapshot.txt`](raw/before_snapshot.txt)): `2026-12-18T15:44:13Z` — `memory_pressure -Q`, `footprint --sysFootprint`, `footprint <pid>` для 6 крупнейших процессов без root.
3. **Действие** ([`raw/action_log.txt`](raw/action_log.txt)):
   - Время: `2026-12-18T15:44:25Z`–`2026-12-18T15:44:26Z`.
   - Команда: `osascript -e 'tell application "Google Chrome" to quit'` (`kill`/`pkill`/`killall`/`launchctl` не использовались).
   - Результат: код возврата `0`, закрытие завершилось штатно за **1.33 с** (лимит 30 с не превышен, диалогов подтверждения не было).
   - Число процессов Chrome: `14` → `0`; `application "Google Chrome" is running`: `true` → `false`.
   - Состав остальных приложений не менялся: `Finder`, `T3 Code (Beta)`, `Commander One`.
4. **Контрольная серия «после»** ([`raw/after_series_10s.txt`](raw/after_series_10s.txt)): `2026-12-18T15:44:40Z`–`2026-12-18T15:54:40Z`, `n = 61` выборка (`00`–`60`), шаг 10 с, длительность 600 с. В `top -n 30` процессы Chrome не появлялись (`0/61` выборок).
5. **Финальный снимок** ([`raw/end_snapshot.txt`](raw/end_snapshot.txt)): `2026-12-18T15:54:40Z`–`2026-12-18T15:54:41Z`. Состав открытых приложений остался прежним (`Finder`, `T3 Code (Beta)`, `Commander One`), `Google Chrome` не открывался обратно.

---

## 3. Медианы, разброс и сравнение с `load_normal_3`

`Pages free` пересчитан из страниц `vm_stat` при размере страницы `16384` байт (16 KiB) в MiB. Для `sys_footprint` и `memory_pressure -Q` в данном эксперименте сняты две точечные отметки (перед действием и в конце 10-минутной серии), поэтому квартили для них не рассчитываются.

### 3.1. Серия «до» (`n = 13`, 2 мин) vs серия «после» (`n = 61`, 10 мин)

| Метрика | Этап | n | Min | Q1 | Медиана | Q3 | Max |
|---|---|---:|---:|---:|---:|---:|---:|
| `kern.memorystatus_vm_pressure_level` | До (Chrome открыт) | 13 | 1 | 1 | **1** | 1 | 1 |
| `kern.memorystatus_vm_pressure_level` | После (Chrome закрыт) | 61 | 1 | 1 | **1** | 1 | 1 |
| `kern.memorystatus_level` (%) | До | 13 | 75 | 75 | **76** | 76 | 80 |
| `kern.memorystatus_level` (%) | После | 61 | 76 | 78 | **78** | 78 | 80 |
| `vm.swapusage` used (MB) | До | 13 | 483.75 | 704.06 | **704.06** | 712.06 | 712.06 |
| `vm.swapusage` used (MB) | После | 61 | 467.75 | 467.75 | **467.75** | 467.75 | 475.75 |
| `vm.loadavg` (1 мин) | До | 13 | 0.99 | 1.18 | **1.44** | 1.72 | 1.91 |
| `vm.loadavg` (1 мин) | После | 61 | 0.55 | 0.73 | **0.82** | 0.97 | 1.29 |
| `Pages free` (MiB) | До | 13 | 297.77 | 595.12 | **622.66** | 700.39 | 1272.81 |
| `Pages free` (MiB) | После | 61 | 733.34 | 1049.89 | **1069.28** | 1089.06 | 1652.14 |

Точечные снимки:

- `memory_pressure -Q`: **78%** перед закрытием (`15:44:13Z`), **78%** в конце (`15:54:40Z`).
- `footprint --sysFootprint`:
  - до (`15:44:13Z`): **11913 MB** (`boot_carveout 819 MB`, `sys_wired 2156 MB`, `sys_unwired 8938 MB`);
  - после (`15:54:40Z`): **10914 MB** (`boot_carveout 819 MB`, `sys_wired 2316 MB`, `sys_unwired 7780 MB`);
  - разница между двумя точками: **−999 MB** по `sys_footprint` (`−1158 MB` по `sys_unwired`, `+160 MB` по `sys_wired`).

### 3.2. Сравнение с контрольным замером `load_normal_3`

| Метрика | `load_normal_3` (n=61, с IDE, Chrome, OrbStack, T3 Code) | `experiment_chrome` «до» (n=13, Chrome + T3 Code) | `experiment_chrome` «после» (n=61, T3 Code без Chrome) |
|---|---:|---:|---:|
| `kern.memorystatus_vm_pressure_level` (медиана) | **2** (все 61) | **1** (все 13) | **1** (все 61) |
| `kern.memorystatus_level` (медиана) | **39%** (34–49%) | **76%** (75–80%) | **78%** (76–80%) |
| `vm.swapusage` used (медиана) | **1330.69 MB** | **704.06 MB** (конец окна: 483.75 MB) | **467.75 MB** |
| `vm.loadavg` 1 мин (медиана) | **3.74** | **1.44** | **0.82** |
| `Pages free` (медиана) | **70.59 MiB** | **622.66 MiB** | **1069.28 MiB** |
| `sys_footprint` (точки) | 23416 MB (нач.), 21688 MB (кон.) | 11913 MB (1 точка) | 10914 MB (1 точка) |

### 3.3. Счётчики `vm_stat` за окна и топ-6 процессов (`footprint` без root)

Изменение накопительных счётчиков `vm_stat`:

| Счётчик | Окно «до» (2 мин, Δ) | Окно «после» (10 мин, Δ) | `load_normal_3` (10 мин, Δ) |
|---|---:|---:|---:|
| `Compressions` | `0` | `0` | `+2 102 606` |
| `Decompressions` | `+10 610` | `+865` | `+1 945 512` |
| `Pageins` | `+55 600` | `+3 215` | `+278 424` |
| `Pageouts` | `+52` | `0` | `+153 503` |
| `Swapins` | `+3 650` | `+298` | `+24 545` |
| `Swapouts` | `0` | `0` | `+30 236` |

Крупнейшие 6 процессов по `top -n 6` и проверка `footprint <pid>` без root:

- **До закрытия (`15:44:13Z`):** `WindowServer` [410] — `top` 467M (`footprint`: недоступно без root); `T3 Code (Beta) Helper (Renderer)` [2387] — 362M (`footprint`: 362 MB); `Google Chrome Helper (Aperitif Renderer)` [82181] — 310M (`footprint`: 310 MB); `T3 Code (Beta)` [2396] — 307M (`footprint`: 307 MB); `T3 Code (Beta) Helper` [2365] — 266M (`footprint`: 266 MB); `Google Chrome` [77710] — 225M (`footprint`: 225 MB).
- **В конце серии (`15:54:40Z`):** `WindowServer` [410] — `top` 603M (`footprint`: недоступно без root); `T3 Code (Beta) Helper` [2365] — 533M (`footprint`: 533 MB); `T3 Code (Beta) Helper (Renderer)` [2387] — 347M (`footprint`: 347 MB); `T3 Code (Beta)` [2396] — 306M (`footprint`: 306 MB); `node` [80752] — 154M (`footprint`: 154 MB); `node` [80754] — 153M (`footprint`: `TOTAL 152 MB` / `phys_footprint 153 MB`).

Как и в `load_normal_3`, отказ `footprint` на `WindowServer` (`Unable to find pid ... try as root?`) без root отражает ограничение прав доступа, а не завершение процесса.

---

## 4. Честная оценка: что показал эксперимент и пригодна ли методика

1. **Это единичный A/B-прогон без статистического теста.** Он не доказывает устойчивую экономию памяти и не позволяет обобщать эффект на рабочую нагрузку уровня `load_normal_3`.
2. **Критическая методическая находка — нестационарность 2-минутного окна «до».** Между выборками `08` и `12` окна «до» (ещё **до** закрытия Chrome) из топ-10 исчезли два процесса `node` (ранее 227–334 MB каждый), `vm.swapusage` упал с `704.06 MB` до `483.75 MB`, а `loadavg` (1 мин) снижался от `1.91` до `0.99`. Если наивно сравнить медианы swap «до» (`704.06 MB`) и «после» (`467.75 MB`), можно ошибочно приписать закрытию Chrome снижение swap на `236 MB`, хотя ~`220 MB` этого падения произошло **до** действия, а после закрытия Chrome swap уменьшился лишь с `483.75 MB` до `467.75 MB` (−16 MB).
3. **Наблюдаемый эффект после закрытия Chrome (с учётом фона):**
   - `Pages free` вырос сразу после закрытия до `1536–1652 MiB` (первые ~100 с), а затем стабилизировался около `1050–1089 MiB` (медиана `1069.28 MiB` против `622.66 MiB` «до», и против `297.77 MiB` в последней точке «до»).
   - `sys_footprint` между точкой непосредственно перед закрытием (`11913 MB`, когда оба `node` уже отсутствовали) и финалом (`10914 MB`) снизился на **999 MB** (в т. ч. `sys_unwired` на −1158 MB), что сопоставимо с наблюдаемым объёмом процессов Chrome (~850–950 MB в top-30 до закрытия). Однако за те же 10 минут выросли `WindowServer` (467M → 603M) и `T3 Code (Beta) Helper [2365]` (266M → 533M), поэтому даже эта разница отражает совместный эффект закрытия Chrome и фоновой динамики других процессов.
   - `kern.memorystatus_vm_pressure_level` остался `1` (normal) на всём протяжении; `kern.memorystatus_level` изменился незначительно (медиана `76%` → `78%`, а точечный `memory_pressure -Q` остался `78%` → `78%`).
4. **Пригодность методики:**
   - **Механика сбора и безопасного действия пригодна:** штатный `osascript ... quit` с таймаутом 30 с отработал чисто за 1.33 с; 10-минутная серия `sysctl`/`vm_stat`/`top` и точечный `footprint --sysFootprint` воспроизводимо фиксируют изменения без root.
   - **Длительность и критерий старта окна «до» требуют доработки:** 2-минутное окно без проверки стационарности (тренда `swap`, `loadavg` и завершения фоновых процессов) искажает медиану «до». Сравнивать нужно не только медианы, но и траекторию вокруг точки действия, а также фиксировать `sys_footprint` на всём ряду или минимум в 3 точках (старт «до», непосредственно перед действием, конец «после»).

---

## 5. Ограничения и требования к следующему эксперименту

Ограничения данного прогона:
1. Исходная нагрузка не соответствовала `load_normal_3`: отсутствовали IDE (`Cursor`/`Code`) и `OrbStack`, давление было `1` (normal), а не `2` (warn).
2. Окно «до» было нестационарным (`swap` и `loadavg` падали из-за завершения посторонних процессов `node` до закрытия Chrome).
3. Проведён один прогон без повторов и без статистического теста.
4. `sys_footprint` снят только в двух точках; `footprint <pid>` выполнялся без root (`WindowServer` недоступен).
5. Имена процессов в `top` обрезаны до 16 символов; аргументы, пути и имя пользователя не записывались.

Что нужно для следующего эксперимента:
1. Выполнить precheck при сопоставимой рабочей нагрузке (IDE + Chrome + OrbStack + T3 Code, `pressure level = 2` или воспроизводимый профиль рабочей нагрузки).
2. Увеличить окно «до» до 5–10 минут (или ввести автоматический гейт стационарности: не выполнять действие, пока `swap` или `loadavg` активно падают/растут).
3. Снимать `footprint --sysFootprint` чаще (например, каждые 60 с в обоих окнах), чтобы получить ряд, а не две точки.
4. Провести минимум несколько независимых повторов (в разные дни/сессии), прежде чем оценивать устойчивую экономию памяти или включать действие в политику допуска LOCAL_AI.

эксперимент выполнен

### Выполненные команды (без root)

- Precheck: `date -u '+%Y-%m-%dT%H:%M:%SZ'`; `uptime`; `osascript -e 'tell application "System Events" to get name of every application process whose background only is false'`; `osascript -e 'application "Google Chrome" is running'`; `top -l 1 -o mem -stats pid,command,mem,cpu -n 40`.
- Серия «до» (13 × с шагом 10 с, 2 мин): `uptime`; `sysctl kern.memorystatus_level kern.memorystatus_vm_pressure_level vm.swapusage hw.memsize_usable vm.loadavg`; `vm_stat`; `top -l 1 -o mem -stats pid,command,mem,cpu -n 30`.
- Точечный снимок «до» и финальный снимок: `osascript -e 'tell application "System Events" to get name of every application process whose background only is false'`; `osascript -e 'application "Google Chrome" is running'`; `memory_pressure -Q`; `footprint --sysFootprint`; `top -l 1 -o mem -stats pid,command,mem,cpu -n 6`; `footprint <pid>` для 6 крупнейших PID без root.
- Действие: `osascript -e 'tell application "Google Chrome" to quit'`; контроль завершения через `osascript -e 'application "Google Chrome" is running'` и `ps -Ao ucomm=` (только подсчёт совпадений, без аргументов и путей).
- Контрольная серия «после» (61 × с шагом 10 с, 10 мин): `uptime`; `sysctl kern.memorystatus_level kern.memorystatus_vm_pressure_level vm.swapusage hw.memsize_usable vm.loadavg`; `vm_stat`; `top -l 1 -o mem -stats pid,command,mem,cpu -n 30`.

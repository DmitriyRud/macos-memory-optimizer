# Замер при «обычной» нагрузке (load_normal) — read-only

Дата: 18.12.2026. Режим: только чтение, без `sudo`, без изменений служб/процессов, без запуска LLM. Протокол повторяет § 1.2 из `docs/research/baseline/REPORT.md`.

> **Главная оговорка:** нагрузка в окне оказалась **низкой** и **не отражает обычную работу** с браузером, IDE и Docker/OrbStack. Ни браузер, ни IDE, ни Docker/OrbStack запущены не были (см. § 1). Load avg (1 мин) медиана 1.36 < 2. Нагрузка не создавалась искусственно.

## 1. Условия

- Окно серии: `2026-12-18T13:31:02Z` – `13:42:04Z`, 73 выборки (`00`–`72`), шаг ≈ 9–10 с, длительность 662 с. Uptime ≈ 2 ч 47 мин.
- Приложения с окнами на старте (`System Events`, только имена): **Finder, T3 Code (Beta), Terminal, TextEdit** (`raw/apps_by_name_start.txt`).
- Footprint приложений на старте (`raw/apps_footprint_start.txt`): T3 Code (Beta) главный процесс 356 MB, Finder 71 MB, TextEdit 60 MB; Terminal завершился до запроса.
- Не обнаружены (`pgrep`): Safari/Chrome/Firefox/Arc, VS Code/Cursor/Xcode/JetBrains, Docker, OrbStack. Найдены только фоновые агенты Safari (закладки, LaunchAgent) без окон.
- Фоновые CLI: несколько `node` и `claude` (среда агента). В ходе окна появился **Telegram** (156 MB по `top`).
- 5 крупнейших собственных процессов по footprint на старте (`raw/footprint_top5_start.txt`): T3 Code Helper 585 MB, T3 Code 357 MB, node 334 MB, T3 Code Renderer 300 MB, node 225 MB.

| До / после | Время (UTC) | Load avg 1/5/15 | Процессов | Swap used |
|---|---|---|---:|---:|
| Начало | 13:31:02 | 1.50 / 1.44 / 1.38 | 626 (`ps`) | 0.00 MB |
| Конец | 13:42:40 | 2.27 / 1.56 / 1.42 | 623 (`ps`) | 0.00 MB |

## 2. Медианы и разброс (n = 73)

| Метрика | Min | Q1 | Медиана | Q3 | Max |
|---|---:|---:|---:|---:|---:|
| `vm.loadavg` 1 мин | 1.00 | 1.16 | **1.36** | 1.58 | 2.07 |
| `vm.loadavg` 5 мин | 1.24 | 1.33 | **1.43** | 1.53 | 1.61 |
| `vm.loadavg` 15 мин | 1.32 | 1.36 | **1.39** | 1.42 | 1.45 |
| `kern.memorystatus_vm_pressure_level` | 1 | 1 | **1** (normal) | 1 | 1 |
| `kern.memorystatus_level` (%) | 78 | 80 | **81** | 82 | 82 |
| `vm.swapusage` used (MB) | 0 | 0 | **0** | 0 | 0 |
| `Pages free` (MiB) | 864.3 | 1898.0 | **2326.5** | 2742.6 | 2784.4 |
| `Pages active` (MiB) | 4515.9 | 4715.0 | **4932.1** | 5280.9 | 5887.9 |
| `Pages inactive` (MiB) | 3900.2 | 3960.4 | **3960.8** | 4030.5 | 4540.1 |
| `Pages speculative` (MiB) | 1222.2 | 1324.9 | **1460.8** | 1462.0 | 1504.5 |
| `Pages wired down` (MiB) | 1975.6 | 2026.1 | **2229.6** | 2346.7 | 2707.2 |
| `Pages occupied by compressor` (MiB) | 644.7 | 654.8 | **654.9** | 676.4 | 680.1 |
| Процессов (`top`) | 614 | 614 | **623** | 626 | 653 |

`sys_footprint` (`footprint --sysFootprint`, только 2 точки, квартили не считаются): начало **9332 MB** (wired 2080, unwired 6433), конец **9195 MB** (wired 2368, unwired 6008).
`memory_pressure -Q`: 82% в начале, 80% в конце (совпадает с диапазоном `memorystatus_level`).
Счётчики за окно: Compressions Δ = 0, Swapouts Δ = 0, Pageouts Δ = 0, Decompressions Δ = 5449.

## 3. Сравнение со спокойным baseline (медианы)

| Метрика | Baseline (n=62) | load_normal (n=73) | Δ |
|---|---:|---:|---:|
| Load avg 1 мин | 1.08 | 1.36 | +0.28 |
| Pressure level | 1 | 1 | 0 |
| memorystatus_level | 83% | 81% | −2 п.п. |
| Swap used | 0 | 0 | 0 |
| Pages free | 4551.7 MiB | 2326.5 MiB | −2225 MiB |
| Pages wired | 1798.6 MiB | 2229.6 MiB | +431 MiB |
| Compressor | 741.4 MiB | 654.9 MiB | −86 MiB |
| sys_footprint | 8429 MB (начало), 7852 MB (конец): 2 точки, не медиана | 9195–9332 MB | ≈ +0.9…+1.3 GiB (по началу +0.88, по концу +1.31 GiB) (относительно непроверенного baseline-значения, см. SUMMARY.md, пункт 2) |

## 4. Что можно и нельзя заключить

**Можно:**
- При этом наборе (T3 Code, Terminal, TextEdit, Finder, Telegram, агентские `node`/`claude`) давление остаётся `normal`, swap = 0, компрессии за окно нет. Оптимизация памяти для такого профиля не нужна.
- Free-память ниже, чем в baseline (≈ 2.3 против 4.6 GiB). Освободившаяся память ушла в основном в active/inactive/speculative и wired, а не в компрессор. `memorystatus_level` при этом изменился всего на 2 п.п.: при нормальном давлении малое значение free само по себе не говорит о нехватке.
- Инвариант `memory_pressure -Q ≈ kern.memorystatus_level` снова подтверждён.

**Нельзя:**
- Считать этот замер профилем «обычной работы». Браузера, IDE и Docker/OrbStack не было, load avg < 2 большую часть окна.
- Оценивать по нему запас памяти для локальных LLM или поведение под давлением.
- Сравнивать `sys_footprint` статистически: есть только 2 точки.

## 5. Ограничения

1. Заявленные приложения (браузер, IDE, Docker/OrbStack) в окне **не работали**. Замер нужно повторить, когда они действительно открыты и используются.
2. Эффект наблюдателя: T3 Code и агентские `node` дают ≈ 1.76 GiB (1801 МБ) footprint (585 + 357 + 300 + 334 + 225 MB на старте).
3. Telegram запустился во время окна: появился в выборке `23`. Минимум `Pages free` 864 MiB — в выборке `12`. Пик load avg 2.07 — в выборке `15` (≈ 2,5 мин от начала окна). Серия нестационарна.
4. Список top‑5 на конце отличается от стартового: `node` 71926 выпал, вошёл T3 Code 2363.
5. `top -l 1` округляет MEM и обрезает имена до 16 символов. `%CPU` из одной выборки недостоверен.
6. Список приложений получен через `System Events`: только процессы с окнами, без фоновых.

---

отчёт создан

### Выполненные команды (без root)
- Серия 73 × (шаг ~10 с): `uptime`; `sysctl kern.memorystatus_level kern.memorystatus_vm_pressure_level vm.swapusage hw.memsize_usable vm.loadavg`; `vm_stat`; `top -l 1 -o mem -stats pid,command,mem,cpu -n 30` → `raw/series_10s.txt`
- Начало и конец: `memory_pressure -Q`, `footprint --sysFootprint`, `footprint <pid>` × 5 (строки Footprint/TOTAL), `uptime`, `sysctl vm.swapusage vm.loadavg`, `ps -A -o pid= | wc -l` → `raw/memory_pressure_Q_*.txt`, `raw/footprint_sysFootprint_*.txt`, `raw/footprint_top5_*.txt`, `raw/conditions_*.txt`
- Начало: `osascript -e 'tell application "System Events" to get name of every application process whose background only is false'` → `raw/apps_by_name_start.txt`; `footprint <имя приложения>` → `raw/apps_footprint_start.txt`
- `top -l 1 -o mem -stats pid,command,mem,user -n 15/40` (выбор top‑5 собственных, вывод не сохранялся); `pgrep -il` по именам браузеров/IDE/Docker (только подсчёт имён)
- Не выполнялись: `sudo`, kill, purge, launchctl, pluginkit, запуск моделей.

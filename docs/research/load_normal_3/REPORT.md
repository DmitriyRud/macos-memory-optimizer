# Повторный замер при обычной нагрузке (`load_normal_3`) — read-only

Дата: 18.12.2026. Режим: только чтение, без `sudo`, без изменений процессов и служб, без запуска приложений или моделей.

## 1. Precheck и условия серии

Precheck выполнен в `2026-12-18T13:50:16Z`–`13:50:17Z`; полный вывод сохранён в [`raw/precheck.txt`](raw/precheck.txt).

| Проверка | Результат |
|---|---|
| IDE | **есть:** `Cursor`, `Code` |
| Браузер | **есть:** `Google Chrome` |
| Docker/OrbStack | **есть:** `OrbStack` |
| T3 Code | **есть:** `T3 Code (Beta)` |
| `load avg` за 1 мин | **4.40**, условие `>= 2` выполнено |

Открытые приложения по именам на precheck: `Finder`, `T3 Code (Beta)`, `OrbStack`, `Google Chrome`, `Ollama`, `Code`, `Cursor`, `Activity Monitor`.

Серию не запускал до выполнения precheck и приложения сам не открывал. Все условия протокола выполнены.

## 2. Окно и сырые данные

Полное окно: `2026-12-18T14:02:27Z`–`2026-12-18T14:12:27Z`, 61 выборка (`00`–`60`), шаг 10 с, длительность 600 с. В каждой выборке выполнены `uptime`, требуемый `sysctl`, `vm_stat` и `top -l 1 -o mem -stats pid,command,mem,cpu -n 30`.

- Стартовый снимок: [`raw/start_snapshot.txt`](raw/start_snapshot.txt), `2026-12-18T14:02:14Z`.
- Серия: [`raw/series_10s.txt`](raw/series_10s.txt).
- Конечный снимок: [`raw/end_snapshot.txt`](raw/end_snapshot.txt), `2026-12-18T14:12:38Z`.

На старте окна открытые приложения: `Finder`, `T3 Code (Beta)`, `OrbStack`, `Google Chrome`, `Ollama`, `Code`, `Cursor`, `Activity Monitor`, `firefox`, `uTorrent Web`.

В конце окна: `Finder`, `T3 Code (Beta)`, `OrbStack`, `Google Chrome`, `Ollama`, `Code`, `Cursor`, `Activity Monitor`, `uTorrent Web`, `Commander One`, `VLC`, `firefox`.

Требуемые IDE, браузер, OrbStack и T3 Code присутствовали и в начале, и в конце окна. Состав приложений менялся: `firefox` и `uTorrent Web` появились к старту окна относительно precheck; к концу также были `Commander One` и `VLC`.

## 3. Медианы и разброс серии

Для 61 выборки указаны `min`, Q1, медиана, Q3 и `max`. `Pages free` пересчитан из страниц `vm_stat` при размере страницы 16 KiB в MiB. `sys_footprint` снят только в двух точках (`footprint --sysFootprint`), поэтому квартили для него не рассчитывались; приведены минимум, медиана двух точек и максимум.

| Метрика | n | Min | Q1 | Медиана | Q3 | Max |
|---|---:|---:|---:|---:|---:|---:|
| `kern.memorystatus_vm_pressure_level` | 61 | 2 | 2 | **2** | 2 | 2 |
| `kern.memorystatus_level` (%) | 61 | 34 | 37 | **39** | 41 | 49 |
| `vm.swapusage` used (MB) | 61 | 1242.69 | 1242.69 | **1330.69** | 1352.25 | 1496.69 |
| `vm.loadavg` (1 мин) | 61 | 2.07 | 3.22 | **3.74** | 4.12 | 5.20 |
| `Pages free` (MiB) | 61 | 57.50 | 60.52 | **70.59** | 93.69 | 640.11 |
| `sys_footprint` (MB; 2 точки) | 2 | 21688 | — | **22552** | — | 23416 |

Точечные значения `sys_footprint`:

- начало: `23416 MB` (`sys_wired 3219 MB`, `sys_unwired 19379 MB`);
- конец: `21688 MB` (`sys_wired 2462 MB`, `sys_unwired 18408 MB`).

`memory_pressure -Q` в начале показал `33%`, в конце `48%`. Это точечные значения и не заменяют ряд `kern.memorystatus_level` из 61 выборки.

Изменение накопительных счётчиков `vm_stat` за окно:

| Счётчик | Начало | Конец | Δ |
|---|---:|---:|---:|
| `Compressions` | 8 159 137 | 10 261 743 | +2 102 606 |
| `Decompressions` | 5 270 419 | 7 215 931 | +1 945 512 |
| `Pageins` | 2 177 596 | 2 456 020 | +278 424 |
| `Pageouts` | 70 439 | 223 942 | +153 503 |
| `Swapins` | 14 591 | 39 136 | +24 545 |
| `Swapouts` | 100 880 | 131 116 | +30 236 |

## 4. Крупнейшие процессы по `top` и точечный `footprint`

Снимки выполнены без root. В начале крупнейшими по колонке `MEM` были `OrbStack Helper` (1189 MB), `WindowServer` (706 MB), `Tor Browser GPU` (674 MB), `T3 Code (Beta) Helper` (564 MB), `Cursor Helper (Renderer)` (532 MB) и `firefox` (430 MB). `footprint` подтвердил соответственно 1189, недоступно, 673, 564, 532 и 433 MB физического footprint.

В конце крупнейшими были `OrbStack Helper` (1184 MB), `Cursor Helper (Renderer)` (528 MB), `WindowServer` (519 MB), `Cursor Helper (Plugin)` (399 MB), `Google Chrome Helper (Aperitif Renderer)` (372 MB) и `Code Helper (Renderer)` (354 MB). `footprint` подтвердил соответственно 1186, 528, недоступно, 399, 372 и 355 MB.

Для `WindowServer` PID присутствовал в обоих top-снимках, но `footprint` без root вернул `Unable to find pid`; завершение процесса не подтверждено, поэтому это отмечено как недоступный замер, а не как «завершился».

## 5. Сравнение с предыдущими замерами

| Метрика | Baseline, медиана (n=62) | `load_normal`, медиана (n=73) | `load_normal_2` | `load_normal_3`, медиана |
|---|---:|---:|---:|---:|
| Pressure level | 1 | 1 | не измерялся серией | **2** |
| `kern.memorystatus_level` | 83% | 81% | не измерялся серией | **39%** |
| Swap used | 0 MB | 0 MB | не измерялся серией | **1330.69 MB** |
| `vm.loadavg` (1 мин) | 1.08 | 1.36 | 1.80, точка precheck | **3.74** |
| `Pages free` | 4551.7 MiB | 2326.5 MiB | не измерялся серией | **70.59 MiB** |
| `sys_footprint` | 8429 MB (начало), 7852 MB (конец): 2 точки, не медиана | 9195–9332 MB, 2 точки | не измерялся | **21688–23416 MB, 2 точки** |

По наблюдавшимся значениям `load_normal_3` заметно отличается от baseline и `load_normal`: давление выше (`2` против `1`), swap ненулевой, медиана свободных страниц существенно ниже, а `load avg` выше. В отличие от `load_normal_2`, это полноценная серия с одновременным присутствием IDE, браузера, OrbStack и T3 Code.

## 6. Что можно и нельзя заключить

Можно заключить:

- В течение 10-минутного окна одновременно работали IDE (`Cursor`/`Code`), Google Chrome, OrbStack и T3 Code.
- На всех 61 выборках `kern.memorystatus_vm_pressure_level` был равен `2`; `kern.memorystatus_level` находился в диапазоне 34–49%, а swap был ненулевым на всём ряду.
- Наблюдаемая нагрузка существенно тяжелее двух предыдущих профилей: медиана `loadavg` 1 мин — 3.74, медиана `Pages free` — 70.59 MiB, медиана swap used — 1330.69 MB.
- За окно росли счётчики компрессии, pageout, swapin и swapout; это фиксирует активность VM в данном окне, но не устанавливает её причину.

Нельзя заключить:

- Нельзя по одному окну определить, какое приложение вызвало давление или рост swap; это может быть совместный эффект IDE, браузеров, OrbStack, фоновых приложений и самой измерительной среды.
- Нельзя утверждать, что требуется или безопасна конкретная оптимизация, `purge`, завершение процессов или изменение служб: такие действия не выполнялись и не проверялись.
- Нельзя оценить поведение под нагрузкой локальных LLM или других не запускавшихся программ.
- Для `sys_footprint` нельзя строить статистический разброс: есть только два точечных снимка.
- Недоступность `footprint` для `WindowServer` без root не означает, что процесс завершился.

## 7. Ограничения

1. Окно отражает конкретный 10-минутный срез, а не все варианты «обычной работы».
2. Состав открытых приложений менялся между precheck, началом и концом; `firefox`, `uTorrent Web`, `Commander One` и `VLC` не были частью исходного списка precheck.
3. `top -l 1` показывает округлённый `MEM` и обрезанные до 16 символов имена; `%CPU` из одиночного снимка не является длительной загрузкой.
4. `sys_footprint` измерен только в начале и конце; его нельзя сопоставлять с медианой полноценного ряда без оговорок.
5. `footprint` запускался без root; часть процессов, включая `WindowServer`, недоступна для индивидуального разбора.
6. Аргументы процессов, полные пути и имя пользователя не записывались; личные пути заменены на `<HOME>`.

отчёт создан

### Выполненные команды (без root)

- Precheck: `date -u '+%Y-%m-%dT%H:%M:%SZ'`; `uptime`; `top -l 1 -o mem -stats pid,command,mem,cpu -n 40`; `osascript -e 'tell application "System Events" to get name of every application process whose background only is false'`.
- Серия 61 × с шагом 10 с: `uptime`; `sysctl kern.memorystatus_level kern.memorystatus_vm_pressure_level vm.swapusage hw.memsize_usable vm.loadavg`; `vm_stat`; `top -l 1 -o mem -stats pid,command,mem,cpu -n 30`.
- Начало и конец: `memory_pressure -Q`; `footprint --sysFootprint`; `top -l 1 -o mem -stats pid,command,mem,cpu -n 6`; `footprint <pid>` для шести крупнейших PID без root; `osascript -e 'tell application "System Events" to get name of every application process whose background only is false'`.

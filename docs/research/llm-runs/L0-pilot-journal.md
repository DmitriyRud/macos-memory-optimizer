# Журнал пилотов L0 (пилоты 10–13), 2027-01-01

Автор записей: Dmitriy Rudakov. Записи сделаны по журналам прогонов `<HOME>/mmo-experiment-logs/` (вне репозитория, только чтение) и по описанию блоков, переданному при постановке задачи. Старые отчёты не менялись.

Класс данных (`evidence_class`) у всех четырёх записей — `advisory`: уровень L0, короткий запрос, пилотный прогон. Они **не калибруют оверхед** и **не дают `ALLOW`** ([protocol.md](protocol.md), категория 1).

Обозначения:
- **sys_footprint** — системный dirty footprint с учётом сжатых страниц и boot carveout, не занятая RAM.
- **пик процесса модели** — `peak_bytes` из журнала (`ri_lifetime_max_phys_footprint`-подобный пик процесса), в байтах и GiB.
- **дрейф available** — `delta_available_bytes` = `available_post_action_bytes` − `available_pre_action_bytes`.
- GiB = 2^30 байт; MiB = 2^20 байт.

## Сводная таблица

| Блок | Дата | Модель | Движок | Провайдер | ctx | batch | Outcome | Код выхода | reason | Пик sys_footprint | Пик процесса модели | Дрейф available |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| L0-pilot10 | 2027-01-01 | qwen3.5:4b | mlx 0.40.23 | не записан в журнале | 4096 | 1 | ok | не записан | — | 12.590 GiB (макс. по pre/post/tail; probe-окно без sys_footprint) | 4 794 716 096 B (4.465 GiB) | +165 593 088 B (+157.9 MiB) |
| L0-pilot11 | 2027-01-01 | qwen3.5:4b | mlx 0.40.23 | не записан в журнале | 4096 | 1 | ok | 0 | — | 17.105 GiB (макс. probe); 12.962 GiB (макс. pre/post/tail) | 4 798 353 320 B (4.469 GiB) | +36 732 928 B (+35.0 MiB) |
| L0-pilot12 | 2027-01-01 | qwen3.5:4b | mlx (не записан) | не записан в журнале | 4096 | 1 | env_invalid | не записан | level_mismatch | нет данных | нет данных | нет данных |
| L0-pilot13 | 2027-01-01 | qwen3.5:4b | mlx 0.40.23 | не записан в журнале | 4096 | 1 | ok | не записан | — | 16.902 GiB (макс. probe); 13.061 GiB (макс. pre/post/tail) | 4 792 111 040 B (4.463 GiB) | −95 928 320 B (−91.5 MiB) |

Источники:
- pilot10: `L0-pilot10-L0-4096-short-20270101T091207Z-6e6f6825.json`
- pilot11: `L0-pilot11-L0-4096-short-20270101T104255Z-9d5b4e00.json`, `L0-pilot11-console.log` (`EXIT=0`)
- pilot12: `L0-pilot12-L0-4096-short-20270101T112847Z-9d91b413.json`
- pilot13: `L0-pilot13-L0-4096-short-20270101T113303Z-60c36e65.json`

## Записи по блокам

### L0-pilot10

- **Дата, блок:** 2027-01-01, `L0-pilot10`, уровень L0, probe `4096-short`.
- **Модель, движок:** qwen3.5:4b, mlx 0.40.23, batch 1, keep_alive 0, ctx 4096 (observed 4096).
- **Провайдер:** в журнале не записан.
- **Outcome:** `ok`; **код выхода:** не записан (консольного лога для пилота нет); **reason:** null.
- **Пик sys_footprint:** 12.590 GiB (13 518 241 792 B), максимум по pre/post/tail-выборкам. Пилот 10 не снимал sys_footprint в probe-окне, поэтому пик probe-окна не определён. Системный dirty footprint с учётом сжатых страниц и boot carveout, не занятая RAM.
- **Пик процесса модели:** 4 794 716 096 B (4.465 GiB).
- **Дрейф available:** pre 4 653 498 368 B → post 4 819 091 456 B; Δ = +165 593 088 B (+157.9 MiB).
- **Прочее:** ttft_cold 3.11 s, load 2.62 s, prompt_eval_count 194, eval_count 32, swap 0, swapouts 0, уровень давления 1.
- **Отклонения:**
  - Фоновые приложения открыты на старте: VS Code, T3 Code, Chrome, OrbStack.
  - Сжатие на +1,02 и +2,16 с не атрибутировано процессу; связь с процессом модели не установлена.

### L0-pilot11

- **Дата, блок:** 2027-01-01, `L0-pilot11`, уровень L0, probe `4096-short`.
- **Модель, движок:** qwen3.5:4b, mlx 0.40.23, batch 1, keep_alive 0, ctx 4096 (observed 4096).
- **Провайдер:** в журнале не записан.
- **Outcome:** `ok`; **код выхода:** 0 (`L0-pilot11-console.log`: `Итог: ok (без замечаний)`, `EXIT=0`); **reason:** null.
- **Пик sys_footprint:** 17.105 GiB (18 366 857 216 B) — максимум probe-окна (2,75 s); 12.962 GiB (13 917 749 248 B) — максимум pre/post/tail. Системный dirty footprint с учётом сжатых страниц и boot carveout, не занятая RAM.
- **Пик процесса модели:** 4 798 353 320 B (4.469 GiB).
- **Дрейф available:** pre 3 986 915 328 B → post 4 023 648 256 B; Δ = +36 732 928 B (+35.0 MiB).
- **Прочее:** ttft_cold 2.92 s, load 2.42 s, prompt_eval_count 197, eval_count 32, swap 0, swapouts 0, уровень давления 1.
- **Отклонения:**
  - Фоновые приложения открыты на старте: VS Code, T3 Code, Chrome, OrbStack.

### L0-pilot12

- **Дата, блок:** 2027-01-01, `L0-pilot12`, уровень L0, probe `4096-short`.
- **Модель, движок:** qwen3.5:4b, mlx (версия движка в журнале null), batch 1, ctx 4096 (observed null).
- **Провайдер:** в журнале не записан.
- **Outcome:** `env_invalid`; **reason:** `level_mismatch`; **код выхода:** не записан. Прогон не дал замеров: пре- и пост-фазы, sys_footprint и пик процесса пустые (`phases: {}`).
- **Пик sys_footprint, пик процесса, дрейф available:** нет данных.
- **Отклонения:**
  - Приложения закрыты вручную по инструкции. Эта инструкция была ошибочной для L0: для L0 приложения должны быть открыты. Несоответствие уровня стало причиной `level_mismatch`.
  - Запись сохранена как `env_invalid` и не используется для сравнения.

### L0-pilot13

- **Дата, блок:** 2027-01-01, `L0-pilot13`, уровень L0, probe `4096-short`.
- **Модель, движок:** qwen3.5:4b, mlx 0.40.23 (из JSON-полей `model` и `engine`).
- **Токены пробы:** prompt_eval_count 195, eval_count 32 (из JSON).
- **Провайдер:** в журнале не записан.
- **ctx 4096, batch 1, keep_alive 0.**
- **Outcome:** `ok` (по JSON); **код выхода:** не записан (консольного лога нет); **reason:** null.
- **Пик sys_footprint:** 16.902 GiB (18 148 753 408 B) — максимум probe-окна (2,97 s); 13.061 GiB (14 023 655 424 B) — максимум pre/post/tail. Системный dirty footprint с учётом сжатых страниц и boot carveout, не занятая RAM.
- **Пик процесса модели:** 4 792 111 040 B (4.463 GiB).
- **Дрейф available:** pre 3 941 351 424 B → post 3 845 423 104 B; Δ = −95 928 320 B (−91.5 MiB).
- **Прочее:** ttft_cold 3.22 s, load 2.72 s, swap 0, swapouts 0, уровень давления 1.
- **Отклонения:**
  - gemini-4-neon была моделью делегата, который запускал пробу, а не моделью пробы.

## Блок 1 (2027-01-01): L0 → L1 → L3 → L2

Порядок по протоколу ([2026-12-29-optimization-effect-protocol-DRAFT.md](2026-12-29-optimization-effect-protocol-DRAFT.md), §5.1, сессия 1): `L0 → L1 → L3 → L2`. Фактический порядок по стампам в именах файлов совпадает: L0 `120714Z`, L1 `121954Z`–`124150Z`, L3 `125527Z`, L2 `134041Z` (UTC).

- **L1 запускался четыре раза.** Три первые попытки — `env_invalid`, четвёртая — `ok`. Все четыре зафиксированы, ни одна не удалена. Для сравнения используется только четвёртая попытка, остальные помечены как неуспешные (протокол: `env_invalid` не используется в причинном анализе).
- **Ручной повтор L1:** в логах такого поля и пометки нет (просмотрены JSON и JSONL блока 1). Факт ручного повтора взят из постановки задачи.
- Класс данных (`evidence_class`) — `advisory` у всех семи файлов. Блок одиночный: выводов об эффекте закрытия приложений не делается.
- Поле `admit_decision_pre` = **null во всех семи файлах блока 1** и во всех строках JSONL блока 1. Это факт из логов, не пропуск.
- Стартовое `available` различается между блоками (конфаундинг): L0 5,218 GiB; L1 (ok) 5,115 GiB; L3 5,224 GiB; L2 4,046 GiB. Начало L2 ниже остальных примерно на 1,2 GiB.
- Версия скрипта различается (конфаундинг): `script_sha256` `f0fafaae…` у L0 и у L1-попытки 2; `eaad2096…` у L1-попыток 3–4, L3 и L2. У L1-попытки 1 хеша нет.

### Сводная таблица блока 1

| Прогон (стамп) | Уровень | closed_apps | Outcome | reason / refusal_code | admit_decision_pre | Пик sys_footprint: probe / pre-post-tail | Пик процесса модели | delta_available (post − pre) | Проб |
|---|---|---|---|---|---|---|---|---|---|
| L0-block1 (120714Z) | L0 | пусто | ok | null / null | null | 17,003 GiB / 13,442 GiB | 4 775 940 080 B (4,448 GiB) | −47 611 904 B (−45,4 MiB) | 1 |
| L1, попытка 1 (121954Z) | L1 | browser | env_invalid | level_mismatch / null | null | нет данных | нет данных | нет данных | 0 |
| L1, попытка 2 (122314Z) | L1 | browser | env_invalid | action_not_completed / null | null | нет / 13,097 GiB (только pre) | нет данных | нет данных (post отсутствует) | 0 |
| L1, попытка 3 (123215Z) | L1 | browser | env_invalid | action_not_completed / null | null | нет / 13,079 GiB (только pre) | нет данных | нет данных (post отсутствует) | 0 |
| **L1, попытка 4 (124150Z), повтор** | L1 | browser | ok | null / null | null | 15,212 GiB / 12,666 GiB | 4 783 116 224 B (4,455 GiB) | +1 865 400 320 B (+1779,0 MiB) | 1 |
| L3-block1 (125527Z) | L3 | browser, ide, orbstack | ok | null / null | null | 13,014 GiB / 12,881 GiB | 4 797 304 720 B (4,468 GiB) | +3 500 998 656 B (+3338,8 MiB) | 1 |
| L2-block1 (134041Z) | L2 | browser, ide | ok | null / null | null | 13,307 GiB / 12,439 GiB | 4 794 388 392 B (4,465 GiB) | +4 071 620 608 B (+3883,0 MiB) | 1 |

Обозначения: «probe» — максимум по `sys_footprint_probe_samples`; «pre-post-tail» — максимум по `sys_footprint_pre/post/pre_tail/post_tail_samples`. «Проб» — число проб в probe-фазе (проба выполнялась только в прогонах с `outcome = ok`). Провайдер в журнале блока 1 не записан, код выхода не записан (консольного лога блока 1 нет).

Источники (JSON, относительные имена; все с префиксом `L*-block1-`): `L0-block1-L0-4096-short-20270101T120714Z-9f9a67a3.json`; `L1-block1-L1-4096-short-20270101T121954Z-5eb1703c.json`; `…T122314Z-ca114c8b.json`; `…T123215Z-dff137e5.json`; `…T124150Z-e1ea582b.json`; `L3-block1-L3-4096-short-20270101T125527Z-6826b0c9.json`; `L2-block1-L2-4096-short-20270101T134041Z-638854c5.json`. Проверены также парные `.jsonl`.

### Записи по прогонам блока 1

#### L0-block1 (стамп 120714Z)
- Модель, движок: qwen3.5:4b, mlx 0.40.23, batch 1, keep_alive 0, ctx 4096 (observed 4096), probe `4096-short`.
- closed_apps: пусто; action: none (фаза `action` — 60,0 s без закрытий).
- Outcome `ok`; reason null; refusal_code null; `interrupt_reason` null.
- admit_decision_pre: null.
- sys_footprint: probe — 18 256 756 736 B (17,003 GiB), замеров 12; pre/post/tail — максимум 14 433 648 640 B (13,442 GiB).
- Пик процесса модели: `peak_bytes` 4 775 940 080 B (4,448 GiB), на 2,611 s probe.
- available: pre 5 602 623 488 B → post 5 555 011 584 B; delta −47 611 904 B (−45,4 MiB).
- Проб: 1 (probe-фаза 14 замеров available).
- Токены и время: prompt_eval_count 191, eval_count 32, ttft_cold 2,63 s, load 2,21 s; unload_confirmed true; swap 0; давление 1.
- Отклонения: нет; ошибок в JSON нет.

#### L1, попытка 1 (стамп 121954Z)
- closed_apps: browser; action: close.
- Outcome `env_invalid`; reason `level_mismatch`; refusal_code null. Причина `level_mismatch` в JSON не раскрыта.
- Фаз и замеров нет: `phases` пуст, `pre_attempts` пуст. Engine_version null, context_observed null, хеша скрипта нет.
- admit_decision_pre: null. Проб: 0.

#### L1, попытка 2 (стамп 122314Z)
- closed_apps: browser; action: close. В JSON нет `action_timeout_s` и `action_prompt`.
- Outcome `env_invalid`; reason `action_not_completed`; refusal_code null.
- Модель, движок: qwen3.5:4b, mlx 0.40.23; context_observed null; `script_sha256` `f0fafaae…`.
- pre: 181 замер, 179,9 s; available_pre_action 5 691 981 824 B (5,301 GiB).
- Фаза action: 121 замер, 120,0 s; `closed_apps_footprint` 1 356 367 392 B (1,263 GiB).
- Фаза post отсутствует: `available_post_action` null, delta null, peak null.
- sys_footprint: pre-максимум 14 062 452 736 B (13,097 GiB); probe нет.
- admit_decision_pre: null. Проб: 0.

#### L1, попытка 3 (стамп 123215Z)
- closed_apps: browser; action: close; `action_timeout_s` 300; `action_prompt` «Закройте штатно (Cmd+Q): browser. Ожидание до 300 с.».
- Outcome `env_invalid`; reason `action_not_completed`; refusal_code null.
- `script_sha256` `eaad2096…`; ctx observed null.
- pre: 181 замер, 179,9 s; available_pre_action 5 169 659 904 B (4,815 GiB).
- Фаза action: 301 замер, 300,0 s; `closed_apps_footprint` 1 418 037 584 B (1,321 GiB).
- Фаза post отсутствует; delta null; peak null.
- sys_footprint: pre-максимум 14 043 578 368 B (13,079 GiB); probe нет.
- admit_decision_pre: null. Проб: 0.

#### L1, попытка 4 (стамп 124150Z) — повтор, используется для сравнения
- closed_apps: browser; action: close; `action_timeout_s` 300; фаза action — 4,016 s (5 замеров).
- Модель, движок: qwen3.5:4b, mlx 0.40.23, batch 1, keep_alive 0, ctx 4096 (observed 4096), probe `4096-short`; `script_sha256` `eaad2096…`.
- Outcome `ok`; reason null; refusal_code null; `interrupt_reason` null.
- admit_decision_pre: null.
- available: pre 5 492 293 632 B → post 7 357 693 952 B; delta +1 865 400 320 B (+1779,0 MiB); `recovery_ratio` 1,315; `closed_apps_footprint` 1 418 840 280 B (1,321 GiB).
- sys_footprint: probe — 16 333 668 352 B (15,212 GiB), замеров 10; pre/post/tail — 13 600 030 720 B (12,666 GiB).
- Пик процесса модели: `peak_bytes` 4 783 116 224 B (4,455 GiB), на 2,338 s probe.
- Проб: 1 (probe-фаза 12 замеров available).
- Токены и время: prompt_eval_count 191, eval_count 32, ttft_cold 2,22 s, load 1,82 s; unload_confirmed true; swap 0; давление 1.

#### L3-block1 (стамп 125527Z)
- closed_apps: browser, ide, orbstack; action: close; `action_timeout_s` 300.
- Модель, движок: qwen3.5:4b, mlx 0.40.23, batch 1, keep_alive 0, ctx 4096 (observed 4096), probe `4096-short`; `script_sha256` `eaad2096…`.
- Outcome `ok`; reason null; refusal_code null.
- admit_decision_pre: null.
- available: pre 5 609 635 840 B → post 9 110 634 496 B; delta +3 500 998 656 B (+3338,8 MiB); `recovery_ratio` 1,067; `closed_apps_footprint` 3 280 750 704 B (3,055 GiB).
- Фаза action: 14 замеров, 13,006 s.
- sys_footprint: probe — 13 973 323 776 B (13,014 GiB), замеров 9; pre/post/tail — 13 830 717 440 B (12,881 GiB).
- Пик процесса модели: `peak_bytes` 4 797 304 720 B (4,468 GiB), на 1,579 s probe.
- Проб: 1 (probe-фаза 11 замеров available).
- Токены и время: prompt_eval_count 196, eval_count 32, ttft_cold 1,67 s, load 1,22 s; unload_confirmed true; swap 0; давление 1.

#### L2-block1 (стамп 134041Z)
- closed_apps: browser, ide; action: close; `action_timeout_s` 300.
- Модель, движок: qwen3.5:4b, mlx 0.40.23, batch 1, keep_alive 0, ctx 4096 (observed 4096), probe `4096-short`; `script_sha256` `eaad2096…`.
- Outcome `ok`; reason null; refusal_code null.
- admit_decision_pre: null.
- available: pre 4 344 676 352 B → post 8 416 296 960 B; delta +4 071 620 608 B (+3883,0 MiB); `recovery_ratio` 1,675; `closed_apps_footprint` 2 431 309 864 B (2,264 GiB).
- Фаза action: 10 замеров, 9,018 s.
- sys_footprint: probe — 14 287 896 576 B (13,307 GiB), замеров 10; pre/post/tail — 13 356 761 088 B (12,439 GiB).
- Пик процесса модели: `peak_bytes` 4 794 388 392 B (4,465 GiB), на 1,925 s probe.
- Проб: 1 (probe-фаза 12 замеров available).
- Токены и время: prompt_eval_count 194, eval_count 32, ttft_cold 1,87 s, load 1,41 s; unload_confirmed true; swap 0; давление 1.

### Что не найдено в логах блока 1

- Провайдер: поля нет ни в одном файле блока 1.
- Код выхода: не записан; консольного лога блока 1 нет. Файл `L0-block1-stdout.txt` по правилам задачи не читался и не использовался как основа записи.
- Версия движка и хеш скрипта у L1-попытки 1: null и отсутствуют.
- Фаза post, `available_post_action`, `delta_available` и `peak_bytes` у L1-попыток 2 и 3: отсутствуют (прогон остановлен на `action_not_completed`).
- Причина `level_mismatch` у L1-попытки 1 в логах не раскрыта.
- Пометка ручного повтора L1 в логах отсутствует (см. выше).
- `refusal_code` и `admit_decision_pre` — null во всех файлах блока 1; это значения, а не пропуски.

## Что не сделано

- Поля «провайдер», «код выхода» и «версия движка» там, где журнал их не содержит, оставлены пустыми или помечены «не записан»; значения не подставлялись.
- Сырые `.jsonl` не разбирались; записи опираются на JSON-журналы и консольный лог пилота 11.
- Эта запись не калибрует оверхед `mmo` и не меняет `evidence_class`.

# Открытые задачи: расширенная справочная оценка LLM

## 1. Статус

Обновлено 27.12.2026.

| Пункт | Статус |
|---|---|
| A. Замеры оверхеда движка | Частично: `qwen3.5:4b` измерена и читается кодом (2176 MiB, контекст 4096, batch 1); `qwen3.5:9b` не запускалась |
| B. `iogpu.wired_limit_mb` | Выполнено: `sysctl` не нужен, лимит читается из Metal без `sudo` |
| C. Проверка матрицы на реальных моделях | Выполнено 27.12.2026 для размеров; статусы со снимком памяти проверены только тестами на фикстурах, на живой системе — нет |
| D. Публичная документация | Выполнено: `estimate`, `admit` и `matrix` описаны в README и `CLI-Specification.md` |
| E. KV-кэш из заголовка GGUF | Выполнено в коде и на синтетических файлах; на реальных файлах GGUF не проверялось |

Реализовано в коммите `0917f55` (`feat(mmo): расширенная справочная оценка LLM (safetensors, KV, матрица)`):
- чтение заголовков `.safetensors` без загрузки весов, поддержка шардов (`model.safetensors.index.json`);
- разделение весов по ролям (`text_decoder`, `vision`, `host_tables`, `drafter_mtp`, `other`) и отдельный учёт `active_params` для MoE;
- расчёт KV-кэша: GQA, MLA, sliding window, рекуррентные/`linear_attention` слои как `O(1)`-состояние;
- матрица «квантование × контекст» (`bf16`/`8bit`/`6bit`/`4bit`/`3bit` × `8K`/`32K`/`128K`) с сопоставлением против снимка памяти `mmo` и `iogpu.wired_limit_mb`;
- калибровка оверхеда движка `calibrate_engine_overhead()` строго по измеренным замерам (без замеров — `UNKNOWN`).

Затронутые файлы:
- `src/mmo/llm_estimate.py`
- `tests/test_llm_estimate.py`

Добавлено 27.12.2026, до версии 0.2.0 (не закоммичено на момент записи):
- одно правило оверхеда для `estimate`, `admit` и `matrix` — `src/mmo/overhead.py`;
- чтение отчётов с контекстом и batch, отчёт `2026-12-26-calibration.json`;
- KV-кэш и предел контекста из заголовка GGUF — `src/mmo/gguf.py`, `num_ctx` из манифеста Ollama — `src/mmo/model_sources.py`;
- команда `mmo matrix` — `src/mmo/matrix.py`.

Проверено: 424 теста и 461 подтест (`pytest`, 27.12.2026) и линтер (`ruff`).

## 2. Задача A — замеры оверхеда движка (частично)

**Выполнено.** `qwen3.5:4b` измерена 26.12.2026: наибольший пик над весами и KV-кэшем — 2 280 718 200 байт, в коде 2176 MiB (`src/mmo/config.py`, отчёт [2026-12-26-calibration.md](2026-12-26-calibration.md)). Условия: контекст 4096, batch 1.

`calibrate_engine_overhead()` читает этот замер из [2026-12-26-calibration.json](2026-12-26-calibration.json): прежний отчёт написан таблицами и не переписывался. `mmo estimate`, `mmo admit` и `mmo matrix` берут оверхед по одному правилу (`docs/spec/CLI-Specification.md`), поэтому для `qwen3.5:4b` он одинаков — 2176 MiB. Замер действует только до контекста 4096 и batch 1; выше оверхед остаётся неизмеренным.

Пока оверхед модели не измерен, `mmo admit` не отвечает ALLOW (`UNKNOWN / ENGINE_OVERHEAD_UNCALIBRATED`). Поэтому для `qwen3.5:9b` ответ «можно» сейчас невозможен.

**Осталось:**
- прогнать `qwen3.5:9b` по протоколу `docs/research/llm-runs/protocol.md`;
- измерить `qwen3.5:4b` при контексте больше 4096 и batch больше 1;
- в каждом отчёте указать модель, движок, контекст (`ctx`) и batch: без них замер нельзя привязать к условиям, и он не используется для допуска;
- сохранить результаты в `docs/research/llm-runs/` в формате `.json`, `.jsonl` или `.md` (файлы `config.json`, `SOURCE.md` и скрытые файлы калибровкой игнорируются).

**Формат, который распознаёт `calibrate_engine_overhead()` (`src/mmo/llm_estimate.py`):**
- **Markdown**: строка с маркером `Накладные расходы движка [Измерено]: <число> <единица>` или `engine_overhead [MEASURED]: <число> <единица>` (`B`, `bytes`, `KB`, `KiB`, `MB`, `MiB`, `GB`, `GiB`). После числа — условия: `; модель=<имя:тег>; движок=<движок>; ctx=<токенов>; batch=<число>`. Строки с `[UNKNOWN]`, `не измерены`, `недоступно` пропускаются.
- **JSON / JSONL**: объект (или список, или `{"runs": [...]}`) без `"measured": false` и `"advisory": true`, с полями `model`, `engine`, `context_tokens` (или `ctx`) и `batch`, содержащий один из вариантов:
  - `engine_overhead: {"bytes": <int>, "provenance": "MEASURED" | "COMPUTED"}`;
  - `measured_overhead_bytes` или `engine_overhead_bytes` (целое `>= 0`, `provenance` не `UNKNOWN`/`ASSUMED`);
  - измеренный пик (`peak_footprint_bytes`, `measured_peak_bytes` или `delta_footprint_bytes`) вместе с `weights_plus_kv_bytes` (или `weights_bytes` + `kv_cache_bytes`) для вычисления разности.

Замер без модели, контекста или batch читается, но остаётся ориентиром: `engine_overhead_calibrated` не станет `true`, и `mmo admit` не ответит ALLOW. Готовый шаблон — в [protocol.md](protocol.md).

> Требует запуска моделей на машине владельца.

## 3. Задача B — `iogpu.wired_limit_mb` (выполнено)

**Выполнено.** При `iogpu.wired_limit_mb = 0` лимит берётся из Metal (`recommendedMaxWorkingSetSize`) без `sudo`; на этой машине 12124 MiB (11,84 GiB). Ручной `sysctl` не нужен. Ниже — исходная постановка.

На момент постановки на машине `iogpu.wired_limit_mb` равен `0` (системный default = `MTLDevice.recommendedMaxWorkingSetSize`), поэтому `parse_iogpu_wired_limit()` возвращает `UNKNOWN` и GPU-лимит в матрице не проверяется.

**Что требовалось:**
- решить, нужен ли ручной запуск `sysctl` с правами владельца для явного задания/проверки лимита.

> Менять системные настройки автоматически нельзя.

## 4. Задача C — интеграционная проверка матрицы на реальных моделях (выполнено для размеров)

**Выполнено 27.12.2026** на локальных манифестах Ollama, без запуска моделей:
- `estimate_model_memory()` для 4b и 9b при контексте 4096 и 32768 совпала со всеми значениями в `protocol.md`;
- `build_quant_context_matrix()` и `render_quant_context_matrix()` отработали для обеих моделей; лимит GPU 11,84 GiB применён.

После этого матрица получила команду `mmo matrix MODEL` (только расчёт, модель не запускается). Статусы «влезает», «на грани» и «не влезает» проверены тестами на фикстурах (`tests/test_matrix.py`).

**Не проверено:** статусы на живой системе. Проверить может владелец: `mmo matrix qwen3.5:4b` читает память и ничего не меняет.

Исходная постановка. Проверить работу расширенных функций (`estimate_model_memory()`, `build_quant_context_matrix()`, `render_quant_context_matrix()`) на реальных моделях, например `qwen3.5:4b` и `qwen3.5:9b`:
- исходные данные: `docs/research/llm-runs/qwen3.5-config/config.json`, `docs/research/llm-runs/qwen3.5-config/SOURCE.md`, справочные расчёты в `docs/research/llm-runs/protocol.md`;
- сверить опубликованные веса и KV-кэш с выводом функций;
- учесть, что сохранённый `config.json` снят с `qwen3.5:4b` (для `qwen3.5:9b` совпадают только параметры KV-кэша).

## 5. Задача D — обновить публичную документацию (выполнено)

**Выполнено.** Оценка описана в `README.md` («Will a local LLM fit?») и в `docs/spec/CLI-Specification.md` (разделы `estimate` и `admit`: safetensors, KV-кэш, лимит GPU, оверхед).

Матрица «квантование × контекст» доступна командой `mmo matrix` и описана там же (раздел `matrix`).

Исходная проверка (до появления `estimate` и `admit`) показывала, что модуль не задокументирован:
- `README.md` (строка 8): есть только общее упоминание локальной LLM (`LOCAL_AI`), без описания справочной оценки;
- `docs/spec/CLI-Specification.md`, `docs/spec/Memory-Metrics.md`, `docs/spec/Safety-Policy.md`, `docs/spec/Service-Management.md`, `docs/spec/Testing-Strategy.md`: упоминаний `llm_estimate`, `safetensors`, KV-кэша, матрицы или `iogpu.wired_limit_mb` нет.

**Что требовалось:**
- определить, где описать контракт `llm_estimate` (например, краткий блок в `README.md` и раздел в `docs/spec/Memory-Metrics.md` или отдельный документ в `docs/spec/`), и при необходимости обновить `docs/research/llm-runs/protocol.md`.

## 6. Известные `UNKNOWN` и допущения

- **Номинальные байты на параметр для квантования**: для `8bit`/`6bit`/`4bit`/`3bit` используется `bits / 8` без учёта масштабов квантования (`provenance: APPROXIMATE`; для `bf16` — `COMPUTED`).
- **Порог «на грани»**: `DEFAULT_BORDERLINE_RATIO = 0.85` (85% от доступного лимита).
- **`head_dim` обязателен для GQA**: при отсутствии ключа возвращается `UNKNOWN` с явной причиной.
- **Рекуррентные / `linear_attention` слои**: размер `O(1)`-состояния остаётся `UNKNOWN` (зависит от движка, не растёт с длиной контекста).
- **Оверхед движка без замеров** (все модели, кроме `qwen3.5:4b`): `UNKNOWN`, константа не подставляется. Для `qwen3.5:4b` при контексте больше 4096 или batch больше 1 берётся то же значение с пометкой «не покрыто замером». В обоих случаях `mmo admit` не отвечает ALLOW.
- **GGUF**: читаются первые 64 КиБ файла. Если заголовок не распознан или обрезан, KV-кэш — `UNKNOWN` с причиной.
- **Контекст**: аргумент `--context`, затем `num_ctx` из Ollama, иначе допущение 4096 с пометкой в выводе.
- **`iogpu.wired_limit_mb == 0` или отсутствует**: берётся лимит Metal; если недоступен и он — `UNKNOWN`.

## 7. Как продолжить

Запуск тестов:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src uvx pytest tests
```

Запуск линтера:

```sh
uvx --offline ruff check src tests
```

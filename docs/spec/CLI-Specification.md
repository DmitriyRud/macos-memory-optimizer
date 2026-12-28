# Контракт CLI

Основание — подход B из architecture-review.md §10.2 и SUMMARY.md §§3, 6. Все команды только читают состояние macOS, кроме `plan --apply` и `rollback --apply`: после предпросмотра и подтверждения они выключают или включают автозапуск сторонних служб в `gui/<uid>`. Локальные файлы записывают только `collect` (дневные JSONL-журналы строго в пользовательский `--log-dir` вне репозитория) и `--apply` (журнал изменений в `--journal`). **Допущение C1.** Имена, параметры, схема v1 и номера кодов ниже — проектный выбор для однозначной интеграции. Исследование задаёт функции, точного интерфейса внешнего оркестратора нет (SUMMARY.md §4).

| Команда | Поля объекта data при успехе |
|---|---|
| profile | os_version, build, page_size, usable_memory, capabilities с доступностью источников |
| memory | levels с ключами 0–5 по Memory-Metrics.md, inconsistent_snapshot, sys_footprint. Один снимок без допуска |
| processes | items с pid, start, footprint, rss и coverage по доступности footprint |
| services | items с domain, label, definition, override, loaded, running, triggers, restart, protection, footprint и graph_complete=false для всей выдачи |
| explain DOMAIN LABEL | service с теми же слоями, evidence и limitations для одной пары ключей |
| measure | series из 61 снимка VM с временными метками через 10 с, summary с медианой и квартилями по метрикам, отдельные точки sys_footprint |
| admission | Оценка окна VM по M2: по умолчанию собирает новое окно (~600 с, блокирующий режим, без фонового демона) либо оценивает явно переданный свежий локальный JSON-результат `measure` (`--input <file>`) с проверкой свежести (`collected_at`), совпадения `boot_time` и целостности окна; возвращает decision, reason, pressure_levels, trends с массивами скоростей swap_used, pageouts, swapouts. Никаких действий с моделью |
| estimate MODEL | Поместится ли локальная LLM: `evidence_class`, `evidence_note`, `risk_peak_lower_bound`, `fit`, `required`, `weights`, `kv_cache`, `engine_overhead`, `limits`, `recommendations`. Раздел «estimate» ниже |
| admit [MODEL] | Один ответ «можно / нельзя / неизвестно» с причиной, `evidence_class`, `evidence_note` и `risk_peak_lower_bound`: размер модели вместе с окном M2. Раздел «admit» ниже |
| matrix MODEL | Таблица «квантование × контекст» для локальной LLM: размеры, `evidence_class` и `fit` по каждой ячейке. Только расчёт, модель не запускается. Раздел «matrix» ниже |
| plan | Состав плана S1: `items`, `excluded`, `apply_available`, `apply_status`, `confirmation`. По умолчанию предпросмотр. Раздел «plan и rollback» ниже |
| rollback | Обратное включение служб, которые выключил `plan --apply`; те же поля и то же подтверждение |
| calibrate-os | Число чистых окон M1 для сборки macOS по истории `collect`. Раздел «calibrate-os» ниже |
| collect | Потоковый (foreground, без фонового демона) сборщик истории в дневные JSONL-файлы `mmo-YYYYMMDD.jsonl` в `--log-dir` вне репозитория; возвращает `log_dir`, `records_written`, `files`, `interrupted`, `keep_days` |

DOMAIN принимает system или gui/<uid> текущей сессии. По умолчанию вывод текстовый. Общий флаг --json меняет только представление. --sudo-read разрешён только для processes (полный footprint) и services (BTM). Флаг запрашивает процедуру согласия из Safety-Policy.md. Без интерактивного подтверждения запрос отклоняется. Не повышать права всего CLI.

## JSON v1

stdout содержит один объект UTF-8 без сопутствующего текста, включая обработанные ошибки. Подсказки и очищенная диагностика идут в stderr. Все поля оболочки обязательны.

| Поле | Тип и смысл |
|---|---|
| schema_version, command | Целое 1 и строка команды, при неизвестной команде command равен null |
| status, exit_code | Строка по таблице ниже и целое, равное коду процесса |
| collected_at, build | Время окончания в UTC RFC 3339 с миллисекундами (`…:SS.mmmZ`; при чтении допускается и без долей секунды) и строка сборки, null при недоступности. Метки `timestamp` точек имеют ту же точность (F-04) |
| samples, window_s | Число точек и фактическая длительность в секундах, 0 для длительности одиночного снимка |
| data | Объект по команде, null при отсутствии результата |
| warnings, errors | Массивы объектов с code, field, message (строки), пустые при отсутствии записей |

Каждая метрика — объект с value (число, строка, логическое значение или null), unit (bytes, pages, percent, seconds, bytes/s, pages/s, count, level либо исходная единица), kind (gauge, counter, rate или category), source (строка), provenance (MEASURED, COMPUTED, APPROXIMATE, ASSUMED или UNKNOWN), reason (строка либо null). Для UNKNOWN обязательны null в value и непустая причина. Не выдавать NaN и бесконечности. Идентификаторы, время, флаги и решения — обычные скаляры. Каждая точка серии содержит timestamp и boot_time. Изменение смысла или удаление поля требует новой версии.

В `data.levels["1"]` поле `layer1_unexplained_pages` — диагностическая вычисляемая метрика в страницах: `usable_pages − (free + speculative + active + inactive + throttled + wired + compressor_occupied)`. Она показывает необъяснённый остаток учёта слоя 1 и не означает ошибку или резерв. Поле не участвует в проверке M1, формировании `inconsistent_snapshot` или решении admission; для проверки M1 по-прежнему используется `levels["1"].reconciliation`.

Допуск M1 в `data.levels["1"]` — три метрики в страницах с целым числом в value. `tolerance` остаётся одним числом (совместимость схемы v1) и равно верхней границе диапазона. `tolerance_min` и `tolerance_max` — границы диапазона включительно; сверка использует их. Для 25G342, 25G429 и 25G450 (Apple M1, решение владельца) значения равны 700, 100 и 700. Для сборки, которая не проверена и не разрешена конфигурацией, во всех трёх полях value равен null, provenance — UNKNOWN. В JSON, записанном до появления диапазона, полей `tolerance_min` и `tolerance_max` нет; потребитель должен считать их необязательными.

| Код | status | Условие |
|---|---|---|
| 0 | ok | Запрос выполнен на полном валидном окне (включая достоверные решения ALLOW, DEFER и DENY) |
| 2 | invalid_request | Ошибка аргументов или неподдерживаемая команда |
| 3 | partial | Нет обязательной метрики, неполная серия (в том числе если приоритет M2 дал DEFER/DENY) или решение UNKNOWN |
| 4 | refused | Нарушение политики или нет согласия на запрошенный привилегированный режим |
| 5 | error | Нет пригодного результата из-за ошибки сбора или обработки |

Код `measure`: 0 только если окно валидно по M2 (61 точка, шаг 9–11 с, сверка слоя 1 не `INCONSISTENT` и не `UNKNOWN`, все тренды доступны); иначе 3, в том числе при `--samples` меньше 61. Допуск остатка слоя 1 для 25G342, 25G429 и 25G450 — диапазон 100–700 страниц (решение владельца, F-01, F-10.2): одна или две точки вне диапазона из 61 дают только предупреждения в `warnings` и код 0; три и более точки вне диапазона дают брак окна (код 3, проблема `layer1_out_of_range`). Сразу брак окна (проблема `layer1_invalid`): нет компонента слоя 1, конфликт размера страницы, доступная память или размер страницы не больше нуля, сборка неизвестна, |остаток| больше 1% доступной памяти. Сборка вне списка даёт `UNKNOWN`, пока её не разрешат по правилам раздела «calibrate-os»; для разрешённой сборки действует тот же диапазон. Команда решения не принимает и не является допуском.

Массив проблем окна в `measure` называется `data.window_problems`, в `admission` — `data.problems`; коды в них одинаковые. Предупреждения об остатке слоя 1 идут в `warnings` оболочки:

| Код | Смысл | Где появляется |
|---|---|---|
| `residual_out_of_range` | По точке: остаток вне диапазона, но в пределах 1% доступной памяти. Записи с одинаковым остатком сливаются в одну | `measure`, `admission` со свежим окном, а также одиночные снимки `memory`, `profile` и записи `collect` |
| `layer1_residual_out_of_range` | Сводка по окну: число и индексы точек вне диапазона. Выдаётся при любом их числе от одной; при трёх и более дополняет проблему `layer1_out_of_range` | `measure`, `admission` со свежим окном, `admission --input` |

Код `processes`: footprint не считается обязательным полем. Неполное покрытие (footprint недоступен без root) даёт предупреждение `footprint_partial` и поле `coverage`, код остаётся 0 (F-10.5, F-19). Если владелец решит считать footprint обязательным, код станет 3 — это изменение поведения.

`admission --input`: просроченный, чужой по загрузке или сборке файл, а также файл, у которого метки точек противоречат `collected_at`, даёт `UNKNOWN / INVALID_WINDOW` и код 3 независимо от содержимого (H2, F-10.1). Вход не из `measure`, повреждённый JSON и слишком большой файл — код 5, отсутствующий или нечитаемый файл — код 2.

## Конфигурация допуска

Команды `measure`, `admission`, `estimate`, `admit` и `matrix` читают пороги из TOML. Порядок: `--policy FILE`, затем `<HOME>/.config/mmo/config.toml`, если файл есть, затем значения по умолчанию.

```toml
[admission]
pageouts_max_growth_pages = 0  # допустимый рост Pageouts за один интервал, 0–100000
boot_time_tolerance_s = 5      # допустимый сдвиг kern.boottime, 0–60 с
qwen3_5_4b_overhead_mib = 2176 # оверхед процесса qwen3.5:4b, 0–1048576 MiB или "measured"
allowed_os_builds = ["26A100"] # сборки вне встроенного списка, по умолчанию пусто
os_calibration = "~/.config/mmo/os-26A100.json"  # сохранённый отчёт mmo calibrate-os --json
```

- `pageouts_max_growth_pages = 0` сохраняет решение владельца «любой рост Pageouts = DEFER». Значение больше нуля даёт предупреждение `policy_relaxed`. Рост swap.used и Swapouts не настраивается: он входит в определение ложного ALLOW.
- `boot_time_tolerance_s`: сдвиг kern.boottime в этих пределах — поправка часов, а не перезагрузка. Действует внутри окна и при сверке `--input` с текущей загрузкой. Значение 5 с — допущение: в сохранённых окнах сдвигов не было.
- `qwen3_5_4b_overhead_mib` действует только для `qwen3.5:4b`, одинаково в `estimate` и `admit`. Число заменяет замер, только если оно больше; `"measured"` берёт сам замер. Правило целиком — в разделе «Накладные расходы движка». Значение по умолчанию — наибольший из 4 замеров длинного запроса без кэша промпта (2,12 GiB), округлённый вверх до MiB ([калибровка](../research/llm-runs/2026-12-26-calibration.md)).
- `allowed_os_builds` и `os_calibration` действуют только вместе (раздел «calibrate-os»). Если отчёт не читается, относится к другой сборке или в нём нет трёх чистых окон подряд, сборка остаётся `NEEDS_VERIFICATION`, а команда выдаёт предупреждение `os_build_needs_verification` с причиной.
- Нечитаемый файл, неизвестный ключ или значение вне границ — код `2`. На значения по умолчанию команда молча не переходит.
- Действующие пороги и их источник выводятся в `policy_config`.

## estimate

`mmo estimate MODEL [--config FILE] [--safetensors PATH] [--params N] [--weight-bits B] [--context N] [--batch N] [--kv-bits B] [--engine NAME] [--engine-version VERSION] [--weights-id ID] [--prefill-block N] [--mtp true|false] [--models-dir DIR] [--policy FILE] --json`. Только чтение локальных файлов, `sysctl`, `vm_stat` и Metal; модель не запускается, сеть не используется.

**Размер весов.** Берётся первый доступный источник:

1. `--safetensors`: файл, индекс или каталог. Недоступный явный путь другим источником не заменяется.
2. Манифест Ollama: сумма слоёв с весами, то есть размер на диске. Число параметров читается из заголовков блобов.
3. `--params` вместе с `--weight-bits`.
4. `config.json`: из манифеста, из каталога модели или переданный через `--config`. Декодер считается с указанной разрядностью, эмбеддинги, зрение и MTP — с 16 битами. Поддержаны плотные декодеры; MoE и MLA дают `UNKNOWN`. Если `head_dim` не задан, берётся `hidden_size / num_attention_heads`, а KV-кэш помечается `APPROXIMATE`.

Упакованные веса (U32) не считаются параметрами поэлементно: один элемент хранит 32 / бит весов. Если разрядность не определена, число параметров — `UNKNOWN`. Если файл весов известен, ни одна оценка его модели не меньше размера файла. Для источников 3 и 4 к разрядности ниже 16 добавляется 0,5 бита на масштабы квантования, а provenance — `APPROXIMATE`.

**Сумма.** `required` = веса + KV-кэш + накладные расходы движка, если они измерены. Provenance суммы равен самому слабому из слагаемых и не бывает выше `COMPUTED`. Значения `--batch 1` и `--kv-bits 16` по умолчанию — допущения, о них сообщает предупреждение `inputs_assumed`. Состояние рекуррентных слоёв не учитывается (`recurrent_state_unknown`).

**Контекст.** Порядок: `--context`, затем `num_ctx` из параметров локальной модели Ollama (строка `PARAMETER num_ctx` в Modelfile), затем 4096 как допущение. Источник выводится в `inputs.context_source`: `argument`, `ollama_params` или `assumed`; допущение отмечено и в тексте, и в `inputs_assumed`. Переменная `OLLAMA_CONTEXT_LENGTH` и настройки запущенного сервера не читаются: если контекст задан там, передайте `--context`. Контекст больше предела самой модели даёт предупреждение `context_above_model_limit`.

**KV-кэш.** Берётся из `config.json`, а для моделей GGUF — из заголовка файла весов (`src/mmo/gguf.py`): `block_count`, `head_count_kv`, `key_length`, `value_length`, `context_length`. Читаются только первые 64 КиБ файла, веса не загружаются. Если `head_count_kv`, `key_length` или `value_length` не заданы, действуют значения формата GGUF (`head_count` и `embedding_length ÷ head_count`), а оценка помечается `APPROXIMATE`. Скользящее окно не вычитается: оценка сверху, тоже `APPROXIMATE`. Обрезанный или незнакомый заголовок, рекуррентные и гибридные слои, MLA и модели «кодировщик — декодер» дают `UNKNOWN` с причиной. `--config` важнее заголовка.

**Классы данных (`evidence_class`).** В `estimate`, `admit` и `matrix` (в JSON v1 и в текстовом выводе) добавлены поля `evidence_class`, `evidence_note`, `risk_peak_lower_bound` (метрика в байтах или `null`) и `interrupted_runs` (в `estimate` и `matrix`). Прежние поля схемы v1 не удалены и не переименованы.

| `evidence_class` | Смысл | Что разрешено |
|---|---|---|
| `advisory` | Аналитические оценки: расчёт по архитектуре, экстраполяция за измеренные контекст/batch/движок, сценарии квантования, `legacy`-замеры с неполным профилем | Только советы, `DEFER` или `UNKNOWN` с пояснением. Никогда не даёт `ALLOW` |
| `interrupted` | Прерванные прогоны (`WARN`, `CRITICAL`, отмена, остановка по давлению, рост swap/Swapouts) | Пик сохраняется отдельно в `risk_peak_lower_bound` как нижняя граница риска. Не калибрует оверхед и никогда не даёт `ALLOW` |
| `measured` | Полные подтверждённые завершённые замеры с заполненным профилем (`engine`, `engine_version`, `weights_id`, `prefill_block`, `mtp`), покрывающие запрос | Калибрует оверхед и может обосновать `ALLOW` при допустимых условиях окна и памяти |

**Накладные расходы движка.** Правило одно для `estimate`, `admit` и `matrix` (`src/mmo/overhead.py`):

1. В `docs/research/llm-runs` выбирается один профиль модели. Параметры `--engine`, `--engine-version`, `--weights-id`, `--prefill-block`, `--mtp true|false` требуют точного совпадения с `engine`, `engine_version`, `weights_id` (хэш или ID весов), `prefill_block` (токены) и `mtp`. Движок не опрашивается. Пропуск поля или значение `unknown` делает профиль `legacy` (класс `advisory`). Полный профиль имеет приоритет. `legacy`-профиль никогда не даёт `ALLOW`: он остаётся ориентиром (`evidence_class=advisory`, `engine_overhead_calibrated=false`, `APPROXIMATE`, причина «профиль калибровки не полный») и может приводить только к `DEFER` или `UNKNOWN`. Разные профили не объединяются, при неоднозначности оверхед — `UNKNOWN` (`evidence_class=advisory`).
2. Берётся максимальный оверхед всех завершённых замеров профиля (`evidence_class=measured`), у которых контекст и batch не меньше запрошенных. Сохраняется нижняя граница по замерам меньшей нагрузки. При WARN, CRITICAL, отмене, прерывании, остановке по давлению или росте swap/Swapouts запись получает при загрузке класс `interrupted`: пик процесса сохраняется в `risk_peak_lower_bound` как нижняя граница риска, не участвует в расчёте оверхеда и не даёт основания для `ALLOW`.
3. Для `qwen3.5:4b` бюджет по умолчанию округляет покрывающий замер вверх до MiB. С отчётами 4096 и 8192 при batch 1 это 3446 MiB для обоих контекстов (`evidence_class=measured`). Число из `qwen3_5_4b_overhead_mib` повышает бюджет только сверх замера. Меньшее значение игнорируется с предупреждением `engine_overhead_config_ignored`. Режим `"measured"` берёт замер без округления.

Без покрытия контекста или batch, а также при неполном (`legacy`) профиле известный размер остаётся ориентиром (`evidence_class=advisory`, `engine_overhead_calibrated=false`, `APPROXIMATE`, `engine_overhead_uncalibrated`). Без завершённых замеров возвращаются `UNKNOWN` и `engine_overhead_unknown` (класс `interrupted`, если есть прерванные прогоны модели, иначе `advisory`). Для пакета без отчётов встроены оба завершённых замера `qwen3.5:4b` из `2026-12-26-calibration.json` (4096, batch 1) и `2026-12-28-4b-long-context.json` (8192, batch 1) с полным проверенным профилем, поэтому установленная копия и репозиторий дают одинаковый ответ (3446 MiB для 4096 и 8192). Пакетный набор не заменяет прерванные прогоны или конфликтующие профили.

**Лимит GPU.** Наименьшее из `iogpu.wired_limit_mb`, если он задан, и `MTLDevice.recommendedMaxWorkingSetSize` из Metal. sudo не нужен, sysctl не меняется.

| `fit.status` | `fit.label` | Условие |
|---|---|---|
| FITS | влезает | Не больше 85% и лимита GPU, и доступной памяти (free + file_backed); давление NORMAL |
| TIGHT | на грани | Больше 85% одного из пределов, давление WARN или лимит GPU неизвестен |
| DOES_NOT_FIT | не влезает | Превышен лимит GPU, `hw.memsize_usable`, usable − wired или доступная память |
| UNKNOWN | UNKNOWN | Неизвестен размер модели или состояние памяти |

Без лимита GPU статус не выше `TIGHT`. Если известна только часть размера и она уже не помещается, статус — `DOES_NOT_FIT`. `fit.reason_codes` содержит `GPU_LIMIT_EXCEEDED`, `GPU_LIMIT_TIGHT`, `GPU_LIMIT_UNKNOWN`, `USABLE_MEMORY_EXCEEDED`, `NON_WIRED_MEMORY_EXCEEDED`, `AVAILABLE_MEMORY_EXCEEDED`, `AVAILABLE_MEMORY_TIGHT`, `PRESSURE_WARN`, `PRESSURE_CRITICAL`, `SIZE_UNKNOWN`, `MEMORY_STATE_UNKNOWN`.

**Рекомендации.** Для `DOES_NOT_FIT` и `TIGHT` массив `recommendations` содержит четыре записи в постоянном порядке, иначе он пуст.

| `code` | Действие |
|---|---|
| LOWER_WEIGHT_QUANT | Другой файл весов: слои 8, 6, 4 или 3 бита, минимум на 0,5 бита ниже текущей средней разрядности. Эмбеддинги и зрение не меняются |
| REDUCE_CONTEXT | Меньший контекст, не ниже 2048 токенов |
| QUANTIZE_KV_CACHE | KV-кэш 8 или 4 бита |
| OFFLOAD_LAYERS | Часть слоёв на CPU |

Поля записи: `action`, `applicable`, `estimate` (всегда true), `target`, `savings`, `savings_scope`, `required_after`, `fit_after`, `caveat`. Выбирается самый мягкий шаг, после которого модель помещается, либо самый сильный. `savings` — расчётная оценка (`APPROXIMATE`), а не замер; без нужных данных — `UNKNOWN` с причиной. У `OFFLOAD_LAYERS` `savings_scope=gpu_limit_only`: на общей памяти Apple Silicon выгрузка снижает нагрузку на лимит GPU, но не общий расход памяти.

Коды: `0` — вывод сделан по всем обязательным данным, включая `DOES_NOT_FIT`; `2` — ошибка аргументов, нечитаемый `--config` или отсутствующий `--safetensors`; `3` — `UNKNOWN` или неизвестен лимит GPU; `5` — `--config` не является JSON-объектом.

## matrix

`mmo matrix MODEL [--contexts N,N,...] [--config FILE] [--safetensors PATH] [--params N] [--batch N] [--kv-bits B] [--engine NAME] [--engine-version VERSION] [--weights-id ID] [--prefill-block N] [--mtp true|false] [--models-dir DIR] [--policy FILE] --json`. Справочная таблица: в строках разрядность весов, в столбцах контекст. Источники, лимиты, статусы `fit` и правило оверхеда — как у `estimate`; ячейка строки `disk` совпадает с ответом `estimate` для того же контекста. На допуск таблица не влияет.

- Строки: `disk` (веса, которые есть на диске), `bf16`, `8bit`, `6bit`, `4bit`, `3bit`. Строки по разрядности описывают другой файл весов: параметры × бит ÷ 8 без масштабов квантования. Если номинал меньше файла на диске, берётся размер файла, а `raised_to_disk_size=true`. Без файла строки `disk` нет.
- Для строк по разрядности нужно число параметров. У моделей GGUF оно не читается: передайте `--params`, иначе эти строки — `UNKNOWN`.
- `--contexts`: от 1 до 16 разных чисел через запятую, по умолчанию `4096,8192,32768,131072`. Столбцы идут по возрастанию. `--context` и `--weight-bits` не принимаются: это оси таблицы.
- Поля data: `model`, `advisory` (всегда true), `evidence_class` (для таблицы целиком всегда `advisory`), `evidence_note`, `interrupted_runs`, `risk_peak_lower_bound`, `inputs`, `limits`, `rows` (`quant`, `weight_bits`, `weights`, `nominal_weights`, `raised_to_disk_size`, `cells`), `policy_config`, `limitations`, `table` (та же таблица текстом Markdown с классом данных в заголовке и в каждой ячейке). Поля ячейки: `context_tokens`, `evidence_class` (для строки `disk` — класс оверхеда `measured` / `interrupted` / `advisory`; для расчётных строк квантования — `advisory`), `evidence_note`, `kv_cache`, `engine_overhead`, `engine_overhead_calibrated`, `risk_peak_lower_bound`, `required`, `fit`. Если оверхед неизвестен, `required` его не включает и об этом говорит `engine_overhead_unknown`.
- Коды: `0` — все ячейки посчитаны; `2` — ошибка аргументов; `3` — есть ячейки `UNKNOWN` или неизвестен лимит GPU.

## admit

`mmo admit [MODEL] [параметры estimate] [--input FILE] [--max-age S] [--policy FILE] --json`. Окно M2 собирается заново (~600 с) или берётся из `--input`, как в `admission`. Размер сравнивается с памятью после окна, при `--input` — с текущей. Команда ничего не запускает и не выгружает: модель запускает пользователь или его скрипт.

Правила применяются сверху вниз:

| Условие | `decision` / `reason` | `answer` |
|---|---|---|
| Модель больше лимита GPU или usable-памяти | DENY / MODEL_TOO_LARGE | нельзя |
| Окно DENY | DENY / CRITICAL | нельзя |
| Окно DEFER | DEFER / WARN или GROWTH | нельзя |
| Модель не помещается в доступную сейчас память | DEFER / NOT_ENOUGH_FREE_MEMORY | нельзя |
| Окно UNKNOWN | UNKNOWN / INVALID_WINDOW | неизвестно |
| Неизвестны размер, состояние памяти или лимит GPU | UNKNOWN / MODEL_SIZE_UNKNOWN, MEMORY_STATE_UNKNOWN, GPU_LIMIT_UNKNOWN | неизвестно |
| Модель на грани | DEFER / MODEL_TIGHT | нельзя |
| Оверхед движка не измерен для этого запроса | UNKNOWN / ENGINE_OVERHEAD_UNCALIBRATED | неизвестно |
| Иначе | ALLOW / FITS_AND_STABLE | можно |

При `MODEL_TOO_LARGE` новое окно не собирается (`source=skipped`, `window=null`): условия этого не изменят. Без `MODEL` команда судит только об условиях: `decision` равен решению окна, `answer` — «неизвестно», предупреждение `model_not_specified`.

Поля data: `decision`, `reason`, `answer`, `explanation`, `evidence_class`, `evidence_note`, `risk_peak_lower_bound`, `model`, `window_valid`, `problems`, `source`, `policy_config`, `os_build`, `false_allow_criteria`, `free_memory`, `estimate` (data команды `estimate`), `window` (data команды `admission`).

**Что освободить.** `free_memory` заполнено при DEFER и DENY, при ALLOW и UNKNOWN оно равно null. Поле добавлено в схему v1; прежние поля не изменились.

| Поле | Смысл |
|---|---|
| `summary` | Одна строка с недостающим объёмом в GiB либо с причиной, почему он неизвестен |
| `missing_to_fit`, `missing_to_allow` | Сколько байт не хватает, чтобы модель поместилась, и чтобы остался запас 15%, нужный для ALLOW |
| `permanent_limit` | `gpu_limit` или `usable_memory`, если предел не изменится от закрытия программ; иначе null |
| `consumers` | До 5 крупнейших программ по footprint: `name`, `pids`, `processes`, `footprint`, `remote_access`. Вспомогательные процессы сложены со своим приложением; сумма по нескольким процессам — `APPROXIMATE` |
| `system_components` | Сумма по компонентам macOS. Они не перечисляются: закрывать их нельзя |
| `coverage` | Сколько процессов прочитано и у скольких известен footprint |
| `automatic`, `notes` | Всегда false; оговорки. `mmo` ничего не закрывает, а эффект закрытия программ не измерен |

Имя берётся из пути исполняемого файла; аргументы процессов не читаются. Если `ps` не ответил, `consumers` пуст и выдаётся предупреждение `processes_unavailable`; решение от этого не меняется.

Оверхед считается измеренным (`evidence_class=measured`) для `qwen3.5:4b` на mlx при контексте до 8192 и batch 1 (оба замера имеют полный проверенный профиль и встроены в пакет), а для других моделей — при наличии их собственного завершённого замера с полным профилем и теми же или большими контекстом и batch. `ALLOW` возможен только при `evidence_class=measured`. При `evidence_class=advisory` (нет замера, экстраполяция за измеренные контекст/batch/движок или `legacy`-профиль с неполными полями `engine_version`, `weights_id`, `prefill_block`, `mtp`) и при `evidence_class=interrupted` (прерванные прогоны, например `qwen3.5:9b`) модель, которая помещается по известным частям, получает не выше `DEFER` или `UNKNOWN / ENGINE_OVERHEAD_UNCALIBRATED` (для `legacy` с причиной «профиль калибровки не полный», для `interrupted` с указанием прерванных прогонов и нижней границы пика в `risk_peak_lower_bound`), а не `ALLOW`. Решения `DENY` и `DEFER` от этого не зависят.

Коды: `0` — решение на полном валидном окне и известном размере либо `MODEL_TOO_LARGE`; `3` — `UNKNOWN`, неполное окно или неизвестный размер (решения DENY и DEFER сохраняются); `2` и `5` — как у `estimate` и `admission --input`. Потребитель запускает модель только при `schema_version=1`, коде `0`, `decision=ALLOW`, `answer=можно`, `evidence_class=measured` (если поле присутствует), `estimate.engine_overhead_calibrated=true` и без предупреждений `engine_overhead_unknown` и `engine_overhead_uncalibrated` (`mmo.consumer.admission_permits`).

**Ложный ALLOW** (решение владельца): после ALLOW наблюдался WARN или CRITICAL, рост swap.used, рост Swapouts либо сбой модели. Рост одних Pageouts ложным ALLOW не считается. Для калибровки M2 это проверяет `mmo.verdict.check_false_allow`; при неполных данных результат — `null`, а не «ошибки не было». Политика до калибровки остаётся предварительной.

## collect

`collect` пишет историю в файлы; состояние macOS остаётся только для чтения. Обязательный флаг `--log-dir <dir>` должен разрешаться вне каталога репозитория (иначе код `2`). Поддерживает `--interval SEC` (`> 0`, по умолчанию `60`), `--count N` (`>= 1`), `--duration SEC` (`> 0`), `--top N` (`>= 0`, по умолчанию `15` процессов по footprint с откатом на RSS) и `--keep-days N` (`>= 1`, по умолчанию `14`). Каждая строка файла `mmo-YYYYMMDD.jsonl` (локальная дата) проходит редактирование (`Redactor`) и содержит `schema_version`, локальный `collected_at` (ISO 8601 с мс и смещением часового пояса), `boot_time`, `sequence`, `profile`, `memory`, `processes`, `services_summary` (агрегаты по `gui/<uid>` и `system`), `collector_self` и `warnings`. Файл создаётся с правами `0600` независимо от umask; у уже существующего файла текущего дня права сужаются до `0600` перед записью. При каждой записи выполняется ротация в `--log-dir`: удаляются самые старые файлы `mmo-YYYYMMDD.jsonl` сверх `--keep-days`. При `KeyboardInterrupt` дописывается один финальный снимок, выставляется `interrupted=true`, код выхода остаётся `0`. Коды выхода `collect`: `0` (`ok`), `2` (`invalid_request` — неверные аргументы или `--log-dir` внутри репозитория), `5` (`error`, код `log_write_failed` — ошибка создания каталога, записи или ротации).

Интервалы, `--duration` и `window_s` команды `collect`, а также шаг окна `measure` отсчитываются по монотонным часам: перевод системных часов не сдвигает расписание. На время сна Mac эти часы останавливаются. Метки точек остаются временем системных часов, поэтому скачок времени внутри окна по-прежнему делает его невалидным.

## calibrate-os

`mmo calibrate-os --log-dir DIR [--build B] [--policy FILE] --json`. Читает историю `collect` и считает чистые окна для сборки; системные настройки и конфигурацию не меняет. По умолчанию берётся текущая сборка.

Окно — 61 точка подряд одной загрузки с шагом 5–150 с. Окно чистое, если остаток слоя 1 во всех точках лежит в диапазоне 100–700 страниц. Нужны **3 чистых окна подряд**: одно окно с выходом за диапазон обнуляет счёт. При интервале `collect` 60 с это около 3 часов.

| `status` | Смысл | Код |
|---|---|---|
| `VERIFIED` | Сборка уже во встроенном списке | 0 |
| `READY` | Три чистых окна подряд есть; поле `config` содержит строки для `[admission]` | 0 |
| `NEEDS_VERIFICATION` | Чистых окон подряд меньше трёх | 3 |

Чтобы разрешить сборку, сохраните вывод с `--json` в файл и добавьте строки из `config`. Проверяются оба ключа: одного имени сборки в `allowed_os_builds` недостаточно, а отчёт не может изменить диапазон. Состояние сборки выводится в `data.os_build` команд `measure`, `admission` и `admit`: `status` (`VERIFIED`, `ALLOWED_BY_CONFIG`, `NEEDS_VERIFICATION`) и `reason`. Для разрешённой сборки добавляется предупреждение `os_build_allowed_by_config`.

Разрешение открывает только окно памяти. Для служб такая сборка остаётся непроверенной: `plan` и `rollback` дают только предпросмотр (Safety-Policy.md).

## plan и rollback

`mmo plan [--keep LABEL]... [--dry-run | --apply --yes --token T --journal FILE] --json`
`mmo rollback --journal FILE [--label LABEL]... [--dry-run | --apply --yes --token T] --json`

**Предпросмотр** — режим по умолчанию. Он ничего не меняет и не пишет. Если план можно применить, `confirmation` содержит `token` и `valid_s=600`.

| `apply_status` | Смысл |
|---|---|
| `CONFIRMATION_REQUIRED` | Токен выдан, `apply_available=true` |
| `NOTHING_TO_APPLY` | В плане нет пунктов |
| `BUILD_NOT_VERIFIED` | Сборка не во встроенном списке: только чтение |
| `INVENTORY_INCOMPLETE` | Состояние служб прочитано не полностью |

**Применение.** Единственное действие — `launchctl disable gui/<uid>/<label>` для `plan` и `launchctl enable gui/<uid>/<label>` для `rollback`. Запущенный процесс не останавливается и не выгружается. Порядок:

1. Проверка аргументов и подтверждения. Без `--yes` и `--token` — код 4, данные не собираются.
2. Инвентаризация и сверка токена. Токен привязан к виду операции, сборке, списку служб, их состоянию и времени выдачи.
3. Вторая инвентаризация. Защита каждой службы проверяется заново, а собственный агент и удалённый доступ распознаются ещё и по имени и пути. Затем `recheck()` сверяет состояние с планом.
4. Запись намерения в журнал с `fsync`. Если журнал не пишется, изменений нет.
5. Изменения по одному, результат каждого записывается в журнал. Первая ошибка останавливает запуск.
6. Третья инвентаризация и `recheck()`: изменилось ли то, что должно, и не изменилось ли остальное.

Поля data после применения: `dry_run=false`, `kind`, `domain`, `transaction`, `journal`, `items` (`state`: `changed`, `failed` или `not_attempted`), `changed`, `verification` (`verified`, `problems`), `limitations`.

| Код | Условие |
|---|---|
| 0 | Предпросмотр полный; либо изменено всё, и проверка это подтвердила |
| 2 | Ошибка аргументов, в том числе `--journal` внутри репозитория или его отсутствие |
| 3 | Предпросмотр неполный; либо изменена часть служб или проверка нашла расхождение |
| 4 | Отказ, ничего не изменено: `confirmation_required`, `root_not_allowed`, `unverified_build`, `inventory_incomplete`, `token_invalid`, `token_expired`, `token_mismatch`, `token_already_used`, `nothing_to_apply`, `protected_item`, `state_changed` |
| 5 | Ничего не изменено из-за ошибки `launchctl` или журнала |

`rollback` возвращает только то, что выключил сам `mmo` и что с тех пор никто не менял. Он ставит `EXPLICIT_ENABLED`: работает как прежде, но это не точный возврат к отсутствию записи, и `plan` такую службу больше не предлагает. После частичной ошибки автоматического отката нет. На непроверенной сборке `rollback` тоже отклоняется; вручную: `launchctl enable gui/$(id -u)/LABEL`.

Журнал — JSON Lines с правами 0600, он не ротируется. Метки в нём обезличены, служба находится по хешу полной метки.

## Общие правила

Сначала проверять аргументы, затем разрешение, затем результат. Необязательные пробелы (например, BTM без root) дают warnings. При частичных данных (неполная серия или отсутствует обязательная метрика) всегда возвращать код `3` (`partial`), сохраняя при этом высокоприоритетное решение `DENY`/`DEFER` по правилам M2 в поле `data.decision` (решение `ALLOW` при `partial` невозможно). Потребитель допуска требует одновременно версию 1, код 0 и decision=ALLOW. При ошибке формата или неизвестной версии допуск закрыт.

## Будущие изменения

Другие изменяющие команды (`bootout`, `pluginkit`, домен `system`, закрытие программ) не предусмотрены. Любая новая обязана соблюдать правила раздела «plan и rollback»: предпросмотр по умолчанию, отдельное подтверждение каждого запуска, повторная сверка, журнал и раскрытие ограничений отката. Состав плана следует правилу S1 (`Service-Management.md`). **Допущение C2** (предпросмотр обязателен, поскольку откат override неточен, architecture-review.md §5) реализовано.

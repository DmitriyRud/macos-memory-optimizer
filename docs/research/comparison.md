# Сравнение изученных решений — раздел 5 ТЗ

Дата: 18.12.2026. Сводка по [mac-os-debloat.md](mac-os-debloat.md) (4.1), [mac_optimizer.md](mac_optimizer.md) (4.2), [launchcontrol.md](launchcontrol.md) (4.3), [additional-solutions.md](additional-solutions.md) (4.4) и [authoritative-sources.md](authoritative-sources.md) (4.5).

Столбцов в ТЗ 17. Для читаемости они разбиты на три таблицы с одинаковым порядком строк. Сокращения: «—» — отсутствует; «н/п» — неприменимо; [DOC] — заявление автора или вендора, не проверено.

## Таблица A. Идентификация и платформа

| # | Название | URL | Лицензия | Последнее обновление | Поддерживаемые macOS | Apple Silicon | SIP |
|---|---|---|---|---|---|---|---|
| 1 | mac-os-debloat | https://github.com/OleksandrKrupko/mac-os-debloat | MIT | v0.14.3, `ef6f7f7`, 16.12.2026 | Фильтр каталога по major 26 и 27; стенды VM 26.5/27 | Да (стенды, сообщения пользователей) | Ручной тег `[sip-off]`; есть ветки **изменения** SIP; устойчивость при SIP — через root-daemon |
| 2 | mac_optimizer (skill) | https://github.com/skalinets/mac_optimizer | **Нет файла лицензии** (только `license: MIT` во frontmatter) | `5ae5e61`, 02.09.2026 | Не указаны | Проверено автором [DOC] | Не учитывается |
| 3 | LaunchControl | https://www.soma-zone.com/LaunchControl/ | Закрытая, коммерческая | 2.13.1, 18.11.2026 | 11–27 [DOC] | Нативно [DOC] | Системные службы только для чтения с Big Sur [DOC] |
| 4 | Lingon / Lingon Pro | https://www.peterborgapps.com/lingon/ | Закрытая (Lingon бесплатный, Pro $23.99) | 10.7 / 10.3, «Updated for macOS 27» | 14+, «works perfectly with … Tahoe» [DOC] | «Optimized» [DOC] | Background Items и системные задачи не изменяются [DOC] |
| 5 | App Cleaner & Uninstaller | https://nektony.com/knowledge/app-cleaner-uninstaller-overview | Закрытая, freemium/подписка | 10.0.4, Dec 2026 [DOC] | 12.0+ (по другой странице 11–27) [DOC] | Да [DOC] | Не описано; удаляет не всё («Not every item can be deleted») |
| 6 | KnockKnock | https://github.com/objective-see/KnockKnock | GPL-3.0 | v4.1.0, `914f2c0`, 15.09.2026 | 10.15+; 4.1.0 — «macOS 27 compatibility» [DOC] | Нативно с 2.2.0 [DOC] | Только чтение — н/п |
| 7 | MacOS-Services-Controller-Script | https://github.com/1970sRedux/MacOS-Services-Controller-Script | GPL-3.0 | `c93ff8a`, 25.07.2026 | «tested on recent versions» | Не заявлено | README советует **отключить SIP** |
| 8 | LD Manager | https://github.com/roeehrl/ldmanager | MIT | v0.1.5, `6db59a2`, 13.11.2026 | **26+** [DOC] | Не указано явно; notarized | Службы Apple только для чтения [DOC] |
| 9 | osquery | https://github.com/osquery/osquery | Apache-2.0 OR GPL-2.0-only | 5.24.1, 29.10.2026; HEAD 17.12.2026 | 10.15+; CI — 14/15 [DOC] | arm64 в CI [DOC] | Только чтение — н/п |
| 10 | launchk | https://github.com/intellekthq/launchk | MIT | 0.3.1, 07.06.2025 | Не заявлены | Не указано | `csrinfo` только показывает флаги |
| 11 | macos-debloat-zh | https://github.com/nextwa/macos-debloat-zh | MIT | v0.3.0, 08.10.2026 | 26/27 [DOC] | Опыты на Apple Silicon [DOC] | Режим `--attempt-protected` |
| 12 | macos-debloat (bilelarfaoui) | https://github.com/bilelarfaoui/macos-debloat | MIT | `87915a0`, 20.10.2026 | Не заявлены; тесты на заглушках [DOC] | Не указано | Не трогает системный том [DOC] |
| 13 | macos-debloater (blessed0x) | https://github.com/blessed0x/macos-debloater | **Нет лицензии** | `bd8b5f0`, 13.09.2026 | 12–15, 26, 27 [DOC] | Не указано | **Требует `csrutil enable --without fs`** [DOC] |
| 14 | macos-optimizer-skill | https://github.com/Meidanlong/macos-optimizer-skill | **Нет лицензии** | `48935a4`, 23.10.2026 | Не заявлены | Не указано | Не трогает системные пути [DOC] |
| 15 | macmon | https://github.com/vladkens/macmon | MIT | v0.12.3, 16.12.2026 | 14+ [DOC] | Только Apple Silicon | н/п |
| 16 | mac-memory-guard | https://github.com/TomGranot/mac-memory-guard | MIT | `f9364fa`, 08.06.2026 | Не заявлены | Не указано | н/п |
| 17 | DumpBTM | https://github.com/objective-see/DumpBTM | GPL-3.0 | `19ba380`, 18.10.2023 | 13+ (формат `.btm` версионируется) [DOC] | Не указано | Нужен Full Disk Access [DOC] |
| 18 | Встроенные средства macOS (`launchctl`, `footprint`, `top`, `vm_stat`, `sysctl`, `pluginkit`, Activity Monitor, System Settings) | man-страницы; https://support.apple.com/guide/activity-monitor/ | Часть ОС | macOS 26.7.3 | Текущая (проверено) | Да (проверено) | Подчиняются SIP; системный домен требует root |

## Таблица B. Возможности

| # | Название | Управление службами | Диагностика памяти | Анализ зависимостей | Rollback | Dry-run |
|---|---|---|---|---|---|---|
| 1 | mac-os-debloat | `disable`+`bootout`+SIGKILL; root-daemon повторяет применение каждые 300 с | `free+inactive+spec+purgeable` в МиБ с подписью MB; footprint нет | — | `latest.json` с плоским списком; неточный откат (контрпример в отчёте 4.1) | Частичный, не покрывает daemon и SIGKILL |
| 2 | mac_optimizer | Только текст рекомендаций (`bootout/disable`) | Сырой `vm_stat`, сумма `%MEM`, «free < 500 MB = critical»; давления нет | — | — | н/п (скрипты только читают) |
| 3 | LaunchControl | Полное: enable/disable, load/unload, start/stop, сигналы, редактор, privileged helper | — | Не документирован | Override нельзя удалить [DOC] | Не документирован |
| 4 | Lingon Pro | Создание и редактирование задач, root-задачи, мониторинг статуса и PID | — | — | Undo и ревизии при редактировании | — |
| 5 | App Cleaner & Uninstaller | Отключение автозапуска без удаления файла; удаление в Корзину | Нет заявлений о RAM | — | Enable и Корзина; постоянное удаление необратимо | — |
| 6 | KnockKnock | — (только перечисление 20 категорий) | — | — | н/п | н/п |
| 7 | MacOS-Services-Controller-Script | bootstrap/bootout/enable/disable; **ошибка домена `user` vs `gui`** (E7) | — | — | Ручной | — |
| 8 | LD Manager | Полное для пользовательских и сторонних служб; Apple — только чтение | — | — | Бэкап plist перед каждым сохранением | **Да, печатает точные команды `launchctl`** |
| 9 | osquery | — (только чтение) | `processes.total_size` = footprint на macOS | — | н/п | н/п |
| 10 | launchk | bootstrap/bootout через приватный XPC | — | — | — | — |
| 11 | macos-debloat-zh | Как mac-os-debloat + снимки по доменам; root-daemon | Footprint и RSS по приложениям [DOC]; «освобождение» через имитацию давления | — | Снимок исходного состояния по доменам; восстановление не перезаписывает его [DOC] | Да (превью) [DOC] |
| 12 | macos-debloat (bilelarfaoui) | Отключение нескольких агентов по opt-in; `defaults`; перемещение приложений в Корзину | — | — | Значение или отсутствие ключа; повторное включение агентов [DOC] | **По умолчанию** |
| 13 | macos-debloater (blessed0x) | Массовые режимы до 199 служб, sysctl, pmset; MDM | Бейдж `KeepAlive` как признак резидентности | — | Снимок disabled-базы [DOC] | Да (меню) |
| 14 | macos-optimizer-skill | Только рекомендации (L3 с подтверждением) | RSS top-10; давление по free% (ошибочно, E14) | — | — | Скрипт очистки диска по умолчанию в «превью» |
| 15 | macmon | — | RAM, swap, давление; процессы с памятью и «responsible app» [DOC] | — | н/п | н/п |
| 16 | mac-memory-guard | — (закрытие приложений по выбору пользователя) | `memory_pressure`, swap, приложения с агрегацией | — | н/п | `--status` |
| 17 | DumpBTM | — | — | — | н/п | н/п |
| 18 | Встроенные средства | `launchctl` enable/disable/bootstrap/bootout/kickstart; System Settings → Login Items | `footprint`, `top` (MEM), `vm_stat`, `sysctl`, Activity Monitor | `launchctl blame` (ближайшая причина), `MachServices` в plist | `launchctl enable/disable`; удалить override штатно нельзя | — |

## Таблица C. Эксплуатационные характеристики

| # | Название | Уровень автоматизации | Безопасность | Доказанная эффективность | Недостатки | Повторное использование |
|---|---|---|---|---|---|---|
| 1 | mac-os-debloat | Высокий: профили, массовые операции, daemon | **Критические риски:** root-daemon, загрузка кода без проверки подписи, SIGKILL, вмешательство в чужие изменения | 1.5–2 ГБ **не подтверждено**; в VM запреты сохранялись (149/149), но до 22 из 149 меток имели PID | Неточный откат, частичные ошибки с кодом 0, нет footprint | Идеи (MIT разрешает и код) |
| 2 | mac_optimizer | Средний: LLM интерпретирует сырой вывод | Скрипты только читают, но разрешения `Bash(bash *)` | Нет | Методические ошибки метрик, нет JSON, нет лицензии | Только идеи |
| 3 | LaunchControl | Ручной GUI | Privileged helper; локальный root-эксплойт исправлен в 2.13 [DOC] | н/п | Закрытый, зависимости не моделирует | Только UX-идеи |
| 4 | Lingon Pro | Ручной GUI + фоновый агент | Root-задачи через helper | н/п | Закрытый, без памяти и зависимостей | Только UX-идеи |
| 5 | App Cleaner & Uninstaller | Ручной GUI | FDA рекомендован; удаление файлов | Нет заявлений | Закрытый, удаление вместо обратимого отключения | Только идеи |
| 6 | KnockKnock | Ручной + CLI JSON | Высокая: только чтение, VT по согласию | н/п (не оптимизатор) | Не диагностирует память, GPL-3.0 | Идеи (таксономия); код — только при GPL |
| 7 | MacOS-Services-Controller-Script | Ручное меню | **Низкая:** sudo на каждый цикл, совет отключить SIP, нет защиты системных меток | Нет | Ошибки доменов, нет снимков | Нет (GPL-3.0, низкое качество) |
| 8 | LD Manager | Ручной GUI + скриптуемый CLI | Высокая: Apple — только чтение, diff и бэкап, notarized; опциональный helper | н/п (не оптимизатор) | Нет памяти и рекомендаций, только macOS 26+ | Идеи; код MIT (Swift) с уведомлением |
| 9 | osquery | Запросы SQL | Высокая (только чтение) | н/п | Тяжёлый; `launchd_overrides` читает устаревший путь | Идеи схем; код Apache-2.0 |
| 10 | launchk | Ручной TUI | Приватные API | н/п | Не обновлялся более 6 мес. | Идеи |
| 11 | macos-debloat-zh | Высокий (пресеты, daemon) | Средняя/низкая: имитация давления с правами администратора, попытки менять защищённые службы | Своих измерений в README нет | Наследует риски mac-os-debloat | Идеи (статусы, снимки по доменам) |
| 12 | macos-debloat (bilelarfaoui) | Средний (категории) | Средняя: без sudo, превью по умолчанию | Нет | Не тестирован на реальном Mac [DOC] | Идеи (семантика отката) |
| 13 | macos-debloater (blessed0x) | Очень высокий (вплоть до MDM без подтверждений) | **Неприемлемая:** SIP, FileVault, thermal daemon | Нет | Нарушает ТЗ § 11 | Нет (нет лицензии) |
| 14 | macos-optimizer-skill | Средний (LLM + скрипты) | Средняя: без sudo/kill/purge, подтверждение | Нет | Ошибочные метрики | Только принципы (нет лицензии) |
| 15 | macmon | Мониторинг | Приватный IOReport | н/п | Приватный API | Идея группировки по responsible app |
| 16 | mac-memory-guard | Фоновый агент каждые 30 с | Средняя: `purge` по opt-in, мягкое завершение | Нет | Постоянный фоновый процесс | Идеи UX |
| 17 | DumpBTM | CLI | Только чтение, нужен FDA | н/п | Не обновлялся с 2023 | Идеи (GPL-3.0) |
| 18 | Встроенные средства | Ручной | Официальные, подчиняются SIP | Метрики первичные (ledger, счётчики Mach) | Вывод `launchctl print` не API; footprint чужих процессов только от root; нет объяснений и отката | **ADOPT как источники данных** |

## Вердикты

| # | Решение | Вердикт | Обоснование |
|---|---|---|---|
| 1 | mac-os-debloat | **REFERENCE** | MIT разрешает перенос, но архитектура противоречит ТЗ: автоматический root-daemon, SIGKILL, неточный откат. Экономия памяти не доказана. Берём раздельную проверку доменов и PID, статус «disabled but running», регрессионные сценарии из Issues |
| 2 | mac_optimizer | **REFERENCE** | Нет лицензии, методические ошибки. Берём паттерн «детерминированный сбор → интерпретация» и список «чего агент не может» |
| 3 | LaunchControl | **REFERENCE** | Закрытый. Функциональный ориентир по диагностике launchd (exit codes, анализ ошибок, фильтры) |
| 4 | Lingon / Lingon Pro | **REFERENCE** | Закрытый. Подтверждает невозможность штатного изменения Background Items; UX таймлайна и ревизий |
| 5 | App Cleaner & Uninstaller | **REFERENCE** | Закрытый. Идеи «отключить без удаления» и «остатки удалённых приложений» |
| 6 | KnockKnock | **REFERENCE** | Лучший чек-лист категорий персистентности. GPL-3.0 исключает перенос кода в не-GPL проект |
| 7 | MacOS-Services-Controller-Script | **REJECT** | Ошибочная модель доменов (E7), sudo без необходимости, совет отключить SIP. Ценна только идея read-only Info |
| 8 | LD Manager | **REFERENCE** (кандидат на ADAPT идей) | Ближе всего к нашему контракту: многослойный статус, `--dry-run` с точными командами, коды выхода, Apple только для чтения, macOS 26+. Код MIT, но Swift и без функций памяти. Переносим проектные решения |
| 9 | osquery | **REFERENCE** | Хорошая модель только для чтения (footprint в `processes`). Как зависимость избыточен; на Tahoe признаки устаревания overrides |
| 10 | launchk | **REFERENCE** | Приватные XPC-интерфейсы, давно не обновлялся |
| 11 | macos-debloat-zh | **REFERENCE** (механизм памяти — REJECT) | Полезны статусы и снимки по доменам. Имитация давления запрещена ТЗ § 9 и противоречит Apple |
| 12 | macos-debloat (bilelarfaoui) | **REFERENCE** | Правильная семантика отката «значение или отсутствие», dry-run по умолчанию. Каталог не проверен на реальном Mac |
| 13 | macos-debloater (blessed0x) | **REJECT** | Требует ослабить SIP, предлагает отключать FileVault и thermal daemon, нет лицензии. Эвристику `KeepAlive` берём как непроверенную гипотезу |
| 14 | macos-optimizer-skill | **REFERENCE** | Принципы L1/L2/L3 и «зелёное давление — ничего не делать». Метрики ошибочны, лицензии нет |
| 15 | macmon | **REFERENCE** | Идея «responsible app». Приватный API не переносим |
| 16 | mac-memory-guard | **REJECT** как архитектура / REFERENCE для UX | Фоновый агент и `purge` противоречат ТЗ. Хорош принцип «закрывать по одному приложению с сохранением» |
| 17 | DumpBTM | **REFERENCE** | Подтверждает BTM как отдельный источник. GPL-3.0, FDA, давно не обновлялся |
| 18 | Встроенные средства macOS | **ADOPT** (как источники данных и механизмы) | Единственный официальный и поддерживаемый путь: ledger footprint, счётчики Mach и sysctl, `launchctl enable/disable` в пользовательском домене, `pluginkit` elections. Наш инструмент — их интерпретатор и транзакционная обёртка |

**ADAPT кода не рекомендован ни для одного проекта.** Причины: лицензия запрещает (закрытые, без лицензии, GPL) или код не соответствует требованиям безопасности и метрикам ТЗ (MIT-проекты). Самый ценный MIT-проект, LD Manager, написан на другом стеке и не покрывает память.

## Проверка лицензий до любого переноса кода

| Лицензия | Проекты | Что разрешено проекту `macos-memory-optimizer` |
|---|---|---|
| MIT | mac-os-debloat, LD Manager, launchk, macos-debloat-zh, bilelarfaoui/macos-debloat, macmon, Stats, mac-memory-guard | Перенос кода разрешён при сохранении copyright и текста MIT (рекомендуется `THIRD_PARTY_NOTICES`). **Сейчас перенос не планируется** |
| Apache-2.0 OR GPL-2.0-only | osquery | При выборе Apache-2.0 разрешён перенос с сохранением NOTICE и пометкой изменений. Не планируется |
| Apache-2.0 + Commons Clause | Pearcleaner | Не OSI: запрет продажи и платных услуг на основе. Код не переносить |
| GPL-3.0 | KnockKnock, DumpBTM, MacOS-Services-Controller-Script | Копилефт: перенос обязывает лицензировать производную работу под GPL-3.0. Только идеи |
| Нет лицензии | mac_optimizer (MIT только в метаданных), blessed0x/macos-debloater, Meidanlong/macos-optimizer-skill | По умолчанию все права защищены. Только идеи без копирования текста и кода |
| Закрытые | LaunchControl, Lingon, App Cleaner & Uninstaller | Только общедоступные концепции. Не копировать тексты, иконки, базы подсказок |

Лицензия собственного проекта ещё не выбрана — это открытый вопрос в [SUMMARY.md](SUMMARY.md). Если код MIT-проектов когда-либо переносится, проверку нужно повторить на конкретном коммите.

## Можно ли решить задачу существующими средствами?

Частично. Связка Activity Monitor + `launchctl` + KnockKnock + LD Manager закрывает инвентаризацию и ручное управление службами. Не закрыты ни одним изученным решением:

1. Корректный учёт памяти без двойного счёта с объяснением расхождений (RSS против footprint, `memory_pressure -Q` против байтов).
2. Измерение фактического эффекта каждого действия (до / 60 с / 5 мин, медиана, разброс, swap, компрессия).
3. Транзакционный журнал с точным откатом **собственных** изменений по доменам, без затрагивания уже существующих (E8).
4. Политика допуска локальной LLM на основе давления, тренда swap и компрессии и пробного запуска вместо `Free + Inactive`.

Это и есть обоснование нового инструмента. Остальное, включая управление службами, нужно сводить к вызову встроенных механизмов.

отчёт создан

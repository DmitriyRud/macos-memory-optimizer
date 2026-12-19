# Дополнительные решения — исследование по разделу 4.4 ТЗ

Дата: 18.12.2026. Целевая машина проверена: Mac14,9, Apple M2 Pro (8P + 4E), 16 GiB, macOS 26.7.3 (25G342), SIP включён, страница 16384 байт.

## Метод и ограничения

- Метаданные GitHub (лицензия, HEAD, релизы) получены через `gh api` на дату исследования. README и исходники читались через API как **недоверенные данные**. Ничего не клонировалось в проект, не устанавливалось и не запускалось.
- Полностью прочитан исходный код только одного проекта: MacOS-Services-Controller-Script, 244 строки bash. У остальных open-source проектов прочитаны README и отдельные файлы, что указано в тексте. Для закрытых продуктов использованы только публичные страницы разработчиков.
- Проверки на этом Mac выполнялись только на чтение. Они помечены **[ВОСПР]**, команды перечислены в [authoritative-sources.md](authoritative-sources.md), раздел «Эксперименты».
- Обозначения: **[КОД]** — проверено в исходнике; **[DOC]** — утверждение со страницы/README, не проверено; **[ВОСПР]** — воспроизведено командой.

## Сводка

| Проект | Лицензия | Последнее обновление | Tahoe 26 | Apple Silicon | Вердикт |
|---|---|---|---|---|---|
| Lingon / Lingon Pro | Закрытая (Lingon бесплатный, Pro $23.99) | Lingon 10.7, Pro 10.3, «Updated for macOS 27»; дата не указана | Заявлена: «works perfectly with Sequoia and Tahoe» [DOC] | «Optimized for Apple Silicon» [DOC] | REFERENCE |
| App Cleaner & Uninstaller (Nektony) | Закрытая, freemium/подписка | 10.0.4 (Dec 2026) [DOC] | Косвенно; явное упоминание Tahoe только для AI-функции [DOC] | Intel и Apple Silicon [DOC] | REFERENCE |
| KnockKnock (Objective-See) | GPL-3.0 | v4.1.0, 15.09.2026, коммит `914f2c0` | Не названа явно; 4.1.0 — «macOS 27 compatibility» [DOC] | Нативно с 2.2.0 [DOC] | REFERENCE |
| MacOS Services Controller (`1970sRedux/MacOS-Services-Controller-Script`) | GPL-3.0 | 25.07.2026, коммит `c93ff8a3246e` | Не заявлена («tested on recent versions») | Не заявлена (bash, не зависит от архитектуры) | REJECT |
| LD Manager (`roeehrl/ldmanager`) | MIT | v0.1.5, 13.11.2026, коммит `6db59a2` | **Требует macOS 26+** [DOC] | Не указано явно; Swift 6.2, notarized | REFERENCE (сильный) |
| osquery | Apache-2.0 OR GPL-2.0-only | 5.24.1, 29.10.2026; HEAD `0658171` 17.12.2026 | CI тестирует macOS 14/15, не 26 [DOC] | arm64 в CI [DOC] | REFERENCE |
| launchk (`intellekthq/launchk`) | MIT | 0.3.1, 07.06.2025, коммит `6f5f09e` | Не заявлена | Не указано | REFERENCE |
| macos-debloat-zh (`nextwa`) | MIT | v0.3.0, 08.10.2026, коммит `a4c378d` | macOS 26/27 [DOC] | Опыты на Apple Silicon [DOC] | REFERENCE (частично REJECT) |
| macos-debloat (`bilelarfaoui`) | MIT | 20.10.2026, коммит `87915a0` | Не заявлена; автор тестировал только на заглушках [DOC] | Не указано | REFERENCE |
| macos-debloater (`blessed0x`) | **Нет лицензии** | 13.09.2026, коммит `bd8b5f0` | Заявлены 12–15, 26, 27 [DOC] | Не указано | REJECT |
| macos-optimizer-skill (`Meidanlong`) | **Нет лицензии** | 23.10.2026, коммит `48935a4` | Не заявлена | Не указано | REFERENCE (только принципы) |
| macmon (`vladkens`) | MIT | v0.12.3, 16.12.2026 | «Tested on macOS 14 and later» [DOC] | Только Apple Silicon | REFERENCE |
| Stats (`exelban`) | MIT | v3.1.4, 13.12.2026 | Не проверялось | Не проверялось | REFERENCE (код не изучался) |
| mac-memory-guard (`TomGranot`) | MIT | 08.06.2026, коммит `f9364fa` | Не заявлена | Не указано | REJECT (архитектура), идеи UX |
| Pearcleaner (`alienator88`) | Apache-2.0 + Commons Clause | 5.4.3, 26.11.2025; HEAD 22.06.2026 | Не проверялось | Не проверялось | REFERENCE (код не изучался) |
| DumpBTM (Objective-See) | GPL-3.0 | 18.10.2023, коммит `19ba380` | Не проверялось; формат `.btm` версионируется | Не проверялось | REFERENCE |
| Встроенные средства macOS | Часть ОС | macOS 26.7.3 | Да [ВОСПР] | Да [ВОСПР] | ADOPT как источники данных |

**Что значит «MacOS Services Controller».** Проекта с таким точным названием поиск не нашёл. Ближайший — `1970sRedux/MacOS-Services-Controller-Script`, найден поиском GitHub по имени репозитория. Предположение, что ТЗ имело в виду именно его, **не подтверждено**. Если имелся в виду другой продукт, нужна ссылка.

---

## 1. Lingon / Lingon Pro

Источник: https://www.peterborgapps.com/lingon/, доступ 18.12.2026, вся информация на одной странице.

- **Редакции.** Lingon бесплатный, из Mac App Store, планирует задачи пользователя без root. Lingon Pro (бывший Lingon X) — «a fully featured launchd editor. It can also monitor all tasks in the background». Pro умеет задачи от root и для других пользователей, стоит $23.99 разово, продаётся через FastSpring, не через App Store. Исходный код не публикуется.
- **Версии.** Lingon 10.7 и Pro 10.3 с пометкой «Updated for macOS 27 Golden Gate». Дат релизов нет. Совместимость: «macOS 14 Sonoma or later (works perfectly with Sequoia and Tahoe)», «Optimized for Apple Silicon» [DOC].
- **Системные службы.** Явно сказано, что Background Items «it is not possible to change these in any way». Отключённые системные задачи «there isn't an easy way to change this in the system». Для системных задач можно только сохранить заметку. SIP и запечатанный том не обсуждаются.
- **Наблюдение и откат.** Статус и PID обновляются каждые несколько секунд. Есть фильтр системного журнала по задаче, таймлайн запусков на месяц, Undo и ревизии (Revert To) при редактировании, экспорт и импорт задач. Агент `com.peterborgapps.LingonProAgent` следит за каталогами задач и сам перезапускается.
- **Чего нет:** диагностики памяти, анализа зависимостей, dry-run, показа команд launchctl.

**Вердикт: REFERENCE.** Закрытый продукт, переносить нечего. Полезны идеи UX: таймлайн будущих запусков (`StartCalendarInterval`) и ревизии конфигурации. Его же ограничения подтверждают нашу позицию: Background Items и системные задачи в Tahoe штатно не изменяются. Постоянный фоновый агент противоречит п. 9 раздела 21 ТЗ.

## 2. App Cleaner & Uninstaller (Nektony)

Источники, доступ 18.12.2026: https://nektony.com/knowledge/app-cleaner-uninstaller-overview, https://nektony.com/help/app-cleaner/extensions, https://nektony.com/mac-app-uninstaller (статья, а не страница продукта).

- **Startup Programs:** «manage Login Items, Launch Agents, and System Daemons in a single view». Отключение — «without deleting the file itself». Удаление plist с диска возможно, но «Not every item can be deleted». По умолчанию файлы перемещаются в Корзину. Отдельный режим «Delete items permanently» необратим [DOC].
- **Extensions:** браузерные расширения, Screen Savers, Settings Panes, Internet Plugins, Widgets. Spotlight-плагины не упомянуты [DOC].
- **Remains:** «finds service files left behind by apps you've already deleted». Это закрывает пункт ТЗ об остаточных компонентах удалённых программ [DOC].
- **Версия:** 10.0.4 (Dec. 2026). Совместимость: «Intel and Apple Silicon, macOS 12.0+» по обзору. Другая страница загрузки, по поисковой выдаче, указывает 11.0–27. Расхождение не разрешено. Отдельно: «AI App Summary» требует Tahoe и Apple Silicon [DOC].
- **Память:** заявлений об экономии RAM нет, автозагрузка продаётся как ускорение загрузки [DOC].
- **Привилегии:** Full Disk Access «optional but recommended». Без него часть остатков не находится [DOC].

**Вердикт: REFERENCE.** Закрытый код. Полезны модель «отключить без удаления файла» и инвентаризация остатков удалённых приложений, включая отдельную категорию расширений без родительского приложения. Удаление plist в наш продукт не переносим: ТЗ § 11 запрещает удалять системные plist, а для сторонних удаление хуже обратимого отключения.

## 3. KnockKnock (Objective-See)

Источники, доступ 18.12.2026: https://objective-see.org/products/knockknock.html, https://github.com/objective-see/KnockKnock/releases, https://github.com/objective-see/KnockKnock (LICENSE — GPL-3.0). Файл changelog на сайте устарел и заканчивается на 2.3.0 (2021).

- **Охват, 20 категорий** [DOC]: Authorization Plugins, Browser Extensions, Background Managed Tasks (BTM: «login items, launch agents, launch daemons, and more»), Cron Jobs, Directory Service Plugins, Dock Tile Plugins, Event Rules, Extensions and Widgets, Kernel Extensions, Launch Items, Library Inserts, Library Proxies, Login Items, Login/Logout Hooks, Periodic Scripts, Quicklook Plugins, Spotlight Importers, Startup Scripts, Shell Configuration Files, System Extensions.
- **Только чтение:** «By design, KnockKnock simply lists persistently installed software». Действий удаления или отключения нет [DOC].
- **Подписи:** элементы помечаются как подписанные Apple, третьей стороной или без подписи. Элементы Apple по умолчанию скрыты. VirusTotal подключается только по желанию, с собственным ключом пользователя, и отключается флагом `-skipVT` [DOC].
- **CLI:** `-whosthere`, `-pretty`, `-apple`, `-skipVT`, вывод в JSON. Root даёт более полный скан, в 4.1.0 появилась настройка «always run as root». При первом запуске запрашивается Full Disk Access [DOC].
- **Версии:** v4.0.0–4.0.3 (декабрь 2025) улучшили перечисление BTM. v4.1.0 (15.09.2026): «macOS 27 compatibility, hardening, & root support», переработка обработки launchd overrides. Поддержка: «macOS 10.15+». Tahoe явно не названа, M1 нативно с 2.2.0 [DOC].

**Вердикт: REFERENCE.** Список категорий — лучший из найденных чек-листов полноты для Service Inventory (§ 6.4). Он показывает, что в ТЗ не хватает Authorization Plugins, Spotlight Importers, QuickLook Plugins, periodic и shell-конфигураций. GPL-3.0 — копилефт: копирование кода обязывает распространять наш продукт под GPL. Переносим только идеи. Допустим опциональный сценарий «пользователь сам запускает KnockKnock CLI и передаёт JSON для сверки», но не как зависимость.

## 4. MacOS Services Controller (`1970sRedux/MacOS-Services-Controller-Script`)

Репозиторий: https://github.com/1970sRedux/MacOS-Services-Controller-Script, GPL-3.0, три коммита за 25.07.2026, HEAD `c93ff8a3246e`, ★2, 0 форков. Прочитаны README и весь `macservicecontrolv3.sh` [КОД]. Скрипт не запускался.

**Что делает.** Интерактивное меню bash. Перечисляет plist в четырёх каталогах и даёт для выбранной службы Load (`bootstrap`), Unload (`bootout`), Enable, Disable или Info.

**Найденные дефекты** [КОД, один подтверждён ВОСПР]:

1. **Неверный домен для пользовательских агентов.** Для `~/Library/LaunchAgents` используется `user/<uid>` (`domain_for_path`, стр. 126–133). Статус же берётся из `launchctl list` в контексте GUI-сессии (стр. 40). По [launchctl(1)](/usr/share/man/man1/launchctl.1) GUI- и user-домены имеют «discrete sets of services». **[ВОСПР]** На этом Mac в `gui/501` 427 служб, в `user/501` — 69. `com.apple.SafariLaunchAgent` есть только в `gui/501`. Отключение в `user/501` не отключает задание в `gui/501`.
2. Агенты из `/Library/LaunchAgents` отправляются в домен `system` через `sudo` (стр. 146–159). Это неверно для per-user агентов.
3. Метка берётся из имени файла, а не из ключа `Label` (стр. 55). `/System/Library/LaunchAgents`, `/Library/Apple/...` и Cryptex-каталоги не сканируются.
4. `sudo launchctl list` и `sudo launchctl print-disabled system` вызываются при **каждом** обновлении списка, даже для простого просмотра (стр. 46–48).
5. Нет снимка состояния, журнала, dry-run и защиты системных меток. Восстановление ручное (README «Recovering from a mistake»).
6. README предлагает отключить SIP для изменения защищённых служб. Это запрещено ТЗ (§ 4.1, § 11).

**Полезное:** действие Info только читает и показывает plist, фактический исполняемый файл и подпись (`codesign -dv`). Хорошая идея для `mmo explain`.

**Вердикт: REJECT.** Как код и как подход — небезопасен и некорректен по доменам. GPL-3.0 дополнительно исключает перенос. Идея Info учтена в архитектуре.

## 5. Актуальные open-source debloat-инструменты (2026)

### 5.1 `nextwa/macos-debloat-zh` — MIT, v0.3.0, 08.10.2026

Производная от `zhaoyangtop/macos-debloat` и `OleksandrKrupko/mac-os-debloat` (обе MIT, указано в README) [DOC].

- **Лучше исходного mac-os-debloat** [DOC]: снимок «сохраняет пользовательский и системный домены, каждый со своим исходным состоянием отключения». Восстановление не перезаписывает исходный снимок. Статусы разделены: «disabled but still running», «mixed configuration across domains», «allowed, on-demand». Честная оговорка: восстанавливается конфигурация запуска, а не PID и содержимое памяти.
- **Панель памяти:** давление, компрессор, wired, файловый кэш, swap, footprint и RSS по приложениям с группировкой helper-процессов. Код не проверялся.
- **Опасное:** «освобождение кэшей» через `memory_pressure -S -l warn -s 1`, то есть имитацию давления на 1 с. Требует прав администратора. Это прямо противоречит ТЗ § 9 («не используй … искусственное создание давления на память как обычный механизм») и рекомендации Apple в `dispatch/source.h` SDK 26.5: при повышенном давлении приложениям «should NOT traverse and discard existing caches» [ВОСПР — заголовок прочитан локально]. Режим `--attempt-protected` пробует менять службы с меткой SIP.
- **Вердикт: REFERENCE** для модели статусов и снимков по доменам. **REJECT** для механизма «освобождения памяти» и попыток менять защищённые службы.

### 5.2 `bilelarfaoui/macos-debloat` — MIT, 20.10.2026

- Dry-run по умолчанию: без `--apply` ничего не меняется. Изменения пишутся в `~/.macos-debloat/<timestamp>/`. **Восстановление возвращает ключ `defaults` к прежнему значению или удаляет его, если до запуска он не был задан** — это правильная семантика «вернуть отсутствие» [DOC].
- Не использует sudo. Явно говорит, что системные приложения на запечатанном томе удалить нельзя [DOC].
- Автор: «tested … against stubbed `defaults` and `launchctl`, not on a real Mac». CI запускает только dry-run [DOC].
- **Вердикт: REFERENCE** для семантики точного отката (значение / отсутствие) и тестов на заглушках. Каталог агентов и настройки не переносим.

### 5.3 `blessed0x/macos-debloater` — без лицензии, 13.09.2026

- **Требует для реальных запусков** `csrutil enable --without fs`, то есть частичного отключения SIP. В режиме 4 есть опции отключения FileVault, `thermalmonitord` и `hibernatemode 0`. Ставит собственный LaunchDaemon для sysctl. Поддерживает «тихое» применение через MDM-конфиг, который сам служит разрешением [DOC].
- **Полезная мысль:** «Services disabled is not the same as memory reclaimed». Без `KeepAlive` задание запускается по требованию и в простое ничего не держит. Утверждение «on a stock Sequoia install only 7 of the 200 resolved entries are always resident» **не проверено** и относится к 15.x [DOC].
- **Вердикт: REJECT.** Нарушает запреты ТЗ § 11 (SIP, FileVault, системный daemon), лицензии нет. Эвристику «KeepAlive = кандидат на резидентность» берём как гипотезу с обязательным измерением, а не как оценку экономии.

### 5.4 Прочие

- `zhaoyangtop/macos-debloat` (MIT) и `zhaoyangtop/macos-disable-bloat-services` (MIT) — китаеязычные массовые отключатели, основа 5.1. Код не изучался.
- `OleksandrKrupko/mac-os-debloat` — см. [mac-os-debloat.md](mac-os-debloat.md), вердикт REFERENCE.
- В Gist много скриптов массового отключения (например, «Disable Sequoia Bloatware»). Это не проекты: нет отката и лицензии, есть комментарии о поломках. REJECT без детального анализа.

## 6. Performance-скиллы для AI-агентов

### 6.1 `Meidanlong/macos-optimizer-skill` — без лицензии, 23.10.2026, `48935a4`

Прочитаны `SKILL.md` и фрагменты `scripts/mem_diagnose.sh` [КОД].

- **Хорошие принципы:** три уровня (L1 — только чтение, L2 — советы, L3 — действия). Любая запись — список, подтверждение пользователя и повторная проверка. Без `sudo`, `purge` и `killall`. Если давление «зелёное», явно сказать «ничего делать не нужно».
- **Ошибочная метрика:** цвет давления считается по доле `Pages free`: больше 30% — зелёный, 15–30% — жёлтый, иначе красный (стр. 99–106). **[ВОСПР]** В снимке 12:54 на этом Mac `Pages free` = 15351 из 1048576 страниц, около 1,5%. Скилл показал бы «красный», хотя ядро сообщало `kern.memorystatus_vm_pressure_level = 1` (normal). Топ процессов строится по RSS.
- **Вердикт: REFERENCE** только для процессных принципов. Лицензии нет, код не переносим. Метрики противоречат ТЗ § 6.2.

### 6.2 `skalinets/mac_optimizer`

См. [mac_optimizer.md](mac_optimizer.md), вердикт REFERENCE.

### 6.3 Вывод по скиллам

Ни один найденный скилл не опирается на `phys_footprint` и уровень давления ядра. Ни у одного нет журнала изменений и отката. Принцип «агент только рекомендует, изменения идут через проверяемый исполнитель» в обоих проектах держится на тексте промпта, а не на разрешениях. Это подтверждает требование ТЗ § 15: изменения только через CLI-исполнитель.

## 7. Инструменты анализа launchd

### 7.1 LD Manager (`roeehrl/ldmanager`) — MIT, v0.1.5, 13.11.2026

README прочитан полностью, код не изучался [DOC].

- **Только macOS 26+.** Swift 6.2/SwiftUI, приложение подписано и notarized. CLI `ldm` поставляется в бандле.
- **Модель статуса:** «reads every layer launchd has — the plist on disk, whether it's loaded, the enable/disable override, the Login Items switch, the PID, the launch count and the last exit code». Из этих слоёв собирается один статус: running, waiting, failed, disabled, off in Login Items, not loaded или invalid. Это почти дословно требование ТЗ § 6.4 о разделении состояний.
- **Контракт CLI:** `--json`; `--dry-run` печатает «the exact `launchctl` commands»; документированные коды выхода 0–7 и 64; цвет отключается без TTY и при `NO_COLOR`. Перед каждым сохранением plist показывается diff и делается резервная копия.
- **Безопасность:** службы Apple только для чтения. Изменения `/Library` проходят через запрос администратора или опциональный helper, одобряемый один раз. Флаг `--background` перечитывает BTM, и «macOS asks for your password each time». Это согласуется с нашим наблюдением: `sfltool dumpbtm` требует прав администратора.
- **Чего нет:** памяти, зависимостей, рекомендаций по оптимизации.
- **Вердикт: REFERENCE, сильный.** Ближайший по духу проект: модель состояний, контракт CLI, коды выхода, dry-run с точными командами. MIT допускает перенос кода с сохранением уведомления, но стек Swift. Рекомендуется переносить проектные решения, а не код. Если позже понадобится нативный Swift-хелпер, код можно изучить отдельно.

### 7.2 osquery — Apache-2.0 OR GPL-2.0-only, 5.24.1, 29.10.2026

- Таблицы `launchd`, `launchd_overrides`, `startup_items` и `processes` только читают. В `startup_items.status` для macOS — комбинация enabled/allowed/notified/hidden, то есть данные BTM. В `processes.total_size` на macOS — «footprint» [КОД, спецификации `specs/*.table` @ `0658171`].
- **Устаревание на Tahoe:** `launchd_overrides` читает `/var/db/launchd.db/%/overrides.plist` [КОД, `osquery/tables/system/darwin/launchd.cpp`]. Актуальное состояние enable/disable хранится в `/private/var/db/com.apple.xpc.launchd/disabled.plist` и `disabled.<uid>.plist`: **[ВОСПР]** файлы есть, обновлены 18.12.2026, `com.apple.Siri.agent => true` есть только там. Таблица `launchd_overrides` на Tahoe, вероятно, неполна. osquery при этом не запускался.
- CI тестирует macOS 14 и 15, не 26 [DOC, `docs/wiki/installation/install-macos.md`].
- **Вердикт: REFERENCE.** Схемы таблиц — хороший образец модели данных. Как зависимость тяжёл для CLI без фонового процесса, а на Tahoe есть признаки устаревания.

### 7.3 launchk (`intellekthq/launchk`) — MIT, 0.3.1, 07.06.2025

TUI на Rust. Опрашивает launchd напрямую через XPC: `dumpstate`, `procinfo` без root, `csrinfo` [DOC]. Использует **приватные** интерфейсы XPC/launchd, обновлялся больше полугода назад, поддержка Tahoe не заявлена. **REFERENCE.** Зависимость от приватного протокола launchd для нас неприемлема: ТЗ просит предпочитать официальные механизмы.

### 7.4 Прочие launchd-инструменты

- `ProcursusTeam/launchctl` (BSD-2-Clause) — открытая реализация `launchctl` из jailbreak-сообщества, нужна только для понимания протокола. REFERENCE.
- `glowinthedark/pylaunchd` (Apache-2.0, v0.2, 24.06.2026) — GUI на Python. Не изучался.
- `eddiezane/lunchy` (MIT, 2021) — обёртка над legacy `load/unload`, устарела. REJECT.
- `DumpBTM` (GPL-3.0, 2023) — открытая версия `sfltool dumpbtm`, разбирает `BackgroundItems-v*.btm`. Нужен Full Disk Access, формат версионируется (v4 → v7 уже в macOS 13) [DOC]. REFERENCE: показывает, что BTM — отдельный источник истины для Login Items и Background Items.

### 7.5 Встроенные средства macOS (основа для ADOPT)

Все проверены на этом Mac, подробности в [authoritative-sources.md](authoritative-sources.md):

- `launchctl print-disabled gui/501|system`: явные `enabled`/`disabled`; отсутствие записи — значение по умолчанию [ВОСПР]. `launchctl print <service-target>` даёт путь, состояние, PID, last exit code и runs [ВОСПР]. Формат не является API (man).
- `launchctl blame <service-target>`: ближайшая причина запуска. Для Safari вернулось `xpc event` и `ipc (mach)` [ВОСПР]. Man: «only intended for debugging».
- `pluginkit -m -p com.apple.widgetkit-extension`: 42 зарегистрированных расширения, включая `com.apple.Safari.SafariWidgetExtension` [ВОСПР]. Флаг `-e use|ignore|default` меняет «user election», значение `default` возвращает исходное. Влияние `ignore` на запуск и память WidgetKit-расширения **не проверено**.
- `sfltool dumpbtm`: в этой сессии запросил право `system.privilege.admin` и завершился ошибкой авторизации [ВОСПР]. Без прав администратора инвентаризация BTM — **UNKNOWN**.
- `footprint`, `top`, `vmmap`, `vm_stat`, `sysctl`: см. архитектурный обзор.

## 8. Утилиты управления фоновыми приложениями и мониторинга

| Проект | Подход | Что полезно | Чего избегать |
|---|---|---|---|
| macmon (MIT, v0.12.3) | Метрики без sudo через приватный IOReport API, процесс → «responsible app» [DOC] | Группировка по ответственному приложению, например Safari для WebKit-хелперов. Решает проблему PPID=1 у XPC-служб | Приватный API; энергия чужих процессов недоступна без root [DOC] |
| Stats (MIT, v3.1.4) | Мониторинг в строке меню | Возможный ориентир по сбору метрик | Код не изучался, выводов нет |
| mac-memory-guard (MIT) | LaunchAgent каждые 30 с, сигнал — `memory_pressure` и swap, диалог «закрыть одно приложение» [DOC] | Агрегация helper-процессов по приложению, мягкое завершение по одному, «free RAM is supposed to be near zero» | Постоянный фоновый агент и `purge` противоречат ТЗ § 9, § 21 |
| Pearcleaner (Apache-2.0 + Commons Clause) | Деинсталлятор и поиск остатков | Возможный ориентир для остатков удалённых приложений | Commons Clause запрещает продажу — это не OSI-лицензия. Код не изучался |
| procguard (MIT) | Супервизор процессов с лимитами памяти | — | Фоновый супервизор вне модели ТЗ |

## 9. Проекты с потенциально более безопасным подходом (выбраны самостоятельно)

1. **LD Manager** — многослойная модель состояния launchd, `--dry-run` с точными командами, коды выхода, Apple-службы только для чтения, macOS 26+.
2. **KnockKnock** — только чтение, широкая таксономия механизмов персистентности, проверка подписей, сетевые функции по согласию.
3. **osquery** — декларативная модель данных и неизменяемые таблицы. Пример разделения «сбор → запрос» без побочных эффектов.
4. **macos-debloat-zh** — снимки по доменам и статус «disabled but running». Одновременно пример того, чего не делать: искусственное давление и `--attempt-protected`.
5. **bilelarfaoui/macos-debloat** — dry-run по умолчанию и точная семантика отката «значение или отсутствие».

Общий вывод: безопаснее всего проекты, которые **по умолчанию только читают**, хранят исходное состояние **по каждому домену** и показывают **точные команды** до применения. Ни один найденный инструмент не измеряет фактическую экономию памяти от своих действий. Эта ниша свободна и составляет главную ценность нашего проекта.

## 10. Проверено и не проверено

**Проверено:** лицензии и HEAD всех перечисленных репозиториев через GitHub API на 18.12.2026; полный код MacOS-Services-Controller-Script; спецификации таблиц и путь overrides в osquery; фрагменты `mem_diagnose.sh`; локальные факты, помеченные [ВОСПР].

**Не проверено:** все заявления о поддержке Tahoe и Apple Silicon с пометкой [DOC]; функциональность закрытых продуктов (Lingon, Nektony); код LD Manager, macmon, Stats, Pearcleaner, pylaunchd, macos-debloat-zh; влияние `pluginkit -e ignore`; полнота `launchd_overrides` в osquery на Tahoe — osquery не запускался.

отчёт создан

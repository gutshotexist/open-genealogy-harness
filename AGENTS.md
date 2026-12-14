# Руководство для ИИ-агентов

Этот файл читают Claude Code, Codex и другие агенты, которые работают
в репозитории. Он описывает, как вести генеалогическое исследование с помощью
harness. Человеку он тоже полезен как краткая инструкция.

## Что это за репозиторий

Набор инструментов для доказательного поиска предков по архивам России,
Украины и Беларуси:

- `genealogy` (CLI, пакет `genealogy_toolkit/`) — база доказательств SQLite +
  FTS5, очередь задач, загрузки с SHA-256, OCR/HTR, браузерные сессии, CapSolver;
- `connectors/` — скрипты для публичных каталогов и баз (Яндекс Архив, СОДД,
  РГИА, РГБ, HRYC, «Память народа», «Памяти героев Великой войны», МККК,
  Internet Archive, Knihi, OneDrive, Wikimedia Commons, FamilySearch через CamoFox);
- `tools/camofox/` — установка браузера CamoFox;
- `genealogy_platform/` + `review-ui/` — многопользовательский API и веб-кабинет;
- `docs/methodology.md` — **обязательная** методика;
- `docs/best-practices.md` — рекомендуемый сетап (сервер + агент + Gramps Web);
- `deploy/gramps-web/` — Docker Compose для Gramps Web (витрина готового дерева);
- `templates/case/` — шаблон досье;
- `cases/` — дела пользователя (в git не попадают).

## Обязательные правила

1. Перед любым исследованием прочитайте `docs/methodology.md`.
2. Факт = чтение, сверенное со сканом, + точный локатор. Вывод OCR, HTR или
   LLM никогда не записывается как `documented` без визуальной проверки.
3. Каждый отрицательный результат — со строгой границей: какие листы и кадры
   просмотрены, в каком качестве, что проверять дальше.
4. Не объединяйте людей только по фамилии.
5. Скачивайте через `genealogy fetch`, `browser-fetch`, `archive-scan` —
   чтобы у файла был SHA-256 и запись в базе.
6. **Доступ.** Не обходите платный доступ, подписки и авторизацию. Логин
   выполняет человек в видимом браузере. CapSolver используется только для
   токенных капч; для интерактивных проверок (флажок Turnstile, слайдер,
   «выберите картинки») ставьте задачу в `needs_input` и сообщите человеку.
7. Ключи и токены — только из переменных окружения. Не печатайте и не
   сохраняйте cookies, заголовки авторизации и подписанные URL.
8. Соблюдайте вежливые задержки к серверам архивов (параметр `--delay`
   коннекторов); не запускайте массовое зеркалирование целых фондов.
9. Данные дела живут в `cases/<slug>/`. Не коммитьте их в этот репозиторий.

## Начало нового дела

```bash
cp -r templates/case cases/<slug>
uv run genealogy --db cases/<slug>/evidence.sqlite3 init
# заполнить cases/<slug>/INTAKE.md и seed.json
uv run genealogy --db cases/<slug>/evidence.sqlite3 import-seed cases/<slug>/seed.json
```

## Рабочий цикл агента

1. **Прочитать** `cases/<slug>/README.md`, `SOURCE_LOG.md`, `ATTENTION_QUEUE.md`.
2. **Выбрать** верхнюю задачу очереди или задачу из брифа.
3. **Локализовать** источник до шифра и кадров; записать локатор в `SOURCE_LOG.md`.
4. **Получить** кадры (порядок попыток — методика, шаг 3).
5. **Распознать**: `genealogy ingest <files> --ocr --preset handwriting`
   (рукопись) или `--preset table --ensemble` (печать, таблицы).
6. **Найти** кандидатов: `genealogy search "<вариант фамилии> <село>"`,
   затем сплошной просмотр блока.
7. **Показать** человеку кандидатов с кадром и координатами строки.
   Утверждение `documented` — только после его подтверждения.
8. **Записать** результат: `SOURCE_LOG.md` (со статусом и границей),
   `claim-add` для подтверждённых утверждений, обновить `ATTENTION_QUEUE.md`.
9. Если онлайн-маршрут исчерпан — составить запрос
   (`templates/case/ARCHIVE_REQUEST.md`) и запись в `ARCHIVE_REQUEST_LEDGER.json`.

## Параллельные агенты

Для большого дела оркестратор раскладывает работу на узкие задачи — одна
гипотеза или одно дело на агента — и выдаёт брифы по
`templates/case/agents/AGENT_BRIEF.md`. Правила:

- агенты пишут только свои отчёты `cases/<slug>/agents/agent_NN_*.md`;
- общие файлы (`seed.json`, `SOURCE_LOG.md`, дерево) обновляет оркестратор
  после сведения отчётов;
- ключевые чтения (двор, запись о крещении, на которых держится связь)
  делают два агента независимо, затем оркестратор сводит их в консенсус;
- синтез: таблица доказанной последовательности, отвергнутые маршруты,
  обновлённая очередь внимания.

## Полезные команды

```bash
uv run genealogy stats
uv run genealogy search "Орлов Никольское"
uv run genealogy person-show <key>
uv run genealogy archive-scan <dir> --queue-ocr && uv run genealogy queue-work --drain
uv run genealogy ocr-analyze <page.jpg> --preset handwriting      # без записи в базу
uv run genealogy browser-open <session> <url> --headed --allowed-domains '<домены>'
uv run genealogy captcha-solve --mode turnstile --website-url <url> --website-key <key> --enqueue
```

Полное описание — в [README.md](README.md) и `uv run genealogy <команда> --help`.

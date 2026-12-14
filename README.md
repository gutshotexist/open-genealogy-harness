# Open Genealogy Harness

Инструментарий для доказательного поиска предков по архивам России, Украины
и Беларуси: от поиска шифра дела до распознанной рукописи XVIII века и
проверенного утверждения в базе доказательств. Работает локально, данные
остаются у вас. Рассчитан и на человека с терминалом, и на ИИ-агента
(Codex, DeepSeek, OpenCode), который ведёт исследование по методике.

> Машина подсказывает, человек решает. OCR, HTR и ответы LLM — поисковые
> подсказки. Фактом становится только чтение, сверенное со сканом и
> привязанное к точному архивному локатору.

## Что внутри

| Компонент | Что делает |
|---|---|
| **CLI `genealogy`** (`genealogy_toolkit/`) | база доказательств SQLite + FTS5 (люди, места, источники, документы, OCR-страницы, утверждения с уровнем доказанности); инвентаризация архива с SHA-256; надёжная очередь задач с повторами; загрузки с проверкой контрольной суммы |
| **Распознавание кириллицы** | рукописи — локальная модель NAF [`cyrillic-large-handwritten`](https://huggingface.co/Kansallisarkisto/cyrillic-large-handwritten) (TrOCR, Apache-2.0, CER 4,06% на тесте авторов) + сегментация строк Kraken; печать и таблицы — ансамбль Tesseract с выравниванием, бинаризацией и удалением линий; всё без облака и API |
| **Браузер и доступ** | изолированные браузерные профили (`agent-browser`) с ручным входом пользователя; [CamoFox](tools/camofox/) для страниц, которые не отвечают обычному HTTP-клиенту; [CapSolver](https://www.capsolver.com/) для токенных CAPTCHA |
| **Коннекторы** (`connectors/`) | ~35 скриптов для Яндекс Архива, СОДД, РГИА, РГБ, HRYC/НИАБ, «Памяти народа», «Памяти героев Великой войны», картотеки МККК, Internet Archive, Knihi, OneDrive, Wikimedia Commons, FamilySearch через CamoFox, публичных Telegram-каналов |
| **Каталог источников** (`data/sources.json`) | 65 ресурсов по 10 категориям с проверкой доступности ссылок |
| **Методика и агенты** | [доказательный цикл](docs/methodology.md), [лучшие практики](docs/best-practices.md), [AGENTS.md](AGENTS.md), навык Claude Code `genealogy-research`, шаблоны досье, журнала источников, архивных запросов |
| **Витрина дерева (Gramps Web)** | готовый [`deploy/gramps-web/`](deploy/gramps-web/README.md) для просмотра и показа семье подтверждённой родословной (интерактивное дерево, веерная диаграмма, хронология, источники) |
| **Платформа** (`genealogy_platform/`, `review-ui/`) | многопользовательский API (FastAPI, PostgreSQL, MinIO, JWT, роли), LLM-планировщик исследований, веб-кабинет с проверкой чтений |

## Быстрый старт

Нужны Python 3.10+, [uv](https://docs.astral.sh/uv/), для OCR —
`tesseract-ocr` с языком `rus` и `poppler-utils`.

```bash
git clone <url> open-genealogy-harness && cd open-genealogy-harness
uv sync --group dev

# база с вымышленной демо-семьёй
uv run genealogy init
uv run genealogy import-seed            # examples/demo_seed.json
uv run genealogy stats
uv run genealogy search "Орлов Никольское"
uv run genealogy person-show anna-petrovna-orlova
```

Ubuntu/Debian:

```bash
sudo apt install tesseract-ocr tesseract-ocr-rus poppler-utils
```

### Распознавание рукописей

```bash
bash scripts/setup_local_htr.sh   # NAF TrOCR (2,4 ГБ) + CRNN, ревизии и SHA-256 закреплены
bash scripts/setup_kraken.sh      # Kraken: сегментатор строк

uv run genealogy ocr-analyze page.jpg --preset handwriting           # без записи в базу
uv run genealogy ingest scans/ --recursive --ocr --preset handwriting
uv run genealogy ingest table.jpg --ocr --preset table --ensemble
```

Движки рукописей: `--htr-engine local-trocr` (по умолчанию),
`local-crnn` (быстрее, слабее на русском), `kraken` (Party целиком,
для экспериментов). Подробности и замеры — [docs/ocr.md](docs/ocr.md).

### Архив и очередь

```bash
uv run genealogy archive-scan ~/scans --queue-ocr     # SHA-256, документы, OCR в очередь
uv run genealogy queue-work --drain                   # обработать всё и выйти
uv run genealogy queue-status
uv run genealogy queue-list --status failed
```

Задания: `queued`, `running`, `retry_wait`, `succeeded`, `failed`,
`needs_input`, `cancelled`. Несколько воркеров, повторы с увеличивающейся
задержкой, возврат зависших заданий.

### Загрузка с контрольной суммой

```bash
uv run genealogy fetch 'https://example.org/scan.jpg' \
  --source-key my-source-1 --title 'Метрическая книга, 1861, л. 12' \
  --expected-sha256 <sha256>
```

### Сайты со входом

```bash
npm install -g agent-browser
uv run genealogy browser-open familysearch 'https://www.familysearch.org/' --headed \
  --allowed-domains 'familysearch.org,*.familysearch.org'
# войдите в открывшемся окне сами
uv run genealogy browser-save-state familysearch
uv run genealogy browser-fetch familysearch '<url кадра>' --source-key fs-1 --filename page.jpg
```

Логин и пароль никогда не передаются в аргументах. Сохранённый state
(cookies) создаётся с правами `0600` и лежит в `artifacts/` вне git.

### CamoFox и CapSolver

Оба включены в стандартный набор; ключей в репозитории нет.

```bash
tools/camofox/setup.sh && tools/camofox/run.sh        # http://127.0.0.1:9377

export CAPSOLVER_API_KEY=...                          # ваш ключ, только в окружении
uv run genealogy captcha-solve --mode turnstile \
  --website-url 'https://example.org/' --website-key SITE_KEY \
  --browser-session my-session --enqueue
uv run genealogy queue-work --once --kind captcha
```

Границы: CapSolver решает токенные задачи (reCAPTCHA v2/v3, Turnstile-токен,
текст с картинки, поддерживаемые модули VisionEngine). Интерактивные
проверки (флажок, слайдер, «выберите картинки») не автоматизируются —
задание переходит в `needs_input`, и человек проходит проверку сам. CamoFox
делает отпечаток браузера согласованным, но не гарантирует прохождение
Cloudflare. Платный доступ и подписки не обходятся.

### Коннекторы

```bash
uv sync --extra connectors && uv run python -m camoufox fetch   # для браузерных
uv run python connectors/memorial/query_pamyat_naroda_exact.py --help
node connectors/yandex_archive/fetch_yandex_archive_search_json.mjs
```

Список и правила — [docs/connectors.md](docs/connectors.md).

### Платформа

```bash
cp -n .env.example .env        # задать секреты
docker compose up --build      # web :5173, API :8080, MinIO :9001
```

Демо интерфейса без бэкенда: `make web-demo`. Подробнее —
[docs/platform.md](docs/platform.md).

## Своё исследование

```bash
cp -r templates/case cases/my-family
uv run genealogy --db cases/my-family/evidence.sqlite3 init
```

Заполните `INTAKE.md` и `seed.json`, дальше — по
[методике](docs/methodology.md). Папка `cases/` в git не попадает.

С Codex, OpenCode или другим агентом с поддержкой `AGENTS.md`: откройте
репозиторий и попросите, например, «продолжи дело cases/my-family» — инструкция
`AGENTS.md` и навык `genealogy-research` подхватятся автоматически.

## Лучшие практики (сервер, агент, Gramps Web)

Оптимальный рабочий контур — развернуть репозиторий на **отдельном сервере**
(домашний мини-ПК / VPS с Docker) в паре с автономным агентом (**Codex** или
**DeepSeek**, например через подписку **OpenCode Go**):

- **Выбор модели:** **DeepSeek** сейчас уже достаточно умный, им можно спокойно
  вести всё исследование. Для оптимизации расхода можно попробовать
  **Astra 6.3 Low**, либо вообще включать максимальный режим — с текущими
  лимитами должно хватать и так. **Claude не рекомендуется** — на длинных
  автономных прогонах можно нарваться на блокировку аккаунта.
- **Реальный ориентир:** на полное исследование родословной автора вглубь до
  **~1700 года** ушло около **4 часов внимания человека**, **~40 часов работы
  агента и компьюта** и примерно **месячная квота GPT-5.6**.
- **Примитивный стартовый промпт:** сложный промпт не нужен — достаточно
  вписать всё, что видно на могильном камне (`ground_truth`), устное
  воспоминание родственников (район/уезд предков со слов бабушки) и опираться
  на базу знаний этого проекта.
- **Витрина результата в Gramps Web:** рабочие гипотезы живут в SQLite и
  `cases/`, а готовое дерево красиво оформляется в локальном
  **[Gramps Web](deploy/gramps-web/README.md)** (`cd deploy/gramps-web && docker compose up -d`).

![Демо-дерево вымышленной семьи Орловых в Gramps Web — График Отношения](docs/images/gramps-web-demo.png)

Подробный гайд с примером стартового промпта — в
**[docs/best-practices.md](docs/best-practices.md)**.

## Уровни доказанности

| Уровень | Значение |
|---|---|
| `ground_truth` | свидетельство информанта, семейный документ на руках |
| `documented` | первичный источник, чтение подтверждено человеком по скану |
| `high_probability` | несколько независимых совпадений без прямой записи |
| `working_hypothesis` | маршрут для проверки |

## Структура

```
genealogy_toolkit/   CLI: база, очередь, OCR/HTR, браузер, CapSolver, review API
genealogy_platform/  многопользовательский API
review-ui/           веб-кабинет (React)
connectors/          скрипты для источников
tools/camofox/       установка и запуск CamoFox
scripts/             установка моделей, проверка ссылок, утилиты
models/              описания моделей (веса скачиваются скриптами)
data/                каталог источников
deploy/gramps-web/   Docker Compose для Gramps Web (витрина готового дерева)
docs/                методика, лучшие практики, OCR, коннекторы, платформа
templates/case/      шаблон досье
examples/            вымышленная демо-семья (seed + GEDCOM), шаблоны поиска
cases/               ваши дела (не в git)
```

## Проверка

```bash
make check        # ruff + unittest + сборка web
```

## Известные ограничения

- Метрики качества распознавания на эталонном наборе ещё не собраны: CER
  NAF TrOCR измерен авторами модели на их данных. Это одна из первых задач
  для контрибьюторов.
- `genealogy review-serve` отдаёт JSON API проверки (`/api/documents`,
  `/api/jobs`), но текущий `review-ui` — это интерфейс платформы и ходит в
  `/api/v1`. Для проверки сканов используйте платформу или API напрямую.
- Коннекторы зависят от вёрстки и внутренних API сайтов и ломаются вместе с
  ними.
- Часть скриптов Яндекс Архива ходит через сторонний ридер `r.jina.ai`.

## Этика и право

- Соблюдайте условия использования сайтов и законы о персональных данных.
  Сведения о живых людях и документы ЗАГС младше 100 лет — особая зона.
- Не выкладывайте чужие сканы, если архив это запрещает: храните ссылку,
  шифр и SHA-256.
- Ставьте задержки между запросами и не зеркальте фонды целиком.

## Лицензия

[Apache-2.0](LICENSE). Сторонние компоненты и модели — [NOTICE](NOTICE).

# Коннекторы к источникам

Скрипты в `connectors/` сохраняют ответы публичных каталогов и баз
воспроизводимо: сырой ответ, манифест, SHA-256, дату доступа. Они работают
только с тем, что сервис отдаёт анонимно или текущему вошедшему пользователю;
платный доступ и проверки доступа не обходятся.

Каждый скрипт самодостаточен: `python3 <script> --help` или
`node <script>` без аргументов покажет параметры.

Зависимости:

- Python-скрипты без браузера — только стандартная библиотека;
- `probe_*camoufox.py`, `query_pamyat_naroda_exact.py`:
  `uv sync --extra connectors` (Camoufox) и `python -m camoufox fetch`;
- `fetch_hryc_public_search.py` использует `lxml` (тот же extra);
- `.mjs`/`.js` — Node.js 20+; браузерные — запущенный CamoFox
  (`tools/camofox/run.sh`).

## Архивные каталоги — `connectors/archives/`

| Скрипт | Источник | Что делает |
|---|---|---|
| `fetch_sodd_public_search.py` | sodd.by | расширенный поиск по каталогу архивов Беларуси |
| `fetch_sodd_public_record.py` | sodd.by | одна запись каталога |
| `fetch_sodd_public_children.py` | sodd.by | все дочерние записи (дела описи и т. п.) |
| `fetch_sodd_public_digital_object.py` | sodd.by | публично выставленный цифровой объект |
| `fetch_rgia_public_record.py` | fgurgia.ru | точная запись каталога РГИА |
| `capture_rsl_vss_search.py` | search.rsl.ru | выдача поиска РГБ (`--query`) |
| `capture_rsl_series_children.py` | search.rsl.ru | все записи серии РГБ (`--up-record-id`) |
| `map_ia_rsl_records.py` | archive.org | сопоставление ID РГБ в многофайловых item Internet Archive |
| `fetch_hryc_public_search.py` | hryc.by | анонимные сниппеты поиска по метрикам НИАБ |
| `locate_genodb_mirror_multi.py` | зеркала кадров FamilySearch | поиск открытого зеркала кадров по шифру (Чернигов, Беларусь) |
| `archive_bryansk_downloader.py` | el.archive-bryansk.ru | все страницы документа, доступные **вашей** подписке; токен вводится скрыто и не пишется на диск |

## Яндекс Архив — `connectors/yandex_archive/`

| Скрипт | Что делает |
|---|---|
| `capture_yandex_archive_global_search.py` | глобальный поиск по распознанному тексту (публичный JSON) |
| `fetch_yandex_archive_search_json.mjs` | поиск в пределах архива, фонда, описи или дела |
| `fetch_yandex_archive_search_results.mjs` | постраничные результаты поиска |
| `fetch_yandex_archive_inventory.mjs` | опись целиком |
| `fetch_yandex_archive_next_data.mjs` | данные страниц дела (текстовые блоки) |
| `analyze_yandex_archive_corpus.mjs` | разметка скачанного дела по вашим шаблонам имён (`examples/patterns.tsv`) |

Часть скриптов получает страницы через публичный ридер `r.jina.ai`. Это
сторонний сервис: запросы уходят через него. Если это неприемлемо, замените
`relayUrl` на прямой запрос или CamoFox.

## Военные и мемориальные базы — `connectors/memorial/`

| Скрипт | Источник | Что делает |
|---|---|---|
| `query_pamyat_naroda_exact.py` | pamyat-naroda.ru | выдача поиска через Camoufox + фильтр точного совпадения ФИО (портал отдаёт нечёткие совпадения) |
| `query_gwar_exact_names.py` | gwar.mil.ru | то же для «Памяти героев Великой войны» |
| `fetch_icrc_marker_cards.py` | grandeguerre.icrc.org | карточки военнопленных 1914–1918 |

## Библиотеки и издания — `connectors/libraries/`

| Скрипт | Что делает |
|---|---|
| `fetch_public_url.py` | сохранить любой публичный ресурс с метаданными происхождения |
| `fetch_ia_fts_queries.py` | полнотекстовый поиск Internet Archive, воспроизводимо |
| `ocr_djvu_page_range.py` | OCR диапазона страниц DjVu (нужен `ddjvu`) |
| `ocr_knihi_mgv_year.py` | скачать и распознать год губернских ведомостей с knihi.com |
| `commons_pdf_pages.mjs` | диапазон страниц многостраничного PDF с Wikimedia Commons |
| `capture_public_onedrive_metadata.py` | метаданные публичной папки OneDrive (без токенов в выводе) |
| `download_public_onedrive_folder.py` | скачать публичную папку OneDrive с манифестом |
| `probe_public_onedrive_siblings.py` | проверить, открыты ли соседние папки публичной ссылки |

## Браузер — `connectors/browser/`

| Скрипт | Что делает |
|---|---|
| `probe_public_page_camoufox.py` | снять публичную страницу через Camoufox без сохранения cookies |
| `probe_familysearch_camoufox.py` | открыть группу изображений FamilySearch в сохранённом профиле |
| `probe_gaso_inventory_camoufox.py` | пример: вкладка описи регионального архива без входа |
| `familysearch_deepzoom_via_camofox.js` | собрать кадры FamilySearch из Deep Zoom-тайлов в уже авторизованной вкладке CamoFox |
| `download_camofox_case_images.mjs` | скачать JPEG-кадры, на которые ссылается открытая вкладка CamoFox |

## Соцсети — `connectors/social/`

| Скрипт | Что делает |
|---|---|
| `parse_public_telegram_channel.mjs` | разобрать сохранённые страницы `t.me/s/<канал>`: сообщения, ссылки, попадания по ключевым словам (`--patterns`) |

Для экспорта из Telegram Desktop (`result.json`) используйте его напрямую:
текст, ссылки и вложения уже структурированы.

## Как добавить коннектор

1. Только публичные или пользовательские (после входа) маршруты сервиса.
2. Сохраняйте сырой ответ + `manifest.json` (URL, дата, SHA-256, параметры).
3. Не пишите на диск cookies, токены, заголовки авторизации, подписанные URL.
4. Задержка между запросами по умолчанию ≥ 0,25 с, параметр `--delay`.
5. Идемпотентность: повторный запуск пропускает готовые файлы.
6. Строка в `data/sources.json` с полем `connector`.

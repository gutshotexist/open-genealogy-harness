# Платформа

Многопользовательский контур поверх той же модели доказательств: для бюро
или команды, которая ведёт несколько семейных дел.

## Состав

- FastAPI (`genealogy_platform/`), SQLAlchemy, миграции Alembic (PostgreSQL
  или SQLite);
- организации, пользователи, роли `owner`, `admin`, `researcher`, `reviewer`,
  `client`; JWT; изоляция дел по `X-Organization-ID`;
- дела, анкета, бюджет, версионированные планы исследования, документы,
  раздельные машинные и человеческие чтения, кандидаты утверждений, связи,
  журнал аудита;
- **evidence gate**: машинный или LLM-вывод не становится принятым
  утверждением без человеческого чтения и локатора источника;
- LLM-планировщик (по умолчанию DeepSeek, `deepseek-v4-flash`): строгий
  JSON по схеме, версия промпта и расход токенов сохраняются; вместо
  персональных данных — псевдонимный идентификатор;
- MinIO для хранения файлов;
- веб-кабинет `review-ui/` (React, Vite).

## Запуск

```bash
cp -n .env.example .env
# задать GENEALOGY_JWT_SECRET, GENEALOGY_BOOTSTRAP_TOKEN, S3_SECRET_KEY,
# при необходимости DEEPSEEK_API_KEY
docker compose up --build
```

Web — `http://127.0.0.1:5173`, API — `http://127.0.0.1:8080`, консоль MinIO —
`http://127.0.0.1:9001`. Все порты привязаны к loopback.

Первый владелец и организация создаются один раз:

```bash
curl -X POST http://127.0.0.1:8080/api/v1/auth/bootstrap \
  -H 'Content-Type: application/json' \
  -H "X-Bootstrap-Token: $GENEALOGY_BOOTSTRAP_TOKEN" \
  -d '{"organization_name":"Моё бюро","organization_slug":"my-bureau",
       "email":"owner@example.org","full_name":"Владелец",
       "password":"<длинный пароль>"}'
```

## Разработка

```bash
make install     # uv sync + npm ci
make check       # ruff, тесты, сборка web
make migrate     # alembic upgrade head
make api         # API на :8080
make web-demo    # интерфейс с демо-данными, без бэкенда
```

## Чего пока нет

Загрузка файлов в хранилище из интерфейса, фоновый воркер платформы
(локальная очередь CLI — отдельная), экспорт отчётов, биллинг. Распознавание
в платформе идёт через Kraken (`KRAKEN_MODEL_PATH`); подключение маршрута
NAF TrOCR из CLI — открытая задача.

.PHONY: install lint test web-build check migrate api web-demo up down

install:
	uv sync --frozen --group dev
	npm ci --prefix review-ui

lint:
	uv run ruff check genealogy_platform genealogy_toolkit migrations tests connectors scripts

test:
	uv run python -m unittest
	uv run python -m unittest discover -s connectors/archives -p "test_*.py"

web-build:
	npm run build --prefix review-ui

check: lint test web-build

migrate:
	uv run alembic upgrade head

api:
	uv run genealogy-api

web-demo:
	VITE_DEMO_MODE=true npm run dev --prefix review-ui -- --host 127.0.0.1

up:
	docker compose up --build

down:
	docker compose down

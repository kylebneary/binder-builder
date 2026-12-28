.PHONY: install dev api web test lint fmt migrate revision ingest

# A Windows virtual environment keeps its programs in Scripts, every other one in bin.
ifeq ($(OS),Windows_NT)
VENV_PYTHON := .venv/Scripts/python
else
VENV_PYTHON := .venv/bin/python
endif

install:
	python -m venv .venv
	$(VENV_PYTHON) -m pip install -e ".[dev]"
	cd frontend && npm install

api:
	uvicorn app.main:app --reload --app-dir backend --port 8000

web:
	cd frontend && npm run dev

dev:
	@echo "Run 'make api' and 'make web' in two terminals."

test:
	pytest -q

lint:
	ruff check . && mypy backend/app
	cd frontend && npm run lint

fmt:
	ruff format . && ruff check --fix .

migrate:
	alembic upgrade head

revision:
	alembic revision --autogenerate -m "$(m)"

ingest:
	bb ingest prices

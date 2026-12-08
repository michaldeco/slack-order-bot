# Development commands. Run `make` or `make help` for the list.

.DEFAULT_GOAL := help
.PHONY: help test format lint format-check typecheck validate loc run

help: ## Show available commands
	@grep -E '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-14s %s\n", $$1, $$2}'

test: ## Run the tests
	uv run pytest

format: ## Fix what ruff can fix (e.g. import order), then format with black
	uv run ruff check --fix --exit-zero .
	uv run black .

lint: ## Check code with ruff and docstring coverage with interrogate, without changing files
	uv run ruff check .
	uv run interrogate src scripts

format-check: ## Check formatting with black, without changing files
	uv run black --check .

typecheck: ## Check type hints with mypy
	uv run mypy

validate: lint format-check typecheck test ## Lint, check formatting and types, run the tests: run before committing

loc: ## Changed code lines on this branch against main (PR size; docs and docstrings don't count)
	uv run python scripts/code_lines.py

run: ## Run the bot (Socket Mode; tokens from .env, see .env.example); make run LOG_LEVEL=DEBUG logs every event
	uv run --env-file .env order-bot

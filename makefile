.PHONY: help install lint typecheck arch-check test test-unit test-int check up down logs

help: ## Show available SDLC commands
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-15s\033[0m %s\n", $$1, $$2}'

install: ## Sync dependencies via uv
	uv sync

lint: ## Run Ruff linter and format check
	uv run ruff check src tests
	uv run ruff format --check src tests

typecheck: ## Run strict Mypy static type analysis
	uv run mypy src

arch-check: ## Enforce Hexagonal Architecture import boundaries
	uv run lint-imports

test-unit: ## Run fast unit tests using Fake Adapters (no Docker required)
	uv run pytest tests/unit

test-int: ## Run integration tests against live Docker services
	uv run pytest tests/integration -m integration

check: lint typecheck arch-check test-unit ## Run full pre-commit SDLC quality gate

up: ## Build and start ChromaDB, MinIO, and ContextStudio
	docker compose up --build -d

down: ## Stop all containers
	docker compose down

logs: ## Tail application container logs
	docker compose logs -f contextstudio

PYTHON ?= python3.12
VENV ?= .venv
COMPOSE ?= docker compose

BIN := $(VENV)/bin
INSTALLED := $(VENV)/.installed
CODE := src tests migrations

.PHONY: help install format lint clean build up down reset logs ps psql db \
	test-unit test-integration test smoke test-all

help: ## List targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  %-17s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

$(INSTALLED): requirements.txt requirements-dev.txt pyproject.toml
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install -r requirements-dev.txt -e .
	touch $@

install: $(INSTALLED) ## Create .venv with runtime and dev dependencies

format: $(INSTALLED) ## Apply lint autofixes and format the code
	$(BIN)/ruff check --fix $(CODE)
	$(BIN)/ruff format $(CODE)

lint: $(INSTALLED) ## Check lint, formatting and types without changing files
	$(BIN)/ruff check $(CODE)
	$(BIN)/ruff format --check $(CODE)
	$(BIN)/mypy $(CODE)

clean: ## Remove caches and build artifacts, keep .venv
	find . -path ./$(VENV) -prune -o -type d -name __pycache__ -exec rm -rf {} +
	rm -rf .pytest_cache .mypy_cache .ruff_cache build src/*.egg-info

build: ## Build the application image
	$(COMPOSE) build

up: build ## Start the whole stack and wait until it is healthy
	$(COMPOSE) up -d --wait

down: ## Stop the stack, keep its data
	$(COMPOSE) down

reset: ## Stop the stack and delete database and broker data
	$(COMPOSE) down -v

logs: ## Follow logs, S=<service> for one service
	$(COMPOSE) logs -f $(S)

ps: ## Show containers
	$(COMPOSE) ps -a

psql: ## Open psql in the payments database
	$(COMPOSE) exec postgres psql -U payments -d payments

db: ## Start only Postgres
	$(COMPOSE) up -d --wait postgres

test-unit: $(INSTALLED) ## Run unit tests, no Docker needed
	$(BIN)/pytest tests/unit

test-integration: $(INSTALLED) db ## Run integration tests against Postgres
	$(BIN)/pytest tests/integration

test: $(INSTALLED) db ## Run unit and integration tests
	$(BIN)/pytest

smoke: up ## Run the end-to-end check on the full stack, SKIP_DLQ=1 skips retry/DLQ
	./scripts/smoke.sh

test-all: lint test smoke ## Run lint, all tests and the end-to-end check

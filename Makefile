COMPOSE ?= docker compose

RUN := $(COMPOSE) run --rm --build --user "$$(id -u):$$(id -g)"
CODE := src tests migrations

.PHONY: help format lint clean build up down reset logs ps psql \
	test-unit test-integration test smoke test-all

help: ## List targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  %-17s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

format: ## Apply lint autofixes and format the code
	$(RUN) --no-deps dev sh -c "ruff check --fix $(CODE) && ruff format $(CODE)"

lint: ## Check lint, formatting and types without changing files
	$(RUN) --no-deps dev sh -c "ruff check $(CODE) && ruff format --check $(CODE) && mypy $(CODE)"

clean: ## Remove caches and build artifacts
	find $(CODE) -type d -name __pycache__ -prune -exec rm -rf {} +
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

test-unit: ## Run unit tests
	$(RUN) --no-deps dev pytest tests/unit

test-integration: ## Run integration tests against Postgres
	$(RUN) dev pytest tests/integration

test: ## Run unit and integration tests
	$(RUN) dev pytest

smoke: up ## Run the end-to-end check on the full stack, SKIP_DLQ=1 skips retry/DLQ
	./scripts/smoke.sh

test-all: lint test smoke ## Run lint, all tests and the end-to-end check

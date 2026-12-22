PYTHON ?= python3
BIN    := .venv/bin

.DEFAULT_GOAL := help
.PHONY: help setup test lint fmt demo down clean

help: ## Show this help
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-6s %s\n", $$1, $$2}'

setup: .venv/.installed ## Create .venv with fleetcheck and the test tools

.venv/.installed: pyproject.toml
	$(PYTHON) -m venv .venv
	$(BIN)/pip install --quiet --editable '.[dev]'
	@touch $@

test: setup ## Run the tests
	$(BIN)/pytest -q

lint: setup ## Check style and types
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .
	$(BIN)/mypy

fmt: setup ## Fix style
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

demo: setup ## Start two web servers in Docker and check them
	lab/demo.sh

down: ## Remove the demo containers
	docker compose -f lab/compose.yml down

clean: down ## Remove the containers and .venv
	rm -rf .venv

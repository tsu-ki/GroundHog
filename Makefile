export GROUNDHOG_RUNNER_TOKEN := $(shell python3 -c 'import secrets;print(secrets.token_hex(16))')

.PHONY: up test test-unit run demo check format

up:
	docker compose up -d --wait db services

test:
	docker compose up -d --wait db && uv run pytest -q

test-unit:
	uv run pytest -q -m "not integration"

run:
	@echo "not implemented"; exit 1

check:
	uv run ruff format --check . && uv run ruff check . && uv run pyright

format:
	uv run ruff format . && uv run ruff check --fix .

demo:
	rm -rf build/demo
	mkdir -p build
	docker compose up -d --wait db services
	docker compose run --rm runner groundhog run --replay results/$$(cat results/PUBLISHED) --out build/demo; test $$? -le 1
	cmp build/demo/table.md results/$$(cat results/PUBLISHED)/table.md

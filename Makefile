export GROUNDHOG_RUNNER_TOKEN := $(shell python3 -c 'import secrets;print(secrets.token_hex(16))')

.PHONY: up test test-unit run demo check format

up:
	docker compose up -d --wait db services

test:
	docker compose up -d --wait db && uv run pytest -q

test-unit:
	uv run pytest -q -m "not integration"

run:
	docker compose run --rm runner groundhog run --model claude-haiku-5-5 --model grok-4.3 --model gemini-3.5-flash-lite --tasks all --repeats 5; test $$? -le 1

demo:
	@test -s results/PUBLISHED || { echo "demo: results/PUBLISHED is missing; write the id of the run to replay into it" >&2; exit 2; }
	rm -rf build/demo
	mkdir -p build
	docker compose up -d --wait db services
	docker compose run --rm runner groundhog run --replay results/$$(cat results/PUBLISHED) --out build/demo; test $$? -le 1
	cmp build/demo/table.md results/$$(cat results/PUBLISHED)/table.md

check:
	uv run ruff format --check . && uv run ruff check . && uv run pyright

format:
	uv run ruff format . && uv run ruff check --fix .

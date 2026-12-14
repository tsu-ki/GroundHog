export GROUNDHOG_RUNNER_TOKEN := $(shell python3 -c 'import secrets;print(secrets.token_hex(16))')
export GROUNDHOG_GIT_COMMIT := $(shell git rev-parse HEAD 2>/dev/null)

.PHONY: up test test-unit run demo check format

up:
	docker compose up -d --wait db services

test:
	docker compose up -d --wait db && uv run pytest -q

test-unit:
	uv run pytest -q -m "not integration"

run:
	mkdir -p build results
	docker compose run --rm runner groundhog run --model claude-haiku-5-5 --model grok-4.3 --model gemini-3.5-flash-lite --tasks all --repeats 5; test $$? -le 1

demo:
	rm -rf build/demo
	mkdir -p build results
	docker compose up -d --wait db services
	@if [ -s results/PUBLISHED ]; then \
		run=results/$$(cat results/PUBLISHED); \
		echo "replaying $$run"; \
		docker compose run --rm runner groundhog run --replay $$run --out build/demo; \
		test $$? -le 1 && cmp build/demo/table.md $$run/table.md && echo "demo: table matches $$run"; \
	else \
		echo "no recorded run: running the oracle script over every task"; \
		docker compose run --rm runner groundhog run --script oracle --out build/demo; \
		test $$? -le 1 && sed -E 's/[0-9a-f]{12}/<episode>/g' build/demo/table.md | cmp - examples/oracle-table.md \
			&& echo "demo: table matches examples/oracle-table.md"; \
	fi

check:
	uv run ruff format --check . && uv run ruff check . && uv run pyright

format:
	uv run ruff format . && uv run ruff check --fix .

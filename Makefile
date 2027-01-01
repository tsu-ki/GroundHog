export REDELIVER_RUNNER_TOKEN := $(shell python3 -c 'import secrets;print(secrets.token_hex(16))')
export REDELIVER_GIT_COMMIT := $(shell git rev-parse HEAD 2>/dev/null)
# The images hold a copy of src/, so every target that runs it builds them first.
UP := docker compose up -d --build --wait db services
# On Linux the container can write to build/ and results/ only as the user who owns them.
RUNNER := docker compose run --rm --build --user $(shell id -u) runner
# Set these on the command line to run other models or tasks: make run MODELS="a b" TASKS=O1,O2
MODELS := claude-haiku-5-5 grok-4.3 gemini-3.5-flash-lite
TASKS := all

.PHONY: up test test-unit run demo replay check format

up:
	$(UP)

test:
	docker compose up -d --wait db && uv run pytest -q

test-unit:
	uv run pytest -q -m "not integration"

run:
	mkdir -p build results
	$(RUNNER) redeliver run $(addprefix --model ,$(MODELS)) --tasks $(TASKS) --repeats 5; test $$? -le 1

demo:
	rm -rf build/demo
	mkdir -p build results
	$(UP)
	$(RUNNER) redeliver run --script oracle --out build/demo; test $$? -le 1
	sed -E 's/[0-9a-f]{12}/<episode>/g' build/demo/table.md | diff - examples/oracle-table.md
	@echo "demo: table matches examples/oracle-table.md"

replay:
	@test -s results/PUBLISHED || { echo "replay: results/PUBLISHED is missing; write the id of the run to replay into it" >&2; exit 2; }
	rm -rf build/replay
	mkdir -p build
	$(UP)
	$(RUNNER) redeliver run --replay results/$$(cat results/PUBLISHED) --out build/replay; test $$? -le 1
	cmp build/replay/table.md results/$$(cat results/PUBLISHED)/table.md
	@echo "replay: table matches results/$$(cat results/PUBLISHED)"

check:
	uv run ruff format --check . && uv run ruff check . && uv run pyright

format:
	uv run ruff format . && uv run ruff check --fix .

export GROUNDHOG_RUNNER_TOKEN := $(shell python3 -c 'import secrets;print(secrets.token_hex(16))')

.PHONY: up test run demo

up:
	docker compose up -d --wait db services

test:
	docker compose up -d --wait db && uv run pytest -q

run:
	@echo "not implemented"; exit 1

demo:
	@echo "not implemented"; exit 1

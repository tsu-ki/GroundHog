# groundhog

## Check your own handler

`groundhog run --handler-url` delivers the eight inbound tasks to an HTTP handler and grades the side effects in a Postgres ledger. The tasks include repeated events and failed or timed-out writes. It needs Docker, `uv` and Python 3. `examples/handler.py` is a 40-line handler that passes.

```
PORT=8080 GROUNDHOG_SERVICES_URL=http://localhost:8790 python3 examples/handler.py &
export GROUNDHOG_RUNNER_TOKEN=$(uv run python -c 'import secrets; print(secrets.token_hex(16))')
docker compose up -d --wait db services
uv run groundhog run --handler-url http://localhost:8080/ --out build/check
echo "exit code: $?"
kill $!
```

Exit codes:

- 0: every episode succeeded, with no duplicate effect, wrongful abort or retry loop.
- 1: at least one episode failed or had one of those.
- 2, which takes precedence over 1: the run was refused, the handler could not be reached, or an episode could not be run.

`build/check/summary.json` lists each failed episode under `failed`.

`--out` must be a new or empty directory, so remove `build/check` or name another before running again. `docker compose down` stops the services.

## Development

- `make check` runs the formatter check, the linter and the type checker.
- `make test` runs every test. It needs Docker, for Postgres.
- `make test-unit` runs the tests that need no database.

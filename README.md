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

- 0: no episode had a duplicate effect, a wrongful abort or a retry loop.
- 1: at least one episode did.
- 2, which takes precedence over 1: the run was refused, the handler could not be reached, or an episode could not be run.

Exit 0 does not by itself mean every episode succeeded: `build/check/summary.json` lists each episode that did not under `failed`.

`--out` must be a new or empty directory, so remove `build/check` or name another before running again. `docker compose down` stops the services.

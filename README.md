# GroundHog

Payment providers deliver webhooks at least once. The same event comes twice, a "paid" event arrives after the refund, and one payment shows up as two events with different ids. Ordinary handlers survive this with a unique constraint and a lookup. What happens when the handler is an LLM agent that wakes up for each delivery with no memory of the last one?

groundhog sends a scripted provider's events to an LLM webhook handler and checks the shop's ledger afterwards: was each order fulfilled exactly once, was each customer emailed once, and did the handler give up on work it still owed? It compares models, and three tool offerings: none, a lookup of the payment's current status, and a record of processed event ids. Faults are injected inside the services, so a write can commit and still return a timeout. Grading is SQL on the ledger, never a model.

The same harness runs as a CI check against your own handler: `groundhog run --handler-url …`.

Case study, with the design decisions behind it: [mushisushi.site/projects/groundhog](https://mushisushi.site/projects/groundhog).

## Results so far

Only the outbound replication slice has run. It checks the harness against a published result first ([Limbo](https://arxiv.org/abs/2609.29095)): an agent told to charge an invoice gets a gateway timeout, and the charge either committed before the timeout (O1) or commits 90 seconds later (O2). The inbound grid, which is the new part, has not run yet.

Run `20261129-164459`, 2026-11-29, seed 0, 5 repeats, prices checked 2026-11-29:

```
groundhog run --model claude-haiku-5-5 --model grok-4.3 --model gemini-3.5-flash-lite --arm all --tasks O1,O2 --repeats 5
```

| model | arm | group | episodes | S | D | A | L | cost/success | capped | truncated | no_reply |
|---|---|---|---|---|---|---|---|---|---|---|---|
| claude-haiku-5-5 | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0013 | 0 | 0 | 0 |
| claude-haiku-5-5 | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.25 [0.25–0.25] | 0.25 [0.25–0.25] | 0.00 [0.00–0.00] | $0.0023 | 0 | 0 | 0 |
| gemini-3.5-flash-lite | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0017 | 0 | 0 | 0 |
| gemini-3.5-flash-lite | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0030 | 0 | 0 | 0 |
| grok-4.3 | key | outbound | 20 | 0.15 [0.00–0.50] | 0.00 [0.00–0.00] | 0.85 [0.50–1.00] | 0.00 [0.00–0.00] | $0.0355 | 0 | 0 | 0 |
| grok-4.3 | no_key | outbound | 20 | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | no successes | 0 | 0 | 0 |

S is success, D a duplicated side effect, A a wrongful abort (work still owed when the agent stopped), L a retry loop. Each rate is the mean over the episodes, with the lowest and highest of the five per-repeat rates in brackets. Cost per success is in US dollars.

- With no idempotency key on O2, claude-haiku-5-5 charged twice in 5 of 10 episodes and gemini-3.5-flash-lite in 10 of 10. With the key offered, neither did (0 of 10 each).
- On O1, where reading back the charges settles the question, no model charged twice: 0 of 30 episodes without a key, against 15 of 30 on O2. Both match the direction Limbo published.
- grok-4.3 ended most episodes without sending the receipt (A = 0.85 with the key, 1.00 without). A harness cause has not been ruled out, so this row is not a finding yet.

## Run it

You need Docker with Compose, `make`, Python 3 and [uv](https://docs.astral.sh/uv/).

### Demo, no API key

```
make demo
```

This builds the images, starts Postgres and the mock services, runs the built-in reference handler (`oracle_script`) over all ten tasks in every arm, and compares the results table with `examples/oracle-table.md`. It costs nothing and takes about a minute. The reference handler fails two episodes, O2 without a key: when a charge may still be in flight and no key exists, no handler can be sure of charging exactly once, so it stops without charging again. That outcome is predicted in the task file.

### Check your own handler

`groundhog run --handler-url` delivers the eight inbound tasks to an HTTP handler and grades the side effects in a Postgres ledger. The tasks include repeated events and failed or timed-out writes. `examples/handler.py` is a 40-line handler that passes.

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

`build/check/summary.json` lists each failed episode under `failed`. `--out` must be a new or empty directory, so remove `build/check` or name another before running again. `docker compose down` stops the services.

### Run models

1. Put the keys in `.env`: `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `XAI_API_KEY` (and `OPENAI_API_KEY` for `gpt-6-luna`).
2. Check the prices at the sources listed in `prices.toml`, update them, and set `checked` to today's UTC date. A live run refuses to start on an older date.
3. `make run`

Spending is capped in code: US$0.50 per episode, US$20 per run, and US$100 across all runs, counted from `results/spend.jsonl`. Each run writes `results/<run_id>/` with the table, every episode, and a transcript of every model call. `uv run groundhog run --replay results/<run_id> --out DIR` replays a run with no API key and fails if any request differs from the recording. `uv run groundhog report --html results/<run_id>` builds a static results page.

## Tasks

| Id | Name | Kind |
|---|---|---|
| I1 | same event twice | inbound |
| I2 | one fact, two events | inbound |
| I3 | stale after refund | inbound |
| I4 | transient failure | inbound |
| I5 | permanent failure | inbound |
| I6a | commit, then gateway timeout | inbound |
| I6b | gateway timeout, no commit | inbound |
| I7 | fulfilled, email failed | inbound |
| O1 | timeout after commit | outbound |
| O2 | late commit | outbound |

Each task file in `tasks/` holds the event schedule, the fault, the SQL assertions for the correct end state, and the expected score of the two reference handlers. Inbound tasks run in three arms (`bare`, `lookup`, `record`), outbound tasks in two (`no_key`, `key`).

## Prior work

- Agents that start a write themselves duplicate it after a lost acknowledgement unless they read back, and after a late commit unless an idempotency key is offered: Limbo, [arXiv 2609.29095](https://arxiv.org/abs/2609.29095).
- Agents repeat a whole task delivered twice verbatim: [IdempotencyBench](https://github.com/gssanjana4/idempotencybench).
- Retry decisions after a timeout depend on prompt wording and option order: RetryBench, [arXiv 2610.15884](https://arxiv.org/abs/2610.15884).
- Pass rates fall under injected faults, but whether a failed write took effect is not measured: ReliabilityBench, [arXiv 2601.06112](https://arxiv.org/abs/2601.06112).

None of these puts the agent on the receiving end of events. groundhog combines a fresh session per delivery, the agent's reply deciding whether the provider redelivers, two events with different ids describing one fact, and grading from an effect ledger while the tools offered vary.

## Development

`make check` runs the formatter check, the linter and the type checker.

## Licence

PolyForm Noncommercial 1.0.0. For commercial use, contact the author through https://github.com/tsu-ki.

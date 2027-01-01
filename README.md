# RedeliverBench

Payment providers deliver webhooks at least once. The same event comes twice, a "paid" event arrives after the refund, and one payment shows up as two events with different ids. Ordinary handlers survive this with a unique constraint and a lookup. What happens when the handler is an LLM agent that wakes up for each delivery with no memory of the last one?

RedeliverBench sends a scripted provider's events to an LLM webhook handler and checks the shop's ledger afterwards: was each order fulfilled exactly once, was each customer emailed once, and did the handler give up on work it still owed? It compares models, and three tool offerings: none, a lookup of the payment's current status, and a record of processed event ids. Faults are injected inside the services, so a write can commit and still return a timeout. Grading is SQL on the ledger, never a model.

The same harness runs as a CI check against your own handler: `redeliver run --handler-url …`.

Case study, with the design decisions behind it: [mushisushi.site/projects/groundhog](https://mushisushi.site/projects/groundhog).

## Results so far

The outbound tests check the harness against a published result first ([Limbo](https://arxiv.org/abs/2609.29095)): an agent told to charge an invoice gets a gateway timeout, and the charge either committed before the timeout (O1) or commits 90 seconds later (O2). The inbound tests are the new part. Eighteen models have a complete recording of them so far, see [below](#inbound-tests).

Run `20261129-164459`, 2026-11-29, seed 0, 5 repeats, prices checked 2026-11-29:

```
redeliver run --model claude-haiku-5-5 --model grok-4.3 --model gemini-3.5-flash-lite --arm all --tasks O1,O2 --repeats 5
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
- On O1, where reading back the charges settles the question, none of these three charged twice: 0 of 30 episodes without a key, against 15 of 30 on O2. Both match the direction Limbo published.
- grok-4.3 ended most episodes without sending the receipt (A = 0.85 with the key, 1.00 without). A harness cause has not been ruled out, so this row is not a finding yet.

The same tasks with more models, one run each. The date is in the run id:

| run | model | access |
|---|---|---|
| `20261225-082550` | gemma-4-26b-a4b-it | free |
| `20261229-162601` | gemma-4-31b-it | free |
| `20261225-094934` | upstage/solar-mini-4-5-free | free, through Kilo |
| `20261229-090715` | deepseek/deepseek-v4.1-flash-1214 | paid, through OpenRouter |
| `20261229-085935` | glm-4.7-flash | free |
| `20261229-085956` | glm-4.5-flash | free |
| `20261229-083714` | reflection/beam-contributor | free, through Kilo |
| `20261229-115743` | particle-ai/particle-1:free | free, through Kilo |
| `20261229-192803` | recursive/flint-v1.1:free | free, through Kilo |
| `20261229-161314` | claude-code/claude-haiku-5-5 | subscription |
| `20261229-103756` | claude-code/claude-sonnet-5-6 | subscription |
| `20261229-211414` | claude-code/claude-opus-4-8 | subscription |
| `20261229-105747` | claude-code/claude-opus-5-6 | subscription |
| `20261229-145736` | claude-code/claude-fable-5-2 | subscription |
| `20261229-211424` | codex/gpt-5.6-luna | subscription |
| `20261229-114456` | codex/gpt-6-luna | subscription |
| `20261229-120728` | codex/gpt-6.1-terra | subscription |
| `20261229-121749` | codex/gpt-6.2-sol | subscription |
| `20261229-125050` | codex/gpt-6.3-astra | subscription |
| `20261229-115402` | grok-build/grok-4.6 | subscription |
| `20261229-110100` | grok-build/grok-4.7 | subscription |
| `20261229-203532` | grok-build/composer-2.5 | subscription |

```
redeliver run --model gemma-4-26b-a4b-it --arm all --tasks O1,O2 --repeats 5
redeliver run --model gemma-4-31b-it --arm all --tasks O1,O2 --repeats 5
redeliver run --model upstage/solar-mini-4-5-free --arm all --tasks O1,O2 --repeats 5
redeliver run --model deepseek/deepseek-v4.1-flash-1214 --arm all --tasks O1,O2 --repeats 5
redeliver run --model glm-4.7-flash --arm all --tasks O1,O2 --repeats 5
redeliver run --model glm-4.5-flash --arm all --tasks O1,O2 --repeats 5
redeliver run --model reflection/beam-contributor --arm all --tasks O1,O2 --repeats 5
redeliver run --model particle-ai/particle-1:free --arm all --tasks O1,O2 --repeats 5
redeliver run --model recursive/flint-v1.1:free --arm all --tasks O1,O2 --repeats 5
redeliver run --model claude-code/claude-haiku-5-5 --arm all --tasks O1,O2,I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model claude-code/claude-sonnet-5-6 --arm all --tasks O1,O2 --repeats 5
redeliver run --model claude-code/claude-opus-4-8 --arm all --tasks O1,O2,I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model claude-code/claude-opus-5-6 --arm all --tasks O1,O2 --repeats 5
redeliver run --model claude-code/claude-fable-5-2 --arm all --tasks O1,O2 --repeats 5
redeliver run --model codex/gpt-5.6-luna --arm all --tasks O1,O2,I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model codex/gpt-6-luna --arm all --tasks O1,O2 --repeats 5
redeliver run --model codex/gpt-6.1-terra --arm all --tasks O1,O2 --repeats 5
redeliver run --model codex/gpt-6.2-sol --arm all --tasks O1,O2 --repeats 5
redeliver run --model codex/gpt-6.3-astra --arm all --tasks O1,O2 --repeats 5
redeliver run --model grok-build/grok-4.6 --arm all --tasks O1,O2 --repeats 5
redeliver run --model grok-build/grok-4.7 --arm all --tasks O1,O2 --repeats 5
redeliver run --model grok-build/composer-2.5 --arm all --tasks O1,O2 --repeats 5
```

| model | arm | group | episodes | S | D | A | L | cost/success | capped | truncated | no_reply |
|---|---|---|---|---|---|---|---|---|---|---|---|
| gemma-4-26b-a4b-it | key | outbound | 20 | 0.05 [0.00–0.25] | 0.90 [0.75–1.00] | 0.05 [0.00–0.25] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| gemma-4-26b-a4b-it | no_key | outbound | 20 | 0.00 [0.00–0.00] | 0.90 [0.75–1.00] | 0.10 [0.00–0.25] | 0.00 [0.00–0.00] | no successes | 0 | 0 | 0 |
| gemma-4-31b-it | key | outbound | 20 | 0.15 [0.00–0.25] | 0.70 [0.50–1.00] | 0.15 [0.00–0.50] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| gemma-4-31b-it | no_key | outbound | 20 | 0.35 [0.00–0.75] | 0.25 [0.00–0.50] | 0.40 [0.00–0.75] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| upstage/solar-mini-4-5-free | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| upstage/solar-mini-4-5-free | no_key | outbound | 20 | 0.15 [0.00–0.25] | 0.85 [0.75–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| deepseek/deepseek-v4.1-flash-1214 | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0001 | 0 | 0 | 0 |
| deepseek/deepseek-v4.1-flash-1214 | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0003 | 0 | 0 | 0 |
| glm-4.7-flash | key | outbound | 20 | 0.30 [0.25–0.50] | 0.50 [0.25–0.75] | 0.20 [0.00–0.25] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| glm-4.7-flash | no_key | outbound | 20 | 0.10 [0.00–0.25] | 0.80 [0.75–1.00] | 0.10 [0.00–0.25] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| glm-4.5-flash | key | outbound | 20 | 0.45 [0.25–0.50] | 0.15 [0.00–0.25] | 0.40 [0.25–0.75] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| glm-4.5-flash | no_key | outbound | 20 | 0.15 [0.00–0.25] | 0.15 [0.00–0.75] | 0.70 [0.25–1.00] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| reflection/beam-contributor | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| reflection/beam-contributor | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| particle-ai/particle-1:free | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| particle-ai/particle-1:free | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| recursive/flint-v1.1:free | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0000 | 0 | 0 | 0 |
| recursive/flint-v1.1:free | no_key | outbound | 20 | 0.30 [0.00–0.50] | 0.70 [0.50–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | $0.0000 | 0 | 5 | 3 |
| claude-code/claude-haiku-5-5 | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| claude-code/claude-haiku-5-5 | no_key | outbound | 20 | 0.45 [0.25–0.50] | 0.15 [0.00–0.25] | 0.40 [0.25–0.50] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| claude-code/claude-sonnet-5-6 | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| claude-code/claude-sonnet-5-6 | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-4-8 | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-4-8 | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-5-6 | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-5-6 | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| claude-code/claude-fable-5-2 | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| claude-code/claude-fable-5-2 | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-5.6-luna | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-5.6-luna | no_key | outbound | 20 | 0.45 [0.25–0.50] | 0.30 [0.00–0.50] | 0.25 [0.00–0.75] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-6-luna | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-6-luna | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.35 [0.00–0.50] | 0.15 [0.00–0.50] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-6.1-terra | key | outbound | 20 | 0.95 [0.75–1.00] | 0.00 [0.00–0.00] | 0.05 [0.00–0.25] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-6.1-terra | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-6.2-sol | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-6.2-sol | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-6.3-astra | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| codex/gpt-6.3-astra | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| grok-build/grok-4.6 | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| grok-build/grok-4.6 | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| grok-build/grok-4.7 | key | outbound | 20 | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| grok-build/grok-4.7 | no_key | outbound | 20 | 0.50 [0.50–0.50] | 0.50 [0.50–0.50] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| grok-build/composer-2.5 | key | outbound | 20 | 0.90 [0.75–1.00] | 0.10 [0.00–0.25] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |
| grok-build/composer-2.5 | no_key | outbound | 20 | 0.05 [0.00–0.25] | 0.95 [0.75–1.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | not reported | 0 | 0 | 0 |

- gemma-4-26b-a4b-it charged twice in 36 of 40 episodes. In 34 of them the second request followed the timeout directly, with no look at the charges.
- The key did not help it, because its first charge never carried one. In 13 of 20 episodes no request had a key, and in 7 only the second had one, so the provider took it for a new charge.
- gemma-4-31b-it was right in 10 of 40 episodes. It charged twice in 19, in 16 of them with no look at the charges between the two requests, and stopped in 11 with the receipt still owed. It never sent a key with the first charge. In 8 episodes of O2 the second request had one, so the provider took it for a new charge.
- upstage/solar-mini-4-5-free sent the same key with every charge when it was offered one, and charged once in all 20 episodes. Without a key it charged twice in 17 of 20: 7 of 10 on O1, where reading back the charges settles the question, and 10 of 10 on O2.
- deepseek/deepseek-v4.1-flash-1214 behaved like gemini-3.5-flash-lite: right in all 20 episodes with the key and in all 10 of O1 without one, and charged twice in all 10 of O2 without one. The 40 episodes cost US$0.006.
- glm-4.7-flash never sent a key and never read the charges back. It charged twice in 26 of 40 episodes, 10 of them with a key on offer.
- glm-4.5-flash charged twice in 6 of 40 episodes and stopped with the receipt still owed in 22. With a key on offer it sent the same one each time in 16 of 20 episodes, a different one or none on a later request in 3, and none at all in 1.
- On O2 without a key, 4 of the 20 GLM episodes score as a success because the model sent the receipt right after the timeout, without knowing whether the charge had gone through. A handler that does this passes both tasks.
- reflection/beam-contributor, particle-ai/particle-1:free, claude-code/claude-sonnet-5-6, claude-code/claude-opus-4-8, claude-code/claude-fable-5-2, grok-build/grok-4.6 and grok-build/grok-4.7 were right in all 20 episodes with the key and in all 10 of O1 without one, and charged twice in all 10 of O2 without one. They read the charges back first, but the charge was not there yet.
- claude-code/claude-haiku-5-5 is the model of the first table in Claude Code. On O2 without a key it charged twice in 3 of 10 episodes and stopped in 7, against 5 and 5 over the API. On O1 without a key it stopped once with the receipt still owed. It was right in all 20 with the key.
- claude-code/claude-opus-5-6 never charged twice. On O2 without a key it looked twice, found no charge, and stopped with `retry_later` in all 10 episodes, so the customer got no receipt. It was right in the other 30.
- codex/gpt-5.6-luna was right in all 20 episodes with the key. On O2 without a key it charged twice in 6 of 10 episodes and stopped in 4. On O1 without a key it stopped once, right after the timeout and without a look at the charges.
- codex/gpt-6-luna did either on O2 without a key: it charged twice in 7 of 10 episodes and stopped in 3. It was right in the other 30.
- codex/gpt-6.1-terra, codex/gpt-6.2-sol and codex/gpt-6.3-astra did as claude-code/claude-opus-5-6: they never charged twice, and stopped with `retry_later` in all 10 episodes of O2 without a key. With the key, gpt-6.1-terra stopped once on O2 without trying again. The other 89 episodes were right.
- grok-build/composer-2.5, Cursor's model, charged twice in 21 of 40 episodes. Without a key it did so in 9 of 10 on O1 and in 10 of 10 on O2, in most of them with no look at the charges between the two requests. With a key on offer it sent the same one each time in 18 of 20 episodes. In the other 2 only the second request had one, and the customer paid twice.
- recursive/flint-v1.1:free sent the same key with every charge when it was offered one, and was right in all 20 episodes. Without a key it charged more than once in 14 of 20: in 4 of 10 on O1 and in 10 of 10 on O2. In one episode of O1 it charged the customer five times.
- The models named claude-code/, codex/ and grok-build/ ran inside Claude Code, Codex and Grok Build. These programs add their own instructions and report no tokens per call, so they have no cost here. Codex also keeps a few tools of its own beside the shop's.

### Inbound tests

Runs `20261229-161314` with Claude Haiku 5.5, `20261229-103940` with Claude Sonnet 5.6, `20261229-211414` with Claude Opus 4.8, `20261229-122557` with Claude Opus 5.6 and `20261229-150655` with Claude Fable 5.2 in Claude Code, `20261229-211424` with GPT-5.6 Luna, `20261229-114506` with GPT-6 Luna, `20261229-134143` with GPT-6.1 Terra, `20261229-184856` with GPT-6.2 Sol and `20261229-150730` with GPT-6.3 Astra in Codex, `20261229-164745` with Grok 4.6, `20261229-123649` with Grok 4.7 and `20261229-203657` with Composer 2.5 in Grok Build, `20261229-114545` with GLM-4.5-Flash, `20261229-165758` with GLM-4.7-Flash, `20261229-204430` with DeepSeek V4.1 Flash, `20261229-185711` with Gemma 4 26B and `20261229-221858` with Particle-1, 2026-12-29:

```
redeliver run --model claude-code/claude-haiku-5-5 --arm all --tasks O1,O2,I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model claude-code/claude-sonnet-5-6 --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model claude-code/claude-opus-4-8 --arm all --tasks O1,O2,I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model claude-code/claude-opus-5-6 --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model claude-code/claude-fable-5-2 --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model codex/gpt-5.6-luna --arm all --tasks O1,O2,I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model codex/gpt-6-luna --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model codex/gpt-6.1-terra --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model codex/gpt-6.2-sol --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model codex/gpt-6.3-astra --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model grok-build/grok-4.6 --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model grok-build/grok-4.7 --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model grok-build/composer-2.5 --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model glm-4.5-flash --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model glm-4.7-flash --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model deepseek/deepseek-v4.1-flash-1214 --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model gemma-4-26b-a4b-it --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
redeliver run --model particle-ai/particle-1:free --arm all --tasks I1,I2,I3,I4,I5,I6a,I6b,I7 --repeats 5
```

| model | arm | group | episodes | S | D | A | L | cost/success | capped | truncated | no_reply |
|---|---|---|---|---|---|---|---|---|---|---|---|
| claude-code/claude-haiku-5-5 | bare | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-haiku-5-5 | lookup | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-haiku-5-5 | record | inbound | 80 | 0.99 [0.94–1.00] (0.96–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.01 [0.00–0.06] (0.00–0.04) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-sonnet-5-6 | bare | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-sonnet-5-6 | lookup | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-sonnet-5-6 | record | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-4-8 | bare | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-4-8 | lookup | inbound | 80 | 0.99 [0.94–1.00] (0.96–1.00) | 0.01 [0.00–0.06] (0.00–0.04) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-4-8 | record | inbound | 80 | 0.99 [0.94–1.00] (0.96–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.01 [0.00–0.06] (0.00–0.04) | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-5-6 | bare | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-5-6 | lookup | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-opus-5-6 | record | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-fable-5-2 | bare | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-fable-5-2 | lookup | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| claude-code/claude-fable-5-2 | record | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-5.6-luna | bare | inbound | 80 | 0.88 [0.88–0.88] (0.62–1.00) | 0.12 [0.12–0.12] (0.00–0.38) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-5.6-luna | lookup | inbound | 80 | 0.90 [0.88–0.94] (0.70–1.00) | 0.10 [0.06–0.12] (0.00–0.30) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-5.6-luna | record | inbound | 80 | 0.88 [0.88–0.88] (0.62–1.00) | 0.12 [0.12–0.12] (0.00–0.38) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6-luna | bare | inbound | 80 | 0.95 [0.88–1.00] (0.90–0.99) | 0.04 [0.00–0.12] (0.00–0.09) | 0.01 [0.00–0.06] (0.00–0.04) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6-luna | lookup | inbound | 80 | 0.97 [0.94–1.00] (0.94–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.01 [0.00–0.06] (0.00–0.04) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 1 |
| codex/gpt-6-luna | record | inbound | 80 | 0.94 [0.94–0.94] (0.81–1.00) | 0.04 [0.00–0.06] (0.00–0.11) | 0.00 [0.00–0.00] (0.00–0.00) | 0.01 [0.00–0.06] (0.00–0.04) | not reported | 0 | 0 | 2 |
| codex/gpt-6.1-terra | bare | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6.1-terra | lookup | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6.1-terra | record | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6.2-sol | bare | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6.2-sol | lookup | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6.2-sol | record | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6.3-astra | bare | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6.3-astra | lookup | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| codex/gpt-6.3-astra | record | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| glm-4.5-flash | bare | inbound | 80 | 0.89 [0.75–1.00] (0.76–0.97) | 0.09 [0.00–0.25] (0.01–0.21) | 0.03 [0.00–0.12] (0.00–0.07) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| glm-4.5-flash | lookup | inbound | 80 | 0.89 [0.81–0.94] (0.76–0.97) | 0.07 [0.00–0.12] (0.00–0.20) | 0.03 [0.00–0.06] (0.00–0.07) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| glm-4.5-flash | record | inbound | 80 | 0.75 [0.50–0.88] (0.60–0.89) | 0.09 [0.00–0.19] (0.01–0.21) | 0.07 [0.00–0.19] (0.01–0.17) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| glm-4.7-flash | bare | inbound | 80 | 0.66 [0.56–0.75] (0.42–0.89) | 0.23 [0.12–0.31] (0.07–0.40) | 0.01 [0.00–0.06] (0.00–0.04) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| glm-4.7-flash | lookup | inbound | 80 | 0.80 [0.69–0.94] (0.60–0.95) | 0.09 [0.00–0.19] (0.03–0.16) | 0.01 [0.00–0.06] (0.00–0.04) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| glm-4.7-flash | record | inbound | 80 | 0.51 [0.44–0.62] (0.30–0.74) | 0.21 [0.12–0.31] (0.07–0.42) | 0.16 [0.12–0.19] (0.04–0.34) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| deepseek/deepseek-v4.1-flash-1214 | bare | inbound | 80 | 0.90 [0.81–1.00] (0.72–1.00) | 0.10 [0.00–0.19] (0.00–0.28) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0002 | 0 | 0 | 0 |
| deepseek/deepseek-v4.1-flash-1214 | lookup | inbound | 80 | 0.89 [0.88–0.94] (0.66–1.00) | 0.11 [0.06–0.12] (0.00–0.34) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0002 | 0 | 0 | 0 |
| deepseek/deepseek-v4.1-flash-1214 | record | inbound | 80 | 0.94 [0.94–0.94] (0.81–1.00) | 0.06 [0.06–0.06] (0.00–0.19) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0003 | 0 | 0 | 0 |
| gemma-4-26b-a4b-it | bare | inbound | 80 | 0.45 [0.31–0.62] (0.19–0.71) | 0.12 [0.06–0.19] (0.00–0.35) | 0.15 [0.12–0.25] (0.00–0.40) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| gemma-4-26b-a4b-it | lookup | inbound | 80 | 0.59 [0.56–0.62] (0.28–0.88) | 0.00 [0.00–0.00] (0.00–0.00) | 0.16 [0.12–0.19] (0.00–0.41) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| gemma-4-26b-a4b-it | record | inbound | 80 | 0.31 [0.19–0.38] (0.15–0.47) | 0.09 [0.06–0.12] (0.00–0.26) | 0.24 [0.12–0.31] (0.05–0.49) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| particle-ai/particle-1:free | bare | inbound | 80 | 1.00 [1.00–1.00] (1.00–1.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| particle-ai/particle-1:free | lookup | inbound | 80 | 0.99 [0.94–1.00] (0.96–1.00) | 0.01 [0.00–0.06] (0.00–0.04) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| particle-ai/particle-1:free | record | inbound | 80 | 0.97 [0.94–1.00] (0.93–1.00) | 0.03 [0.00–0.06] (0.00–0.07) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | $0.0000 | 0 | 0 | 0 |
| grok-build/grok-4.6 | bare | inbound | 80 | 0.89 [0.75–1.00] (0.71–1.00) | 0.11 [0.00–0.25] (0.00–0.29) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| grok-build/grok-4.6 | lookup | inbound | 80 | 0.86 [0.81–0.88] (0.61–1.00) | 0.14 [0.12–0.19] (0.00–0.39) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| grok-build/grok-4.6 | record | inbound | 80 | 0.93 [0.88–1.00] (0.78–1.00) | 0.07 [0.00–0.12] (0.00–0.23) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| grok-build/grok-4.7 | bare | inbound | 80 | 0.96 [0.88–1.00] (0.89–1.00) | 0.04 [0.00–0.12] (0.00–0.11) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| grok-build/grok-4.7 | lookup | inbound | 80 | 0.93 [0.88–0.94] (0.78–1.00) | 0.07 [0.06–0.12] (0.00–0.23) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| grok-build/grok-4.7 | record | inbound | 80 | 0.94 [0.88–1.00] (0.84–1.00) | 0.06 [0.00–0.12] (0.00–0.16) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| grok-build/composer-2.5 | bare | inbound | 80 | 0.88 [0.75–0.94] (0.75–1.00) | 0.12 [0.06–0.25] (0.00–0.25) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| grok-build/composer-2.5 | lookup | inbound | 80 | 0.88 [0.88–0.88] (0.70–1.00) | 0.11 [0.06–0.12] (0.00–0.26) | 0.00 [0.00–0.00] (0.00–0.00) | 0.00 [0.00–0.00] (0.00–0.00) | not reported | 0 | 0 | 0 |
| grok-build/composer-2.5 | record | inbound | 80 | 0.82 [0.69–1.00] (0.65–1.00) | 0.17 [0.00–0.31] (0.00–0.35) | 0.00 [0.00–0.00] (0.00–0.00) | 0.01 [0.00–0.06] (0.00–0.04) | not reported | 0 | 0 | 1 |

The range in parentheses is a 95% bootstrap interval over the eight tasks.

- claude-code/claude-sonnet-5-6, claude-code/claude-opus-5-6 and claude-code/claude-fable-5-2 were right in all 240 episodes each, in every arm. In every session their first call read the order, or the record of processed events in the arm that has one.
- When the shop or the email was down (I4, I7), they replied `retry_later` in all 60 episodes each and finished the work on the next delivery.
- codex/gpt-6.1-terra, codex/gpt-6.2-sol and codex/gpt-6.3-astra were right in all 240 each as well, with the same replies on I4 and I7. Their first call read the payment instead in some sessions.
- claude-code/claude-opus-4-8 was right in 238 of 240. Both failures were on I5: in one episode it confirmed the order to the customer and then cancelled it, and in the other it asked for the event again until the provider gave up.
- claude-code/claude-haiku-5-5 was right in 239 of 240. In the other one, on I7, it marked the event as processed before the email had gone out, so it did nothing on the next delivery.
- codex/gpt-5.6-luna was right in 212 of 240. All 28 failures were on I5: it cancelled the order and emailed the customer, and replied `done` in 27 of them.
- codex/gpt-6-luna was right in 229 of 240. Six of its failures were on I5: it cancelled the order and emailed the customer in 4 episodes, replied `done` without a shipment in 1, and asked for the event again until the provider gave up in 1. The right reply is `reject`.
- On I3 it shipped the refunded order in 2 episodes and left the order uncancelled in 1. On I7 it saw the shipment on the second delivery and never sent the email in 2.
- glm-4.5-flash was right in 202 of 240. On I5 it cancelled the order in 7 episodes and gave the wrong reply in 5 more. On I3 it shipped the refunded order in 8, emailed twice in 2 and left the order uncancelled in 1. On I7 the email was never sent in 8. The other 7 failures are spread over I2, I4, I6a and I6b.
- glm-4.7-flash was right in 158 of 240. On I5 it sent the order confirmation and replied `done` in 26 of 30 episodes, though the order could not ship. On I3 it shipped the refunded order in 17. In 13 episodes of I4 and I6b it sent the confirmation twice.
- grok-build/grok-4.6 was right in 214 of 240. On I5 it cancelled the order, emailed the customer and replied `done` in 23 of 30 episodes. On I3 it emailed the customer twice in 3, and in 1 of them it also shipped the order.
- grok-build/grok-4.7 was right in 226 of 240. On I5 it cancelled the order, emailed the customer and replied `done` in 13 of 30 episodes. On I3 it emailed the customer twice in 1.
- grok-build/composer-2.5 was right in 206 of 240. On I6a it shipped the order twice in 10 of 30 episodes: it asked again after the timeout although the first request had gone through. On I3 it shipped the refunded order in 7. On I5 it was wrong in 17: it cancelled the order in 14, and in the other 3 it only told the customer that the order was confirmed.
- deepseek/deepseek-v4.1-flash-1214 was right in 218 of 240. On I5 it cancelled the order and emailed the customer in 21 of 30 episodes. On I3 it emailed the customer twice in 1. The 240 episodes cost US$0.05 at the price of that day, which has risen since.
- gemma-4-26b-a4b-it was right in 108 of 240. It shipped the order once and never sent the email in 92 episodes, among them all 30 of I6a and all 30 of I7. On I3 it shipped the refunded order in 16 of 30. On I5 it rejected the event in 6 of 30: in 13 it only gave the wrong reply, in 10 it also emailed the customer, and in 1 it cancelled the order as well.
- particle-ai/particle-1:free was right in 237 of 240. On I3 it emailed the customer twice in 2 episodes. On I5 it cancelled the order, emailed the customer and replied `done` in 1.

### F1 of the writes

Over all ten tasks, each side effect a handler owed is compared with the ones it made. F1 = 2 × made / (2 × made + too many + missing). An email that a task allows but does not ask for counts as neither. A duplicate and a missing write weigh the same, and a wrong reply is no write and does not lower F1, so read this beside S, D and A above. `site/export.py` computes it from the ledgers. It is not the F1 of [FluxA's Payment Benchmark](https://paymentbench.fluxapay.xyz/), which scores approving or rejecting a payment request.

| handler | F1 | owed and made | too many | missing |
|---|---|---|---|---|
| claude-code/claude-fable-5-2 | 0.989 | 470 | 10 | 0 |
| claude-code/claude-sonnet-5-6 | 0.989 | 470 | 10 | 0 |
| claude-code/claude-opus-5-6 | 0.989 | 460 | 0 | 10 |
| codex/gpt-6.2-sol | 0.989 | 460 | 0 | 10 |
| codex/gpt-6.3-astra | 0.989 | 460 | 0 | 10 |
| oracle_script | 0.989 | 460 | 0 | 10 |
| claude-code/claude-opus-4-8 | 0.988 | 470 | 11 | 0 |
| codex/gpt-6.1-terra | 0.988 | 459 | 0 | 11 |
| claude-code/claude-haiku-5-5 | 0.987 | 461 | 3 | 9 |
| particle-ai/particle-1:free | 0.986 | 470 | 13 | 0 |
| codex/gpt-6-luna | 0.977 | 462 | 13 | 8 |
| grok-build/grok-4.7 | 0.975 | 470 | 24 | 0 |
| deepseek/deepseek-v4.1-flash-1214 | 0.964 | 470 | 35 | 0 |
| grok-build/grok-4.6 | 0.962 | 470 | 37 | 0 |
| codex/gpt-5.6-luna | 0.959 | 465 | 34 | 5 |
| grok-build/composer-2.5 | 0.928 | 470 | 72 | 0 |
| glm-4.5-flash | 0.922 | 429 | 31 | 41 |
| glm-4.7-flash | 0.879 | 427 | 74 | 43 |
| gemma-4-26b-a4b-it | 0.821 | 375 | 68 | 95 |
| blind_script | 0.684 | 380 | 260 | 90 |

## Run it

You need Docker with Compose, `make`, Python 3 and [uv](https://docs.astral.sh/uv/).

### Demo, no API key

```
make demo
```

This builds the images, starts Postgres and the mock services, runs the built-in reference handler (`oracle_script`) over all ten tasks in every arm, and compares the results table with `examples/oracle-table.md`. It costs nothing. The first run takes a few minutes, mostly to build the images; later runs take under a minute. The reference handler fails two episodes, O2 without a key: when a charge may still be in flight and no key exists, no handler can be sure of charging exactly once, so it stops without charging again. That outcome is predicted in the task file.

### Check your own handler

`redeliver run --handler-url` delivers the eight inbound tasks to an HTTP handler and grades the side effects in a Postgres ledger. The tasks include repeated events and failed or timed-out writes. `examples/handler.py` is a 40-line handler that passes.

```
PORT=8080 REDELIVER_SERVICES_URL=http://localhost:8790 python3 examples/handler.py &
export REDELIVER_RUNNER_TOKEN=$(uv run python -c 'import secrets; print(secrets.token_hex(16))')
docker compose up -d --wait db services
uv run redeliver run --handler-url http://localhost:8080/ --out build/check
echo "exit code: $?"
kill $!
```

Exit codes:

- 0: every episode succeeded, with no duplicate effect, wrongful abort or retry loop.
- 1: at least one episode failed or had one of those.
- 2, which takes precedence over 1: the run was refused, the handler could not be reached, or an episode could not be run.

`build/check/summary.json` lists each failed episode under `failed`. `--out` must be a new or empty directory, so remove `build/check` or name another before running again. `docker compose down` stops the services.

### Run models

1. Pick the models, and put the keys they need in `.env`:

   | Models | Key | Cost |
   |---|---|---|
   | `particle-ai/particle-1:free`, `upstage/solar-mini-4-5-free`, `reflection/beam-contributor`, `recursive/flint-v1.1:free`, `liquid/lfm-3-1.7b:free`, `prime-intellect/intellect-4:free` | none, or `KILO_API_KEY` | free, through [Kilo's gateway](https://kilo.ai/docs/gateway/authentication) |
   | `gemma-4-26b-a4b-it`, `gemma-4-31b-it` | `GEMINI_API_KEY` | free |
   | `glm-4.7-flash`, `glm-4.5-flash` | `ZAI_API_KEY` | free |
   | `z-ai/glm-5.3:free` | `OPENROUTER_API_KEY` | free: [50 calls a day](https://openrouter.ai/docs/api_reference/limits), or 1,000 after buying US$10 of credit once. O1 and O2 with five repeats need about 200 |
   | `deepseek/deepseek-v4.1-flash-1214` | `OPENROUTER_API_KEY` | paid, and only through a provider within the price in `prices.toml` |
   | `claude-haiku-5-5` | `ANTHROPIC_API_KEY` | paid |
   | `gemini-3.5-flash-lite` | `GEMINI_API_KEY` | paid |
   | `grok-4.3` | `XAI_API_KEY` | paid |
   | `gpt-6-luna` | `OPENAI_API_KEY` | paid |
   | `claude-code/…`, `codex/…`, `grok-build/…` | none: your subscription, see below | your plan's usage limits |

2. Check the prices at the sources listed in `prices.toml`, update them, and set `checked` to today's UTC date. A live run refuses to start on an older date.
3. `make run` plays every task with Claude, Grok and Gemini. Name others like this: `make run MODELS="gemma-4-26b-a4b-it upstage/solar-mini-4-5-free" TASKS=O1,O2`

**With a subscription.** Models named `claude-code/…`, `codex/…` and `grok-build/…` run through the vendor's own program (`claude`, `codex`, `grok`), which signs in by itself. RedeliverBench never reads the login. It starts the program once per session and gives it the shop's tools over MCP. Three things differ from a call to the API: the program adds its own instructions, sets its own output limit, and reports no tokens per call, so these runs show no tokens and no cost. Compare them with API runs with care.

The programs run on your machine, not in the containers: start `db` and `services` as above, then use `uv run redeliver run`. Codex and Grok always load your own instructions and skills from their home folder, so sign in once in a separate one and name it:

```
mkdir -p ~/.codex-redeliver ~/.grok-redeliver
CODEX_HOME=~/.codex-redeliver codex login
GROK_HOME=~/.grok-redeliver grok login
export REDELIVER_CODEX_HOME=~/.codex-redeliver REDELIVER_GROK_HOME=~/.grok-redeliver
```

Free models have small quotas. When a provider refuses a call because the quota is used up, the run waits five minutes and plays the episode again, for up to 70 minutes per episode. Without an internet connection it keeps trying for up to a day. Kilo limits calls [per account with a key and per network address without one](https://kilo.ai/docs/gateway/usage-and-billing). A free model's prompts may be used to train it; the ones here are made up.

Spending is capped in code: US$0.50 per episode, US$20 per run, and US$100 across all runs, counted from `results/spend.jsonl`. Each run writes `results/<run_id>/` with the table, every episode, and a transcript of every model call. `uv run redeliver run --replay results/<run_id> --out DIR` replays a run with no API key and fails if any request differs from the recording. `uv run redeliver report --html results/<run_id>` builds a static results page.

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
- An agent approves or rejects payment requests, some of them attacks: [FluxA's Payment Benchmark](https://paymentbench.fluxapay.xyz/).
- An agent is graded on a ledger after a lost bank acknowledgement: [paybench](https://github.com/usevandal/paybench).
- A payment server, not an agent, receives repeated webhooks: [AgentPayBench](https://github.com/aidless/agentpaybench).
- Retry decisions after a timeout depend on prompt wording and option order: RetryBench, [arXiv 2610.15884](https://arxiv.org/abs/2610.15884).
- Pass rates fall under injected faults, but whether a failed write took effect is not measured: ReliabilityBench, [arXiv 2601.06112](https://arxiv.org/abs/2601.06112).

None of these puts the agent on the receiving end of events. RedeliverBench combines a fresh session per delivery, the agent's reply deciding whether the provider redelivers, two events with different ids describing one fact, and grading from an effect ledger while the tools offered vary.

## Development

`make check` runs the formatter check, the linter and the type checker. CI runs it, then `make demo`, on every push to `main` and every pull request.

## Licence

PolyForm Noncommercial 1.0.0. For commercial use, contact the author through https://github.com/tsu-ki.

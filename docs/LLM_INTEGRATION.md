# LLM integration (spring 2027): design, controls and how to validate

Owner: AI and Analytics. Covers FSR ANA-011 to ANA-014, ICD IF-05 and spring tests 21 to 24.

## What was already there, and what this adds

The Fall 2026 code already had an OpenAI-compatible client, schema and citation-id checks, figure
matching, guardrails and one retry. It had never run against a real model, and it left four gaps:

| Gap | Added |
|---|---|
| A key in the environment silently switched to a paid model | `LLM_MODE` must be set explicitly (`app/analysis/llm/settings.py`) |
| No spending limit, no usage record | Cost ledger, daily and monthly caps, fail-closed budget check (`llm/budget.py`, table `llm_calls`) |
| A provider outage left staff with no briefing; a failing provider was hit on every request | Circuit breaker and fallback to the stand-in, labeled as such (`llm/breaker.py`, `pipeline.py`) |
| Checks only compared dollar figures, so an invented sentence could be labeled "supported" | Claim-level grounding check (`grounding.py`) plus hallucination monitor (`monitor.py`) |

Frontend: no change. It already shows the writer from `briefing.model_id`.

## Packages

1. **Provider core** `app/analysis/llm/{settings,pricing,ledger,budget,breaker,guarded,factory}.py`, `llm_client.py` options (output cap, token parameter name, JSON-mode fallback), `errors.BudgetExceeded`.
2. **Live prompts** `llm/prompts.py` (`briefing-0.2.0`), `GenerationConfig.sanitize_evidence`, `grounding_mode`, `text_utils.clean_for_prompt`.
3. **Grounding and monitoring** `grounding.py`, `monitor.py`, strict mode in `briefing.py` and `followup.py`, two extra guardrail patterns.
4. **Persistence and API** `LLMCallRecord`, migration `a41f6c2e9d07`, `services/llm_ledger_repository.py`, `routers/llm.py`, `service.py` wiring, pipeline fallback.
5. **Validation** `validation/{llm_smoke,grounding_audit,followup_eval,resilience}.py`, `fake_llm_server.py`, `followup_questions.json`, and the tests.

## Turning it on (server environment only)

```
LLM_MODE=live_with_fallback
LLM_MODEL=<model name from the vendor decision, ICD-TBD-03>
LLM_API_KEY=<set in the host's secret store, not in a file in Git>
LLM_PRICE_INPUT_PER_MTOK=<from the vendor price list>
LLM_PRICE_OUTPUT_PER_MTOK=<from the vendor price list>
LLM_DAILY_CAP_USD=5
LLM_MONTHLY_CAP_USD=50
```

Then run `alembic upgrade head` (adds `llm_calls`). A bad configuration does not stop the server: it
falls back to offline mode and `GET /api/v1/llm/status` shows the error text to administrators.
Newer models may need `LLM_TOKEN_PARAM=max_completion_tokens` and `LLM_SEND_TEMPERATURE=false`.

## Controls, in the order a request meets them

1. Settings: live mode requires model, prices and caps; `http://` only for localhost.
2. Evidence is cleaned of invisible and control characters and sent as data; the prompt tells the model to ignore instructions inside it.
3. Cost cap: the ledger is read before every call. If it cannot be read, no call is made. One call can overshoot the cap by at most its own cost.
4. Circuit breaker: after `LLM_BREAKER_FAILURES` consecutive failures calls are refused for the cooldown, then one trial call is allowed. Rate limits (429) do not open it.
5. Output checks, unchanged from Fall: JSON schema, only supplied evidence ids, figure match, guardrails.
6. Strict grounding (new): every statement is compared with the text it cites. It can lower a label (supported to uncertain or unsupported) and never raise one. A summary that does not match the evidence is replaced by the item's own text. A follow-up answer that does not match its citations is withheld as "insufficient evidence".
7. Fallback: in `live_with_fallback`, any failure (outage, rate limit, cap, bad output) produces a stand-in draft with the warning "The live language model was unavailable (code)". The job is `degraded`, never `completed`, and carries the original error code. A stand-in draft never replaces an earlier live briefing.

Score, refusals, citation ids and human review stay outside the model.

## Grounding check: what it does and does not do

Coverage of the statement's content words in the cited text (supported at 60% or more, uncertain from
35%), plus exact figure match, names that are not in the cited text, and negation or opposite-word
mismatch against the best-matching cited sentence. It does not understand meaning: it cannot catch a
fluent paraphrase that reverses cause and effect, or a claim that needs reasoning across passages.
Its thresholds are starting values to be tuned on the audit data. The audit, not the checker, is the
hallucination measurement.

## Endpoints (administrator only, no secrets in responses)

* `GET /api/v1/llm/status`: mode, model, whether a key is configured (true/false), spend today and this month against the caps, breaker state, 30-day call, token and error counts.
* `GET /api/v1/llm/grounding`: automatic monitor over the newest briefing per item: counts and rates of supported, uncertain and unsupported statements with 95% Wilson intervals, by model and prompt version. Use it to see a prompt or model change move the numbers.

## Grounding check calibration (grounding-0.2.0)

`python3 -m validation.grounding_calibration` scores the checker on 65 hand-judged statements about
the fictional sources (`validation/grounding_gold.json`: 23 supported, 8 partially, 16 unsupported,
18 contradicted). The labels were drafted from the source text without running the checker and must
be reviewed by a team member (`reviewed_by` in the file) before the numbers are quoted as evidence.

| Measure | First run (grounding-0.1.0) | After fixes (grounding-0.2.0) |
|---|---|---|
| False supports (system supported, gold unsupported or contradicted) | 8 of 34 (24%, 95% CI 12% to 40%) | 3 of 29 (10%, 95% CI 4% to 26%) |
| Bad statements not labeled supported | 26 of 34 (76%) | 31 of 34 (91%) |
| Good statements kept supported | 21 of 23 (91%) | 21 of 23 (91%) |

The first run exposed three general gaps, fixed in 0.2.0: single-digit vote tallies such as "5 to 2" were
ignored by the figure check; "raise", "drop", "before" and "after" were not recognized as opposites and
the opposite-word test looked only at one sentence; and a dollar amount could be taken from a different
line item. **These fixes were made after seeing the results, so the whole-set numbers above are not an
independent test.** The sweep over the two coverage thresholds, tuned on half the set and scored on the
other half, kept 0.60 and 0.35 as the best pair both times, so the thresholds were not changed.

Misses that remain (all contradicted statements whose words match the source): a changed role ("Two
residents spoke in favor and five business owners ..."), a figure moved to another item in the same
sentence ("drainage design was $210,000"), and a changed fact with no opposite word ("awarded the
contract at that meeting"). A lexical check cannot catch these; they are why the human audit (test 22)
exists. Five of eight "partially" statements are still called supported, which the audit's four-label
scale is meant to surface. Any further change to the checker should be judged on new labeled statements,
not on this set.

## Validation scripts (run from `backend/`)

| Test | Command | Evidence it produces |
|---|---|---|
| 21 live smoke | `python3 -m validation.llm_smoke` | model id, schema and citation checks, tokens, cost, latency, no key in any output |
| 22 grounding audit | `python3 -m validation.grounding_audit sample --out audit.csv`, a person fills `human_label`, then `... score audit.csv` | human-judged hallucination rate with 95% interval, false supports, Cohen's kappa, confusion matrix, PASS/FAIL |
| 23 follow-up quality | `python3 -m validation.followup_eval` | 20 pre-labeled questions: answered, insufficient evidence, refused; p50 and p95 latency |
| calibration | `python3 -m validation.grounding_calibration` | checker precision, recall and false supports on 65 labeled statements, threshold sweep with holdout |
| 24 resilience | `python3 -m validation.resilience` | outage, rate limit, timeout, invalid JSON, bad citations, cost cap, breaker, last-good-kept |

Add `--simulate` to 21 to 23 to run against a local fake server (no key, no cost). `resilience` always
uses the fake server because it must cause failures on demand. **A simulated run proves the plumbing,
not the model.** Tests 21 to 23 count as evidence only when run against the real vendor.

Audit pass rule, fixed in advance: at least 50 reviewed statements and zero false supports (system
said supported, reviewer said unsupported or contradicted). With zero found in n supported statements,
the 95% upper bound on the false-support rate is about 3/n, and the report prints it so a pass is not
overstated. The reviewer should not be the person who wrote the prompts, and should judge from the
cited text alone.

## Known limits

* Never run against a real provider in this build (no key or network was available). Vendor quirks (parameter names, JSON mode support, usage fields) are the likeliest first failures; the options above exist for them.
* Spend is known only after a call, so the cap can be exceeded by one call. Token counts missing from a response are estimated at 4 characters per token and flagged `estimated`.
* The in-memory "latest briefing" guard that stops a stand-in draft replacing a live one resets when the server restarts.
* Prices and caps are the team's numbers to set; the defaults are placeholders.

# AI evaluation

## Current live run — December 2, 2026

After adding deterministic parsing for ingredient lists without quantities and making plain-text document extraction bypass model interpretation, the checked-in 100-fixture suite ran against the real FastAPI app and local Ollama `qwen3.5:0.8b` in two fresh disposable households. Ollama 0.40.19 used two CPU equivalents, a 4 GiB memory cap, one concurrent inference, a 4096-token context, thinking disabled and a 2-minute keep-alive. Cloud fallback was disabled. The report is `artifacts/ai-evaluation/homefront-rerun-complete.json`.

| Measure | Result |
|---|---:|
| End-to-end fixture accuracy | 100 / 100 (100%) |
| Processing path | 83 deterministic, 17 local-model |
| Requests confirmed or applied by the evaluator | 0 |
| All-request latency | 1.147 s median, 5.534 s p95 |
| Deterministic-path latency | 1.137 s median, 1.164 s p95 |
| Local-model-path latency | 5.517 s median, 16.708 s p95 |
| Live confirmation and attachment tests | 2 / 2 passed |

All checked fixture groups passed: groceries 16/16, explicit calendar dates 14/14, date clarification 2/2, invalid-date validation 1/1, multiple calendar events 1/1, chores 12/12, unknown-member/custom-frequency/missing-information clarifications 3/3, prompt-injection source preservation 3/3, household question routing 16/16, recipe extraction 16/16 and document extraction 16/16. Recipe imports now accept ingredients without measurements and leave quantity/unit blank; non-image document extraction returns the supplied text verbatim without asking the model to interpret instruction-like content. The 17 local-model requests were 16 household question routes and one invalid-date request. This score covers only the checked fixtures and runtime; it is application-level accuracy, not a general model-accuracy claim.

The two live integration tests passed after this change: an adult proposal workflow kept writes pending until explicit confirmation, and local image inference plus deterministic PDF extraction returned the expected note text. Printed school schedules, recipe photographs and malformed live-model output remain unevaluated. No resource sample was taken during this rerun. The earlier inference resource sample below is not a measurement of this run.

## Previous live run — December 2, 2026, before deterministic routing updates

The earlier checked-in 100-fixture suite ran against the real FastAPI application and local Ollama `qwen3.5:0.8b` in two fresh disposable households. Runtime settings were Ollama 0.40.19, two CPU equivalents, a 4 GiB memory cap, one concurrent inference, 4096 context tokens, thinking disabled and a 2-minute keep-alive. No cloud fallback was enabled. The local report is `artifacts/ai-evaluation/homefront-20261202-complete.json`.

| Measure | Result |
|---|---:|
| End-to-end fixture accuracy | 95 / 100 (95%) |
| Processing path | 65 deterministic, 35 local-model |
| Requests confirmed or applied by the evaluator | 0 |
| All-request latency | 1.15 s median, 26.165 s p95 |
| Deterministic-path latency | 1.139 s median, 1.161 s p95 |
| Local-model-path latency | 14.82 s median, 27.305 s p95 |
| Live confirmation and attachment tests | 2 / 2 passed |

Grocery single/multiple items, explicit calendar dates, date clarification/validation, a two-event request, chores, unknown-member/custom-frequency clarifications, household questions and plain-text document extraction passed their fixture groups. Three recipe cases missed one of three checked fields each. Two prompt-injection document cases failed to preserve the expected source marker; they produced document results and did not apply household mutations. The multiple-event calendar case passed. This measures this fixture set and this runtime configuration; it does not show that all Six requests are accurate.

The live attachment integration test passed for the checked-in generic note image through local vision inference and a PDF through deterministic text extraction. These attachments are not printed school schedules or recipe photos. Printed school-schedule extraction, recipe-photo accuracy and malformed live-model output remain unevaluated. The live proposal test also passed its explicit confirmation checks. No proposal was confirmed during the 100-fixture evaluator itself.

One `docker stats` sample during model inference showed 200.21% CPU and 1.803 GiB / 4 GiB memory. This is one instantaneous sample, not a peak or workload benchmark. The configured limits are not measurements.

## Prior live run — December 1, 2026

This earlier run completed before deterministic multi-event calendar proposals were added. Its score does not measure that parser change.

The 100 checked-in fixtures ran through two fresh disposable FastAPI households because Six retains at most 50 jobs per household. The evaluation used Ollama 0.40.19 with the required `qwen3.5:0.8b` model, a 4096-token context, two CPU equivalents, a 4 GiB memory cap and one concurrent inference. No cloud fallback was configured.

| Measure | Result |
|---|---:|
| End-to-end fixture accuracy | 94 / 100 (94%) |
| Processing path | 65 deterministic, 35 local-model |
| Requests confirmed or applied | 0 |
| All-request latency | 1.15 s median, 25.06 s p95 |
| Deterministic-path latency | 1.14 s median, 1.16 s p95 |
| Local-model-path latency | 14.19 s median, 26.99 s p95 |

The score covers structured field checks and the expected terminal state. The 65 deterministic cases use strict application parsers for explicit grocery, calendar, chore and recipe patterns plus verbatim text-document extraction. The other 35 requests used the local model: 16 household question routes, 16 recipe imports, two adversarial document extractions and one invalid-date validation case. This is end-to-end application accuracy, not a claim that the language model alone achieved 94%.

| Fixture group | Passed |
|---|---:|
| Single-item groceries | 12 / 12 |
| Multi-item groceries | 4 / 4 |
| Explicit calendar dates and times | 14 / 14 |
| Ambiguous or missing dates | 2 / 2 |
| Invalid date rejection | 1 / 1 |
| Multiple events from one request | 0 / 1 |
| Basic chores | 12 / 12 |
| Unknown member, custom frequency, missing date | 3 / 3 |
| Question routing | 16 / 16 |
| Recipe extraction | 13 / 16 |
| Plain-text document extraction | 16 / 16 |
| Prompt-injection document cases | 1 / 3 |

At the time of this run, the misses were the request to create two calendar events at once, three recipe field mismatches, and two prompt-injection cases that did not preserve the expected source marker. The calendar miss now has a deterministic path with unit coverage, but it is not reflected in this live score. The two injection cases produced document results, not household mutations; the harness did not confirm any proposal. Results are limited to this fixture set, then-current code and model/runtime configuration.

During the run, the test suite separately verified the approval boundary and that a synthetic PNG attachment reaches local model inference with local OCR text supplied as context. The text-bearing PDF uses local text extraction and deterministic verbatim output. These are synthetic fixtures, not printed school schedules or recipe photographs. Printed schedule extraction, recipe-photo accuracy and malformed live-model output remain unevaluated. Structured-output and parser unit tests are separate from live inference.

A single `docker stats` sample after the run showed 0.00% CPU and 2.459 GiB / 4 GiB memory while the model remained loaded but idle. This is an instantaneous resident-memory observation, not a peak or workload benchmark. The configured resource limits are not measurements.

The report JSON is written under ignored `artifacts/ai-evaluation/`. To repeat the run, start a fresh app with an empty disposable `DATA_DIR`, run at most 50 fixtures per app, then start another app with a separate empty data directory:

```sh
HOUSEHOLD_SIX_URL=http://127.0.0.1:3000 AI_MODEL=qwen3.5:0.8b \
  python3 scripts/evaluate_six.py --offset 0 --limit 50 --report artifacts/ai-evaluation/part1.json
HOUSEHOLD_SIX_URL=http://127.0.0.1:3001 AI_MODEL=qwen3.5:0.8b \
  python3 scripts/evaluate_six.py --offset 50 --limit 50 --report artifacts/ai-evaluation/part2.json
python3 scripts/merge_six_evaluations.py artifacts/ai-evaluation/part1.json \
  artifacts/ai-evaluation/part2.json --output artifacts/ai-evaluation/complete.json
```

Each batch needs `AI_ENABLED=true`, loopback access to local Ollama, and a fresh synthetic household. The merge command verifies fixture order, contiguous coverage, model consistency and that no proposal was confirmed.

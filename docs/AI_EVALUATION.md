# AI evaluation

## Last completed live run — December 1, 2026

This run completed before deterministic multi-event calendar proposals were added. The current branch parses and proposes bounded event batches from explicit exact-date requests and `Title: YYYY-MM-DD` source lines; unit and approval-flow tests cover this behavior. The current parser change has not been rerun against the live fixture suite, so the score below does not measure the current code. A local Ollama endpoint and usable Compose runtime were unavailable in the latest continuation environment.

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

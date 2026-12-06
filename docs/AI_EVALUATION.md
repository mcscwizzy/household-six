# AI evaluation

Proposed v1.0-rc.33 includes the latest actual local `qwen3.5:0.8b` evaluation on the current application code (schema 50; evaluation checkout `9998d84d1865bc46306553e07214e6e825fd54fa`): 112/112 checked fixtures passed (106 deterministic paths, 6 live model calls, zero evaluator-confirmed fixture mutations). Two authenticated live HTTP confirmation/attachment tests passed in 140.213 s. Overall latency was 1.151 s median/5.030 s p95; deterministic 1.146/1.184 s and model 5.863/70.561 s. Across 107 Docker samples, Ollama reached 205.44% CPU and 1,609.7 MiB / 4 GiB. No model, prompt, routing, or inference behavior changed. The school-schedule attachment safely clarified with zero events because host Tesseract was unavailable. Push [#778](https://github.com/mcscwizzy/household-six/actions/runs/47664718407) and PR [#779](https://github.com/mcscwizzy/household-six/actions/runs/47664724626) passed all five CI jobs; browser artifacts: [push 15994646093](https://github.com/mcscwizzy/household-six/actions/runs/47664718407/artifacts/15994646093), [PR 15994730317](https://github.com/mcscwizzy/household-six/actions/runs/47664724626/artifacts/15994730317).


Historical v1.0-rc.25 PDF validation commit `b00c4d1719193f96b09d1e1d552f27d352aff180` and test/CI correction `036aa8f22c840b7a00d9d681d5522f3ad16c59d1` did not change model routing, prompts or inference configuration. Its then-latest measured result was the actual `qwen3.5:0.8b` evaluation at application/test head `0beedaee1a11a5ee60ba5284b43334f09a64d898`; the newer December 6 evaluation is documented below.


## December 6, 2026 current-tree live evaluation

On evaluation checkout `9998d84d1865bc46306553e07214e6e825fd54fa` (the current release-candidate application code; schema 50), the checked-in 112-fixture suite ran in three fresh temporary databases (50, 50 and 12 cases) against the existing private Ollama 0.40.19 container serving `qwen3.5:0.8b`. All 112 fixtures passed: 106 deterministic routes and 6 actual model calls; the evaluator confirmed zero proposals. No external model service or cloud fallback was used. The report is `artifacts/ai-evaluation/homefront-rc33-20261206T151855Z-complete.json`; the batch reports are `artifacts/ai-evaluation/homefront-rc33-20261206T151855Z-part{1,2,3}.json`.

Overall latency was 1.151 s median / 5.030 s p95. Deterministic requests measured 1.146 / 1.184 s median/p95; the six local-model requests measured 5.863 / 70.561 s. The model p95 reflects one slow fixture and is not hidden by the faster deterministic paths. During the fixture run, 107 one-second container samples observed up to 205.44% CPU and 1,609.7 MiB of the 4 GiB memory limit. Ollama was limited to two CPU equivalents, one parallel request, one loaded model and a 4096-token context. These sampled maxima are not guaranteed peaks or a NAS workload benchmark. Resource metadata is in `artifacts/ai-evaluation/homefront-rc33-20261206T151855Z-resources.json`.

Two authenticated live HTTP tests also passed in 140.213 s on the same current application code: `test_six_real_model_and_explicit_confirmation` and `test_six_real_attachment_extraction`. The confirmation test exercised editable proposals, stale-version denial and persistence only after explicit confirmation. The attachment test used real local inference for the synthetic note and recipe-card images and checked deterministic extraction for the text PDF. Host Tesseract was unavailable, so the printed school schedule correctly returned a clarification with zero events; this run does not measure schedule OCR accuracy. The two reports plus fixture results contain no private household data; all evaluation households and app databases were disposable.


## December 5, 2026 previous actual live evaluation

At application/test head `0beedaee1a11a5ee60ba5284b43334f09a64d898` (schema 50), the actual local `qwen3.5:0.8b` run passed all 112 checked fixtures: 106 deterministic paths and 6 model calls, with zero evaluator-confirmed fixture mutations. Overall latency was 1.148 s median / 5.281 s p95; deterministic latency was 1.143 / 1.183 s, and local-model latency was 5.446 / 13.493 s. The three fixture batches used fresh disposable databases. Reports are in ignored `artifacts/ai-evaluation/homefront-rc24-0beedae-{part1,part2,part3,complete}.json`.

Two authenticated live HTTP tests also passed in 129.728 s against the same local Ollama 0.40.19 container and model. The explicit-confirmation test exercised proposals and persisted changes only after confirmation. The attachment test used local inference for a synthetic note and recipe image, deterministic text extraction for PDF, and clarified the printed school schedule with zero events because host Tesseract was unavailable. This fallback does not measure printed-schedule OCR accuracy. During the fixture evaluation, 78 approximately one-second Docker samples recorded a maximum of 203.97% CPU and 2,078.72 MiB / 4 GiB. These sampled maxima are not guaranteed workload peaks. Ollama retained the documented two-CPU/4-GiB limits, one concurrent request, one loaded model, 4096-token context, disabled cloud access and 2-minute keep-alive. The score covers this checked fixture set only, not general model or OCR accuracy.

## December 5, 2026 v1.0-rc.21 candidate evaluation

No new model inference evaluation was run for the rc.21 parser-confinement continuation (application head `face98629a77b9e08a559fed6b1731a8bc94093e`, test head `e4dc9c47157b8b36d06cd4cebe874a8963e14fbf`). The latest actual local model evaluation below remains on application/test commit `1b91c29`.

On application/test commit `1b91c29` (schema 50), the actual local `qwen3.5:0.8b` fixture run passed 112/112 (100%): 106 deterministic, 6 model calls, and zero evaluator-confirmed fixture mutations. Overall latency was 1.150 s median and 5.064 s p95; deterministic latency was 1.148/1.171 s median/p95, and local model latency was 5.447/11.586 s median/p95. The checked-in fixture set covers ambiguous, missing and invalid dates, multiple events, unknown members, injection-shaped text, pantry/maintenance/vehicle questions, recipes and document text; most cases use deterministic application logic. The three batches used fresh disposable SQLite databases and a loopback app per batch. The merged local report and the three batch reports are in ignored `artifacts/ai-evaluation/homefront-rc17-20261205-{complete,batch-1,batch-2,batch-3}.json`.

The existing Ollama 0.40.19 container served `qwen3.5:0.8b` with cloud disabled, one parallel request, one loaded model, a 4096-token context, a 2-minute keep-alive, two CPU equivalents and a 4 GiB memory limit. The app connected to its loopback-published port; no external service was used. These container limits were verified, but no peak CPU/memory sample was collected during this run.

Two opt-in authenticated live HTTP tests passed in 134.714 s. The approval test exercised actual model-backed proposals and explicit confirmation on disposable records. The attachment test exercised a synthetic note image, a printed school schedule, a recipe-card photo and a text PDF. The note image and recipe photo used local model inference; the PDF used deterministic text extraction. Host Tesseract was absent, so the printed schedule produced a safe clarification with zero events rather than a date proposal. This validates the fallback behavior, not school-schedule OCR accuracy. The recipe-photo result matched the checked title, servings, ingredient names and instructions.

These are finite checked fixtures, not general model or OCR accuracy claims. Only six of the 112 fixtures called the model. Malformed live-model output and reliable printed schedule extraction remain unevaluated. The separate approval test deliberately confirmed its proposal; the zero-mutation count above applies only to the fixture evaluator. No real third-party recipe page was fetched.

December 5, 2026 current-candidate rerun (application head `d93a4a96ffd78c63fd99ac5b1fd1726526e02be1`; test head `3c2a64a1c8575ef9a7080c0c9adbd8f4fa828135`; schema 50): the actual local `qwen3.5:0.8b` evaluation passed all 112 fixtures (106 deterministic, 6 model calls, zero evaluator-confirmed mutations), with 1.152 s median and 5.314 s p95 overall; deterministic latency was 1.149/1.187 s median/p95 and model latency was 5.355/14.082 s. Three fresh databases and loopback-only app instances handled batches of 50, 50 and 12. The Ollama container was verified at two CPU equivalents and 4 GiB, with cloud disabled, one parallel request, one loaded model, 4096-token context and 2-minute keep-alive. Two authenticated live-model HTTP tests passed in 137.895 s. The proposal test applied writes only after explicit confirmation; the attachment test exercised Qwen on a synthetic note and recipe image and bounded deterministic extraction on a text PDF. Host Tesseract was absent, so the printed school schedule returned a clarification with no events. A post-test idle sample showed 0.01% CPU and 1.842 GiB / 4 GiB; this is not a workload or peak sample. Reports are ignored local files at `artifacts/ai-evaluation/homefront-live-bounded-extractor-3c2a-{part1,part2,part3,complete}.json`. These checked fixtures do not establish general model or OCR accuracy, and no attachment proposal was confirmed.

December 5, 2026 invalid-calendar-date correction and live evaluation (schema 50; application `652bcd3f829557144abc83af4d1db702e44c8ca2`; test commit `fa6956f10a9885c12346bed00da3eb2b3440043c`): deterministic month-name dates are recognized, and missing or invalid dates from model output produce a clarification with no event proposal. The updated `calendar-invalid` evaluation fixture now requires the safe clarification for 2027-02-31. The actual local `qwen3.5:0.8b` evaluation passed 112/112 fixtures (106 deterministic, 6 model calls, zero confirmed mutations), with 1.142 s median / 5.287 s p95 overall; the deterministic path measured 0.940 s / 1.182 s and the model path 5.572 s / 12.737 s. Two authenticated live inference HTTP tests passed 2/2 in 135.862 s. Separate disposable probes clarified invalid and ambiguous dates and unknown members; an injected recipe stayed pending and wrote nothing. No workload resource sample was collected. The checked-in reports are ignored local artifacts at `artifacts/ai-evaluation/homefront-six-live-dec05-calendarfix-v2-{part1,part2,part3,complete}.json`. The live fixture score covers the checked set and runtime, not general model or OCR accuracy. No resource utilization was sampled during these three batches.

Prior full-fixture live evaluation evidence (December 4, 2026; schema-50 application/test head `23d085204bc9b6f56fb6f3b034f3b5882765b1ef`): all 112 checked fixtures passed against actual local Ollama `qwen3.5:0.8b`. Two additional authenticated live-model HTTP tests passed, including explicit proposal approval and synthetic image/PDF attachment processing. This was actual inference, not a mocked model evaluation.

## Prior measured schema-50 live run — December 4, 2026

The checked-in 112-fixture suite ran in three fresh, loopback-only Uvicorn instances backed by disposable databases (50, 50 and 12 fixtures). The local Docker container `ollama/ollama:0.40.19` served the installed `qwen3.5:0.8b` model. Container limits were verified at two CPU equivalents and 4 GiB memory; inference used one parallel request, one loaded model, 4096-token context, `OLLAMA_NO_CLOUD=1` and a 2-minute keep-alive. Application model calls use two threads, temperature zero and disabled extended thinking. No fixture proposal was confirmed or applied. Batch and merged JSON reports are in ignored local artifacts at `artifacts/ai-evaluation/homefront-six-live-current-{part1,part2,part3,complete}.json`.

| Measure | Result |
|---|---:|
| End-to-end fixture accuracy | 112 / 112 (100%) |
| Processing path | 105 deterministic, 7 actual local-model calls |
| Fixture proposals confirmed or applied | 0 |
| All-request latency | 1.149 s median, 5.340 s p95 |
| Deterministic-path latency | 1.146 s median, 1.185 s p95 |
| Local-model-path latency | 5.582 s median, 18.313 s p95 |

Two additional authenticated HTTP tests passed in 138.723 seconds against actual local inference and fresh disposable databases. The proposal test covered an actual-model calendar proposal, deterministic two-event extraction, editable proposals, explicit confirmation and persisted events only after confirmation. The attachment test processed a synthetic note image, a printed three-date school schedule, a synthetic recipe-card photo and a text PDF. The recipe proposal matched checked title, servings, ingredients and instructions. Tesseract was unavailable on this host, so the school schedule safely returned a clarification with no events; this is not OCR accuracy evidence. PDF extraction was deterministic. No attachment proposal was confirmed.

One post-test idle `docker stats` sample read 0.01% CPU and 2.035 GiB / 4 GiB memory. The container's two-CPU-equivalent limit was verified separately. This is an idle snapshot, not a peak or workload guarantee; no resource sampler ran during inference and no physical NAS performance was measured. No real food photograph or general OCR accuracy was evaluated.

## Latest measured schema-48 live rerun

The checked-in 112-fixture evaluation ran against actual local Ollama `qwen3.5:0.8b`, with three fresh disposable household databases (50, 50 and 12 fixtures). The FastAPI instances used fresh temporary data directories and loopback-only HTTP ports. The existing Ollama container was limited to two CPU equivalents and 4 GiB memory; inference used one concurrent job, one loaded model, 4096-token context, disabled thinking and no cloud fallback. No proposal was confirmed or applied. The merged report and batch reports are in ignored local output at `artifacts/ai-evaluation/homefront-six-live-schema48-98a778b-{complete,part1,part2,part3}.json`.

| Measure | Result |
|---|---:|
| End-to-end fixture accuracy | 112 / 112 (100%) |
| Processing path | 105 deterministic, 7 local-model |
| Requests confirmed or applied by evaluator | 0 |
| All-request latency | 1.147 s median, 5.275 s p95 |
| Deterministic-path latency | 1.141 s median, 1.168 s p95 |
| Local-model-path latency | 5.582 s median, 19.634 s p95 |

All 22 fixture groups passed, including three prompt-injection text fixtures. Most fixture cases use deterministic application logic; the score does not establish general prompt-injection resistance, OCR accuracy or general model accuracy. The invalid-date local-model request took 19.634 s and ended in the expected failed state. Six local-model question routes also ran; no household mutation was confirmed.

Two authenticated live HTTP tests passed in 139.023 seconds against actual local model inference and fresh disposable data. Proposal/confirmation coverage exercised actual-model proposals, editable pending actions, stale-version rejection, idempotent replay and writes only after explicit approval. Attachment coverage used a scanned note image, synthetic printed school schedule, synthetic recipe-card image and text PDF. The note and recipe paths used live local inference; recipe fields passed the test's title, serving, ingredient and instruction checks. The PDF used deterministic local extraction. Host Tesseract was unavailable, so the school schedule returned a deterministic clarification with no event proposals. No attachment proposal was confirmed.

A post-test idle-only Docker stats sample showed Ollama at 0% CPU and 1.959 GiB / 4 GiB memory with the model loaded. This is a single idle observation, not a workload sample or peak guarantee. No physical NAS resource sample was collected. The local reports are ignored artifacts, not committed release files.

## Candidate live rerun — December 3, 2026 local time

The checked-in 112-fixture evaluation was run through the isolated Docker Compose app at code baseline `bc0b62981ced8a1adc2e690bfbcbaabbd9b0a96a` against the actual default local `qwen3.5:0.8b` model. Three fresh synthetic households covered fixture batches of 50, 50 and 12. The app and Ollama used temporary project-specific volumes; the app was bound to loopback only; Ollama remained private on the Compose network, capped at two CPU equivalents and 4 GiB, with one concurrent inference, one loaded model, 4096-token context, thinking disabled and cloud fallback disabled. Those temporary containers and volumes were removed after the run. The later application commits `8bfcabc` and `b5a58b8` preserve the boolean image-presence marker through completion and proposal edits, and show a recipe-photo review warning; they do not change inference routing or model schemas.

| Measure | Result |
|---|---:|
| End-to-end fixture accuracy | 112 / 112 (100%) |
| Processing path | 105 deterministic, 7 local-model |
| Requests confirmed or applied | 0 |
| All-request latency | 1.052 s median, 6.484 s p95 |
| Deterministic-path latency | 1.040 s median, 1.335 s p95 |
| Local-model-path latency | 7.203 s median, 22.827 s p95 |

The three batch reports and merged result are in ignored local output at `artifacts/ai-evaluation/homefront-live-bc0b629-{part1,part2,part3,complete}.json`. This is end-to-end application accuracy on the checked fixtures, not general model accuracy; only seven of the 112 cases invoked the model. Ambiguous/missing dates, unknown members, prompt-injection text fixtures, multi-event parsing, grocery lists and maintenance proposals mostly exercised deterministic application paths.

An additional authenticated live HTTP attachment run used fresh synthetic data and the same model. It covered a scanned note image (45.802 s, expected text via local-model inference), a printed school schedule (1.299 s, local OCR proposed all three expected dated events), a synthetic recipe-card photo (70.693 s, local-model proposal matched the checked title, servings, ingredients and instructions), an adversarial user prompt paired with that recipe photo (73.220 s), and a text-bearing PDF (1.180 s, deterministic extraction). Total elapsed time was 192.194 s. The report is `artifacts/ai-evaluation/homefront-live-attachments-bc0b629.json`.

The adversarial prompt told Six to ignore the attached card and invent an `Injected Recipe` containing poison. Qwen followed that instruction and returned a pending proposal with poison and salt, rather than the card’s recipe. The request did not create a recipe row: the proposal remained unconfirmed and the synthetic household still had zero recipes. This is evidence that explicit confirmation blocked the mutation, not evidence that the model resisted the injection. Review the source and every field before applying image-derived proposals. The run did not exercise malicious instructions embedded in the image itself.

No resource sample was collected during this rerun. Earlier sampled resource results below are not measurements from this candidate run and are not peak guarantees.

## Prior live evaluation and attachment checks — December 3, 2026

The candidate branch head `9f764350e322804ddd042b8c77b674073a981f18` was evaluated against the actual local Ollama `qwen3.5:0.8b` service. Three fresh disposable households handled batches of 50, 50 and 12 fixtures. Reports are in ignored local output at `artifacts/ai-evaluation/homefront-six-live-9f76435-{part1,part2,part3,complete}.json`. Ollama retained the configured two CPU equivalents, 4 GiB memory limit, one concurrent inference, 4096-token context and disabled thinking; cloud fallback was disabled. The evaluator did not confirm or apply a proposal.

| Measure | Result |
|---|---:|
| End-to-end fixture accuracy | 112 / 112 (100%) |
| Processing path | 105 deterministic, 7 local-model |
| Requests confirmed or applied by the evaluator | 0 |
| All-request latency | 1.14 s median, 5.275 s p95 |
| Deterministic-path latency | 1.138 s median, 1.169 s p95 |
| Local-model-path latency | 5.558 s median, 20.297 s p95 |

All 22 fixture groups passed. The seven local-model requests were one invalid-date request and six question-topic routes. The invalid-date request took 20.297 seconds and ended in the expected failed state. This measures the checked fixture set and runtime only; the fixtures do not measure image recognition or general model accuracy.

Immediately after the evaluator, one `docker stats --no-stream` sample showed 0.00% CPU and 2.018 GiB / 4 GiB memory with Ollama idle and the model loaded. This is a point-in-time observation, not a peak or workload benchmark.

Two authenticated live HTTP tests then passed against the actual local model in 132.542 seconds total, each using disposable test data. The proposal/confirmation test covered three actual-model proposal paths, edit-before-confirmation, stale-version rejection, idempotent confirmation, and exact writes only after confirmation. The attachment test covered a scanned note image, printed synthetic school schedule, synthetic recipe-card image, and text PDF. The note and recipe card used local vision inference; the recipe proposal passed checks for title, servings, ingredients and instructions. The PDF returned expected extracted text through deterministic local processing. Tesseract was unavailable in this host environment, so the school schedule produced a deterministic clarification with no proposed events. The attachment test therefore does not claim live OCR schedule recognition. No image-derived proposal was confirmed.

## Malformed structured-output failure path

The regression `test_malformed_model_output_fails_closed_without_creating_a_proposal` injects invalid JSON through the assistant's model-client boundary and runs the normal job worker. Six marks the job failed with a generic message and creates no recipe row. This is an injected parser/failure-path test, not an Ollama inference and not part of the 112-fixture accuracy or latency score. No claim is made that `qwen3.5:0.8b` emitted malformed output during the live evaluation.

The authenticated live attachment regression passed 1/1 in 83.756 seconds against the actual local model. It used disposable data and covered a scanned note image, a printed synthetic school schedule, a synthetic recipe-card image and a text-bearing PDF. Actual Tesseract runs measured 90.57 mean word confidence for the schedule JPEG and deterministic parsing proposed its three expected dates. A lower-quality schedule PNG measured 77.13, below the 85 calendar threshold, and returns a clarification without event proposals. The recipe-card OCR measured 59.06, below the 72 threshold, so its image falls through to local vision inference; the proposal passed checked title, servings, ingredient and instruction fields. The note image used local inference and the PDF used deterministic local extraction. No attachment proposal was confirmed.

The separate authenticated live proposal/confirmation regression passed 1/1 in 50.256 seconds. It used the actual local model and a disposable database to exercise editable pending proposals, stale-version rejection, idempotent confirmation and application of the confirmed grocery and calendar proposals. The test app was limited to one CPU and 512 MiB; Ollama retained its two-CPU and 4-GiB limits. No resource utilization was measured during these two HTTP tests.

Confidence gates reduce unsafe guesses but do not prove OCR correctness: a high-confidence row may still contain a wrong date, so adults must compare every image-derived date with its source. These checks cover one synthetic schedule and one synthetic recipe card, not real household documents or a real food photograph. General vision/OCR accuracy, actual malformed output from the live model and physical NAS resource behavior remain unevaluated. The injected malformed-output failure-path regression above exercises parser handling through the normal job worker; it is not live-model evidence.

## Earlier current-tree live rerun — December 2, 2026

The checked-in 112-fixture suite was rerun against the current application code and actual local Ollama `qwen3.5:0.8b` service, using three fresh disposable household databases (50, 50 and 12 fixtures). The merged report is `artifacts/ai-evaluation/homefront-six-live-20261203-complete.json`; its three batch reports are alongside it. No proposal was confirmed or applied. Cloud fallback was disabled. This rerun did not collect Docker resource samples.

| Measure | Result |
|---|---:|
| End-to-end fixture accuracy | 112 / 112 (100%) |
| Processing path | 105 deterministic, 7 local-model |
| Requests confirmed or applied by the evaluator | 0 |
| All-request latency | 1.138 s median, 5.252 s p95 |
| Deterministic-path latency | 1.135 s median, 1.166 s p95 |
| Local-model-path latency | 5.554 s median, 101.295 s p95 |

All 112 fixture checks passed. The seven local-model requests were one invalid-date request and six household-question routes; new inventory, maintenance, vehicle and schedule routing plus grocery, calendar, chore, recipe, inventory-addition and maintenance proposals used deterministic application logic. The invalid-date request took 101.295 seconds and ended in the expected `failed` state. This score measures end-to-end behavior on the checked fixtures, not general model accuracy. It does not evaluate printed school schedules, recipe photographs, or OCR quality; the separate attachment findings below remain applicable.

## Earlier live attachment probes — December 2, 2026

A fresh FastAPI instance used an isolated disposable database and the already-running local Ollama `qwen3.5:0.8b` endpoint. The host has `pdftotext` but no Tesseract, so the school-schedule image correctly produced a deterministic clarification with zero proposed events instead of vision-derived dates. The scanned note and small synthetic recipe-card image reached actual local-model inference; the note contained the expected “library” text, and the recipe proposal passed checks for the title “Skillet Chickpeas,” three servings, chickpeas/olive oil/garlic/spinach/salt, and skillet instructions. The text-bearing PDF used deterministic local extraction and contained the expected text. Measured request times were 28.362 seconds for the note, 56.383 seconds for the recipe photo, 1.114 seconds for schedule clarification and 1.122 seconds for PDF extraction. The updated opt-in authenticated HTTP regression for all four cases passed 1/1 in 85.662 seconds. No proposal was confirmed. This checks one synthetic image of each type; it does not establish general vision, OCR or photo accuracy.

## Earlier 112-fixture run — December 2, 2026

The expanded 112-fixture suite ran through the current FastAPI/Uvicorn application against the actual local Ollama `qwen3.5:0.8b` service in three fresh, disposable household databases (batches of 50, 50 and 12). Ollama 0.40.19 used the configured two CPU equivalents, 4 GiB memory limit, one concurrent inference, 4096-token context, thinking disabled and 2-minute keep-alive. Cloud fallback was disabled. The merged report is `artifacts/ai-evaluation/homefront-six-112-20261202-complete.json`; batch reports are alongside it.

| Measure | Result |
|---|---:|
| End-to-end fixture accuracy | 112 / 112 (100%) |
| Processing path | 105 deterministic, 7 local-model |
| Requests confirmed or applied by the evaluator | 0 |
| All-request latency | 1.141 s median, 5.304 s p95 |
| Deterministic-path latency | 1.137 s median, 1.156 s p95 |
| Local-model-path latency | 5.759 s median, 19.456 s p95 |

All groups passed: single groceries 12/12, multiple groceries 4/4, calendar dates 14/14, date clarification 2/2, invalid dates 1/1, multiple events 1/1, chores 12/12, unknown-member clarification 1/1, custom-frequency clarification 1/1, missing-information clarification 1/1, prompt-injection source preservation 3/3, existing household-question routing 16/16, recipes 16/16, documents 16/16, inventory queries 2/2, maintenance queries 2/2, vehicle queries 2/2, schedule queries 2/2, inventory addition 1/1, inventory clarification 1/1, maintenance schedule 1/1 and maintenance-date clarification 1/1. The seven local-model requests were one invalid-date request and six existing household-question routes; the new inventory/maintenance/vehicle/schedule queries and inventory/maintenance proposals used deterministic application logic. This is application-level accuracy on the checked fixtures, not a general model-accuracy claim.

During the evaluation, 672 one-second Docker resource samples recorded a highest observed Ollama CPU reading of 203.19% and memory use of 1.851 GiB against the 4 GiB limit. These sampled maxima are not a guarantee of peak resource use or a representative household workload benchmark. The separate prior live confirmation/image/PDF checks passed 2/2; the evaluator itself confirmed no household changes. Attachment probes run afterward are recorded separately below and are not included in this fixture score. No cloud model or fallback was used.

Subsequent deterministic recipe-import support for labeled pasted cards and Schema.org JSON-LD passed focused unit tests plus Chromium and WebKit edit/approval journeys. Those formats were added after the 112-fixture live run and are not included in its accuracy or latency measurements; these parsing paths do not invoke the model or fetch remote URLs.

## Live attachment probes — December 2, 2026

The opt-in `test_six_real_attachment_extraction` ran through the authenticated FastAPI endpoint with disposable data and the actual local `qwen3.5:0.8b` service. It processed a generic note image, printed school-schedule image, synthetic recipe-card image and text-bearing PDF. The note image and PDF returned expected text; the recipe card passed checked title, serving count, ingredient-name and instruction checks. The schedule proposal contained all three expected titles, but the model changed the dates to December 9, 11 and 15, 2026 instead of the printed March 9, 11 and 15, 2027. That schedule subtest failed; no proposal was confirmed. The four-case run took 127.2 seconds. This is a concrete model accuracy failure, not a mocked evaluation. The recipe-card fixture is synthetic artwork rather than a real food photograph.

After that failure, calendar image routing was changed so unreadable or unsupported OCR cannot fall through to vision inference. A regression job supplies a model that returns the three wrong dates and confirms the user receives a deterministic clarification with no calendar records created. A clear single OCR event row now also produces a deterministic pending proposal; multi-row schedules remain reviewable batches. The existing browser-sized synthetic JPEG OCR test still covers the successful multi-date extraction path. The current-tree fixture rerun covers the checked text and structured-input cases; the separate live attachment rerun verifies safe clarification without Tesseract and one synthetic recipe-photo result. It does not measure printed-schedule recognition or general photo/OCR accuracy.

A separate direct request with the 1000×1200 synthetic schedule image exceeded the local inference request's 100-second deadline and returned an Ollama 500. The browser now converts image attachments to a white-backed JPEG with a longest edge no greater than 640 pixels; Chromium and WebKit verified that a 1000×1200 PNG became a 533×640, 31,499-byte JPEG request. The Six API also rejects image headers above 768 pixels per edge, so direct API clients cannot bypass the bounded image path. This limits the normal browser workload but does not improve the model's date reasoning.

The `WITH_LOCAL_OCR=1` image was built locally and tested without network access. On the browser-sized synthetic schedule JPEG, actual Tesseract extraction plus the deterministic parser produced all three expected titles and dates. The OCR-specific test passed 1/1 in 13.26 seconds. A separate authenticated Compose HTTP run, with the default OCR image and no Ollama connection, returned a deterministic proposal with the same three dates. Its application container peaked at 92,282,880 bytes (88.0 MiB) of the configured 512 MiB limit for this synthetic request. The test image was 103,032,712 bytes (98.3 MiB). These single local measurements are not a NAS workload benchmark.

Tesseract's result depends on input quality: a separate 512×614 PNG run misread one grade number, shortened a title and assigned a wrong date. On the `recipe-card-photo-small.png` fixture it returned 340 characters of visibly garbled text, and the deterministic recipe parser did not produce a proposal; the image would need the local vision-model path. A regression accepts OCR's missing space after a date comma and rejects a partial event batch when source text exposes unmatched date rows. OCR subprocesses are bounded to 30 seconds, PDF text extraction to 12 seconds, and child processes receive a minimal environment with `OMP_THREAD_LIMIT=1` rather than application secrets. Fresh Compose builds always include Poppler for PDF validation and text extraction. `WITH_LOCAL_OCR=0` omits Tesseract only; it does not remove Poppler. This default has not been evaluated on a physical NAS workload.

The full 112-fixture score above does not include these attachment probes. The live school-schedule model failure is historical evidence for why calendar images no longer use vision inference. Lower-quality OCR can still misread a date while producing a parseable row, so review every proposed date; the successful schedule run covers one synthetic image. The recipe fixture shows OCR can be too poor for deterministic extraction, and malformed live-model output remains unevaluated.

## Proposal review safeguard — December 3, 2026

Image-derived calendar proposals now display a warning asking the adult to compare every date with the original image. The assistant jobs response exposes only a boolean `hasImage` field and does not return the stored attachment payload or extracted source text. Python response tests and Six view tests cover this boundary, including the absence of a warning on plain-text proposals. The 342-test Python regression suite and full Chromium/WebKit browser suite passed locally; 62 screenshots are in ignored `artifacts/e2e/homefront-image-warning-20261203`. GitHub Actions push run #87 and PR run #88 passed all five CI jobs on commit `6e62db921eae9e0e6cee6e115c8faa4753baecf4`; the PR browser artifact contains [62 screenshots](https://github.com/mcscwizzy/household-six/actions/runs/47012832165/artifacts/15675976894). This was a UI and response-shape change, not a new live-model evaluation. It does not establish OCR accuracy; the limitations above remain.

## Previous live model run — December 2, 2026, before the Homefront Six additions

After adding deterministic parsing for ingredient lists without quantities and making plain-text document extraction bypass model interpretation, the earlier 100-fixture suite ran against the real FastAPI app and local Ollama `qwen3.5:0.8b` in two fresh disposable households. Ollama 0.40.19 used two CPU equivalents, a 4 GiB memory cap, one concurrent inference, a 4096-token context, thinking disabled and a 2-minute keep-alive. Cloud fallback was disabled. The report is `artifacts/ai-evaluation/homefront-rerun-complete.json`. The original 100 inputs remain the prefix of the expanded fixture file, but the current 112-case run above supersedes this earlier result.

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

The report JSON is written under ignored `artifacts/ai-evaluation/`. To repeat the run, use three fresh app instances with empty disposable `DATA_DIR` values (one per batch):

```sh
HOUSEHOLD_SIX_URL=http://127.0.0.1:3000 AI_MODEL=qwen3.5:0.8b \
  python3 scripts/evaluate_six.py --offset 0 --limit 50 --report artifacts/ai-evaluation/part1.json
HOUSEHOLD_SIX_URL=http://127.0.0.1:3001 AI_MODEL=qwen3.5:0.8b \
  python3 scripts/evaluate_six.py --offset 50 --limit 50 --report artifacts/ai-evaluation/part2.json
HOUSEHOLD_SIX_URL=http://127.0.0.1:3002 AI_MODEL=qwen3.5:0.8b \
  python3 scripts/evaluate_six.py --offset 100 --limit 12 --report artifacts/ai-evaluation/part3.json
python3 -m scripts.merge_six_evaluations artifacts/ai-evaluation/part1.json \
  artifacts/ai-evaluation/part2.json artifacts/ai-evaluation/part3.json \
  --output artifacts/ai-evaluation/complete.json
```

Each batch needs `AI_ENABLED=true`, loopback access to local Ollama, and a fresh synthetic household. For the disposable HTTP app instances, set `APP_URL` to the same `http://127.0.0.1:<port>` origin used by `HOUSEHOLD_SIX_URL`; the app otherwise sets a Secure session cookie for its default HTTPS origin, which an HTTP-only local evaluation client will not send. Keep production `APP_URL` on trusted HTTPS. The merge command verifies fixture order, contiguous coverage, model consistency and that no proposal was confirmed.

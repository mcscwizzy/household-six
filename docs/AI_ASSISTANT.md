# Six local assistant

Six is optional. In the browser, open **More → Six**, choose an action and enter a request. Grocery, calendar, chore and recipe actions create a proposal that an adult must explicitly apply. Household questions read current calendar, chores, shopping, meals or point balances. Document extraction displays text and a summary for review. Requests and results belong to the submitting account and expire after one day.

## Bundled Ollama

```sh
AI_ENABLED=true docker compose --profile six up -d --build
docker compose --profile six exec ollama ollama pull qwen3.5:0.8b
```

The Ollama container has two CPU equivalents, a 4 GB memory limit, one loaded model, one concurrent inference, a 4096-token context and cloud features disabled. The app requests `think: false` and defaults to a two-minute keep-alive. Set `AI_KEEP_ALIVE=0` to unload after each request. The Ollama service has no published port.

For an existing private LAN runtime, set `AI_ENABLED=true` and `AI_BASE_URL=http://<private-LAN-address>:11434` on the application. Install the model and configure local-only mode, queueing and resource limits on the LAN service itself. The app connects only to private addresses and uses one inference worker.

## Extraction

Paste text or attach a UTF-8 text file, PDF, PNG or JPEG up to 550 KB. The browser converts image attachments to a white-backed JPEG with a longest edge of at most 640 pixels; the API also checks image dimensions and rejects either edge above 768 pixels. Fresh Docker Compose builds always include Poppler for PDF validation and text extraction; Tesseract OCR is included by default. Set `WITH_LOCAL_OCR=0` to omit Tesseract while keeping Poppler. Host installs can provide the binaries on `PATH`. Image OCR runs locally with a 30-second bound. Recipe and generic text extraction may use local vision inference when OCR returns no text; calendar images do not. OCR subprocesses receive a minimal environment, set `OMP_THREAD_LIMIT=1` and do not inherit application secrets. PDFs use up to five pages of embedded text, with a 12-second extraction bound. Scan-only PDFs require separate OCR before import.

Pasted and locally extracted text is returned as source content without model interpretation for document extraction, including when the text contains instruction-like phrases. Calendar images use local OCR and deterministic date parsing only. A clear single date row creates one pending event; supported multiple rows create a reviewable batch. If OCR is missing, incomplete or outside the supported row formats, Six asks for a clearer image or exact dates instead of using vision to infer them. Recipe images may use local vision inference; recipe imports may omit ingredient quantities, which remain blank for adult review. See [measured image and schedule results](AI_EVALUATION.md#live-attachment-probes--december-2-2026) for OCR accuracy limits.

The queue persists across restarts, accepts eight active jobs and retains up to 50 recent jobs per household. A restarted worker can retry a previously running job once. Model output is limited to typed fields, and the application validates dates, authorization and writes at confirmation.

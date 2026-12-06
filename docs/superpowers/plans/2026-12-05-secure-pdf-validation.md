# Secure PDF Upload Validation Implementation Plan

> **For agentic workers:** Execute this plan inline, test-first, on `feat/operation-homefront`. The user explicitly directed continuous implementation without a planning handoff.

**Goal:** Reject malformed PDFs before storing them, using bounded local parsing.

**Architecture:** Extract the existing process-group and resource-limited parser launcher into a shared internal module. Reuse it from Six and document upload validation; keep PDF files in a private temporary directory until validation succeeds.

**Tech Stack:** Python 3.12, FastAPI, SQLite, Poppler `pdfinfo`, Docker Compose, unittest.

**Spec:** `docs/superpowers/specs/2026-12-05-secure-pdf-validation-design.md`; requirement in `docs/REQUIREMENTS.md` under Documents.

## Global Constraints

- Keep local private document storage and current household authorization.
- Keep the existing 10 MiB upload cap and application architecture.
- Parser reads only the generated input and approved system runtime files; retain CPU, memory, output, descriptor, timeout, Landlock, and seccomp bounds.
- Do not add external services or Python parser dependencies.
- Do not log document contents or metadata.

## Review Focus

- A header/EOF-only malformed PDF must fail before storage.
- A valid one-page PDF must remain uploadable and previewable.
- Missing parser, parser error, timeout, and excessive parser output must fail closed.
- Parser validation must not gain access to sibling temporary files or network.
- Failed validation must roll back metadata and remove temporary/private files.

---

### Task 1: Pin PDF validation behavior

**Files:**
- Create: `tests/pdf_fixtures.py`
- Modify: `tests/test_documents.py`
- Modify: `tests/test_runtime.py`

**Interfaces:**
- `valid_pdf()` returns a hand-checked minimal one-page PDF with a correct cross-reference table.

- [x] Add hand-built classic-xref and xref-stream fixtures and change fake PDF upload fixtures to use a structurally valid PDF.
- [x] Add a regression proving a `%PDF`/`%%EOF` file with an invalid cross-reference is rejected and no row/file is retained.
- [x] Confirm the malformed-PDF regression failed before the fix because the signature-only check accepted it.

Evidence: `/usr/bin/pdfinfo` returns exit 0 and `Pages: 1` for the fixture after `startxref` is changed to `999999`; the upload validator therefore also needs to check that the final `startxref` points to an xref table or xref stream before invoking Poppler.

### Task 2: Share the bounded parser launcher

**Files:**
- Create: `app/parser_sandbox.py`
- Modify: `app/assistant.py`
- Test: `tests/test_assistant_attachments.py`
- Test: `tests/test_assistant_routing.py`

**Interfaces:**
- `run_limited_parser(command, *, kind, read_paths=(), timeout, env, stdout, stderr=None) -> None` preserves current process-group cleanup and delegates resource/file/network restrictions to `app/limited_exec.py`; default stderr remains discarded.

- [x] Add a test that asks the launcher to capture a child's stderr, verify it fails with the current signature, then move the existing launcher without changing default behavior; import it into `app.assistant` to preserve its current internal test seam.
- [x] Run the attachment sandbox and assistant routing suites; confirm existing timeout, descendant cleanup, and confinement regressions pass.

### Task 3: Validate PDF structure before storage

**Files:**
- Modify: `app/documents.py`
- Modify: `Dockerfile`
- Test: `tests/test_documents.py`
- Test: `tests/test_runtime.py`

**Interfaces:**
- `documents._validate_pdf(content: bytes) -> None` verifies a final `startxref` pointer targets a classic xref table or an xref-stream object, writes a private temporary input, runs `pdfinfo` located from the configured PATH through `run_limited_parser(kind="pdf", timeout=12, read_paths=(input_path,))`, caps parser output, requires a valid `Pages:` result, and raises the existing generic 422 on any failure.

- [x] Call `_validate_pdf` for `application/pdf` in `_detected_type` after the size/signature checks.
- [x] Install `poppler-utils` in the application image even when optional OCR is disabled; keep Tesseract optional. The existing browser PDF fixture already has a valid xref table, so leave its generator unchanged and verify it still uploads.
- [x] Confirm malformed, timeout, missing-parser, and oversized-output cases fail before durable writes; confirm valid classic-xref and xref-stream PDFs still preview for authorized members.
- [x] Run the relevant document, parser sandbox, live HTTP, Chromium and WebKit tests.

### Task 4: Reconcile security and release docs

**Files:**
- Modify: `AGENTS.md`
- Modify: `docs/FEATURE_PARITY.md`
- Modify: `docs/KNOWN_LIMITATIONS.md`
- Modify: `docs/SECURITY.md`

- [x] State that PDFs receive bounded Poppler parsing before storage; retain the limitation that there is no antivirus scan or guarantee of malware detection.
- [x] Run the complete Python suite, compileall, JS view checks, Compose configuration and `git diff --check`.
- [x] Commit the verified change on `feat/operation-homefront`.

**Verification:** The standard suite passed 574 tests (505 passed, 69 skipped); a separate live document HTTP test passed 1/1. The Playwright run passed Chromium and WebKit with 66 screenshots in `artifacts/e2e/homefront-pdf-validation-20261205/`. The Compose v1.29.2 run with `WITH_LOCAL_OCR=0` verified Poppler-only packaging, parser confinement, PDF upload/preview, restart persistence, and database/file restore into a separate disposable volume. The change does not add schema migrations or alter household data.

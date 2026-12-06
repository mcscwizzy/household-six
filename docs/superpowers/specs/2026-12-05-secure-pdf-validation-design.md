# Secure PDF Upload Validation

## Intent

Validate the structure of uploaded PDFs before saving them. The current header and EOF check accepts malformed files; the document requirement calls for content validation and safe handling of untrusted documents.

## Constraints

- Keep files local, private, and outside public static paths.
- Keep the current 10 MiB upload cap and authenticated document flow.
- Run PDF parsing in the existing bounded Linux parser sandbox, with file reads limited to the temporary upload and with network/process restrictions.
- Do not add a hosted service or cloud dependency.
- Keep the existing FastAPI, SQLite, storage, and authorization architecture.

## Approaches

1. **Strengthen signatures only.** Smallest change, but it cannot establish that a PDF can be parsed and does not meet the content-validation requirement.
2. **Use the system Poppler `pdfinfo` parser in the bounded sandbox.** Reuses the project’s current parser controls and adds no Python package. It requires `poppler-utils` in the application image and fails closed when the parser cannot verify a file. **Chosen** because the Docker image already uses Poppler for local extraction and the parser can be restricted to the temporary input.
3. **Add a Python PDF parsing dependency.** This gives an in-process API but adds a parser dependency and would run untrusted parsing in the web process unless separately sandboxed.

## Behavior

- A PDF upload is accepted only after a strict `startxref` offset check and the bounded parser exits successfully with a valid page count. The offset preflight is needed because Poppler can repair a broken pointer and still report success.
- Malformed, encrypted-without-a-usable-password, timed-out, oversized-output, or unprocessable PDFs return the existing generic content-validation error and leave no metadata or file behind.
- PDF previews and downloads retain their existing authorization, sandbox, attachment, and no-store rules.
- Antivirus scanning and full malware detection remain outside this change and must remain documented as absent.

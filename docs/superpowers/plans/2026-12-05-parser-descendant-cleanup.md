# Parser Descendant Cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop every parser process-group member when an extraction times out or its leader exits.

**Architecture:** Keep `app/limited_exec.py` as the sandboxed child launcher. Add one assistant-level `Popen` runner that constructs the existing limited-exec command, waits with a deadline, kills the process group on timeout and after leader exit, and preserves `CalledProcessError` behavior.

**Tech Stack:** Python 3.12, `subprocess`, POSIX process groups, existing Linux Landlock/seccomp helper, SQLite-backed FastAPI application.

**Spec:** `docs/superpowers/specs/2026-12-05-parser-descendant-cleanup-design.md`

## Global Constraints

- Do not change the application architecture or household data.
- Keep parser execution fail-closed on unsupported platforms.
- Keep the existing 12-second PDF and 30-second image/OCR parent deadlines.
- Add no runtime dependency.
- Use the project `.venv` and the existing CI Compose path for verification.

## Review Focus

- Descendants that outlive a parser leader: test that their inherited output descriptor cannot receive delayed writes after the runner returns.
- Parser timeout: verify the process group is terminated and a timeout is still reported.
- Group escape attempt: verify `setsid` and `setpgid` cannot detach parser descendants from cleanup.
- Normal parser failure: preserve nonzero exit detection as `CalledProcessError`.
- Group cleanup after successful leader exit: ensure a lingering child is terminated without breaking captured parser output.
- Temporary input confinement: keep the existing `--read-path` argument and sandbox smoke behavior intact.

---

### Task 1: Add a process-group timeout regression

**Files:** `tests/test_assistant_attachments.py`

**Interfaces:** Calls the new `assistant.run_limited_parser(command, *, kind, read_paths, timeout, env, stdout)` helper with a real sandboxed Python child that forks a delayed writer.

- [x] Add tests first. They expect `TimeoutExpired`, verify descendants cannot detach with `setsid` or `setpgid`, verify parent signaling is denied, preserve successful leader output, and preserve nonzero-exit reporting.
- [x] Run the focused test and verify it fails because the runner does not yet exist.
- [x] After adding the runner, add architecture-specific `setsid`/`setpgid` and process-signal denials to the existing seccomp policy and verify the escape regressions fail before those policy changes.

### Task 2: Add and integrate the bounded process-group runner

**Files:** `app/assistant.py`, `tests/test_assistant_attachments.py`

**Interfaces:** `run_limited_parser(command, *, kind, read_paths=(), timeout, env, stdout)` constructs the current limited-exec command, starts a new session, waits for the leader, sends `SIGKILL` to the process group on timeout and after leader exit, reaps the leader, then raises `TimeoutExpired` or `CalledProcessError` as appropriate.

- [x] Replace the `subprocess.run` calls in PDF/image extraction with this helper without changing their caps, timeout values or output parsing.
- [x] Run the focused timeout/descendant test and existing attachment tests; update legacy OCR tests to mock the helper seam.
- [x] Run the full Python suite (566 tests: 498 passed, 68 environment-gated skips), all 12 view checks, Chromium/WebKit (64 screenshots), compileall, Compose configuration and `git diff --check`. Local Compose integration could not run because the Docker daemon is unavailable; hosted CI remains pending.
- [ ] Review the diff and commit the implementation; run hosted CI after push.

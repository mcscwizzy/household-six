# Parser Descendant Cleanup Design

## Intent

Ensure a timed-out or early-exiting local Poppler/Tesseract process cannot leave descendants running outside the parser invocation's wall-time bound.

## Goals and constraints

- Preserve the existing Linux Landlock, seccomp, CPU, memory, file-size, descriptor, stack and core limits.
- Keep parser invocation in a new session/process group.
- Prevent parser descendants from escaping that process group with `setsid` or `setpgid`.
- Prevent parser processes from signaling the parent application with kill-family syscalls.
- Terminate all group members on timeout and clean up descendants after the leader exits.
- Preserve current stdout capture, generic error handling and fail-closed behavior.
- Avoid adding a dependency, changing stored household data, or denying harmless parser threads.

## Approaches

- Keep `subprocess.run`: rejected because timeout kills only its direct child.
- Deny all process/thread creation in seccomp: rejected because it may break parser libraries that create threads.
- Use `Popen` with the existing new session, deny session/group changes and signal-sending syscalls, kill the process group on timeout, and clean remaining group members after leader exit: selected because it enforces bounded execution while retaining parser compatibility.

## Acceptance

Integration regressions launch a sandboxed parser process that forks delayed writers. Timeout cleanup must prevent late output; successful leader exit must clean lingering children; descendants must not escape cleanup with `setsid` or `setpgid`; and parent process signaling must be denied. Existing parser sandbox, attachment, full-suite and Compose checks remain required.

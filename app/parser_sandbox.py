"""Launch local document parsers under the shared Linux sandbox."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


LIMITED_EXECUTOR = Path(__file__).with_name("limited_exec.py")


def _kill_parser_process_group(process_group):
    if hasattr(os, "killpg"):
        try:
            os.killpg(process_group, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _wait_limited_process(process, command, timeout):
    """Wait without reaping the leader until its process group has been killed."""
    waitid_flags = (getattr(os, "WEXITED", 0) | getattr(os, "WNOHANG", 0)
                    | getattr(os, "WNOWAIT", 0))
    if (hasattr(os, "waitid") and hasattr(os, "P_PID") and waitid_flags
            and hasattr(os, "killpg")):
        deadline = time.monotonic() + timeout
        while True:
            try:
                result = os.waitid(os.P_PID, process.pid, waitid_flags)
            except InterruptedError:
                continue
            if result is not None and result.si_pid:
                _kill_parser_process_group(process.pid)
                return process.wait()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill_parser_process_group(process.pid)
                process.wait()
                raise subprocess.TimeoutExpired(command, timeout)
            time.sleep(min(0.01, remaining))
    try:
        return_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_parser_process_group(process.pid)
        process.wait()
        raise
    _kill_parser_process_group(process.pid)
    return return_code


def run_limited_parser(command, *, kind, read_paths=(), timeout, env, stdout, stderr=None):
    """Run a local parser in a bounded process group and reap timed-out work."""
    limited_command = [sys.executable, str(LIMITED_EXECUTOR), kind]
    for path in read_paths:
        limited_command.extend(("--read-path", path))
    limited_command.extend(command)
    process = subprocess.Popen(
        limited_command, stdin=subprocess.DEVNULL, stdout=stdout,
        stderr=subprocess.DEVNULL if stderr is None else stderr,
        env=env, close_fds=True, start_new_session=True,
    )
    try:
        return_code = _wait_limited_process(process, limited_command, timeout)
    except subprocess.TimeoutExpired:
        raise
    except BaseException:
        _kill_parser_process_group(process.pid)
        process.wait()
        raise
    if return_code:
        raise subprocess.CalledProcessError(return_code, limited_command)

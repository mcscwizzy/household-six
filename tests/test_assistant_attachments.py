"""Tests for bounded local attachment extraction."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import unittest

from app import assistant, limited_exec


def parser_python_executable():
    for candidate in (sys.executable, "/usr/bin/python3"):
        resolved = os.path.realpath(candidate)
        if resolved.startswith("/usr/") and os.access(resolved, os.X_OK):
            return resolved
    return None


def parser_sandbox_available():
    if (not sys.platform.startswith("linux") or platform.machine().lower() not in limited_exec._DENIED_SYSCALLS
            or parser_python_executable() is None):
        return False
    try:
        return limited_exec._landlock_abi_version() >= 1
    except OSError:
        return False


@unittest.skipUnless(parser_sandbox_available(), "Linux Landlock parser sandbox is unavailable")
class AssistantAttachmentSandboxTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.input_path = Path(self.temporary.name) / "input.pdf"
        self.input_path.write_bytes(b"sandboxed parser input")
        self.parser = parser_python_executable()

    def run_parser(self, source, *, timeout):
        return assistant.run_limited_parser(
            [self.parser, "-c", source], kind="ocr", read_paths=[str(self.input_path)],
            timeout=timeout, env={"PATH": os.defpath}, stdout=self.output,
        )

    def test_timeout_kills_forked_parser_descendant(self):
        source = (
            "import os,time; child=os.fork(); "
            "(time.sleep(1),os.write(1,b'descendant-write'),os._exit(0)) if child==0 else time.sleep(30)"
        )
        with tempfile.TemporaryFile() as output:
            self.output = output
            with self.assertRaises(subprocess.TimeoutExpired):
                self.run_parser(source, timeout=0.2)
            time.sleep(1.2)
            output.seek(0)
            self.assertEqual(output.read(), b"")

    def test_successful_parser_exit_kills_lingering_descendant(self):
        source = (
            "import os,time; child=os.fork(); "
            "(time.sleep(1),os.write(1,b'descendant-write'),os._exit(0)) if child==0 "
            "else (os.write(1,b'parser-output'),os._exit(0))"
        )
        with tempfile.TemporaryFile() as output:
            self.output = output
            self.run_parser(source, timeout=5)
            time.sleep(1.2)
            output.seek(0)
            self.assertEqual(output.read(), b"parser-output")

    def test_parser_cannot_move_descendant_out_of_cleanup_process_group(self):
        source = """import os,time
child=os.fork()
if child == 0:
    for detach in (os.setsid, lambda: os.setpgid(0, 0)):
        try:
            detach()
        except OSError:
            pass
    time.sleep(1)
    os.write(1,b'descendant-write')
    os._exit(0)
os.write(1,b'parser-output')
"""
        with tempfile.TemporaryFile() as output:
            self.output = output
            self.run_parser(source, timeout=5)
            time.sleep(1.2)
            output.seek(0)
            self.assertEqual(output.read(), b"parser-output")

    def test_parser_cannot_probe_parent_process_signaling(self):
        source = """import os
try:
    os.kill(os.getppid(), 0)
except PermissionError:
    os.write(1,b'signal-blocked')
else:
    os.write(1,b'signal-allowed')
"""
        with tempfile.TemporaryFile() as output:
            self.output = output
            self.run_parser(source, timeout=5)
            output.seek(0)
            self.assertEqual(output.read(), b"signal-blocked")

    def test_nonzero_parser_exit_remains_a_checked_subprocess_error(self):
        with tempfile.TemporaryFile() as output:
            self.output = output
            with self.assertRaises(subprocess.CalledProcessError) as failed:
                self.run_parser("raise SystemExit(7)", timeout=5)
            self.assertEqual(failed.exception.returncode, 7)

    def test_parser_launcher_can_capture_diagnostics_when_requested(self):
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as diagnostics:
            assistant.run_limited_parser(
                [self.parser, "-c", "import sys; sys.stderr.write('parser diagnostic')"],
                kind="ocr", read_paths=(str(self.input_path),), timeout=5,
                env={"PATH": os.defpath}, stdout=output, stderr=diagnostics,
            )
            diagnostics.seek(0)
            self.assertEqual(diagnostics.read(), b"parser diagnostic")


if __name__ == "__main__":
    unittest.main()

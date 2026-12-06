"""Resource bounds for local OCR and PDF text extraction processes."""
import json
import os
from pathlib import Path
import platform
import resource
import socket
import subprocess
import sys
import tempfile
import unittest

from app import limited_exec


def sandbox_python_executable():
    for candidate in (sys.executable, "/usr/bin/python3"):
        resolved = os.path.realpath(candidate)
        if resolved.startswith("/usr/") and os.access(resolved, os.X_OK):
            return resolved
    return None


def parser_sandbox_available():
    if (not sys.platform.startswith("linux")
            or platform.machine().lower() not in limited_exec._DENIED_SYSCALLS
            or sandbox_python_executable() is None):
        return False
    try:
        return limited_exec._landlock_abi_version() >= 1
    except OSError:
        return False


@unittest.skipUnless(os.name == "posix" and hasattr(resource, "RLIMIT_AS"),
                     "local process resource limits require POSIX")
class LimitedExecTest(unittest.TestCase):
    @unittest.skipUnless(parser_sandbox_available(), "Linux Landlock parser sandbox is unavailable")
    def test_exec_applies_pdf_and_ocr_resource_limits_before_replacing_itself(self):
        script = Path(limited_exec.__file__)
        parser_python = sandbox_python_executable()
        probe = """import json,resource
names=('RLIMIT_CPU','RLIMIT_AS','RLIMIT_FSIZE','RLIMIT_NOFILE','RLIMIT_STACK','RLIMIT_CORE')
print(json.dumps({name:resource.getrlimit(getattr(resource,name)) for name in names}))
"""
        for mode, cpu in (("pdf", 6), ("ocr", 17)):
            with self.subTest(mode=mode):
                completed = subprocess.run(
                    [sys.executable, str(script), mode, parser_python, "-c", probe],
                    check=True, capture_output=True, text=True, timeout=5,
                    env={"PATH": os.environ.get("PATH", os.defpath)},
                )
                limits = json.loads(completed.stdout)
                self.assertLessEqual(limits["RLIMIT_CPU"][0], cpu - 1)
                self.assertLessEqual(limits["RLIMIT_CPU"][1], cpu)
                self.assertLessEqual(limits["RLIMIT_AS"][1], 384 * 1024 * 1024)
                self.assertLessEqual(limits["RLIMIT_FSIZE"][1], 1024 * 1024)
                self.assertLessEqual(limits["RLIMIT_NOFILE"][1], 64)
                self.assertLessEqual(limits["RLIMIT_STACK"][1], 16 * 1024 * 1024)
                self.assertEqual(limits["RLIMIT_CORE"], [0, 0])

    def test_exec_rejects_a_relative_executable(self):
        with self.assertRaises(ValueError):
            limited_exec.exec_limited("pdf", ["pdftotext"])

    @unittest.skipUnless(parser_sandbox_available(), "Linux Landlock parser sandbox is unavailable")
    def test_exec_rejects_an_executable_outside_the_system_image(self):
        with self.assertRaisesRegex(ValueError, "system image"):
            limited_exec._restrict_filesystem(["/opt/runner/python"], [])

    @unittest.skipUnless(parser_sandbox_available(), "Linux Landlock parser sandbox is unavailable")
    def test_exec_confines_parser_file_reads_to_the_input_and_system_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowed = root / "input.pdf"
            secret = root / "private.txt"
            allowed.write_bytes(b"input")
            secret.write_text("private", encoding="utf-8")
            probe = """import json,sys
def readable(path):
    try:
        open(path,'rb').read(1)
        return True
    except OSError:
        return False
def writable(path):
    try:
        open(path,'wb').close()
        return True
    except OSError:
        return False
print(json.dumps({'input':readable(sys.argv[1]),'private':readable(sys.argv[2]),'system':readable('/etc/hosts'),'write':writable(sys.argv[2]+'.new')}))
"""
            bootstrap = (
                "import sys; from app.limited_exec import exec_limited; "
                "parser,probe,allowed,secret=sys.argv[1:5]; "
                "exec_limited('pdf',[parser,'-c',probe,allowed,secret], read_paths=[allowed])"
            )
            completed = subprocess.run(
                [sys.executable, "-c", bootstrap, sandbox_python_executable(),
                 probe, str(allowed), str(secret)],
                check=True, capture_output=True, text=True, timeout=5,
                env={"PATH": os.environ.get("PATH", os.defpath)},
            )
            self.assertEqual(json.loads(completed.stdout), {
                "input": True, "private": False, "system": True, "write": False,
            })

    @unittest.skipUnless(parser_sandbox_available(), "Linux parser sandbox is unavailable")
    def test_exec_denies_network_socket_creation(self):
        try:
            probe_socket = socket.socket()
        except OSError:
            self.skipTest("the test runner already blocks network sockets")
        else:
            probe_socket.close()
        probe = """import errno,json,socket
try:
    socket.socket()
    denied=False
except OSError as error:
    denied=error.errno==errno.EPERM
print(json.dumps({'denied':denied}))
"""
        bootstrap = (
            "import sys; from app.limited_exec import exec_limited; "
            "parser,probe=sys.argv[1:3]; exec_limited('ocr',[parser,'-c',probe])"
        )
        completed = subprocess.run(
            [sys.executable, "-c", bootstrap, sandbox_python_executable(), probe],
            check=True, capture_output=True, text=True, timeout=5,
            env={"PATH": os.environ.get("PATH", os.defpath)},
        )
        self.assertEqual(json.loads(completed.stdout), {"denied": True})

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux seccomp is required")
    def test_seccomp_policy_covers_network_and_process_escape_syscalls(self):
        syscall_numbers = limited_exec._denied_syscall_numbers()
        self.assertTrue({
            "socket", "socketpair", "connect", "accept", "accept4", "bind", "listen",
            "sendto", "recvfrom", "sendmsg", "recvmsg", "recvmmsg", "sendmmsg",
            "shutdown", "getsockname", "getpeername", "setsockopt", "getsockopt",
            "io_uring_setup", "io_uring_enter", "io_uring_register",
            "kill", "tkill", "tgkill", "rt_sigqueueinfo", "rt_tgsigqueueinfo",
            "ptrace", "process_vm_readv", "process_vm_writev", "pidfd_open", "pidfd_getfd",
            "setns", "unshare", "setpgid", "setsid", "userfaultfd", "perf_event_open", "kcmp",
        } <= set(syscall_numbers))

    def test_session_and_process_group_syscall_numbers_match_supported_linux_abis(self):
        self.assertEqual((limited_exec._DENIED_SYSCALLS["x86_64"]["setpgid"],
                          limited_exec._DENIED_SYSCALLS["x86_64"]["setsid"]), (109, 112))
        self.assertEqual((limited_exec._DENIED_SYSCALLS["aarch64"]["setpgid"],
                          limited_exec._DENIED_SYSCALLS["aarch64"]["setsid"]), (154, 157))

    def test_process_signal_syscall_numbers_match_supported_linux_abis(self):
        names = ("kill", "tkill", "tgkill", "rt_sigqueueinfo", "rt_tgsigqueueinfo")
        self.assertEqual(tuple(limited_exec._DENIED_SYSCALLS["x86_64"][name] for name in names),
                         (62, 200, 234, 129, 297))
        self.assertEqual(tuple(limited_exec._DENIED_SYSCALLS["aarch64"][name] for name in names),
                         (129, 130, 131, 138, 240))

    def test_helper_fails_closed_when_landlock_is_unavailable(self):
        probe = (
            "import sys; from app import limited_exec; "
            "limited_exec._landlock_abi_version=lambda:0; "
            "raise SystemExit(limited_exec.main(['pdf',sys.executable,'-c',"
            "'print(\\\"parser ran without a filesystem sandbox\\\")']))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(completed.returncode, 126)
        self.assertEqual(completed.stdout, "")


if __name__ == "__main__":
    unittest.main()

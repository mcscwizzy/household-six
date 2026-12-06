"""Exercise the parser sandbox inside a disposable Compose application container."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile


PROBE = r"""
import errno,json,socket,sys
def readable(path):
    try:
        with open(path,'rb') as source:
            source.read(1)
        return True
    except OSError:
        return False
def writable(path):
    try:
        with open(path,'wb'):
            pass
        return True
    except OSError:
        return False
try:
    socket.socket(socket.AF_INET,socket.SOCK_STREAM).close()
    network_blocked=False
except OSError as error:
    network_blocked=error.errno==errno.EPERM
print(json.dumps({'input':readable(sys.argv[1]),'private':readable(sys.argv[2]),
                  'system':readable('/etc/hosts'),'write':writable(sys.argv[2]+'.new'),
                  'network':network_blocked}))
""".strip()


def sockets_available():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM):
            return True
    except OSError:
        return False


def main():
    require_network_baseline = sys.argv[1:] == ["--require-network-baseline"]
    if sys.argv[1:] not in ([], ["--require-network-baseline"]):
        raise SystemExit("usage: document_sandbox_smoke.py [--require-network-baseline]")
    baseline_network = sockets_available()
    if require_network_baseline and not baseline_network:
        raise SystemExit("Compose sandbox check requires the container baseline to permit socket creation")

    helper = Path(__file__).resolve().parents[1] / "app" / "limited_exec.py"
    with tempfile.TemporaryDirectory(prefix="household-six-parser-") as directory:
        root = Path(directory)
        input_path = root / "input.pdf"
        private_path = root / "other-file.txt"
        input_path.write_bytes(b"parser sandbox probe")
        private_path.write_text("must remain unreadable", encoding="utf-8")
        command = [
            sys.executable, str(helper), "pdf", "--read-path", str(input_path),
            sys.executable, "-c", PROBE, str(input_path), str(private_path),
        ]
        completed = subprocess.run(
            command, check=True, capture_output=True, text=True, timeout=8,
            env={"PATH": os.environ.get("PATH", os.defpath)},
        )
    result = json.loads(completed.stdout)
    if (result.get("input") is not True or result.get("private") is not False
            or result.get("system") is not True or result.get("write") is not False):
        raise AssertionError(f"parser sandbox did not enforce the expected boundary: {result}")
    if baseline_network and result.get("network") is not True:
        raise AssertionError(f"parser sandbox did not block network sockets: {result}")
    summary = {
        "input_read": result["input"], "private_read_denied": not result["private"],
        "system_read": result["system"], "write_denied": not result["write"],
        "network_denied": result["network"] if baseline_network else "unverified-host-blocks-sockets",
    }
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()

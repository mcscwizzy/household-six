"""Resource bounds for local OCR and PDF text extraction processes."""
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import unittest

from app import limited_exec


@unittest.skipUnless(os.name == "posix" and hasattr(resource, "RLIMIT_AS"),
                     "local process resource limits require POSIX")
class LimitedExecTest(unittest.TestCase):
    def test_exec_applies_pdf_and_ocr_resource_limits_before_replacing_itself(self):
        script = Path(limited_exec.__file__)
        probe = """import json,resource
names=('RLIMIT_CPU','RLIMIT_AS','RLIMIT_FSIZE','RLIMIT_NOFILE','RLIMIT_STACK','RLIMIT_CORE')
print(json.dumps({name:resource.getrlimit(getattr(resource,name)) for name in names}))
"""
        for mode, cpu in (("pdf", 6), ("ocr", 17)):
            with self.subTest(mode=mode):
                completed = subprocess.run(
                    [sys.executable, str(script), mode, sys.executable, "-c", probe],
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


if __name__ == "__main__":
    unittest.main()

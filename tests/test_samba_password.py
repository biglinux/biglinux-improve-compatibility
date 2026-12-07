"""The Samba password helper changes only the account pkexec names.

Guards: security refusal: the caller cannot choose another account, and a
password that Samba would cut or that is missing is refused."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER = (
    Path(__file__).resolve().parents[1]
    / "biglinux-improve-compatibility/usr/lib/biglinux-improve-compatibility/samba-password"
)


class SambaPasswordTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="samba-password-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        self.calls = self.root / "calls"
        # Stand-ins record their argv and stdin; pdbedit knows only "ana".
        for name, body in {
            "pdbedit": '[ "$2" = ana ]',
            "smbpasswd": 'cat >> "$CALLS"',
        }.items():
            stub = bin_dir / name
            stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "$CALLS"\n{body}\n')
            stub.chmod(0o755)
        self.uid = os.getuid()
        self.user = subprocess.run(
            ["id", "-nu"], capture_output=True, text=True, check=True
        ).stdout.strip()
        self.env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "CALLS": str(self.calls),
            "PKEXEC_UID": str(self.uid),
        }

    def run_helper(self, *args, stdin="", env=None):
        return subprocess.run(
            ["bash", str(HELPER), *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=env if env is not None else self.env,
            check=False,
            timeout=30,
        )

    def recorded(self):
        return self.calls.read_text() if self.calls.exists() else ""

    def test_needs_pkexec(self):
        env = dict(self.env)
        del env["PKEXEC_UID"]
        self.assertNotEqual(self.run_helper("status", env=env).returncode, 0)
        env["PKEXEC_UID"] = "0; id"
        self.assertNotEqual(self.run_helper("status", env=env).returncode, 0)

    def test_status_names_the_caller(self):
        result = self.run_helper("status", "ana")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "unset\n")
        self.assertIn(f"pdbedit -u {self.user}", self.recorded())

    def test_set_changes_only_the_caller(self):
        result = self.run_helper("set", "ana", stdin="segredo 1\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.recorded(),
            f"smbpasswd -s -a {self.user}\nsegredo 1\nsegredo 1\nsmbpasswd -e {self.user}\n",
        )

    def test_unusable_passwords_refused(self):
        for stdin in ("", "\n", "x" * 256 + "\n"):
            with self.subTest(length=len(stdin)):
                self.assertNotEqual(self.run_helper("set", stdin=stdin).returncode, 0)
        self.assertEqual(self.recorded(), "")

    def test_unknown_command_refused(self):
        self.assertNotEqual(self.run_helper("delete").returncode, 0)
        self.assertNotEqual(self.run_helper().returncode, 0)


if __name__ == "__main__":
    unittest.main()

"""The Samba password helper changes only the account pkexec names.

Guards: security refusal: the caller cannot choose another account, and a
password that Samba would cut or that is missing is refused."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1] / "biglinux-improve-compatibility"
HELPER = ROOT / "usr/lib/biglinux-improve-compatibility/samba-password"
POLICY = ROOT / "usr/share/polkit-1/actions/br.com.biglinux.samba-password.policy"


class SambaPasswordTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="samba-password-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        self.calls = self.root / "calls"
        # The test runs unprivileged, with stand-ins on its own PATH.
        source = HELPER.read_text()
        source = source.replace("export LC_ALL=C PATH=/usr/bin", "export LC_ALL=C")
        source = source.replace("((EUID == 0)) ||", "true ||")
        self.helper = self.root / "samba-password"
        self.helper.write_text(source)
        # Stand-ins record their argv and stdin; pdbedit lists $ACCOUNTS.
        for name, body in {
            "pdbedit": 'printf "%s" "$ACCOUNTS"',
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
            ["bash", str(self.helper), *args],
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
        hash_ = "X" * 32
        for listing, answer in (
            (f"ana:1001:{hash_}:ABCD:[U          ]:LCT-1:\n", "unset"),
            (f"{self.user}:{self.uid}:{hash_}:ABCD:[U          ]:LCT-1:\n", "set"),
            (f"{self.user}:{self.uid}:{hash_}:ABCD:[DU         ]:LCT-1:\n", "unset"),
            (f"{self.user}:{self.uid}:{hash_}:{hash_}:[NU         ]:LCT-1:\n", "unset"),
        ):
            with self.subTest(answer=answer, listing=listing[:12]):
                env = dict(self.env, ACCOUNTS=listing)
                result = self.run_helper("status", "ana", env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, f"{answer}\n")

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
        for args in (("delete",), ("--help",), ("-u",), ()):
            with self.subTest(args=args):
                self.assertNotEqual(self.run_helper(*args).returncode, 0)

    def test_policy_names_each_command(self):
        """Guards: security refusal: pkexec picks each action by the helper's
        path and first argument; setting a password always asks."""
        root = ElementTree.parse(POLICY).getroot()
        actions = {}
        for action in root.iter("action"):
            notes = {a.get("key"): a.text for a in action.iter("annotate")}
            defaults = {d.tag: d.text for d in action.find("defaults")}
            actions[action.get("id")] = (
                notes["org.freedesktop.policykit.exec.path"],
                notes["org.freedesktop.policykit.exec.argv1"],
                defaults["allow_active"],
                defaults["allow_any"],
            )
        path = "/usr/lib/biglinux-improve-compatibility/samba-password"
        self.assertEqual(
            actions,
            {
                "br.com.biglinux.samba-password.status": (path, "status", "yes", "no"),
                "br.com.biglinux.samba-password.set": (path, "set", "auth_admin", "auth_admin"),
            },
        )


if __name__ == "__main__":
    unittest.main()

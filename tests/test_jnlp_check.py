"""Offer Java 8 through stand-ins for zenity, Pamac and pkexec."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SOURCE = (
    Path(__file__).resolve().parents[1]
    / "biglinux-improve-compatibility/usr/bin/jnlp-check"
)
QUESTION = "zenity --question"
BUILD = "pamac-installer --build jre8"
ACTIVATE = "pkexec archlinux-java set java-8-jre/jre"


class JnlpCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="jnlp-check-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.calls = self.root / "calls"
        self.javaws = self.root / "usr/lib/jvm/java-8-jre/jre/bin/javaws"
        self.javaws.parent.mkdir(parents=True)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.script = self.root / "jnlp-check"
        self.script.write_text(
            SOURCE.read_text().replace("/usr/lib/jvm", f"{self.root}/usr/lib/jvm")
        )

    def add_program(self, path, code=0, then=""):
        path.write_text(
            f'#!/bin/bash\necho "{path.name} $*" >> "{self.calls}"\n{then}\nexit {code}\n'
        )
        path.chmod(0o755)

    def run_script(self, *, answer=0, installs=False):
        """The programs started when zenity answers `answer`, while Pamac's
        build `installs` Java or ends without it."""
        self.add_program(self.root / "javaws")
        install = f'cp "{self.root}/javaws" "{self.javaws}"' if installs else ""
        self.add_program(self.bin / "zenity", answer)
        self.add_program(self.bin / "pamac-installer", then=install)
        self.add_program(self.bin / "pkexec")
        subprocess.run(
            ["bash", str(self.script), "game.jnlp"],
            env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}"},
            check=False,
            capture_output=True,
            timeout=5,
        )
        return self.calls.read_text().splitlines()

    def assert_started(self, calls, *expected):
        self.assertEqual(len(calls), len(expected), calls)
        for call, start in zip(calls, expected):
            self.assertTrue(call.startswith(start), calls)

    def test_dismissed_question_installs_nothing(self):
        self.assert_started(self.run_script(answer=1), QUESTION)

    def test_password_waits_for_java(self):
        self.assert_started(self.run_script(), QUESTION, BUILD)

    def test_installed_java_opens_the_file(self):
        calls = self.run_script(installs=True)
        self.assert_started(calls, QUESTION, BUILD, ACTIVATE, "javaws game.jnlp")


if __name__ == "__main__":
    unittest.main()

"""When Samba moves from boot to the shared-folders path unit.

Guards: persisted data: a machine serving something no share file shows, or
whose configuration Samba cannot read, keeps Samba at boot; GNOME without
big-nautilus's sharing is left alone."""

from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "biglinux-improve-compatibility/usr/share/libalpm/scripts/biglinux-samba-on-demand"
)
PROBES = (
    "/var/lib/biglinux-improve-compatibility/samba-on-demand",
    "/usr/lib/systemd/system/smb.service",
    "/usr/bin/gnome-shell",
    "/usr/lib/nautilus/extensions-4/libnautilus-sharing.so",
    "/run/systemd/system",
)
STOCK = "[global]\n\tworkgroup = WORKGROUP\n[homes]\n[printers]\n[print$]\n"


class SambaOnDemandTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="samba-on-demand-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        source = SOURCE.read_text()
        # Redirect filesystem probes; production code remains unchanged.
        for path in PROBES:
            source = source.replace(path, f"{self.root}{path}")
        self.script = self.root / "script"
        self.script.write_text(source)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "calls"
        self.place("/usr/lib/systemd/system/smb.service")
        self.stub(
            "systemctl",
            'echo "systemctl $*" >> "$CALLS"\n'
            '[ "$1" != start ] || [ -z "$START_FAILS" ] || exit 1\n'
            '[ "$1" != is-enabled ] || [ -n "$SMB_ENABLED" ]',
        )
        self.stub("systemd-detect-virt", "exit 1")
        self.stub("testparm", 'printf "%s" "$CONFIG"; exit "${TESTPARM_STATUS:-0}"')
        self.stub("pdbedit", 'printf "%s" "$ACCOUNTS"')

    def place(self, path):
        target = Path(f"{self.root}{path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()

    def stub(self, name, body):
        stub = self.bin / name
        stub.write_text(f"#!/bin/sh\n{body}\n")
        stub.chmod(0o755)

    def run_script(self, *args, enabled=True, config=STOCK, testparm=0, accounts=""):
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "CALLS": str(self.calls),
            "SMB_ENABLED": "1" if enabled else "",
            "CONFIG": config,
            "TESTPARM_STATUS": str(testparm),
            "ACCOUNTS": accounts,
        }
        result = subprocess.run(
            ["bash", str(self.script), *args], env=env, capture_output=True, text=True,
            check=False, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        changes = [
            line
            for line in (self.calls.read_text() if self.calls.exists() else "").splitlines()
            if not line.startswith("systemctl is-enabled")
        ]
        return changes, Path(f"{self.root}{PROBES[0]}").exists()

    def test_stock_machine_moves(self):
        self.assertEqual(
            self.run_script(),
            (["systemctl enable biglinux-samba-shares.path",
              "systemctl disable smb.service nmb.service"], True),
        )

    def test_gnome_waits_for_sharing(self):
        self.place("/usr/bin/gnome-shell")
        self.assertEqual(self.run_script(), ([], False))
        self.place("/usr/lib/nautilus/extensions-4/libnautilus-sharing.so")
        changes, decided = self.run_script()
        self.assertIn("systemctl enable biglinux-samba-shares.path", changes)
        self.assertTrue(decided)

    def test_kept_at_boot(self):
        for name, kwargs, decided in (
            ("own section", {"config": STOCK + "[music]\n"}, True),
            ("Samba account", {"accounts": "ana:1000:Ana\n"}, True),
            ("unreadable configuration", {"testparm": 1}, False),
            ("off at boot", {"enabled": False}, True),
        ):
            with self.subTest(name):
                self.calls.unlink(missing_ok=True)
                Path(f"{self.root}{PROBES[0]}").unlink(missing_ok=True)
                self.assertEqual(self.run_script(**kwargs), ([], decided))

    def test_decided_once(self):
        self.run_script(enabled=False)
        self.calls.unlink()
        self.assertEqual(self.run_script(), ([], True))
        changes, _ = self.run_script("--samba-installed")
        self.assertIn("systemctl disable smb.service nmb.service", changes)

    def test_failed_start_decides_later(self):
        self.place("/run/systemd/system/.keep")
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "CALLS": str(self.calls),
            "SMB_ENABLED": "1",
            "CONFIG": STOCK,
            "ACCOUNTS": "",
            "START_FAILS": "1",
        }
        result = subprocess.run(
            ["bash", str(self.script)], env=env, capture_output=True, text=True,
            check=False, timeout=30,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("disable smb.service", self.calls.read_text())
        self.assertFalse(Path(f"{self.root}{PROBES[0]}").exists())

    def test_started_where_systemd_runs(self):
        self.place("/run/systemd/system/.keep")
        changes, _ = self.run_script()
        self.assertEqual(
            changes,
            ["systemctl enable biglinux-samba-shares.path",
             "systemctl start biglinux-samba-shares.path",
             "systemctl disable smb.service nmb.service"],
        )


if __name__ == "__main__":
    unittest.main()

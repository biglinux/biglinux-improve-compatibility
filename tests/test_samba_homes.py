"""A Samba password does not open a person's whole home folder.

Guards: security refusal: the stock [homes] becomes unavailable, once, and a
[homes] whose availability someone chose keeps it."""

from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "biglinux-improve-compatibility/usr/share/libalpm/scripts/biglinux-samba-homes"
)
STOCK = """[global]
   workgroup = WORKGROUP
[homes]
   comment = Home Directories
   browseable = no
   read only = yes
   valid users = %S

[printers]
   path = /var/spool/samba
"""


class SambaHomesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="samba-homes-")
        self.addCleanup(temp.cleanup)
        self.conf = Path(temp.name) / "smb.conf"
        source = SOURCE.read_text()
        self.assertIn("/etc/samba/smb.conf", source)
        self.script = Path(temp.name) / "script"
        self.script.write_text(source.replace("/etc/samba/smb.conf", str(self.conf)))

    def run_on(self, text):
        self.conf.write_text(text)
        subprocess.run(["bash", str(self.script)], check=True, timeout=30)
        return self.conf.read_text()

    def test_stock_homes_turned_off(self):
        once = self.run_on(STOCK)
        self.assertEqual(
            once, STOCK.replace("[homes]\n", "[homes]\n   available = no\n")
        )
        self.assertEqual(self.run_on(once), once)
        upper = self.run_on(STOCK.replace("[homes]", "[HOMES]"))
        self.assertIn("[HOMES]\n   available = no\n", upper)
        noted = self.run_on(STOCK.replace("[homes]", "[homes] ; personal"))
        self.assertIn("[homes] ; personal\n   available = no\n", noted)

    def test_chosen_availability_kept(self):
        for text in (
            STOCK.replace("   browseable = no\n", "   available = yes\n"),
            STOCK.replace("[homes]\n", "[Homes]\n\tAvailable=Yes\n"),
            "[global]\n   workgroup = WORKGROUP\n",
        ):
            with self.subTest(text=text[:40]):
                self.assertEqual(self.run_on(text), text)


if __name__ == "__main__":
    unittest.main()

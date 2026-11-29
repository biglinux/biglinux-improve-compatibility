"""Exercise the orphaned mkinitcpio preset cleanup in a scratch root."""

from pathlib import Path
import subprocess
import tempfile
import unittest


SOURCE = (
    Path(__file__).resolve().parents[1]
    / "biglinux-improve-compatibility/usr/share/libalpm/scripts"
    / "biglinux-improve-compatibility-mkinitcpio-orphans"
)


class MkinitcpioOrphanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mkinitcpio-orphans-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "etc/mkinitcpio.d").mkdir(parents=True)
        (self.root / "boot").mkdir()
        source = SOURCE.read_text()
        # Redirect the paths it reads and removes; production code remains unchanged.
        for path in ("/etc/mkinitcpio.d", "/usr/lib/modules", "/boot/"):
            source = source.replace(path, str(self.root) + path)
        self.script = self.root / "cleanup"
        self.script.write_text(source)

    def preset(self, name, kver, images=("default",)):
        lines = [f'ALL_kver="{kver}"', "PRESETS=('default')"]
        for kind in images:
            suffix = "" if kind == "default" else "-fallback"
            image = self.root / f"boot/initramfs-{name}{suffix}.img"
            image.write_text("image")
            lines.append(f'{kind}_image="{image}"')
        path = self.root / f"etc/mkinitcpio.d/{name}.preset"
        path.write_text("\n".join(lines) + "\n")
        return path

    def kernel(self, name):
        vmlinuz = self.root / f"boot/vmlinuz-{name}"
        vmlinuz.write_text("kernel")
        modules = self.root / f"usr/lib/modules/7.2.0-{name}"
        modules.mkdir(parents=True)
        (modules / "pkgbase").write_text(name + "\n")
        return vmlinuz

    def run_cleanup(self):
        result = subprocess.run(
            ["bash", str(self.script)], capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_orphan_preset_and_its_images_are_removed(self):
        orphan = self.preset(
            "linux-big", self.root / "boot/vmlinuz-linux-big", ("default", "fallback")
        )
        output = self.run_cleanup()
        self.assertFalse(orphan.exists())
        self.assertEqual(sorted(p.name for p in (self.root / "boot").iterdir()), [])
        self.assertIn("linux-big.preset", output)

    def test_presets_of_present_kernels_stay(self):
        vmlinuz = self.kernel("linux-big72")
        kept = self.preset("linux-big72", vmlinuz)
        # Its image is missing for now, but a kernel carries its name.
        named = self.preset("linux-big73", self.root / "boot/vmlinuz-linux-big73")
        self.kernel("linux-big73").unlink()
        # A version string or a variable is not a path to check.
        version = self.preset("custom", "6.12.10-1-MANJARO")
        variable = self.preset("other", "${KERNEL}")
        self.run_cleanup()
        for preset in (kept, named, version, variable):
            self.assertTrue(preset.exists(), preset.name)

    def test_only_images_under_boot_are_removed(self):
        outside = self.root / "outside.img"
        outside.write_text("keep")
        preset = self.root / "etc/mkinitcpio.d/gone.preset"
        preset.write_text(
            f'ALL_kver="{self.root}/boot/vmlinuz-gone"\n'
            f'default_image="{outside}"\n'
        )
        self.run_cleanup()
        self.assertFalse(preset.exists())
        self.assertTrue(outside.exists())

    def test_no_presets_and_no_kernels(self):
        self.assertEqual(self.run_cleanup(), "")


if __name__ == "__main__":
    unittest.main()

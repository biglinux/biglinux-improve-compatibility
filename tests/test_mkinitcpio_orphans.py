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
        # The paths the script reads and removes, rewritten into the scratch root.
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

    def test_orphan_goes_next_to_a_kernel_that_stays(self):
        # linux-big turned meta package: its preset stays behind next to
        # linux-big72, whose name it is a prefix of.
        kept = self.preset("linux-big72", self.kernel("linux-big72"))
        orphan = self.preset(
            "linux-big", self.root / "boot/vmlinuz-linux-big", ("default", "fallback")
        )
        output = self.run_cleanup()
        self.assertFalse(orphan.exists())
        self.assertTrue(kept.exists())
        self.assertEqual(
            sorted(p.name for p in (self.root / "boot").glob("initramfs-*")),
            ["initramfs-linux-big72.img"],
        )
        self.assertIn("linux-big.preset", output)

    def test_value_forms(self):
        self.kernel("linux-big72")
        gone = f"{self.root}/boot/vmlinuz-gone"
        for text, removed in (
            (f"ALL_kver={gone}\n", True),
            (f"ALL_kver='{gone}'\n", True),
            (f'  ALL_kver="{gone}"  # left over\n', True),
            (f'#ALL_kver="{gone}"\n', False),
            (f'ALL_kver="{gone};"\n', False),
            (f'ALL_kver="{gone}-`uname -r`"\n', False),
            # mkinitcpio sources the preset: the last assignment counts.
            (f'ALL_kver="{gone}"\nALL_kver="${{KERNEL_IMAGE}}"\n', False),
            (f'ALL_kver="/x"\nALL_kver="{gone}"\n', True),
            # A preset's own kernel comes before ALL_kver.
            (f'ALL_kver="{gone}"\ndefault_kver="{self.root}/boot/vmlinuz-linux-big72"\n', False),
            (f'ALL_kver="{gone}"\ndefault_kver="${{K}}"\n', False),
            (f'ALL_kver="{gone}"\ndefault_kver="{gone}-2"\n', True),
        ):
            preset = self.root / "etc/mkinitcpio.d/gone.preset"
            preset.write_text(text)
            self.run_cleanup()
            self.assertEqual(not preset.exists(), removed, text)

    def test_boot_not_mounted_removes_nothing(self):
        preset = self.preset("linux-big", self.root / "boot/vmlinuz-linux-big", ())
        self.run_cleanup()
        self.assertTrue(preset.exists())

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
        self.kernel("linux-big72")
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

    def test_empty_globs_run_cleanly(self):
        self.assertEqual(self.run_cleanup(), "")


class TriggerTests(unittest.TestCase):
    def test_runs_whenever_mkinitcpio_builds_images(self):
        installed = Path("/usr/share/libalpm/hooks/90-mkinitcpio-install.hook")
        if not installed.exists():
            self.skipTest("mkinitcpio is not installed here")
        ours = SOURCE.parents[1] / "hooks/80-biglinux-improve-compatibility-mkinitcpio-orphans.hook"

        def targets(path):
            return {
                line.split("=", 1)[1].strip()
                for line in path.read_text().splitlines()
                if line.startswith("Target") and "/" in line
            }

        self.assertLessEqual(targets(installed), targets(ours))


if __name__ == "__main__":
    unittest.main()

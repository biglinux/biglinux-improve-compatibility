"""Exercise the orphaned mkinitcpio preset cleanup in a scratch root."""

from pathlib import Path
import os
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
        self.root = Path(self.temp.name).resolve()
        (self.root / "etc/mkinitcpio.d").mkdir(parents=True)
        (self.root / "boot").mkdir()
        source = SOURCE.read_text()
        # The paths the script reads and removes, rewritten into the scratch root.
        for path in ("/etc/mkinitcpio.d", "/usr/lib/modules", "/boot/"):
            source = source.replace(path, str(self.root) + path)
        self.script = self.root / "cleanup"
        self.script.write_text(source)

    def preset(self, name, kver, images=("default",)):
        presets = " ".join(f"'{kind}'" for kind in images or ("default",))
        lines = [f'ALL_kver="{kver}"', f"PRESETS=({presets})"]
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

    def run_cleanup(self, env=None):
        result = subprocess.run(
            ["bash", str(self.script)],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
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
        kept = self.kernel("linux-big72")
        gone = f"{self.root}/boot/vmlinuz-gone"
        for text, removed in (
            (f"ALL_kver={gone}\n", True),
            (f"ALL_kver='{gone}'\n", True),
            (f'  ALL_kver="{gone}"  # left over\n', True),
            (f'#ALL_kver="{gone}"\n', False),
            # Bash keeps a "#" that no blank precedes: not the path checked here.
            (f"ALL_kver={gone}#rescue\n", False),
            (f'ALL_kver="{gone};"\n', False),
            (f'ALL_kver="{gone}-`uname -r`"\n', False),
            # mkinitcpio sources the preset: the last assignment counts.
            (f'ALL_kver="{gone}"\nALL_kver="${{KERNEL_IMAGE}}"\n', False),
            (f'ALL_kver="/x"\nALL_kver="{gone}"\n', True),
            # A preset's own kernel comes before ALL_kver.
            (
                f'ALL_kver="{gone}"\ndefault_kver="{self.root}/boot/vmlinuz-linux-big72"\n',
                False,
            ),
            (f'ALL_kver="{gone}"\ndefault_kver="${{K}}"\n', False),
            (f'ALL_kver="{gone}"\ndefault_kver="{gone}-2"\n', True),
            (f'ALL_kver="{gone}"\ndefault_kver="6.12.10-1-MANJARO"\n', False),
            # Its own kernel's directory holds none: not mounted.
            (f'ALL_kver="{gone}"\ndefault_kver="{self.root}/efi/vmlinuz-x"\n', False),
            # Quoted, a blank and "#" are part of the path.
            (f'ALL_kver="{gone} #2"\n', False),
            (f'ALL_kver="{gone}"\nexport ALL_kver="{kept}"\n', False),
            (
                f'PRESETS=(\'rescue2\')\nALL_kver="{gone}"\nrescue2_kver="{kept}"\n',
                False,
            ),
            # Options may name another kernel; the template's skipped hooks do not.
            (f'ALL_kver="{gone}"\ndefault_options=("-k" "{kept}")\n', False),
            (f'ALL_kver="{gone}"\ndefault_options="--kernel={kept}"\n', False),
            (f'ALL_kver="{gone}"\ndefault_options="-S autodetect"\n', True),
        ):
            preset = self.root / "etc/mkinitcpio.d/gone.preset"
            preset.write_text("PRESETS=('default')\n" + text)
            self.run_cleanup()
            self.assertEqual(not preset.exists(), removed, text)

    def test_boot_not_mounted_removes_nothing(self):
        preset = self.preset("linux-big", self.root / "boot/vmlinuz-linux-big", ())
        self.run_cleanup()
        self.assertTrue(preset.exists())
        # A link into an unmounted /efi is no kernel either.
        (self.root / "boot/vmlinuz-efi").symlink_to("../efi/vmlinuz-efi")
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

    def test_kernel_copy_between_upgrade_hooks_stays(self):
        # A kernel upgrade removes /boot/vmlinuz-<kernelbase> until
        # mkinitcpio's install hook copies it back.
        self.kernel("linux-big72")
        modules = self.root / "usr/lib/modules/6.12.60-1-MANJARO"
        modules.mkdir(parents=True)
        (modules / "pkgbase").write_text("linux612\n")
        (modules / "kernelbase").write_text("6.12-x86_64\n")
        custom = self.preset("custom", self.root / "boot/vmlinuz-6.12-x86_64")
        dotted = self.preset("dotted", f"{self.root}/boot/./vmlinuz-6.12-x86_64")
        self.run_cleanup()
        self.assertTrue(custom.exists())
        self.assertTrue(dotted.exists())

    def link_boot(self, target="efi"):
        (self.root / "boot").rmdir()
        (self.root / target).mkdir()
        (self.root / "boot").symlink_to(target)

    def test_kernel_copy_stays_with_boot_a_link(self):
        self.link_boot()
        self.test_kernel_copy_between_upgrade_hooks_stays()

    def test_orphan_goes_with_boot_a_link(self):
        self.link_boot()
        self.test_orphan_goes_next_to_a_kernel_that_stays()

    def test_orphan_goes_with_boot_a_spaced_link(self):
        self.link_boot("boot partition")
        self.test_orphan_goes_next_to_a_kernel_that_stays()

    def test_file_a_kept_preset_uses_stays(self):
        kernel = self.kernel("linux-big72")
        written = self.root / "boot/written"
        orphan = self.root / "etc/mkinitcpio.d/gone.preset"
        for line, stays in (
            (f'default_uki="{written}"', True),
            (f'default_efi_image="{written}"', True),
            (f'ALL_kerneldest="{written}"', True),
            (f'default_kerneldest="{written}"', True),
            (f'ALL_kver="{written}"', True),
            (f'default_options="-U {written}"', True),
            (f'default_options="--uki={written}"', True),
            (f"default_options=('-S' 'autodetect' '-g' '{written}')", True),
            (f'default_options="-g{written}"', True),
            (f'default_options="-g {str(written)[1:]}"', True),
            (f'default_options="--cmdline {written}"', True),
            (f'default_options="--config={written}"', True),
            (f'ALL_config="{written}"', True),
            (f'default_cmdline="{written}"', True),
            (f"default_splash=('{written}')", True),
            (f'default_options="-g{str(written)[1:]}"', True),
            (f'default_options="--include {written}:/etc/copied"', True),
            (f'default_options="-I /etc/a,{written}:/etc/b:644"', True),
            # A reader the preset stops or misleads: nothing is judged.
            (f'default_uki="{written}"\nbuiltin() {{ :; }}', True),
            (f'default_uki="{written}"\nreadonly words', True),
            (f'default_uki="{written}"\nexit 0', True),
            # Words naming another file.
            ('default_options="-S autodetect"', False),
            ("default_options=('--splash' '/usr/share/splash.bmp')", False),
        ):
            kept = self.preset("linux-big72", kernel)
            with kept.open("a") as text:
                text.write(line + "\n")
            written.write_text("file")
            orphan.write_text(
                "PRESETS=('default')\n"
                f'ALL_kver="{self.root}/boot/vmlinuz-gone"\n'
                f'default_image="{written}"\n'
            )
            self.run_cleanup()
            self.assertFalse(orphan.exists(), line)
            self.assertEqual(written.exists(), stays, line)

    def test_file_a_kept_preset_reaches_stays(self):
        kernel = self.kernel("linux-big72")
        boot = self.root / "boot"
        written = boot / "written"
        orphan = self.root / "etc/mkinitcpio.d/gone.preset"
        (self.root / "out").mkdir()
        (boot / "sub").symlink_to("../out")
        for other, make in (
            (boot / "my link", lambda other: other.symlink_to("written")),
            # The same file by another path, as through a bind mount.
            (boot / "hard", lambda other: os.link(written, other)),
            # mkinitcpio reads ".." by spelling: this is /boot/written.
            (boot / "sub/../written", lambda other: None),
        ):
            written.write_text("file")
            make(other)
            kept = self.preset("linux-big72", kernel)
            with kept.open("a") as text:
                text.write(f'default_uki="{other}"\n')
            orphan.write_text(
                "PRESETS=('default')\n"
                f'ALL_kver="{self.root}/boot/vmlinuz-gone"\n'
                f'default_image="{written}"\n'
            )
            self.run_cleanup()
            self.assertFalse(orphan.exists(), other)
            self.assertTrue(written.exists(), other)
            if other.is_symlink() or other.name == "hard":
                other.unlink()

    def test_file_in_kept_directory_stays(self):
        kernel = self.kernel("linux-big72")
        boot = self.root / "boot"
        written = boot / "payload/old.img"
        orphan = self.root / "etc/mkinitcpio.d/gone.preset"
        written.parent.mkdir()
        (self.root / "view").symlink_to("boot/payload")
        # mkinitcpio includes a directory with all it holds.
        for directory, stays in (
            (boot / "payload", True),
            (f"{self.root}/elsewhere/payload/", True),
            (boot, True),
            (self.root / "view", True),
            (self.root / "elsewhere/payload", True),
            (boot / "payloads", False),
        ):
            kept = self.preset("linux-big72", kernel)
            with kept.open("a") as text:
                text.write(f'default_options="--include {directory}"\n')
            written.write_text("file")
            orphan.write_text(
                "PRESETS=('default')\n"
                f'ALL_kver="{self.root}/boot/vmlinuz-gone"\n'
                f'default_image="{written}"\n'
            )
            self.run_cleanup()
            self.assertFalse(orphan.exists(), directory)
            self.assertEqual(written.exists(), stays, directory)

    def test_kernel_link_to_unmounted_disk_stays(self):
        self.kernel("linux-big72")
        (self.root / "boot/vmlinuz-custom").symlink_to("../efi/vmlinuz-custom")
        custom = self.preset("custom", self.root / "boot/vmlinuz-custom")
        self.run_cleanup()
        self.assertTrue(custom.exists())
        self.assertTrue((self.root / "boot/initramfs-custom.img").exists())

    def test_binary_bytes_keep_a_preset_unread(self):
        self.kernel("linux-big72")
        for text in (
            b'ALL_kver="/boot/vmlinuz-${KVER}" # vers\xe3o\n',
            b'ALL_kver="/boot/vmlinuz-${KVER}"\n# \x00\n',
        ):
            custom = self.preset("custom", self.root / "boot/vmlinuz-custom")
            custom.write_bytes(custom.read_bytes() + text)
            self.run_cleanup(env={**os.environ, "LC_ALL": "C.UTF-8"})
            self.assertTrue(custom.exists(), text)
            self.assertTrue((self.root / "boot/initramfs-custom.img").exists(), text)

    def test_image_another_preset_names_stays(self):
        kept = self.preset("linux-big72", self.kernel("linux-big72"))
        shared = self.root / "boot/initramfs-linux-big72.img"
        orphan = self.root / "etc/mkinitcpio.d/gone.preset"
        orphan.write_text(
            "PRESETS=('default')\n"
            f'ALL_kver="{self.root}/boot/vmlinuz-gone"\n'
            f'default_image="{self.root}/boot/./{shared.name}"\n'
        )
        self.run_cleanup()
        self.assertFalse(orphan.exists())
        self.assertTrue(kept.exists())
        self.assertTrue(shared.exists())

    def test_image_a_kept_link_points_to_stays(self):
        kept = self.preset("linux-big72", self.kernel("linux-big72"))
        link = self.root / "boot/initramfs-linux-big72.img"
        link.unlink()
        real = self.root / "boot/real.img"
        real.write_text("image")
        link.symlink_to("real.img")
        orphan = self.root / "etc/mkinitcpio.d/gone.preset"
        orphan.write_text(
            "PRESETS=('default')\n"
            f'ALL_kver="{self.root}/boot/vmlinuz-gone"\n'
            f'default_image="{real}"\n'
        )
        self.run_cleanup()
        self.assertFalse(orphan.exists())
        self.assertTrue(kept.exists())
        self.assertTrue(real.exists())

    def test_images_stay_beside_a_preset_not_read(self):
        self.kernel("linux-big72")
        computed = self.root / "etc/mkinitcpio.d/computed.preset"
        computed.write_text("PRESETS=('default')\ndefault_image=\"${dir}/x.img\"\n")
        orphan = self.preset("linux-big", self.root / "boot/vmlinuz-linux-big")
        image = self.root / "boot/initramfs-linux-big.img"
        self.run_cleanup()
        self.assertFalse(orphan.exists())
        self.assertTrue(computed.exists())
        self.assertTrue(image.exists())

    def test_links_never_lead_out_of_boot(self):
        self.kernel("linux-big72")
        out = self.root / "out"
        out.mkdir()
        (out / "x.img").write_text("keep")
        (out / "target.img").write_text("keep")
        (self.root / "boot/sub").symlink_to("../out")
        link = self.root / "boot/link.img"
        link.symlink_to("../out/target.img")
        preset = self.root / "etc/mkinitcpio.d/gone.preset"
        preset.write_text(
            "PRESETS=('default' 'fallback')\n"
            f'ALL_kver="{self.root}/boot/vmlinuz-gone"\n'
            f'default_image="{self.root}/boot/sub/x.img"\n'
            f'fallback_image="{link}"\n'
        )
        self.run_cleanup()
        self.assertFalse(preset.exists())
        self.assertFalse(link.is_symlink())
        self.assertTrue((out / "x.img").exists())
        self.assertTrue((out / "target.img").exists())

    def test_preset_cannot_forge_what_is_read(self):
        kept = self.kernel("linux-big72")
        grub = self.root / "boot/grub.cfg"
        grub.write_text("keep")
        gone = f"{self.root}/boot/vmlinuz-gone"
        for text in (
            # A value spanning lines, shaped like a second entry.
            f'default_image="{self.root}/boot/initramfs-o.img\nimage\t{grub}"\n',
            # Its own kernel exists; a printf function must not hide it.
            f'default_kver="{kept}"\nprintf() {{ echo "kver\t{gone}"; }}\n',
        ):
            preset = self.root / "etc/mkinitcpio.d/forged.preset"
            preset.write_text(f"PRESETS=('default')\nALL_kver=\"{gone}\"\n" + text)
            self.run_cleanup()
            self.assertTrue(preset.exists(), text)
            self.assertTrue(grub.exists())

    def test_only_images_under_boot_are_removed(self):
        self.kernel("linux-big72")
        outside = self.root / "outside.img"
        outside.write_text("keep")
        preset = self.root / "etc/mkinitcpio.d/gone.preset"
        preset.write_text(
            "PRESETS=('default' 'fallback')\n"
            f'ALL_kver="{self.root}/boot/vmlinuz-gone"\n'
            f'default_image="{outside}"\n'
            f'fallback_image="{self.root}/boot/../outside.img"\n'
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
        ours = (
            SOURCE.parents[1]
            / "hooks/80-biglinux-improve-compatibility-mkinitcpio-orphans.hook"
        )

        def targets(path):
            return {
                line.split("=", 1)[1].strip()
                for line in path.read_text().splitlines()
                if line.startswith("Target") and "/" in line
            }

        self.assertLessEqual(targets(installed), targets(ours))


if __name__ == "__main__":
    unittest.main()

"""Run single steps of the Pro layer on a disposable tree. No root, chroot or network."""
import configparser
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


PROJECT = Path(__file__).resolve().parents[2]
LAYER = PROJECT / "scripts/apply-tb330xu-pro-layer.sh"


class ProLayerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for zone in ("Asia/Bangkok", "Europe/Paris"):
            path = self.root / "usr/share/zoneinfo" / zone
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("TZif2")
        (self.root / "etc/gdm3").mkdir(parents=True)

    def step(self, name, expected=0, **env):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("TB_")}
        result = subprocess.run(["bash", "-c", f'source "$1"; R=$2; {name}', "test", LAYER, self.root],
                                env={**clean, **env}, text=True, capture_output=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result.stderr

    def fake(self, name, body):
        path = self.root / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)
        return {"PATH": f"{path.parent}:{os.environ['PATH']}"}

    def test_cleanup_finishes_and_reports_what_it_could_not_undo(self):
        for busy, expected in (("", 0), ("/r/dev", 1)):
            with self.subTest(busy=busy):
                log = self.root / "umounts"
                log.unlink(missing_ok=True)
                self.fake("sleep", "")
                env = self.fake("umount", f'echo "$*" >> {log}; [[ "${{!#}}" != "{busy}" ]]')
                (self.root / "usr/sbin").mkdir(exist_ok=True)
                policy = self.root / "usr/sbin/policy-rc.d"
                policy.touch()
                # The saved resolv.conf is gone, so mv fails; everything after it must still happen.
                out = self.step("trap cleanup EXIT; MOUNTED=(/r/proc /r/dev /r/run) RESOLV_SAVED=1 MADE_POLICY=1", 1, **env)
                calls = log.read_text().splitlines()
                self.assertEqual(list(dict.fromkeys(calls)), ["-- /r/run", "-- /r/dev", "-- /r/proc"])
                self.assertFalse(policy.exists())
                self.assertIn("resolv.conf", out)
                self.assertEqual("still mounted: /r/dev" in out, bool(busy), out)
                (self.root / "etc/resolv.conf.tb330xu-orig").touch()
                self.step("trap cleanup EXIT; MOUNTED=(/r/proc /r/dev /r/run) RESOLV_SAVED=1", expected, **env)
        self.step("trap cleanup EXIT; exit 7", 7, **env)

    def test_retry_cleans_existing_and_new_mounts_in_reverse_order(self):
        log = self.root / "mounts"
        self.fake("mountpoint", '[[ ${!#} == "$R/dev" ]]')
        self.fake("mount", f'echo "mount ${{!#}}" >> "{log}"')
        env = self.fake("umount", f'echo "umount ${{!#}}" >> "{log}"')
        self.step('export R; trap cleanup EXIT; mount_into --bind /dev "$R/dev"; '
                  'mount_into --bind /dev/pts "$R/dev/pts"; exit 7', 7, **env)
        self.assertEqual(log.read_text().splitlines(), [
            f"mount {self.root}/dev/pts", f"umount {self.root}/dev/pts", f"umount {self.root}/dev"])

    def test_overlay_that_cannot_be_listed_stops_the_build(self):
        env = self.fake("find", '/usr/bin/find "$@" | head -z -n 3; exit 1')
        self.assertIn("cannot list", self.step("install_file() { :; }; write_config() { :; }; install_overlay", 1, **env))
        self.step("install_file() { :; }; write_config() { :; }; install_overlay")

    def test_no_loop_hides_a_failed_command(self):
        # The status of <(command) is lost unless the script waits for it.
        for name in ("scripts/apply-tb330xu-pro-layer.sh", "scripts/test-rootfs-qemu.sh", "patches/apply-upstream-fixes.sh",
                     "overlay-pro/usr/local/sbin/tb330xu-sd-ssd"):
            lines = (PROJECT / name).read_text().splitlines()
            for number, line in enumerate(lines):
                if "< <(" in line:
                    self.assertTrue(lines[number + 1].strip().startswith('wait "$!" || die'), f"{name}:{number + 1}")

    def greeter(self):
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(self.root / "etc/gdm3/greeter.dconf-defaults")
        return parser

    def test_greeter_has_no_animations(self):
        # Without VTs logind switches to the new session while the greeter is still fading out. The paused fade never
        # ends, so GDM never gets the request to start the session.
        self.step("write_greeter")
        self.assertEqual(self.greeter()["org/gnome/desktop/interface"]["enable-animations"], "false")

    def test_desktop_keeps_animations(self):
        desktop = configparser.ConfigParser(interpolation=None)
        desktop.read(PROJECT / "overlay-pro/etc/dconf/db/local.d/01-tb330xu-desktop")
        self.assertEqual(desktop["org/gnome/desktop/interface"]["enable-animations"], "true")

    def test_greeter_is_idempotent_and_keeps_other_settings(self):
        path = self.root / "etc/gdm3/greeter.dconf-defaults"
        path.write_text("[org/gnome/login-screen]\nlogo='x'\n")
        self.step("write_greeter")
        once = path.read_text()
        self.step("write_greeter")
        self.assertEqual(path.read_text(), once)
        self.assertEqual(self.greeter()["org/gnome/login-screen"]["logo"], "'x'")

    def zone(self):
        return os.readlink(self.root / "etc/localtime"), (self.root / "etc/timezone").read_text()

    def test_timezone_files_agree(self):
        (self.root / "etc/localtime").symlink_to("/usr/share/zoneinfo/UTC")
        (self.root / "etc/timezone").write_text("UTC\n")
        self.step("set_timezone")
        self.assertEqual(self.zone(), ("/usr/share/zoneinfo/Asia/Bangkok", "Asia/Bangkok\n"))
        self.step("set_timezone", TB_TZ="Europe/Paris")
        self.assertEqual(self.zone(), ("/usr/share/zoneinfo/Europe/Paris", "Europe/Paris\n"))

    def test_unknown_timezone_changes_nothing(self):
        self.step("set_timezone")
        before = self.zone()
        for bad in ("Asia/Nowhere", "../../etc/passwd", "Asia"):
            with self.subTest(zone=bad):
                self.assertIn("time zone", self.step("set_timezone", expected=1, TB_TZ=bad))
                self.assertEqual(self.zone(), before)

    def test_only_one_service_decides_that_the_network_is_up(self):
        # networkd only runs the USB link and would wait for a cable. NetworkManager has the Wi-Fi.
        units = self.root / "usr/lib/systemd/system"
        wants = self.root / "etc/systemd/system/network-online.target.wants"
        units.mkdir(parents=True)
        wants.mkdir(parents=True)
        for name in ("systemd-networkd-wait-online.service", "NetworkManager-wait-online.service"):
            (units / name).write_text("[Service]\nExecStart=/bin/true\n[Install]\nWantedBy=network-online.target\n")
            (wants / name).symlink_to(f"/usr/lib/systemd/system/{name}")
        self.step("prune_units")
        self.assertEqual([path.name for path in wants.iterdir()], ["NetworkManager-wait-online.service"])

    OSK = "usr/share/gnome-shell/extensions/gjsosk@vishram1123.com"

    def dconf(self):
        merged = configparser.ConfigParser(interpolation=None)
        merged.read(sorted((PROJECT / "overlay-pro/etc/dconf/db/local.d").iterdir()))
        return merged

    def test_osk_is_unpacked_patched_and_readable(self):
        self.step("umask 077; unpack_gjs_osk; unpack_gjs_osk")
        osk = self.root / self.OSK
        self.assertIn("46", json.loads((osk / "metadata.json").read_text())["shell-version"])
        script = (osk / "extension.js").read_text()
        # GNOME 46 has no ClutterActor.context: without the patch the keyboard is never built.
        self.assertNotIn("global.stage.context.get_backend()", script)
        # A value written here outlives a crash and would take the keyboard away from the lock screen.
        self.assertNotIn("set_boolean('screen-keyboard-enabled'", script)
        for name in ("us", "th"):
            self.assertIn("AE01", json.loads((osk / f"keycodes/{name}.json").read_text()))
        self.assertTrue((osk / "LICENSE").is_file())
        self.assertEqual([p.name for p in osk.rglob("*") if p.suffix in (".orig", ".rej")], [])
        for path in [osk, *osk.rglob("*")]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o755 if path.is_dir() else 0o644, path)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the offline OSK lifecycle tests")
    def test_osk_lifecycle(self):
        self.step("unpack_gjs_osk")
        result = subprocess.run(["node", Path(__file__).with_name("test-osk.cjs"), self.root / self.OSK / "extension.js"],
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_osk_with_another_checksum_is_refused(self):
        copy = self.root / "project"
        (copy / "scripts").mkdir(parents=True)
        (copy / "vendor/gjs-osk").mkdir(parents=True)
        for path in (PROJECT / "vendor/gjs-osk").iterdir():
            (copy / "vendor/gjs-osk" / path.name).write_bytes(path.read_bytes())
        archive = copy / "vendor/gjs-osk/gjsosk-bc1bddf.zip"
        archive.write_bytes(archive.read_bytes() + b"x")
        self.assertIn("checksum", self.step(f"PORT_DIR={copy}; unpack_gjs_osk", expected=1))
        self.assertFalse((self.root / self.OSK).exists())

    def test_osk_defaults_fit_the_extension(self):
        self.step("unpack_gjs_osk")
        osk = self.root / self.OSK
        conf = self.dconf()
        self.assertEqual(conf["org/gnome/shell"]["enabled-extensions"], "['gjsosk@vishram1123.com']")
        # The stock keyboard is the fallback, so its switch stays on.
        self.assertEqual(conf["org/gnome/desktop/a11y/applications"]["screen-keyboard-enabled"], "true")
        section = conf["org/gnome/shell/extensions/gjsosk"]
        schema = ET.parse(osk / "schemas/org.gnome.shell.extensions.gjsosk.gschema.xml").getroot().find("schema")
        types = {key.get("name"): key.get("type") for key in schema.findall("key")}
        valid = {"i": str.isdigit, "b": ("true", "false").__contains__}
        for key, value in section.items():
            with self.subTest(key=key):
                self.assertTrue(valid[types[key]](value), value)
        self.assertGreaterEqual(int(section["landscape-width-percent"]), 95)
        self.assertLessEqual(int(section["landscape-height-percent"]), 32)
        self.assertEqual(section["enable-drag"], "false")       # docked, so windows are not covered
        layouts = json.loads((osk / "physicalLayouts.json").read_text())
        *rows, _ = list(layouts.values())[int(section["layout-landscape"])]
        keys = {key["key"] for row in rows for key in row}
        self.assertLessEqual({"ESC", "TAB", "LCTL", "LALT", "UP", "DOWN", "LEFT", "RGHT", "LANG"}
                             | {f"AE{n:02}" for n in range(1, 11)}, keys)
        self.assertEqual({sum(key.get("width", 1) for key in row) for row in rows}, {16})

    def test_input_sources_are_us_and_thai(self):
        self.assertEqual(self.dconf()["org/gnome/desktop/input-sources"]["sources"], "[('xkb', 'us'), ('xkb', 'th')]")


if __name__ == "__main__":
    unittest.main()

"""Run test-hw-extras.py PATCHED_XU_TREE PATCHED_FU_TREE [-v]: sensor and camera bring-up against a fake /sys, without hardware."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class HwExtrasTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for path in ("bin", "dev", "sys/module", "etc/default", "var/lib/tb330fu", "usr/lib/tb330fu/modules",
                     "usr/libexec", "mnt/android/vendor_dlkm_a/lib/modules"):
            (self.root / path).mkdir(parents=True)
        text = SCRIPT.read_text()
        self.vendor = text[text.index("for m in mtk-dvfsrc-helper"):].split("; do")[0].split()[3:]
        self.vendor += text[text.index("for m in gz_trusty_mod"):].split("; do")[0].replace("\\\n", " ").split()[3:]
        for name in self.vendor:
            (self.root / f"mnt/android/vendor_dlkm_a/lib/modules/{name}.ko").write_text("ko")
        for name in ("tb330xu_backlight", "tb330xu_ged_ge", "tb330fu_iio", "v4l2loopback-tb330fu"):
            (self.root / f"usr/lib/tb330fu/modules/{name}.ko").write_text("ko")
        self.marker = self.root / "var/lib/tb330fu/hw-extras-started"
        # soc:mtk_leds does not exist under simpledrm, so the backlight bridge can never load there.
        self.tool("insmod", f"""
n=$(basename "$1" .ko)
[ -e {self.marker} ] && m=marked || m=unmarked
echo "$n $m" >> {self.root}/loads
case " tb330xu_backlight $BROKEN " in *" $n "*) echo "insmod: ERROR: No such device" >&2; exit 1 ;; esac""")
        self.tool("python3", 'case "$2" in --slot) echo _a ;; esac')
        # devd makes the camera nodes some time after the module is loaded.
        self.tool("sleep", f'''
echo x >> {self.root}/slept
[ "$(wc -l < {self.root}/slept)" -ne "${{NODE_AT:-0}}" ] || ln -sf /dev/null "$NODE"''')
        self.tool("systemd-run", f'echo "$*" >> {self.root}/timer; exit "${{TIMER_RC:-0}}"')
        self.tool("sync", "")
        guard = (FU / "rootfs/overlay/usr/libexec/tb330fu-guard").read_text().replace("/var/lib", f"{self.root}/var/lib")
        (self.root / "usr/libexec/tb330fu-guard").write_text(guard)
        (self.root / "usr/libexec/tb330fu-guard").chmod(0o755)

    def tool(self, name, body):
        path = self.root / "bin" / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def run_script(self, mode="simpledrm", **env):
        (self.root / "etc/default/tb330xu").write_text(f"TB_DRM_MODE={mode}\n")
        text = SCRIPT.read_text()
        for path in ("/dev/", "/sys/module", "/etc/default", "/var/lib/tb330fu", "/usr/lib/tb330fu", "/mnt/android",
                     "/usr/bin/v4l2-ctl", "/usr/libexec/tb330fu-guard"):
            text = text.replace(path, str(self.root) + path)
        script = self.root / "hw-extras.sh"
        script.write_text(text)
        return subprocess.run(["bash", script], env={**os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}", **env},
                              text=True, capture_output=True, timeout=30)

    def loads(self):
        path = self.root / "loads"
        lines = path.read_text().splitlines() if path.exists() else []
        path.unlink(missing_ok=True)
        return [line.split()[0] for line in lines], {line.split()[1] for line in lines}

    def test_everything_after_the_backlight_is_loaded(self):
        for mode in ("simpledrm", "mdrm"):
            with self.subTest(mode=mode):
                self.marker.unlink(missing_ok=True)
                result = self.run_script(mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                names, _ = self.loads()
                self.assertNotIn("tb330xu_backlight", names)
                self.assertEqual(sorted(names),
                                 sorted(self.vendor + ["tb330xu_ged_ge", "tb330fu_iio", "v4l2loopback-tb330fu"]))

    def test_marker_covers_every_load_and_expires(self):
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(self.loads()[1], {"marked"})
        self.assertTrue(self.marker.exists())
        timer = (self.root / "timer").read_text()
        self.assertIn("--on-active=120", timer)
        self.assertIn("clear hw-extras", timer)

    def test_two_crashes_in_a_row_skip_one_boot(self):
        self.marker.write_text("2 an-earlier-boot\n")
        result = self.run_script()
        self.assertEqual(result.returncode, 0)
        self.assertIn("skip", result.stdout)
        self.assertEqual(self.loads()[0], [])
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.run_script().returncode, 0)
        self.assertTrue(self.loads()[0])

    def test_ordinary_failure_is_not_a_crash(self):
        result = self.run_script(BROKEN="sensorHub")
        self.assertEqual(result.returncode, 1)
        self.assertIn("sensorHub", result.stderr)
        self.assertIn("clear hw-extras", (self.root / "timer").read_text())

    def test_marker_stays_and_is_reported_when_the_timer_cannot_start(self):
        # The timer of an earlier settle may still be running; a clean shutdown removes the marker in any case.
        result = self.run_script(TIMER_RC="1")
        self.assertEqual(result.returncode, 0)
        self.assertTrue(self.marker.exists())
        self.assertIn("could not schedule clear for hw-extras", result.stderr)

    def test_camera_nodes_may_come_late(self):
        (self.root / "dev/video10").touch()
        self.assertEqual(self.run_script(NODE_AT="20", NODE=f"{self.root}/dev/video11").returncode, 0)
        for name, node in (("rear", "video10"), ("front", "video11")):
            self.assertEqual(os.readlink(self.root / f"dev/video-{name}"), f"{self.root}/dev/{node}")

    def test_missing_camera_nodes_are_reported(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0)
        self.assertIn("video10", result.stdout)
        self.assertLessEqual(len((self.root / "slept").read_text().splitlines()), 100)

    def modem(self, **env):
        text = (XU / "overlay/usr/libexec/tb330xu-modem.sh").read_text()
        text = 'fail() { echo "$*" >&2; exit 1; }\n' + text[text.index("for _ in $(seq 1 30)"):]
        (self.root / "sys/kernel/ccci").mkdir(parents=True, exist_ok=True)
        (self.root / "sys/kernel/ccci/boot").write_text("md1:4\n")
        text = text.replace("/sys/kernel", f"{self.root}/sys/kernel").replace("/dev/ttyC0", f"{self.root}/dev/ttyC0")
        return subprocess.run(["bash", "-euo", "pipefail", "-c", text], text=True, capture_output=True, timeout=30,
                              env={**os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}", **env})

    def test_modem_node_may_come_late(self):
        result = self.modem(NODE_AT="20", NODE=f"{self.root}/dev/ttyC0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("READY", result.stdout)

    def test_missing_modem_node_is_an_error(self):
        result = self.modem()
        self.assertEqual(result.returncode, 1)
        self.assertIn("without", result.stderr)

    def test_switch_off(self):
        (self.root / "var/lib/tb330fu/no-hw-extras").touch()
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(self.loads()[0], [])

    def test_camera_shares_only_the_two_system_heaps(self):
        # The same two as in rootfs/device-policy.py; the others include the secure heaps.
        text = HAL.read_text()
        helper = text[text.index("restrict_devices() {"):]
        helper = helper[:helper.index("\n}\n") + 3].replace("-c $dev", "-f $dev")
        camera = next(line for line in text.splitlines() if "restrict_devices /dev/camera-isp" in line)
        for name in ("camera-isp", "dma_heap/system", "dma_heap/system-uncached", "dma_heap/system-secure",
                     "dma_heap/mtk_mm", "dma_heap/mtk_svp_region"):
            node = self.root / "dev" / name
            node.parent.mkdir(exist_ok=True)
            node.touch()
        for tool in ("chgrp", "chmod"):
            self.tool(tool, f'echo "{tool} $1 ${{2#{self.root}}}" >> {self.root}/rights')
        subprocess.run(["bash", "-euc", helper + camera.replace("/dev/", f"{self.root}/dev/")], check=True,
                       env={**os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}"})
        self.assertEqual(sorted((self.root / "rights").read_text().splitlines()), sorted(
            f"{right} /dev/{name}" for name in ("camera-isp", "dma_heap/system", "dma_heap/system-uncached")
            for right in ("chgrp video", "chmod 0660")))


if __name__ == "__main__":
    XU, FU = (Path(sys.argv.pop(1)).resolve() for _ in range(2))
    SCRIPT = XU / "overlay/usr/libexec/tb330xu-hw-extras.sh"
    HAL = XU / "overlay/usr/libexec/tb330xu-android-hal.sh"
    unittest.main()

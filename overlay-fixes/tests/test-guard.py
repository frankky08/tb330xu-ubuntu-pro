"""Run test-guard.py PATCHED_FU_TREE PATCHED_XU_TREE [-v]: the crash guard and the six scripts that use it, without hardware."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


class GuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for path in ("bin", "dev/.tb330fu/mods", "run", "etc/default", "sys/module", "sys/bus/platform/devices/1100f000.i2c",
                     "proc/sys/kernel/random", "var/lib/tb330fu", "usr/libexec", "usr/lib/tb330fu/modules", "usr/lib/tb330fu/audio",
                     "usr/lib/tb330fu/cpufreq", "usr/lib/tb330fu/conn"):
            (self.root / path).mkdir(parents=True)
        self.state = self.root / "var/lib/tb330fu"
        self.tool("sync", "")
        self.tool("sleep", "")
        self.tool("python3", 'case "$2" in --slot) echo _a ;; esac')
        self.tool("systemd-run", f'echo "$*" >> {self.root}/timers; exit "${{TIMER_RC:-0}}"')
        self.tool("insmod", f'cat {self.state}/*-started >> {self.root}/marks; echo "insmod: ERROR: No such device" >&2; exit 1')
        self.uuid = self.root / "proc/sys/kernel/random/uuid"
        self.uuid.write_text("first\n")
        self.boot("a")
        self.guard = self.install(FU / "rootfs/overlay/usr/libexec/tb330fu-guard")

    def tool(self, name, body):
        path = self.root / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def install(self, source):
        text = re.sub(r"(?<![\w.}])/(dev|sys|proc|run|etc|var/lib|usr/lib/tb330fu|usr/libexec/tb330fu-guard|mnt)\b",
                      lambda match: f"{self.root}{match[0]}", source.read_text())
        target = self.root / "usr/libexec" / source.name
        target.write_text(text)
        target.chmod(0o755)
        return target

    def boot(self, name):
        (self.root / "proc/sys/kernel/random/boot_id").write_text(name + "\n")

    def run_file(self, *args, **env):
        return subprocess.run([str(arg) for arg in args], env={**os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}", **env},
                              text=True, capture_output=True, timeout=30)

    def call(self, *args, expected=0, **env):
        result = self.run_file(self.guard, *args, **env)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result.stdout

    def test_two_crashes_in_a_row_skip_one_boot(self):
        for name in ("a", "b"):
            self.boot(name)
            self.call("check", "gpu")
            self.call("arm", "gpu")
        self.boot("c")
        self.assertIn("2 boots in a row", self.call("check", "gpu", expected=1))
        self.assertFalse((self.state / "gpu-started").exists())
        self.boot("d")
        self.call("check", "gpu")

    def test_crashes_with_a_good_boot_between_do_not_add_up(self):
        for name in "abcd":
            self.boot(name)
            self.call("check", "gpu")
            self.call("arm", "gpu")
            if name in "bd":
                self.call("clear", "gpu")

    def test_restart_in_the_same_boot_is_not_a_crash(self):
        self.call("arm", "gpu")
        self.boot("b")
        for _ in range(3):
            self.call("check", "gpu")
            self.call("arm", "gpu")
        self.assertEqual((self.state / "gpu-started").read_text(), "2 b first\n")

    def test_marker_without_a_count_is_one_crash(self):
        for left in ("", "nonsense\n"):         # an empty file is what the earlier scripts wrote
            (self.state / "gpu-started").write_text(left)
            self.call("check", "gpu")
            self.call("arm", "gpu")
            self.assertEqual((self.state / "gpu-started").read_text(), "2 a first\n")

    def test_switch_off(self):
        (self.state / "no-gpu").touch()
        self.assertIn("no-gpu exists", self.call("check", "gpu", expected=1))
        self.call("check", "audio")

    def test_timer_only_clears_the_generation_that_settled(self):
        marker = self.state / "gpu-started"
        for token in ("first", "second"):
            self.uuid.write_text(token + "\n")
            self.call("arm", "gpu")
            self.call("settle", "gpu", "120")
            self.assertEqual(marker.read_text(), f"1 a {token}\n")
        old, new = (self.root / "timers").read_text().splitlines()
        for timer, token in ((old, "first"), (new, "second")):
            self.assertIn("--on-active=120", timer.split())
            self.assertIn("--timer-property=AccuracySec=1s", timer.split())
            self.assertIn(f"--unit=tb330fu-guard-gpu-{token}", timer.split())
            self.assertTrue(timer.endswith(f"{self.guard} clear gpu {token}"), timer)
            self.call(*timer.split()[-3:])
            self.assertEqual(marker.exists(), token == "first")

    def test_duplicate_timer_failure_keeps_active_marker(self):
        self.call("arm", "gpu")
        self.call("settle", "gpu", "120")
        self.call("settle", "gpu", "120", TIMER_RC="1")
        self.assertTrue((self.state / "gpu-started").exists())

    def test_old_two_field_marker_still_counts_same_boot_once(self):
        (self.state / "gpu-started").write_text("2 a\n")
        self.call("check", "gpu")
        self.call("arm", "gpu")
        self.assertEqual((self.state / "gpu-started").read_text(), "2 a first\n")

    def test_clean_shutdown_is_not_a_crash(self):
        for name in ("gpu", "conn"):
            self.call("arm", name)
        (self.state / "no-audio").touch()
        self.call("clear-all")
        self.assertEqual([path.name for path in self.state.iterdir()], ["no-audio"])
        unit = (FU / "rootfs/overlay/etc/systemd/system/tb330fu-guard.service").read_text().splitlines()
        self.assertIn("ExecStop=/usr/libexec/tb330fu-guard clear-all", unit)
        self.assertIn("RemainAfterExit=yes", unit)
        self.assertIn(" tb330fu-guard ", (FU / "rootfs/build-rootfs.sh").read_text().replace("\n", " "))

    SCRIPTS = {"otg": "tb330fu-otg.sh", "audio": "tb330fu-audio.sh", "gpu": "tb330fu-gpu.sh", "conn": "tb330fu-conn.sh",
               "cpufreq": "tb330fu-cpufreq.sh", "hw-extras": "tb330xu-hw-extras.sh"}

    def script(self, name):
        (self.root / "etc/default/tb330xu").write_text("TB_DRM_MODE=simpledrm\n")
        (self.root / "dev/.tb330fu/otg.list").write_text("i2c-mt65xx\n")
        for path in ("dev/.tb330fu/mods/i2c-mt65xx.ko", "usr/lib/tb330fu/cpufreq/emimpu.ko", "usr/lib/tb330fu/modules/tb330xu_ged_ge.ko"):
            (self.root / path).write_text("ko")
        (self.root / "usr/lib/tb330fu/audio/order.txt").write_text("snd\n")
        source = (XU / "overlay" if name == "hw-extras" else FU / "rootfs/overlay") / "usr/libexec" / self.SCRIPTS[name]
        return self.run_file("bash" if name == "hw-extras" else "sh", self.install(source))

    def test_a_script_that_fails_is_not_a_crash(self):
        for name in self.SCRIPTS:
            with self.subTest(name=name):
                self.setUp()
                self.assertEqual(self.script(name).returncode, 1)
                self.assertEqual((self.root / "marks").read_text().splitlines()[0], "1 a first")      # set while modules load
                self.assertIn(f"clear {name} first\n", (self.root / "timers").read_text())

    def test_every_script_skips_after_two_crashes(self):
        for name in self.SCRIPTS:
            with self.subTest(name=name):
                self.setUp()
                (self.state / f"{name}-started").write_text("2 x\n")
                result = self.script(name)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse((self.root / "marks").exists())
                self.assertIn("2 boots in a row", (self.root / "dev/kmsg").read_text())


if __name__ == "__main__":
    FU, XU = (Path(sys.argv.pop(1)).resolve() for _ in range(2))
    unittest.main()

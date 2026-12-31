"""Run test-otg.py PATCHED_FU_TREE [-v]: the OTG chain and the charger unit against a fake /sys, without hardware."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHARGER = Path(__file__).resolve().parents[1] / "usr/libexec/tb330xu-charger"
CHAIN = ["mt635x-auxadc", "i2c-mt65xx", "sc8989x_charger", "rt_pd_manager", "tcpci_late_sync", "extcon-mtk-usb"]
CHARGING = ["adapter_class", "mtk_charger_algorithm_class", "mtk_pd_adapter", "mtk_chg_type_det",
            "mtk_charger_framework", "mtk_pd_charging"]


class ChainTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for path in ("bin", "sys/module", "run", "var/lib/tb330fu", "dev/.tb330fu/mods", "usr/lib/tb330fu/modules"):
            (self.root / path).mkdir(parents=True)
        for name in CHAIN:
            (self.root / f"dev/.tb330fu/mods/{name}.ko").touch()
        self.list = self.root / "dev/.tb330fu/otg.list"
        self.list.write_text("".join(name + "\n" for name in CHAIN))
        self.marker = self.root / "var/lib/tb330fu/otg-started"
        self.state = self.root / "run/tb330fu-otg.state"
        # insmod records its order and the marker it would leave behind if the kernel died right there.
        self.tool("insmod", f"""
n=$(basename "$1" .ko)
echo "$n $(cut -d' ' -f1 {self.marker} 2>/dev/null)" >> {self.root}/loads
case " $BROKEN " in *" $n "*) echo "insmod: ERROR: No such device"; exit 1 ;; esac
mkdir {self.root}/sys/module/$(echo "$n" | tr - _)""")
        # sleep only counts, and can make the last chain modules appear late.
        self.tool("sleep", f"""
echo x >> {self.root}/slept
if [ "$(wc -l < {self.root}/slept)" -eq "${{READY_AT:-0}}" ]; then
    mkdir {self.root}/sys/module/sc8989x_charger {self.root}/sys/module/tcpci_late_sync
fi""")
        self.tool("sync", "")
        self.tool("systemd-run", f'echo "$*" >> {self.root}/timer')
        guard = (FU / "rootfs/overlay/usr/libexec/tb330fu-guard").read_text().replace("/var/lib", f"{self.root}/var/lib")
        (self.root / "guard").write_text(guard)
        (self.root / "guard").chmod(0o755)

    def tool(self, name, body):
        path = self.root / "bin" / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def run_script(self, source, *args, **env):
        text = Path(source).read_text()
        for path in ("/dev/.tb330fu", "/dev/kmsg", "/var/lib/tb330fu", "/run/", "/sys/", "/usr/lib/tb330fu"):
            text = text.replace(path, str(self.root) + path)
        text = text.replace("/sbin/insmod", "insmod").replace("/usr/libexec/tb330fu-guard", f"{self.root}/guard")
        script = self.root / Path(source).name
        script.write_text(text)
        return subprocess.run(["sh", script, *args], env={**os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}", **env},
                              text=True, capture_output=True, timeout=30)

    def chain(self, *args, **env):
        return self.run_script(FU / "rootfs/overlay/usr/libexec/tb330fu-otg.sh", *args, **env)

    def loads(self):
        path = self.root / "loads"
        lines = [line.split() for line in path.read_text().splitlines()] if path.exists() else []
        path.unlink(missing_ok=True)
        return lines

    def reboot(self):
        for module in (self.root / "sys/module").iterdir():
            module.rmdir()
        self.state.unlink(missing_ok=True)

    def test_healthy_boot(self):
        result = self.chain()
        self.assertEqual(result.returncode, 0, result.stderr)
        # The role switch comes before the module that reports the cable, whatever the list says.
        self.assertEqual([name for name, *_ in self.loads()], CHAIN[:-2] + ["extcon-mtk-usb", "tcpci_late_sync"])
        self.assertEqual(self.state.read_text(), "loaded\n")
        self.assertIn("--on-active=120", (self.root / "timer").read_text())

    def test_one_unclean_boot_does_not_cost_charging(self):
        # An empty file is what an earlier version of the script left behind.
        for left in ("", "1 an-earlier-boot\n"):
            with self.subTest(marker=left):
                self.marker.write_text(left)
                self.assertEqual(self.chain().returncode, 0)
                loads = self.loads()
                self.assertEqual(len(loads), len(CHAIN))
                self.assertEqual({marker for _, marker in loads}, {"2"})
                self.reboot()

    def test_second_unclean_boot_in_a_row_skips_once(self):
        self.marker.write_text("2 an-earlier-boot\n")
        self.assertEqual(self.chain().returncode, 0)
        self.assertEqual(self.loads(), [])
        self.assertTrue(self.state.read_text().startswith("skipped "))
        self.assertFalse(self.marker.exists())
        self.reboot()
        self.assertEqual(self.chain().returncode, 0)
        self.assertEqual(len(self.loads()), len(CHAIN))

    def test_failed_module_is_reported(self):
        result = self.chain(BROKEN="sc8989x_charger")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.loads()), len(CHAIN))     # USB is the way in, so the rest is still loaded
        self.assertEqual(self.state.read_text(), "failed sc8989x_charger\n")
        self.assertIn("sc8989x_charger.ko rc=1", result.stdout)

    def test_missing_list_is_reported(self):
        self.list.unlink()
        self.assertEqual(self.chain().returncode, 1)
        self.assertTrue(self.state.read_text().startswith("failed "))
        self.assertFalse(self.marker.exists())

    def test_restart_does_not_insert_twice(self):
        self.assertEqual(self.chain().returncode, 0)
        self.loads()
        self.assertEqual(self.chain().returncode, 0)
        self.assertEqual(self.loads(), [])

    def test_type_c_controller_sysfs_is_left_alone(self):
        self.assertFalse("/sys/class/tcpc" in (FU / "rootfs/overlay/usr/libexec/tb330fu-otg.sh").read_text())

    def slept(self):
        path = self.root / "slept"
        return len(path.read_text().splitlines()) if path.exists() else 0

    def test_charger_waits_for_a_slow_chain(self):
        self.state.write_text("loading\n")
        result = self.run_script(CHARGER, READY_AT="100")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([name for name, *_ in self.loads()], CHARGING)

    def test_charger_fails_at_once_with_the_reason(self):
        for state in ("skipped 2 boots in a row did not survive it", "failed sc8989x_charger"):
            with self.subTest(state=state):
                self.state.write_text(state + "\n")
                result = self.run_script(CHARGER)
                self.assertEqual(result.returncode, 1)
                self.assertIn(state, result.stderr)
                self.assertEqual((self.loads(), self.slept()), ([], 0))

    def test_charger_ignores_failures_of_other_modules(self):
        for name in ("sc8989x_charger", "tcpci_late_sync"):
            (self.root / "sys/module" / name).mkdir()
        self.state.write_text("failed mt635x-auxadc\n")
        self.assertEqual(self.run_script(CHARGER).returncode, 0)
        self.assertEqual(len(self.loads()), len(CHARGING))

    def test_charger_gives_up_without_a_chain(self):
        result = self.run_script(CHARGER)
        self.assertEqual(result.returncode, 1)
        self.assertIn("timed out", result.stderr)
        self.assertEqual(self.loads(), [])


if __name__ == "__main__":
    FU = Path(sys.argv.pop(1)).resolve()
    unittest.main()

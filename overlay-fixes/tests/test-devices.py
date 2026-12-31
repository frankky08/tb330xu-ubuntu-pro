"""Run test-devices.py PATCHED_FU_TREE DEVD_SOURCE_DIR [-v]: device rights and Bluetooth modules, without hardware.

DEVD_SOURCE_DIR is src/devd of the upstream project that scripts/kernel/fetch-upstream.sh fetches."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HARNESS = """
#define main devd_main
#include "tb330fu-devd.c"
#undef main
int main(int argc, char **argv) {
    dev_fd = open(argv[1], O_RDONLY | O_DIRECTORY);
    for (int i = 2; i < argc; i++) apply_dev_policy(argv[i]);
    return dev_fd < 0;
}
"""


class DevicesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def modes(self, policy, *names):
        """What the real tb330fu-devd code does to these nodes. In the namespace only root exists, so a node that it
        gives to another user fails."""
        (self.root / "harness.c").write_text(HARNESS)
        subprocess.run(["gcc", "-w", "-I", DEVD, self.root / "harness.c", policy, "-o", self.root / "harness"], check=True)
        dev = self.root / "dev"
        dev.mkdir()
        for name in names:
            (dev / name).touch()
        result = subprocess.run(["unshare", "-Ur", self.root / "harness", dev, *names], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("failed", result.stdout + result.stderr)
        return {name: oct((dev / name).stat().st_mode & 0o7777) for name in names}

    def policy(self, source, expected=0):
        out = self.root / "policy.c"
        result = subprocess.run([sys.executable, FU / "rootfs/device-policy.py", source, out], text=True, capture_output=True)
        self.assertEqual(result.returncode, expected, result.stderr)
        return out

    def test_fuse_and_clock(self):
        out = self.policy(DEVD / "generated_ueventd_policy.c")
        # fuse: Flatpak and AppImage mount as the user. rtc0: Android's uid 1000 (system) is the desktop account here.
        self.assertEqual(self.modes(out, "fuse", "rtc0", "unlisted"), {"fuse": "0o666", "rtc0": "0o600", "unlisted": "0o600"})

    def test_changed_source_stops_the_build(self):
        source = self.root / "other.c"
        source.write_text((DEVD / "generated_ueventd_policy.c").read_text().replace("tb_dev_policy_count", "dev_count"))
        self.policy(source, expected=1)

    def connect(self, broken=""):
        """Run tb330fu-conn.sh with a CONNSYS firmware that starts at once."""
        for path in ("bin", "conn", "dev", "lib", "run"):
            (self.root / path).mkdir()
        text = (FU / "rootfs/overlay/usr/libexec/tb330fu-conn.sh").read_text()
        for path, new in (("/usr/lib/tb330fu/", "conn/"), ("/var/lib/tb330fu", "lib"), ("/run/tb330fu", "run"),
                          ("/etc/tb330fu", "etc"), ("/sys/", "sys/"), ("/dev/", "dev/")):
            text = text.replace(path, f"{self.root}/{new}")
        text = text.replace("/usr/bin/python3", "python3")
        tools = {"insmod": f'n=$(basename "$1" .ko); echo $n >> {self.root}/order; [ "$n" != "{broken}" ] || '
                           '{ echo "insmod: ERROR: Unknown symbol" >&2; exit 1; }',
                 "python3": f'mkdir -p {self.root}/run/prop; echo yes > {self.root}/run/prop/vendor.connsys.launcher.ready',
                 "systemctl": f'echo "$*" >> {self.root}/order', "systemd-run": "", "sleep": "", "sync": ""}
        for name, body in tools.items():
            tool = self.root / "bin" / name
            tool.write_text("#!/bin/sh\n" + body + "\n")
            tool.chmod(0o755)
        (self.root / "conn.sh").write_text(text)
        result = subprocess.run(["sh", self.root / "conn.sh"], text=True, capture_output=True, timeout=30,
                                env={**os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return (self.root / "order").read_text().splitlines(), result.stdout

    def test_bluetooth_profiles_are_there_before_the_adapter(self):
        order, _ = self.connect()
        for name in ("rfcomm", "hidp"):
            self.assertIn(name, order)
            self.assertLess(order.index("bluetooth"), order.index(name))
            self.assertLess(order.index(name), order.index("bt_drv_connac1x"))

    def test_missing_profile_does_not_cost_bluetooth(self):
        order, output = self.connect(broken="rfcomm")
        self.assertIn("rfcomm.ko failed", output)
        self.assertIn("start --no-block tb330fu-btd.service", order)

    def test_loaded_modules_are_collected(self):
        listed = (FU / "rootfs/vendor/conn-modules.list").read_text().split()
        order, _ = self.connect()
        self.assertEqual([m for m in order if " " not in m and m != "tb330fu_gkiunlock" and m not in listed], [])


if __name__ == "__main__":
    FU, DEVD = Path(sys.argv.pop(1)).resolve(), Path(sys.argv.pop(1)).resolve()
    unittest.main()

"""Run test-devices.py PATCHED_FU_TREE DEVD_SOURCE_DIR [-v]: device rights and Bluetooth modules, without hardware.

DEVD_SOURCE_DIR is src/devd of the upstream project that scripts/kernel/fetch-upstream.sh fetches."""
import fnmatch
import os
from pathlib import Path
import re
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
# Only root exists for a test without privileges, so what devd asks for is printed instead of done.
RECORD = """
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#define fchmodat(fd, name, mode, flags) (printf("%s %04o ", name, (unsigned)(mode)), 0)
#define fchownat(fd, name, uid, gid, flags) (printf("%u:%u\\n", (unsigned)(uid), (unsigned)(gid)), 0)
"""
GROUPS = {"root": 0, "dialout": 20, "audio": 29, "video": 44, "netdev": 103, "kvm": 994, "render": 993, "input": 996}
# What the desktop account gets on the tablet: these groups. uaccess ACLs do not work, its tmpfs has no support for them.
MEMBER = {"dialout", "audio", "video", "netdev", "render", "input"}


class DevicesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def policy(self, source, expected=0, groups=GROUPS):
        out, rules = self.root / "policy.c", self.root / "98.rules"
        (self.root / "group").write_text("".join(f"{name}:x:{gid}:\n" for name, gid in groups.items()))
        result = subprocess.run([sys.executable, FU / "rootfs/device-policy.py", source, out, self.root / "group", rules],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, expected, result.stderr)
        return out, rules

    def devd(self, *names):
        """{name: (mode, uid, gid)} from the real tb330fu-devd code."""
        out, _ = self.policy(DEVD / "generated_ueventd_policy.c")
        (self.root / "harness.c").write_text(RECORD + HARNESS)
        subprocess.run(["gcc", "-w", "-I", DEVD, self.root / "harness.c", out, "-o", self.root / "harness"], check=True)
        lines = subprocess.run([self.root / "harness", "/", *names], text=True, capture_output=True, check=True).stdout.split("\n")
        return {name: (mode, *map(int, ids.split(":"))) for name, mode, ids in map(str.split, filter(None, lines))}

    def udev(self, *names):
        """{name: (mode, uid, gid)} from the udev rules; the last match counts there as well."""
        _, rules = self.policy(DEVD / "generated_ueventd_policy.c")
        found = {}
        for line in rules.read_text().splitlines():
            if not line or line.startswith("#"):
                continue
            match = re.fullmatch(r'ENV\{DEVNAME\}=="/dev/([^"]+)", OWNER="root", GROUP="([a-z]+)", MODE="(0[0-7]{3})"', line)
            self.assertTrue(match, line)
            for name in names:
                if fnmatch.fnmatchcase(name, match[1]):
                    found[name] = (match[3], 0, GROUPS[match[2]])
        return found

    DESKTOP = {"snd/controlC0": "audio", "snd/pcmC0D0p": "audio", "dri/card0": "video", "dri/renderD128": "render",
               "rfkill": "netdev", "video10": "video", "media0": "video", "v4l-subdev3": "video", "dma_heap/system": "video",
               "input/event4": "input", "ttyUSB0": "dialout"}
    ROOT = {"rtc0": "0600", "RT_Monitor": "0600", "stpwmt": "0600", "wmtdetect": "0600", "fw_log_wmt": "0600", "wmtWifi": "0600",
            "stpbt": "0600", "ttyC0": "0600", "ttyC5": "0600", "ccci_monitor": "0600", "hidraw0": "0600", "kick_powerkey": "0600",
            "access-kregistry": "0600", "camera-isp": "0600", "mali0": "0600", "mobicore-user": "0600", "vhost-vsock": "0600",
            "pmsg0": "0200", "unlisted": "0600"}

    def test_desktop_devices_are_open_to_groups_of_the_account(self):
        want = {name: ("0660", 0, GROUPS[group]) for name, group in self.DESKTOP.items()}
        self.assertLessEqual(set(self.DESKTOP.values()), MEMBER)
        self.assertEqual(self.devd(*want), want)
        self.assertEqual(self.udev(*want), want)

    def test_everything_else_belongs_to_root(self):
        want = {name: (mode, 0, 0) for name, mode in self.ROOT.items()}
        self.assertEqual(self.devd(*want), want)

    def test_only_the_two_system_heaps_are_available_to_video(self):
        heaps = ("system-secure", "mtk_svp_page-uncached", "mtk_svp_region-aligned",
                 "mtk_prot_page-uncached", "mtk_prot_region", "mtk_mm", "unknown")
        want = {f"dma_heap/{heap}": ("0600", 0, 0) for heap in heaps}
        for heap in ("system", "system-uncached"):
            want[f"dma_heap/{heap}"] = ("0660", 0, GROUPS["video"])
        for policy in (self.devd, self.udev):
            with self.subTest(policy=policy.__name__):
                self.assertEqual(policy(*want), want)

    def test_udev_and_devd_agree_on_nodes_opened_by_ubuntu_defaults(self):
        want = {name: ("0600", 0, 0) for name in ("vsock", "net/tun", "ttyS0", "ttyS12")}
        self.assertEqual(self.devd(*want), want)
        self.assertEqual(self.udev(*want), want)

    def test_udev_does_not_open_the_modem_again(self):
        # Ubuntu's 50-udev-default.rules gives tty[A-Z]*[0-9] to dialout.
        self.assertEqual(self.udev("ttyC0", "vhost-vsock"), {"ttyC0": ("0600", 0, 0), "vhost-vsock": ("0600", 0, 0)})

    def test_public_devices_stay_public(self):
        names = ("null", "zero", "full", "random", "urandom", "tty", "ptmx", "fuse")
        self.assertEqual(self.devd(*names), {name: ("0666", 0, 0) for name in names})

    def test_no_rule_names_an_android_id(self):
        # Ids from 1000 are people here: 1000 is the desktop account, 1001 the next one that somebody adds.
        out, _ = self.policy(DEVD / "generated_ueventd_policy.c")
        rows = re.findall(r'^ \{"(/[^"]+)",.*?"[^"]*",(\d+)u,(\d+),(\d+),\d+u\}', out.read_text(), re.M)
        self.assertGreater(len(rows), 180)
        self.assertEqual([row for row in rows if int(row[2]) >= 1000 or int(row[3]) >= 1000], [])
        self.assertEqual([row for row in rows if row[0].startswith("/sys") and int(row[1]) & 0o022], [])

    def test_udev_accepts_the_rules(self):
        _, rules = self.policy(DEVD / "generated_ueventd_policy.c")
        result = subprocess.run(["udevadm", "verify", "--resolve-names=never", rules], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_missing_group_stops_the_build(self):
        self.policy(DEVD / "generated_ueventd_policy.c", expected=1, groups={k: v for k, v in GROUPS.items() if k != "render"})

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
        text = text.replace("/usr/bin/python3", "python3").replace("/usr/libexec/tb330fu-guard", "guard")
        tools = {"insmod": f'n=$(basename "$1" .ko); echo $n >> {self.root}/order; [ "$n" != "{broken}" ] || '
                           '{ echo "insmod: ERROR: Unknown symbol" >&2; exit 1; }',
                 "python3": f'mkdir -p {self.root}/run/prop; echo yes > {self.root}/run/prop/vendor.connsys.launcher.ready',
                 "systemctl": f'echo "$*" >> {self.root}/order', "guard": "", "sleep": ""}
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

    def test_nothing_keeps_the_adapter_pairable(self):
        # BlueZ accepts pairing while a program that can ask the user is there, such as Bluetooth in GNOME Settings.
        for path in (FU / "rootfs/overlay").rglob("*"):
            if path.is_file():
                self.assertNotIn(b"pairable on", path.read_bytes(), path)

    def test_loaded_modules_are_collected(self):
        listed = (FU / "rootfs/vendor/conn-modules.list").read_text().split()
        order, _ = self.connect()
        self.assertEqual([m for m in order if " " not in m and m != "tb330fu_gkiunlock" and m not in listed], [])


if __name__ == "__main__":
    FU, DEVD = Path(sys.argv.pop(1)).resolve(), Path(sys.argv.pop(1)).resolve()
    unittest.main()

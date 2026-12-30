"""Run test-mdrm.py WORK/stage-xu-mdrm/stage [-v]. No mounts or device nodes."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

uuid = "7292ba20-d80a-45be-8002-000000000024"


class RootTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        script = (cls.stage / "etc/stage1.sh").read_text()
        cls.prefix, main = script.split('kmsg "TB330FU EARLY: init started"')
        select = main.index("select_root ||")
        cls.selector = main[select:main.index('kmsg "TB330FU EARLY: Ubuntu root mounted"', select)]

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.sysfs = self.root / "sys"
        self.devices = self.root / "dev"
        self.devices.mkdir()
        (self.sysfs / "class/block").mkdir(parents=True)
        self.partition("mmcblk1", 1)

    def partition(self, disk, number, *, sectors=8388608, label="TB330XU_UBUNTU",
                  identity=uuid, filesystem="ext4"):
        slot = disk[-1]
        ctl = self.sysfs / "bus/platform/devices" / ("11230000.mmc" if slot == "0" else "11240000.mmc")
        host = "mmc" + slot
        diskdir = ctl / "mmc_host" / host / (host + ":0001/block") / disk
        name = f"{disk}p{number}"
        part = diskdir / name
        part.mkdir(parents=True, exist_ok=True)
        if not (ctl / "driver").is_symlink():
            (ctl / "driver").symlink_to("..")
            (diskdir / "dev").write_text(f"179:{slot}0\n")
            (self.sysfs / "class/block" / disk).symlink_to(diskdir)
        (part / "dev").write_text(f"179:{number}\n")
        (part / "partition").write_text(f"{number}\n")
        (part / "size").write_text(f"{sectors}\n")
        (self.sysfs / "class/block" / name).unlink(missing_ok=True)
        (self.sysfs / "class/block" / name).symlink_to(part)
        image = self.devices / name
        with image.open("wb") as out:
            out.truncate(16 * 1024 * 1024)
        subprocess.run(["mke2fs", "-q", "-F", "-t", filesystem, "-L", label, "-U", identity, image], check=True)

    def check_boot(self, expected=()):
        # Use real sysfs-style paths and filesystem probes. Record and reject
        # every mount request, terminating at the production PID 1 hold call.
        test = self.prefix.replace("2>/dev/kmsg", "2>/dev/null") + r"""
PATH=$TEST_PATH
kmsg() { :; }
hold_pid1() { echo "HALT"; exit 1; }
bb() {
    case "$1" in
        basename|readlink|cat|sed|tr|ls|blkid)
            if [ -n "$TB_TEST_BUSYBOX" ]; then "$TB_TEST_BUSYBOX" "$@"; else "$@"; fi ;;
        mknod|chmod|sleep|mkdir) : ;;
        mount) basename "$6"; return 1 ;;
        *) exit 99 ;;
    esac
}
""" + self.selector
        shell = [os.environ["TB_TEST_BUSYBOX"], "sh"] if os.getenv("TB_TEST_BUSYBOX") else ["sh"]
        result = subprocess.run([*shell, "-c", test], text=True, capture_output=True, timeout=10,
                                env=dict(os.environ, SYSFS_ROOT=str(self.sysfs), DEV_ROOT=str(self.devices),
                                         TEST_PATH=os.environ["PATH"], MMC_DISCOVERY_TIMEOUT="1"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [*expected, "HALT"], result.stderr)

    def test_sd_only(self):
        self.check_boot()

    def test_mount_failure_no_sd_retry(self):
        self.partition("mmcblk0", 52)
        self.check_boot(["mmcblk0p52"])

    def test_nonstandard_number(self):
        self.partition("mmcblk0", 33)
        self.check_boot(["mmcblk0p33"])

    def test_ambiguous(self):
        self.partition("mmcblk0", 52)
        self.partition("mmcblk0", 33)
        self.check_boot()

    def test_invalid_metadata(self):
        for field in [dict(label="other"), dict(identity=uuid[:-1] + "5"),
                      dict(filesystem="ext2"), dict(sectors=8388607), dict(sectors="invalid")]:
            with self.subTest(field=field):
                self.partition("mmcblk0", 52, **field)
                self.check_boot()

    def test_crafted_quote_labels(self):
        for label in ('TB330XU_UBUNTU"x', 'TB330XU_UBUNTU" ', 'TB330XU_UBUNTU"',
                      'TB330XU_UBUNTU\nx', 'TB330XU_UBUNTU x', 'TB330XU_UBUNTU\tx'):
            with self.subTest(label=label):
                self.partition("mmcblk0", 52, label=label)
                self.check_boot()


if __name__ == "__main__":
    RootTests.stage = Path(sys.argv.pop(1))
    unittest.main()

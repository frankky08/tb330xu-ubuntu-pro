"""Verify a packed build, then check that later ramdisk overwrites are rejected."""
import argparse
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


def check_image(args):
    verify = runpy.run_path(str(args.xu / "scripts/verify-vendor-boot-tb330xu.py"))
    stage = args.stage_dir / "stage"
    fu = args.fu / "vendor-boot"
    fragments = verify["unpack"](args.image, args.stage_dir, args.mode)
    reject = unittest.TestCase().assertRaisesRegex
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        subprocess.run([sys.executable, "-I", args.fu / "third_party/mkbootimg/unpack_bootimg.py",
                        "--boot_img", args.boot_debug, "--out", tmp], stdout=subprocess.DEVNULL, check=True)
        boot = (root / "ramdisk").read_bytes()
        verify["verify_ramdisks"](fragments, boot, stage, fu, args.mode)
        original = (stage / "etc/stage1.sh").read_text()
        for edit in (original.replace("DIRECT_SESSION=0", "DIRECT_SESSION=1"),
                     original + "\nDIRECT_SESSION=1\n"):
            (root / "stage1").write_text(edit)
            with reject(SystemExit, "invalid DIRECT_SESSION"):
                verify["verify_stage1"](root / "stage1", args.mode)
        print("PASS rejected enabled and duplicate DIRECT_SESSION")

        # The inputs stay intact. Inject one additional file into a copy of
        # the last layer and require a specific error for each changed path.
        unpacked = verify["cpio"](boot)
        trailer = unpacked.index(b"TRAILER!!!\0") - 110
        for path in ("tb330fu-init", "etc/stage1.sh", "lib/modules/extcon-mtk-usb.ko"):
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"changed")
            extra = subprocess.check_output(["cpio", "-o", "-H", "newc", "--quiet"],
                                            input=(path + "\n").encode(), cwd=tmp)
            reason = "boot-debug replaced " + path
            if args.mode == "simpledrm" and path.endswith(".ko"):
                reason = "changed platform module extcon-mtk-usb.ko"
            with reject(SystemExit, reason):
                verify["verify_ramdisks"](fragments, unpacked[:trailer] + extra, stage, fu, args.mode)
            print("PASS rejected overwrite of", path)

        bad = bytearray(unpacked)
        offset = bad.index(b"init\0")
        bad[(offset + 5 + 3) & ~3] ^= 1
        with reject(SystemExit, "wrong boot-debug init"):
            verify["verify_ramdisks"](fragments, bytes(bad), stage, fu, args.mode)
        print("PASS rejected changed boot-debug init")

        # Validate simpledrm stage1.conf parser directly against unsafe configs.
        valid_conf = (
            b"PROFILE=kde\n"
            b"ROOT_SELECTOR=LABEL=TB330XU_UBUNTU\n"
            b"ROOT_SOURCE=internal\n"
            b"ROOT_UUID=7292ba20-d80a-45be-8002-000000000024\n"
            b"ROOTFS_MIN_SECTORS=8388608\n"
            b"MMC_DISCOVERY_TIMEOUT=30\n"
        )
        stage1_ref = 'LABEL=TB330XU_UBUNTU\n'
        verify["verify_stage1_conf"](valid_conf, stage1_ref)
        for bad_conf, pattern in (
            (valid_conf.replace(b"ROOT_SOURCE=internal", b"ROOT_SOURCE=sd"), "unsafe ROOT_SOURCE"),
            (valid_conf.replace(b"ROOT_UUID=7292ba20-d80a-45be-8002-000000000024", b"ROOT_UUID="), "invalid ROOT_UUID"),
            (valid_conf.replace(b"ROOTFS_MIN_SECTORS=8388608", b"ROOTFS_MIN_SECTORS=1"), "invalid ROOTFS_MIN_SECTORS"),
            (valid_conf.replace(b"LABEL=TB330XU_UBUNTU", b"LABEL=OTHER"), "invalid ROOT_SELECTOR"),
            (valid_conf + b"ROOT_SOURCE=internal\n", "unexpected or duplicate"),
        ):
            with reject(SystemExit, pattern):
                verify["verify_stage1_conf"](bad_conf, stage1_ref)
        print("PASS rejected unsafe simpledrm stage1.conf cases")

        # Validate loadsim sequence against the merged ramdisk (list + digests).
        mods = [line for line in (stage / "lib/modules/modules.load.native").read_text().splitlines()
                if line and not line.startswith("#")]
        seq = root / "load-sequence.txt"
        seq.write_text("".join(str(stage / "lib/modules" / name) + "\n" for name in mods))
        verify["verify_ramdisks"](fragments, boot, stage, fu, args.mode, load_sequence=seq)
        # Deleting a module (e.g. hqsys_misc.ko) from load-sequence must fail.
        deleted = root / "load-sequence-deleted.txt"
        deleted.write_text("".join(str(stage / "lib/modules" / name) + "\n"
                                   for name in mods if name != "hqsys_misc.ko"))
        with reject(SystemExit, "loadsim"):
            verify["verify_ramdisks"](fragments, boot, stage, fu, args.mode, load_sequence=deleted)
        # Modifying 1 byte of a module on disk must fail digest check.
        tampered_ko = root / mods[0]
        raw_ko = bytearray((stage / "lib/modules" / mods[0]).read_bytes())
        raw_ko[0] ^= 1
        tampered_ko.write_bytes(bytes(raw_ko))
        tampered_seq = root / "load-sequence-tampered.txt"
        tampered_seq.write_text(str(tampered_ko) + "\n" + "".join(
            str(stage / "lib/modules" / name) + "\n" for name in mods[1:]))
        with reject(SystemExit, "digest mismatch"):
            verify["verify_ramdisks"](fragments, boot, stage, fu, args.mode, load_sequence=tampered_seq)
        print("PASS rejected deleted and tampered loadsim ramdisk modules")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["mdrm", "simpledrm"])
    for arg in ("xu", "fu", "stage_dir", "image", "boot_debug"):
        parser.add_argument(arg, type=Path)
    check_image(parser.parse_args())

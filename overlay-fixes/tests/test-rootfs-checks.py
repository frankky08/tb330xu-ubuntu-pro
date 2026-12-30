"""Run the real Layer 1 checks on disposable files without mounting an image."""
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[2]
SCRIPT = (PROJECT / "scripts/test-rootfs-qemu.sh").read_text()


class Layer1Test(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def file(self, path):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def check_python(self, section, expected, **env):
        code = SCRIPT.split(f"python3 - <<'{section}'\n", 1)[1].split(f"\n{section}\n", 1)[0]
        for prefix in ("/etc/", "/usr/", "/var/"):
            code = code.replace('"' + prefix, '"' + str(self.root) + prefix)
        result = subprocess.run([sys.executable, "-"], input=code, env={**os.environ, **env},
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected:
            self.assertIn("FAIL Layer 1:", result.stderr)

    def test_locked_account_requires_first_login(self):
        user = pwd.getpwuid(os.getuid()).pw_name if os.getuid() else "daemon"
        self.file("etc/gdm3/custom.conf").write_text("[daemon]\nAutomaticLoginEnable=false\n")
        self.file("etc/shadow").write_text(f"{user}:!:0:0:99999:7:::\n")
        flag = self.file("var/lib/tb330xu/first-login")
        helper = self.file("usr/local/sbin/tb330xu-first-login")
        unit = self.file("etc/systemd/system/tb330xu-first-login.service")
        link = self.file("etc/systemd/system/gdm.service.wants/" + unit.name)
        self.check_python("ACCOUNT", 1, TB_USER=user)
        flag.touch()
        self.check_python("ACCOUNT", 1, TB_USER=user)
        for path in (helper, unit):
            shutil.copy(PROJECT / "overlay-pro" / path.relative_to(self.root), path)
        self.check_python("ACCOUNT", 1, TB_USER=user)
        link.symlink_to(helper)
        self.check_python("ACCOUNT", 1, TB_USER=user)
        link.unlink()
        link.symlink_to("../" + unit.name)
        self.check_python("ACCOUNT", 0, TB_USER=user)
        helper.chmod(0o644)
        self.check_python("ACCOUNT", 1, TB_USER=user)
        helper.chmod(0o755)
        for path in (helper, unit, flag):
            with self.subTest(missing=path.name):
                saved = path.rename(path.with_suffix(".saved"))
                self.check_python("ACCOUNT", 1, TB_USER=user)
                saved.rename(path)
        flag.write_text("not empty")
        self.check_python("ACCOUNT", 1, TB_USER=user)
        flag.unlink()
        flag.symlink_to(self.file("empty"))
        flag.touch()
        self.check_python("ACCOUNT", 1, TB_USER=user)

    def test_libthai_registration(self):
        engine = self.file("usr/libexec/ibus-engine-libthai")
        shutil.copy(sys.executable, engine)
        component = self.file("usr/share/ibus/component/libthai.xml")
        name = "<name>libthai</name>"
        command = f"<exec>{engine} --ibus</exec>"
        xml = f"<component>{command}<engines><engine>{name}</engine></engines></component>"
        for bad in (xml.replace(name, f"<!--{name}-->"), xml.replace(command, ""),
                    xml.replace(command, command * 2), xml.replace(str(engine), "/missing"),
                    xml.replace("--ibus", "--wrong"), xml.replace(" --ibus", ""), xml[:-1]):
            with self.subTest(xml=bad):
                component.write_text(bad)
                self.check_python("IBUS", 1)
        component.write_text(xml)
        self.check_python("IBUS", 0)
        engine.chmod(0o644)
        self.check_python("IBUS", 1)

    def test_exact_sd_timeout(self):
        source = PROJECT / "overlay-pro/etc/systemd/system/tb330xu-sdcard@.service"
        awk = SCRIPT.split("\n' \"${sd_files[@]}\"", 1)[0].rsplit("\nawk '\n", 1)[1]
        for timeout, expected in (("15", 0), ("15s", 1), ("300", 1)):
            with self.subTest(timeout=timeout):
                unit = self.file(source.name)
                unit.write_text(source.read_text().replace("TimeoutStartSec=15", f"TimeoutStartSec={timeout}"))
                result = subprocess.run(["awk", awk, unit], capture_output=True)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()

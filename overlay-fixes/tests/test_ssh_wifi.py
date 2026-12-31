"""tb330xu-ssh-wifi with recorded iptables commands. The rules themselves were tried on the tablet's kernel in QEMU."""
import configparser
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[2]
TOOL = PROJECT / "overlay-pro/usr/local/sbin/tb330xu-ssh-wifi"
UNIT = PROJECT / "overlay-pro/etc/systemd/system/tb330xu-ssh-firewall.service"
FAMILIES = ("iptables-legacy", "ip6tables-legacy")
CLOSED = [":TB330XU-SSH - [0:0]", "-A TB330XU-SSH -i lo -j RETURN", "-A TB330XU-SSH -i usb0 -j RETURN",
          "-A TB330XU-SSH -p tcp -j REJECT --reject-with tcp-reset"]
OPEN = CLOSED[:1]


class SshWifiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "bin").mkdir()
        for name in FAMILIES:
            # -C asks whether the jump is there, -I adds it
            self.tool(name, f'echo "{name} $*" >> {self.root}/calls\ncase "$*" in *" -C "*) test -e {self.root}/{name}.jump ;; '
                            f'*" -I "*) touch {self.root}/{name}.jump ;; esac')
            self.tool(name + "-restore", f"cat > {self.root}/{name}.rules")

    def tool(self, name, body):
        path = self.root / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def run_tool(self, *args, expected=0):
        text = TOOL.read_text().replace("/etc/tb330xu", f"{self.root}/etc").replace("/usr/sbin/", f"{self.root}/bin/")
        text = text.replace("[[ $EUID -eq 0 ]]", "[[ -n root ]]")
        result = subprocess.run(["bash", "-c", text, "tb330xu-ssh-wifi", *args], text=True, capture_output=True,
                                env={**os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}"})
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def rules(self):
        found = []
        for name in FAMILIES:
            lines = (self.root / f"{name}.rules").read_text().splitlines()
            self.assertEqual((lines[0], lines[-1]), ("*filter", "COMMIT"))
            found.append(lines[1:-1])
        self.assertEqual(found[0], found[1])
        return found[0]

    def test_closed_by_default_for_ipv4_and_ipv6(self):
        self.run_tool("apply")
        self.assertEqual(self.rules(), CLOSED)
        self.run_tool("apply")
        calls = (self.root / "calls").read_text().splitlines()
        for name in FAMILIES:
            self.assertEqual(len([c for c in calls if c.startswith(name + " ") and " -I " in c]), 1, "one jump, however often it runs")
            self.assertTrue(any("INPUT" in c and "--dport 22" in c and "TB330XU-SSH" in c for c in calls if c.startswith(name + " ")))

    def test_on_and_off_last_beyond_a_reboot(self):
        self.assertIn("USB", self.run_tool("status"))
        self.assertIn("Wi-Fi", self.run_tool("on"))
        self.assertEqual(self.rules(), OPEN)
        self.run_tool("apply")                  # the next boot
        self.assertEqual(self.rules(), OPEN)
        self.assertIn("Wi-Fi", self.run_tool("status"))
        self.run_tool("off")
        self.assertEqual(self.rules(), CLOSED)
        self.run_tool("apply")
        self.assertEqual(self.rules(), CLOSED)

    def test_a_failure_is_reported_but_the_other_family_is_still_closed(self):
        self.tool("iptables-legacy-restore", "exit 1")
        self.assertIn("iptables-legacy", self.run_tool("apply", expected=1))
        self.assertEqual((self.root / "ip6tables-legacy.rules").read_text().splitlines()[1:-1], CLOSED)

    def test_unknown_command(self):
        self.run_tool("maybe", expected=2)
        self.assertFalse((self.root / "calls").exists())

    def test_the_rules_are_there_before_the_network(self):
        unit = UNIT.read_text().splitlines()
        before = next(line for line in unit if line.startswith("Before=")).split("=")[1].split()
        self.assertLessEqual({"network-pre.target", "ssh.service", "ssh.socket"}, set(before))
        self.assertIn("Wants=network-pre.target", unit)
        self.assertIn("ExecStart=/usr/local/sbin/tb330xu-ssh-wifi apply", unit)
        self.assertNotIn("ExecStart=-", UNIT.read_text())

    def test_both_ssh_entry_points_require_successful_firewall_startup(self):
        for unit in ("ssh.service", "ssh.socket"):
            with self.subTest(unit=unit):
                config = configparser.ConfigParser()
                self.assertTrue(config.read((UNIT.parent / f"{unit}.d").glob("*.conf")))
                for key in ("Requires", "After"):
                    self.assertIn(UNIT.name, config["Unit"][key].split())


if __name__ == "__main__":
    unittest.main()

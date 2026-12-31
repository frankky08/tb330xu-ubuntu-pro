"""tb330xu-ssh-wifi with recorded iptables commands. The rules themselves were tried on the tablet's kernel in QEMU."""
import configparser
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[2]
TOOL = PROJECT / "overlay-pro/usr/local/sbin/tb330xu-ssh-wifi"
UNIT = PROJECT / "overlay-pro/etc/systemd/system/tb330xu-ssh-firewall.service"
FAMILIES = ("iptables-legacy", "ip6tables-legacy")
JUMP = "-A INPUT -p tcp -m tcp --dport 22 -j TB330XU-SSH"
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
            # Model -S using the legacy syntax seen in scripts/test-rootfs-qemu.sh.
            self.tool(name, f"""
echo "{name} $*" >> {self.root}/calls
cd {self.root} || exit 1
case "$*" in
    "-w 5 -C INPUT -p tcp --dport 22 -j TB330XU-SSH") grep -Fxq -- "{JUMP}" {name}.jump ;;
    "-w 5 -I INPUT -p tcp --dport 22 -j TB330XU-SSH") echo "{JUMP}" > {name}.jump ;;
    "-w 5 -S")
        echo "-P INPUT ACCEPT"
        if test -f {name}.rules; then echo "-N TB330XU-SSH"; fi
        if test -f {name}.jump; then cat {name}.jump; fi
        if test -f {name}.rules; then grep '^-A ' {name}.rules || :; fi ;;
    *) exit 2 ;;
esac""")
            self.tool(name + "-restore", f"cat > {self.root}/{name}.rules")

    def tool(self, name, body):
        path = self.root / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def run_tool(self, *args, expected=0):
        text = TOOL.read_text().replace("/etc/tb330xu", f"{self.root}/etc").replace("/usr/sbin/", f"{self.root}/bin/")
        text = text.replace("/run/tb330xu-ssh-wifi.lock", f"{self.root}/ssh.lock")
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
        self.run_tool("apply")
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

    def test_concurrent_writers_cannot_change_the_flag_or_rules(self):
        with (self.root / "ssh.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for command in ("on", "off", "apply"):
                with self.subTest(command=command):
                    self.run_tool(command, expected=1)
                    self.assertFalse((self.root / "etc/ssh-wifi").exists())
                    self.assertFalse((self.root / "calls").exists())

    def test_failed_off_keeps_the_flag_and_reports_partial_closure(self):
        self.run_tool("on")
        self.tool("ip6tables-legacy-restore", "exit 1")
        self.assertIn("ip6tables-legacy", self.run_tool("off", expected=1))
        self.assertTrue((self.root / "etc/ssh-wifi").exists())
        self.assertIn("iptables-legacy", self.run_tool("status", expected=1))

    def test_off_verifies_the_restriction_before_removing_the_flag(self):
        self.run_tool("on")
        self.tool("iptables-legacy-restore", "cat >/dev/null")
        self.assertIn("iptables-legacy", self.run_tool("off", expected=1))
        self.assertTrue((self.root / "etc/ssh-wifi").exists())

    def test_status_reports_missing_rules_in_both_families(self):
        output = self.run_tool("status", expected=1)
        for name in FAMILIES:
            self.assertIn(name, output)
        self.assertIn("mismatch", output)
        self.assertIn("over USB only", output)  # configured mode on an unbooted image

    def test_status_checks_the_first_input_jump_and_the_whole_chain(self):
        self.run_tool("apply")
        jump = self.root / "ip6tables-legacy.jump"
        for bad in ("", JUMP.replace("22", "2222"), "-A INPUT -j ACCEPT\n" + JUMP):
            with self.subTest(jump=bad):
                jump.write_text(bad + "\n")
                output = self.run_tool("status", expected=1)
                self.assertIn("ip6tables-legacy", output)
                self.assertIn("INPUT", output)
        jump.write_text(JUMP + "\n-A INPUT -i lo -j ACCEPT\n")
        chain = self.root / "iptables-legacy.rules"
        original = chain.read_text()
        for bad in (OPEN, CLOSED[:-1], OPEN + ["-A TB330XU-SSH -i wlan0 -j RETURN"] + CLOSED[1:]):
            with self.subTest(rules=bad):
                chain.write_text("\n".join(bad) + "\n")
                output = self.run_tool("status", expected=1)
                self.assertIn("iptables-legacy", output)
                self.assertIn("TB330XU-SSH", output)
                self.assertEqual(chain.read_text(), "\n".join(bad) + "\n")
        chain.write_text(original)
        self.assertIn("USB", self.run_tool("status"))

    def test_status_requires_a_chain_even_if_the_flag_is_on(self):
        self.run_tool("on")
        (self.root / "ip6tables-legacy.rules").unlink()
        self.assertIn("ip6tables-legacy", self.run_tool("status", expected=1))

    def test_status_fails_when_the_live_rules_cannot_be_read(self):
        self.run_tool("apply")
        self.tool("iptables-legacy", "exit 4")
        self.assertIn("iptables-legacy", self.run_tool("status", expected=1))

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

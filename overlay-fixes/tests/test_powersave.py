"""Exercise the CPU limit writer against policy files in a private directory."""
from pathlib import Path
import runpy
import tempfile
import unittest


class PowerSaveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        script = Path(__file__).resolve().parents[1] / "usr/local/sbin/tb330xu-powersave"
        self.Limits = runpy.run_path(str(script))["Limits"]
        self.Limits.__init__.__globals__.update(
            CPUFREQ=root, BACKLIGHT=root, BASELINE=root / "baseline.json",
        )
        self.guard = {"LEVELS": [(0, None, None), (48, 774000, 850000)],
                      "battery_temp_c": lambda: 30, "HYST_C": 1.5,
                      "PPM_TEMP": root / "ppm_temp"}
        policy = root / "policy6"
        policy.mkdir()
        self.cap = policy / "scaling_max_freq"
        self.cap.write_text("2000000\n")
        (policy / "cpuinfo_min_freq").write_text("850000\n")
        backlight = root / "tb330fu_bl"
        backlight.mkdir()
        (backlight / "bl_power").write_text("0\n")
        self.Limits(self.guard).apply(off=True)
        self.assertEqual(int(self.cap.read_text()), 850000)

    def test_resume_after_restart(self):
        self.Limits(self.guard).apply(off=False)
        self.assertEqual(int(self.cap.read_text()), 2000000)

    def test_restart_with_pending_resume(self):
        limits = self.Limits(self.guard)
        limits.remember("policy6", 2000000, 850000, 2000000)
        self.cap.write_text("2000000\n")
        restarted = self.Limits(self.guard)
        restarted.apply(off=False)
        self.assertEqual(restarted.saved["policy6"], {"baseline": 2000000, "last": 2000000})

    def test_existing_external_cap(self):
        self.cap.write_text("1710000\n")
        self.Limits(self.guard).apply(off=False)
        self.assertEqual(int(self.cap.read_text()), 1710000)

    def test_external_cap_between_write_and_readback(self):
        writes = []
        cap = self.cap

        class PolicyPath(type(cap)):
            def write_text(self, data):
                count = super().write_text(data)
                writes.append(int(data))
                if len(writes) == 1:
                    # External controller runs after the write, before the readback.
                    cap.write_text("1710000\n")
                return count

        self.Limits.__init__.__globals__["CPUFREQ"] = PolicyPath(self.cap.parents[1])
        limits = self.Limits(self.guard)
        limits.apply(off=False)
        record = limits.saved["policy6"]
        limits.apply(off=False)
        self.Limits(self.guard).apply(off=False)
        self.assertEqual(writes, [2000000])
        self.assertEqual(int(self.cap.read_text()), 1710000)
        self.assertEqual(record, {"baseline": 1710000, "last": 2000000})
        self.assertEqual(self.Limits(self.guard).saved["policy6"], record)

        # A later release can equal our last request before the lower readback.
        self.cap.write_text("2000000\n")
        self.Limits(self.guard).apply(off=False)
        self.assertEqual(int(self.cap.read_text()), 2000000)
        self.assertEqual(writes, [2000000])

    def test_external_cap_released_across_restart(self):
        limits = self.Limits(self.guard)
        self.cap.write_text("1710000\n")
        limits.apply(off=False)
        limits.apply(off=True)
        self.assertEqual(int(self.cap.read_text()), 850000)
        self.Limits(self.guard).apply(off=False)
        self.assertEqual(int(self.cap.read_text()), 1710000)
        self.cap.write_text("2000000\n")
        limits = self.Limits(self.guard)
        limits.apply(off=False)
        self.assertEqual(int(self.cap.read_text()), 2000000)
        limits.apply(off=True)
        self.Limits(self.guard).apply(off=False)
        self.assertEqual(int(self.cap.read_text()), 2000000)

    def test_external_release_while_hot(self):
        limits = self.Limits(self.guard)
        self.cap.write_text("1710000\n")
        limits.apply(off=False)
        self.guard["battery_temp_c"] = lambda: 50
        self.cap.write_text("2000000\n")
        limits.apply(off=False)
        self.assertEqual(int(self.cap.read_text()), 850000)
        self.guard["battery_temp_c"] = lambda: 30
        self.Limits(self.guard).apply(off=False)
        self.assertEqual(int(self.cap.read_text()), 2000000)

    def test_unknown_backlight_uses_thermal_limit_only(self):
        limits = self.Limits(self.guard)
        node = self.cap.parents[1] / "tb330fu_bl/bl_power"
        node.unlink()
        with self.assertLogs(level="INFO") as log:
            limits.apply(off=None)
            limits.apply(off=None)
            self.assertEqual(int(self.cap.read_text()), 2000000)
            self.guard["battery_temp_c"] = lambda: 50
            limits.apply(off=None)
            self.assertEqual(int(self.cap.read_text()), 850000)
            self.guard["battery_temp_c"] = lambda: 30
            node.write_text("4\n")
            limits.apply(off=True)
            self.assertEqual(int(self.cap.read_text()), 850000)
            node.write_text("0\n")
            limits.apply(off=False)
            self.assertEqual(int(self.cap.read_text()), 2000000)
        self.assertEqual(len(log.output), 3)
        self.assertIn("backlight unknown", log.output[0])

    def test_backlight_reappears_off_before_raise(self):
        limits = self.Limits(self.guard)
        node = self.cap.parents[1] / "tb330fu_bl/bl_power"
        node.write_text("4\n")
        limits.apply(off=None)
        self.assertEqual(int(self.cap.read_text()), 850000)
        node.write_text("")
        limits.apply(off=None)
        self.assertEqual(int(self.cap.read_text()), 2000000)

    def test_unknown_backlight_and_temperature_do_not_raise(self):
        (self.cap.parents[1] / "tb330fu_bl/bl_power").unlink()
        self.guard["battery_temp_c"] = lambda: None
        self.Limits(self.guard).apply(off=None)
        self.assertEqual(int(self.cap.read_text()), 850000)

    def test_drm_mode_defaults(self):
        backlight_order = self.Limits.__init__.__globals__["backlight_order"]
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "defaults"
            with self.assertRaises(SystemExit):
                backlight_order(cfg)
            cfg.write_text("TB_USER=ubuntu\nTB_DRM_MODE=simpledrm\n")
            self.assertEqual(backlight_order(cfg), ("tb330fu_bl", "lcd-backlight"))
            cfg.write_text("TB_USER=ubuntu\nTB_DRM_MODE=mdrm\n")
            self.assertEqual(backlight_order(cfg), ("lcd-backlight", "tb330fu_bl"))
            for bad in (
                "TB_USER=ubuntu\n",
                "TB_USER=ubuntu\nTB_DRM_MODE=\n",
                "TB_DRM_MODE=\nTB_DRM_MODE=mdrm\n",
                "TB_DRM_MODE=mdrm\nTB_DRM_MODE=\n",
                "TB_DRM_MODE=mdrm\nTB_DRM_MODE=simpledrm\n",
                "TB_DRM_MODE=mdrm\nTB_DRM_MODE=mdrm\n",
                "TB_DRM_MODE=bogus\n",
            ):
                with self.subTest(bad=bad):
                    cfg.write_text(bad)
                    with self.assertRaises(SystemExit):
                        backlight_order(cfg)


if __name__ == "__main__":
    unittest.main()

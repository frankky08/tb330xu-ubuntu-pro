"""Run only the config validation from patched XU/FU helpers, before any system changes."""
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path


def check_defaults(xu):
    cases = 0
    fu = xu / "tb330fu-ubuntu"
    with tempfile.TemporaryDirectory() as temp:
        defaults = Path(temp) / "defaults"
        for file, shell in (("scripts/tb330fu-postinstall.sh", "bash"),
                            ("overlay/usr/lib/systemd/system-sleep/90-tb330-resume", "sh")):
            text = (xu / file).read_text()
            start = text.index("fail() {")
            end = text.index("entry=$(getent", start)
            validation = text[start:end].replace("/etc/default/tb330xu", '"$1"')
            for key, value in (("TB_USER", "tester"), ("TB_DRM_MODE", "simpledrm")):
                valid = ["TB_USER=tester", "TB_DRM_MODE=simpledrm"]
                other = [line for line in valid if not line.startswith(key + "=")]
                for lines, code in [(valid, 0), (other, 1), ([key + "="] + valid, 1),
                                    (valid + [key + "="], 1), (valid + [key + "=" + value], 1)]:
                    defaults.write_text("\n".join(lines) + "\n")
                    result = subprocess.run([shell, "-ec", validation, shell, defaults], capture_output=True)
                    if result.returncode != code:
                        sys.exit(f"{file}: {lines} returned {result.returncode}, expected {code}")
                    cases += 1

        drm_cases = [
            (["TB_USER=tester", "TB_DRM_MODE=simpledrm"], 0),
            (["TB_USER=tester", "TB_DRM_MODE=mdrm"], 0),
            (["TB_USER=tester"], 1),
            (["TB_USER=tester", "TB_DRM_MODE="], 1),
            (["TB_DRM_MODE=", "TB_DRM_MODE=simpledrm"], 1),
            (["TB_DRM_MODE=mdrm", "TB_DRM_MODE="], 1),
            (["TB_DRM_MODE=mdrm", "TB_DRM_MODE=simpledrm"], 1),
            (["TB_DRM_MODE=mdrm", "TB_DRM_MODE=mdrm"], 1),
            (["TB_DRM_MODE=invalid"], 1),
        ]

        # Shell helpers: tb330fu-gpu.sh and tb330xu-hw-extras.sh
        gpu_text = (fu / "rootfs/overlay/usr/libexec/tb330fu-gpu.sh").read_text()
        gpu_val = gpu_text[gpu_text.index("config=/etc/default/tb330xu"):gpu_text.index('mkdir -p "$D"')]
        gpu_val = 'K() { echo "$*" >&2; }\n' + gpu_val.replace("/etc/default/tb330xu", '"$1"')
        hw_text = (xu / "overlay/usr/libexec/tb330xu-hw-extras.sh").read_text()
        hw_start = hw_text.index("TB_DRM_MODE=$(")
        hw_end = hw_text.index("\nesac", hw_start) + len("\nesac")
        hw_val = (
            'fail() { echo "$*" >&2; exit 1; }\nload_module() { :; }\nM=/tmp\n'
            + hw_text[hw_start:hw_end].replace("/etc/default/tb330xu", '"$1"')
        )
        for label, shell, snippet in (("tb330fu-gpu.sh", "sh", gpu_val),
                                      ("tb330xu-hw-extras.sh", "bash", hw_val)):
            for lines, code in drm_cases:
                defaults.write_text("\n".join(lines) + "\n")
                result = subprocess.run([shell, "-c", snippet, shell, defaults], capture_output=True)
                if result.returncode != code:
                    sys.exit(f"{label}: {lines} returned {result.returncode}, expected {code}")
                cases += 1

        # Python helpers: tb330xu-powersave, tb330fu-touchd, tb330fu-keysd
        powersave_fn = runpy.run_path(str(xu / "overlay/usr/local/sbin/tb330xu-powersave"))["backlight_order"]
        touchd_text = (fu / "rootfs/overlay/usr/local/sbin/tb330fu-touchd").read_text()
        touchd_src = ("from pathlib import Path\nimport sys\n"
                      + touchd_text[touchd_text.index("DEFAULTS ="):touchd_text.index("BACKLIGHT_NAMES =")])
        touchd_ns = {}
        exec(touchd_src, touchd_ns)
        touchd_fn = touchd_ns["backlight_order"]
        keysd_text = (fu / "rootfs/overlay/usr/local/sbin/tb330fu-keysd").read_text()
        keysd_snippet = (
            "from pathlib import Path\nimport sys\n"
            "config = Path(sys.argv[1]).read_text().splitlines()\n"
            + keysd_text[keysd_text.index("modes = ["):keysd_text.index("MUTTER =")]
        )
        for label, fn in (("tb330xu-powersave", powersave_fn), ("tb330fu-touchd", touchd_fn)):
            for lines, code in drm_cases:
                defaults.write_text("\n".join(lines) + "\n")
                try:
                    order = fn(defaults)
                    rc = 0
                except SystemExit:
                    order = None
                    rc = 1
                if rc != code:
                    sys.exit(f"{label}: {lines} returned {rc}, expected {code}")
                if code == 0:
                    expected_order = (("lcd-backlight", "tb330fu_bl")
                                      if "TB_DRM_MODE=mdrm" in lines else ("tb330fu_bl", "lcd-backlight"))
                    if order != expected_order:
                        sys.exit(f"{label}: {lines} gave {order}, expected {expected_order}")
                cases += 1
        for lines, code in drm_cases:
            defaults.write_text("\n".join(lines) + "\n")
            result = subprocess.run([sys.executable, "-c", keysd_snippet, str(defaults)], capture_output=True)
            if result.returncode != code:
                sys.exit(f"tb330fu-keysd: {lines} returned {result.returncode}, expected {code}")
            cases += 1
    print(f"PASS {cases} account and DRM config cases")


if __name__ == "__main__":
    check_defaults(Path(sys.argv[1]))

#!/usr/bin/env python3
"""shell-test.py typing|fallback|broken: drive the installed keyboard in a real, headless GNOME Shell 46.

Not run by CI. Needs GNOME Shell 46, GTK 4, the extension as installed by unpack_gjs_osk with compiled schemas, and the dconf
defaults of overlay-pro. Use an account or container without other GNOME settings:
    dbus-run-session -- python3 shell-test.py typing
"broken" expects an extension directory whose physicalLayouts.json cannot be parsed."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

from gi.repository import Gio, GLib

UUID = "gjsosk@vishram1123.com"
EXT = f"Main.extensionManager.lookup('{UUID}')"
OBJ = f"{EXT}.stateObj"
TMP = Path(tempfile.mkdtemp(prefix="osk-test."))
CLIENT = """
import sys, gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk
def activate(app):
    win = Gtk.ApplicationWindow(application=app, title="client")
    view = Gtk.TextView()
    win.set_child(view)
    buf = view.get_buffer()
    buf.connect("changed", lambda *_: open(sys.argv[1] + "/text", "w").write(buf.props.text))
    keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    def pressed(_, value, code, state):
        ctrl = "Ctrl+" if state & Gdk.ModifierType.CONTROL_MASK else ""
        open(sys.argv[1] + "/keys", "a").write(ctrl + Gdk.keyval_name(value) + chr(10))
    keys.connect("key-pressed", pressed)
    view.add_controller(keys)
    win.maximize()
    win.present()
app = Gtk.Application(application_id="org.example.OskTest")
app.connect("activate", activate)
app.run()
"""
results = []


def check(name, got, want=True):
    results.append(got == want)
    print(f"PASS {name}" if got == want else f"FAIL {name}: got {got!r}, want {want!r}", flush=True)


class Shell:
    def start(self):
        self.process = subprocess.Popen(
            ["gnome-shell", "--headless", "--wayland", "--no-x11", "--unsafe-mode", "--virtual-monitor", "1280x800"],
            stdout=open(TMP / "log", "a"), stderr=subprocess.STDOUT)
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        end = time.monotonic() + 25
        while time.monotonic() < end and self.process.poll() is None:
            try:
                if self.js("Main.layoutManager._startingUp") is False:
                    time.sleep(1)
                    return
            except GLib.Error:
                pass
            time.sleep(.3)
        sys.exit(f"GNOME Shell did not start, see {TMP}/log")

    def js(self, code):
        ok, value = self.bus.call_sync("org.gnome.Shell", "/org/gnome/Shell", "org.gnome.Shell", "Eval",
                                       GLib.Variant("(s)", (code,)), None, 0, 8000, None).unpack()
        if not ok:
            raise RuntimeError(f"{value} in {code}")
        return json.loads(value) if value else None

    def until(self, code, want=True, seconds=6):
        end = time.monotonic() + seconds
        while (got := self.js(code)) != want and time.monotonic() < end:
            time.sleep(.1)
        return got

    def crash(self):
        self.process.send_signal(signal.SIGKILL)
        self.process.wait()


def typing(shell):
    env = {**os.environ, "WAYLAND_DISPLAY": "wayland-0", "GDK_BACKEND": "wayland", "GTK_A11Y": "none", "GSK_RENDERER": "cairo"}
    client = subprocess.Popen([sys.executable, "-c", CLIENT, TMP], env=env, stderr=subprocess.DEVNULL)
    shell.until("global.get_window_actors().length", 1, 10)
    shell.js("Main.overview.hide()")
    check("the test window has the focus", shell.until("global.display.focus_window?.title", "client"), "client")
    shell.js("""globalThis.Clutter = imports.gi.Clutter; globalThis.now = () => imports.gi.GLib.get_monotonic_time();
        globalThis.touch = Clutter.get_default_backend().get_default_seat()
            .create_virtual_device(Clutter.InputDeviceType.TOUCHSCREEN_DEVICE);
        globalThis.centre = key => { const [x, y] = key.get_transformed_position(), [w, h] = key.get_transformed_size();
            return [x + w / 2, y + h / 2]; }; 1""")
    text = lambda: time.sleep(.3) or (TMP / "text").read_text()
    window_end = "(() => { const r = global.display.focus_window.get_frame_rect(); return r.y + r.height; })()"
    find = f"{OBJ}.Keyboard.keys.find"
    down = lambda slot, code: shell.js(f"touch.notify_touch_down(now(), {slot}, ...centre({find}(k => k.char?.code == {code})))")
    up = lambda slot: shell.js(f"touch.notify_touch_up(now(), {slot})")

    def tap(*codes):
        for code in codes:
            down(0, code)
            time.sleep(.03)
            up(0)
            time.sleep(.08)

    def tap_language():
        shell.js(f"touch.notify_touch_down(now(), 0, ...centre({find}(k => k.has_style_class_name('lang_btn'))))")
        time.sleep(.05)
        up(0)
        time.sleep(1.2)
        return shell.js("Main.panel.statusArea.keyboard._inputSourceManager.currentSource.id")

    shell.js("touch.notify_touch_down(now(), 0, 300, 200)")
    time.sleep(.05)
    up(0)
    check("a tap into a text field opens the keyboard", shell.until(f"{OBJ}.Keyboard.opened"))
    time.sleep(.5)
    x, y, width, height = shell.js(f"""(() => {{ const b = {OBJ}.Keyboard.box;
        return [...b.get_transformed_position(), ...b.get_transformed_size()].map(Math.round); }})()""")
    check("it has the full width", (x, width), (0, 1280))
    check("it takes at most 32% of the height", height <= 256)
    check("it sits on the bottom edge", y + height, 800)
    check("windows end above it", shell.js(window_end), y)
    tap(30, 48, 2, 11)
    check("keys reach the window", text(), "ab10")
    for slot, code in enumerate((16, 17, 18)):
        down(slot, code)
    for slot in range(3):
        up(slot)
    check("overlapping touches keep their order", text(), "ab10qwe")
    shell.js(f"""[31, 32, 33].forEach((code, i) => touch.notify_touch_down(now(), i, ...centre({find}(k => k.char?.code == code))));
        [0, 1, 2].forEach(i => touch.notify_touch_up(now(), i))""")
    check("keys that lift in one frame all arrive", text(), "ab10qwesdf")
    tap(42, 20, 20)
    check("Shift counts for one key", text(), "ab10qwesdfTt")
    (TMP / "keys").write_text("")
    tap(29, 46, 105, 1, 106)
    time.sleep(.3)
    check("Ctrl, arrows and Esc", (TMP / "keys").read_text().split(), ["Control_L", "Ctrl+c", "Left", "Escape", "Right"])
    check("the language key switches to Thai", tap_language(), "th")
    check("the keyboard stays open", shell.js(f"{OBJ}.Keyboard.opened"))
    tap(30, 16)
    check("Thai letters", text(), "ab10qwesdfTtฟๆ")
    check("the language key switches back", tap_language(), "us")
    shell.js(f"{OBJ}._closeKeyboard()")
    check("windows get the room back", shell.until(window_end, 800), 800)
    client.kill()


def fallback(shell):
    stock = "!!Main.keyboard._keyboard"

    def lock():
        shell.js("Main.sessionMode.pushMode('unlock-dialog')")
        time.sleep(.8)
        got = shell.js(stock)
        shell.js("Main.sessionMode.popMode('unlock-dialog')")
        return got

    check("the stock keyboard is off", shell.until(stock, False), False)
    check("its setting stays on", subprocess.run(
        ["gsettings", "get", "org.gnome.desktop.a11y.applications", "screen-keyboard-enabled"],
        capture_output=True, text=True).stdout.strip(), "true")
    check("the lock screen has the stock keyboard", lock())
    check("the extension is back after unlocking", shell.until(f"!!{OBJ}?.Keyboard && !{stock}"))
    shell.crash()
    shell.start()
    check("the extension is back after a crash", shell.until(f"!!{OBJ}?.Keyboard && !{stock}"))
    check("the lock screen has the stock keyboard after a crash", lock())
    subprocess.run(["gnome-extensions", "disable", UUID], check=True)
    check("the stock keyboard returns with the extension off", shell.until(stock))
    subprocess.run(["gnome-extensions", "enable", UUID], check=True)
    check("and goes with the extension on", shell.until(stock, False), False)


def main():
    part = sys.argv[1]
    shell = Shell()
    shell.start()
    if part == "broken":
        check("a keyboard that cannot be built leaves the stock one", shell.js(f"[!!{OBJ}?.Keyboard, !!Main.keyboard._keyboard]"),
              [False, True])
    else:
        check("the keyboard is built", shell.until(f"!!{OBJ}?.Keyboard"))
        {"typing": typing, "fallback": fallback}[part](shell)
        shell.process.terminate()
        shell.process.wait(10)
        errors = [line for line in (TMP / "log").read_text().splitlines()
                  if "JS ERROR" in line or "GJS-OSK" in line or "already disposed" in line]
        check("no script errors", errors, [])
    print(f"{sum(results)} of {len(results)} passed")
    sys.exit(not all(results))


if __name__ == "__main__":
    main()

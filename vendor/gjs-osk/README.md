# GJS OSK

On-screen keyboard for the GNOME desktop, https://github.com/Vishram1123/gjs-osk, GPL-3.0 (`LICENSE`).

- `gjsosk-bc1bddf.zip`: the release asset built from commit `bc1bddfda96c8811c105f7475e4afcf78bb85352`, unchanged. Upstream has
  only one rolling release whose link disappears with the next push, so the file is kept here.
- `tb330xu.patch`: our changes, plus upstream pull request #180 (safe `disable()` and `destroy()`).
- `shell-test.py`: drives the installed keyboard in a headless GNOME Shell 46. CI does not run it.

`unpack_gjs_osk` in `scripts/apply-tb330xu-pro-layer.sh` checks the archive, applies the patch and installs the result for all
users. The defaults are in `overlay-pro/etc/dconf/db/local.d/04-tb330xu-osk`.

What the patch changes, and why:

- GNOME 46 has no `ClutterActor.context`; without this the keyboard is never built although `metadata.json` lists 46.
- `screen-keyboard-enabled` is not written any more. After a crash or power loss the value `false` would stay behind and the
  lock screen would have no keyboard. The stock keyboard is hidden inside the shell process, and only once ours exists.
- Two keys released in the same frame are both sent; the second one used to be dropped.
- No animations, because simpledrm copies every frame with the CPU.
- A language key, and the layout "Tablet US" (index 10): Esc, number row, Ctrl, Alt, arrows, 16 columns, no F row.
- Key data for `us` and `th` is unpacked at build time; other layouts are still unpacked to `~/.cache/gjs-osk`.

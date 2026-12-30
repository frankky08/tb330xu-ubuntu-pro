#!/bin/bash
# Both modem and HAL use this layout. Keep Ubuntu's /vendor/firmware visible.
set -euo pipefail
exec 9>/run/tb330xu-android-layout.lock
flock 9

slot=${1:-}
[[ $slot == _a || $slot == _b ]] || { echo "Invalid Android slot" >&2; exit 1; }
system=/mnt/android/system$slot/system
vendor=/mnt/android/vendor$slot

bind_path() {
    local source=$1 target=$2
    if [[ -L "$target" || "$(realpath -m "$target")" != "$target" ]]; then
        echo "Refusing to bind onto symlink path: $target" >&2
        return 1
    fi
    if mountpoint -q "$target"; then
        [[ "$source" -ef "$target" ]] || {
            echo "Unexpected mount at $target" >&2
            return 1
        }
        return
    fi
    if [[ -d "$source" ]]; then
        mkdir -p "$target"
    else
        [[ -f "$source" ]] || { echo "Missing $source" >&2; return 1; }
        mkdir -p "$(dirname "$target")"
        if [[ ! -e "$target" ]]; then
            (set -o noclobber; : > "$target")
        fi
        [[ -f "$target" && ! -s "$target" ]] || {
            echo "Refusing to cover existing file $target" >&2
            return 1
        }
    fi
    mount --bind "$source" "$target"
}

bind_path "$system/lib64" /system/lib64
bind_path "$system/bin/bootstrap/linker64" /system/bin/linker64
for name in etc framework system_ext; do
    [[ ! -d "$system/$name" ]] || bind_path "$system/$name" "/system/$name"
done
[[ ! -d "$system/system_ext" ]] || bind_path "$system/system_ext" /system_ext
bind_path "$vendor/bin" /vendor/bin
bind_path "$vendor/lib64" /vendor/lib64
for name in etc lib odm overlay; do
    [[ ! -d "$vendor/$name" ]] || bind_path "$vendor/$name" "/vendor/$name"
done

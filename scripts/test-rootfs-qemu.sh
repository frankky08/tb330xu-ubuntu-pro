#!/usr/bin/env bash
# Run as root on a Linux host with loop devices and ARM64 binfmt on x86_64.
set -euo pipefail

usage() {
    printf 'Usage: %s <rootfs.ext4> [--layer1-only] [--work-dir DIR] [--kernel FILE --initrd FILE]\n' "$0"
}
die() { echo "FAIL: $*" >&2; exit 1; }

image=
kernel=
initrd=
layer1_only=0
work_dir=${TMPDIR:-/tmp}
while (( $# )); do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --layer1-only) layer1_only=1; shift ;;
        --work-dir|--kernel|--initrd)
            (( $# >= 2 )) || die "Missing value for $1"
            case "$1" in
                --work-dir) work_dir=$2 ;;
                --kernel) kernel=$2 ;;
                --initrd) initrd=$2 ;;
            esac
            shift 2 ;;
        -*) usage >&2; die "Unknown option $1" ;;
        *) [[ -z "$image" ]] || die "Only one ext4 image is supported"
           image=$1; shift ;;
    esac
done
[[ -n "$image" && -f "$image" && -r "$image" ]] || die "Provide a readable rootfs.ext4 file"
[[ -n "$kernel" && -n "$initrd" || -z "$kernel" && -z "$initrd" ]] ||
    die "--kernel and --initrd must be supplied together"
if [[ -n "$kernel" ]]; then
    [[ -f "$kernel" && -s "$kernel" && -f "$initrd" && -s "$initrd" ]] || die "Missing or empty kernel/initrd"
    kernel=$(realpath -- "$kernel")
    initrd=$(realpath -- "$initrd")
fi
(( EUID == 0 )) || die "Root is required for the loop mount and chroot"
if [[ "$(uname -m)" != aarch64 && "$(uname -m)" != arm64 ]]; then
    command -v qemu-aarch64-static >/dev/null || die "Install qemu-user-static and register qemu-aarch64 with binfmt_misc"
fi
if (( ! layer1_only )); then
    command -v qemu-system-aarch64 >/dev/null || die "Install qemu-system-arm"
fi

mkdir -p -- "$work_dir"
work_dir=$(realpath -- "$work_dir")
scratch=$(mktemp -d "$work_dir/tb330-qemu.XXXXXXXX")
root="$scratch/root"
disk="$scratch/rootfs.ext4"
log="$work_dir/${scratch##*/}.serial.log"
cleanup() {
    local status=$? path
    trap - EXIT
    for path in "$root/dev/pts" "$root/dev" "$root/tmp" "$root/run" "$root/sys" "$root/proc" "$root"; do
        if mountpoint -q -- "$path"; then
            if ! umount -- "$path" && ! umount -l -- "$path"; then
                echo "FAIL: Could not unmount $path; retained $scratch" >&2
                exit 1
            fi
        fi
    done
    rm -rf -- "$scratch" || { (( status )) || status=1; }
    if (( status )); then
        echo "FAIL: rootfs pre-flight (exit $status)" >&2
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -- "$root"
cp --reflink=auto --sparse=always -- "$image" "$disk"
mount -t ext4 -o loop,ro,noload -- "$disk" "$root"
[[ "$(chroot "$root" /usr/bin/dpkg --print-architecture)" == arm64 ]] ||
    die "ARM64 chroot unavailable; check the image architecture and host binfmt registration"

# Defaults match the native application set in the Pro layer. A project can
# supply its package names when testing an image built with a different set.
apps=${TB_QEMU_NATIVE_APPS:-firefox nautilus gnome-terminal gnome-software gnome-calculator file-roller gnome-system-monitor gnome-tweaks gnome-shell-extension-manager}
read -r -a packages <<< "$apps"
(( ${#packages[@]} == 9 )) || die "Expected nine native application package names"
mount -t proc -o ro,nosuid,nodev,noexec proc "$root/proc"
mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs "$root/tmp"
mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs "$root/run"
chroot "$root" /usr/bin/env TB_EXPECTED_DRM_MODE="${TB_DRM_MODE:-}" /bin/bash -s -- "${packages[@]}" <<'LAYER1'
set -euo pipefail
fail() { echo "FAIL Layer 1: $*" >&2; exit 1; }

defaults=/etc/default/tb330xu
read_default() {
    awk -F= -v key="$1" '$1 == key { n++; value=substr($0, length(key)+2) }
        END { if (n != 1) exit 1; print value }' "$defaults"
}
TB_USER=$(read_default TB_USER) || fail 'missing or ambiguous TB_USER'
TB_DRM_MODE=$(read_default TB_DRM_MODE) || fail 'missing or ambiguous TB_DRM_MODE'
[[ $TB_USER =~ ^[a-z_][a-z0-9_-]*$ && $TB_USER != root && $TB_USER != gdm ]] || fail 'invalid desktop account'
[[ $TB_DRM_MODE == simpledrm || $TB_DRM_MODE == mdrm ]] || fail 'invalid DRM mode'
[[ -z $TB_EXPECTED_DRM_MODE || $TB_DRM_MODE == "$TB_EXPECTED_DRM_MODE" ]] || fail 'rootfs/vendor_boot DRM mismatch'
export TB_USER TB_DRM_MODE

python3 - <<'ACCOUNT'
import configparser
import ctypes
import os
from pathlib import Path
import pwd
import re

user = os.environ["TB_USER"]
entry = pwd.getpwnam(user)
if entry.pw_uid == 0 or not Path(entry.pw_dir).is_dir():
    raise SystemExit("FAIL Layer 1: invalid desktop account")
gdm = configparser.ConfigParser(interpolation=None)
with open("/etc/gdm3/custom.conf") as stream:
    gdm.read_file(stream)
if (gdm.get("daemon", "AutomaticLoginEnable", fallback="").lower() != "false"
        or gdm.get("daemon", "TimedLoginEnable", fallback="false").lower() != "false"):
    raise SystemExit("FAIL Layer 1: GDM automatic login must be disabled")

with open("/etc/shadow", "rb") as shadow:
    records = [line.rstrip(b"\n").split(b":") for line in shadow if line.startswith(user.encode() + b":")]
if len(records) != 1 or len(records[0]) != 9 or not records[0][1]:
    raise SystemExit("FAIL Layer 1: missing, empty or malformed shadow entry")
stored = records[0][1]
locked = stored.startswith((b"!", b"*"))
helper = Path("/usr/local/sbin/tb330xu-first-login")
unit = Path("/etc/systemd/system/tb330xu-first-login.service")
if locked:
    flag = Path("/var/lib/tb330xu/first-login")
    if stored != b"!" or flag.is_symlink() or not flag.is_file() or flag.stat().st_size:
        raise SystemExit("FAIL Layer 1: first login requires an exact lock and an empty flag")
if locked or os.path.lexists(helper) or os.path.lexists(unit):
    if helper.is_symlink() or not helper.is_file() or not os.access(helper, os.X_OK):
        raise SystemExit("FAIL Layer 1: invalid first-login executable")
    link = unit.parent / "gdm.service.wants" / unit.name
    if unit.is_symlink() or not unit.is_file() or not link.is_symlink() or link.resolve() != unit:
        raise SystemExit("FAIL Layer 1: first login must be enabled for GDM")
if not locked:
    # Let the target libcrypt interpret salted yescrypt, SHA-512 and other
    # supported shadow formats. Never pass a password hash via argv or log it.
    if not re.fullmatch(rb"\$[a-zA-Z0-9]+\$[a-zA-Z0-9./$=,-]+\$[a-zA-Z0-9./]+", stored):
        raise SystemExit("FAIL Layer 1: malformed desktop password hash")
    crypt = ctypes.CDLL("libcrypt.so.1").crypt
    crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    crypt.restype = ctypes.c_char_p
    for forbidden in (b"ubuntu", b""):
        result = crypt(forbidden, stored)
        if (not result or result.startswith(b"*") or result == stored or len(result) != len(stored)
                or result.rsplit(b"$", 1)[0] != stored.rsplit(b"$", 1)[0]):
            raise SystemExit("FAIL Layer 1: default, empty or unsupported desktop password")
print("PASS Layer 1: desktop login policy")
ACCOUNT

locales=$(locale -a)
for name in th_TH en_US; do
    printf '%s\n' "$locales" | grep -Eix "$name\\.utf-?8" >/dev/null || fail "missing $name.UTF-8"
done
fonts=$(fc-list --format '%{family}\n')
printf '%s\n' "$fonts" | grep -Eix '(.*,)?Noto Sans Thai(,.*)?' >/dev/null || fail 'missing Noto Sans Thai'
printf '%s\n' "$fonts" | grep -Eix '(.*,)?Noto (Sans Thai Looped|Looped Thai)(,.*)?' >/dev/null ||
    fail 'missing Noto Looped Thai'
printf '%s\n' "$fonts" | grep -Eix '(.*,)?Noto Serif Thai(,.*)?' >/dev/null || fail 'missing Noto Serif Thai'
printf '%s\n' "$fonts" | grep -Eix '(.*,)?Ubuntu(,.*)?' >/dev/null || fail 'missing Ubuntu font'
printf '%s\n' "$fonts" | grep -Ei '(Garuda|Kinnari|Laksaman|Loma|Norasi|Purisa|Sawasdee|Tlwg|Umpush|Waree)' >/dev/null ||
    fail 'missing TLWG fonts'
printf '%s\n' "$fonts" | grep -Fi 'Noto Color Emoji' >/dev/null || fail 'missing Noto Color Emoji'
printf '%s\n' "$fonts" | grep -Eix '(.*,)?Sarabun(,.*)?' >/dev/null || fail 'missing Sarabun'
[[ "$(fc-match -f '%{family}' Sarabun)" == *Sarabun* ]] || fail 'Sarabun fallback'
[[ "$(dpkg-query -W -f='${db:Status-Status}' ibus-libthai)" == installed ]] ||
    fail 'missing ibus-libthai'
python3 - <<'IBUS'
import os
from pathlib import Path
import xml.etree.ElementTree as ET

try:
    component = ET.parse("/usr/share/ibus/component/libthai.xml").getroot()
except (OSError, ET.ParseError) as exc:
    raise SystemExit(f"FAIL Layer 1: invalid libthai.xml: {exc}")
if component.tag != "component" or not any(
        (name.text or "").strip() == "libthai" for name in component.findall("engines/engine/name")):
    raise SystemExit("FAIL Layer 1: missing IBus libthai engine registration")
engine = "/usr/libexec/ibus-engine-libthai"
command = component.findtext("exec", "").split()
if (len(component.findall("exec")) != 1 or command != [engine, "--ibus"]
        or not Path(engine).is_file() or not os.access(engine, os.X_OK)):
    raise SystemExit("FAIL Layer 1: invalid IBus libthai executable")
IBUS
zone=$(readlink /etc/localtime) || fail '/etc/localtime is not a link'
[[ -f $zone && "$zone" == "/usr/share/zoneinfo/$(cat /etc/timezone)" ]] || fail "/etc/timezone differs from $zone"
home=$(getent passwd "$TB_USER" | cut -d: -f6)
# BEGIN DESKTOP
osk=/usr/share/gnome-shell/extensions/gjsosk@vishram1123.com
[[ "$(dpkg-query -W -f='${Version}' gnome-shell)" == 46.* ]] || fail 'the GJS OSK patch is made for GNOME Shell 46'
[[ -s "$osk/extension.js" && -s "$osk/schemas/gschemas.compiled" && -s "$osk/keycodes/us.json" && -s "$osk/keycodes/th.json" ]] ||
    fail 'GJS OSK is incomplete'
[[ -z "$(find "$osk" ! \( -uid 0 -gid 0 \) -o -perm /022 | head -n 1)" ]] || fail 'GJS OSK must belong to root'
while read -r schema key want; do
    got=$(runuser -u "$TB_USER" -- env -i HOME="$home" USER="$TB_USER" PATH=/usr/bin:/bin LANG=C.UTF-8 DCONF_PROFILE=user \
        GSETTINGS_BACKEND=dconf GSETTINGS_SCHEMA_DIR="$osk/schemas" gsettings get "$schema" "$key") ||
        fail "cannot read $schema $key as $TB_USER"
    [[ "$got" == "$want" ]] || fail "$TB_USER gets $schema $key $got instead of $want"
done <<'DEFAULTS'
org.gnome.desktop.input-sources sources [('xkb', 'us'), ('xkb', 'th')]
org.gnome.desktop.a11y.applications screen-keyboard-enabled true
org.gnome.shell enabled-extensions ['gjsosk@vishram1123.com']
org.gnome.shell.extensions.gjsosk layout-landscape 10
org.gnome.shell.extensions.gjsosk landscape-width-percent 100
org.gnome.shell.extensions.gjsosk landscape-height-percent 30
org.gnome.shell.extensions.gjsosk enable-drag false
DEFAULTS
if command -v snap >/dev/null || [[ -e /usr/lib/snapd || -e /snap ]]; then fail 'snapd is installed'; fi
# END DESKTOP

declare -A seen=()
for package; do
    [[ -z "${seen[$package]:-}" ]] || fail "duplicate application package $package"
    seen[$package]=1
    state=$(dpkg-query -W -f='${Status}' "$package") || fail "missing package $package"
    [[ "$state" == 'install ok installed' ]] || fail "$package has state $state"
done
# Resolve the launcher itself and match the installed version to the Mozilla index.
browser=$(command -v firefox) || fail 'missing Firefox launcher'
[[ "$browser" == /usr/bin/firefox && -x "$browser" ]] || fail "unexpected launcher $browser"
target=$(readlink -e "$browser")
case "$target" in
    /usr/bin/firefox|/usr/lib/firefox/firefox|/usr/lib/firefox/firefox-bin) ;;
    *) fail "unexpected Firefox executable $target" ;;
esac
[[ "$(file -bL "$target")" == ELF*ARM\ aarch64* ]] || fail 'Firefox is not an ARM64 ELF'
for path in "$browser" "$target"; do
    [[ "$(dpkg-query -S "$path")" =~ ^firefox(:arm64)?: ]] || fail "Firefox does not own $path"
done
version=$(dpkg-query -W -f='${Version}' firefox)
[[ "$version" != *snap* ]] || fail 'Firefox snap transition package'
LC_ALL=C apt-cache madison firefox | awk -v v="$version" '
    $3 == v && $5 ~ /^https:\/\/packages\.mozilla\.org\/apt\/?$/ { found=1 }
    END { exit !found }
' || fail "Firefox $version is missing from the Mozilla APT index"

[[ -x /usr/sbin/gdm3 ]] || fail 'missing GDM3 executable'
dm=$(readlink -e /etc/systemd/system/display-manager.service) || fail 'broken display-manager link'
[[ "$dm" == /usr/lib/systemd/system/gdm.service || "$dm" == /usr/lib/systemd/system/gdm3.service ]] ||
    fail "unexpected display manager $dm"
grep -Eq '^ExecStart=/usr/sbin/gdm3([[:space:]]|$)' "$dm" || fail 'invalid GDM3 ExecStart'
systemctl --root=/ is-enabled --quiet display-manager.service || fail 'GDM3 unit is not enabled'
systemctl --root=/ is-enabled --quiet tb330fu-gpu.service || fail 'GPU service disabled'
[[ $(systemctl --root=/ get-default) == graphical.target ]] || fail 'default.target is not graphical.target'
graphical=/usr/lib/systemd/system/graphical.target
grep -Eq '^(Wants|Requires)=([^[:space:]]+[[:space:]]+)*display-manager\.service([[:space:]]|$)' "$graphical" ||
    fail 'graphical.target lacks display-manager.service'
dropin=/etc/systemd/system/gdm.service.d/10-panfrost.conf
mutter=/etc/environment.d/90-tb330-mutter.conf
for key in Wants After; do
    grep -Fxq "$key=tb330fu-gpu.service" "$dropin" || fail "GDM missing $key GPU dependency"
done
if grep -Eq '^[[:space:]]*Requires=.*tb330fu-gpu\.service([[:space:]]|$)' "$dropin"; then
    fail 'GDM must not hard-require tb330fu-gpu.service'
fi
greeter_db=/tmp/tb330xu-greeter.db
greeter_profile=/tmp/tb330xu-greeter.profile
rm -f -- "$greeter_db" "$greeter_profile"
dconf compile "$greeter_db" /usr/share/gdm/dconf || fail 'cannot compile GDM greeter dconf database'
printf 'file-db:%s\n' "$greeter_db" > "$greeter_profile"
[[ "$(DCONF_PROFILE="$greeter_profile" dconf read /org/gnome/desktop/a11y/applications/screen-keyboard-enabled)" == true ]] ||
    fail 'GDM greeter OSK is not enabled'
[[ "$(DCONF_PROFILE="$greeter_profile" dconf read /org/gnome/desktop/session/idle-delay)" == 'uint32 0' ]] ||
    fail 'GDM greeter idle-delay must be uint32 0'
[[ "$(DCONF_PROFILE="$greeter_profile" dconf read /org/gnome/desktop/interface/enable-animations)" == false ]] ||
    fail 'GDM greeter animations must be off (login hangs without VTs)'
for pkey in sleep-inactive-ac-type sleep-inactive-battery-type power-button-action; do
    [[ "$(DCONF_PROFILE="$greeter_profile" dconf read "/org/gnome/settings-daemon/plugins/power/$pkey")" == "'nothing'" ]] ||
        fail "GDM greeter power setting $pkey is not 'nothing'"
done
rm -f -- "$greeter_db" "$greeter_profile"
udev_gen=/etc/systemd/system-generators/tb330xu-udev-control
[[ -f "$udev_gen" && ! -L "$udev_gen" && -x "$udev_gen" ]] ||
    fail 'missing executable tb330xu-udev-control generator'
[[ "$(stat -c '%u:%g:%a' "$udev_gen")" == '0:0:755' ]] ||
    fail 'tb330xu-udev-control must be root:root 0755'
grep -Fq '/run/udev/control' "$udev_gen" || fail 'tb330xu-udev-control does not prepare /run/udev/control'
zram_node=/etc/systemd/system/systemd-zram-setup@.service.d/10-tb330xu-node.conf
[[ -f "$zram_node" && ! -L "$zram_node" && -s "$zram_node" ]] ||
    fail 'missing systemd-zram-setup@.service.d/10-tb330xu-node.conf'
grep -Eq '^[[:space:]]*ExecStartPre=.*mknod.*/dev/%i' "$zram_node" ||
    fail 'zram node drop-in missing mknod /dev/%i ExecStartPre'
if grep -Fq 'tb330fu-devd' "$zram_node"; then
    fail 'zram node drop-in must not order against tb330fu-devd'
fi
grep -Fxq "EnvironmentFile=$mutter" "$dropin" || fail 'GDM does not use the desktop DRM settings'
grep -Fxq "TB_DRM_MODE=$TB_DRM_MODE" "$mutter" || fail 'Mutter DRM mode mismatch'
if [[ $TB_DRM_MODE == simpledrm ]]; then
    [[ -s /usr/lib/tb330fu/modules/simpledrm.ko ]] || fail 'missing simpledrm driver'
    for setting in PAN_MESA_DEBUG=noafbc MUTTER_DEBUG_DISABLE_HW_CURSORS=1 \
                   MUTTER_DEBUG_USE_KMS_MODIFIERS=0 MUTTER_DEBUG_SEND_KMS_MODIFIERS=0; do
        grep -Fxq "$setting" "$mutter" || fail "missing simpledrm setting $setting"
    done
elif grep -Eq '^(MUTTER_DEBUG_|PAN_MESA_DEBUG=)' "$mutter"; then
    fail 'simpledrm overrides present on native DRM'
fi
[[ -s /usr/lib/tb330fu/modules/panfrost.ko ]] || fail 'missing Panfrost driver'
marker=$(compgen -G '/var/lib/tb330fu/*-started' || compgen -G '/var/lib/tb330fu/no-*' || true)
[[ -z "$marker" ]] || fail "crash guard marker in the image: $marker"
[[ -x /usr/libexec/tb330fu-guard ]] || fail 'missing the crash guard'
systemctl --root=/ is-enabled --quiet tb330fu-guard.service || fail 'a clean shutdown would count as a crash'
systemctl --root=/ is-enabled --quiet tb330fu-ssh-hostkeys.service || fail 'SSH key provisioning disabled'
if compgen -G '/etc/ssh/ssh_host_*_key' >/dev/null; then fail 'image contains SSH host keys'; fi
# BEGIN SSH
systemctl --root=/ is-enabled --quiet tb330xu-ssh-firewall.service || fail 'SSH firewall disabled'
for tool in iptables-legacy ip6tables-legacy iptables-legacy-restore ip6tables-legacy-restore tb330xu-ssh-wifi; do
    [[ -x "$(command -v "$tool")" ]] || fail "missing $tool"
done
[[ "$(tb330xu-ssh-wifi status)" == *'over USB only'* ]] || fail 'the image opens SSH on Wi-Fi'
# END SSH
# BEGIN BLUETOOTH
# BlueZ allows pairing while an agent is there to ask the user (Bluetooth in GNOME Settings), and only then.
[[ -x /usr/libexec/bluetooth/bluetoothd ]] || fail 'missing BlueZ'
if grep -rqsE 'bluetoothctl.*pairable (on|yes)' /etc/systemd/system /usr/lib/systemd/system /usr/libexec/tb330*; then
    fail 'something keeps the Bluetooth adapter pairable'
fi
if grep -qsE '^[[:space:]]*AlwaysPairable[[:space:]]*=[[:space:]]*true' /etc/bluetooth/main.conf; then fail 'Bluetooth is always pairable'; fi
# END BLUETOOTH
compgen -G '/etc/systemd/zram-generator.conf.d/*.conf' >/dev/null ||
    [[ -s /etc/systemd/zram-generator.conf || -s /etc/default/zramswap ||
       -s /etc/systemd/system/tb330fu-zram.service ]] || fail 'missing ZRAM config'
[[ -s /etc/sysctl.d/99-tb330xu-perf.conf ]] || fail 'missing performance sysctl'
if systemctl --root=/ is-enabled --quiet systemd-networkd-wait-online.service; then fail 'boot waits for a USB network link'; fi
# BEGIN DEVICES
grep -Fq device-policy.py /usr/local/sbin/tb330fu-devd || fail 'tb330fu-devd has the device rights of Android'
rules=/etc/udev/rules.d/98-tb330xu-devices.rules
[[ -s "$rules" ]] || fail "missing $rules"
for pair in $(sed -n 's/^# gids in tb330fu-devd: //p' "$rules" | grep . || echo none=0); do
    [[ "$(getent group "${pair%=*}" | cut -d: -f3)" == "${pair#*=}" ]] || fail "tb330fu-devd was built with another gid: $pair"
done
# Groups alone decide who may use a device. The tmpfs of the target kernel has no ACLs, so uaccess gives nothing.
for group in audio video render netdev; do
    id -nG "$TB_USER" | tr ' ' '\n' | grep -Fxq "$group" || fail "$TB_USER is not in the group $group"
done
may_use() { # node below /dev: can the desktop account open a file that has the rights from the rules?
    local line found='' node=/run/tb330xu-device
    while IFS= read -r line; do
        [[ "$line" =~ ^ENV\{DEVNAME\}==\"/dev/([^\"]+)\",\ OWNER=\"root\",\ GROUP=\"([a-z]+)\",\ MODE=\"([0-7]+)\"$ ]] || continue
        # shellcheck disable=SC2053 # a pattern
        [[ "$1" != ${BASH_REMATCH[1]} ]] || found="${BASH_REMATCH[2]} ${BASH_REMATCH[3]}"
    done < "$rules"
    [[ -n "$found" ]] || fail "$rules has nothing for /dev/$1"
    install -o root -g "${found% *}" -m "${found#* }" /dev/null "$node"
    runuser -u "$TB_USER" -- bash -c ': <> "$1"' _ "$node" 2>/dev/null
}
for node in snd/controlC0 snd/pcmC0D0p dri/card0 dri/renderD128 rfkill video10 video11 fuse; do
    may_use "$node" || fail "$TB_USER cannot open /dev/$node"
done
for node in ttyC0 rtc0 vhost-vsock pmsg0; do
    if may_use "$node"; then fail "$TB_USER can open /dev/$node"; fi
done
# END DEVICES
command -v earlyoom >/dev/null || fail 'missing earlyoom'
systemctl --root=/ is-enabled --quiet earlyoom.service || fail 'earlyoom is not enabled'

systemctl --root=/ is-enabled --quiet tb330xu-sd-recover.service || fail 'interrupted SD moves are not finished at boot'
sd=/etc/systemd/system/tb330xu-sdcard@.service
grep -Fxq 'ExecStop=/usr/local/sbin/tb330xu-sd-ssd unmount --service' "$sd" || fail 'unexpected ExecStop in the SD unit'
rules=/etc/udev/rules.d/99-tb330xu-sdcard.rules
grep -Eq '^[^#]*SYSTEMD_WANTS.*tb330xu-sdcard@%k\.service' "$rules" || fail 'SD udev activation missing'
if [[ -e /etc/fstab || -L /etc/fstab ]]; then
    python3 - <<'FSTAB' || fail 'conflicting /mnt/sdcard entry or unreadable fstab'
import posixpath

with open("/etc/fstab", "rb") as fstab:
    for line in fstab:
        fields = line.split()
        if len(fields) < 2 or fields[0].startswith(b"#"):
            continue
        # normpath preserves exactly two leading slashes, which Linux treats as one.
        if posixpath.normpath(fields[1]) in (b"/mnt/sdcard", b"//mnt/sdcard"):
            raise SystemExit(1)
FSTAB
fi
sd_files=("$sd")
for dir in /etc/systemd/system.control /run/systemd/system.control \
           /etc/systemd/system /run/systemd/system /usr/local/lib/systemd/system /usr/lib/systemd/system; do
    [[ ! -e "$dir/mnt-sdcard.mount" && ! -L "$dir/mnt-sdcard.mount" ]] ||
        fail "conflicting $dir/mnt-sdcard.mount"
    for unit in "$dir"/tb330xu-sdcard@*.service; do
        [[ -e "$unit" || -L "$unit" ]] || continue
        [[ "$unit" == "$sd" ]] || fail "unexpected SD unit $unit"
    done
    if compgen -G "$dir/*.target.*/tb330xu-sdcard@*.service" >/dev/null; then
        fail 'SD card must not block boot'
    fi
    # Include instance, template, dash-prefix and service-wide drop-ins.
    for conf in "$dir"/{tb330xu-sdcard@*.service,tb330xu-.service,service}.d/*.conf; do
        [[ -e "$conf" || -L "$conf" ]] || continue
        [[ "$dir" != *.control ]] || fail "unexpected SD override $conf"
        sd_files+=("$conf")
    done
done
awk '
    function reject(reason) {
        print FILENAME ":" FNR ": " reason
        exit 1
    }
    FNR == 1 {
        if (pending != "") reject("unfinished continuation in previous file")
        service = 0
    }
    /^[[:space:]]*[#;]/ { next }
    {
        sub(/\r$/, "")
        # An unescaped trailing backslash joins lines with a space, skipping comments.
        if ($0 ~ /(^|[^\\])(\\\\)*\\$/) {
            sub(/\\$/, " ")
            pending = pending $0
            next
        }
        $0 = pending $0
        pending = ""
    }
    /^[[:space:]]*\[/ {
        if ($0 ~ /^[[:space:]]*\[[[:space:]]*Install[[:space:]]*\]/) reject("unexpected [Install]")
        service = ($0 ~ /^[[:space:]]*\[Service\][[:space:]]*$/)
    }
    /^[[:space:]]*Alias[[:space:]]*=/ { reject("unexpected Alias") }
    /^[[:space:]]*(Before|WantedBy|RequiredBy)[[:space:]]*=.*(local-fs|multi-user|graphical|default)\.target/ {
        reject("SD card must not block boot")
    }
    /^[[:space:]]*Timeout(Start)?Sec[[:space:]]*=/ {
        if (!service || $0 != "TimeoutStartSec=15") reject("expected TimeoutStartSec=15")
        if (FILENAME == ARGV[1]) timeout = 1
    }
    /^[[:space:]]*ExecStart[[:space:]]*=/ {
        if (!service || FILENAME != ARGV[1] ||
            $0 != "ExecStart=/usr/local/sbin/tb330xu-sd-ssd mount /dev/%I") reject("wrong SD ExecStart")
        starts++
    }
    END { if (pending != "" || !timeout || starts != 1) exit 1 }
' "${sd_files[@]}" >&2 || fail 'invalid SD service, expected one mount ExecStart and TimeoutStartSec=15'
[[ -x /usr/local/sbin/tb330xu-sd-ssd ]] || fail 'missing executable tb330xu-sd-ssd'
for name in tb330xu-stylusd tb330xu-powersave; do
    systemctl --root=/ is-enabled --quiet "$name.service" || fail "$name is disabled"
    [[ -x "/usr/local/sbin/$name" ]] || fail "missing executable $name"
done
python3 - <<'PREFLIGHT'
from pathlib import Path
import os
import shlex
import grp
import pwd
import xml.etree.ElementTree as ET

users = [pwd.getpwnam(name) for name in (os.environ["TB_USER"], "gdm")]
for user in users:
    groups = os.getgrouplist(user.pw_name, user.pw_gid)
    for group in ("video", "render"):
        if grp.getgrnam(group).gr_gid not in groups:
            raise SystemExit(f"FAIL Layer 1: {user.pw_name} missing {group}")
    xml = Path(user.pw_dir) / ".config/monitors.xml"
    if xml.stat().st_uid != user.pw_uid:
        raise SystemExit(f"FAIL Layer 1: wrong owner for {xml}")
    for logical in ET.parse(xml).findall("./configuration/logicalmonitor"):
        if float(logical.findtext("scale", "0")) != 1.5:
            continue
        if any(m.findtext("monitorspec/connector") == "DSI-1"
               and m.findtext("mode/width") == "1920" and m.findtext("mode/height") == "1200"
               and float(m.findtext("mode/rate", "0")) == 90 for m in logical.findall("monitor")):
            break
    else:
        raise SystemExit(f"FAIL Layer 1: wrong display profile in {xml}")

system_files = [Path("/usr/libexec/tb330xu-set-orientation"), Path("/usr/local/sbin/tb330xu-powersave"),
                Path("/etc/systemd/system/tb330xu-charger.service"), Path("/usr/local/sbin/tb330xu-sd-ssd"),
                Path("/etc/systemd/system-generators/tb330xu-udev-control"),
                Path("/etc/systemd/system/systemd-zram-setup@.service.d/10-tb330xu-node.conf")]
unit = Path("/etc/systemd/system/tb330xu-first-login.service")
if unit.is_file():
    system_files.extend((Path("/usr/local/sbin/tb330xu-first-login"), unit))
for item in system_files:
    for path in (item, *item.parents):
        stat = path.stat()
        if stat.st_uid or stat.st_gid or stat.st_mode & 0o022:
            raise SystemExit(f"FAIL Layer 1: unsafe system ownership or permissions on {path}")

for base in ("/etc/systemd/system", "/usr/lib/systemd/system"):
    for section in ("systemd-suspend.service.d", "systemd-sleep.service.d"):
        for path in (Path(base) / section).glob("*.conf"):
            for line in path.read_text().splitlines():
                key, sep, value = line.partition("=")
                if not sep or key.strip() not in ("ExecStartPre", "ExecCondition"):
                    continue
                arguments = shlex.split(value)
                if not arguments:
                    continue
                command = arguments[0].lstrip("-+!:@|")
                prefixes = arguments[0][:len(arguments[0]) - len(command)]
                if "-" in prefixes:
                    continue
                if command.startswith("/") and not os.access(command, os.X_OK):
                    raise SystemExit(f"FAIL Layer 1: {path} requires missing {command}")
PREFLIGHT
# Check the tablet kernel before adding any generic QEMU modules.
target=6.6.30-android15-8-gda510ce0fdcf-4k
cfg=/usr/share/tb330fu/kernel-config.row074
marker=/usr/share/tb330fu/zram-builtin.verified
mods=/usr/lib/modules/$target
grep -Fxq CONFIG_SWAP=y "$cfg" || fail 'target boot-debug config or swap support missing'
for pair in ZRAM:zram ZSMALLOC:zsmalloc CRYPTO_ZSTD:zstd ZSTD_COMPRESS:zstd_compress; do
    key=CONFIG_${pair%:*}
    name=${pair#*:}
    if grep -Fxq "$key=y" "$cfg"; then
        if [[ $key == CONFIG_ZRAM ]]; then
            [[ -s $marker && $(<"$marker") == "$target" ]] || fail 'missing verified builtin ZRAM marker'
        fi
    elif grep -Fxq "$key=m" "$cfg"; then
        if [[ ! -s $mods/kernel/$name.ko || ! -s $mods/modules.dep ]] ||
           ! grep -Eq "^kernel/$name\\.ko:" "$mods/modules.dep"; then
            fail "target $name module or modules.dep missing"
        fi
        if [[ $key == CONFIG_ZRAM ]]; then
            [[ ! -e $marker ]] || fail 'false builtin ZRAM marker'
            if grep -Fxq CONFIG_ZSMALLOC=m "$cfg"; then
                grep -Eq '^kernel/zram\.ko:.*[[:space:]]kernel/zsmalloc\.ko([[:space:]]|$)' "$mods/modules.dep" ||
                    fail 'target ZRAM dependency on zsmalloc missing'
            fi
        fi
    else
        fail "missing target $key"
    fi
done
echo "PASS Layer 1: offline target kernel $target ZRAM/zstd"
echo 'Target kernel swap, Panfrost rendering and GDM session require tablet verification.'
printf 'PASS Layer 1: ARM64 locale, fonts, nine native apps and tablet configuration\n'
LAYER1
umount -- "$root/tmp" "$root/run" "$root/proc"
# Use the host verifier against the unmodified, read-only image before the
# temporary QEMU target or any hardware masks are installed.
graphical_units=(graphical.target display-manager.service gdm.service tb330fu-gpu.service)
# ACCOUNT already required this unit for every factory-locked image.
if [[ -f "$root/etc/systemd/system/tb330xu-first-login.service" ]]; then
    graphical_units+=(tb330xu-first-login.service)
fi
systemd-analyze --root="$root" --man=no --generators=no verify \
    "${graphical_units[@]}" ||
    die 'Layer 1 offline graphical.target/GDM dependency verification failed'
echo 'PASS Layer 1: offline graphical.target, GDM and GPU dependency graph'
umount -- "$root"
if (( layer1_only )); then
    echo 'PASS rootfs pre-flight (Layer 1)'
    exit 0
fi

if [[ -z "$kernel" ]]; then
    # Make room for signed Ubuntu generic ARM64 kernel packages in the copy.
    truncate -s +3G -- "$disk"
    fsck_status=0
    e2fsck -pf "$disk" || fsck_status=$?
    (( fsck_status <= 1 )) || die "e2fsck exited $fsck_status"
    resize2fs "$disk"
fi
mount -t ext4 -o loop -- "$disk" "$root"
if [[ -z "$kernel" ]]; then
    mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
    mount -t sysfs -o ro,nosuid,nodev,noexec sysfs "$root/sys"
    mount --bind /dev "$root/dev"
    mount --bind /dev/pts "$root/dev/pts"
    mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs "$root/tmp"
    mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs "$root/run"
    mkdir -p -- "$root/tmp/qemu-apt-lists/partial"
    made_policy=0
    if [[ ! -e "$root/usr/sbin/policy-rc.d" ]]; then
        printf '#!/bin/sh\nexit 101\n' > "$root/usr/sbin/policy-rc.d"
        chmod 0755 "$root/usr/sbin/policy-rc.d"
        made_policy=1
    fi
    # Provide name resolution for APT while preserving the guest's resolver link.
    if [[ -e "$root/etc/resolv.conf" || -L "$root/etc/resolv.conf" ]]; then
        mv -- "$root/etc/resolv.conf" "$scratch/resolv.conf"
    fi
    cp -L -- /etc/resolv.conf "$root/etc/resolv.conf"
    # Isolate APT to Ubuntu archive lists only: avoids AppStream DEP-11 icon metadata
    # and Mozilla's multi-megabyte single-line InRelease hitting qemu-user getline ENOMEM.
    if grep -Eq '^[[:space:]]*deb[[:space:]]' "$root/etc/apt/sources.list" 2>/dev/null; then
        apt_opts=(-o Dir::Etc::sourceparts=/dev/null -o Dir::Etc::parts=/dev/null -o Dir::State::lists=/tmp/qemu-apt-lists)
    else
        apt_opts=(-o Dir::Etc::sourcelist=/etc/apt/sources.list.d/ubuntu.sources -o Dir::Etc::sourceparts=/dev/null
                  -o Dir::Etc::parts=/dev/null -o Dir::State::lists=/tmp/qemu-apt-lists)
    fi
    chroot "$root" /usr/bin/env DEBIAN_FRONTEND=noninteractive apt-get "${apt_opts[@]}" update
    chroot "$root" /usr/bin/env DEBIAN_FRONTEND=noninteractive \
        apt-get "${apt_opts[@]}" install -y --no-install-recommends linux-image-virtual initramfs-tools
    mapfile -t kernels < <(find "$root/boot" -maxdepth 1 -type f -name 'vmlinuz-*-generic' | sort -V)
    wait "$!" || die "cannot list the kernels in $root/boot"
    (( ${#kernels[@]} )) || die "Ubuntu did not install a generic ARM64 kernel"
    version=${kernels[-1]##*/vmlinuz-}
    if [[ -z $(find "$root/lib/modules/$version" "$root/usr/lib/modules/$version" -name 'zram.ko*' -print -quit 2>/dev/null) ]]; then
        chroot "$root" /usr/bin/env DEBIAN_FRONTEND=noninteractive \
            apt-get "${apt_opts[@]}" install -y --no-install-recommends "linux-modules-extra-$version"
    fi
    chroot "$root" /usr/bin/env DEBIAN_FRONTEND=noninteractive apt-get "${apt_opts[@]}" clean
    if (( made_policy )); then
        rm -f -- "$root/usr/sbin/policy-rc.d"
    fi
    rm -- "$root/etc/resolv.conf"
    if [[ -e "$scratch/resolv.conf" || -L "$scratch/resolv.conf" ]]; then
        mv -T -- "$scratch/resolv.conf" "$root/etc/resolv.conf"
    fi
    umount -- "$root/dev/pts" "$root/dev" "$root/tmp" "$root/run" "$root/sys" "$root/proc"
    cp -- "$root/boot/vmlinuz-$version" "$scratch/vmlinuz"
    cp -- "$root/boot/initrd.img-$version" "$scratch/initrd.img"
    kernel="$scratch/vmlinuz"
    initrd="$scratch/initrd.img"
fi

# Check that kernel installation did not preempt first-boot provisioning.
if compgen -G "$root/etc/ssh/ssh_host_*_key" >/dev/null; then
    die 'SSH host keys present before guest boot'
fi

# Exercise normal multi-user dependencies with physical tablet-only units
# masked in the disposable image. Keep GDM installed and enabled.
mkdir -p -- "$root/etc/systemd/system" "$root/usr/local/libexec"
cat > "$root/etc/systemd/system/tb330-qemu.target" <<'TARGET'
[Unit]
Description=TB330XU rootfs pre-flight target
Requires=multi-user.target tb330-qemu-check.service
After=multi-user.target tb330-qemu-check.service
TARGET
cat > "$root/etc/systemd/system/tb330-qemu-check.service" <<'SERVICE'
[Unit]
Description=TB330XU QEMU rootfs verification
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/bin/bash /usr/local/libexec/tb330-qemu-check
StandardInput=null
StandardOutput=null
StandardError=null
SERVICE
# Prevent serial-getty from holding /dev/ttyAMA0 or interleaving a login prompt
# while tb330-qemu-check writes verification markers to the serial console.
ln -sfn /dev/null "$root/etc/systemd/system/serial-getty@ttyAMA0.service"
cat > "$root/usr/local/libexec/tb330-qemu-check" <<'GUEST'
exec >/dev/ttyAMA0 2>&1
set -euo pipefail
finish() {
    status=$?
    if (( status )); then
        printf '\nTB330_QEMU_FAIL exit=%s\n' "$status"
    else
        printf '\nTB330_QEMU_PASS\n'
    fi
    sync
    systemctl --no-block poweroff
    exit "$status"
}
trap finish EXIT
systemctl is-active --quiet multi-user.target
if [[ -f /etc/systemd/system/tb330xu-first-login.service ]]; then
    # A completed oneshot can already be inactive. Check the dependency tree too.
    deps=$(systemctl list-dependencies --all --plain --full --no-pager tb330-qemu.target)
    if grep -Eq '(^|[[:space:]])tb330xu-first-login\.service[[:space:]]*$' <<< "$deps" ||
       [[ -s /var/lib/tb330xu/first-login ]]; then
        echo 'First login must not run in the multi-user guest'
        exit 1
    fi
    first_login_state=$(systemctl show -p ActiveState --value tb330xu-first-login.service)
    printf 'tb330xu-first-login ActiveState=%s\n' "$first_login_state"
    [[ "$first_login_state" == inactive ]]
fi
while read -r unit; do
    [[ "$(systemctl show -p LoadState --value "$unit")" == masked ]] ||
        { echo "Expected a hardware mask for $unit"; exit 1; }
done < /etc/tb330-qemu-masks
systemctl is-active --quiet tb330fu-ssh-hostkeys.service
# The same result on the generic kernel for both families: only lo and usb0 get to sshd.
systemctl is-active --quiet tb330xu-ssh-firewall.service
for tool in iptables-legacy ip6tables-legacy; do
    rules=$("$tool" -w 5 -S)
    [[ "$rules" == *'-A INPUT -p tcp -m tcp --dport 22 -j TB330XU-SSH'* && "$(grep '^-A TB330XU-SSH ' <<< "$rules")" == \
'-A TB330XU-SSH -i lo -j RETURN
-A TB330XU-SSH -i usb0 -j RETURN
-A TB330XU-SSH -p tcp -j REJECT --reject-with tcp-reset' ]] || { echo "$tool does not close SSH on Wi-Fi: $rules"; exit 1; }
done
test -s /etc/ssh/ssh_host_ed25519_key
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
failed=$(systemctl --failed --plain --no-legend)
if [[ -n "$failed" ]]; then
    printf '%s\n' "$failed"
    exit 1
fi
echo 'systemctl --failed: 0 failed units'
# Booted with systemd.log_target=kmsg like the tablet. systemd must still reach the persistent journal.
[[ "$(systemctl show -p LogTarget --value)" == journal-or-kmsg ]] || { echo 'systemd does not log to the journal'; exit 1; }
[[ -n "$(journalctl -b -q -n 1 -o cat _PID=1 _TRANSPORT=journal)" ]] || { echo 'No systemd messages in the journal'; exit 1; }
[[ -d "/var/log/journal/$(cat /etc/machine-id)" ]] || { echo 'The journal is not persistent'; exit 1; }
free -m
df -h /
systemctl is-enabled display-manager.service
[[ "$(systemctl show -p LoadState --value display-manager.service)" == loaded ]]
case "$(systemctl show -p FragmentPath --value display-manager.service)" in
    */gdm.service|*/gdm3.service) ;;
    *) echo "GDM is not the configured display manager"; exit 1 ;;
esac
gdm_state=$(systemctl show -p ActiveState --value display-manager.service)
printf 'GDM3 ActiveState=%s (multi-user guest, no tablet GPU test)\n' "$gdm_state"
[[ "$gdm_state" == inactive || "$gdm_state" == active ]]
printf 'Layer 2 generic-kernel guest verification %s (target kernel runtime untested)\n' "$(uname -r)"
cat /proc/swaps
cat /sys/block/zram0/comp_algorithm
awk '$1 == "/dev/zram0" && $3 > 0 {active=1} END {exit !active}' /proc/swaps
grep -Fq '[zstd]' /sys/block/zram0/comp_algorithm
test -s /etc/sysctl.d/99-tb330xu-perf.conf
test -s /etc/udev/rules.d/99-tb330xu-sdcard.rules
test -x /usr/local/sbin/tb330xu-sd-ssd
systemd-analyze --man=no --generators=no --recursive-errors=no verify /etc/systemd/system/tb330xu-sdcard@.service \
    /etc/systemd/system/tb330xu-sd-recover.service /etc/systemd/system/tb330xu-ssh-firewall.service
# Nothing was interrupted in a new image, so the recovery must have been skipped.
[[ "$(systemctl show -p ConditionResult --value tb330xu-sd-recover.service)" == no ]] || { echo 'SD recovery ran without work'; exit 1; }
failed=$(systemctl --failed --plain --no-legend)
[[ -z "$failed" ]] || { echo "$failed"; exit 1; }
GUEST

args='root=/dev/vda rootfstype=ext4 rw rootwait console=ttyAMA0 systemd.unit=tb330-qemu.target systemd.show_status=1 systemd.log_color=0 systemd.log_target=kmsg'
# Discover vendor units and enabled symlinks, but never blanket-mask generic services.
find "$root/etc/systemd/system" "$root/usr/lib/systemd/system" \
    \( -type f -o -type l \) -name 'tb330*.service' -printf '%f\n' | sort -u > "$scratch/units"
masks="$root/etc/tb330-qemu-masks"
: > "$masks"
while IFS= read -r unit; do
    case "$unit" in
        tb330fu-usb-gadget.service|tb330fu-ttyGS0.service|tb330fu-devd.service|\
        tb330fu-audio.service|tb330fu-conn.service|tb330fu-otg.service|tb330fu-gpu.service|\
        tb330fu-keys.service|tb330fu-keysd.service|tb330fu-folio-lid.service|tb330fu-touchd.service|\
        tb330fu-btd.service|tb330fu-wmt-launcher.service|tb330fu-cpufreq.service|tb330fu-thermalguard.service|\
        tb330xu-android-hal.service|tb330xu-rediska-prop.service|tb330xu-charger.service|\
        tb330xu-hw-extras.service|tb330xu-modem.service|tb330xu-stylus-fix.service|\
        tb330xu-stylusd.service|tb330xu-powersave.service)
            ln -sfn /dev/null "$root/etc/systemd/system/$unit"
            echo "$unit" >> "$masks" ;;
    esac
done < "$scratch/units"
grep -Fxq tb330fu-usb-gadget.service "$masks" || die 'USB gadget unit missing'
umount -- "$root"

echo "Layer 2 serial log: $log"
set +e
timeout --kill-after=15s 420s qemu-system-aarch64 -M virt -cpu cortex-a57 -smp 4 -m 3072 \
    -nographic -no-reboot -monitor none -nic none \
    -kernel "$kernel" -initrd "$initrd" -append "$args" \
    -drive "file=$disk,format=raw,if=none,id=rootfs" \
    -device virtio-blk-device,drive=rootfs </dev/null 2>&1 | tee "$log"
qemu_status=("${PIPESTATUS[@]}")
set -e
(( qemu_status[0] == 0 && qemu_status[1] == 0 )) ||
    die "QEMU exit ${qemu_status[0]}, serial log exit ${qemu_status[1]} (see $log)"
grep -Eq '^TB330_QEMU_PASS[[:space:]]*$' "$log" || die "Missing guest PASS marker (see $log)"
if grep -Eq '^TB330_QEMU_FAIL|Kernel panic' "$log"; then
    die "Guest failure reported (see $log)"
fi
echo 'PASS rootfs pre-flight (Layers 1 and 2)'

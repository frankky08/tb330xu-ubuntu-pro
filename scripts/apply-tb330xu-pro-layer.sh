#!/usr/bin/env bash
# Apply the TB330XU pro layer (Thai desktop, performance, 90 Hz, MicroSD) to an Ubuntu 24.04 arm64 rootfs tree.
#   sudo scripts/apply-tb330xu-pro-layer.sh <ROOTFS_DIR>          full: packages, fonts, overlay, services
#   scripts/apply-tb330xu-pro-layer.sh --overlay-only <ROOTFS_DIR>  copy overlay-pro/ only (no chroot, no network)
# It only writes files below ROOTFS_DIR: no block device or partition is ever opened or flashed.
# Env:
#   TB_USER (ubuntu), TB_LANG (th_TH.UTF-8), TB_TZ (Asia/Bangkok), TB_CACHE (font download cache)
#   TB_USER_PASSWORD_HASH ()  password of TB_USER as SHA-512 ($6$) or yescrypt ($y$) hash, e.g. from "openssl passwd -6".
#                             Not set: the account is locked, and each tablet makes a one-time password of its own at the
#                             first boot and shows it on the login screen (tb330xu-first-login).
#   TB_PASSWORD_EXPIRE (1)    1: the password of TB_USER_PASSWORD_HASH must be changed at the first login
#   TB_DRM_MODE               simpledrm or mdrm, as the vendor_boot image; default: what the rootfs has, else simpledrm
#   TB_ZRAM_BUILTIN (0)       1: the caller has checked that the kernel of the tablet has zram built in
#   TB_KREL_TARGET            release of that kernel; only its modules count as zram support
#   TB_KEEP_CJK (0)           1: keep fonts-noto-cjk
# GDM never logs in by itself, and no image carries a password that others know.
set -euo pipefail
umask 022

PORT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OVERLAY="$PORT_DIR/overlay-pro"
TB_USER="${TB_USER:-ubuntu}"
TB_LANG="${TB_LANG:-th_TH.UTF-8}"
TB_TZ="${TB_TZ:-Asia/Bangkok}"
TB_CACHE="${TB_CACHE:-/var/cache/tb330xu}"
TB_USER_PASSWORD_HASH="${TB_USER_PASSWORD_HASH:-}"
export -n TB_USER_PASSWORD_HASH     # the programs started below have no use for it
TB_PASSWORD_EXPIRE="${TB_PASSWORD_EXPIRE:-1}"
TB_DRM_MODE="${TB_DRM_MODE:-}"
TB_ZRAM_BUILTIN="${TB_ZRAM_BUILTIN:-0}"
TB_KEEP_CJK="${TB_KEEP_CJK:-0}"
SARABUN_URL="https://raw.githubusercontent.com/google/fonts/d50d12f162efc7bde4ce60f64b03949c56c9f317/ofl/sarabun"
OSK_DIR=usr/share/gnome-shell/extensions/gjsosk@vishram1123.com

PACKAGES=(
    # Thai and fonts
    locales language-pack-th language-pack-gnome-th ibus ibus-gtk3 ibus-gtk4 ibus-libthai libthai0
    fonts-noto-core fonts-noto-extra fonts-noto-ui-core fonts-noto-color-emoji fonts-thai-tlwg fonts-ubuntu
    fonts-tlwg-garuda fonts-tlwg-kinnari fonts-tlwg-laksaman fonts-tlwg-loma fonts-tlwg-mono fonts-tlwg-norasi
    fonts-tlwg-purisa fonts-tlwg-sawasdee fonts-tlwg-typewriter fonts-tlwg-typist fonts-tlwg-umpush fonts-tlwg-waree
    fontconfig dconf-cli
    # desktop and the nine native apps
    gdm3 gnome-shell gnome-session gnome-control-center dbus-user-session
    firefox firefox-l10n-th nautilus gnome-terminal gnome-software gnome-calculator file-roller
    gnome-system-monitor gnome-tweaks gnome-shell-extension-manager packagekit bubblewrap
    # only recommended by the desktop packages: keyring unlock at login, realtime audio, on-screen keyboard, home folders
    libpam-gnome-keyring rtkit at-spi2-core xdg-user-dirs
    # performance and MicroSD
    systemd-zram-generator earlyoom rsync fdisk e2fsprogs exfatprogs dosfstools util-linux
    # tb330xu-ssh-wifi; the kernel has only the legacy tables
    iptables
)
BLOAT=(snapd gnome-software-plugin-snap epiphany-browser ibus-libpinyin language-pack-zh-hans language-pack-zh-hans-base
    language-pack-gnome-zh-hans language-pack-gnome-zh-hans-base)
[[ $TB_KEEP_CJK == 1 ]] || BLOAT+=(fonts-noto-cjk fonts-noto-cjk-extra)
# Never remove these, even as a side effect of removing bloat.
KEEP_RE='^(network-manager|modemmanager|bluez|pipewire|wireplumber|alsa|upower|udev|systemd|gdm3|gnome-shell|libgl1-mesa-dri|mesa)'
# Optional services that the tablet does not need. Hardware services are deliberately not listed.
PRUNE_UNITS=(snapd.service snapd.socket snapd.seeded.service cups.service cups.socket cups.path cups-browsed.service
    avahi-daemon.service avahi-daemon.socket apport.service whoopsie.service motd-news.timer man-db.timer
    # networkd only runs the USB link: this waits for a cable. NetworkManager-wait-online stays.
    systemd-networkd-wait-online.service)

TB_HOME="" TB_GROUP=""      # set by resolve_account
MOUNTED=()
RESOLV_SAVED=0
RESOLV_COPIED=0
MADE_POLICY=0

die() { echo "apply-pro: ERROR: $*" >&2; exit 1; }
note() { echo "apply-pro: $*"; }

# Every step runs, whatever failed before it. A rootfs that could not be cleaned up must not become an image: a step that
# fails here turns a successful run into an error.
cleanup() {
    local rc=$? i try problems=()
    trap - EXIT
    set +e
    if ((MADE_POLICY)); then rm -f -- "$R/usr/sbin/policy-rc.d" || problems+=("cannot remove policy-rc.d"); fi
    if ((RESOLV_COPIED)); then rm -f -- "$R/etc/resolv.conf" || problems+=("cannot remove the temporary resolv.conf"); fi
    if ((RESOLV_SAVED)); then
        mv -- "$R/etc/resolv.conf.tb330xu-orig" "$R/etc/resolv.conf" || problems+=("cannot put back resolv.conf")
    fi
    for ((i = ${#MOUNTED[@]} - 1; i >= 0; i--)); do
        # Helpers of apt may need a moment to end. No lazy unmount: it hides that something still writes to the tree.
        for try in 1 2 3 4 5 last; do
            if umount -- "${MOUNTED[i]}"; then break; fi
            if [[ $try == last ]]; then problems+=("still mounted: ${MOUNTED[i]}"); else sleep 1; fi
        done
    done
    if ((${#problems[@]})); then
        printf 'apply-pro: ERROR: %s\n' "${problems[@]}" >&2
        ((rc)) || rc=1
    fi
    exit "$rc"
}

# Destination inside the rootfs; rejects paths that a symlink in the tree would redirect outside it.
dest_path() {
    local d=$R/$1 parent
    parent=$(realpath -m -- "${d%/*}")
    [[ $parent == "$R" || $parent == "$R"/* ]] || die "$1 resolves outside the rootfs ($parent)"
    printf '%s\n' "$d"
}

# System files and the directories above them belong to root, whatever UID the build runner has.
# Without root (--overlay-only for tests) ownership cannot be set; main() says so.
own_root() { # relative path of a file
    local dir=${1%/*}
    ((EUID == 0)) || return 0
    chown -h root:root "$R" "$R/$1"
    while :; do
        case $dir in var/lib/gdm3 | var/lib/gdm3/*) ;; *) chown -h root:root "$R/$dir" ;; esac
        [[ $dir == */* ]] || break
        dir=${dir%/*}
    done
}

install_file() { # relative path under overlay-pro
    local rel=$1 mode=0644 d own=()
    case $rel in usr/local/sbin/* | usr/local/bin/* | etc/systemd/system-generators/*) mode=0755 ;; esac
    d=$(dest_path "$rel")
    mkdir -p -- "${d%/*}"
    rm -f -- "$d"
    if ((EUID == 0)); then own=(-o root -g root); fi
    install "${own[@]}" -m "$mode" -- "$OVERLAY/$rel" "$d"
    own_root "$rel"
}

write_file() { # relative path; content on stdin
    local d
    d=$(dest_path "$1")
    mkdir -p -- "${d%/*}"
    rm -f -- "$d"
    cat > "$d"
    chmod 0644 "$d"
    own_root "$1"
}

# Home and group of the desktop account, as the rootfs has them.
resolve_account() { # 1: the account must exist; 0: say what is assumed when it does not
    local entry="" uid gid
    if [[ -f $R/etc/passwd ]]; then entry=$(awk -F: -v u="$TB_USER" '$1 == u' "$R/etc/passwd"); fi
    if [[ -n $entry ]]; then
        IFS=: read -r _ _ uid gid _ TB_HOME _ <<< "$entry"
        [[ $uid =~ ^[1-9][0-9]{3,}$ && $gid =~ ^[1-9][0-9]*$ ]] || die "$TB_USER is not a normal user (uid $uid, gid $gid)"
        TB_GROUP=$(awk -F: -v g="$gid" '$3 == g {print $1; exit}' "$R/etc/group")
        [[ $TB_GROUP =~ ^[a-z_][a-z0-9_-]*$ ]] || die "the primary group $gid of $TB_USER has no usable name in the rootfs"
    else
        (($1 == 0)) || die "account $TB_USER does not exist in the rootfs; set TB_USER to the account it was built with"
        TB_HOME=/home/$TB_USER TB_GROUP=$TB_USER
        note "there is no account $TB_USER in this tree; assuming group $TB_GROUP and home $TB_HOME"
    fi
    [[ $TB_HOME =~ ^/home/[A-Za-z0-9_][A-Za-z0-9._-]*$ ]] || die "unexpected home directory for $TB_USER: $TB_HOME"
}

resolve_drm_mode() { # environment, else what the rootfs builder recorded; always reject malformed config file
    local conf=$R/etc/default/tb330xu found=""
    if [[ -f $conf ]]; then
        found=$(awk -F= '$1 == "TB_DRM_MODE" { n++; v = substr($0, 13) } END { if (n == 0) exit 0; if (n != 1 || v == "") exit 1; print v }' "$conf") \
            || die "$conf has duplicate or empty TB_DRM_MODE"
    fi
    if [[ -z $TB_DRM_MODE ]]; then TB_DRM_MODE=$found; fi
    TB_DRM_MODE=${TB_DRM_MODE:-simpledrm}
    [[ $TB_DRM_MODE == simpledrm || $TB_DRM_MODE == mdrm ]] || die "TB_DRM_MODE must be simpledrm or mdrm, not '$TB_DRM_MODE'"
}

# These two files depend on the account and the display driver, so they are generated and not part of overlay-pro.
write_config() {
    write_file etc/default/tb330xu <<EOF
# Written by apply-tb330xu-pro-layer.sh: the desktop account, whose UID, GID and home are looked up at run time, and the
# display driver of the vendor_boot image. One line each; tb330xu-sd-ssd refuses to work without a valid TB_USER.
TB_USER=$TB_USER
TB_DRM_MODE=$TB_DRM_MODE
EOF
    write_file etc/tmpfiles.d/tb330xu-pro.conf <<EOF
# Root-owned mount point: without a card nothing can be written here by accident.
d /mnt/sdcard 0755 root root -
L $TB_HOME/SSD - $TB_USER $TB_GROUP - /mnt/sdcard
Z /var/lib/gdm3/.config - gdm gdm -
EOF
}

install_overlay() {
    local f old files count
    mapfile -d '' -t files < <(command find "$OVERLAY" -type f -print0)
    wait "$!" || die "cannot list $OVERLAY"
    count=${#files[@]}
    for f in "${files[@]}"; do install_file "${f#"$OVERLAY"/}"; done
    ((count > 0)) || die "overlay is empty: $OVERLAY"
    write_config
    # From earlier versions: a screen lock after an automatic login is no substitute for a login that asks for a password.
    for f in etc/xdg/autostart/tb330xu-lock-on-boot.desktop usr/local/bin/tb330xu-lock-on-boot; do
        old=$(dest_path "$f")
        rm -f -- "$old"
    done
    note "overlay: $count files installed"
}

in_root() { chroot "$R" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 HOME=/root "$@"; }
apt_get() { in_root apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$@"; }

mount_into() { # mount-args..., last argument = directory inside the rootfs
    local target=${!#}
    mkdir -p -- "$target"
    # A retry inherits mounts left by an interrupted build. Cleanup owns those too.
    if ! mountpoint -q -- "$target"; then mount "$@"; fi
    MOUNTED+=("$target")
}

prepare_chroot() {
    local d
    for d in proc sys dev run; do
        [[ $(realpath -m -- "$R/$d") == "$R/$d" ]] || die "$R/$d is a symlink"
    done
    mount_into -t proc proc "$R/proc"
    mount_into -t sysfs -o ro sysfs "$R/sys"
    mount_into --bind /dev "$R/dev"
    mount_into --bind /dev/pts "$R/dev/pts"
    mount_into -t tmpfs tmpfs "$R/run"
    in_root /usr/bin/true || die "cannot execute arm64 binaries in $R (install qemu-user-static / binfmt)"
    if [[ -e $R/etc/resolv.conf || -L $R/etc/resolv.conf ]]; then
        [[ ! -e $R/etc/resolv.conf.tb330xu-orig ]] || die "$R/etc/resolv.conf.tb330xu-orig exists from an aborted run; restore it first"
        mv -- "$R/etc/resolv.conf" "$R/etc/resolv.conf.tb330xu-orig"
        RESOLV_SAVED=1
    fi
    RESOLV_COPIED=1
    cp -L /etc/resolv.conf "$R/etc/resolv.conf"
    if [[ ! -e $R/usr/sbin/policy-rc.d ]]; then
        printf '#!/bin/sh\nexit 101\n' > "$R/usr/sbin/policy-rc.d"
        chmod 0755 "$R/usr/sbin/policy-rc.d"
        MADE_POLICY=1
    fi
}

# zram-generator runs "modprobe zram" on the tablet. Without verified zram + zstd support for the target kernel there
# is no swap and nobody is told, so an image without real kernel evidence must not be built.
require_zram() {
    local cfg=$R/usr/share/tb330fu/kernel-config.row074 marker=$R/usr/share/tb330fu/zram-builtin.verified
    local rel=${TB_KREL_TARGET:-} cfg_ver="" mval="" dirs=() d pair key mod state
    [[ -s $cfg ]] || die "missing target kernel config ($cfg); cannot verify zram/zstd support"
    cfg_ver=$(sed -nE 's/^# Linux\/[^ ]+ ([0-9][^[:space:]]*) Kernel Configuration$/\1/p' "$cfg" | head -n1)
    for d in "$R/usr/lib/modules"/* "$R/lib/modules"/*; do
        [[ -d $d && ! -L $d ]] || continue
        dirs+=("${d##*/}")
    done
    if ((${#dirs[@]})); then
        mapfile -t dirs < <(printf '%s\n' "${dirs[@]}" | sort -u)
        wait "$!" || die "cannot sort the kernel releases"
    fi
    if [[ -z $rel ]]; then
        if ((${#dirs[@]} == 1)); then
            rel=${dirs[0]}
        elif [[ -n $cfg_ver && ${#dirs[@]} -eq 0 ]]; then
            rel=$cfg_ver
        else
            die "TB_KREL_TARGET is unset and target kernel release cannot be uniquely determined (${#dirs[@]} module dirs, cfg_ver='${cfg_ver:-}')"
        fi
    fi
    [[ $rel =~ ^[0-9][^[:space:]]*$ ]] || die "invalid target kernel release '$rel'"
    if [[ -n $cfg_ver && $rel != "$cfg_ver" && $rel != "$cfg_ver"-* ]]; then
        die "target kernel release '$rel' does not match kernel config version '$cfg_ver'"
    fi
    for pair in ZRAM:zram ZSMALLOC:zsmalloc CRYPTO_ZSTD:zstd ZSTD_COMPRESS:zstd_compress; do
        key=${pair%%:*} mod=${pair#*:}
        state=$(awk -v k="CONFIG_$key" '
            $0 == k "=y" { n++; v = "y" }
            $0 == k "=m" { n++; v = "m" }
            END { if (n != 1) exit 1; print v }' "$cfg") \
            || die "target kernel config $cfg must have exactly one CONFIG_$key=y|m entry (no duplicates or conflicts)"
        if [[ $state == y ]]; then
            if [[ $key == ZRAM ]]; then
                [[ $TB_ZRAM_BUILTIN == 1 ]] || die "CONFIG_ZRAM=y in $cfg, but TB_ZRAM_BUILTIN is not 1"
                [[ -f $marker && ! -L $marker ]] || die "TB_ZRAM_BUILTIN=1 requires regular verified marker $marker"
                mval=$(awk 'NF { n++; v = $0 } END { if (NR != 1 || n != 1) exit 1; print v }' "$marker") \
                    || die "verified marker $marker must contain exactly one non-empty kernel release line"
                [[ $mval == "$rel" ]] || die "verified marker $marker ('$mval') does not match target kernel '$rel'"
            fi
        else
            if [[ $key == ZRAM ]]; then
                [[ $TB_ZRAM_BUILTIN == 0 ]] || die "TB_ZRAM_BUILTIN=1 contradicts CONFIG_ZRAM=m in $cfg"
                [[ ! -e $marker ]] || die "unexpected builtin marker $marker when CONFIG_ZRAM=m"
            fi
            [[ -s $R/usr/lib/modules/$rel/modules.dep || -s $R/lib/modules/$rel/modules.dep ]] \
                || die "missing modules.dep for kernel $rel (run depmod)"
            in_root modprobe --set-version "$rel" --show-depends "$mod" < /dev/null > /dev/null \
                || die "modprobe cannot load $mod for kernel $rel (missing module or dependency)"
        fi
    done
    note "zram/zstd verified for kernel $rel (builtin=$TB_ZRAM_BUILTIN)"
}

password_hash_format() {
    local sha512='^\$6\$(rounds=[1-9][0-9]{3,8}\$)?[./0-9A-Za-z]{1,16}\$[./0-9A-Za-z]{86}$'
    local yescrypt='^\$y\$[./0-9A-Za-z]+\$[./0-9A-Za-z]{1,86}\$[./0-9A-Za-z]{43}$'
    [[ $TB_USER_PASSWORD_HASH =~ $sha512 || $TB_USER_PASSWORD_HASH =~ $yescrypt ]]
}

# The libcrypt of the rootfs decides which passwords a hash accepts. The hash goes through stdin, never into a command line.
check_password_hash() {
    [[ -n $TB_USER_PASSWORD_HASH ]] || return 0
    in_root perl -e '
        chomp(my ($hash, @known) = <STDIN>);
        for my $word (@known, "") {
            my $got = crypt($word, $hash) // "";
            exit 2 if length($got) != length($hash);
            exit 1 if $got eq $hash;
        }' <<< "$TB_USER_PASSWORD_HASH"$'\nubuntu\n'"$TB_USER" \
        || die "TB_USER_PASSWORD_HASH is the hash of a known password (ubuntu, the account name, none) or cannot be used by the rootfs"
}

shadow_field() { awk -F: -v u="$TB_USER" -v n="$1" '$1 == u {print $n}' "$R/etc/shadow"; }

# The password that the rootfs was built with is the same on every tablet, so it never survives this step.
set_credential() {
    in_root passwd -l "$TB_USER"
    in_root usermod -p '!' "$TB_USER"       # "passwd -l" keeps the old hash, and "passwd -u" would bring it back
    [[ $(shadow_field 2) == '!' ]] || die "could not lock the password of $TB_USER"
    # The flag is also there with a hash: the rootfs builder can lock the account again after this layer, and without the
    # flag nobody could log in then. If the account has its password at the first boot, only the flag is removed.
    : | write_file var/lib/tb330xu/first-login
    systemctl --root="$R" enable tb330xu-first-login.service
    if [[ -z $TB_USER_PASSWORD_HASH ]]; then
        [[ $TB_PASSWORD_EXPIRE == 1 ]] || note "TB_PASSWORD_EXPIRE=0 has no effect without TB_USER_PASSWORD_HASH"
        note "$TB_USER is locked; each tablet shows its own one-time password on the first login screen"
        return 0
    fi
    in_root chpasswd -e <<< "$TB_USER:$TB_USER_PASSWORD_HASH"
    if [[ $TB_PASSWORD_EXPIRE == 1 ]]; then in_root passwd -e "$TB_USER"; fi
    [[ $(shadow_field 2) == "$TB_USER_PASSWORD_HASH" ]] || die "could not set the password of $TB_USER"
    if [[ $TB_PASSWORD_EXPIRE == 1 ]]; then
        [[ $(shadow_field 3) == 0 ]] || die "could not make the password of $TB_USER expire"
        note "the password of $TB_USER must be changed at the first login"
    else
        note "WARNING: TB_PASSWORD_EXPIRE=0: every tablet with this image has the same password until it is changed; it need NOT be changed"
    fi
}

# Reads back what a new session of the desktop account gets.
verify_thai_input() {
    local xml=/usr/share/ibus/component/libthai.xml want="[('xkb', 'us'), ('xkb', 'th')]" got
    grep -Eqs '<name>[[:space:]]*libthai[[:space:]]*</name>' "$R$xml" || die "$xml is missing or does not define the engine libthai (package ibus-libthai)"
    in_root install -d -m 0700 -o "$TB_USER" -g "$TB_GROUP" /run/tb330xu-check
    got=$(in_root runuser -u "$TB_USER" -- /usr/bin/env HOME="$TB_HOME" XDG_RUNTIME_DIR=/run/tb330xu-check DCONF_PROFILE=user \
        GSETTINGS_BACKEND=dconf gsettings get org.gnome.desktop.input-sources sources) || die "cannot read the input sources as $TB_USER"
    [[ $got == "$want" ]] || die "$TB_USER gets the input sources $got instead of $want"
    note "input sources of $TB_USER: $got"
}

install_packages() {
    local f p removals present=()
    for f in etc/apt/keyrings/packages.mozilla.org.asc etc/apt/sources.list.d/mozilla.sources \
        etc/apt/preferences.d/mozilla etc/apt/preferences.d/nosnap; do
        install_file "$f"
    done
    apt_get update
    # --allow-downgrades: replaces Ubuntu's snap-wrapper "firefox" (epoch 1:) with the Mozilla build.
    apt_get install --no-install-recommends --allow-downgrades "${PACKAGES[@]}"
    for p in "${BLOAT[@]}"; do
        if in_root dpkg-query -W -f='${db:Status-Status}' "$p" 2>/dev/null | grep -qx installed; then present+=("$p"); fi
    done
    if ((${#present[@]})); then
        removals=$(in_root apt-get -s purge "${present[@]}" | awk '$1 == "Purg" || $1 == "Remv" {print $2}')
        if grep -Eq "$KEEP_RE" <<< "$removals"; then die "purging ${present[*]} would remove essential packages: $removals"; fi
        apt_get purge "${present[@]}"
    fi
    apt_get clean
}

# Keep package updates pointed at the real binary. Only that binary needs
# setuid on the vendor GKI. Never grant it to an existing local replacement.
install_bwrap() {
    local wrapper real checksum
    wrapper=$(dest_path usr/bin/bwrap)
    real=$(dest_path usr/bin/bwrap.real)
    [[ -e $wrapper || -e $real ]] || die "bubblewrap package is missing /usr/bin/bwrap"
    [[ ! -L $wrapper && ! -L $real ]] || die "unexpected bwrap symlink"
    checksum=$(in_root dpkg-query --control-show bubblewrap md5sums | awk '$2 == "usr/bin/bwrap" {print $1}')
    [[ $checksum =~ ^[0-9a-f]{32}$ ]] || die "missing bubblewrap package checksum"
    in_root dpkg-divert --local --rename --divert /usr/bin/bwrap.real --add /usr/bin/bwrap
    [[ -f $real && $(stat -c %h "$real") == 1 ]] || die "missing or linked bwrap.real"
    printf '%s  /usr/bin/bwrap.real\n' "$checksum" | in_root md5sum --check --status \
        || die "bwrap.real does not match the installed bubblewrap package"
    in_root chown root:root /usr/bin/bwrap.real
    in_root chmod 04755 /usr/bin/bwrap.real
    write_file usr/bin/bwrap <<'BWRAP'
#!/usr/bin/python3 -I
"""GKI fallback for bubblewrap. Leave app arguments and supported isolation intact."""
import os
import sys

REAL = "/usr/bin/bwrap.real"
# Options with operands must consume them even when a value looks like a flag.
TWO = set("""--setenv --bind --bind-try --dev-bind --dev-bind-try --ro-bind --ro-bind-try
             --bind-fd --ro-bind-fd --file --bind-data --ro-bind-data --symlink --chmod""".split())
ZERO = set("""--help --version --unshare-net --unshare-uts --unshare-cgroup
              --unshare-cgroup-try --clearenv --die-with-parent""".split())
DROP_0 = {"--unshare-user", "--unshare-user-try", "--disable-userns", "--assert-userns-disabled",
          "--unshare-pid", "--as-pid-1", "--unshare-ipc", "--new-session", "--share-net"}
DROP_1 = {"--uid", "--gid", "--userns", "--userns2", "--userns-block-fd", "--pidns", "--size"}


def has_share_net(args, *, from_fd=False):
    i = 0
    while i < len(args):
        opt = args[i]
        if opt == "--" or not opt.startswith("--"):
            return False
        if opt == "--share-net":
            return True
        if opt == "--args" and i + 1 < len(args) and not from_fd:
            i += 2
        elif opt in DROP_0 or opt in ZERO or opt == "--unshare-all":
            i += 1
        elif opt in TWO:
            i += 3
        else:
            i += 2
    return False


def options(args, *, share_net=False, from_fd=False):
    if has_share_net(args, from_fd=from_fd):
        share_net = True
    i = 0
    while i < len(args):
        opt = args[i]
        if opt == "--" or not opt.startswith("--"):
            yield from args[i:]
            return
        if opt in DROP_0:
            i += 1
        elif opt in DROP_1:
            i += 2
        elif opt == "--unshare-all":
            yield "--unshare-uts"
            if not share_net:
                yield "--unshare-net"
            yield "--unshare-cgroup-try"
            i += 1
        elif opt == "--args" and i + 1 < len(args):
            if from_fd:
                sys.exit("bwrap: nested --args")
            with os.fdopen(int(args[i + 1]), "rb") as source:
                raw = source.read()
            words = os.fsdecode(raw.removesuffix(b"\0")).split("\0") if raw else []
            fd = os.memfd_create("bwrap-args", 0)
            with os.fdopen(fd, "wb", closefd=False) as dest:
                for word in options(words, share_net=share_net, from_fd=True):
                    dest.write(os.fsencode(word) + b"\0")
                dest.seek(0)
            yield from ("--args", str(fd))
            i += 2
        else:
            end = i + (3 if opt in TWO else 1 if opt in ZERO else 2)
            yield from args[i:end]
            i = end


def arguments(argv, release, namespaces):
    # Restrict the fallback to the namespace set of the tablet's GKI.
    if "android" in release and "mnt" in namespaces and namespaces.isdisjoint({"user", "pid", "ipc"}):
        return list(options(argv))
    return argv


if __name__ == "__main__":
    release = os.uname().release
    try:
        namespaces = set(os.listdir("/proc/self/ns")) if "android" in release else set()
    except OSError:
        namespaces = set()
    argv = arguments(sys.argv[1:], release, namespaces)
    os.execv(REAL, [REAL, *argv])
BWRAP
    chmod 0755 "$wrapper"
    [[ $(in_root stat -c '%u:%g:%a' /usr/bin/bwrap.real) == 0:0:4755 &&
       $(in_root stat -c '%u:%g:%a' /usr/bin/bwrap) == 0:0:755 ]] || die "invalid bwrap ownership or modes"
    in_root /usr/bin/bwrap --version || die "cannot execute GKI bwrap wrapper"
}

install_sarabun() {
    local sums="$OVERLAY/usr/share/tb330xu/sarabun.sha256" sum name dir
    mkdir -p -- "$TB_CACHE/sarabun"
    while read -r sum name; do
        if ! echo "$sum  $TB_CACHE/sarabun/$name" | sha256sum -c --status 2>/dev/null; then
            curl --fail --location --retry 3 -o "$TB_CACHE/sarabun/$name" "$SARABUN_URL/$name"
        fi
    done < "$sums"
    (cd "$TB_CACHE/sarabun" && sha256sum -c --quiet "$sums") || die "Sarabun checksum mismatch"
    dir=$(dest_path usr/share/fonts/truetype/sarabun/OFL.txt)
    dir=${dir%/*}
    install -d -o root -g root -m 0755 -- "$dir"
    while read -r sum name; do
        install -o root -g root -m 0644 -- "$TB_CACHE/sarabun/$name" "$dir/$name"
    done < "$sums"
    note "Sarabun installed (pinned, checksum verified)"
}

# GJS OSK, the on-screen keyboard of the desktop: a pinned archive from vendor/gjs-osk plus the changes for GNOME 46 and
# this tablet. Everything it needs at run time is unpacked here, so it writes nothing below the home directory.
unpack_gjs_osk() {
    local src=$PORT_DIR/vendor/gjs-osk dir
    (cd "$src" && sha256sum -c --status SHA256SUMS) || die "GJS OSK checksum mismatch"
    dir=$(dest_path "$OSK_DIR/metadata.json")
    dir=${dir%/*}
    rm -rf -- "$dir"
    mkdir -p -- "$dir/keycodes"
    python3 -I -m zipfile -e "$src/gjsosk-bc1bddf.zip" "$dir"
    patch --batch --silent --no-backup-if-mismatch -d "$dir" -p1 < "$src/tb330xu.patch" || die "the GJS OSK patch does not apply"
    tar -xJf "$dir/keycodes.tar.xz" -C "$dir/keycodes" --no-same-owner ./us.json ./th.json
    cp -- "$src/LICENSE" "$dir/LICENSE"
    chmod -R u=rwX,go=rX -- "$dir"
    if ((EUID == 0)); then chown -hR root:root -- "$dir"; fi
    own_root "$OSK_DIR/metadata.json"
}

install_gjs_osk() {
    unpack_gjs_osk
    in_root glib-compile-schemas --strict "/$OSK_DIR/schemas"
    note "GJS OSK installed (pinned, checksum verified)"
}

# Works for units that are real files in /etc/systemd/system, which "systemctl mask" refuses.
mask_unit() {
    local d
    d=$(dest_path "etc/systemd/system/$1")
    mkdir -p -- "${d%/*}"
    command find "$R/etc/systemd/system" -mindepth 2 -maxdepth 2 -type l -name "$1" -delete
    ln -sfn /dev/null "$d"
}

# /etc/localtime sets the clock, but some programs read the name in /etc/timezone. timedatectl changes only the former.
set_timezone() {
    local d
    [[ -f $R/usr/share/zoneinfo/$TB_TZ ]] || die "unknown time zone '$TB_TZ'"
    d=$(dest_path etc/localtime)
    ln -sfn -- "/usr/share/zoneinfo/$TB_TZ" "$d"
    own_root etc/localtime
    write_file etc/timezone <<< "$TB_TZ"
}

# No animations on the login screen: this kernel has no VTs, so logind makes the new session active while the greeter still
# fades out. The paused fade never ends, GDM is never asked to start the session and the login hangs.
write_greeter() {
    local greeter
    greeter=$(dest_path etc/gdm3/greeter.dconf-defaults)
    touch "$greeter"
    sed -i '/^# BEGIN tb330xu$/,/^# END tb330xu$/d' "$greeter"
    cat >> "$greeter" <<'GREETER'
# BEGIN tb330xu
[org/gnome/mutter]
experimental-features=['scale-monitor-framebuffer']
[org/gnome/desktop/interface]
enable-animations=false
[org/gnome/desktop/a11y/applications]
screen-keyboard-enabled=true
[org/gnome/desktop/input-sources]
sources=[('xkb', 'us'), ('xkb', 'th')]
[org/gnome/desktop/session]
idle-delay=uint32 0
[org/gnome/settings-daemon/plugins/power]
sleep-inactive-ac-type='nothing'
sleep-inactive-battery-type='nothing'
power-button-action='nothing'
# END tb330xu
GREETER
    own_root etc/gdm3/greeter.dconf-defaults
}

prune_units() {
    local conf
    for conf in "${PRUNE_UNITS[@]}"; do
        if [[ -e $R/usr/lib/systemd/system/$conf || -e $R/lib/systemd/system/$conf ]]; then
            systemctl --root="$R" disable "$conf"
        fi
    done
}

configure_system() {
    local d conf

    printf 'en_US.UTF-8 UTF-8\nth_TH.UTF-8 UTF-8\n' | write_file etc/locale.gen
    in_root locale-gen
    in_root update-locale "LANG=$TB_LANG"
    set_timezone

    in_root id gdm > /dev/null || die "gdm user missing after installing gdm3"
    in_root groupadd -f render
    in_root usermod -aG render,video "$TB_USER"
    in_root usermod -aG render,video gdm

    set_credential
    printf '[daemon]\nWaylandEnable=true\nAutomaticLoginEnable=false\n' | write_file etc/gdm3/custom.conf
    write_greeter
    echo /usr/sbin/gdm3 | write_file etc/X11/default-display-manager
    d=$(dest_path etc/systemd/system/display-manager.service)
    ln -sfn /usr/lib/systemd/system/gdm.service "$d"
    systemctl --root="$R" set-default graphical.target

    in_root install -d -o "$TB_USER" -g "$TB_GROUP" "$TB_HOME/.config"
    # Root-owned: without a card no user program can fill the internal storage through this directory.
    in_root install -d -o root -g root -m 0755 /mnt /mnt/sdcard
    if [[ ! -e $R$TB_HOME/.config/monitors.xml ]]; then
        d=$(dest_path "${TB_HOME#/}/.config/monitors.xml")
        install -m 0644 -- "$OVERLAY/var/lib/gdm3/.config/monitors.xml" "$d"
        in_root chown "$TB_USER:$TB_GROUP" "$TB_HOME/.config/monitors.xml"
    fi
    if [[ -e $R$TB_HOME/SSD && ! -L $R$TB_HOME/SSD ]]; then die "$TB_HOME/SSD exists and is not a symlink"; fi
    in_root ln -sfn /mnt/sdcard "$TB_HOME/SSD"
    in_root chown -h "$TB_USER:$TB_GROUP" "$TB_HOME/SSD"
    in_root chown -R gdm:gdm /var/lib/gdm3/.config

    # The upstream autologin session without a display manager conflicts with gdm3.
    mask_unit tb330fu-gnome.service
    d=$R/etc/systemd/system/tb330fu-touchd.service
    if [[ -f $d && ! -L $d ]]; then sed -i '/^PartOf=tb330fu-gnome\.service$/d' "$d"; fi

    # zram-generator is the single owner of zram0; the upstream shell service would configure it a second time.
    mask_unit tb330fu-zram.service

    systemctl --root="$R" enable earlyoom.service fstrim.timer tb330xu-ssh-firewall.service \
        tb330xu-sd-recover.service
    if [[ -e $R/usr/lib/systemd/system/NetworkManager.service || -e $R/lib/systemd/system/NetworkManager.service ]]; then
        systemctl --root="$R" enable NetworkManager.service
    fi
    prune_units

    in_root dconf update
    verify_thai_input
    in_root fc-cache -fv > /dev/null
}

# Earlier build steps copy trees with "cp -a", which keeps the UID/GID of the runner. No Ubuntu package owns
# files in /etc or /usr with an ID of 1000 or more, so whatever has one here came from the runner.
fix_runner_ownership() {
    local match=(\( -uid +999 -o -gid +999 \)) n
    n=$( { command find "$R" -maxdepth 1 "${match[@]}" -print0
           command find "$R/etc" "$R/usr" -xdev "${match[@]}" -print0; } | tr -dc '\0' | wc -c)
    ((n > 0)) || return 0
    note "WARNING: $n system paths belonged to a non-system UID/GID (build runner); now root:root"
    command find "$R" -maxdepth 1 "${match[@]}" -exec chown -h root:root {} +
    command find "$R/etc" "$R/usr" -xdev "${match[@]}" -exec chown -h root:root {} +
}

main() {
    local overlay_only=0 arg="" a
    for a in "$@"; do
        case $a in
            --overlay-only) overlay_only=1 ;;
            -*) die "unknown option $a" ;;
            *) [[ -z $arg ]] || die "only one ROOTFS_DIR"; arg=$a ;;
        esac
    done
    [[ -n $arg ]] || die "usage: $0 [--overlay-only] <ROOTFS_DIR>"
    [[ -d $arg ]] || die "not a directory: $arg"
    R=$(realpath -e -- "$arg")
    [[ $R != / && $R != /dev* && $R != /proc* && $R != /sys* ]] || die "refusing to use $R as a rootfs"
    [[ -n $(ls -A -- "$R") ]] || die "rootfs directory is empty: $R"
    [[ $R != "$PORT_DIR" && $R != "$OVERLAY" && $R != "$OVERLAY"/* ]] || die "rootfs must not be the project itself"
    [[ -d $OVERLAY ]] || die "missing $OVERLAY"
    [[ $TB_USER =~ ^[a-z_][a-z0-9_-]*$ && $TB_USER != root ]] || die "invalid TB_USER"
    [[ -z $TB_USER_PASSWORD_HASH ]] || password_hash_format || die "TB_USER_PASSWORD_HASH must be one complete SHA-512 (\$6\$) or yescrypt (\$y\$) hash"
    [[ $TB_PASSWORD_EXPIRE == [01] ]] || die "TB_PASSWORD_EXPIRE must be 0 or 1"
    [[ $TB_ZRAM_BUILTIN == [01] ]] || die "TB_ZRAM_BUILTIN must be 0 or 1"
    [[ $TB_KEEP_CJK == [01] ]] || die "TB_KEEP_CJK must be 0 or 1"
    [[ $TB_LANG == th_TH.UTF-8 || $TB_LANG == en_US.UTF-8 ]] || die "TB_LANG must be th_TH.UTF-8 or en_US.UTF-8"
    [[ $TB_TZ =~ ^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*$ ]] || die "invalid TB_TZ '$TB_TZ'"

    resolve_drm_mode

    if ((overlay_only)); then
        resolve_account 0
        install_overlay
        ((EUID == 0)) || note "WARNING: not root: the installed files belong to $(id -un), not to root; do not ship this tree"
        note "overlay-only: packages, Sarabun, users, services and caches were NOT configured"
        return 0
    fi

    [[ $EUID -eq 0 ]] || die "full mode needs root (or use --overlay-only)"
    local c
    for c in chroot mount umount mountpoint systemctl curl sha256sum realpath python3 patch tar xz; do
        command -v "$c" > /dev/null || die "missing host tool: $c"
    done
    grep -q '^VERSION_CODENAME=noble$' "$R/etc/os-release" 2>/dev/null || die "$R is not an Ubuntu 24.04 (noble) rootfs"
    grep -qx 'arm64' "$R/var/lib/dpkg/arch" 2>/dev/null \
        || grep -q '^Architecture: arm64$' "$R/var/lib/dpkg/status" 2>/dev/null || die "$R is not an arm64 rootfs"
    resolve_account 1

    trap cleanup EXIT
    trap 'exit 130' INT TERM
    prepare_chroot
    require_zram
    check_password_hash
    install_packages
    install_bwrap
    install_overlay
    install_sarabun
    install_gjs_osk
    configure_system
    fix_runner_ownership
    note "done: $R"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi

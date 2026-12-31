#!/usr/bin/env bash
# Apply the audited fixes to disposable upstream workspaces.
set -euo pipefail

usage() {
    echo "Usage: $0 --tb330xu <working-copy> --tb330fu <working-copy>" >&2
    exit 2
}

die() { echo "ERROR: $*" >&2; exit 1; }
xu=
fu=
while (( $# )); do
    (( $# >= 2 )) || usage
    case "$1" in
        --tb330xu) [[ -z "$xu" ]] || usage; xu=$2 ;;
        --tb330fu) [[ -z "$fu" ]] || usage; fu=$2 ;;
        *) usage ;;
    esac
    shift 2
done
[[ -n "$xu" && -n "$fu" ]] || usage

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
fixes="$root/overlay-fixes"
xu=$(cd -- "$xu" && pwd -P)
fu=$(cd -- "$fu" && pwd -P)
reference=/data/user/0/ai.antigem/files/usr/tmp
[[ "$xu" != "$reference/tb330xu-ubuntu" && "$xu" != "$reference/tb330fu-ubuntu" &&
   "$fu" != "$reference/tb330xu-ubuntu" && "$fu" != "$reference/tb330fu-ubuntu" ]] ||
    die "Pass disposable copies of the read-only references"
[[ "$xu" != "$fu" && "$xu" != "$root" && "$fu" != "$root" ]] ||
    die "Each working copy must be a distinct upstream directory"
[[ -f "$xu/scripts/build-rootfs-tb330xu.sh" && -d "$xu/overlay" ]] ||
    die "$xu is missing the TB330XU source layout"
[[ -f "$fu/rootfs/make-image.sh" && -f "$fu/scripts/lib/common.sh" ]] ||
    die "$fu is missing the TB330FU source layout"

temporary=$(mktemp -d)
cleanup() {
    local status=$?
    trap - EXIT
    rm -rf -- "$temporary" || { (( status )) || status=1; }
    if (( status )); then
        echo "Upstream patcher failed (exit $status)" >&2
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Disable repository discovery above a source snapshot without a .git directory.
apply() {
    local target=$1
    shift
    GIT_CEILING_DIRECTORIES="$(dirname -- "$target")" git -C "$target" apply "$@"
}

patch_needed() {
    local target=$1 patch=$2
    if apply "$target" --check "$patch" 2>/dev/null; then
        echo yes
    elif apply "$target" --check --reverse "$patch" 2>/dev/null; then
        echo no
    else
        apply "$target" --check "$patch" || die "Patch context does not match $target"
    fi
}

xu_patch=$(patch_needed "$xu" "$fixes/tb330xu.patch")
fu_patch=$(patch_needed "$fu" "$fixes/tb330fu.patch")

# Validate every overlay path before applying either source patch.
files=()
mapfile -d '' -t paths < <(find "$fixes/etc" "$fixes/usr" -type f -print0)
wait "$!" || die "Cannot list $fixes"
for path in "${paths[@]}"; do
    relative=${path#"$fixes/"}
    destination="$xu/overlay/$relative"
    [[ "$(realpath -m -- "$destination")" == "$destination" && ! -L "$destination" ]] ||
        die "Overlay destination traverses a symlink: $destination"
    [[ ! -e "$destination" || -f "$destination" ]] ||
        die "Overlay destination is not a regular file: $destination"
    files+=("$relative")
    mode=0644
    [[ ! -x "$path" ]] || mode=0755
    mkdir -p -- "$(dirname -- "$temporary/$relative")"
    cp --no-preserve=ownership -- "$path" "$temporary/$relative"
    chmod "$mode" "$temporary/$relative"
done
(( ${#files[@]} )) || die "No overlay files found"

[[ "$xu_patch" == no ]] || apply "$xu" "$fixes/tb330xu.patch"
[[ "$fu_patch" == no ]] || apply "$fu" "$fixes/tb330fu.patch"
for relative in "${files[@]}"; do
    source_file="$temporary/$relative"
    destination="$xu/overlay/$relative"
    if ! cmp -s -- "$source_file" "$destination" ||
       [[ "$(stat -c %a -- "$source_file")" != "$(stat -c %a -- "$destination")" ]]; then
        install -D -m "$(stat -c %a -- "$source_file")" -- "$source_file" "$destination"
    fi
done
printf 'PASS upstream fixes (TB330XU applied=%s, TB330FU applied=%s)\n' "$xu_patch" "$fu_patch"

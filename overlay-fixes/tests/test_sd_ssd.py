"""tb330xu-sd-ssd on a tmpfs "card" in a private mount namespace. No root and no block device."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


TOOL = Path(__file__).resolve().parents[2] / "overlay-pro/usr/local/sbin/tb330xu-sd-ssd"

# Only what needs a real card, real accounts or real file attributes is replaced.
SETUP = r"""
source "$1"; R=$2
MNT=$R/mnt WORK=$R/work STATE=$R/etc/state RUNSTATE=$R/run/mount
DUID=0 DGID=0 DHOME=$R/home CARD_UUID=ABCD-1234 CARD_DEV=/dev/card
as_user() { "$@"; }
same_card() { [[ -n $(mount_at "$MNT") ]]; }
chattr() { if [[ $1 == +i ]]; then stat -c %i -- "$2" >> "$R/immutable"; else : > "$R/immutable"; fi; }
lsattr() { if grep -qx "$(stat -c %i -- "$2")" "$R/immutable"; then echo "----i---- $2"; else echo "--------- $2"; fi; }
insert_card() {
    prepare_mountpoint; mount -t tmpfs -o mode=0755 card "$MNT"; read -r CARD_ID CARD_MM _ <<< "$(mount_at "$MNT")"; prepare_work
}
wrap() { eval "real_$(declare -f "$1")"; }
SRC=$DHOME/Projects CARD_COPY=$MNT/$OFFDIR/projects/${DHOME//\//_}_Projects
"""


class SdTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TB_TEST_DIR"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("home/Projects", "etc", "run"):
            (self.root / name).mkdir(parents=True)
        (self.root / "home/Projects/thesis").write_text("only copy")
        (self.root / "immutable").touch()

    def bash(self, script, expected=0):
        """Everything after 'exit' or a fatal signal is reported by the same shell's namespace, so print it from there."""
        outer = 'bash -c "$0" test "$1" "$2"; rc=$?; ' + r"""
source "$1"; MNT=$2/mnt
echo "MOUNTED=$(mount_at "$MNT" | wc -l)"
for f in "$2"/home/Projects/thesis "$2"/mnt/.tb330xu-offload/projects/*/thesis; do [[ ! -f $f ]] || echo "HAS=${f#"$2"/}"; done
exit $rc"""
        result = subprocess.run(["unshare", "-Ur", "-m", "-pf", "--mount-proc", "bash", "-c", outer, SETUP + script, TOOL, self.root],
                                text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_offload_and_restore(self):
        out = self.bash("""
insert_card
offload_dir projects "$SRC"
[[ $(cat "$CARD_COPY/thesis") == "only copy" ]]
IFS='|' read -r t u src rel ino <<< "$(records)"
restore_dir projects "$src" "$rel" "$ino"
[[ $(cat "$SRC/thesis") == "only copy" && -z $(records) ]]""")
        self.assertIn("HAS=home/Projects/thesis", out)
        self.assertNotIn("HAS=mnt", out)

    def test_failed_offload_puts_the_folder_back(self):
        out = self.bash("""
insert_card
make_stub() { return 1; }
offload_dir projects "$SRC" """, expected=1)
        self.assertIn("HAS=home/Projects/thesis", out)
        self.assertNotIn("HAS=mnt", out)
        self.assertIn("no data was lost", out)

    def test_second_interrupt_does_not_stop_the_rollback(self):
        for signal in ("INT", "TERM", "HUP"):
            with self.subTest(signal=signal):
                self.setUp()
                out = self.bash(f"""
insert_card
wrap recover_one
recover_one() {{ kill -{signal} $BASHPID; real_recover_one "$@"; }}
make_stub() {{ kill -{signal} $BASHPID; }}
offload_dir projects "$SRC" """, expected=130)
                self.assertIn("HAS=home/Projects/thesis", out)
                self.assertNotIn("HAS=mnt", out)

    def test_card_copy_stays_when_it_is_the_only_one(self):
        out = self.bash("""
insert_card
make_stub() { rm -rf -- "$WORK/backup"/*; return 1; }
offload_dir projects "$SRC" """, expected=1)
        self.assertNotIn("HAS=home", out)
        self.assertIn("HAS=mnt/.tb330xu-offload/projects/", out)
        self.assertNotIn("no data was lost", out)

    def test_card_copy_stays_when_another_folder_took_the_place(self):
        out = self.bash("""
insert_card
make_stub() { rm -rf -- "$WORK/backup"/*; mkdir "./$1"; echo other > "./$1/other"; return 1; }
offload_dir projects "$SRC" """, expected=1)
        self.assertIn("HAS=mnt/.tb330xu-offload/projects/", out)

    CARD = """
probe() { [[ $1 == TYPE ]] && echo ext4 || echo ABCD-1234; }
on_card_controller() { :; }
dev_mm() { echo 179:99; }
card_cid() { printf '%032d\\n' 0; }
mount() { command mount -t tmpfs card "$MNT"; }
"""

    def test_unverified_mount_is_undone(self):
        out = self.bash(self.CARD + "cmd_mount /dev/card", expected=1)
        self.assertIn("does not show", out)
        self.assertIn("MOUNTED=0", out)

    def test_mount_is_undone_when_the_table_is_unreadable(self):
        out = self.bash(self.CARD + """
wrap mount_at
mount_at() { [[ ! -e $R/mounted ]] && real_mount_at "$@"; }
mount() { touch "$R/mounted"; command mount -t tmpfs card "$MNT"; }
cmd_mount /dev/card""", expected=1)
        self.assertIn("MOUNTED=0", out)

    # A second tmpfs plays the block device, so that its number is known before it is mounted.
    MOUNTABLE = """
mkdir "$R/fs"; command mount -t tmpfs fs "$R/fs"; TYPE=ext4
probe() { [[ $1 == TYPE ]] && echo "$TYPE" || echo ABCD-1234; }
on_card_controller() { :; }
dev_mm() { mount_at "$R/fs" | cut -d' ' -f2; }
card_cid() { printf '%032d\\n' 0; }
card_state() { if dev_gone "$1"; then echo gone; else echo same; fi; }
dev_gone() { [[ -e $R/pulled ]]; }
dev_name() { echo card; }
mount() {
    if [[ $1 != -t ]]; then command mount "$@"; return; fi
    echo "$4" >> "$R/options"; command mount --bind -o "${DROP_FLAGS:-${4%%,uid=*}}" "$R/fs" "$MNT"
}
flags() { findmnt -rno VFS-OPTIONS "$1"; }
"""

    def test_nothing_runs_from_the_card_itself(self):
        out = self.bash(self.MOUNTABLE + """
for TYPE in ext4 exfat vfat; do cmd_mount /dev/card; flags "$MNT"; umount "$MNT"; done
cat "$R/options" """)
        for line in [line for line in out.splitlines() if line.startswith("rw,")]:
            self.assertLessEqual({"nosuid", "nodev", "noexec"}, set(line.split(",")), line)
        self.assertEqual(len([line for line in out.splitlines() if line.startswith("rw,")]), 6, out)

    def test_mount_without_the_flags_is_undone(self):
        out = self.bash(self.MOUNTABLE + "DROP_FLAGS=nosuid,nodev; cmd_mount /dev/card", expected=1)
        self.assertIn("MOUNTED=0", out)
        self.assertIn("nosuid,nodev,noexec", out)

    ATTACH = """
insert_card
command mount -o remount,bind,noexec "$MNT"
mkdir -p "$DHOME/.local/share/Steam" "$DHOME/.fex-emu"
for d in "$DHOME/.local/share/Steam" "$DHOME/.fex-emu" "$SRC"; do printf '#!/bin/sh\\necho ran\\n' > "$d/run"; chmod 755 "$d/run"; done
flags() { findmnt -rno VFS-OPTIONS "$1"; }
"""

    def test_programs_run_only_from_steam_and_fex(self):
        out = self.bash(self.ATTACH + """
for t in steam fex projects; do offload_dir $t "$(target_dirs $t)"; done
for t in steam fex projects; do d=$(target_dirs $t); echo "$t=$(flags "$d") $("$d/run" 2>/dev/null || echo refused)"; done""")
        found = dict(line.split("=", 1) for line in out.splitlines() if line.split("=")[0] in ("steam", "fex", "projects"))
        for target, result in (("steam", "ran"), ("fex", "ran"), ("projects", "refused")):
            flags, ran = found[target].split()
            self.assertEqual(ran, result, target)
            self.assertLessEqual({"nosuid", "nodev"}, set(flags.split(",")), target)
            self.assertEqual("noexec" in flags.split(","), result == "refused", target)

    def test_folder_with_wrong_flags_is_detached(self):
        # steam comes first and gets too little, projects gets too much
        for target, given in (("steam", "nodev,exec"), ("steam", "nosuid,exec"), ("projects", "nosuid,nodev,exec")):
            with self.subTest(target=target, given=given):
                self.setUp()
                out = self.bash(self.ATTACH + f"""
wrap attach
attach() {{ mount() {{ command mount -c --bind -o "{given}" -- "${{@: -2:1}}" "${{@: -1}}"; }}; real_attach "$@"; }}
offload_dir {target} "$(target_dirs {target})" """, expected=1)
                self.assertIn("no data was lost", out)
                self.assertIn("without the flags", out)

    # "hold" starts a program that keeps something on the card in use.
    HOLD = """
RELEASE_BY=1
hold() { ( cd "$MNT" && exec sleep 5 > /dev/null 2>&1 ) & sleep 0.2; }
"""

    def test_busy_card_stays_mounted_and_names_the_program(self):
        out = self.bash(self.MOUNTABLE + self.HOLD + """
cmd_mount /dev/card; hold; touch "$R/pulled"
( cmd_unmount ) && exit 9
[[ -n $(mount_at "$MNT") && -s $RUNSTATE ]]
kill $!; wait $! || true
cmd_unmount
[[ ! -e $RUNSTATE ]]""")
        self.assertRegex(out, r"mnt is still in use by sleep \(pid \d+\)")
        self.assertIn("MOUNTED=0", out)

    def test_release_waits_for_a_program_that_ends(self):
        out = self.bash(self.MOUNTABLE + self.HOLD + """
cmd_mount /dev/card; hold; ( sleep 0.7; kill $! ) &
RELEASE_BY=5; cmd_unmount""")
        self.assertIn("sleep (pid", out)
        self.assertIn("MOUNTED=0", out)

    def test_new_card_waits_for_the_pulled_one(self):
        out = self.bash(self.MOUNTABLE + self.HOLD + """
cmd_mount /dev/card; hold; touch "$R/pulled"
( cmd_mount /dev/card ) && exit 9
kill $!; wait $! || true
cmd_mount /dev/card""")
        self.assertIn("still in use by sleep", out)
        self.assertIn("MOUNTED=1", out)

    def test_lazy_unmount_is_gone(self):
        self.assertIn("unknown option --lazy", self.bash("cmd_unmount --lazy", expected=1))
        self.assertNotIn("umount -l", TOOL.read_text())

    def test_mapped_file_counts_as_in_use(self):
        out = self.bash("""
python3 -c 'import mmap, os, sys, time
fd = os.open(sys.argv[1], os.O_RDONLY); area = mmap.mmap(fd, 0, prot=mmap.PROT_READ); os.closerange(3, 20); print(flush=True); time.sleep(5)' "$SRC/thesis" > "$R/ready" 2> /dev/null &
while [[ ! -s $R/ready ]]; do sleep 0.1; done
( ensure_idle "$SRC" ) && { kill $!; exit 9; }
kill $!; wait $! || true
ensure_idle "$SRC" """)
        self.assertRegex(out, r"home/Projects is in use by python3\S* \(pid \d+\)")

    def test_mount_that_was_cut_off_is_still_ours(self):
        out = self.bash(self.MOUNTABLE + """
wrap has_flags
( has_flags() { kill -KILL $BASHPID; }; cmd_mount /dev/card ) || true
[[ -n $(mount_at "$MNT") ]]
cmd_unmount""")
        self.assertIn("card released", out)
        self.assertIn("MOUNTED=0", out)

    def test_mount_that_was_cut_off_is_taken_over(self):
        self.bash(self.MOUNTABLE + """
( has_flags() { kill -KILL $BASHPID; }; cmd_mount /dev/card ) || true
cmd_mount /dev/card
read -r id _ < "$RUNSTATE"; [[ $(mount_at "$MNT") == "$id "* ]]""")

    MAIN = """
LOCK=$R/lock; resolve_user() { :; }; load_card() { read -r CARD_ID CARD_MM _ <<< "$(mount_at "$MNT")"; }
same_card() { [[ ! -e $R/pulled && -n $(mount_at "$MNT") ]]; }
"""

    def test_offload_releases_a_card_that_was_pulled_out(self):
        out = self.bash(self.MOUNTABLE + self.MAIN + """
main mount /dev/card
wrap transfer
transfer() { touch "$R/pulled"; return 1; }
main offload projects""", expected=1)
        self.assertIn("card released", out)
        self.assertIn("MOUNTED=0", out)
        self.assertIn("HAS=home/Projects/thesis", out)

    def test_offload_leaves_a_present_card_mounted(self):
        out = self.bash(self.MOUNTABLE + self.MAIN + """
main mount /dev/card
transfer() { return 1; }
main offload projects""", expected=1)
        self.assertIn("MOUNTED=1", out)

    def test_boot_finishes_an_interrupted_move_before_the_login_screen(self):
        unit = (TOOL.parents[3] / "etc/systemd/system/tb330xu-sd-recover.service").read_text().splitlines()
        for line in ("ConditionDirectoryNotEmpty=|/var/lib/tb330xu/backup", "ConditionDirectoryNotEmpty=|/var/lib/tb330xu/staging",
                     "Before=display-manager.service", "ExecStart=/usr/local/sbin/tb330xu-sd-ssd recover", "TimeoutStartSec=20"):
            self.assertIn(line, unit)
        card = (TOOL.parents[3] / "etc/systemd/system/tb330xu-sdcard@.service").read_text().splitlines()
        self.assertIn("After=dev-%i.device local-fs.target tb330xu-sd-recover.service", card)
        self.assertIn("ExecStop=/usr/local/sbin/tb330xu-sd-ssd unmount --service", card)

    def test_programs_of_flatpak_stay_on_internal_storage(self):
        out = self.bash("""
load_card() { die "asked for the card"; }
cmd_offload flatpak""", expected=1)
        self.assertIn("flatpak must stay on internal storage", out)

    def test_flatpak_from_an_earlier_version_can_come_back(self):
        out = self.bash("""
load_card() { die "asked for the card"; }
guard_dirs | grep -qx /var/lib/flatpak
cmd_restore flatpak""", expected=1)
        self.assertIn("asked for the card", out)

    def test_usage_offers_only_what_offload_accepts(self):
        targets = [line for line in self.bash("usage").splitlines() if line.startswith("Targets")]
        self.assertEqual(targets, ["Targets: steam fex projects"])

    BAD_BIND = ATTACH + """
offload_dir projects "$SRC"
umount "$SRC"
command mount -c --bind -o nosuid,nodev,exec -- "$CARD_COPY" "$SRC"
"""

    def test_existing_bind_flags_are_rechecked(self):
        for action in ("apply_binds", "recover_one \"$SRC\""):
            with self.subTest(action=action):
                self.setUp()
                out = self.bash(self.BAD_BIND + action + """
id=$(mount_at "$SRC")
apply_binds
[[ -n $id && $(mount_at "$SRC") == "$id" ]]
echo "FLAGS=$(flags "$SRC")" """)
                flags, = [line[6:] for line in out.splitlines() if line.startswith("FLAGS=")]
                self.assertLessEqual({"nosuid", "nodev", "noexec"}, set(flags.split(",")))

    def test_bad_bind_that_cannot_be_detached_fails_closed(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                self.setUp()
                script = self.BAD_BIND
                if not existing:
                    script += """
umount "$SRC"
mount() { command mount -c --bind -o nosuid,nodev,exec -- "${@: -2:1}" "${@: -1}"; }
"""
                out = self.bash(script + """
umount() { return 1; }
apply_binds""", expected=1)
                self.assertIn("could not be unmounted", out)

    def test_unrelated_mount_at_offload_path_is_left_alone(self):
        self.bash(self.ATTACH + """
offload_dir projects "$SRC"
umount "$SRC"
command mount -t tmpfs foreign "$SRC"
touch "$SRC/foreign"
( apply_binds ) && exit 9
[[ -f $SRC/foreign ]]
( recover_one "$SRC" ) && exit 9
[[ -f $SRC/foreign ]]""")

    def test_format_lock_reacquire_failure_does_not_unmount_unlocked(self):
        out = self.bash(self.MOUNTABLE + self.MAIN + r"""
main mount /dev/card
touch "$R/pulled" "$R/fake_disk"
card_disk() { echo "$R/fake_disk"; }
card_ident() { echo fake; }
format_guard() { :; }
lsblk() { :; }
systemctl() { :; }
wipefs() { exit 9; }
LOCK_WAIT=0
eval "$(declare -f cmd_format | sed 's/\[\[ -t 0 \]\]/true/')"
# Take the lock at the unlock, even on hosts without systemd.
flock() {
    command flock "$@" || return 1
    if [[ $1 == -u ]]; then exec 7>"$LOCK"; command flock -n 7; fi
}
main format-ext4 --yes-destroy-data <<< "ERASE fake_disk" """, expected=1)
        self.assertIn("another tb330xu-sd-ssd is running", out)
        self.assertIn("MOUNTED=1", out)
        self.assertNotIn("card released", out)

    def test_maps_scan_error_is_not_treated_as_idle(self):
        out = self.bash("""
mkdir "$R/badbin"
printf '#!/bin/sh\\nexit 2\\n' > "$R/badbin/grep"
chmod 755 "$R/badbin/grep"
PATH="$R/badbin:$PATH" ensure_idle "$SRC" """, expected=1)
        self.assertIn("cannot list running processes", out)

    def test_unplug_between_mount_and_load_card_cleans_up_stale_mount(self):
        for mode in ("pulled", "ioerr"):
            with self.subTest(mode=mode):
                self.setUp()
                hook = 'touch "$R/pulled"; die "the card was removed"' if mode == "pulled" else 'die "cannot read /dev/card"'
                out = self.bash(self.MOUNTABLE + self.MAIN + f"""
load_card() {{ {hook}; }}
set +e; ( set -e; main mount /dev/card ); rc=$?; set -e
((rc == 1))
[[ ! -e $RUNSTATE ]]""")
                self.assertIn("MOUNTED=0", out)

    def test_signal_during_activation_rolls_back_the_mount(self):
        out = self.bash(self.MOUNTABLE + self.MAIN + """
load_card() { kill -TERM "$BASHPID"; }
main mount /dev/card""", expected=130)
        self.assertIn("MOUNTED=0", out)
        self.assertFalse((self.root / "run/mount").exists())

    def test_failed_bind_remount_does_not_leave_an_unchecked_bind(self):
        # A bind and its option remount can be separate operations.
        self.bash(self.ATTACH + """
offload_dir projects "$SRC"
umount "$SRC"
mount() { command mount -c --bind -- "${@: -2:1}" "${@: -1}"; return 1; }
( apply_binds ) || true
[[ -z $(mount_at "$SRC") ]]""")

    def test_restore_retry_finishes_a_rename_interrupted_before_state_update(self):
        self.bash("""
insert_card
load_card() { :; }
offload_dir projects "$SRC"
( forget_record() { kill -KILL "$BASHPID"; }; cmd_restore projects ) && exit 9
[[ -n $(records) && -f $SRC/thesis ]]
cmd_restore projects
[[ -z $(records) && -f $SRC/thesis ]]""")

    def test_bad_early_bind_does_not_block_other_boot_restores(self):
        out = self.bash(self.ATTACH + """
load_card() { :; }
steam=$(target_dirs steam)
offload_dir steam "$steam"
umount "$steam"
mv -T -- "$SRC" "$(work_path backup "$SRC")"
mount() { command mount -c --bind -o noexec -- "${@: -2:1}" "${@: -1}"; }
umount() { return 1; }
cmd_recover""", expected=1)
        self.assertIn("could not be unmounted", out)
        self.assertIn("HAS=home/Projects/thesis", out)

    def test_mount_rollback_does_not_detach_replacement(self):
        for hook in ('mount() { command mount -t tmpfs foreign "$MNT"; return 1; }',
                     'secure_card() { umount "$MNT"; command mount -t tmpfs foreign "$MNT"; return 1; }',
                     'load_card() { umount "$MNT"; command mount -t tmpfs foreign "$MNT"; die "removed"; }'):
            with self.subTest(hook=hook):
                self.setUp()
                out = self.bash(self.MOUNTABLE + self.MAIN + hook + "\nmain mount /dev/card", expected=1)
                self.assertIn("MOUNTED=1", out)

    def test_rollback_keeps_state_when_mount_table_cannot_be_read(self):
        self.bash(self.MOUNTABLE + self.MAIN + """
load_card() { mount_at() { return 1; }; die "cannot verify mount"; }
( main mount /dev/card ) && exit 9
[[ -s $RUNSTATE && -n $(mount_at "$MNT") ]]
cmd_unmount""")

    def test_recover_preserves_replacement_after_interrupted_restore(self):
        self.bash("""
insert_card
load_card() { :; }
offload_dir projects "$SRC"
IFS='|' read -r t u src rel ino <<< "$(records)"
( forget_record() { kill -KILL "$BASHPID"; }; restore_dir projects "$src" "$rel" "$ino" ) && exit 9
mv "$CARD_COPY" "$CARD_COPY.orig"
mkdir "$CARD_COPY"
echo unrelated > "$CARD_COPY/unrelated"
cmd_recover
[[ -z $(records) && -f $CARD_COPY/unrelated && -f $SRC/thesis ]]""")

    def test_recover_restores_all_pending_folders_before_deleting_stale_backups(self):
        out = self.bash("""
insert_card
load_card() { :; }
mkdir -p "$DHOME/.local/share/Steam"
echo game > "$DHOME/.local/share/Steam/app"
offload_dir steam "$DHOME/.local/share/Steam"
# Leave a stale backup for already-committed steam, and an uncommitted interrupted offload in backup for projects.
mkdir -p "$(work_path backup "$DHOME/.local/share/Steam")"
echo leftover > "$(work_path backup "$DHOME/.local/share/Steam")/big"
mv -T -- "$SRC" "$(work_path backup "$SRC")"
# Simulate the 20s boot timeout interrupting rm -rf while cleaning steam's stale backup.
rm() {
    if [[ "$*" == *Steam* ]]; then echo timeout; kill -TERM $BASHPID; fi
    command rm "$@"
}
( cmd_recover ) || true""")
        self.assertIn("timeout", out)
        self.assertIn("HAS=home/Projects/thesis", out)

    def test_restore_moves_staging_into_place_before_forgetting_record(self):
        out = self.bash("""
insert_card
offload_dir projects "$SRC"
IFS='|' read -r t u src rel ino <<< "$(records)"
mv() {
    if [[ ${1:-} == -T && ${4:-} == "./Projects" ]]; then return 1; fi
    command mv "$@"
}
( restore_dir projects "$src" "$rel" "$ino" ) && exit 9
unset -f mv
[[ -n $(records) && $(cat "$SRC/thesis") == "only copy" ]]""")
        self.assertIn("HAS=mnt/.tb330xu-offload/projects/", out)
        self.assertIn("HAS=home/Projects/thesis", out)
        # And if forget_record fails after mv -T succeeded, cmd_recover finishes dropping the stale record cleanly.
        self.setUp()
        out2 = self.bash("""
insert_card
load_card() { :; }
offload_dir projects "$SRC"
IFS='|' read -r t u src rel ino <<< "$(records)"
wrap forget_record
forget_record() { return 1; }
set +e; ( set -e; restore_dir projects "$src" "$rel" "$ino" ); rc=$?; set -e
((rc == 1))
forget_record() { real_forget_record "$@"; }
cmd_recover
[[ -z $(records) && $(cat "$SRC/thesis") == "only copy" ]]""")
        self.assertIn("HAS=home/Projects/thesis", out2)
        self.assertNotIn("HAS=mnt", out2)


if __name__ == "__main__":
    unittest.main()

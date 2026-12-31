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
        result = subprocess.run(["unshare", "-Ur", "-m", "bash", "-c", outer, SETUP + script, TOOL, self.root],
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


if __name__ == "__main__":
    unittest.main()

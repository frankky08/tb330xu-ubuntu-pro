# Ubuntu 24.04 GNOME สำหรับ Lenovo Tab M11 LTE (`TB330XU`)

Single-OS Ubuntu 24.04 ARM64 สำหรับ `TB330XU` (MediaTek Helio G88 MT6768, Mali-G52 MC2, RAM 8 GB, eMMC 5.1)

ต้นทางที่ pin ไว้:
- [`teemofoxters/tb330xu-ubuntu`](https://github.com/teemofoxters/tb330xu-ubuntu) @ `22389c1`
- [`Barley-Project/tb330fu-ubuntu`](https://github.com/Barley-Project/tb330fu-ubuntu) @ `684d207`

> ⚠️ **สถานะปัจจุบัน (Pre-Flash Gated Source — ยังไม่ได้ทดสอบบนเครื่อง TB330XU จริง)**
> - Revision ก่อนหน้า (`3fa809c`) ผ่าน **GitHub Actions Build + Mandatory QEMU Pre-Flight Gate** แล้ว (run `52700072881`)
> - Revision ปัจจุบันเพิ่มชุดแก้ไข **Pre-Flash Tiger Team Audit (Phase 2)** ครบทั้ง GKI non-`devtmpfs` udev/ZRAM, GDM GPU fallback + greeter power/OSK, FAT32 UTF-8, active slot `a/b`, และชุดปรับแต่งประสิทธิภาพ — ต้องรัน CI + QEMU Gate ซ้ำบน commit ใหม่ก่อนนำไปทดสอบบนแท็บเล็ตจริง (ดู [`CHECKPOINT.md`](CHECKPOINT.md))

## สิ่งที่ใส่ไว้ในซอร์ส

- **Thai Desktop:** `th_TH.UTF-8` + `en_US.UTF-8`, keyboard `xkb us` + `xkb th` (สลับด้วย Super+Space หรือปุ่มภาษาบนคีย์บอร์ดบนจอ) ส่วน `ibus-libthai` ติดตั้งไว้แต่ต้องเพิ่มเองใน Settings
- **Fonts:** Noto (`Noto Sans Thai`, `Noto Looped Thai`, `Noto Serif Thai`), TLWG, Ubuntu, Sarabun (pin + checksum), Noto Color Emoji
- **9 native apps (`.deb`, ไม่มี snap):** Firefox (Mozilla APT repo + `MOZ_ENABLE_WAYLAND=1`), Nautilus (พร้อม GKI `bwrap` fallback และตัด `/mnt/sdcard` ออกจาก `tracker-miner-fs-3`), GNOME Terminal, Software (ปิด background autostart), Calculator, File Roller, System Monitor, Tweaks, Extension Manager
- **Performance & GKI Runtime:** ZRAM `zstd` (`min(ram, 4096)` พร้อม non-`devtmpfs` generator + `/dev/zram0` node drop-in), tuned `sysctl`, `earlyoom`
- **Display & Login:** 90 Hz scale 1.5, GDM3 Wayland (`Wants=tb330fu-gpu.service` fallback ปลอดภัย ไม่บล็อกหน้า Login), On-Screen Keyboard เปิดตั้งแต่วินาทีแรกที่หน้า GDM พร้อมปิด auto-suspend / screen-blank lock
- **คีย์บอร์ดบนจอ:** GJS OSK (pin + checksum + patch ใน `vendor/gjs-osk/`) เต็มความกว้าง สูง 30% ของจอ มี `Esc`, แถวตัวเลข, `Ctrl`, `Alt`, ลูกศร หน้า login และหน้าจอล็อกใช้คีย์บอร์ดเดิมของ GNOME ซึ่งกลับมาบนเดสก์ท็อปเองเมื่อปิด extension
- **Power & Lid:** `tb330xu-powersave` (แยก `backlight unknown` ออกจาก `screen off` และไม่จำเพดานความถี่ภายนอกค้าง) + `logind` lid switch ตั้งเป็น `lock` แทน `suspend` ที่ยังไม่รับรอง
- **MicroSD (offload ยังไม่ผ่านการทดสอบฮาร์ดแวร์):** `tb330xu-sd-ssd` เฉพาะ controller `mmc@11240000` (`ext4`, `exfat`, และ `vfat` พร้อม `utf8` สำหรับชื่อไฟล์ภาษาไทย)

## Build ผ่าน GitHub Actions (ทำจากมือถือได้)

Repo: [`frankky08/tb330xu-ubuntu-pro`](https://github.com/frankky08/tb330xu-ubuntu-pro) (`main`)

- **push เข้า `main`** รันเฉพาะ build + QEMU Pre-Flight Gate **ไม่ publish Release**
- **Release** ออกได้ทางเดียว: **Run workflow** (`workflow_dispatch`) โดยเปิด `publish_release` และ job `build-and-test` ผ่าน

| input | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| `build_mdrm` | ปิด | ปิด = `simpledrm`, เปิด = `mdrm` (ยังไม่เคยบูตบนเครื่องจริง) |
| `publish_release` | ปิด | เปิด = สร้าง GitHub Release หลัง gate ผ่าน |
| `confirm_hw_verified` | ปิด | ปิด = **pre-release**; เปิดเฉพาะเมื่อทดสอบ revision และ DRM mode นี้บนแท็บเล็ตแล้ว รวม Panfrost และ 90 Hz |

1. เปิด repo ใน browser → **Actions** → **Build and test TB330XU Ubuntu** → **Run workflow**
2. job `build-and-test` ต้องเขียวครบทุกขั้น โดยเฉพาะ **Mandatory QEMU Pre-Flight Gate** และ **Package gated images**
3. ดาวน์โหลดจาก artifact `tb330xu-release` (หรือหน้า **Releases** เมื่อเปิด `publish_release`):
   - `MANIFEST.txt`, `SHA256SUMS.txt`, `fetch-stock-xu.py`, `vendor_boot_tb330xu_ubuntu.img`, `rootfs_tb330xu.simg.zst` (หรือ `.part-*`)
   - log: `tb330xu-qemu-serial` (เก็บ 7 วัน), raw ext4: `tb330xu-rootfs-ext4` (เก็บ 7 วัน)

*(หมายเหตุ: QEMU Gate ใช้ generic ARM64 kernel จึงต้องตรวจซ้ำบนฮาร์ดแวร์ TB330XU จริงสำหรับ GKI kernel, Panfrost 90 Hz, เสียง และ LTE)*

## ตรวจไฟล์ แตกอิมเมจ และดึงไฟล์ศูนย์คู่กัน (`boot-debug.img` + `vbmeta.img`)

วางไฟล์ทั้งหมดของ release ไว้ในโฟลเดอร์เดียวกันบนเครื่อง PC ที่ใช้ flash:

```bash
# 1. ตรวจ checksum ของไฟล์ในชุด release (ต้อง OK ทุกบรรทัด)
sha256sum -c SHA256SUMS.txt

# 2. รวมไฟล์เฉพาะกรณีถูกแบ่งเป็น .part-* (เมื่อขนาดเกิน 1900 MiB)
cat rootfs_tb330xu.simg.zst.part-* > rootfs_tb330xu.simg.zst

# 3. แตกไฟล์ด้วย -dk (เก็บไฟล์ .zst ต้นฉบับไว้ ไม่ลบทิ้ง) แล้วตรวจ SHA-256 ของ .simg เทียบกับ MANIFEST.txt
zstd -dk rootfs_tb330xu.simg.zst
sha256sum rootfs_tb330xu.simg
grep -A1 '^Decompressed sparse rootfs' MANIFEST.txt

# 4. ดึง boot-debug.img (kernel gda) และ vbmeta.img ของศูนย์ ZUI 17.0.102 ROW (สคริปต์ตรวจ SHA-256 ให้อัตโนมัติ)
python3 fetch-stock-xu.py stock_xu
```

ค่า SHA-256 ของไฟล์ศูนย์ ZUI 17.0.102 ROW ที่ต้องตรงกับ `MANIFEST.txt` ทุกตัวอักษร:
- `stock_xu/boot-debug.img`: `501ace903150680784f5d9b073af7e0ac2d552c94990d42821ff987f4842abbd`
- `stock_xu/vbmeta.img`: `33287032a1b972c86e7ce63364f5c2b8ea206ad9f6665b1978625cb9ff9667c5`

> **สำคัญมาก (`gda` vs `g94`):** โมดูลทั้งหมดใน `vendor_boot_tb330xu_ubuntu.img` และ rootfs ถูกสร้างคู่กับ GKI debug kernel (`6.6.30-android15-8-gda510ce0fdcf-4k` จาก `stock_xu/boot-debug.img`) **ห้าม**แฟลชแต่ `vendor_boot` โดยปล่อย `boot` เป็น production kernel (`g94`) เดิมของโรงงานเด็ดขาด เพราะ stage1 จะโหลดโมดูลไม่ผ่านและหยุดบูต

## Backup / Flash / Rollback

**Single-OS เท่านั้น ไม่มี dual-boot** การ flash `userdata` จะ **ลบ Android และข้อมูลในเครื่องทั้งหมด**

### ห้าม flash หรือ erase เด็ดขาด

`md1img_a/b`, `nvram`, `nvdata`, `nvcfg`, `protect1/2`, `proinfo`, `persist`, `seccfg`, `preloader`, `lk_a/b`, `dtbo_a/b`, `expdb`

พาร์ทิชันเหล่านี้เก็บ IMEI, ค่า calibration RF/Wi-Fi/BT และ bootloader

### ข้อกำหนดก่อนเริ่ม

- Unlocked bootloader
- เครื่องอยู่บนฐานเฟิร์มแวร์ศูนย์ **ZUI 17.0.102 ROW (Android 15)**
- สำรองข้อมูลส่วนตัวออกจากแท็บเล็ตครบแล้ว และมีไฟล์ stock ROM `TB330XU_ROW_OPEN_USER_V5_V_ZUI_17.0.102_ST_250416.zip` เก็บไว้สำหรับกู้เครื่อง

### 1. Backup ทั้ง active slot (อ่านอย่างเดียว)

ใช้ [`mtkclient`](https://github.com/bkerler/mtkclient) ใน BROM mode (ปิดเครื่องสนิท กด Vol+ และ Vol- ค้างแล้วเสียบสาย USB) เพื่อสำรองทั้ง slot `a` และ `b` (หรือ slot ที่ใช้งานจริง):

```bash
sudo python3 mtk.py r boot_a,vendor_boot_a,dtbo_a,vbmeta_a,boot_b,vendor_boot_b,dtbo_b,vbmeta_b \
  backup_boot_a.img,backup_vendor_boot_a.img,backup_dtbo_a.img,backup_vbmeta_a.img,backup_boot_b.img,backup_vendor_boot_b.img,backup_dtbo_b.img,backup_vbmeta_b.img
sha256sum backup_*.img > backup.sha256
```

เก็บไฟล์ backup และ `backup.sha256` ไว้นอกแท็บเล็ตก่อนทำขั้นตอนถัดไป

### 2. ตรวจ Active Slot (`a` หรือ `b`) และ Flash ด้วย `fastboot`

> **⛔ คำเตือนสำคัญ: ห้ามรัน `fastboot -w`, `fastboot erase userdata`, หรือ `fastboot format userdata` เด็ดขาด!**
> `stage1.sh` ค้นหา Ubuntu rootfs จาก `LABEL=TB330XU_UBUNTU` และ `UUID=7292ba20-d80a-45be-8002-000000000024` บน `userdata` หากรัน `fastboot -w` หรือสั่ง format ทับ ป้ายชื่อและ UUID จะหายทันทีและเครื่องจะหยุดบูต (หลังบูตเข้า Ubuntu ครั้งแรก `tb330fu-growfs.service` จะขยาย ext4 เต็มความจุ `userdata` ให้อัตโนมัติเอง)

ตรวจ active slot ก่อนทุกครั้ง แล้วแฟลชลง **slot ที่ active อยู่จริง** (`a` หรือ `b`):

```bash
fastboot getvar unlocked          # ต้องเป็น yes
fastboot getvar current-slot      # ดูว่าเป็น a หรือ b แล้วตั้งตัวแปร SLOT ให้ตรง

SLOT=a                            # เปลี่ยนเป็น SLOT=b หาก current-slot รายงาน b
fastboot --disable-verity --disable-verification flash "vbmeta_${SLOT}" stock_xu/vbmeta.img
fastboot flash "boot_${SLOT}" stock_xu/boot-debug.img
fastboot flash "vendor_boot_${SLOT}" vendor_boot_tb330xu_ubuntu.img
fastboot flash userdata rootfs_tb330xu.simg
fastboot reboot
```

*(สำหรับการนำขึ้นทดสอบเครื่องจริงครั้งแรก แนะนำให้ฝัง SSH public key ลงใน rootfs ก่อนแฟลช — ดูหัวข้อด้านล่าง — เพื่อให้เข้าตรวจ `journalctl`/`dmesg` ผ่านสาย USB-NCM `192.168.7.2` ได้ทันทีแม้หน้าจอมีปัญหา)*

### Login แรก & ทางเลือก SSH สำหรับทดสอบฮาร์ดแวร์

อิมเมจจาก workflow ล็อกรหัสของบัญชี `ubuntu` (`!`), ปิด autologin และตั้ง SSH เป็น key-only (`PasswordAuthentication no`):

1. บูตครั้งแรก `tb330xu-first-login` สุ่มรหัสใช้ครั้งเดียว 8 ตัว (`a-z` ไม่มี `i`, `l`, `o`) เฉพาะเครื่องนั้นและแสดงบนแบนเนอร์หน้า Login (GDM) **ใครเห็นหน้าจอก็เห็นรหัส** ควรล็อกอินทันที
2. หน้า GDM เปิดแป้นพิมพ์บนหน้าจอ (On-Screen Keyboard) ให้อัตโนมัติ — แตะช่องรหัสผ่านเพื่อพิมพ์และตั้งรหัสผ่านใหม่ของตนเอง
   - *Fallback ฮาร์ดแวร์:* หากทัชสกรีนขัดข้องระหว่างตั้งรหัสครั้งแรก สามารถเสียบคีย์บอร์ด USB-C (ผ่านตัวแปลง OTG) พิมพ์ที่หน้า GDM ได้ทันที (`CONFIG_USB_HID=y` + `tb330fu-otg.service`)
3. **สำหรับนักพัฒนา/ผู้ทดสอบเครื่องจริง (`TB_SSH_PUBKEY`):** หากต้องการเข้า SSH ผ่าน USB-NCM (`ssh ubuntu@192.168.7.2`) ตั้งแต่วินาทีแรกที่บูตโดยไม่ต้องพึ่งหน้าจอ สามารถส่ง `TB_SSH_PUBKEY=/path/to/id_ed25519.pub` ตอน build rootfs (หรือแปลง `simg2img` → mount `ext4` บน Linux PC เพื่อวาง `/home/ubuntu/.ssh/authorized_keys` owner `1000:1000` mode `0600` แล้วแปลงกลับด้วย `img2simg` ก่อนแฟลช) ผู้ที่ build แบบส่วนตัวสามารถส่ง `TB_USER_PASSWORD_HASH` (`$6$` หรือ `$y$`) ให้ `scripts/apply-tb330xu-pro-layer.sh` ได้เช่นกัน (ห้ามใส่ hash ลง repo)
4. **SSH เปิดเฉพาะสาย USB (`usb0`):** Wi-Fi และเครือข่ายอื่นถูกปฏิเสธทั้ง IPv4 และ IPv6 เปิดเองด้วย `sudo tb330xu-ssh-wifi on` ปิดด้วย `off` และดูสถานะด้วย `status` ค่านี้อยู่ต่อหลังรีบูต

### 3. Rollback

คืนพาร์ทิชันของ slot เดิม (`a` หรือ `b` ตามที่แฟลชไว้) ผ่าน `fastboot` หรือ `mtkclient` ใน BROM mode:

```bash
sudo python3 mtk.py w vendor_boot_a backup_vendor_boot_a.img
sudo python3 mtk.py w boot_a backup_boot_a.img
sudo python3 mtk.py w vbmeta_a backup_vbmeta_a.img
sudo python3 mtk.py reset
```

การคืน boot chain **ไม่คืน `userdata`** หากต้องการกลับไปใช้ Android ต้องแฟลช stock firmware `ZUI 17.0.102 ROW` (ห้ามเลือกโหมด `Format All + Download` เด็ดขาด เพื่อรักษาพาร์ทิชัน IMEI/NVRAM)

## MicroSD: `tb330xu-sd-ssd`

> **SD offload ยังไม่ผ่านการทดสอบบนฮาร์ดแวร์จริง** ช่อง MicroSD (`11240000.mmc`) ยังติด `block_bad_card = 1` อย่าย้ายข้อมูลที่มีชุดเดียวลงการ์ด จนกว่าจะทดสอบ mount, `offload` และ `restore` บนแท็บเล็ตผ่าน

การ์ด `ext4` / `exfat` / `vfat` (FAT32 mount พร้อม `utf8` รองรับชื่อไฟล์ภาษาไทยครบถ้วน) จะถูก mount อัตโนมัติที่ `/mnt/sdcard` (ลิงก์ `~/SSD`)
- *หมายเหตุระบบไฟล์:* GKI kernel ของแท็บเล็ตไม่รองรับ `NTFS` โดยตรง หากนำการ์ดจาก Windows/มือถือมาเสียบ แนะนำให้ใช้ `exFAT` หรือ `FAT32` (หรือฟอร์แมตเป็น `ext4` เมื่อต้องการใช้ฟีเจอร์ Offload)

```bash
tb330xu-sd-ssd status                 # sudo ถ้าต้องการเห็น UUID ครบ
sudo tb330xu-sd-ssd mount             # หรือ mount /dev/mmcblk1p1
sudo tb330xu-sd-ssd unmount           # ก่อนถอดการ์ด
```

### Format

**ลบทั้งการ์ด** ไม่มีการ format อัตโนมัติ ต้องรันใน terminal และพิมพ์ยืนยัน `ERASE mmcblkN` ตามที่หน้าจอแสดง

```bash
sudo tb330xu-sd-ssd format-ext4 --yes-destroy-data
```

บนการ์ด `ext4` ให้เก็บไฟล์ส่วนตัวใน `/mnt/sdcard/data`

การ์ดทุกชนิด mount แบบ `nosuid,nodev,noexec` จึงรันโปรแกรมหรือสคริปต์จากการ์ดโดยตรงไม่ได้ ยกเว้นโฟลเดอร์ `steam` กับ `fex` ที่ offload ไว้ ซึ่งยังเป็น `nosuid,nodev` (`projects` รันไม่ได้ ให้ `restore` กลับมาก่อน)

### Offload / Restore (เฉพาะ `ext4`)

Target: `steam`, `fex`, `projects`

```bash
sudo tb330xu-sd-ssd offload projects
sudo tb330xu-sd-ssd restore projects
sudo tb330xu-sd-ssd recover           # ถ้าถูกขัดจังหวะ เช่น ไฟดับ
```

- ถ้ามีโปรแกรมใช้การ์ดอยู่ `unmount` จะบอกชื่อโปรแกรมกับ pid และลองใหม่ราว 12 วินาที ถ้าดึงการ์ดออกทั้งที่ยังใช้อยู่ การ์ดใบใหม่จะ mount ไม่ได้จนกว่าจะปิดโปรแกรมนั้นแล้วเสียบใหม่ (หรือสั่ง `mount`)
- ถ้าไฟดับระหว่างย้าย บูตถัดไปจะนำโฟลเดอร์กลับมาเองก่อนหน้า login
- ปิดโปรแกรมที่ใช้โฟลเดอร์นั้นก่อนย้าย และสั่ง `restore` ก่อนฟอร์แมตการ์ดที่มีข้อมูล offload
- `flatpak` ย้ายลงการ์ดไม่ได้แล้ว เพราะ `/var/lib/flatpak` เก็บโปรแกรมของทุกบัญชี และการ์ดถอดไปแก้ที่เครื่องอื่นได้ ถ้าเคยย้ายไว้ โปรแกรมจะรันจากการ์ดไม่ได้ ให้สั่ง `restore flatpak`
- `waydroid` ถูกถอดออกจากเป้าหมาย offload เพื่อความปลอดภัย (root รันไฟล์อิมเมจของมัน) และการ์ดที่มี record เก่าของ `waydroid` จะถูกป้องกันไม่ให้ `format-ext4` ลบทับโดยไม่ตั้งใจ

## สถานะการยืนยัน & ความเสี่ยงคงเหลือ

ดูรายละเอียดครบทุกเฟสใน [`CHECKPOINT.md`](CHECKPOINT.md):
- **ตรวจแล้วในซอร์ส + CI/QEMU Gate + GKI VM Harness:** commit `3fa809c` ผ่าน GitHub Actions + QEMU Gate run `52700072881` แล้ว และชุดแพตช์ Phase 2 ปิดช่องโหว่จาก Pre-Flash Tiger Team Audit ทั้ง GKI non-`devtmpfs` udev/ZRAM, GDM GPU fallback + greeter power/idle, active slot `a/b`, FAT32 `utf8`, และ `tb330xu-powersave`
- **ต้องรันบน CI & ทดสอบบน TB330XU จริง:** หลัง push commit ของ Phase 2 ต้องรอให้ GitHub Actions + QEMU Gate เขียวอีกครั้ง จากนั้นจึงทดสอบบนเครื่อง TB330XU จริง (สำรองพาร์ทิชันก่อนทุกครั้ง)
- **ความเสี่ยงคงเหลือที่ต้องตระหนัก:**
  - โปรแกรมใน `steam` และ `fex` ที่ offload ลงการ์ดถอดได้ อาจถูกแก้ไขจากคอมพิวเตอร์เครื่องอื่นก่อนเสียบกลับ (รันด้วยสิทธิ์ผู้ใช้ ไม่ใช่ root)
  - ข้อมูลที่แอปแอบเขียนหลังรอบตรวจ checksum สุดท้ายก่อนสลับโฟลเดอร์ใน `offload`/`restore` อาจตกหล่น (จึงต้องปิดแอปก่อนรันเสมอ)
  - S3 `suspend` ถูกปิดไว้เป็นค่าเริ่มต้นทั้งหน้า GDM, เดสก์ท็อป และฝาพับแม่เหล็ก (`HandleLidSwitch=lock`) จนกว่าจะยืนยันการปลุกเครื่องบนฮาร์ดแวร์จริง

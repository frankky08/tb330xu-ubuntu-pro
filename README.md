# Ubuntu 24.04 GNOME สำหรับ Lenovo Tab M11 LTE (`TB330XU`)

Single-OS Ubuntu 24.04 ARM64 สำหรับ `TB330XU` (MT6768, RAM 8 GB)

ต้นทางที่ pin ไว้:
- [`teemofoxters/tb330xu-ubuntu`](https://github.com/teemofoxters/tb330xu-ubuntu) @ `22389c1`
- [`Barley-Project/tb330fu-ubuntu`](https://github.com/Barley-Project/tb330fu-ubuntu) @ `684d207`

> ⚠️ **ยังไม่พร้อมใช้งานจริง และยังไม่แนะนำให้ flash**
> ยังไม่เคย build บน GitHub Actions ไม่เคยรัน QEMU Gate และไม่เคยทดสอบ build นี้บนเครื่องจริง
> การแก้รอบสุดท้ายตรวจในเครื่องเท่านั้น: Auditor #25 ตรวจซ้ำไม่ได้เพราะ credit ของ workspace หมด (ดู [สถานะการยืนยัน](#สถานะการยืนยัน))

## สิ่งที่ใส่ไว้ในซอร์ส

- **Thai Desktop:** `th_TH.UTF-8` + `en_US.UTF-8`, `ibus-libthai`, keyboard `xkb us` + `xkb th` (สลับด้วย Super+Space)
- **Fonts:** Noto, TLWG, Sarabun (pin + checksum), Noto Color Emoji
- **9 native apps (`.deb`, ไม่มี snap):** Firefox (Mozilla APT repo), Nautilus, GNOME Terminal, Software, Calculator, File Roller, System Monitor, Tweaks, Extension Manager
- **Performance:** ZRAM `zstd` (`min(ram, 4096)`), tuned `sysctl`, `earlyoom`
- **Display:** 90 Hz scale 1.5, GDM3 / Mutter / Panfrost
- **Power:** `tb330xu-powersave` (ลด CPU frequency เมื่อ `bl_power=4`)
- **MicroSD:** `tb330xu-sd-ssd` เฉพาะ controller `mmc@11240000`

## Build ผ่าน GitHub Actions (ทำจากมือถือได้)

โปรเจกต์นี้ยังไม่เป็น git repository ต้อง push ขึ้น GitHub ก่อน

- **push เข้า `main`** (ทุกไฟล์ รวมเอกสาร) รันเฉพาะ build + QEMU Gate **ไม่ publish Release**
- **Release** ออกได้ทางเดียว: **Run workflow** (`workflow_dispatch`) โดยเปิด `publish_release` และ job `build-and-test` ผ่าน

| input | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| `build_mdrm` | ปิด | ปิด = `simpledrm`, เปิด = `mdrm` (ยังไม่เคยบูตบนเครื่องจริง) |
| `publish_release` | ปิด | เปิด = สร้าง GitHub Release หลัง gate ผ่าน |
| `confirm_hw_verified` | ปิด | ปิด = **pre-release**; เปิดเฉพาะเมื่อทดสอบ revision และ DRM mode นี้บนแท็บเล็ตแล้ว รวม Panfrost และ 90 Hz |

pre-release บน repo สาธารณะก็ดาวน์โหลดได้ทุกคน และ workflow ตรวจค่า `confirm_hw_verified` เองไม่ได้

1. เปิด repo ใน browser → **Actions** → **Build and test TB330XU Ubuntu** → **Run workflow**
2. job `build-and-test` ต้องเขียว โดยเฉพาะ **Mandatory QEMU Pre-Flight Gate** และ **Package gated images**
3. ดาวน์โหลด
   - artifact `tb330xu-release` ท้ายหน้า run
   - หรือ **Releases** → `tb330xu-<run id>-<attempt>` (เฉพาะเมื่อเปิด `publish_release`)
   - log: `tb330xu-qemu-serial` (เก็บ 7 วัน), raw ext4: `tb330xu-rootfs-ext4` (เก็บ 7 วัน)

QEMU Gate ใช้ generic ARM64 kernel จึง **ไม่ได้** พิสูจน์ kernel, GPU หรือ driver ของแท็บเล็ต

## ตรวจและประกอบไฟล์

วางไฟล์ทั้งหมดของ release ไว้โฟลเดอร์เดียวกัน:

```bash
sha256sum -c SHA256SUMS.txt        # ต้อง OK ทุกบรรทัด

# ทำเฉพาะเมื่อมีไฟล์ .part-*
cat rootfs_tb330xu.simg.zst.part-* > rootfs_tb330xu.simg.zst

zstd -d rootfs_tb330xu.simg.zst    # ได้ rootfs_tb330xu.simg
```

ไฟล์จะถูกแบ่งเมื่อใหญ่กว่า 1900 MiB (ชิ้นละไม่เกิน 1900 MiB)

## Backup / Flash / Rollback

**Single-OS เท่านั้น ไม่มี dual-boot** การ flash `userdata` จะ **ลบ Android และข้อมูลในเครื่องทั้งหมด**

### ห้าม flash หรือ erase เด็ดขาด

`md1img_a/b`, `nvram`, `nvdata`, `nvcfg`, `protect1/2`, `proinfo`, `persist`, `seccfg`, `preloader`, `lk_a/b`, `dtbo_a/b`, `expdb`

พาร์ทิชันเหล่านี้เก็บ IMEI, ค่า calibration และ bootloader

### ข้อกำหนดก่อนเริ่ม

- Unlocked bootloader
- Stock firmware ZUI 17 (Android 15); upstream ระบุ `17.0.102` ROW
- คัดลอกข้อมูลส่วนตัวออกจากเครื่องแล้ว
- มี stock firmware ครบชุดของรุ่นนี้สำหรับกู้เครื่อง

### 1. Backup (อ่านอย่างเดียว)

ใช้ [`mtkclient`](https://github.com/bkerler/mtkclient) ใน BROM mode (ปิดเครื่อง กด Vol+ และ Vol- แล้วเสียบ USB)
ตัวอย่างสำหรับ slot `a` ถ้า active slot เป็น `b` ให้เปลี่ยน `_a` เป็น `_b`:

```bash
sudo python3 mtk.py r boot_a,vendor_boot_a,dtbo_a,vbmeta_a \
  backup_boot_a.img,backup_vendor_boot_a.img,backup_dtbo_a.img,backup_vbmeta_a.img
```

เก็บไฟล์ backup ไว้นอกแท็บเล็ต และบันทึก `sha256sum` ของแต่ละไฟล์

### 2. Flash — ยังไม่แนะนำให้ทำ

**ช่องว่างที่ยังไม่ปิด:**
- ยังไม่ผ่าน CI, QEMU Gate และการทดสอบบนเครื่องจริง
- ผลลัพธ์ของ workflow มีแค่ `vendor_boot` และ rootfs **ไม่มี `boot_tb330xu.img` และ `vbmeta.img`**
- ขั้นตอน upstream ใช้ทั้งสองไฟล์ (`vbmeta.img` จาก stock firmware) และไม่พบ script ที่สร้าง `boot_tb330xu.img`

ต้องยืนยันเรื่อง boot image ก่อน คำสั่งด้านล่างมาจาก `README.en.md` ของ upstream เฉพาะส่วนที่มีไฟล์ และ **ทีมยังไม่เคยรัน**:

```bash
fastboot --disable-verity --disable-verification flash vbmeta_a stock_xu/vbmeta.img
fastboot flash vendor_boot_a vendor_boot_tb330xu_ubuntu.img
fastboot flash userdata rootfs_tb330xu.simg
```

### Login แรก (ไม่มีรหัสร่วมกันทุกเครื่อง)

อิมเมจจาก workflow ล็อกรหัสของบัญชี `ubuntu` (`!`) และปิด autologin

1. บูตครั้งแรก `tb330xu-first-login` สุ่มรหัสใช้ครั้งเดียว 8 ตัว (a-z ไม่มี `i`, `l`, `o`) เฉพาะเครื่องนั้น
2. รหัสแสดงบนหน้า Login (GDM) **ใครเห็นหน้าจอก็เห็นรหัส** ควรเข้าใช้ทันที
3. Login ด้วยรหัสนั้น ระบบบังคับตั้งรหัสใหม่

ผู้ที่ build เองแบบ private ส่ง `TB_USER_PASSWORD_HASH` (SHA-512 `$6$` หรือ yescrypt `$y$`) ให้ `scripts/apply-tb330xu-pro-layer.sh` แทนได้
รหัสจะหมดอายุตั้งแต่แรก เว้นแต่ตั้ง `TB_PASSWORD_EXPIRE=0` (ทุกเครื่องจากอิมเมจนั้นจะใช้รหัสเดียวกัน)
workflow ปัจจุบันไม่ส่งตัวแปรทั้งสองนี้ ห้ามใส่ hash ลง repo

### 3. Rollback (ยังไม่เคยทดสอบ)

```bash
sudo python3 mtk.py w vendor_boot_a backup_vendor_boot_a.img
sudo python3 mtk.py w boot_a backup_boot_a.img     # เฉพาะเมื่อเคยเปลี่ยน boot
sudo python3 mtk.py w vbmeta_a backup_vbmeta_a.img
sudo python3 mtk.py reset
```

การคืน boot chain **ไม่คืน `userdata`** ต้อง flash stock firmware เพื่อกลับไป Android และข้อมูลเดิมจะหาย
ตอน flash stock ต้องไม่เลือก format-all และไม่แตะพาร์ทิชันต้องห้าม

## MicroSD: `tb330xu-sd-ssd`

การ์ด `ext4` / `exfat` / `vfat` mount อัตโนมัติที่ `/mnt/sdcard` (ลิงก์ `~/SSD`)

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

บนการ์ด `ext4` ให้เก็บไฟล์ของคุณใน `/mnt/sdcard/data`

### Offload / Restore (เฉพาะ `ext4`)

Target: `flatpak`, `steam`, `fex`, `projects`

```bash
sudo tb330xu-sd-ssd offload projects
sudo tb330xu-sd-ssd restore projects
sudo tb330xu-sd-ssd recover           # ถ้าถูกขัดจังหวะ เช่น ไฟดับ
```

- ปิดโปรแกรมที่ใช้โฟลเดอร์นั้นก่อน
- `restore` ก่อน format การ์ดที่มีข้อมูล offload
- `waydroid` ถูกถอดเพื่อความปลอดภัย (root รันไฟล์ของมัน) record เก่าจะทำให้ `format-ext4` ปฏิเสธ

## สถานะการยืนยัน

ตารางปิดงานรายข้อและผลทดสอบอยู่ใน [`CHECKPOINT.md`](CHECKPOINT.md)

### A. ตรวจแล้วในเครื่อง (ซอร์สและ mock)

- จาก 27 ข้อของ Auditor: **20 ข้อ Auditor ยืนยันปิด**, **6 ข้อแก้แล้วแต่ตรวจเองในทีม**, **1 ข้อ (`HIGH-12`) มีข้อจำกัดคงเหลือ**
- รายงาน Auditor ฉบับล่าสุด (#23) ให้ **FAIL** การแก้หลังจากนั้นยังไม่มีผู้ตรวจอิสระ (#25 ติด credit หมด)
- ไม่ได้ทดสอบ mount / format / bind หรือบูตจริง

### B. CI + QEMU Gate — ยังไม่ได้รัน

- Build kernel modules, `vendor_boot`, rootfs 8 GiB
- ติดตั้งแพ็กเกจ ARM64 จริง
- Layer 1 (chroot) และ Layer 2 (QEMU boot)
- Packaging, checksum, release

### C. ต้องใช้ TB330XU จริง — ยังไม่ได้ทดสอบ

- Boot, 90 Hz, Panfrost, GDM, รหัสแรกเข้า, touch, ปากกา
- แป้นไทย, เสียง, LTE, กล้อง, sensors, Wi-Fi / BT
- USB-PD, thermal, suspend, ZRAM ของ kernel จริง
- MicroSD: hotplug, สลับการ์ด, format, offload, restore

upstream ระบุว่าทดสอบบนเครื่องจริงแล้ว แต่ **ไม่ใช่การยืนยัน build ของโปรเจกต์นี้**

## ความเสี่ยงที่เหลือ

- **`/var/lib/flatpak` บนการ์ดถอดได้:** อาจถูกแก้จากเครื่องอื่น แล้วถูก bind กลับเข้าระบบ
- **`offload` / `restore`:** ข้อมูลที่เขียนหลัง checksum สุดท้ายแต่ก่อนลบต้นทางอาจหาย
- **ที่มาของไฟล์ stock (`HIGH-12`):** SHA-256 ตรง 9/9 อิมเมจ แต่ยังไม่มี manifest ที่ผู้ผลิตลงนามให้เทียบอิสระ
- **Boot chain:** ไม่มี `boot_tb330xu.img` / `vbmeta.img` ในผลลัพธ์ของ workflow

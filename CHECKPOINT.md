# CHECKPOINT — TB330XU Ubuntu port (2026-12-30)

**สถานะ:** แก้ครบในซอร์สและตรวจในเครื่องแล้ว · การแก้รอบสุดท้าย **ยังไม่มี Auditor อิสระรับรอง** (#25 ติด workspace credit หมด) · ยังไม่รัน CI / QEMU · ยังไม่ทดสอบ hardware · ไม่แนะนำให้ flash · ไม่ใช่ git repository

## Timeline

| Phase | งาน | ผล |
|---|---|---|
| 1 | Upstream audit (`22389c1`, `684d207`), static only | พบ CRITICAL 6, HIGH 8, MEDIUM 8, LOW 4 (รหัส `C/H/M/L`) |
| 2 | Implementation: `overlay-fixes/`, `overlay-pro/`, patcher, CI, QEMU gate | ส่งเข้าตรวจ P3 |
| 3 | Auditor #5 (รหัส `CRITICAL/HIGH/...`) | FAIL — 27 ข้อ |
| 3 | Tester P3 (local) | PASS (ก่อนรอบแก้สุดท้าย) |
| 3 | Auditor #8 / #11 | FAIL — #8 ปิด 8 เปิด 19; #11 ผ่าน `CRITICAL-06`, `HIGH-05` |
| 3 | Fix #12 / #13 → Auditor #14 | PASS 35/35 — `CRITICAL-05`, `HIGH-07`, `HIGH-08` |
| 3 | Auditor #20 | FAIL — ปิด 6 จาก 14; เปิด `CRITICAL-05`, `HIGH-05` อีกครั้ง |
| 3 | Auditor #23 | FAIL — ผ่าน 4 จาก 10; พบ regression ใน `HIGH-10` |
| 3 | แก้ 6 ข้อที่ค้าง + ตรวจ root/UID ใน `tb330xu-first-login` | ตรวจในเครื่องผ่าน (ดูหลักฐาน) |
| 3 | Auditor #25 | **ไม่ได้ตรวจ** — workspace credit หมด |
| 4 | `README.md`, `CHECKPOINT.md` (#26) | เอกสารเท่านั้น |

## สถานะ 27 ข้อ (6 CRITICAL, 13 HIGH, 6 MEDIUM, 2 LOW)

### Auditor ยืนยันปิด — 20 ข้อ

| ข้อ | ยืนยันโดย |
|---|---|
| `CRITICAL-01..04` | #8, ตรวจซ้ำ #20 |
| `CRITICAL-06` | #11, #20 (ตามขอบเขต; Flatpak ยังเสี่ยง) |
| `HIGH-02`, `MEDIUM-03`, `LOW-01`, `LOW-02` | #8 |
| `HIGH-07` | #14, #20 |
| `HIGH-08` | #14, #20 (ช่วงคัดลอกสุดท้ายยังเสี่ยง) |
| `HIGH-04`, `HIGH-09`, `HIGH-13`, `MEDIUM-02`, `MEDIUM-05`, `MEDIUM-06` | #20 |
| `HIGH-01`, `HIGH-03`, `HIGH-05` | #23 |

`TimeoutStartSec=15` (ข้อ Minor เพิ่มเติม ไม่นับใน 27) ผ่านใน #23

### แก้แล้ว ตรวจในเครื่องเท่านั้น (Auditor ยังไม่ตรวจซ้ำ) — 6 ข้อ

| ข้อ | ผลล่าสุดจาก Auditor | การแก้ |
|---|---|---|
| `CRITICAL-05` | FAIL (#23) | `still_free` → `format_guard` ตรวจ root และการ์ดจาก mount snapshot เดียว |
| `HIGH-06` | FAIL (#23) | `require_zram` บังคับ kernel release เดียว, config คีย์ละค่า, marker บรรทัดเดียว |
| `HIGH-10` | FAIL (#23) | scanner แยกขอบเขตตัวแปรชั่วคราวและ pipeline |
| `HIGH-11` | FAIL (#23) | MDRM ตรวจ `blkid`, `stage1.conf`, `--verify-load-sequence` |
| `MEDIUM-01` | FAIL (#23) | บังคับ `--ibus` ใน exec ของ libthai |
| `MEDIUM-04` | FAIL (#23) | ปฏิเสธคีย์ config ซ้ำ |

นอกเหนือ 27 ข้อ: `tb330xu-first-login` ปฏิเสธ `root` และบัญชีที่ UID / GID / home ไม่ใช่ผู้ใช้ปกติ (ข้อสังเกต Major ใน #23)

### ข้อจำกัดคงเหลือ — 1 ข้อ

`HIGH-12`: SHA-256 ของ stock ตรง 9/9 อิมเมจ ทั้ง cache และดาวน์โหลด (#20, #23) ยังไม่มี manifest ลงนามจากผู้ผลิต

## หลักฐานตรวจในเครื่องรอบสุดท้าย

`p3-signoff-local.log` (Leader):

- ผ่าน: `bash -n` (7 scripts), `py_compile`, PyYAML, ShellCheck (5 scripts หลัก), patcher 2 รอบ + reverse check, CI scanner self-test + scan เต็ม, upstream clones สะอาด
- `test-rootfs-checks.py` 3/3, `test_powersave.py` 5/5, `test-defaults.py` 65/65
- log มี traceback ของ `test-defaults.py` (path ไม่พบ) และ usage error ของ `test-vendor-boot.py` จากการเรียก argument ผิด; `test-defaults.py` ผ่านในการรันถัดมา ส่วน **`test-vendor-boot.py` ไม่มีผลผ่านใน log**

Writer รันซ้ำ (#26):

- `test-mdrm.py` กับ stage `dev2-t24.pNZGhC9z/run3`: **6/6 ใน Ubuntu PRoot**; บน host Android ได้ 4/6 (เรียก `blkid` ไม่ได้)
- `test-rootfs-checks.py` 3/3, `test_powersave.py` 5/5

ตามรายงานของทีม (Writer ไม่ได้รันซ้ำ):

- Set A 14/14 (ไม่พบ log)
- `loadsim` 191/191 (Dev2)

## File map (ไม่ซ้อนกัน)

| พื้นที่ | หน้าที่ |
|---|---|
| `.github/workflows/build-and-test-tb330xu.yml` | build, partition scan, gate, package, release |
| `patches/apply-upstream-fixes.sh` | apply fixes ลงสำเนา upstream |
| `overlay-fixes/` | `*.patch`, ไฟล์แก้ upstream, `tests/` |
| `scripts/apply-tb330xu-pro-layer.sh` | ติดตั้ง Pro layer ลง rootfs |
| `overlay-pro/` | Thai desktop, fonts, performance, first-login, SD tool / unit / udev |
| `scripts/test-rootfs-qemu.sh` | QEMU Pre-Flight Gate (Layer 1 + 2) |
| `README.md`, `CHECKPOINT.md` | เอกสาร |

## ต้องรู้ก่อนทำต่อ

- push เข้า `main` = build + QEMU Gate เท่านั้น ไม่ publish
- Release = `workflow_dispatch` + `publish_release=true`; เป็น pre-release เว้นแต่ `confirm_hw_verified=true`
- `tb330xu-sdcard@.service`: gate ต้องการ `ExecStart=/usr/local/sbin/tb330xu-sd-ssd mount /dev/%I`, `TimeoutStartSec=15`, ไม่มี `[Install]`
- ผลลัพธ์ workflow ไม่มี `boot_tb330xu.img` / `vbmeta.img`
- ก่อนแก้ไฟล์ให้เก็บสำเนา (ไม่มี git)

## Next steps

1. ให้ Auditor ตรวจ 6 ข้อและ first-login ซ้ำเมื่อมี credit
2. push ขึ้น GitHub **เมื่อผู้ใช้อนุมัติเท่านั้น** แล้วรัน CI + QEMU Gate
3. ยืนยันเรื่อง boot image สำหรับขั้นตอน flash
4. ตัดสินนโยบาย `flatpak` offload และช่วง writer ก่อนลบต้นทาง
5. ทดสอบบน TB330XU จริง: backup ก่อน, ใช้ MicroSD ทดสอบ

## หลักฐาน

อยู่ใน `/data/user/0/ai.antigem/files/usr/tmp/` (นอกโปรเจกต์ และเป็นพื้นที่ชั่วคราว):

- `audit.md`, `p3-test-report.md`, `p3-audit-report.md`
- `p3-reaudit-report.md` (#8), `p3-reaudit2-report.md` (#11), `p3-closure-audit.md` (#14)
- `p3-major-audit.md` (#20), `p3-final-audit.md` (#23)
- `p3-signoff-local.log`

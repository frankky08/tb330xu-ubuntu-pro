# CHECKPOINT — TB330XU Ubuntu 24.04 Single-OS Pro (2026-12-30)

**สถานะปัจจุบัน:**
- เป็น Git repository ที่เชื่อมต่อกับ [`frankky08/tb330xu-ubuntu-pro`](https://github.com/frankky08/tb330xu-ubuntu-pro) (`main`)
- Baseline `3fa809c` **ผ่าน GitHub Actions Build + Mandatory QEMU Pre-Flight Gate แล้ว** (Run `52700072881`, `TB330_QEMU_PASS`)
- เสร็จสิ้น **Pre-Flash Tiger Team Audit (Phase 1 Read-Only ครบ 3 Tracks — 47 รายการ)** และดำเนินการแพตช์ **Phase 2 (`[MUST FIX BEFORE FLASH]` + Selected `[HIGH-ROI PERFORMANCE]`)** พร้อมตรวจ Local Verification Gate + GKI non-`devtmpfs` Runtime Sanity Check
- **รอผู้ใช้อนุมัติ `git push origin main`** เพื่อรัน GitHub Actions + QEMU Gate บน commit ของ Phase 2 ก่อนนำไปทดสอบบนฮาร์ดแวร์ `TB330XU` จริง

## Timeline

| Phase | งาน | ผล |
|---|---|---|
| Upstream Audit & P2–P4 | Upstream static audit (`22389c1`, `684d207`), implementation (`overlay-fixes/`, `overlay-pro/`, CI, QEMU gate), closure rounds & docs (`3fa809c`) | Push ขึ้น `main` (`3fa809c`) |
| CI + QEMU Gate (`3fa809c`) | GitHub Actions Run `52700072881` (`job 163097045701`): build `vendor_boot` (`simpledrm`), 8 GiB `rootfs`, Layer 1 ARM64 chroot + Layer 2 QEMU boot + release packaging | **PASS** (`TB330_QEMU_PASS`, 0 failed units) |
| Pre-Flash Audit Phase 1 | Read-only 3-Track Tiger Team Audit บน `3fa809c` + QEMU serial log `688` บรรทัด + GKI `6.6.30-android15-8-gda510ce0fdcf-4k` non-`devtmpfs` VM simulation | พบ **47 รายการ** (`MUST FIX` 15, `HIGH-ROI PERF` 9, `DEFER/REJECT` 23) — `git status` สะอาด 100% |
| Pre-Flash Patch Phase 2 | แพตช์ครบทุกข้อที่อนุมัติใน Track A (`Developer2`) + Track B (`Leader`), รีวิว `git diff` รายบรรทัด, รัน Local Verification Gate + GKI Kernel Runtime Sanity Check, รวมเป็น 1 local commit | **PASS (Local Gate)** — หยุดรอผู้ใช้อนุมัติก่อน `git push origin main` |

## รายการที่แก้ไขใน Pre-Flash Phase 2

### 1. Boot / GKI Non-`devtmpfs` / Lockout / Flash Safety (`[MUST FIX BEFORE FLASH]`)
- **`T1-01` + `T1-07` (Boot image pairing & Release `MANIFEST.txt`):** แนบ `fetch-stock-xu.py` ในชุด `tb330xu-release`, บันทึก SHA-256 ของ `rootfs_tb330xu.simg` หลังแตกไฟล์รวมถึง SHA-256 ที่ pin ของ `stock_xu/boot-debug.img` (`501ace90...`, GKI `gda`) และ `stock_xu/vbmeta.img` (`33287032...`) ลงใน `MANIFEST.txt` และปรับ `README.md` ให้ใช้ `zstd -dk` พร้อมขั้นตอนแฟลช `boot_<slot>` + `vbmeta_<slot>` คู่กับ `vendor_boot_<slot>`
- **`T1-02` (Active slot `a/b` & `fastboot -w` hazard):** เพิ่มขั้นตอนเช็ก `fastboot getvar current-slot` และคำเตือนห้ามรัน `fastboot -w` / `fastboot format userdata` ใน `README.md` & `MANIFEST.txt` พร้อมปรับสคริปต์ mount พาร์ทิชันใน `super` (`system_*`, `vendor_*`, `vendor_dlkm_*`) ให้อ่าน `androidboot.slot_suffix` แทนการล็อก `_a` ตายตัว (fallback เป็น `_a` อย่างปลอดภัย)
- **`T2-01` (GKI non-`devtmpfs` PID 1 udev monitor):** เพิ่ม generator `/etc/systemd/system-generators/tb330xu-udev-control` (`0755`) สร้าง placeholder `/run/udev/control` ก่อน PID 1 ตรวจ `dev_is_devtmpfs()` แก้อาการบูตค้าง 90 วินาทีบน `dev-zram0.device` และทำให้ MicroSD automount (`tb330xu-sdcard@.service`) ทำงานบน GKI kernel จริง
- **`T2-02` (GKI `/dev/zram0` block node before `swap.target`):** เพิ่ม `/etc/systemd/system/systemd-zram-setup@.service.d/10-tb330xu-node.conf` สร้าง `/dev/%i` จาก `/sys/block/%i/dev` ก่อน `systemd-makefs` โดยไม่ผูก `After=tb330fu-devd.service` (ไม่เกิด dependency cycle)
- **`T2-03` + `T3-01` (GDM GPU fallback without lockout):** เปลี่ยน `gdm.service.d/10-panfrost.conf` จาก `Requires=tb330fu-gpu.service` เป็น `Wants=tb330fu-gpu.service` และให้ทางข้าม crash-guard (`no-gpu`, `gpu-started`, `renderD128` timeout) คืน `exit 0` เพื่อให้ GDM เปิดด้วย software rendering ได้โดยยังป้องกัน panic loop จากการโหลดโมดูลซ้ำ
- **`T2-04` + `T2-05` + `T1-03` (Greeter & lid power/suspend lockout):** เพิ่มคีย์ `idle-delay=uint32 0`, `sleep-inactive-ac-type='nothing'`, `sleep-inactive-battery-type='nothing'`, `power-button-action='nothing'` ใน `/etc/gdm3/greeter.dconf-defaults` และเพิ่ม `/etc/systemd/logind.conf.d/20-tb330xu-pro.conf` (`HandleLidSwitch=lock`)
- **`T2-06` + `T2-09` + `T2-10` + `T2-14` (SD FAT32 Thai UTF-8, `udevadm settle`, docs):** แยก `vfat)` พร้อม `,utf8` ใน `tb330xu-sd-ssd`, เติม `|| true` ให้ `udevadm settle --timeout=10` ใน `cmd_format()`, และระบุหมายเหตุ `NTFS` + คีย์บอร์ด `USB-C OTG` สำรองใน `README.md`
- **`T1-04` + `T2-15` (Stylus & backlight ordering):** ปรับ `tb330xu-stylusd.service` และ `tb330xu-stylus-fix.service` เป็น `Before=gdm.service gdm3.service display-manager.service` + `Wants=tb330xu-stylusd.service` ใน `20-tb330xu-pro.conf` และย้ายการโหลด `tb330xu_backlight` ขึ้นก่อนโมดูลกล้อง/เซนเซอร์ใน `tb330xu-hw-extras.sh`
- **`T1-05` + `T1-06` (`first-login` / `TB_SSH_PUBKEY` / `epiphany-browser` + GKI `bwrap`):** ยืนยัน `tb330xu-first-login.service` ทำงานร่วมกับ `Wants=tb330fu-gpu.service`, บันทึกวิธีฝัง `TB_SSH_PUBKEY` สำหรับทดสอบฮาร์ดแวร์, ถอด `epiphany-browser` ใน `BLOAT`, และติดตั้ง GKI `bwrap` fallback wrapper ตอนสร้าง rootfs
- **`T2-07` + `T1-08` (QEMU Layer 1 Gate hardening):** เพิ่มการตรวจ `Wants`/`After` ของ GPU, `dconf compile` ของ `/usr/share/gdm/dconf` (OSK + idle + power keys), `tb330xu-udev-control` (`0755`), `10-tb330xu-node.conf`, และการตรวจฟอนต์ `Noto Looped Thai`, `Noto Serif Thai`, `Ubuntu` ใน `scripts/test-rootfs-qemu.sh`

### 2. Selected Performance Fixes (`[HIGH-ROI PERFORMANCE]`)
- **`T3-02` + `T3-03` (`tb330xu-powersave`):** แก้อาการจำเพดานความถี่ภายนอกค้างถาวรใน `baseline` และแยกสถานะ `backlight unknown` ออกจาก `screen off` พร้อมเพิ่ม regression tests ใน `overlay-fixes/tests/test_powersave.py`
- **`T3-04` (`tracker-miner-fs-3`):** เพิ่ม `overlay-pro/etc/dconf/db/local.d/03-tb330xu-tracker` (`index-removable-devices=false` และยกเว้น `sdcard`, `SSD`, `.tb330xu-offload`) โดยยังคงการค้นหาไฟล์ใน Home ของ Nautilus
- **`T3-18` (`gnome-software` autostart):** เพิ่ม `overlay-pro/etc/xdg/autostart/org.gnome.Software.desktop` ปิดเฉพาะ background service ตอนล็อกอิน (เปิดแอปจากไอคอนได้ตามปกติ)
- **`T3-20` (Firefox Wayland):** เพิ่ม `overlay-pro/etc/environment.d/91-tb330xu-firefox.conf` (`MOZ_ENABLE_WAYLAND=1`)

## Post-Flash Audit Round 1 (branch `fix/tb330xu-audit-round1`, 2026-12-31)

แก้จากผลตรวจบนเครื่องจริงที่แฟลช `e928381` ชุดนี้แก้เฉพาะ rootfs ไม่แตะ DTB/`cd-gpios`, kernel cmdline และ `vendor_boot`

- **GDM ค้างหลังใส่รหัส:** kernel ไม่มี VT ทำให้ logind สลับ session ก่อน greeter fade จบ จึงปิด animation เฉพาะ greeter (`enable-animations=false`) เดสก์ท็อปยังมี animation ตามเดิม **ยืนยันบนแท็บเล็ตแล้ว** ด้วยการแก้ค่าเดียวกันในเครื่องที่แฟลช `e928381`: login เข้าเดสก์ท็อปได้ 4 จาก 4 ครั้ง (3 ครั้งก่อนรีบูต และครั้งแรกหลังรีบูต 1 ครั้ง) image จาก branch นี้ยังไม่ได้ทดสอบ
- **เขตเวลา:** ค่าเริ่มต้น `TB_TZ=Asia/Bangkok` และเขียน `/etc/localtime` กับ `/etc/timezone` ให้ตรงกัน
- **ชาร์จหายหลังบูตสั้น (H1):** `tb330fu-otg.sh` นับจำนวนบูตที่ตายติดกันใน `/var/lib/tb330fu/otg-started` และข้ามโมดูลเมื่อครบ 2 ครั้ง ไม่ใช่ครั้งแรก ปิดเครื่องปกติ (`ExecStop`) หรืออยู่ครบ 2 นาทีจะล้างค่า
- **OTG กับ charger แย่งจังหวะ:** OTG เขียนผลลง `/run/tb330fu-otg.state` (`loading`, `loaded`, `failed …`, `skipped …`) และจบด้วย error ถ้ามีโมดูลโหลดไม่ผ่าน `tb330xu-charger` รอผลนี้ได้ถึง 180 วินาที และล้มทันทีพร้อมเหตุผลเมื่อ chain ถูกข้าม สคริปต์ไม่แตะ `/sys/class/tcpc` แล้ว
- **เซนเซอร์และกล้องไม่ขึ้น (H4):** `tb330xu-hw-extras.sh` ไม่โหลด `tb330xu_backlight.ko` แล้ว เพราะ simpledrm ไม่มี `soc:mtk_leds` (แสงหน้าจอใช้ `tb330fu_bl`) ขั้นตอนที่เหลือจึงรันต่อได้ โมดูลชุดนี้ยังไม่เคยโหลดบนเครื่องจริง จึงเพิ่ม crash guard: `/var/lib/tb330fu/hw-extras-started` ข้ามหนึ่งบูตหลังเครื่องตาย และ `/var/lib/tb330fu/no-hw-extras` สำหรับปิดถาวร
- **ข้อความของ systemd หายจาก journal (H3, M8):** cmdline สั่ง log ไป kmsg แล้ว journald ทิ้งข้อความของ systemd จึงตั้ง `ManagerEnvironment=SYSTEMD_LOG_TARGET=journal-or-kmsg` และเก็บ journal ถาวรไม่เกิน 1G เขียนลงดิสก์ทุก 30 วินาที ลงสองไฟล์นี้บนแท็บเล็ตแล้ว ค่ายังอยู่หลังรีบูต
- **ปิดเครื่องช้า 90 วินาที (H2):** journal ของการรีบูต 2026-12-31 14:49 ยืนยันว่าตัวที่ค้างคือ `ccci_rpcd` ใน `tb330xu-modem.service` ตัวเดียว มันรับ SIGTERM แล้วไม่จบ จนถูก SIGKILL เมื่อครบ 90 วินาที ส่วน `ccci_mdinit` ปิดพอร์ตครบใน 0.12 วินาที และโมเด็มดับใน 0.22 วินาที unit ไม่มี `ExecStop` จึงตั้ง `TimeoutStopSec=5` เฉพาะ unit นี้ **ค่า 5 วินาทียังไม่ได้ลองบนแท็บเล็ต** systemd จะยังบันทึก `Failed with result 'timeout'` ตอนปิดเครื่อง ซึ่งเป็นเรื่องปกติ
- **M1–M6:** PipeWire ใช้ `nofail` กับลำโพงและไมค์ของเครื่อง, `tb330fu-devd` ให้ `/dev/fuse` เป็น 0666 และ `/dev/rtc0` เป็นของ root (`rootfs/device-policy.py` ตอน build), เพิ่ม `libpam-gnome-keyring rtkit at-spi2-core xdg-user-dirs`, ปิด `systemd-networkd-wait-online`, โหลด `rfcomm` กับ `hidp` ก่อน Bluetooth adapter ขึ้น (CRC ตรงกับ kernel ที่แฟลชแล้วครบทุก symbol)
- **`tb330xu-sd-ssd`:** ไม่รับ `offload flatpak`, Ctrl-C ซ้ำหรือ terminal หลุดไม่ตัด rollback กลางทาง, ไม่ลบสำเนาบนการ์ดถ้าโฟลเดอร์เดิมไม่ได้กลับมาจริง และ unmount เองเมื่อตรวจหลัง mount ไม่ผ่าน
- **ไม่อยู่ในชุดนี้:** DTB/`cd-gpios`, kernel cmdline, DMA ของ simpledrm (M7), LTE (M9)
- **Test ในเครื่อง:** `overlay-fixes/tests/test_pro_layer.py`, `test_sd_ssd.py`, `test-otg.py <FU_TREE>`, `test-hw-extras.py <XU_TREE> <FU_TREE>`, `test-devices.py <FU_TREE> <DEVD_SRC>` CI ยังไม่รันไฟล์ในโฟลเดอร์นี้

## Post-Flash Audit Round 2 (branch `fix/tb330xu-audit-round2`, 2026-12-31)

ต่อจาก round 1 แก้เฉพาะ rootfs เช่นเดิม **ยังไม่ได้ทดสอบชุดนี้บนแท็บเล็ต**

- **คีย์บอร์ดบนจอ (GJS OSK `bc1bddf`):** ตัวต้นฉบับบอกว่ารองรับ GNOME 46 แต่สร้างคีย์บอร์ดไม่ได้ เพราะเรียก `global.stage.context` ที่มีตั้งแต่ GNOME 47 `vendor/gjs-osk/tb330xu.patch` แก้ข้อนี้ และแก้เรื่องต่อไปนี้: ไม่เขียน `screen-keyboard-enabled=false` ลงค่าผู้ใช้ (หลังไฟดับหน้าจอล็อกจะไม่มีคีย์บอร์ด), ซ่อนคีย์บอร์ดเดิมหลังสร้างตัวใหม่สำเร็จเท่านั้น, ไม่ทิ้งปุ่มเมื่อสองนิ้วยกพร้อมกัน, ไม่มี animation, เพิ่มปุ่มภาษาและ layout `Tablet US`, รวมส่วนแก้จาก PR #180 ของต้นทาง
- **ทดสอบคีย์บอร์ดแล้ว** กับ GNOME Shell 46.0 จริงแบบ headless ที่ 1280x800 ด้วย `vendor/gjs-osk/shell-test.py` (จอสัมผัสจำลอง) ยังต้องวัด CPU บนแท็บเล็ต เพราะ extension เช็กตำแหน่ง pointer ทุก 50 ms
- **สิทธิ์ `/dev/*`:** ตารางของ Android ให้ uid 1000 (`system`) เป็นเจ้าของหลาย node แต่ uid 1000 ที่นี่คือผู้ใช้เดสก์ท็อป `rootfs/device-policy.py` เปลี่ยนทุกกฎที่อ้าง id ตั้งแต่ 1000 (ทั้ง `/dev` และ `/sys`) เป็นของ root แล้วให้สิทธิ์ผ่านกลุ่มแทน: `snd` = audio, `dri/card*` กับกล้อง = video, `renderD*` = render, `rfkill` = netdev ส่วน `ttyC*`, WMT, `rtc0` และ `vhost-vsock` เป็นของ root เท่านั้น ตารางเดียวกันนี้สร้าง `/etc/udev/rules.d/98-tb330xu-devices.rules` ด้วย เพราะ udev กับ `tb330fu-devd` ตั้งสิทธิ์ node เดียวกัน
- **uaccess ใช้ไม่ได้บน kernel นี้:** tmpfs ไม่รองรับ ACL (`setfacl` บน kernel ที่แฟลชคืน `Operation not supported`) สิทธิ์จึงมาจากกลุ่มอย่างเดียว บนแท็บเล็ต `ubuntu` อยู่ใน `audio`, `video`, `render`, `netdev` ครบ และ Layer 1 จะล้มถ้าขาดกลุ่มใดหรือเปิด node ที่จำเป็นไม่ได้
- **SSH เฉพาะสาย USB:** `tb330xu-ssh-firewall.service` ปิดพอร์ต 22 ทุก interface ยกเว้น `lo` กับ `usb0` ทั้ง IPv4/IPv6 ก่อน network ขึ้น เปิดเองด้วย `sudo tb330xu-ssh-wifi on` kernel นี้ไม่มี nf_tables จึงใช้ `iptables-legacy`/`ip6tables-legacy` กฎอ้างชื่อ interface เท่านั้น จึงใส่ได้ก่อน `usb0` เกิด ถ้าใส่กฎไม่ได้หรือกฎที่อ่านกลับมาไม่ตรง SSH จะไม่เปิดเลย รวมทาง USB (fail-closed: `ssh.service` และ `ssh.socket` มี `Requires=tb330xu-ssh-firewall.service`) ต้องแก้จากหน้าจอแท็บเล็ต: ดูสาเหตุด้วย `systemctl status tb330xu-ssh-firewall` แล้วสั่ง `sudo systemctl restart tb330xu-ssh-firewall ssh.socket ssh.service` คำสั่ง `off` ลบค่าที่เปิด Wi-Fi ไว้หลังตรวจแล้วว่ากฎปิดครบทั้ง IPv4/IPv6 เท่านั้น และ `status` อ่านกฎจริง จึงต้องใช้ `sudo`
- **ลองกับ kernel ที่แฟลชไว้ใน QEMU แล้ว:** `usb0` ต่อได้ทั้งก่อนและหลังลบแล้วสร้างใหม่ Wi-Fi ถูกปฏิเสธทั้ง IPv4, IPv6 และ link-local และพอร์ตอื่นไม่ถูกกระทบ
- **Bluetooth ไม่เปิดให้จับคู่ตลอดเวลา:** เอา `bluetoothctl pairable on` หลังบูตออก BlueZ 5.72 เปิด `Pairable` เองเมื่อมี agent ลงทะเบียน (หน้า Bluetooth ใน Settings ทำข้อนี้) และปิดเมื่อ agent ตัวสุดท้ายออก (`adapter_set_io_capability()` ใน `src/adapter.c`) ตรวจจากซอร์สเท่านั้น **ต้องลองจับคู่จริงบนแท็บเล็ต**
- **SD offload ยังไม่ผ่านการทดสอบฮาร์ดแวร์:** ช่อง MicroSD `11240000.mmc` ยังติด `block_bad_card = 1` ผลทดสอบทั้งหมดของ `tb330xu-sd-ssd` มาจากเทสต์ใน namespace และ QEMU เท่านั้น ต้องทดสอบ mount, `offload`, `restore` และดึงการ์ดบนแท็บเล็ตก่อนใช้กับข้อมูลจริง
- **รันโปรแกรมจากการ์ดได้เฉพาะ `steam` กับ `fex`:** การ์ดทุกชนิด mount แบบ `nosuid,nodev,noexec` bind mount ของ `steam`/`fex` เป็น `nosuid,nodev` และเปิด `exec` ส่วน `projects` เป็น `noexec` เครื่องมืออ่าน flag จริงหลัง mount ทุกครั้ง ถ้าไม่ครบจะถอดออก
- **ไม่มี lazy unmount แล้ว:** การ์ดที่ยังมีโปรแกรมใช้อยู่จะค้าง mount ไว้ และเครื่องมือบอกชื่อโปรแกรมกับ pid แล้วลองใหม่ถึงวินาทีที่ 12 (ต่ำกว่า `TimeoutStopSec=15`) การ์ดใบใหม่ mount ไม่ได้จนกว่าใบเก่าจะถูกปล่อย
- **ไฟดับหรือถูกตัดกลางทาง:** บันทึก `/run/tb330xu-sd.mount` ก่อน mount, ตัวที่ถือ lock ปล่อยการ์ดที่ถูกดึงออกเองตอนจบ, `ensure_idle` เห็นไฟล์ที่ถูก map ไว้ และ `tb330xu-sd-recover.service` นำโฟลเดอร์กลับก่อนหน้า login เมื่อ `backup/` หรือ `staging/` ไม่ว่าง
- **ลองกับ kernel ที่แฟลชไว้ใน QEMU แล้ว** ด้วยการ์ดจำลอง (loop device, ext4): flag ทุก mount, โปรแกรมค้างบนการ์ด, `offload`/`restore` และตัดการทำงานสองจุดระหว่าง `offload`
- **ตัวกันบูตวนใช้ร่วมกัน (`/usr/libexec/tb330fu-guard`):** OTG, audio, GPU, Wi-Fi/Bluetooth, cpufreq และ hw-extras จะถูกข้ามหนึ่งบูตเมื่อบูตล้มติดกัน 2 ครั้ง (เดิมส่วนใหญ่ข้ามตั้งแต่ครั้งแรก รวมถึงเมื่อกดปุ่มปิดเครื่องค้าง) สคริปต์ล้มธรรมดาไม่นับ: marker หมดอายุเองใน 2 นาที (conn 20 วินาที) และ `tb330fu-guard.service` ล้างให้ตอนปิดเครื่องปกติ ปิดถาวรรายตัวได้ด้วยไฟล์ `/var/lib/tb330fu/no-<ชื่อ>` เหมือนเดิม
- **สคริปต์ build และ node ที่เกิดช้า:** `cleanup()` ของ `apply-tb330xu-pro-layer.sh` ทำครบทุกขั้นแม้บางขั้นล้ม ไม่ใช้ `umount -l` และทำให้ build ล้มถ้ายังมี mount ค้าง, คำสั่งใน `< <(...)` ถูกตรวจ exit code ทุกจุด และ `tb330xu-modem.sh`/`tb330xu-hw-extras.sh` รอ `/dev/ttyC0` กับ `/dev/video10,11` สูงสุด 5 วินาที

## File Map

| พื้นที่ | หน้าที่ |
|---|---|
| `.github/workflows/build-and-test-tb330xu.yml` | build, protected-partition scan, QEMU gate, `MANIFEST.txt` / `fetch-stock-xu.py` packaging, release |
| `patches/apply-upstream-fixes.sh` | apply fixes ลงสำเนา upstream อย่าง idempotent |
| `vendor/gjs-osk/` | คีย์บอร์ดบนจอ: zip ต้นฉบับ, `SHA256SUMS`, patch, `LICENSE` (GPL-3.0), `shell-test.py` |
| `overlay-fixes/` | `tb330xu.patch`, `tb330fu.patch`, helper scripts, `tests/` |
| `scripts/apply-tb330xu-pro-layer.sh` | ติดตั้ง Pro layer, packages, greeter dconf, GKI `bwrap` wrapper, Sarabun, services ลง rootfs |
| `overlay-pro/` | Thai desktop, tracker/wayland/autostart configs, non-`devtmpfs` generator & zram drop-in, logind/GDM overrides, first-login, SD tool / unit / udev |
| `scripts/test-rootfs-qemu.sh` | Mandatory QEMU Pre-Flight Gate (Layer 1 ARM64 chroot + Layer 2 QEMU boot) |
| `README.md`, `CHECKPOINT.md` | คู่มือ build / verify / backup / slot-safe flash / rollback และบันทึกสถานะ |

## Next Steps

1. รอผู้ใช้อนุมัติ `git push origin main` เพื่อรัน CI + Mandatory QEMU Pre-Flight Gate บน commit ของ Phase 2
2. หลัง CI เขียวครบทุกขั้น ดาวน์โหลดชุดอิมเมจที่ผ่าน gate พร้อมรัน `python3 fetch-stock-xu.py stock_xu` และตรวจ `SHA256SUMS.txt` + SHA-256 ของ `rootfs_tb330xu.simg` เทียบกับ `MANIFEST.txt`
3. ทดสอบบนฮาร์ดแวร์ `TB330XU` จริงตามลำดับความปลอดภัย: สำรอง `boot`/`vendor_boot`/`dtbo`/`vbmeta` ด้วย `mtkclient` → ตรวจ `current-slot` → ฝัง `TB_SSH_PUBKEY` สำหรับรอบทดสอบแรก → แฟลชและเก็บผลตรวจ Panfrost 90 Hz, ZRAM, เสียง, LTE และ MicroSD hotplug

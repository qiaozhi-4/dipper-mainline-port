#!/usr/bin/env bash
# 将自编译的 6.12.117-sdm845 内核与模块同步到 initramfs、ursa-rootfs.img 和 ursa-boot.img
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
KVER="6.12.117-sdm845-g84cda645a46b"
MOD_SRC="$REPO_DIR/build/modules/lib/modules/$KVER"
IMG="$REPO_DIR/out/ursa-rootfs.img"
MNT="/tmp/mobian-pack"
INITRD_DIR="/tmp/initrd-edit"

[ -d "$MOD_SRC" ] || { echo "错误: 未找到模块目录 $MOD_SRC"; exit 1; }

echo "==> 1/3 更新 initramfs 中的内核模块..."
if ! command -v zstd >/dev/null 2>&1; then
    apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq zstd
fi
rm -rf "$INITRD_DIR"
mkdir -p "$INITRD_DIR"
cd "$INITRD_DIR"
zstd -d -c /tmp/mobian-initrd.img | cpio -idmu --quiet

# 找出原 initramfs 里包含的所有模块相对路径（去掉前缀 lib/modules/<oldver>/ 或 usr/lib/modules/<oldver>/）
OLD_MOD_DIR="$(find "$INITRD_DIR" -maxdepth 4 -type d -path '*/lib/modules/6.12*' | head -1 || true)"
if [ -n "$OLD_MOD_DIR" ]; then
    MOD_BASE_PARENT="$(dirname "$OLD_MOD_DIR")"
    NEW_IN_INITRD="$MOD_BASE_PARENT/$KVER"
    mkdir -p "$NEW_IN_INITRD"
    # 复制 modules.order / modules.builtin 等索引文件
    cp -a "$MOD_SRC"/modules.* "$NEW_IN_INITRD/" 2>/dev/null || true
    # 按原 initramfs 模块清单精准拷贝新编译的对应 .ko（兼容 .ko.xz/.ko.zst 后缀差异）
    while IFS= read -r ko; do
        rel="${ko#$OLD_MOD_DIR/}"
        rel_clean="${rel%.xz}"
        rel_clean="${rel_clean%.zst}"
        if [ -f "$MOD_SRC/$rel_clean" ]; then
            mkdir -p "$(dirname "$NEW_IN_INITRD/$rel_clean")"
            cp "$MOD_SRC/$rel_clean" "$NEW_IN_INITRD/$rel_clean"
        fi
    done < <(find "$OLD_MOD_DIR" -type f -name '*.ko*')
    rm -rf "$OLD_MOD_DIR"
    depmod -b "$INITRD_DIR" "$KVER" 2>/dev/null || true
fi

find . | cpio -o -H newc --quiet | zstd -q -9 -f -o /tmp/ursa-initrd.img
ls -lh /tmp/ursa-initrd.img

echo "==> 2/3 同步全套新模块到 ursa-rootfs.img 并恢复 Phosh 图形界面..."
mkdir -p "$MNT"
umount "$MNT" 2>/dev/null || true
mount -o loop,rw "$IMG" "$MNT"
trap 'sync; umount "$MNT" 2>/dev/null || true' EXIT

rm -rf "$MNT/lib/modules/$KVER"
cp -a "$MOD_SRC" "$MNT/lib/modules/"
# 恢复 graphical.target（Phosh 图形桌面）并屏蔽冗余的 droid-juicer.service
ln -sf /lib/systemd/system/graphical.target "$MNT/etc/systemd/system/default.target"
ln -sf /dev/null "$MNT/etc/systemd/system/droid-juicer.service"
# 屏蔽 mobile-usb-gadget.service（改用内置 g_serial 提供 Windows 免驱 COM 串口直连）
ln -sf /dev/null "$MNT/etc/systemd/system/mobile-usb-gadget.service"

# 启用 ttyGS0 USB 虚拟串口免密自动登录（方便 Windows 端直接读取日志并执行命令）
mkdir -p "$MNT/etc/systemd/system/serial-getty@ttyGS0.service.d" "$MNT/etc/systemd/system/getty.target.wants"
cat > "$MNT/etc/systemd/system/serial-getty@ttyGS0.service.d/autologin.conf" <<'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty -o '-p -f -- \\u' --keep-baud 115200,57600,38400,9600 --noclear -a root %I $TERM
EOF
ln -sf /lib/systemd/system/serial-getty@.service "$MNT/etc/systemd/system/getty.target.wants/serial-getty@ttyGS0.service"

# 安装一键重启进入 fastboot 的命令
if [ -f "$REPO_DIR/build/reboot-fastboot" ]; then
    install -Dm755 "$REPO_DIR/build/reboot-fastboot" "$MNT/usr/local/bin/reboot-fastboot"
fi
# 将诊断脚本改为写日志文件，不再抢占 tty1 影响桌面
cat > "$MNT/usr/local/bin/ursa-diag.sh" <<'EOF'
#!/bin/sh
sleep 12
exec > /var/log/ursa-diag.log 2>&1
echo "=== URSA DIAG $(date) ==="
uname -r
nmcli device status
ip -br addr
dmesg | grep -iE 'ath10k|wcn|mss|modem|ipa|ftm5|ea8074|firmware' | tail -30
EOF
chmod 755 "$MNT/usr/local/bin/ursa-diag.sh"
sync
umount "$MNT"
trap - EXIT

echo "==> 3/3 合成最终 ursa-boot.img..."
python3 - <<'PY'
import hashlib, os, re, struct, subprocess, tempfile

repo = "/mnt/e/Offload/dipper-mainline-port"
dipper_boot = f"{repo}/local-assets/dipper-boot-6.12.91-1.img"
kernel_gz = open(f"{repo}/build/Image.gz", "rb").read()
dtb_raw = open(f"{repo}/build/sdm845-xiaomi-dipper.dtb", "rb").read()
ramdisk = open("/tmp/ursa-initrd.img", "rb").read()
out_img = f"{repo}/out/ursa-boot.img"

# 修正 DTB 为 ursa 参数
with tempfile.TemporaryDirectory() as tmp:
    p_in = f"{tmp}/in.dtb"
    p_dts = f"{tmp}/u.dts"
    p_out = f"{tmp}/out.dtb"
    open(p_in, "wb").write(dtb_raw)
    subprocess.run(["dtc", "-q", "-I", "dtb", "-O", "dts", "-o", p_dts, p_in], check=True)
    dts = open(p_dts, encoding="utf-8").read()
    dts = re.sub(r"charge-full-design-microamp-hours\s*=\s*<0x33e140>;",
                 "charge-full-design-microamp-hours = <0x2dc6c0>;", dts)
    dts = dts.replace('model = "Xiaomi Mi 8";', 'model = "Xiaomi Mi 8 Explorer Edition";', 1)
    # 保留合法 local-mac-address，WCN3990 固件拒绝使用随机 MAC 发送认证帧
    open(p_dts, "w", encoding="utf-8").write(dts)
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", p_out, p_dts], check=True)
    new_dtb = open(p_out, "rb").read()

new_kernel = kernel_gz + new_dtb
ks, rs, ps = len(new_kernel), len(ramdisk), 4096
hdr = bytearray(open(dipper_boot, "rb").read(ps))
struct.pack_into("<I", hdr, 8, ks)
struct.pack_into("<I", hdr, 16, rs)
new_cmd = (
    b"console=ttyGS0,115200 loglevel=4 mobile.root=/dev/sda21 mobile.qcomsoc=qcom/sdm845 "
    b"mobile.vendor=xiaomi mobile.model=dipper mobile.ro rootwait "
    b"init=/sbin/init ro rootfstype=ext4 androidboot.usbcontroller=a600000.dwc3 "
    b"cpuidle.off=1"
)
hdr[64:576] = new_cmd.ljust(512, b"\x00")[:512]

sha = hashlib.sha1()
for part, sz in [(new_kernel, ks), (ramdisk, rs), (b"", 0)]:
    sha.update(part)
    sha.update(struct.pack("<I", sz))
hdr[576:608] = sha.digest().ljust(32, b"\x00")

pad = lambda b: b if len(b) % ps == 0 else b + b"\x00" * (ps - len(b) % ps)
with open(out_img, "wb") as f:
    f.write(hdr)
    f.write(pad(new_kernel))
    f.write(pad(ramdisk))
print(f"生成完成: {out_img} ({os.path.getsize(out_img)} bytes)")
PY

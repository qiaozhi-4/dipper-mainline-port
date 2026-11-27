#!/usr/bin/env bash
# 解压 Mobian sdm845 rootfs 并注入 ursa 固件、Wi-Fi 配置、SSH 及充电限幅服务
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ASSETS="$REPO_DIR/local-assets"
OUT_DIR="$REPO_DIR/out"
FW_DIR="$ASSETS/ursa-firmware"
CFG="$ASSETS/config/wifi.env"

TAR_FILE="$(ls -1 "$ASSETS"/mobian-sdm845-*.tar.xz 2>/dev/null | head -1)"
[ -n "$TAR_FILE" ] || { echo "错误: 未找到 Mobian tar.xz 镜像"; exit 1; }
[ -d "$FW_DIR/qcom/sdm845/dipper" ] || { echo "错误: 请先运行 extract-ursa-firmware.sh"; exit 1; }
[ -f "$CFG" ] || { echo "错误: 未找到 Wi-Fi 配置 $CFG"; exit 1; }

mkdir -p "$OUT_DIR"
WORK="/tmp/mobian-build"
MNT="/tmp/mobian-mnt"
rm -rf "$MNT"
mkdir -p "$WORK" "$MNT"

cleanup() {
    sync || true
    umount "$MNT/dev" 2>/dev/null || true
    umount "$MNT/proc" 2>/dev/null || true
    umount "$MNT/sys" 2>/dev/null || true
    umount "$MNT" 2>/dev/null || true
    if [ -n "${LOOP_DEV:-}" ]; then
        losetup -d "$LOOP_DEV" 2>/dev/null || true
    fi
}
trap cleanup EXIT

echo "==> 1/5 解压 Mobian 镜像: $(basename "$TAR_FILE")"
RAW_IMG="$(find "$WORK" -maxdepth 2 -type f -name '*rootfs.img' | head -1 || true)"
if [ -z "$RAW_IMG" ]; then
    rm -rf "$WORK"/*
    tar -xf "$TAR_FILE" -C "$WORK"
    RAW_IMG="$(find "$WORK" -maxdepth 2 -type f -name '*rootfs.img' | head -1)"
fi
[ -n "$RAW_IMG" ] || { echo "错误: 未找到 *rootfs.img 文件"; exit 1; }
ls -lh "$RAW_IMG"

echo "==> 2/5 检查镜像格式并挂载 rootfs"
if [ ! -f "$OUT_DIR/ursa-rootfs.img" ] || [ "$(stat -c%s "$OUT_DIR/ursa-rootfs.img")" -lt 6000000000 ]; then
    if file "$RAW_IMG" | grep -q "Android sparse image"; then
        echo "检测到 Android sparse 镜像，正在转换为 raw ext4..."
        simg2img "$RAW_IMG" "$OUT_DIR/ursa-rootfs.img"
    elif fdisk -l "$RAW_IMG" 2>/dev/null | grep -q "Linux"; then
        LOOP_DEV="$(losetup --find --show --partscan "$RAW_IMG")"
        sleep 1
        PART="$(lsblk -lnpo NAME "$LOOP_DEV" | tail -1)"
        echo "检测到分区镜像，提取根分区 $PART -> $OUT_DIR/ursa-rootfs.img"
        dd if="$PART" of="$OUT_DIR/ursa-rootfs.img" bs=4M status=progress
        losetup -d "$LOOP_DEV"
        LOOP_DEV=""
    else
        cp "$RAW_IMG" "$OUT_DIR/ursa-rootfs.img"
    fi
fi

mount -o loop,rw "$OUT_DIR/ursa-rootfs.img" "$MNT"

echo "==> 3/5 注入 ursa 全套原厂固件与音频配置"
mkdir -p "$MNT/lib/firmware"
cp -a "$FW_DIR"/. "$MNT/lib/firmware/"

if [ -d "$REPO_DIR/userspace/ucm2" ]; then
    mkdir -p "$MNT/usr/share/alsa/ucm2"
    cp -a "$REPO_DIR/userspace/ucm2"/. "$MNT/usr/share/alsa/ucm2/"
fi

# 写入 charge-limit 与开机屏幕诊断服务
install -Dm755 "$REPO_DIR/userspace/scripts/charge-limit" "$MNT/usr/local/bin/charge-limit"
install -Dm644 "$REPO_DIR/userspace/systemd/charge-limit.service" "$MNT/etc/systemd/system/charge-limit.service"
ln -sf /etc/systemd/system/charge-limit.service "$MNT/etc/systemd/system/multi-user.target.wants/charge-limit.service"

install -Dm755 "$REPO_DIR/userspace/scripts/ursa-diag.sh" "$MNT/usr/local/bin/ursa-diag.sh"
install -Dm644 "$REPO_DIR/userspace/systemd/ursa-diag.service" "$MNT/etc/systemd/system/ursa-diag.service"
ln -sf /etc/systemd/system/ursa-diag.service "$MNT/etc/systemd/system/multi-user.target.wants/ursa-diag.service"

install -Dm755 "$REPO_DIR/userspace/scripts/ursa-init.sh" "$MNT/usr/local/bin/ursa-init.sh"
install -Dm644 "$REPO_DIR/userspace/systemd/ursa-init.service" "$MNT/etc/systemd/system/ursa-init.service"
ln -sf /etc/systemd/system/ursa-init.service "$MNT/etc/systemd/system/multi-user.target.wants/ursa-init.service"

install -Dm755 "$REPO_DIR/userspace/scripts/ursa-screen-monitor.py" "$MNT/usr/local/bin/ursa-screen-monitor.py"
install -Dm755 "$REPO_DIR/userspace/scripts/ursa-screen-toggle.sh" "$MNT/usr/local/bin/ursa-screen-toggle.sh"
install -Dm644 "$REPO_DIR/userspace/systemd/ursa-screen-toggle.service" "$MNT/etc/systemd/system/ursa-screen-toggle.service"
ln -sf /etc/systemd/system/ursa-screen-toggle.service "$MNT/etc/systemd/system/multi-user.target.wants/ursa-screen-toggle.service"
install -Dm644 "$REPO_DIR/userspace/systemd/99-ursa-powerkey.conf" "$MNT/etc/systemd/logind.conf.d/99-ursa-powerkey.conf"

# 禁用 NetworkManager 随机 MAC，WCN3990 固件拒绝用随机 MAC 发送认证帧
mkdir -p "$MNT/etc/NetworkManager/conf.d"
cat > "$MNT/etc/NetworkManager/conf.d/wifi-no-rand-mac.conf" <<'EOF'
[device]
wifi.scan-rand-mac-address=no

[connection]
wifi.cloned-mac-address=preserve
EOF

echo "==> 4/5 预置 Wi-Fi 连接、主机名与 SSH"
set -a; . "$CFG"; set +a
CONN="$MNT/etc/NetworkManager/system-connections/home.nmconnection"
mkdir -p "$(dirname "$CONN")"
UUID="$(cat /proc/sys/kernel/random/uuid)"
{
    echo "[connection]"
    echo "id=home"
    echo "uuid=$UUID"
    echo "type=wifi"
    echo "autoconnect=true"
    echo "autoconnect-priority=10"
    echo
    echo "[wifi]"
    echo "mode=infrastructure"
    echo "ssid=$WIFI_SSID"
    echo "cloned-mac-address=d8:ce:3a:8e:e7:85"
    [ -f "$ASSETS/config/wifi-hidden" ] && echo "hidden=true"
    echo
    if [ -n "${WIFI_PSK:-}" ]; then
        echo "[wifi-security]"
        echo "key-mgmt=wpa-psk"
        echo "psk=$WIFI_PSK"
        echo
    fi
    echo "[ipv4]"
    if [ -n "${STATIC_IP:-}" ]; then
        echo "method=manual"
        echo "address1=$STATIC_IP${GATEWAY:+,$GATEWAY}"
        [ -n "${DNS:-}" ] && echo "dns=$DNS"
    else
        echo "method=auto"
    fi
    echo
    echo "[ipv6]"
    echo "method=ignore"
} > "$CONN"
chmod 600 "$CONN"

# 设置主机名为 ursa，保持图形桌面 (graphical.target)
echo "ursa" > "$MNT/etc/hostname"
sed -i 's/127.0.1.1.*/127.0.1.1\tursa/' "$MNT/etc/hosts" 2>/dev/null || true
ln -sf /lib/systemd/system/graphical.target "$MNT/etc/systemd/system/default.target"

if [ -f "$MNT/usr/sbin/mobile-usb-gadget" ]; then
    sed -i 's/ecm\.usb0/rndis.usb0/g' "$MNT/usr/sbin/mobile-usb-gadget"
    echo "已将 mobile-usb-gadget 切换为 rndis.usb0"
fi

# 通过 qemu-aarch64-static 在 chroot 内安装 openssh-server（确保默认开启 SSH）
if [ ! -x "$MNT/usr/sbin/sshd" ]; then
    echo "==> 在 chroot 内安装 openssh-server..."
    if ! command -v qemu-aarch64-static >/dev/null 2>&1; then
        apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq qemu-user-static
    fi
    cp /usr/bin/qemu-aarch64-static "$MNT/usr/bin/"
    mount --bind /dev "$MNT/dev"
    mount --bind /proc "$MNT/proc"
    mount --bind /sys "$MNT/sys"
    ORIG_RESOLV=""
    if [ -L "$MNT/etc/resolv.conf" ]; then
        ORIG_RESOLV="$(readlink "$MNT/etc/resolv.conf")"
        rm -f "$MNT/etc/resolv.conf"
    elif [ -f "$MNT/etc/resolv.conf" ]; then
        cp "$MNT/etc/resolv.conf" "$MNT/etc/resolv.conf.bak"
    fi
    echo "nameserver 223.5.5.5" > "$MNT/etc/resolv.conf"
    DEBIAN_FRONTEND=noninteractive chroot "$MNT" apt-get update -qq
    DEBIAN_FRONTEND=noninteractive chroot "$MNT" apt-get install -y -qq openssh-server
    chroot "$MNT" systemctl enable ssh
    rm -f "$MNT/etc/resolv.conf"
    if [ -n "$ORIG_RESOLV" ]; then
        ln -sf "$ORIG_RESOLV" "$MNT/etc/resolv.conf"
    elif [ -f "$MNT/etc/resolv.conf.bak" ]; then
        mv "$MNT/etc/resolv.conf.bak" "$MNT/etc/resolv.conf"
    fi
    umount "$MNT/dev" "$MNT/proc" "$MNT/sys"
    rm -f "$MNT/usr/bin/qemu-aarch64-static"
fi

if [ -f "$MNT/lib/systemd/system/ssh.service" ]; then
    ln -sf /lib/systemd/system/ssh.service "$MNT/etc/systemd/system/multi-user.target.wants/ssh.service"
elif [ -f "$MNT/usr/lib/systemd/system/ssh.service" ]; then
    ln -sf /usr/lib/systemd/system/ssh.service "$MNT/etc/systemd/system/multi-user.target.wants/ssh.service"
fi

# 关闭首次引导后的 droid-juicer 覆盖（我们已离线注入了全套 ursa 固件）
mkdir -p "$MNT/var/lib/droid-juicer"
touch "$MNT/var/lib/droid-juicer/status" 2>/dev/null || true

echo "==> 5/5 检查关键服务与卸载"
ls -lh "$MNT/lib/firmware/qcom/sdm845/dipper/" | head -20
sync
umount "$MNT"

# 转为 Android sparse 镜像以便 fastboot 快速刷写（可选，保留 raw 或转 sparse）
echo "构建完成:"
ls -lh "$OUT_DIR/ursa-boot.img" "$OUT_DIR/ursa-rootfs.img"

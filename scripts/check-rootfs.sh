#!/usr/bin/env bash
set -euo pipefail
IMG=/mnt/e/Offload/dipper-mainline-port/out/ursa-rootfs.img
MNT=/tmp/mobian-ro
mkdir -p "$MNT"
umount "$MNT" 2>/dev/null || true
mount -o loop,ro "$IMG" "$MNT"
trap 'umount "$MNT" 2>/dev/null || true' EXIT

echo "=== NetworkManager 连接 ==="
ls -la "$MNT/etc/NetworkManager/system-connections/"
cat "$MNT/etc/NetworkManager/system-connections/home.nmconnection"

echo "=== systemd usb/gadget/ssh/rmtfs 服务 ==="
ls "$MNT/usr/lib/systemd/system/" "$MNT/lib/systemd/system/" 2>/dev/null | grep -iE 'usb|gadget|ssh|rmtfs|tqftp|pd-mapper|NetworkManager' || true

echo "=== multi-user.target.wants ==="
ls "$MNT/etc/systemd/system/multi-user.target.wants/" | grep -iE 'usb|gadget|ssh|rmtfs|tqftp|pd-mapper|NetworkManager|charge' || true

echo "=== mobile-usb-gadget ==="
cat "$MNT/usr/sbin/mobile-usb-gadget"
echo "=== mobile-usb-network-setup.service ==="
cat "$MNT/usr/lib/systemd/system/mobile-usb-network-setup.service" 2>/dev/null || true
echo "=== ssh units ==="
ls -la "$MNT/usr/lib/systemd/system/"*ssh* "$MNT/etc/systemd/system/sockets.target.wants/" 2>/dev/null || true
echo "=== kernel usb config ==="
grep -E 'CONFIG_USB_ETH|CONFIG_USB_G_|CONFIG_USB_F_RNDIS|CONFIG_USB_CONFIGFS' "$MNT/boot/config-"* 2>/dev/null || echo "NO_CONFIG_IN_BOOT"
echo "=== g_ether modules ==="
find "$MNT/lib/modules" -name '*g_ether*' -o -name '*usb_f_rndis*' 2>/dev/null || true

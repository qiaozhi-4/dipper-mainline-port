#!/bin/sh
# 开机诊断脚本：直接输出到手机屏幕 tty1，便于无触摸排障
sleep 12
exec > /dev/tty1 2>&1

echo ""
echo "========== URSA LINUX DIAG =========="
echo "KERNEL: $(uname -r)"
echo "NETDEVS: $(ls /sys/class/net | tr '\n' ' ')"
echo "--- nmcli device ---"
nmcli device status 2>&1
echo "--- nmcli up home ---"
nmcli connection up home 2>&1 || true
echo "--- ip -br addr ---"
ip -br addr 2>&1
echo "--- services ---"
systemctl is-active rmtfs tqftpserv pd-mapper NetworkManager ssh 2>&1 | tr '\n' ' '
echo ""
echo "--- ath10k fw ---"
ls -la /lib/firmware/ath10k/WCN3990/hw1.0/ 2>&1
echo "--- dmesg wifi/modem ---"
dmesg | grep -iE 'ath10k|wcn|mss|modem|ipa|18800000|firmware' | tail -18
echo "========== END DIAG =========="

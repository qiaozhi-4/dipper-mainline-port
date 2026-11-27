#!/bin/sh
# 关闭 UFS 休眠、时钟门控与运行时挂起，防止 pa_err 寄存器刷屏与复位；纯服务器模式下自动关闭屏幕；若冷启动触摸复位超时则自动重载
UFS_DIR="/sys/devices/platform/soc@0/1d84000.ufshc"
echo 0 > "$UFS_DIR/clkgate_enable" 2>/dev/null || true
echo 0 > "$UFS_DIR/auto_hibern8" 2>/dev/null || true
echo 0 > "$UFS_DIR/rpm_lvl" 2>/dev/null || true
echo 0 > "$UFS_DIR/spm_lvl" 2>/dev/null || true
echo on > "$UFS_DIR/power/control" 2>/dev/null || true

# 纯服务器模式下关闭屏幕背光与面板电源，降低功耗与发热
echo 0 > /sys/class/backlight/ae94000.dsi.0/brightness 2>/dev/null || true
echo 4 > /sys/class/backlight/ae94000.dsi.0/bl_power 2>/dev/null || true
echo 1 > /sys/class/graphics/fb0/blank 2>/dev/null || true

if dmesg | grep -q "fts_system_reset: ERROR"; then
    modprobe -r ftm5 2>/dev/null || true
    sleep 1
    modprobe ftm5 2>/dev/null || true
fi

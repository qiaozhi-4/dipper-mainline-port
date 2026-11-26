#!/bin/sh
# 关闭 UFS 休眠与时钟门控防止 pa_err 寄存器刷屏；若冷启动触摸复位超时则自动重载
echo 0 > /sys/devices/platform/soc@0/1d84000.ufshc/clkgate_enable 2>/dev/null || true
echo 0 > /sys/devices/platform/soc@0/1d84000.ufshc/auto_hibern8 2>/dev/null || true
if dmesg | grep -q "fts_system_reset: ERROR"; then
    modprobe -r ftm5 2>/dev/null || true
    sleep 1
    modprobe ftm5 2>/dev/null || true
fi

#!/bin/sh
# Ursa 屏幕监控与菜单守护启动器：
# 优先通过 fbterm 在 tty1 启用矢量中文字体；若未安装 fbterm 则降级为原生 tty1 英文模式。

TTY_DEV="/dev/tty1"
PY_BIN="/usr/bin/python3"
MON_SCRIPT="/usr/local/bin/ursa-screen-monitor.py"
FONT_FILE="/usr/share/consolefonts/Lat15-TerminusBold32x16.psf.gz"

export LANG=C.UTF-8
export LC_ALL=C.UTF-8

if command -v fbterm >/dev/null 2>&1; then
    # 若 DRM DPMS 处于 Off 状态，在启动 fbterm 前切换 VT 唤醒面板（避免在 fbterm 内切换导致退出）
    if [ -r /sys/class/drm/card1-DSI-1/dpms ] && [ "$(cat /sys/class/drm/card1-DSI-1/dpms 2>/dev/null)" != "On" ]; then
        chvt 2 2>/dev/null || true
        sleep 0.2
        chvt 1 2>/dev/null || true
        sleep 0.2
    fi
    echo 0 > /sys/class/backlight/ae94000.dsi.0/bl_power 2>/dev/null || true
    # 抑制低级别内核日志冲刷 tty1，关闭 fbcon 光标闪烁，并清空原生 fbcon 缓冲区与光标
    dmesg -n 2 2>/dev/null || true
    echo 0 > /sys/class/graphics/fbcon/cursor_blink 2>/dev/null || true
    printf '\033[H\033[2J\033[?25l\033[?1c' > "$TTY_DEV" 2>/dev/null || true
    exec < "$TTY_DEV" > "$TTY_DEV" 2>&1
    exec fbterm -n "Noto Sans Mono CJK SC" -s 24 -- "$PY_BIN" "$MON_SCRIPT"
fi

if [ ! -r "$FONT_FILE" ]; then
    FONT_FILE=$(ls /usr/share/consolefonts/*TerminusBold32x16.psf.gz 2>/dev/null | head -n 1)
fi
[ -r "$FONT_FILE" ] && setfont "$FONT_FILE" -C "$TTY_DEV" 2>/dev/null || true

exec "$PY_BIN" "$MON_SCRIPT" --tty "$TTY_DEV" --no-cjk

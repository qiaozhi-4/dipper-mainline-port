#!/bin/sh
# 监听电源键 (pm8941_pwrkey) 短按事件：息屏零开销，亮屏时每 3 秒刷新服务器状态到 tty1

BACKLIGHT_DIR="/sys/class/backlight/ae94000.dsi.0"
TTY_DEV="/dev/tty1"
STATE_FILE="/run/ursa-screen.state"
MON_PID_FILE="/run/ursa-screen-mon.pid"
FONT_FILE="/usr/share/consolefonts/Lat15-TerminusBold32x16.psf.gz"
STATE="off"
BOOT_COST=""
DEV_MODEL=""
OS_NAME=""
KERNEL_VER=""
FONT_SET=0
PREV_CPU_TOTAL=0
PREV_CPU_IDLE=0

find_pwrkey_dev() {
    for p in /sys/class/input/event*/device/name; do
        [ -r "$p" ] || continue
        if [ "$(cat "$p" 2>/dev/null)" = "pm8941_pwrkey" ]; then
            ev="${p%/device/name}"
            echo "/dev/input/${ev##*/}"
            return
        fi
    done
    echo "/dev/input/event0"
}

get_sys_meta() {
    if [ -z "$BOOT_COST" ]; then
        BOOT_COST="$(systemd-analyze 2>/dev/null | sed -n '1s/.*= //p')"
        [ -n "$BOOT_COST" ] || BOOT_COST="unknown"
    fi
    if [ -z "$DEV_MODEL" ]; then
        DEV_MODEL="$(tr -d '\0' < /sys/firmware/devicetree/base/model 2>/dev/null)"
        [ -n "$DEV_MODEL" ] || DEV_MODEL="$(uname -n 2>/dev/null || echo unknown)"
    fi
    if [ -z "$OS_NAME" ]; then
        OS_NAME="$(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME")"
        [ -n "$OS_NAME" ] || OS_NAME="Linux"
    fi
    if [ -z "$KERNEL_VER" ]; then
        KERNEL_VER="$(uname -r 2>/dev/null || echo unknown)"
    fi
}

get_cpu_temp() {
    max_t=0
    for f in /sys/class/thermal/thermal_zone*/temp; do
        [ -r "$f" ] || continue
        t=$(cat "$f" 2>/dev/null || echo 0)
        case "$t" in
            ''|*[!0-9]*) continue ;;
        esac
        [ "$t" -gt "$max_t" ] && max_t="$t"
    done
    awk "BEGIN { printf \"%.1f C\", $max_t / 1000 }"
}

get_cpu_usage() {
    read -r _ u n s id io irq sirq st _ < /proc/stat
    total=$((u + n + s + id + io + irq + sirq + st))
    idle=$((id + io))
    if [ "$PREV_CPU_TOTAL" -eq 0 ]; then
        PREV_CPU_TOTAL=$total
        PREV_CPU_IDLE=$idle
        sleep 0.2
        read -r _ u n s id io irq sirq st _ < /proc/stat
        total=$((u + n + s + id + io + irq + sirq + st))
        idle=$((id + io))
    fi
    dt=$((total - PREV_CPU_TOTAL))
    di=$((idle - PREV_CPU_IDLE))
    PREV_CPU_TOTAL=$total
    PREV_CPU_IDLE=$idle
    if [ "$dt" -gt 0 ]; then
        awk "BEGIN { printf \"%.1f%%\", ($dt - $di) * 100 / $dt }"
    else
        echo "0.0%"
    fi
}

render_dashboard() {
    get_sys_meta
    now=$(date '+%Y-%m-%d %H:%M:%S')
    boot_at=$(uptime -s 2>/dev/null || echo "unknown")
    up_time=$(uptime -p 2>/dev/null | sed 's/^up //' || echo "unknown")
    cpu_pct=$(get_cpu_usage)
    load_avg=$(awk '{print $1, $2, $3}' /proc/loadavg 2>/dev/null)
    cpu_temp=$(get_cpu_temp)
    mem_info=$(free -m | awk '/^Mem:/ {printf "%.1fG / %.1fG (%.1f%%)", $3/1024, $2/1024, ($3*100)/$2}')
    disk_info=$(df -h / | awk 'NR==2 {printf "%s / %s (%s)", $3, $2, $5}')
    ip_info=$(ip -4 -o addr show wlan0 2>/dev/null | awk '{print $4}' | head -n 1)
    [ -n "$ip_info" ] || ip_info="disconnected"

    {
        printf '\033[H\033[2J\033[?25l'
        # 顶部空 4 行、左侧缩进 3 格，避开刘海与屏幕圆角遮挡
        printf '\n\n\n\n'
        printf '   ========================================\n'
        printf '             URSA SERVER MONITOR\n'
        printf '   ========================================\n'
        printf '   Model     : %s\n' "$DEV_MODEL"
        printf '   OS        : %s\n' "$OS_NAME"
        printf '   Kernel    : %s\n' "$KERNEL_VER"
        printf '   ----------------------------------------\n'
        printf '   Time      : %s\n' "$now"
        printf '   Boot At   : %s\n' "$boot_at"
        printf '   Boot Cost : %s\n' "$BOOT_COST"
        printf '   Uptime    : %s\n' "$up_time"
        printf '   ----------------------------------------\n'
        printf '   CPU Usage : %s (load %s)\n' "$cpu_pct" "$load_avg"
        printf '   Max Temp  : %s\n' "$cpu_temp"
        printf '   Memory    : %s\n' "$mem_info"
        printf '   Disk (/)  : %s\n' "$disk_info"
        printf '   Wi-Fi IP  : %s\n' "$ip_info"
        printf '   ----------------------------------------\n'
        printf '   Services:\n'
        for svc in ssh nginx postgresql redis-server gcc-backend; do
            st=$(systemctl is-active "$svc" 2>/dev/null) || true
            [ -n "$st" ] || st="unknown"
            printf '     %-14s %s\n' "$svc" "$st"
        done
        printf '   ========================================\n'
        printf '   Press Power Key: Screen On / Off\n'
    } > "$TTY_DEV" 2>/dev/null || true
}

stop_monitor() {
    echo "off" > "$STATE_FILE" 2>/dev/null || true
    if [ -r "$MON_PID_FILE" ]; then
        mpid=$(cat "$MON_PID_FILE" 2>/dev/null)
        if [ -n "$mpid" ]; then
            kill "$mpid" 2>/dev/null || true
        fi
        rm -f "$MON_PID_FILE"
    fi
}

start_monitor() {
    stop_monitor
    echo "on" > "$STATE_FILE" 2>/dev/null || true
    (
        while [ "$(cat "$STATE_FILE" 2>/dev/null)" = "on" ]; do
            render_dashboard
            sleep 3
        done
    ) &
    echo "$!" > "$MON_PID_FILE"
}

screen_off() {
    stop_monitor
    TERM=linux setterm --blank force < "$TTY_DEV" > "$TTY_DEV" 2>/dev/null || true
    STATE="off"
}

screen_on() {
    TERM=linux setterm --blank poke < "$TTY_DEV" > "$TTY_DEV" 2>/dev/null || true
    if [ "$FONT_SET" = "0" ]; then
        if [ ! -r "$FONT_FILE" ]; then
            FONT_FILE=$(ls /usr/share/consolefonts/*TerminusBold32x16.psf.gz 2>/dev/null | head -n 1)
        fi
        [ -r "$FONT_FILE" ] && setfont "$FONT_FILE" -C "$TTY_DEV" 2>/dev/null || true
        FONT_SET=1
    fi
    echo 300 > "$BACKLIGHT_DIR/brightness" 2>/dev/null || true
    STATE="on"
    start_monitor
}

trap 'stop_monitor; exit 0' INT TERM

# 开机后默认立即进入完全息屏状态 (dpms: Off, bl_power: 4)
screen_off
DEV="$(find_pwrkey_dev)"

while true; do
    if [ ! -r "$DEV" ]; then
        sleep 2
        continue
    fi
    # 64位 input_event 为 24 字节，第 9/10/11 个 uint16 对应 type/code/value
    stdbuf -oL od -An -v -w24 -tu2 "$DEV" | while read -r _ _ _ _ _ _ _ _ ev_type ev_code ev_val _; do
        if [ "$ev_type" = "1" ] && [ "$ev_code" = "116" ] && [ "$ev_val" = "1" ]; then
            if [ "$STATE" = "off" ]; then
                screen_on
            else
                screen_off
                # 延后 0.15s 再次强制息屏，避免电源键 kbd 事件唤醒 tty1
                sleep 0.15
                screen_off
            fi
        fi
    done
    sleep 1
done

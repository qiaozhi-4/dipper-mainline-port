#!/usr/bin/env python3
"""Ursa 屏幕监控与交互菜单守护进程（纯标准库实现）。

功能特性：
1. 息屏零开销：息屏时仅阻塞监听电源键唤醒，CPU 0% 占用。
2. 三键交互：音量+/- 移动光标（支持长按连发），电源键短按（<2s）确认，长按（>=2s）立即息屏。
3. 多级菜单：监控面板、主菜单、监控服务多选、服务控制、刷新间隔、亮度调节、中英双语切换（默认中文）、电源操作。
4. 持久化配置：保存在 /etc/ursa-screen-monitor.conf。
"""

from __future__ import annotations

import argparse
try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]
import ipaddress
import json
import os
import selectors
import shutil
import signal
import struct
import subprocess
import sys
try:
    import termios
except ImportError:  # pragma: no cover
    termios = None  # type: ignore[assignment]
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

# ============================ 硬件与路径常量 ============================

TTY_DEV = "/dev/tty1"
FB_BLANK_PATH = "/sys/class/graphics/fb0/blank"
BACKLIGHT_PATH = "/sys/class/backlight/ae94000.dsi.0/brightness"
BL_POWER_PATH = "/sys/class/backlight/ae94000.dsi.0/bl_power"
MAX_BRIGHTNESS_PATH = "/sys/class/backlight/ae94000.dsi.0/max_brightness"
DRM_DPMS_PATH = "/sys/class/drm/card1-DSI-1/dpms"
CONFIG_PATH = "/etc/ursa-screen-monitor.conf"

# Linux input_event (64-bit): tv_sec(q), tv_usec(q), type(H), code(H), value(i)
INPUT_EVENT_FMT = "qqHHi"
INPUT_EVENT_SIZE = struct.calcsize(INPUT_EVENT_FMT)

EV_KEY = 1
KEY_VOLUMEDOWN = 114
KEY_VOLUMEUP = 115
KEY_POWER = 116

# 目标设备名称（对应设备树：pm8941_pwrkey / pm8941_resin / gpio-keys）
TARGET_INPUT_NAMES = {"pm8941_pwrkey", "pm8941_resin", "gpio-keys"}

LONG_PRESS_SEC = 2.0
SCREEN_COLS = 58  # 适配 1080px / 16px 字体并留出左右圆角安全边距
LIST_PAGE_SIZE = 18

DEFAULT_CONFIG: dict[str, Any] = {
    "lang": "zh",
    "services": [],
    "refresh_sec": 3,
    "brightness": 300,
    "screen_timeout_sec": 120,
}

BRIGHTNESS_LEVELS = [
    ("low", 80),
    ("mid", 300),
    ("high", 700),
]
REFRESH_LEVELS = [1, 3, 5, 10]
SCREEN_TIMEOUT_LEVELS = [60, 120, 300, 600, 1800, 0]

# 公网 IP 探测配置（纯文本接口，按顺序回退）
PUBLIC_IP_ENDPOINTS = (
    "https://ip.sb",
    "https://ifconfig.me/ip",
    "https://ipinfo.io/ip",
    "https://ident.me",
)
PUBLIC_IP_TTL_SEC = 300.0
PUBLIC_IP_RETRY_SEC = 30.0

# ============================ ANSI 样式常量 ============================

RST = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
REV = "\033[7m"
FG_CYAN = "\033[36m"
FG_GREEN = "\033[32m"
FG_YELLOW = "\033[33m"
FG_RED = "\033[31m"
FG_WHITE = "\033[37m"
FG_GRAY = "\033[90m"
BG_BLUE = "\033[44m"

# ============================ 双语字典 ============================

I18N: dict[str, dict[str, str]] = {
    "zh": {
        "title_dash": "URSA 服务器监控面板",
        "title_main": "系统设置与主菜单",
        "title_svc_sel": "选择监控服务",
        "title_svc_ctrl": "服务快捷控制",
        "title_svc_act": "操作服务",
        "title_power": "系统电源操作",
        "lbl_model": "设备型号",
        "lbl_os": "操作系统",
        "lbl_arch": "系统架构",
        "lbl_kernel": "内核版本",
        "lbl_time": "当前时间",
        "lbl_boot_at": "开机时间",
        "lbl_boot_cost": "启动耗时",
        "lbl_uptime": "运行时长",
        "lbl_cpu": "CPU 负载",
        "lbl_temp": "最高温度",
        "lbl_bat": "电池状态",
        "lbl_mem": "物理内存",
        "lbl_swap": "交换分区",
        "lbl_disk": "系统磁盘",
        "lbl_wifi": "Wi-Fi IP",
        "lbl_public_ip": "公网 IP",
        "lbl_net_rate": "实时网速",
        "lbl_net_tot": "累计流量",
        "lbl_conn": "连接会话",
        "lbl_services": "服务状态监听",
        "lbl_top_proc": "CPU 占用前三进程",
        "btn_enter_menu": "[ 进入系统配置菜单 ]",
        "hint_dash": "音量键:移动 | 电源短按:菜单 | 电源长按2s:息屏",
        "hint_menu": "音量键:选择 | 电源短按:确定 | 电源长按2s:息屏",
        "hint_svc_sel": "音量键:移动 | 短按:勾选/取消 | 长按2s:息屏",
        "holding_sleep": "继续按住电源键息屏...",
        "back_dash": "< 返回监控面板",
        "back_main": "< 返回主菜单",
        "back_list": "< 返回服务列表",
        "m_sel_svc": "选择监控服务",
        "m_ctrl_svc": "服务快捷控制",
        "m_refresh": "刷新间隔",
        "m_bright": "屏幕亮度",
        "m_auto_sleep": "自动息屏",
        "m_lang": "界面语言",
        "m_power": "系统电源操作",
        "lang_name": "中文 (简体)",
        "bright_low": "低",
        "bright_mid": "中",
        "bright_high": "高",
        "sleep_never": "永不",
        "sleep_min": "{m} 分钟",
        "no_svc_selected": "未选择任何服务，请在菜单中添加",
        "selected_cnt": "已选 {n} 项",
        "svc_missing": "(不存在)",
        "act_restart": "重启服务 (restart)",
        "act_start": "启动服务 (start)",
        "act_stop": "停止服务 (stop)",
        "msg_saved": "配置已保存",
        "msg_done": "执行成功: {cmd}",
        "msg_fail": "执行失败: {cmd}",
        "pwr_reboot": "重启设备 (需再次确认)",
        "pwr_poweroff": "关闭设备 (需再次确认)",
        "pwr_confirm_reboot": "!! 确认立即重启设备？再按电源键执行 !!",
        "pwr_confirm_off": "!! 确认立即关闭设备？再按电源键执行 !!",
        "disconnected": "未连接",
        "fetching": "获取中...",
        "unavailable": "不可用",
        "none": "未启用",
        "unknown": "未知",
        "lbl_status": "当前状态",
        "tcp_login": "{tcp} TCP | {ssh} 登录",
        "bat_charging": "充电中",
        "bat_discharging": "放电中",
        "bat_not_charging": "未充电",
        "bat_full": "已充满",
        "bat_paused": "暂停充电",
        "bat_unknown": "未知",
    },
    "en": {
        "title_dash": "URSA SERVER MONITOR",
        "title_main": "SYSTEM MENU",
        "title_svc_sel": "SELECT MONITOR SERVICES",
        "title_svc_ctrl": "SERVICE CONTROL",
        "title_svc_act": "SERVICE ACTION",
        "title_power": "POWER OPTIONS",
        "lbl_model": "Model",
        "lbl_os": "OS",
        "lbl_arch": "Arch",
        "lbl_kernel": "Kernel",
        "lbl_time": "Time",
        "lbl_boot_at": "Boot At",
        "lbl_boot_cost": "Boot Cost",
        "lbl_uptime": "Uptime",
        "lbl_cpu": "CPU Usage",
        "lbl_temp": "Max Temp",
        "lbl_bat": "Battery",
        "lbl_mem": "Memory",
        "lbl_swap": "Swap",
        "lbl_disk": "Disk (/)",
        "lbl_wifi": "Wi-Fi IP",
        "lbl_public_ip": "Public IP",
        "lbl_net_rate": "Net Rate",
        "lbl_net_tot": "Net Total",
        "lbl_conn": "Conn/User",
        "lbl_services": "Monitored Services",
        "lbl_top_proc": "Top CPU Processes",
        "btn_enter_menu": "[ Open Configuration Menu ]",
        "hint_dash": "Vol+/-:Move | Pwr Short:Menu | Hold 2s:Sleep",
        "hint_menu": "Vol+/-:Move | Pwr Short:OK | Hold 2s:Sleep",
        "hint_svc_sel": "Vol+/-:Move | Short:Toggle | Hold 2s:Sleep",
        "holding_sleep": "Keep holding Power to sleep...",
        "back_dash": "< Back to Dashboard",
        "back_main": "< Back to Main Menu",
        "back_list": "< Back to Service List",
        "m_sel_svc": "Select Monitored Services",
        "m_ctrl_svc": "Service Control",
        "m_refresh": "Refresh Interval",
        "m_bright": "Brightness",
        "m_auto_sleep": "Auto Sleep",
        "m_lang": "Language",
        "m_power": "Power Options",
        "lang_name": "English",
        "bright_low": "Low",
        "bright_mid": "Mid",
        "bright_high": "High",
        "sleep_never": "Never",
        "sleep_min": "{m}m",
        "no_svc_selected": "No services selected",
        "selected_cnt": "{n} selected",
        "svc_missing": "(missing)",
        "act_restart": "Restart Service",
        "act_start": "Start Service",
        "act_stop": "Stop Service",
        "msg_saved": "Config saved",
        "msg_done": "Done: {cmd}",
        "msg_fail": "Failed: {cmd}",
        "pwr_reboot": "Reboot Device (Confirm)",
        "pwr_poweroff": "Power Off Device (Confirm)",
        "pwr_confirm_reboot": "!! Confirm REBOOT? Press Power again !!",
        "pwr_confirm_off": "!! Confirm POWEROFF? Press Power again !!",
        "disconnected": "disconnected",
        "fetching": "fetching...",
        "unavailable": "unavailable",
        "none": "none",
        "unknown": "unknown",
        "lbl_status": "Status",
        "tcp_login": "{tcp} TCP | {ssh} login",
        "bat_charging": "Charging",
        "bat_discharging": "Discharging",
        "bat_not_charging": "Not charging",
        "bat_full": "Full",
        "bat_paused": "Paused",
        "bat_unknown": "Unknown",
    },
}


# ============================ 文本排版工具 ============================


def char_width(ch: str) -> int:
    """计算单个字符在终端中的显示列宽。"""
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def disp_width(text: str) -> int:
    """计算不含 ANSI 转义序列的纯文本显示宽度。"""
    return sum(char_width(c) for c in text)


def clip_str(text: str, max_w: int) -> str:
    """按终端显示列宽截断文本，超出部分以 .. 结尾。"""
    if disp_width(text) <= max_w:
        return text
    if max_w <= 2:
        return "." * max_w
    acc: list[str] = []
    cur = 0
    for ch in text:
        w = char_width(ch)
        if cur + w > max_w - 2:
            break
        acc.append(ch)
        cur += w
    return "".join(acc) + ".."


def pad_right(text: str, width: int) -> str:
    """按终端显示列宽右侧补齐空格。"""
    clipped = clip_str(text, width)
    pad = max(0, width - disp_width(clipped))
    return clipped + (" " * pad)


def make_bar(pct: float, width: int = 10) -> str:
    """生成带颜色分级的紧凑进度条。"""
    pct_clamped = max(0.0, min(100.0, pct))
    filled = int(round(pct_clamped * width / 100.0))
    empty = width - filled
    if pct_clamped >= 85.0:
        color = FG_RED
    elif pct_clamped >= 65.0:
        color = FG_YELLOW
    else:
        color = FG_GREEN
    return f"{color}[{'█' * filled}{'░' * empty}]{RST}"


def format_bytes(num: int) -> str:
    """将字节数格式化为易读单位。"""
    val = float(max(0, num))
    if val >= 1073741824:
        return f"{val / 1073741824:.2f}G"
    if val >= 1048576:
        return f"{val / 1048576:.1f}M"
    if val >= 1024:
        return f"{val / 1024:.0f}K"
    return f"{int(val)}B"


# ============================ 系统采集工具 ============================


def read_text(path: str, default: str = "") -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return default


def run_cmd(cmd: list[str], timeout: float = 2.0) -> tuple[int, str]:
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=False,
        )
        return res.returncode, res.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def list_all_services() -> list[str]:
    """扫描系统内可管理的 systemd 服务并去重排序。"""
    services: set[str] = set()
    rc, out = run_cmd(
        ["systemctl", "list-unit-files", "--type=service", "--no-pager", "--no-legend"],
        timeout=3.0,
    )
    if rc == 0 and out:
        for line in out.splitlines():
            parts = line.split()
            if not parts:
                continue
            unit = parts[0]
            if not unit.endswith(".service"):
                continue
            name = unit[:-8]
            # 跳过模板服务与底层一次性初始化服务，保持列表精简实用
            if "@" in name:
                continue
            if name.startswith(("systemd-", "plymouth-", "initrd-", "modprobe@", "getty@")):
                continue
            services.add(name)

    # 补充 /etc/systemd/system 下的自定义服务
    sys_dir = Path("/etc/systemd/system")
    if sys_dir.is_dir():
        for p in sys_dir.glob("*.service"):
            if "@" not in p.name:
                services.add(p.stem)

    return sorted(services)


class SystemCollector:
    """系统指标采集器，保留跨周期采样状态以计算 CPU/网速。"""

    def __init__(self) -> None:
        self.boot_cost = ""
        self.dev_model = ""
        self.os_name = ""
        self.arch_name = ""
        self.kernel_ver = ""
        self.prev_cpu_total = 0
        self.prev_cpu_idle = 0
        self.prev_rx = 0
        self.prev_tx = 0
        self.prev_net_ts = 0.0
        self._public_ip_lock = threading.Lock()
        self.public_ip = ""
        self.public_ip_state = "idle"
        self.public_ip_ts = 0.0
        self.public_ip_attempt_ts = 0.0
        self.public_ip_fetching = False
        self.last_local_ip = ""

    def ensure_meta(self) -> None:
        if not self.boot_cost:
            _, out = run_cmd(["systemd-analyze"])
            if out and "=" in out.splitlines()[0]:
                self.boot_cost = out.splitlines()[0].split("=", 1)[1].strip()
            else:
                self.boot_cost = "unknown"
        if not self.dev_model:
            raw = read_text("/sys/firmware/devicetree/base/model").replace("\x00", "")
            self.dev_model = raw or os.uname().nodename
        if not self.os_name:
            os_rel = read_text("/etc/os-release")
            for line in os_rel.splitlines():
                if line.startswith("PRETTY_NAME="):
                    self.os_name = line.split("=", 1)[1].strip().strip('"')
                    break
            if not self.os_name:
                self.os_name = "Linux"
        if not self.arch_name:
            _, dpkg_arch = run_cmd(["dpkg", "--print-architecture"])
            mach = os.uname().machine
            self.arch_name = f"{dpkg_arch} ({mach})" if dpkg_arch and dpkg_arch != mach else mach
        if not self.kernel_ver:
            self.kernel_ver = os.uname().release

    def get_cpu_pct(self) -> float:
        def _read_stat() -> tuple[int, int]:
            line = read_text("/proc/stat").splitlines()[0]
            vals = [int(x) for x in line.split()[1:9]]
            total = sum(vals)
            idle = vals[3] + vals[4]
            return total, idle

        try:
            total, idle = _read_stat()
            if self.prev_cpu_total == 0:
                self.prev_cpu_total, self.prev_cpu_idle = total, idle
                time.sleep(0.15)
                total, idle = _read_stat()
            dt = total - self.prev_cpu_total
            di = idle - self.prev_cpu_idle
            self.prev_cpu_total, self.prev_cpu_idle = total, idle
            if dt > 0:
                return max(0.0, min(100.0, (dt - di) * 100.0 / dt))
        except (OSError, ValueError, IndexError):
            pass
        return 0.0

    def get_max_temp(self) -> float:
        max_t = 0
        for p in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
            txt = read_text(str(p))
            if txt.isdigit():
                val = int(txt)
                if val > max_t:
                    max_t = val
        return max_t / 1000.0

    def get_battery(self) -> dict[str, Any] | None:
        bdir = Path("/sys/class/power_supply/qcom-battery")
        if not (bdir / "capacity").exists():
            return None
        cap = read_text(str(bdir / "capacity"), "?")
        st = read_text(str(bdir / "status"), "Unknown")
        t_raw = read_text(str(bdir / "temp"), "0")
        try:
            t_c = int(t_raw) / 10.0
        except ValueError:
            t_c = 0.0

        # 主线 pmi8998 驱动在 USB 在线且 current_max=0 限流停充时，status 仍会报 Charging，
        # 因此结合充电器 online/current_max 与电池实时电流判断是否处于限流停充状态。
        cdir = Path("/sys/class/power_supply/pmi8998-charger")
        chg_online = read_text(str(cdir / "online"), "")
        chg_max = read_text(str(cdir / "current_max"), "")
        st_txt = "Paused" if (chg_online == "1" and chg_max == "0") else st

        cur_raw = read_text(str(bdir / "current_now"), "")
        cur_ma: int | None = None
        try:
            cur_ma = round(int(cur_raw) / 1000.0)
        except ValueError:
            pass

        return {
            "cap": cap,
            "status": st_txt,
            "cur_ma": cur_ma,
            "temp_c": t_c,
        }

    def get_mem_swap(self) -> tuple[str, float, str, float]:
        info: dict[str, int] = {}
        for line in read_text("/proc/meminfo").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                val = parts[1].strip().split()[0]
                if val.isdigit():
                    info[parts[0]] = int(val)
        mem_tot = info.get("MemTotal", 0)
        mem_avail = info.get("MemAvailable", 0)
        mem_used = max(0, mem_tot - mem_avail)
        mem_pct = (mem_used * 100.0 / mem_tot) if mem_tot > 0 else 0.0
        mem_str = f"{mem_used / 1048576:.1f}G/{mem_tot / 1048576:.1f}G"

        swap_tot = info.get("SwapTotal", 0)
        swap_free = info.get("SwapFree", 0)
        swap_used = max(0, swap_tot - swap_free)
        if swap_tot > 0:
            swap_pct = swap_used * 100.0 / swap_tot
            swap_str = f"{swap_used / 1048576:.1f}G/{swap_tot / 1048576:.1f}G"
        else:
            swap_pct = 0.0
            swap_str = ""
        return mem_str, mem_pct, swap_str, swap_pct

    def get_disk_root(self) -> tuple[str, float]:
        st = os.statvfs("/")
        tot = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = max(0, (st.f_blocks - st.f_bfree) * st.f_frsize)
        pct = (used * 100.0 / tot) if tot > 0 else 0.0
        return f"{format_bytes(used)}/{format_bytes(tot)}", pct

    def get_net_stats(self, iface: str = "wlan0") -> tuple[str, str, str]:
        _, ip_out = run_cmd(["ip", "-4", "-o", "addr", "show", iface])
        ip_str = ""
        if ip_out:
            parts = ip_out.splitlines()[0].split()
            if len(parts) >= 4:
                ip_str = parts[3]

        rx = int(read_text(f"/sys/class/net/{iface}/statistics/rx_bytes", "0") or 0)
        tx = int(read_text(f"/sys/class/net/{iface}/statistics/tx_bytes", "0") or 0)
        now = time.monotonic()
        if self.prev_net_ts == 0.0 or now <= self.prev_net_ts:
            rx_rate = tx_rate = "0K/s"
        else:
            dt = now - self.prev_net_ts
            drx = max(0, int((rx - self.prev_rx) / dt))
            dtx = max(0, int((tx - self.prev_tx) / dt))
            rx_rate = f"{format_bytes(drx)}/s"
            tx_rate = f"{format_bytes(dtx)}/s"
        self.prev_rx, self.prev_tx, self.prev_net_ts = rx, tx, now
        rate_str = f"↓{rx_rate} ↑{tx_rate}"
        tot_str = f"↓{format_bytes(rx)} ↑{format_bytes(tx)}"
        return ip_str, rate_str, tot_str

    @staticmethod
    def _fetch_public_ip_once() -> str:
        """依次请求轻量级公网 IP 接口并校验返回的 IP 格式。"""
        for url in PUBLIC_IP_ENDPOINTS:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "curl/8.0"},
            )
            try:
                with urllib.request.urlopen(req, timeout=2.5) as resp:
                    raw = resp.read(64).decode("utf-8", errors="ignore").strip()
                ip_obj = ipaddress.ip_address(raw)
                return str(ip_obj)
            except (urllib.error.URLError, OSError, ValueError):
                continue
        return ""

    def _refresh_public_ip_worker(self) -> None:
        """后台线程异步获取公网 IP，避免阻塞面板渲染与按键响应。"""
        fetched = self._fetch_public_ip_once()
        now = time.monotonic()
        with self._public_ip_lock:
            self.public_ip_fetching = False
            if fetched:
                self.public_ip = fetched
                self.public_ip_ts = now
                self.public_ip_state = "ok"
            elif not self.public_ip:
                self.public_ip_state = "unavailable"

    def get_public_ip(self, local_ip: str) -> tuple[str, str]:
        """返回缓存的公网 IP 与状态，并在需要时触发后台异步刷新。"""
        now = time.monotonic()
        with self._public_ip_lock:
            if not local_ip:
                self.last_local_ip = ""
                self.public_ip = ""
                self.public_ip_ts = 0.0
                self.public_ip_state = "disconnected"
                return "", "disconnected"

            ip_changed = local_ip != self.last_local_ip
            if ip_changed:
                self.last_local_ip = local_ip
                self.public_ip_ts = 0.0

            need_refresh = (
                ip_changed
                or (not self.public_ip and (now - self.public_ip_attempt_ts >= PUBLIC_IP_RETRY_SEC))
                or (
                    bool(self.public_ip)
                    and (now - self.public_ip_ts >= PUBLIC_IP_TTL_SEC)
                    and (now - self.public_ip_attempt_ts >= PUBLIC_IP_RETRY_SEC)
                )
            )
            if need_refresh and not self.public_ip_fetching:
                self.public_ip_fetching = True
                self.public_ip_attempt_ts = now
                if not self.public_ip:
                    self.public_ip_state = "fetching"
                threading.Thread(target=self._refresh_public_ip_worker, daemon=True).start()

            return self.public_ip, self.public_ip_state

    def collect(self, monitored_services: list[str]) -> dict[str, Any]:
        self.ensure_meta()
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        _, boot_at = run_cmd(["uptime", "-s"])
        uptime_raw = read_text("/proc/uptime").split()
        try:
            uptime_sec: int | None = max(0, int(float(uptime_raw[0]))) if uptime_raw else None
        except ValueError:
            uptime_sec = None
        cpu_pct = self.get_cpu_pct()
        load_parts = read_text("/proc/loadavg").split()[:3]
        load_str = " ".join(load_parts) if load_parts else "-"
        temp_c = self.get_max_temp()
        bat_info = self.get_battery()
        mem_str, mem_pct, swap_str, swap_pct = self.get_mem_swap()
        disk_str, disk_pct = self.get_disk_root()
        ip_str, net_rate, net_tot = self.get_net_stats()
        public_ip, public_ip_state = self.get_public_ip(ip_str)
        _, ss_out = run_cmd(["ss", "-Htan", "state", "established"])
        tcp_cnt = len(ss_out.splitlines()) if ss_out else 0
        _, who_out = run_cmd(["who"])
        ssh_cnt = len(who_out.splitlines()) if who_out else 0

        svc_states: list[tuple[str, str]] = []
        for svc in monitored_services:
            _, st = run_cmd(["systemctl", "is-active", svc], timeout=1.0)
            svc_states.append((svc, st or "unknown"))

        _, ps_out = run_cmd(
            ["ps", "-eo", "comm,%cpu,%mem", "--sort=-%cpu", "--no-headers"], timeout=1.5
        )
        top_procs: list[tuple[str, str, str]] = []
        for line in ps_out.splitlines()[:3]:
            parts = line.split()
            if len(parts) >= 3:
                top_procs.append((parts[0], parts[1], parts[2]))

        return {
            "model": self.dev_model,
            "os": self.os_name,
            "arch": self.arch_name,
            "kernel": self.kernel_ver,
            "now": now_str,
            "boot_at": boot_at or "",
            "boot_cost": self.boot_cost,
            "uptime_sec": uptime_sec,
            "cpu_pct": cpu_pct,
            "load": load_str,
            "temp_c": temp_c,
            "battery": bat_info,
            "mem_str": mem_str,
            "mem_pct": mem_pct,
            "swap_str": swap_str,
            "swap_pct": swap_pct,
            "disk_str": disk_str,
            "disk_pct": disk_pct,
            "ip": ip_str,
            "public_ip": public_ip,
            "public_ip_state": public_ip_state,
            "net_rate": net_rate,
            "net_tot": net_tot,
            "tcp_cnt": tcp_cnt,
            "ssh_cnt": ssh_cnt,
            "svc_states": svc_states,
            "top_procs": top_procs,
        }


# ============================ 屏幕与输出管理 ============================


class ScreenController:
    """负责物理背光、帧缓冲息屏与终端输出流控制。"""

    def __init__(self, tty_path: str, use_cjk: bool) -> None:
        self.tty_path = tty_path
        self.use_cjk = use_cjk
        self.is_on = False
        self.out_fp = sys.stdout
        self.own_fp = False
        if tty_path:
            self.out_fp = open(tty_path, "w", encoding="utf-8", buffering=1)
            self.own_fp = True
        self.max_brightness = self._read_max_brightness()
        self._fb_fp = None
        self._fb_vinfo: bytearray | None = None
        if use_cjk:
            self._init_fb_pan()

    def _init_fb_pan(self) -> None:
        try:
            if fcntl is None:
                return
            fp = open("/dev/fb0", "r+b", buffering=0)
            vinfo = bytearray(160)
            fcntl.ioctl(fp.fileno(), 0x4600, vinfo)  # FBIOGET_VSCREENINFO
            self._fb_fp = fp
            self._fb_vinfo = vinfo
        except OSError:
            self._fb_fp = None
            self._fb_vinfo = None

    def flush_fb(self) -> None:
        """强制触发 DSI Command Mode 面板刷新帧缓冲。"""
        if self._fb_fp is None or self._fb_vinfo is None or fcntl is None:
            return
        try:
            time.sleep(0.015)
            fcntl.ioctl(self._fb_fp.fileno(), 0x4606, self._fb_vinfo)  # FBIOPAN_DISPLAY
        except OSError:
            pass

    def _read_max_brightness(self) -> int:
        raw = read_text(MAX_BRIGHTNESS_PATH)
        return int(raw) if raw.isdigit() else 1023

    def set_brightness(self, val: int) -> None:
        clamped = max(10, min(self.max_brightness, val))
        try:
            Path(BACKLIGHT_PATH).write_text(f"{clamped}\n", encoding="utf-8")
        except OSError:
            pass

    def _write_fb_blank(self, val: int) -> None:
        try:
            Path(FB_BLANK_PATH).write_text(f"{val}\n", encoding="utf-8")
        except OSError:
            pass

    def _write_bl_power(self, val: int) -> None:
        try:
            Path(BL_POWER_PATH).write_text(f"{val}\n", encoding="utf-8")
        except OSError:
            pass

    def turn_off(self) -> None:
        """息屏：仅清黑屏幕并将背光设为 0，避免 fb0/blank=1 触发 msm DPU encoder 锁死。"""
        self.is_on = False
        try:
            Path(BACKLIGHT_PATH).write_text("0\n", encoding="utf-8")
        except OSError:
            pass
        self.write("\033[H\033[2J\033[?25l\033[?1c")

    def turn_on_prepare(self) -> None:
        """确保背光电源开启并清屏，待首帧渲染完成后再点亮背光。"""
        self._write_bl_power(0)
        self.write("\033[H\033[2J\033[?25l\033[?1c")
        self.is_on = True

    def turn_on_backlight(self, brightness: int) -> None:
        self.set_brightness(brightness)

    def write(self, data: str) -> None:
        try:
            self.out_fp.write(data)
            self.out_fp.flush()
            if self.use_cjk:
                self.flush_fb()
        except OSError:
            pass

    def close(self) -> None:
        if self._fb_fp is not None:
            try:
                self._fb_fp.close()
            except OSError:
                pass
        if self.own_fp:
            try:
                self.out_fp.close()
            except OSError:
                pass


# ============================ 监控与菜单主应用 ============================


class UrsaApp:
    """整合输入监听、状态机、菜单交互与面板渲染。"""

    def __init__(self, use_cjk: bool, tty_path: str) -> None:
        self.use_cjk = use_cjk
        self.screen = ScreenController(tty_path, use_cjk)
        self.collector = SystemCollector()
        self.config = self._load_config()
        self.running = True

        # 界面状态：dashboard | main_menu | select_services | control_services | service_action | power_menu
        self.page = "dashboard"
        self.cursor = 0
        self.scroll = 0
        self.all_services: list[str] = []
        self.missing_services: set[str] = set()
        self.active_service = ""
        self.power_confirm = ""  # "" | "reboot" | "poweroff"
        self.toast = ""
        self.toast_until = 0.0

        # 按键状态
        self.pwr_press_ts: float | None = None
        self.ignore_next_pwr_release = False
        self.vol_hold_code: int | None = None
        self.vol_next_repeat = 0.0
        self.last_dash_refresh = 0.0
        self.last_activity_ts = time.monotonic()
        self.cached_snap: dict[str, Any] | None = None

        self.sel = selectors.DefaultSelector()
        self.input_fds: list[int] = []
        self.box_cols = 52
        self.left_pad = 3
        self.list_page_size = 18

    def _sync_term_size(self) -> None:
        """动态读取输出终端真实宽高，保证边框在屏幕内左右居中且不折行。"""
        cols, rows = 60, 64
        if fcntl is not None and termios is not None:
            try:
                res = fcntl.ioctl(self.screen.out_fp.fileno(), termios.TIOCGWINSZ, b"\x00" * 8)
                r, c, _, _ = struct.unpack("HHHH", res)
                if r > 0 and c > 0:
                    rows, cols = r, c
            except OSError:
                cols, rows = shutil.get_terminal_size((60, 64))
        else:
            cols, rows = shutil.get_terminal_size((60, 64))
        self.box_cols = max(36, cols - 8)
        self.left_pad = max(1, (cols - (self.box_cols + 2)) // 2)
        self.list_page_size = max(8, rows - 14)

    def _load_config(self) -> dict[str, Any]:
        cfg = dict(DEFAULT_CONFIG)
        cfg["services"] = list(DEFAULT_CONFIG["services"])
        try:
            raw = json.loads(Path(CONFIG_PATH).read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if raw.get("lang") in ("zh", "en"):
                    cfg["lang"] = raw["lang"]
                if isinstance(raw.get("services"), list):
                    cfg["services"] = [str(s) for s in raw["services"] if s]
                if raw.get("refresh_sec") in REFRESH_LEVELS:
                    cfg["refresh_sec"] = int(raw["refresh_sec"])
                if isinstance(raw.get("brightness"), int):
                    cfg["brightness"] = raw["brightness"]
                if raw.get("screen_timeout_sec") in SCREEN_TIMEOUT_LEVELS:
                    cfg["screen_timeout_sec"] = int(raw["screen_timeout_sec"])
        except (OSError, json.JSONDecodeError):
            pass
        # 若底层终端不支持 CJK（无 fbterm），回退为英文显示防止方块乱码
        if not self.use_cjk:
            cfg["lang"] = "en"
        return cfg

    def _save_config(self) -> None:
        try:
            Path(CONFIG_PATH).write_text(
                json.dumps(self.config, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def t(self, key: str, **kwargs: Any) -> str:
        lang = self.config["lang"] if self.use_cjk else "en"
        txt = I18N.get(lang, I18N["en"]).get(key, key)
        return txt.format(**kwargs) if kwargs else txt

    def set_toast(self, msg: str, sec: float = 2.5) -> None:
        self.toast = msg
        self.toast_until = time.monotonic() + sec

    def _format_screen_timeout(self, sec: int) -> str:
        if sec <= 0:
            return self.t("sleep_never")
        return self.t("sleep_min", m=sec // 60)

    def _sleep_now(self) -> None:
        self.pwr_press_ts = None
        self.vol_hold_code = None
        self.power_confirm = ""
        self.screen.turn_off()

    def _wake_up(self) -> None:
        """点亮屏幕并切回监控面板首页，同时刷新无操作计时。"""
        self.pwr_press_ts = None
        self.vol_hold_code = None
        self.last_activity_ts = time.monotonic()
        self.page = "dashboard"
        self.cursor = 0
        self.scroll = 0
        self.power_confirm = ""
        self.screen.turn_on_backlight(self.config["brightness"])
        self.screen.turn_on_prepare()
        self.last_dash_refresh = 0.0
        self.render(force_collect=True)

    def open_input_devices(self) -> None:
        """扫描并注册电源键与音量键对应的 /dev/input/event* 设备。"""
        for fd in self.input_fds:
            try:
                self.sel.unregister(fd)
            except KeyError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
        self.input_fds.clear()

        for name_file in sorted(Path("/sys/class/input").glob("event*/device/name")):
            dev_name = read_text(str(name_file))
            if dev_name not in TARGET_INPUT_NAMES:
                continue
            ev_name = name_file.parent.parent.name
            dev_path = f"/dev/input/{ev_name}"
            try:
                fd = os.open(dev_path, os.O_RDONLY | os.O_NONBLOCK)
                flags = fcntl.fcntl(fd, fcntl.F_GETFL)
                fcntl.fcntl(fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
                self.sel.register(fd, selectors.EVENT_READ)
                self.input_fds.append(fd)
            except OSError:
                continue

    # ------------------------ 输入事件处理 ------------------------

    def handle_key(self, code: int, value: int) -> None:
        now = time.monotonic()

        # 息屏状态：仅在按下电源键时唤醒
        if not self.screen.is_on:
            if code == KEY_POWER and value == 1:
                self.ignore_next_pwr_release = True
                self._wake_up()
            return

        # 亮屏状态：处理电源键（短按确定 / 长按 >2s 息屏）
        if code == KEY_POWER:
            self.last_activity_ts = now
            if value == 1:
                self.pwr_press_ts = now
            elif value == 0:
                if self.ignore_next_pwr_release:
                    self.ignore_next_pwr_release = False
                    self.pwr_press_ts = None
                    return
                if self.pwr_press_ts is not None:
                    held = now - self.pwr_press_ts
                    self.pwr_press_ts = None
                    if held < LONG_PRESS_SEC:
                        self.on_confirm()
                        self.render(force_collect=(self.page == "dashboard"))
            return

        # 音量加/减：统一软件连发（修复音量减驱动无内核 autorepeat 的问题）
        if code in (KEY_VOLUMEUP, KEY_VOLUMEDOWN):
            if value == 1:
                self.last_activity_ts = now
                delta = -1 if code == KEY_VOLUMEUP else 1
                self.on_move(delta)
                self.render(force_collect=False)
                self.vol_hold_code = code
                self.vol_next_repeat = now + 0.40
            elif value == 0 and self.vol_hold_code == code:
                self.vol_hold_code = None

    def _current_item_count(self) -> int:
        if self.page == "dashboard":
            return 1
        if self.page == "main_menu":
            return 8
        if self.page == "select_services":
            return 1 + len(self.all_services)
        if self.page == "control_services":
            return 1 + len(self.all_services)
        if self.page == "service_action":
            return 4
        if self.page == "power_menu":
            return 3
        return 1

    def on_move(self, delta: int) -> None:
        cnt = self._current_item_count()
        if cnt <= 0:
            self.cursor = 0
            return
        self.cursor = (self.cursor + delta) % cnt
        self.power_confirm = ""

        # 维护滚动窗口
        if self.page in ("select_services", "control_services"):
            self._sync_term_size()
            if self.cursor < self.scroll:
                self.scroll = self.cursor
            elif self.cursor >= self.scroll + self.list_page_size:
                self.scroll = self.cursor - self.list_page_size + 1

    def on_confirm(self) -> None:
        if self.page == "dashboard":
            self.page = "main_menu"
            self.cursor = 0
            return

        if self.page == "main_menu":
            if self.cursor == 0:
                self.page = "dashboard"
                self.cursor = 0
            elif self.cursor == 1:
                existing = list_all_services()
                existing_set = set(existing)
                missing: list[str] = []
                seen_missing: set[str] = set()
                for svc in self.config["services"]:
                    if svc not in existing_set and svc not in seen_missing:
                        missing.append(svc)
                        seen_missing.add(svc)
                self.missing_services = seen_missing
                self.all_services = missing + existing
                self.page = "select_services"
                self.cursor = 0
                self.scroll = 0
            elif self.cursor == 2:
                self.missing_services = set()
                self.all_services = list_all_services()
                self.page = "control_services"
                self.cursor = 0
                self.scroll = 0
            elif self.cursor == 3:
                cur = self.config["refresh_sec"]
                idx = (REFRESH_LEVELS.index(cur) + 1) % len(REFRESH_LEVELS) if cur in REFRESH_LEVELS else 0
                self.config["refresh_sec"] = REFRESH_LEVELS[idx]
                self._save_config()
                self.set_toast(self.t("msg_saved"))
            elif self.cursor == 4:
                cur_b = self.config["brightness"]
                vals = [v for _, v in BRIGHTNESS_LEVELS]
                idx = (vals.index(cur_b) + 1) % len(vals) if cur_b in vals else 1
                self.config["brightness"] = vals[idx]
                self.screen.set_brightness(self.config["brightness"])
                self._save_config()
                self.set_toast(self.t("msg_saved"))
            elif self.cursor == 5:
                cur_t = self.config["screen_timeout_sec"]
                idx = (
                    (SCREEN_TIMEOUT_LEVELS.index(cur_t) + 1) % len(SCREEN_TIMEOUT_LEVELS)
                    if cur_t in SCREEN_TIMEOUT_LEVELS
                    else 1
                )
                self.config["screen_timeout_sec"] = SCREEN_TIMEOUT_LEVELS[idx]
                self._save_config()
                self.set_toast(self.t("msg_saved"))
            elif self.cursor == 6:
                if self.use_cjk:
                    self.config["lang"] = "en" if self.config["lang"] == "zh" else "zh"
                    self._save_config()
                    self.set_toast(self.t("msg_saved"))
            elif self.cursor == 7:
                self.page = "power_menu"
                self.cursor = 0
                self.power_confirm = ""
            return

        if self.page == "select_services":
            if self.cursor == 0:
                self.page = "main_menu"
                self.cursor = 1
                return
            svc = self.all_services[self.cursor - 1]
            selected = self.config["services"]
            if svc in selected:
                selected.remove(svc)
            else:
                selected.append(svc)
            self._save_config()
            self.set_toast(f"{svc}: {self.t('msg_saved')}")
            return

        if self.page == "control_services":
            if self.cursor == 0:
                self.page = "main_menu"
                self.cursor = 2
                return
            self.active_service = self.all_services[self.cursor - 1]
            self.page = "service_action"
            self.cursor = 0
            return

        if self.page == "service_action":
            if self.cursor == 0:
                self.page = "control_services"
                self.cursor = 0
                return
            act = ("restart", "start", "stop")[self.cursor - 1]
            rc, _ = run_cmd(["systemctl", act, self.active_service], timeout=8.0)
            key = "msg_done" if rc == 0 else "msg_fail"
            self.set_toast(self.t(key, cmd=f"{act} {self.active_service}"))
            return

        if self.page == "power_menu":
            if self.cursor == 0:
                self.page = "main_menu"
                self.cursor = 7
                self.power_confirm = ""
            elif self.cursor == 1:
                if self.power_confirm == "reboot":
                    run_cmd(["systemctl", "reboot"], timeout=3.0)
                else:
                    self.power_confirm = "reboot"
            elif self.cursor == 2:
                if self.power_confirm == "poweroff":
                    run_cmd(["systemctl", "poweroff"], timeout=3.0)
                else:
                    self.power_confirm = "poweroff"

    # ------------------------ 页面渲染 ------------------------

    def _box_top(self, title: str) -> list[str]:
        # 顶部预留 4 行避开刘海屏，每行带 \033[K 清除行尾防止重影
        pad_l = " " * self.left_pad
        lines = ["\033[K"] * 4
        border = "─" * self.box_cols
        lines.append(f"{pad_l}{FG_CYAN}╭{border}╮{RST}\033[K")
        title_pad = pad_right(f" {title}", self.box_cols)
        lines.append(f"{pad_l}{FG_CYAN}│{RST}{BOLD}{FG_WHITE}{title_pad}{RST}{FG_CYAN}│{RST}\033[K")
        lines.append(f"{pad_l}{FG_CYAN}├{border}┤{RST}\033[K")
        return lines

    def _box_line(self, content: str, raw_width: int | None = None) -> str:
        """包装带左右边框的一行文本（raw_width 用于含 ANSI 颜色码的场景）。"""
        pad_l = " " * self.left_pad
        if raw_width is None:
            padded = pad_right(content, self.box_cols)
        else:
            pad = max(0, self.box_cols - raw_width)
            padded = content + (" " * pad)
        return f"{pad_l}{FG_CYAN}│{RST}{padded}{FG_CYAN}│{RST}\033[K"

    def _box_sep(self) -> str:
        pad_l = " " * self.left_pad
        return f"{pad_l}{FG_CYAN}├{'─' * self.box_cols}┤{RST}\033[K"

    def _box_bottom(self, hint: str) -> list[str]:
        pad_l = " " * self.left_pad
        lines = [f"{pad_l}{FG_CYAN}╰{'─' * self.box_cols}╯{RST}\033[K"]
        now = time.monotonic()
        if self.pwr_press_ts is not None:
            held = min(LONG_PRESS_SEC, now - self.pwr_press_ts)
            if held >= 0.25:
                pct = held * 100.0 / LONG_PRESS_SEC
                bar = make_bar(pct, 10)
                lines.append(f"{pad_l}{FG_YELLOW}{self.t('holding_sleep')} {bar} {held:.1f}s{RST}\033[K")
                lines.append("\033[J")
                return lines
        if self.toast and now < self.toast_until:
            lines.append(f"{pad_l}{FG_GREEN}★ {clip_str(self.toast, self.box_cols - 2)}{RST}\033[K")
        else:
            lines.append(f"{pad_l}{FG_GRAY}{clip_str(hint, self.box_cols)}{RST}\033[K")
        lines.append("\033[J")
        return lines

    def _kv_line(self, label: str, val: str, val_color: str = FG_WHITE) -> str:
        lbl_txt = pad_right(f" {label}", 12)
        val_max = self.box_cols - 14
        val_txt = pad_right(val, val_max)
        content = f"{FG_GRAY}{lbl_txt}{RST}: {val_color}{val_txt}{RST}"
        return self._box_line(content, raw_width=self.box_cols)

    def _bar_line(self, label: str, pct: float, detail: str) -> str:
        lbl_txt = pad_right(f" {label}", 12)
        bar = make_bar(pct, 10)
        right = pad_right(f" {pct:5.1f}% {detail}", self.box_cols - 26)
        content = f"{FG_GRAY}{lbl_txt}{RST}: {bar}{right}"
        return self._box_line(content, raw_width=self.box_cols)

    def _format_uptime(self, uptime_sec: int | None) -> str:
        """按当前界面语言格式化系统运行时长。"""
        if uptime_sec is None:
            return self.t("unknown")
        days = uptime_sec // 86400
        hours = (uptime_sec % 86400) // 3600
        minutes = (uptime_sec % 3600) // 60
        if self.config["lang"] == "zh":
            parts: list[str] = []
            if days:
                parts.append(f"{days} 天")
            if hours:
                parts.append(f"{hours} 小时")
            if minutes or not parts:
                if not parts and uptime_sec < 60:
                    return f"{uptime_sec} 秒"
                parts.append(f"{minutes} 分钟")
            return " ".join(parts)

        parts = []
        if days:
            parts.append(f"{days} {'day' if days == 1 else 'days'}")
        if hours:
            parts.append(f"{hours} {'hour' if hours == 1 else 'hours'}")
        if minutes or not parts:
            if not parts and uptime_sec < 60:
                return f"{uptime_sec} {'second' if uptime_sec == 1 else 'seconds'}"
            parts.append(f"{minutes} {'minute' if minutes == 1 else 'minutes'}")
        return ", ".join(parts)

    def _format_battery(self, bat: dict[str, Any] | None) -> str:
        """按当前界面语言格式化电池状态。"""
        if not bat:
            return self.t("unknown")
        status_map = {
            "charging": "bat_charging",
            "discharging": "bat_discharging",
            "not charging": "bat_not_charging",
            "full": "bat_full",
            "paused": "bat_paused",
            "unknown": "bat_unknown",
        }
        raw_status = str(bat.get("status", "Unknown"))
        st_key = status_map.get(raw_status.lower())
        st_label = self.t(st_key) if st_key else raw_status
        cur_ma = bat.get("cur_ma")
        cur_part = f", {cur_ma:+d}mA" if cur_ma is not None else ""
        temp_c = float(bat.get("temp_c", 0.0))
        return f"{bat.get('cap', '?')}% ({st_label}{cur_part}, {temp_c:.1f}°C)"

    def _render_dashboard(self, force_collect: bool) -> list[str]:
        now = time.monotonic()
        if force_collect or self.cached_snap is None or (now - self.last_dash_refresh >= self.config["refresh_sec"]):
            self.cached_snap = self.collector.collect(self.config["services"])
            self.last_dash_refresh = now

        s = self.cached_snap
        lines = self._box_top(self.t("title_dash"))
        lines.append(self._kv_line(self.t("lbl_model"), s["model"]))
        lines.append(self._kv_line(self.t("lbl_os"), s["os"]))
        lines.append(self._kv_line(self.t("lbl_arch"), s["arch"]))
        lines.append(self._kv_line(self.t("lbl_kernel"), s["kernel"]))
        lines.append(self._box_sep())
        lines.append(self._kv_line(self.t("lbl_time"), s["now"]))
        lines.append(self._kv_line(self.t("lbl_boot_at"), s["boot_at"] or self.t("unknown")))
        boot_cost = self.t("unknown") if s["boot_cost"] == "unknown" else s["boot_cost"]
        lines.append(self._kv_line(self.t("lbl_boot_cost"), boot_cost))
        lines.append(self._kv_line(self.t("lbl_uptime"), self._format_uptime(s["uptime_sec"])))
        lines.append(self._box_sep())

        lines.append(self._bar_line(self.t("lbl_cpu"), s["cpu_pct"], f"({s['load']})"))
        temp_color = FG_RED if s["temp_c"] >= 75 else (FG_YELLOW if s["temp_c"] >= 60 else FG_GREEN)
        lines.append(self._kv_line(self.t("lbl_temp"), f"{s['temp_c']:.1f} °C", temp_color))
        lines.append(self._kv_line(self.t("lbl_bat"), self._format_battery(s["battery"])))
        lines.append(self._bar_line(self.t("lbl_mem"), s["mem_pct"], s["mem_str"]))
        if s["swap_str"]:
            lines.append(self._bar_line(self.t("lbl_swap"), s["swap_pct"], s["swap_str"]))
        else:
            lines.append(self._kv_line(self.t("lbl_swap"), self.t("none"), FG_GRAY))
        lines.append(self._bar_line(self.t("lbl_disk"), s["disk_pct"], s["disk_str"]))
        lines.append(self._box_sep())

        ip_txt = s["ip"] or self.t("disconnected")
        ip_col = FG_GREEN if s["ip"] else FG_RED
        lines.append(self._kv_line(self.t("lbl_wifi"), ip_txt, ip_col))
        if s["public_ip"]:
            pub_txt, pub_col = s["public_ip"], FG_GREEN
        elif not s["ip"]:
            pub_txt, pub_col = self.t("disconnected"), FG_RED
        elif s["public_ip_state"] == "fetching":
            pub_txt, pub_col = self.t("fetching"), FG_GRAY
        else:
            pub_txt, pub_col = self.t("unavailable"), FG_YELLOW
        lines.append(self._kv_line(self.t("lbl_public_ip"), pub_txt, pub_col))
        lines.append(self._kv_line(self.t("lbl_net_rate"), s["net_rate"]))
        lines.append(self._kv_line(self.t("lbl_net_tot"), s["net_tot"]))
        lines.append(self._kv_line(self.t("lbl_conn"), self.t("tcp_login", tcp=s["tcp_cnt"], ssh=s["ssh_cnt"])))
        lines.append(self._box_sep())

        lines.append(self._box_line(f" {BOLD}{FG_CYAN}{self.t('lbl_services')}{RST}", raw_width=1 + disp_width(self.t("lbl_services"))))
        if not s["svc_states"]:
            lines.append(self._box_line(f"   {FG_GRAY}{self.t('no_svc_selected')}{RST}", raw_width=3 + disp_width(self.t("no_svc_selected"))))
        else:
            for svc, st in s["svc_states"]:
                if st == "active":
                    dot, col = "[*]", FG_GREEN
                elif st == "failed":
                    dot, col = "[!]", FG_RED
                else:
                    dot, col = "[-]", FG_YELLOW
                name_w = max(14, self.box_cols - 18)
                name_pad = pad_right(svc, name_w)
                st_pad = pad_right(st, self.box_cols - 7 - name_w)
                row = f"  {col}{dot}{RST} {name_pad} {col}{st_pad}{RST}"
                lines.append(self._box_line(row, raw_width=self.box_cols))

        lines.append(self._box_sep())
        lines.append(self._box_line(f" {BOLD}{FG_CYAN}{self.t('lbl_top_proc')}{RST}", raw_width=1 + disp_width(self.t("lbl_top_proc"))))
        for p_name, p_cpu, p_mem in s["top_procs"]:
            nm_w = max(12, self.box_cols - 26)
            nm = pad_right(p_name, nm_w)
            row = f"   {nm} CPU {p_cpu:>5}% MEM {p_mem:>5}%"
            lines.append(self._box_line(row))

        lines.append(self._box_sep())
        btn = pad_right(f" > {self.t('btn_enter_menu')}", self.box_cols)
        lines.append(self._box_line(f"{BG_BLUE}{BOLD}{FG_WHITE}{btn}{RST}", raw_width=self.box_cols))
        lines.extend(self._box_bottom(self.t("hint_dash")))
        return lines

    def _menu_row(self, text: str, selected: bool, right_badge: str = "") -> str:
        prefix = " > " if selected else "   "
        left_w = self.box_cols - (disp_width(right_badge) + 1 if right_badge else 0)
        left = pad_right(prefix + text, left_w)
        full = f"{left}{right_badge} " if right_badge else left
        if selected:
            return self._box_line(f"{BG_BLUE}{BOLD}{FG_WHITE}{full}{RST}", raw_width=self.box_cols)
        return self._box_line(full)

    def _render_main_menu(self) -> list[str]:
        b_label = next((k for k, v in BRIGHTNESS_LEVELS if v == self.config["brightness"]), "mid")
        items = [
            (self.t("back_dash"), ""),
            (self.t("m_sel_svc"), self.t("selected_cnt", n=len(self.config["services"]))),
            (self.t("m_ctrl_svc"), ">"),
            (self.t("m_refresh"), f"{self.config['refresh_sec']}s"),
            (self.t("m_bright"), f"{self.t('bright_' + b_label)} ({self.config['brightness']})"),
            (self.t("m_auto_sleep"), self._format_screen_timeout(self.config["screen_timeout_sec"])),
            (self.t("m_lang"), self.t("lang_name")),
            (self.t("m_power"), ">"),
        ]
        lines = self._box_top(self.t("title_main"))
        for idx, (label, badge) in enumerate(items):
            if idx == 1:
                lines.append(self._box_sep())
            lines.append(self._menu_row(label, idx == self.cursor, badge))
        lines.extend(self._box_bottom(self.t("hint_menu")))
        return lines

    def _render_service_list(self, is_select_mode: bool) -> list[str]:
        title = self.t("title_svc_sel") if is_select_mode else self.t("title_svc_ctrl")
        lines = self._box_top(title)

        total = 1 + len(self.all_services)
        end = min(total, self.scroll + self.list_page_size)
        for idx in range(self.scroll, end):
            selected = idx == self.cursor
            if idx == 0:
                lines.append(self._menu_row(self.t("back_main"), selected))
                continue
            svc = self.all_services[idx - 1]
            if is_select_mode:
                checked = "[x]" if svc in self.config["services"] else "[ ]"
                badge = self.t("svc_missing") if svc in self.missing_services else ""
                lines.append(self._menu_row(f"{checked} {svc}", selected, badge))
            else:
                lines.append(self._menu_row(svc, selected, ">"))

        lines.append(self._box_sep())
        page_info = f" {self.cursor + 1} / {total}"
        lines.append(self._box_line(f"{FG_GRAY}{pad_right(page_info, self.box_cols)}{RST}", raw_width=self.box_cols))
        hint = self.t("hint_svc_sel") if is_select_mode else self.t("hint_menu")
        lines.extend(self._box_bottom(hint))
        return lines

    def _render_service_action(self) -> list[str]:
        _, st = run_cmd(["systemctl", "is-active", self.active_service], timeout=1.0)
        lines = self._box_top(f"{self.t('title_svc_act')}: {self.active_service}")
        lines.append(self._kv_line(self.t("lbl_status"), st or self.t("unknown")))
        lines.append(self._box_sep())
        items = [
            self.t("back_list"),
            self.t("act_restart"),
            self.t("act_start"),
            self.t("act_stop"),
        ]
        for idx, text in enumerate(items):
            lines.append(self._menu_row(text, idx == self.cursor))
        lines.extend(self._box_bottom(self.t("hint_menu")))
        return lines

    def _render_power_menu(self) -> list[str]:
        lines = self._box_top(self.t("title_power"))
        items = [
            self.t("back_main"),
            self.t("pwr_reboot"),
            self.t("pwr_poweroff"),
        ]
        for idx, text in enumerate(items):
            lines.append(self._menu_row(text, idx == self.cursor))
        if self.power_confirm == "reboot":
            lines.append(self._box_sep())
            lines.append(self._box_line(f"{FG_RED}{BOLD}{pad_right(' ' + self.t('pwr_confirm_reboot'), self.box_cols)}{RST}", raw_width=self.box_cols))
        elif self.power_confirm == "poweroff":
            lines.append(self._box_sep())
            lines.append(self._box_line(f"{FG_RED}{BOLD}{pad_right(' ' + self.t('pwr_confirm_off'), self.box_cols)}{RST}", raw_width=self.box_cols))
        lines.extend(self._box_bottom(self.t("hint_menu")))
        return lines

    def render(self, force_collect: bool = False) -> None:
        if not self.screen.is_on:
            return
        self._sync_term_size()
        if self.page == "dashboard":
            lines = self._render_dashboard(force_collect)
        elif self.page == "main_menu":
            lines = self._render_main_menu()
        elif self.page == "select_services":
            lines = self._render_service_list(is_select_mode=True)
        elif self.page == "control_services":
            lines = self._render_service_list(is_select_mode=False)
        elif self.page == "service_action":
            lines = self._render_service_action()
        elif self.page == "power_menu":
            lines = self._render_power_menu()
        else:
            lines = self._render_dashboard(force_collect)

        self.screen.write("\033[H\033[?25l\033[?1c" + "\n".join(lines))

    # ------------------------ 主事件循环 ------------------------

    def run(self) -> None:
        def _stop(_sig: int, _frame: Any) -> None:
            self.running = False

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)

        # 启动后默认亮屏显示监控面板，无操作超时后按配置自动息屏
        self.open_input_devices()
        self._wake_up()

        while self.running:
            if not self.input_fds:
                time.sleep(1.0)
                self.open_input_devices()
                continue

            now = time.monotonic()
            # 检测长按电源键 >= 2s 立即息屏
            if self.screen.is_on and self.pwr_press_ts is not None:
                if now - self.pwr_press_ts >= LONG_PRESS_SEC:
                    self.ignore_next_pwr_release = True
                    self._sleep_now()
                    continue

            # 计算下次 select 超时时间：息屏时完全阻塞(None)，亮屏按刷新周期/长按反馈/音量连发/自动息屏动态调整
            timeout: float | None = None
            idle_limit = self.config["screen_timeout_sec"]
            if self.screen.is_on:
                if self.pwr_press_ts is not None:
                    timeout = 0.2
                elif self.vol_hold_code is not None:
                    timeout = max(0.02, self.vol_next_repeat - now)
                elif self.page == "dashboard":
                    next_due = self.last_dash_refresh + self.config["refresh_sec"]
                    timeout = max(0.05, next_due - now)
                else:
                    timeout = 1.0
                if idle_limit > 0:
                    idle_rem = max(0.0, idle_limit - (now - self.last_activity_ts))
                    timeout = min(timeout, idle_rem)

            events = self.sel.select(timeout=timeout)
            for key, _ in events:
                fd = key.fd
                while True:
                    try:
                        chunk = os.read(fd, INPUT_EVENT_SIZE * 16)
                    except BlockingIOError:
                        break
                    except OSError:
                        self.open_input_devices()
                        break
                    if not chunk:
                        break
                    offset = 0
                    while offset + INPUT_EVENT_SIZE <= len(chunk):
                        _, _, ev_type, ev_code, ev_val = struct.unpack_from(
                            INPUT_EVENT_FMT, chunk, offset
                        )
                        offset += INPUT_EVENT_SIZE
                        if ev_type == EV_KEY:
                            self.handle_key(ev_code, ev_val)

            if not self.screen.is_on:
                self.vol_hold_code = None
                continue

            now = time.monotonic()
            if self.vol_hold_code is not None and now >= self.vol_next_repeat:
                self.last_activity_ts = now
                delta = -1 if self.vol_hold_code == KEY_VOLUMEUP else 1
                self.on_move(delta)
                self.render(force_collect=False)
                self.vol_next_repeat = now + 0.10

            if self.pwr_press_ts is not None:
                if now - self.pwr_press_ts >= LONG_PRESS_SEC:
                    self.ignore_next_pwr_release = True
                    self._sleep_now()
                else:
                    self.render(force_collect=False)
            elif idle_limit > 0 and (now - self.last_activity_ts >= idle_limit):
                self._sleep_now()
                continue
            elif self.page == "dashboard" and (now - self.last_dash_refresh >= self.config["refresh_sec"]):
                self.render(force_collect=True)

        self.sel.close()
        self.screen.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Ursa 屏幕监控与菜单系统")
    parser.add_argument("--tty", default="", help="直接输出到指定 tty 设备（如 /dev/tty1）")
    parser.add_argument("--no-cjk", action="store_true", help="禁用中文渲染（无 fbterm 时降级为英文）")
    args = parser.parse_args()

    # 若以 tty 模式运行，关闭输入回显
    if args.tty:
        try:
            fd = os.open(args.tty, os.O_RDONLY)
            attrs = termios.tcgetattr(fd)
            attrs[3] &= ~(termios.ECHO | termios.ICANON)
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
            os.close(fd)
        except OSError:
            pass

    app = UrsaApp(use_cjk=not args.no_cjk, tty_path=args.tty)
    app.run()


if __name__ == "__main__":
    main()

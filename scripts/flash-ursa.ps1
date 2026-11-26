# 刷入小米 8 透明探索版 (ursa) Mobian Linux 镜像（boot + userdata）
# 使用前请确保手机已进入 fastboot 模式（音量下 + 电源键）
param(
    [switch]$BootOnly
)

$ErrorActionPreference = "Stop"
$env:PATH = "E:\Program_Files\ABD\platform-tools;" + $env:PATH

$RepoDir = Split-Path -Parent $PSScriptRoot
$BootImg = Join-Path $RepoDir "out\ursa-boot.img"
$RootfsImg = Join-Path $RepoDir "out\ursa-rootfs.img"

if (-not (Test-Path $BootImg)) { throw "未找到 $BootImg" }
if (-not $BootOnly -and -not (Test-Path $RootfsImg)) { throw "未找到 $RootfsImg" }

Write-Host "==> 检查 fastboot 设备..." -ForegroundColor Cyan
$dev = fastboot devices
if (-not $dev) { throw "未检测到 fastboot 设备，请长按 音量下 + 电源键 进入 fastboot 模式" }
Write-Host $dev

if ($BootOnly) {
    Write-Host "==> 仅使用 fastboot boot 无损试启动 $BootImg" -ForegroundColor Cyan
    fastboot boot $BootImg
    exit 0
}

Write-Host "==> 刷入 userdata (Mobian rootfs)..." -ForegroundColor Cyan
fastboot flash userdata $RootfsImg

Write-Host "==> 刷入 boot (Linux 6.12.91 + ursa DTB + initramfs)..." -ForegroundColor Cyan
fastboot flash boot $BootImg

Write-Host "==> 重启设备..." -ForegroundColor Cyan
fastboot reboot

Write-Host ""
Write-Host "刷入完成！设备重启后：" -ForegroundColor Green
Write-Host "  1. 会自动连接 Wi-Fi (主机名: ursa)"
Write-Host "  2. 也可通过 USB 连接设备后 SSH 登录: ssh mobian@<IP> (默认密码: 1234)"

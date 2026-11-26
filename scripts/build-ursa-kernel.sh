#!/usr/bin/env bash
# 基于 Mobian mobian-sdm845-6.12 + debian/patches + taygoth 补丁交叉编译 ursa 内核与模块
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
WS="/root/ursa-kbuild"
KSRC="$WS/qcom-linux"
KOUT="$WS/kout"
MOD_DIR="$REPO_DIR/build/modules"

mkdir -p "$WS" "$KOUT" "$MOD_DIR" "$REPO_DIR/build"

echo "==> 1/5 检查交叉编译工具链..."
if ! command -v aarch64-linux-gnu-gcc >/dev/null 2>&1 || ! command -v bc >/dev/null 2>&1; then
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
        gcc-aarch64-linux-gnu make bc bison flex libssl-dev libelf-dev dwarves cpio kmod
fi

echo "==> 2/5 准备源码与补丁..."
if [ ! -d "$KSRC/.git" ]; then
    git clone --depth=1 -b mobian-sdm845-6.12 \
        https://salsa.debian.org/Mobian-team/devices/kernels/qcom-linux.git "$KSRC"
fi

cd "$KSRC"
git am --abort 2>/dev/null || true

if [ ! -f "$KSRC/.ursa_patched" ]; then
    git reset --hard origin/mobian-sdm845-6.12
    git clean -fd
    git config user.email "builder@ursa.local"
    git config user.name "Ursa Builder"

    echo "==> 应用 Mobian debian/patches/series..."
    while IFS= read -r p; do
        [ -z "$p" ] && continue
        case "$p" in \#*) continue ;; esac
        git apply "debian/patches/$p" || { echo "Mobian 补丁失败: $p"; exit 1; }
    done < debian/patches/series
    git add -A && git commit -q -m "Apply Mobian debian/patches"

    echo "==> 应用 tcpm-pmi8998 补丁 (0001-0003)..."
    git am "$REPO_DIR/kernel/patches/tcpm-pmi8998"/000[1-3]-*.patch || { git am --abort; exit 1; }

    echo "==> 应用 dipper-port 补丁 (0001-0009)..."
    git am "$REPO_DIR/kernel/patches/dipper-port"/000[1-9]-*.patch || { git am --abort; exit 1; }
    touch "$KSRC/.ursa_patched"
fi

echo "==> 3/5 配置内核 (使用 taygoth 验证的 sdm845_defconfig + USB 串口控制台)..."
export ARCH=arm64
export CROSS_COMPILE=aarch64-linux-gnu-

make O="$KOUT" sdm845_defconfig
scripts/config --file "$KOUT/.config" --set-str LOCALVERSION "-sdm845"
scripts/config --file "$KOUT/.config" --disable SYSTEM_TRUSTED_KEYS
scripts/config --file "$KOUT/.config" --set-str SYSTEM_TRUSTED_KEYS ""
scripts/config --file "$KOUT/.config" --set-str SYSTEM_REVOCATION_KEYS ""
# 启用 USB 虚拟串口 (ttyGS0) 供 Windows COM 口直连调试，关闭内置 g_ether 避免抢占 UDC
scripts/config --file "$KOUT/.config" --disable CONFIG_USB_ETH || true
scripts/config --file "$KOUT/.config" --enable CONFIG_USB_G_SERIAL || true
scripts/config --file "$KOUT/.config" --enable CONFIG_USB_U_SERIAL || true
scripts/config --file "$KOUT/.config" --enable CONFIG_USB_F_ACM || true
scripts/config --file "$KOUT/.config" --module CONFIG_DRM_PANEL_SAMSUNG_EA8074 || true
scripts/config --file "$KOUT/.config" --module CONFIG_SND_SOC_TAS2557 || true
scripts/config --file "$KOUT/.config" --module CONFIG_TOUCHSCREEN_STM_FTS_DOWNSTREAM || true
scripts/config --file "$KOUT/.config" --module CONFIG_TYPEC_QCOM_PMIC || true
make O="$KOUT" olddefconfig

# 顺便编译 reboot-fastboot 工具，支持 Linux 内一键重启进入 fastboot
if [ -f /tmp/mechres-dipper/tools/reboot_to.c ]; then
    aarch64-linux-gnu-gcc -O2 -static -o "$REPO_DIR/build/reboot-fastboot" /tmp/mechres-dipper/tools/reboot_to.c || true
fi

echo "==> 4/5 并行编译 Image.gz, dtb 与 modules (-j$(nproc))..."
make -j"$(nproc)" O="$KOUT" Image.gz qcom/sdm845-xiaomi-dipper.dtb modules

echo "==> 5/5 导出产物到 $REPO_DIR/build/ ..."
rm -rf "$MOD_DIR"
mkdir -p "$MOD_DIR"
make O="$KOUT" INSTALL_MOD_PATH="$MOD_DIR" modules_install
cp "$KOUT/arch/arm64/boot/Image.gz" "$REPO_DIR/build/Image.gz"
cp "$KOUT/arch/arm64/boot/dts/qcom/sdm845-xiaomi-dipper.dtb" "$REPO_DIR/build/sdm845-xiaomi-dipper.dtb"

echo "内核与模块编译完成!"
ls -lh "$REPO_DIR/build/Image.gz" "$REPO_DIR/build/sdm845-xiaomi-dipper.dtb"
ls -lh "$MOD_DIR/lib/modules/"

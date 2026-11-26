#!/usr/bin/env bash
# 从本地小米 8 透明探索版（ursa）官方线刷包镜像中提取全套 Linux 固件
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ASSETS="$REPO_DIR/local-assets"

IMG_DIR="$(find "$ASSETS" -maxdepth 3 -type d -name images | head -1)"
[ -n "$IMG_DIR" ] || { echo "错误: 未找到官方线刷包 images 目录"; exit 1; }

OUT_FW="$ASSETS/ursa-firmware"
WORK="/tmp/ursa-fw-extract"
rm -rf "$WORK" "$OUT_FW"
mkdir -p "$WORK"/{modem,bt,vendor_raw,vendor_mnt,modem_files} \
         "$OUT_FW/qcom/sdm845/dipper" \
         "$OUT_FW/qca/dipper" \
         "$OUT_FW/ath10k/WCN3990/hw1.0"

echo "==> 1/4 挂载 modem.img 与 bluetooth.img"
mount -o loop,ro "$IMG_DIR/modem.img" "$WORK/modem"
mount -o loop,ro "$IMG_DIR/bluetooth.img" "$WORK/bt"

cleanup() {
    umount "$WORK/modem" 2>/dev/null || true
    umount "$WORK/bt" 2>/dev/null || true
    umount "$WORK/vendor_mnt" 2>/dev/null || true
}
trap cleanup EXIT

echo "==> 2/4 转换 vendor.img 并用 debugfs 提取固件"
if ! command -v simg2img >/dev/null 2>&1; then
    apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq android-sdk-libsparse-utils >/dev/null 2>&1 || true
fi
simg2img "$IMG_DIR/vendor.img" "$WORK/vendor.raw"
mkdir -p "$WORK/vendor_fw"
for f in $(debugfs -R "ls -p /firmware" "$WORK/vendor.raw" 2>/dev/null | awk -F/ 'NF>=6 {print $6}' | grep -E '^(a630_zap|ipa_fws|tas2557)'); do
    debugfs -R "dump /firmware/$f $WORK/vendor_fw/$f" "$WORK/vendor.raw" >/dev/null 2>&1
done

echo "==> 3/4 提取并合并固件到 local-assets/ursa-firmware"
# 合并分段 PIL 固件为单个 .mbn（供内核直接加载）
for name in adsp cdsp modem slpi venus; do
    if [ -f "$WORK/modem/image/${name}.mdt" ]; then
        python3 "$SCRIPT_DIR/pil-squash.py" \
            "$WORK/modem/image/${name}.mdt" \
            "$OUT_FW/qcom/sdm845/dipper/${name}.mbn"
    fi
done

for name in a630_zap ipa_fws; do
    if [ -f "$WORK/vendor_fw/${name}.mdt" ]; then
        python3 "$SCRIPT_DIR/pil-squash.py" \
            "$WORK/vendor_fw/${name}.mdt" \
            "$OUT_FW/qcom/sdm845/dipper/${name}.mbn"
    fi
done

# 直接复制的固件
cp "$WORK/modem/image/mba.mbn" "$OUT_FW/qcom/sdm845/dipper/"
cp "$WORK/modem/image/wlanmdsp.mbn" "$OUT_FW/qcom/sdm845/dipper/"
cp "$WORK/modem/image/wlanmdsp.mbn" "$OUT_FW/ath10k/WCN3990/hw1.0/"
cp "$WORK/modem/image/"*.jsn "$OUT_FW/qcom/sdm845/dipper/" 2>/dev/null || true

# 蓝牙固件
cp "$WORK/bt/image/crbtfw21.tlv" "$OUT_FW/qca/" 2>/dev/null || true
cp "$WORK/bt/image/crnv21.bin" "$OUT_FW/qca/dipper/" 2>/dev/null || true

# 音频功放固件
if [ -f "$WORK/vendor_fw/tas2557_uCDSP_aac.bin" ]; then
    cp "$WORK/vendor_fw/tas2557_uCDSP_aac.bin" "$OUT_FW/tas2557_uCDSP.bin"
fi

echo "==> 4/4 检查提取出来的 Wi-Fi 校准文件（bdwlan*）"
ls -la "$WORK/modem/image/" | grep -i bdwlan || true
cp "$WORK/modem/image/"bdwlan* "$WORK/modem_files/" 2>/dev/null || true
ls -lh "$OUT_FW/qcom/sdm845/dipper/"
echo "提取完成: $OUT_FW"

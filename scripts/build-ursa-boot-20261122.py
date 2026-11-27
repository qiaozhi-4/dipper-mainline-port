#!/usr/bin/env python3
"""使用 Mobian 20261122 同版内核与 ramdisk + taygoth 修正后的 ursa DTB 生成 boot.img。

彻底解决 6.12-sdm845 内核与 rootfs 模块 (ath10k_snoc / ipa / ftm5) ABI 不匹配问题。
"""
import hashlib
import os
import re
import struct
import subprocess
import sys
import tempfile


def align(n: int, page_size: int) -> int:
    return ((n + page_size - 1) // page_size) * page_size


def extract_parts(img_path: str):
    data = open(img_path, "rb").read()
    assert data[:8] == b"ANDROID!", f"无效的 boot.img: {img_path}"
    ks, _, rs, _, ss, _, _, ps, hv, _ = struct.unpack_from("<10I", data, 8)
    k_off = ps
    r_off = k_off + align(ks, ps)
    k_blob = data[k_off : k_off + ks]
    r_blob = data[r_off : r_off + rs]
    fdt_idx = k_blob.rfind(b"\xd0\x0d\xfe\xed")
    assert fdt_idx >= 0, f"未在 {img_path} 中找到 FDT"
    _, dtb_sz = struct.unpack_from(">II", k_blob, fdt_idx)
    return data[:ps], k_blob[:fdt_idx], k_blob[fdt_idx : fdt_idx + dtb_sz], r_blob


def patch_ursa_dts(dts: str) -> str:
    # 1) 修正电池容量为 3000 mAh
    dts, n_bat = re.subn(
        r"charge-full-design-microamp-hours\s*=\s*<0x33e140>;",
        "charge-full-design-microamp-hours = <0x2dc6c0>;",
        dts,
    )
    # 2) 修正设备型号
    dts = dts.replace('model = "Xiaomi Mi 8";', 'model = "Xiaomi Mi 8 Explorer Edition";', 1)
    # 3) 移除写死的 MAC 地址
    dts, n_mac = re.subn(r"\s*local-mac-address\s*=\s*\[[^\]]+\];", "", dts)

    # 4) 禁用 display-subsystem@ae00000 以便 simple-framebuffer 稳定接管显示
    # 找到 display-subsystem@ae00000 块内的最后一个 status = "okay"; 改为 disabled
    m = re.search(r"display-subsystem@ae00000\s*\{", dts)
    n_mdss = 0
    if m:
        # 替换该块开头附近或末尾的 status = "okay" 为 disabled
        # 通过括号计数精准定位节点范围
        depth = 0
        pos = m.end() - 1
        end_pos = -1
        for i in range(pos, len(dts)):
            if dts[i] == "{":
                depth += 1
            elif dts[i] == "}":
                depth -= 1
                if depth == 0:
                    end_pos = i
                    break
        if end_pos > 0:
            block = dts[m.start() : end_pos + 1]
            # 只替换最后出现的顶层 status = "okay";（即 mdss 自身的 status）
            idx = block.rfind('status = "okay";')
            if idx >= 0:
                block = block[:idx] + 'status = "disabled";' + block[idx + len('status = "okay";'):]
                dts = dts[: m.start()] + block + dts[end_pos + 1 :]
                n_mdss = 1

    # 5) 仅在 ufshc@1d84000 块内移除 UFS 低频 OPP (opp-50000000)，锁定 200MHz 避免动态变频触发 pa_err/dl_err
    n_ufs = 0
    m_ufs = re.search(r"ufshc@1d84000\s*\{", dts)
    if m_ufs:
        depth = 0
        end_pos = -1
        for i in range(m_ufs.end() - 1, len(dts)):
            if dts[i] == "{":
                depth += 1
            elif dts[i] == "}":
                depth -= 1
                if depth == 0:
                    end_pos = i
                    break
        if end_pos > 0:
            ublock = dts[m_ufs.start() : end_pos + 1]
            ublock, n_ufs = re.subn(r"\s*opp-50000000\s*\{[^}]*\};", "", ublock, count=1)
            dts = dts[: m_ufs.start()] + ublock + dts[end_pos + 1 :]

    print(f"DTS 补丁: 电池={n_bat}, 移除MAC={n_mac}, 禁用mdss(用simplefb)={n_mdss}, 移除UFS低频OPP={n_ufs}")
    return dts


def main():
    dipper_boot = "/mnt/e/Offload/dipper-mainline-port/local-assets/dipper-boot-6.12.91-1.img"
    mobian_boot = "/tmp/mobian-build/mobian-sdm845-phosh-20261122.boot-polaris.img"
    out_img = "/mnt/e/Offload/dipper-mainline-port/out/ursa-boot.img"

    dipper_hdr, _, dipper_dtb, _ = extract_parts(dipper_boot)
    _, mobian_kernel, _, mobian_ramdisk = extract_parts(mobian_boot)

    with tempfile.TemporaryDirectory() as tmp:
        dtb_in = os.path.join(tmp, "in.dtb")
        dts_path = os.path.join(tmp, "ursa.dts")
        dtb_out = os.path.join(tmp, "out.dtb")
        open(dtb_in, "wb").write(dipper_dtb)

        subprocess.run(["dtc", "-q", "-I", "dtb", "-O", "dts", "-o", dts_path, dtb_in], check=True)
        dts = open(dts_path, "r", encoding="utf-8").read()
        dts = patch_ursa_dts(dts)
        open(dts_path, "w", encoding="utf-8").write(dts)
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb_out, dts_path], check=True)
        new_dtb = open(dtb_out, "rb").read()

    new_kernel = mobian_kernel + new_dtb
    ks = len(new_kernel)
    rs = len(mobian_ramdisk)
    ps = 4096

    sha = hashlib.sha1()
    for part, sz in [(new_kernel, ks), (mobian_ramdisk, rs), (b"", 0)]:
        sha.update(part)
        sha.update(struct.pack("<I", sz))
    id_bytes = sha.digest().ljust(32, b"\x00")

    header = bytearray(dipper_hdr)
    struct.pack_into("<I", header, 8, ks)
    struct.pack_into("<I", header, 16, rs)
    # 更新 cmdline：禁用 plymouth 抢占屏幕，确保 tty1 日志直接可见
    new_cmd = (
        b"loglevel=4 mobile.root=/dev/sda21 mobile.qcomsoc=qcom/sdm845 "
        b"mobile.vendor=xiaomi mobile.model=dipper mobile.ro rootwait "
        b"init=/sbin/init ro rootfstype=ext4 androidboot.usbcontroller=a600000.dwc3 "
        b"plymouth.enable=0"
    )
    header[64:576] = new_cmd.ljust(512, b"\x00")[:512]
    header[576:608] = id_bytes

    def pad(b: bytes) -> bytes:
        rem = len(b) % ps
        return b if rem == 0 else b + b"\x00" * (ps - rem)

    os.makedirs(os.path.dirname(out_img), exist_ok=True)
    with open(out_img, "wb") as f:
        f.write(header)
        f.write(pad(new_kernel))
        f.write(pad(mobian_ramdisk))

    print(f"已生成 20261122 匹配版 ursa-boot.img: {out_img} ({os.path.getsize(out_img)} bytes)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""基于 taygoth 预编译 dipper boot.img 定制小米 8 透明探索版（ursa）boot.img。

主要改动：
1. 将电池设计容量由 3400 mAh (0x33e140) 修正为 ursa 的 3000 mAh (0x2dc6c0)。
2. 将设备树 model 标记为 Xiaomi Mi 8 Explorer Edition。
3. 移除写死的 local-mac-address，避免多设备局域网 MAC 冲突。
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


def customize_boot(in_img: str, out_img: str) -> None:
    data = open(in_img, "rb").read()
    if data[:8] != b"ANDROID!":
        raise RuntimeError(f"不支持的 boot.img 格式: {in_img}")

    (
        kernel_size, kernel_addr,
        ramdisk_size, ramdisk_addr,
        second_size, second_addr,
        tags_addr, page_size,
        header_ver, os_ver,
    ) = struct.unpack_from("<10I", data, 8)

    k_off = page_size
    r_off = k_off + align(kernel_size, page_size)
    s_off = r_off + align(ramdisk_size, page_size)

    kernel_blob = data[k_off : k_off + kernel_size]
    ramdisk_blob = data[r_off : r_off + ramdisk_size]
    second_blob = data[s_off : s_off + second_size]

    fdt_idx = kernel_blob.rfind(b"\xd0\x0d\xfe\xed")
    if fdt_idx < 0:
        raise RuntimeError("未在内核末尾找到附加 DTB")

    _, dtb_size = struct.unpack_from(">II", kernel_blob, fdt_idx)
    kernel_only = kernel_blob[:fdt_idx]
    orig_dtb = kernel_blob[fdt_idx : fdt_idx + dtb_size]

    with tempfile.TemporaryDirectory() as tmp:
        dtb_in = os.path.join(tmp, "in.dtb")
        dts_path = os.path.join(tmp, "edit.dts")
        dtb_out = os.path.join(tmp, "out.dtb")
        open(dtb_in, "wb").write(orig_dtb)

        subprocess.run(
            ["dtc", "-q", "-I", "dtb", "-O", "dts", "-o", dts_path, dtb_in],
            check=True,
        )
        dts = open(dts_path, "r", encoding="utf-8").read()

        # 1) 修正电池设计容量为 3000 mAh (0x2dc6c0)
        dts, n_bat = re.subn(
            r"charge-full-design-microamp-hours\s*=\s*<0x33e140>;",
            "charge-full-design-microamp-hours = <0x2dc6c0>;",
            dts,
        )
        # 2) 修正设备型号名称
        dts = dts.replace('model = "Xiaomi Mi 8";', 'model = "Xiaomi Mi 8 Explorer Edition";', 1)
        # 3) 移除写死的 MAC 地址
        dts, n_mac = re.subn(r"\s*local-mac-address\s*=\s*\[[^\]]+\];", "", dts)

        print(f"DTS 修改完成: 电池替换={n_bat} 处, 移除写死 MAC={n_mac} 处")
        open(dts_path, "w", encoding="utf-8").write(dts)

        subprocess.run(
            ["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb_out, dts_path],
            check=True,
        )
        new_dtb = open(dtb_out, "rb").read()

    new_kernel = kernel_only + new_dtb
    new_kernel_size = len(new_kernel)

    # 重新计算 Android bootimg v1 头部与 SHA1 ID
    sha = hashlib.sha1()
    for part, sz in [
        (new_kernel, new_kernel_size),
        (ramdisk_blob, ramdisk_size),
        (second_blob, second_size),
    ]:
        sha.update(part)
        sha.update(struct.pack("<I", sz))
    id_bytes = sha.digest().ljust(32, b"\x00")

    header = bytearray(data[:page_size])
    struct.pack_into("<I", header, 8, new_kernel_size)
    header[576:608] = id_bytes

    def pad(b: bytes) -> bytes:
        rem = len(b) % page_size
        return b if rem == 0 else b + b"\x00" * (page_size - rem)

    os.makedirs(os.path.dirname(os.path.abspath(out_img)), exist_ok=True)
    with open(out_img, "wb") as f:
        f.write(header)
        f.write(pad(new_kernel))
        f.write(pad(ramdisk_blob))
        if second_size > 0:
            f.write(pad(second_blob))

    print(f"已生成 ursa boot.img: {out_img} ({os.path.getsize(out_img)} bytes)")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(f"用法: {sys.argv[0]} <输入dipper-boot.img> <输出ursa-boot.img>", file=sys.stderr)
        sys.exit(1)
    customize_boot(sys.argv[1], sys.argv[2])

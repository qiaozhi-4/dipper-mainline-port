#!/usr/bin/env python3
"""检查 Android boot.img 头部结构并提取末尾附加的 DTB。"""
import struct
import sys


def inspect(path: str, out_dtb: str | None = None) -> None:
    data = open(path, "rb").read()
    magic = data[:8]
    if magic != b"ANDROID!":
        print(f"未知头部魔数: {magic!r}")
        return

    (
        kernel_size, kernel_addr,
        ramdisk_size, ramdisk_addr,
        second_size, second_addr,
        tags_addr, page_size,
        header_ver, os_ver,
    ) = struct.unpack_from("<10I", data, 8)
    name = data[48:64].split(b"\x00", 1)[0].decode(errors="ignore")
    cmdline = data[64:576].split(b"\x00", 1)[0].decode(errors="ignore")

    print(f"文件大小: {len(data)} bytes")
    print(f"header_version={header_ver}, page_size={page_size}")
    print(f"kernel_size={kernel_size} @ {hex(kernel_addr)}")
    print(f"ramdisk_size={ramdisk_size} @ {hex(ramdisk_addr)}")
    print(f"second_size={second_size}, tags_addr={hex(tags_addr)}")
    print(f"cmdline={cmdline!r}")

    def align(sz: int) -> int:
        return ((sz + page_size - 1) // page_size) * page_size

    k_off = page_size
    r_off = k_off + align(kernel_size)
    # 检查 kernel 末尾是否附加了 DTB（Image.gz-dtb 格式）
    k_data = data[k_off : k_off + kernel_size]
    fdt_idx = k_data.rfind(b"\xd0\x0d\xfe\xed")
    print(f"kernel 内末尾 FDT 偏移: {fdt_idx} (总 kernel_size={kernel_size})")
    if fdt_idx >= 0 and out_dtb:
        _, dtb_sz = struct.unpack_from(">II", k_data, fdt_idx)
        open(out_dtb, "wb").write(k_data[fdt_idx : fdt_idx + dtb_sz])
        print(f"已提取 DTB ({dtb_sz} bytes) -> {out_dtb}")


if __name__ == "__main__":
    inspect(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)

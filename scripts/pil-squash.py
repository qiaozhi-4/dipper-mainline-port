#!/usr/bin/env python3
"""将 Qualcomm 分段 PIL 固件（.mdt + .bNN）合并为单个 .mbn 文件。"""
import glob
import os
import struct
import sys


def squash_pil(mdt_path: str, out_path: str) -> None:
    """读取 .mdt 中的 ELF Program Header，按偏移拼接各 .bNN 分段。"""
    base = os.path.splitext(mdt_path)[0]
    with open(mdt_path, "rb") as f:
        mdt = f.read()

    # 解析 ELF 头（32 位或 64 位小端）
    if mdt[:4] != b"\x7fELF":
        raise ValueError(f"不是有效的 ELF 文件: {mdt_path}")

    ei_class = mdt[4]
    if ei_class == 1:  # ELF32
        e_phoff, = struct.unpack_from("<I", mdt, 28)
        e_phentsize, e_phnum = struct.unpack_from("<HH", mdt, 42)
    elif ei_class == 2:  # ELF64
        e_phoff, = struct.unpack_from("<Q", mdt, 32)
        e_phentsize, e_phnum = struct.unpack_from("<HH", mdt, 54)
    else:
        raise ValueError(f"未知 ELF 位宽: {ei_class}")

    segments = []
    max_end = len(mdt)
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        if ei_class == 1:
            p_type, p_offset, _, _, p_filesz, _ = struct.unpack_from("<IIIIII", mdt, off)
        else:
            p_type, _, p_offset, _, _, p_filesz = struct.unpack_from("<IIQQQQ", mdt, off)
        b_path = f"{base}.b{i:02d}"
        if p_filesz > 0 and os.path.exists(b_path):
            segments.append((p_offset, b_path))
            seg_size = os.path.getsize(b_path)
            if p_offset + seg_size > max_end:
                max_end = p_offset + seg_size

    buf = bytearray(max_end)
    buf[: len(mdt)] = mdt
    for p_offset, b_path in segments:
        with open(b_path, "rb") as bf:
            data = bf.read()
        buf[p_offset : p_offset + len(data)] = data

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as out:
        out.write(buf)
    print(f"已合并: {os.path.basename(out_path)} ({len(buf)} 字节, {len(segments)} 个分段)")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(f"用法: {sys.argv[0]} <输入.mdt> <输出.mbn>", file=sys.stderr)
        sys.exit(1)
    squash_pil(sys.argv[1], sys.argv[2])

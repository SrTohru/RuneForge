"""
make_ico.py — Convierte un PNG en un .ico de Windows (multi-tamaño,
entradas BMP 32 bpp con canal alfa) usando SOLO la librería estándar.

Uso:  python make_ico.py [entrada.png] [salida.ico]
"""
from __future__ import annotations

import os
import struct
import sys
import tkinter as tk


def _build_entry(img) -> bytes:
    """Entrada BMP 32bpp (BITMAPINFOHEADER + píxeles BGRA + máscara)."""
    w, h = img.width(), img.height()
    rows = bytearray()
    for y in range(h - 1, -1, -1):          # bottom-up
        for x in range(w):
            px = img.get(x, y)
            r, g, b = px[0], px[1], px[2]
            try:
                a = 0 if img.transparency_get(x, y) else 255
            except Exception:
                a = 255
            rows += bytes((b, g, r, a))
    and_stride = ((w + 31) // 32) * 4        # máscara AND alineada a 32 bits
    and_mask = b"\x00" * (and_stride * h)   # con alfa 32bpp basta en ceros
    dib = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0,
                      len(rows) + len(and_mask), 0, 0, 0, 0)
    return dib + bytes(rows) + and_mask


def png_to_ico(png_path: str, ico_path: str, targets=(128, 64, 48, 32, 16)):
    root = tk.Tk()
    root.withdraw()
    base = tk.PhotoImage(file=png_path)
    bw, bh = base.width(), base.height()
    print(f"origen: {bw}x{bh}")

    sizes, entries = [], []
    for target in targets:
        f = max(1, round(bw / target))
        w, h = bw // f, bh // f
        if w < 8 or (w, h) in sizes:
            continue
        img = base.subsample(f, f)
        sizes.append((img.width(), img.height()))
        entries.append(_build_entry(img))
        print(f"entrada: {img.width()}x{img.height()}")

    out = bytearray()
    out += struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    for (w, h), data in zip(sizes, entries):
        out += struct.pack("<BBBBHHII", w % 256, h % 256, 0, 0, 1, 32,
                           len(data), offset)
        offset += len(data)
    for data in entries:
        out += data

    with open(ico_path, "wb") as f:
        f.write(bytes(out))
    root.destroy()
    print(f"escrito: {ico_path} ({len(out)} bytes, {len(entries)} tamaños)")


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "app_icon.png")
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, "app.ico")
    png_to_ico(src, dst)

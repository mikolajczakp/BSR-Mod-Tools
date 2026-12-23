"""Lossless .fsp <-> .tga texture converter for Big Scale Racing.

Supported .fsp pixel formats (20-byte header + XOR'd TGA-RLE payload):
  fmt = 2  : 16-bit RGB565   (2 BPP)
  fmt = 4  : 16-bit ARGB1555 (2 BPP)
  fmt = 5  : 16-bit ARGB4444 (2 BPP)
  fmt = 7  : 24-bit BGR888   (3 BPP)
  fmt = 11 : 32-bit BGRA8888 (4 BPP)
"""

from pathlib import Path
import struct

from bsr_crypto import xor_transform

FMT_BPP = {2: 2, 4: 2, 5: 2, 7: 3, 11: 4}

# Format 1 has a plain 256-entry BGRA palette *before* the encrypted
# index stream. Only the latter is counted in the header's payload size.
SHADOW_PALETTE = bytes(c for i in range(255,-1,-1) for c in (i,i,i,255))


def encode_shadow(w, h, indices, flags=1):
    if min(w,h)<1 or len(indices)!=w*h:
        raise ValueError('Invalid shadow dimensions')
    payload = xor_transform(_rle_encode(indices,1),0)
    return struct.pack('<5I',w,h,1,flags,len(payload))+SHADOW_PALETTE+payload


def read_indexed(data):
    w,h,fmt,flags,n = struct.unpack('<5I',data[:20])
    if fmt!=1 or min(w,h)<1 or len(data)!=1044+n:
        raise ValueError('Invalid indexed FSP length or missing palette')
    pixels = _rle_decode(xor_transform(data[1044:],0),1,w*h)
    if len(pixels)!=w*h:
        raise ValueError('Incomplete indexed FSP')
    return w,h,data[20:1044],pixels


def _rle_decode(dec: bytes, bpp: int, expected_pixels: int) -> bytes:
    out = bytearray()
    target = expected_pixels * bpp
    i = 0
    n = len(dec)
    while i < n and len(out) < target:
        hdr = dec[i]
        i += 1
        cnt = (hdr & 0x7F) + 1
        if hdr & 0x80:
            px = dec[i:i + bpp]
            i += bpp
            out.extend(px * cnt)
        else:
            ln = cnt * bpp
            out.extend(dec[i:i + ln])
            i += ln
    return bytes(out)


def _rle_encode(pixels: bytes, bpp: int) -> bytes:
    """Encode raw pixel bytes using TGA-style PackBits RLE."""
    out = bytearray()
    n_px = len(pixels) // bpp
    i = 0
    while i < n_px:
        # Check for run of identical pixels
        px0 = pixels[i * bpp:(i + 1) * bpp]
        run = 1
        while (i + run) < n_px and run < 128 and pixels[(i + run) * bpp:(i + run + 1) * bpp] == px0:
            run += 1
        if run >= 2:
            out.append(0x80 | (run - 1))
            out.extend(px0)
            i += run
        else:
            # Literal run until we see a repeat of >= 2 or hit 128
            lit_start = i
            lit = 1
            while (i + lit) < n_px and lit < 128:
                if (i + lit + 1) < n_px:
                    a = pixels[(i + lit) * bpp:(i + lit + 1) * bpp]
                    b = pixels[(i + lit + 1) * bpp:(i + lit + 2) * bpp]
                    if a == b:
                        break
                lit += 1
            out.append(lit - 1)
            out.extend(pixels[lit_start * bpp:(lit_start + lit) * bpp])
            i += lit
    return bytes(out)


def decode_fsp_to_rgba(fsp_path: Path) -> tuple[int, int, int, bytes]:
    """Decode an .fsp file into (width, height, fmt, rgba_bytes_top_down)."""
    raw = fsp_path.read_bytes()
    w, h, fmt, _flg, _psz = struct.unpack_from("<5I", raw, 0)
    if fmt not in FMT_BPP:
        raise ValueError(f"Unsupported .fsp format {fmt} in {fsp_path.name}")
    bpp = FMT_BPP[fmt]
    dec = xor_transform(raw[20:], 0)
    px = _rle_decode(dec, bpp, w * h)

    rgba = bytearray(w * h * 4)
    if fmt == 7:  # 24-bit BGR
        for p in range(w * h):
            b, g, r = px[p * 3], px[p * 3 + 1], px[p * 3 + 2]
            rgba[p * 4:p * 4 + 4] = bytes((r, g, b, 255))
    elif fmt == 11:  # 32-bit BGRA
        for p in range(w * h):
            b, g, r, a = px[p * 4], px[p * 4 + 1], px[p * 4 + 2], px[p * 4 + 3]
            rgba[p * 4:p * 4 + 4] = bytes((r, g, b, a))
    elif fmt == 2:  # 16-bit RGB565
        for p in range(w * h):
            v = struct.unpack_from("<H", px, p * 2)[0]
            r = ((v >> 11) & 0x1F) * 255 // 31
            g = ((v >> 5) & 0x3F) * 255 // 63
            b = (v & 0x1F) * 255 // 31
            rgba[p * 4:p * 4 + 4] = bytes((r, g, b, 255))
    elif fmt == 4:  # 16-bit ARGB1555
        for p in range(w * h):
            v = struct.unpack_from("<H", px, p * 2)[0]
            a = 255 if (v & 0x8000) else 0
            r = ((v >> 10) & 0x1F) * 255 // 31
            g = ((v >> 5) & 0x1F) * 255 // 31
            b = (v & 0x1F) * 255 // 31
            rgba[p * 4:p * 4 + 4] = bytes((r, g, b, a))
    elif fmt == 5:  # 16-bit ARGB4444
        for p in range(w * h):
            v = struct.unpack_from("<H", px, p * 2)[0]
            a = ((v >> 12) & 0xF) * 17
            r = ((v >> 8) & 0xF) * 17
            g = ((v >> 4) & 0xF) * 17
            b = (v & 0xF) * 17
            rgba[p * 4:p * 4 + 4] = bytes((r, g, b, a))
    return w, h, fmt, bytes(rgba)


def fsp_to_tga(fsp_path: Path, out_tga_path: Path) -> tuple[int, int, int]:
    """Export an .fsp texture to a standard uncompressed 32-bit top-down .tga file."""
    w, h, fmt, rgba = decode_fsp_to_rgba(fsp_path)
    has_alpha = fmt in (4, 5, 11)
    bpp_bits = 32 if has_alpha else 24
    # TGA header (18 bytes): uncompressed true-color (type 2), top-left origin (desc bit 5 = 0x20)
    desc = (0x20 | 8) if has_alpha else 0x20
    header = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, w, h, bpp_bits, desc)
    out = bytearray(header)
    if has_alpha:
        for p in range(w * h):
            r, g, b, a = rgba[p * 4], rgba[p * 4 + 1], rgba[p * 4 + 2], rgba[p * 4 + 3]
            out.extend((b, g, r, a))
    else:
        for p in range(w * h):
            r, g, b = rgba[p * 4], rgba[p * 4 + 1], rgba[p * 4 + 2]
            out.extend((b, g, r))
    out_tga_path.write_bytes(out)
    return w, h, fmt


def tga_to_fsp(tga_path: Path, out_fsp_path: Path) -> tuple[int, int, int]:
    """Convert an uncompressed or RLE 24-bit/32-bit .tga into a BSR .fsp texture."""
    raw = tga_path.read_bytes()
    id_len, cmap_type, img_type = raw[0], raw[1], raw[2]
    w, h = struct.unpack_from("<HH", raw, 12)
    bpp_bits, desc = raw[16], raw[17]
    if img_type not in (2, 10) or bpp_bits not in (24, 32):
        raise ValueError("Obsługiwane są tylko pliki .tga 24-bit (BGR) lub 32-bit (BGRA).")
    bpp = bpp_bits // 8
    data_off = 18 + id_len
    px = _rle_decode(raw[data_off:], bpp, w * h) if img_type == 10 else raw[data_off:data_off + w * h * bpp]

    # If bottom-up TGA (bit 5 of desc == 0), flip rows to top-down for BSR .fsp
    if not (desc & 0x20):
        row_bytes = w * bpp
        flipped = bytearray()
        for y in range(h - 1, -1, -1):
            flipped.extend(px[y * row_bytes:(y + 1) * row_bytes])
        px = bytes(flipped)

    fmt = 11 if bpp == 4 else 7
    rle = _rle_encode(px, bpp)
    enc = xor_transform(rle, 0)
    hdr = struct.pack("<5I", w, h, fmt, 1, len(enc))
    out_fsp_path.write_bytes(hdr + enc)
    return w, h, fmt


def rgba_to_ppm(w: int, h: int, rgba: bytes) -> bytes:
    """Convert RGBA bytes to binary PPM (P6) for zero-dependency Tkinter PhotoImage preview."""
    header = f"P6\n{w} {h}\n255\n".encode("ascii")
    rgb = bytearray(w * h * 3)
    for p in range(w * h):
        rgb[p * 3] = rgba[p * 4]
        rgb[p * 3 + 1] = rgba[p * 4 + 1]
        rgb[p * 3 + 2] = rgba[p * 4 + 2]
    return header + bytes(rgb)

"""XOR encryption/decryption and binary format helpers for Big Scale Racing."""

from pathlib import Path
import struct

# Repeating 16-byte XOR key used by .bin (languages, tracks, weather, AI, Materials.bin+12) and .fs3 (MP3)
BSR_XOR_KEY = bytes([
    0x47, 0xC3, 0xF5, 0x12, 0x38, 0xE9, 0xB5, 0x91,
    0x25, 0x63, 0x06, 0xD9, 0xAA, 0x6F, 0x3A, 0x73,
])


def xor_transform(data: bytes, offset: int = 0) -> bytes:
    """Apply BSR 16-byte XOR key starting at `offset` (symmetric encode/decode)."""
    out = bytearray(data)
    key = BSR_XOR_KEY
    for i in range(offset, len(out)):
        out[i] ^= key[(i - offset) % 16]
    return bytes(out)


def decode_fs3_to_mp3(fs3_path: Path, out_mp3_path: Path) -> None:
    """Decode a BSR .fs3 music file into a standard .mp3 file."""
    raw = fs3_path.read_bytes()
    out_mp3_path.write_bytes(xor_transform(raw, 0))


def encode_mp3_to_fs3(mp3_path: Path, out_fs3_path: Path) -> None:
    """Encode a standard .mp3 file into BSR .fs3 format."""
    raw = mp3_path.read_bytes()
    out_fs3_path.write_bytes(xor_transform(raw, 0))


def parse_language_bin(bin_path: Path) -> list[tuple[int, str, str]]:
    """Decode a Data/Languages/*.bin file into a list of (id, key, text)."""
    dec = xor_transform(bin_path.read_bytes(), 0)
    count = struct.unpack_from("<I", dec, 0)[0]
    off = 4
    entries: list[tuple[int, str, str]] = []
    for _ in range(count):
        str_id = struct.unpack_from("<I", dec, off)[0]
        off += 4
        k_end = dec.index(0, off)
        key = dec[off:k_end].decode("latin-1")
        off = k_end + 1
        v_end = dec.index(0, off)
        val = dec[off:v_end].decode("latin-1")
        off = v_end + 1
        entries.append((str_id, key, val))
    return entries

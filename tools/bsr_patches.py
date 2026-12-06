"""Binary patches for Big Scale Racing.exe (v1.11 B) and bamms.dll."""

from dataclasses import dataclass
from pathlib import Path
import shutil
import struct

IMAGE_BASE = 0x00400000

# Big Scale Racing.exe offsets
OFF_DEFAULT_MAX_OPP = 0x31DC8   # Default Single Race spinner max (original: 7)
OFF_MORECARS_OPP    = 0x3DED5   # 'morecars' cheat spinner max (original: 10)
OFF_OPEN_MAX_PER_CLS = 0x39BED  # Open Race max cars per class (original: 2 -> capped Open Race at 20 cars!)
OFF_RACELEN_20MIN   = 0x37074   # 32-bit int minutes for the "20 MINS" slot (original: 20)
OFF_HUD_POS_REF1    = 0x5948A   # mov eax, [table + eax*4] (Font::GetTextSize)
OFF_HUD_POS_REF2    = 0x594CD   # mov ecx, [table + eax*4] (Font::DrawText)
OFF_HUD_CAVE_TABLE  = 0xD4C00   # Unused .rdata cave for 33-entry position table
OFF_HUD_CAVE_STRS   = 0xD4C90   # Strings "1".."32"
VA_HUD_CAVE_TABLE   = IMAGE_BASE + OFF_HUD_CAVE_TABLE
VA_EMPTY_STRING     = 0x004E739C

# CollisionWorld::Step (0x482B68) stack-buffer overflow fix:
# Original code kept `int pair_a[20]` ([ebp-0x160]) and `int pair_b[20]` ([ebp-0x50])
# with NO bounds check on `pair_count` ([ebp-0x68]), overflowing into `overlapping_bodies[0]`
# ([ebp-0x110]) and crashing at 0x0048431A whenever >= 20 car pairs came near each other!
OFF_DATA_VSZ        = 0x00250   # PE .data VirtualSize (0x51918 -> 0x51FA0, ends < 0x527000)
OFF_COLL_READ       = 0x82F59   # 25 bytes: reads pair_a[k] and pair_b[k]
OFF_COLL_WRITE      = 0x83109   # 38 bytes: bounds-checks pair_count < 127 & writes BSS arrays
COLL_READ_ORIG      = bytes.fromhex("8b 84 95 a0 fe ff ff 3b 85 90 fe ff ff 75 18 8b 8d 80 fe ff ff 8b 54 8d b0")
COLL_READ_PATCH     = bytes.fromhex("8b 04 95 20 69 52 00 3b 85 90 fe ff ff 75 18 8b 14 95 20 6b 52 00 90 90 90")
COLL_WRITE_ORIG     = bytes.fromhex(
    "8b 4d 98 8b 95 9c fe ff ff 89 94 8d a0 fe ff ff "
    "8b 45 98 8b 8d 90 fe ff ff 89 4c 85 b0 8b 55 98 83 c2 01 89 55 98"
)
COLL_WRITE_PATCH    = bytes.fromhex(
    "8b 4d 98 83 f9 7f 73 1d "
    "8b 95 9c fe ff ff 89 14 8d 20 69 52 00 "
    "8b 95 90 fe ff ff 89 14 8d 20 6b 52 00 "
    "ff 45 98 90"
)

# AI racing line out-of-bounds NULL crash fix (0x004223A8 on KZS/Zwolle):
# Switching from a 6-AI-line track (e.g. Real80/EVMC) to KZS (1 AI line) or Zwolle (4 AI lines)
# leaves Player1's ai_line_index (+0xF8) stale (1..4 >= num_ai_lines), causing all 5 ai_lines[]
# lookups to return NULL instead of clamping to ai_lines[0]!
AI_LINE_GUARD_SITES = [
    (0x21790, bytes.fromhex("73 09 8b bc 91 c8 0d 00 00 eb 02 33 ff"),
              bytes.fromhex("72 02 33 d2 8b bc 91 c8 0d 00 00 90 90")),
    (0x218B7, bytes.fromhex("73 09 8b ac 93 c8 0d 00 00 eb 02 33 ed"),
              bytes.fromhex("72 02 33 d2 8b ac 93 c8 0d 00 00 90 90")),
    (0x21C4F, bytes.fromhex("73 0d 8b 8c 81 c8 0d 00 00 89 4c 24 3c eb 04 89 6c 24 3c"),
              bytes.fromhex("72 02 33 c0 8b 8c 81 c8 0d 00 00 89 4c 24 3c 90 90 90 90")),
    (0x21CEA, bytes.fromhex("73 09 8b bc 90 c8 0d 00 00 eb 02 33 ff"),
              bytes.fromhex("72 02 33 d2 8b bc 90 c8 0d 00 00 90 90")),
    (0x2234D, bytes.fromhex("73 09 8b 94 82 c8 0d 00 00 eb 02 33 d2"),
              bytes.fromhex("72 02 33 c0 8b 94 82 c8 0d 00 00 90 90")),
]

# bamms.dll offsets
OFF_BAMMS_SQRT_ERR  = 0x91D80   # Original: DB 2D 80 DE 10 10 (fld NaN -> Fortran M6201 crash)
BAMMS_SQRT_ORIG     = bytes([0xDB, 0x2D, 0x80, 0xDE, 0x10, 0x10])
BAMMS_SQRT_PATCH    = bytes([0xD9, 0xEE, 0x5A, 0xC3, 0x90, 0x90])  # fldz; pop edx; ret; nop; nop


def _bamms_engine_path(game_root: Path) -> Path:
    """When our Rust Mod Menu proxy is installed as bamms.dll, target bamms_orig.dll."""
    orig = game_root / "bamms_orig.dll"
    return orig if orig.exists() else (game_root / "bamms.dll")


@dataclass
class PatchStatus:
    default_max_opp: int
    morecars_max_opp: int
    hud_32_cars: bool
    collision_guard: bool
    endurance_minutes: int
    bamms_sqrt_guard: bool


def read_status(game_root: Path) -> PatchStatus:
    exe = (game_root / "Big Scale Racing.exe").read_bytes()
    dll = _bamms_engine_path(game_root).read_bytes()
    ref1 = struct.unpack_from("<I", exe, OFF_HUD_POS_REF1)[0]
    mins = struct.unpack_from("<I", exe, OFF_RACELEN_20MIN)[0]
    sqrt_ok = (
        len(dll) >= OFF_BAMMS_SQRT_ERR + 6
        and dll[OFF_BAMMS_SQRT_ERR:OFF_BAMMS_SQRT_ERR + 6] == BAMMS_SQRT_PATCH
    )
    coll_ok = (
        exe[OFF_COLL_READ:OFF_COLL_READ + len(COLL_READ_PATCH)] == COLL_READ_PATCH
        and exe[OFF_COLL_WRITE:OFF_COLL_WRITE + len(COLL_WRITE_PATCH)] == COLL_WRITE_PATCH
        and all(exe[off:off + len(pat)] == pat for off, _orig, pat in AI_LINE_GUARD_SITES)
    )
    return PatchStatus(
        default_max_opp=exe[OFF_DEFAULT_MAX_OPP],
        morecars_max_opp=exe[OFF_MORECARS_OPP],
        hud_32_cars=(ref1 == VA_HUD_CAVE_TABLE),
        collision_guard=coll_ok,
        endurance_minutes=mins,
        bamms_sqrt_guard=sqrt_ok,
    )


def apply_exe_patches(game_root: Path, max_opponents: int, endurance_minutes: int) -> None:
    exe_path = game_root / "Big Scale Racing.exe"
    buf = bytearray(exe_path.read_bytes())

    max_opp = max(7, min(30, int(max_opponents)))
    buf[OFF_DEFAULT_MAX_OPP] = max_opp
    buf[OFF_MORECARS_OPP] = max_opp
    # Lift Open Race per-class cap (original 2 -> 30) so up to 30 AI (31 cars on track) spawn cleanly!
    # Note: GameApp::players[32] holds Player1 + Player2 + up to 30 AI = 32 slots max.
    buf[OFF_OPEN_MAX_PER_CLS] = 30 if max_opp > 19 else 2

    mins = max(1, min(999, int(endurance_minutes)))
    struct.pack_into("<I", buf, OFF_RACELEN_20MIN, mins)

    # Install 33-entry HUD position string table ("", "1".."32")
    struct.pack_into("<I", buf, OFF_HUD_CAVE_TABLE, VA_EMPTY_STRING)
    cur = OFF_HUD_CAVE_STRS
    for n in range(1, 33):
        s_bytes = str(n).encode("ascii") + b"\x00"
        struct.pack_into("<I", buf, OFF_HUD_CAVE_TABLE + n * 4, IMAGE_BASE + cur)
        buf[cur:cur + len(s_bytes)] = s_bytes
        cur += len(s_bytes)

    struct.pack_into("<I", buf, OFF_HUD_POS_REF1, VA_HUD_CAVE_TABLE)
    struct.pack_into("<I", buf, OFF_HUD_POS_REF2, VA_HUD_CAVE_TABLE)

    # Fix CollisionWorld::Step 20-pair stack overflow crash (0x0048431A)
    cur_r = bytes(buf[OFF_COLL_READ:OFF_COLL_READ + len(COLL_READ_ORIG)])
    cur_w = bytes(buf[OFF_COLL_WRITE:OFF_COLL_WRITE + len(COLL_WRITE_ORIG)])
    if cur_r not in (COLL_READ_ORIG, COLL_READ_PATCH) or cur_w not in (COLL_WRITE_ORIG, COLL_WRITE_PATCH):
        raise ValueError("Nieoczekiwane bajty w CollisionWorld::Step (Big Scale Racing.exe)")
    if struct.unpack_from("<I", buf, OFF_DATA_VSZ)[0] < 0x51FA0:
        struct.pack_into("<I", buf, OFF_DATA_VSZ, 0x51FA0)
    buf[OFF_COLL_READ:OFF_COLL_READ + len(COLL_READ_PATCH)] = COLL_READ_PATCH
    buf[OFF_COLL_WRITE:OFF_COLL_WRITE + len(COLL_WRITE_PATCH)] = COLL_WRITE_PATCH

    # Fix KZS/Zwolle stale ai_line_index NULL deref crash (0x004223A8)
    for off, orig_b, patch_b in AI_LINE_GUARD_SITES:
        cur = bytes(buf[off:off + len(orig_b)])
        if cur not in (orig_b, patch_b):
            raise ValueError(f"Nieoczekiwane bajty przy AI line guard @ 0x{off:X}")
        buf[off:off + len(patch_b)] = patch_b

    exe_path.write_bytes(buf)


def apply_bamms_sqrt_guard(game_root: Path, enable: bool) -> None:
    dll_path = _bamms_engine_path(game_root)
    if not enable:
        backup = game_root / "!Backup_oem" / "bamms.dll"
        if backup.exists():
            shutil.copy2(backup, dll_path)
        return
    buf = bytearray(dll_path.read_bytes())
    cur = bytes(buf[OFF_BAMMS_SQRT_ERR:OFF_BAMMS_SQRT_ERR + 6])
    if cur not in (BAMMS_SQRT_ORIG, BAMMS_SQRT_PATCH):
        raise ValueError(f"Nieoczekiwane bajty w {dll_path.name} @ 0x{OFF_BAMMS_SQRT_ERR:X}: {cur.hex()}")
    buf[OFF_BAMMS_SQRT_ERR:OFF_BAMMS_SQRT_ERR + 6] = BAMMS_SQRT_PATCH
    dll_path.write_bytes(buf)


def restore_binaries(game_root: Path) -> None:
    for name in ("Big Scale Racing.exe", "bamms.dll"):
        src = game_root / "!Backup_oem" / name
        if src.exists():
            shutil.copy2(src, game_root / name)

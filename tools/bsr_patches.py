"""Binary patches for Big Scale Racing.exe (v1.11 B) and bamms.dll."""

from dataclasses import dataclass
import math
from pathlib import Path
import shutil
import struct
import tempfile

from bsr_fsp import decode_fsp_to_rgba, tga_to_fsp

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

# Minimap 2-digit position renderer (1..99) + buffer expansion (66 -> 127 sprites):
# Fixes position 10..31 wrapping into the next font color row as single-digit "0", "1", etc.
# and disables dead Loop 2 (0x41B6BE..0x41B8C1) to use it as a clean 2-digit emitter cave.
MINIMAP_INIT_SITES = [
    (0x1B244, bytes.fromhex("6a 42"), bytes.fromhex("6a 7f")),
    (0x1B24E, bytes.fromhex("68 08 01 00 00"), bytes.fromhex("68 fc 01 00 00")),
    (0x1B25B, bytes.fromhex("68 08 01 00 00"), bytes.fromhex("68 fc 01 00 00")),
]
OFF_MINIMAP_HOOK    = 0x1B669
MINIMAP_HOOK_ORIG   = bytes.fromhex("8a 8f a4 00 00 00 8b 56 34 02 c1")
MINIMAP_HOOK_PATCH  = bytes.fromhex("e9 5f 00 00 00 90 90 90 90 90 90")
OFF_MINIMAP_SKIP2   = 0x1B6BE
MINIMAP_SKIP2_ORIG  = bytes.fromhex("33 db 85 c0 0f")
MINIMAP_SKIP2_PATCH = bytes.fromhex("e9 ff 01 00 00")
MINIMAP_SKIP2_ARROW = bytes.fromhex("e9 c5 01 00 00")  # jmp 0x41B888 (epilogue -> 0x41B8C2)
OFF_MINIMAP_CAVE    = 0x1B6CD
MINIMAP_CAVE_PATCH  = bytes.fromhex(
    "50 d9 44 24 1c d8 25 48 d4 4c 00 e8 53 34 08 00 "
    "50 d9 44 24 24 d8 25 48 d4 4c 00 e8 43 34 08 00 "
    "50 8b 87 a4 00 00 00 83 f8 63 76 05 b8 63 00 00 00 "
    "83 f8 0a 72 5b b1 0a f6 f1 50 8b 56 34 83 fa 7d 73 4b "
    "02 44 24 0c 8b 4e 38 88 04 11 8b 44 24 08 83 e8 04 "
    "8b 4e 3c 89 04 91 8b 44 24 04 8b 4e 40 89 04 91 42 "
    "8a 44 24 01 02 44 24 0c 8b 4e 38 88 04 11 8b 44 24 08 "
    "83 c0 04 8b 4e 3c 89 04 91 8b 44 24 04 8b 4e 40 89 04 91 "
    "42 89 56 34 58 eb 2a 8b 56 34 83 fa 7e 73 22 02 44 24 08 "
    "8b 4e 38 88 04 11 8b 44 24 04 8b 4e 3c 89 04 91 "
    "8b 44 24 00 8b 4e 40 89 04 91 42 89 56 34 83 c4 0c "
    "8b 56 34 8b 44 24 4c e9 1b ff ff ff"
)
# Smooth 1-degree HD minimap arrows telemetry cave @ 0x41B6CD + epilogue @ 0x41B888:
# Writes exact float (sx, sy, atan2_rad, role) for up to 36 cars into .data BSS @ 0x00526D48
# and atomically publishes (published_count @ 0x526D3C, frame_seq @ 0x526D40) on Loop 1 exit!
MINIMAP_ARROW_CAVE  = bytes.fromhex(
    "0f b6 c0 8b 15 44 6d 52 00 83 fa 24 73 5e c1 e2 04 "
    "89 82 54 6d 52 00 8b 44 24 18 89 82 48 6d 52 00 "
    "8b 44 24 1c 89 82 4c 6d 52 00 "
    "8b 0f 85 c9 74 2b 8b 49 1c 85 c9 74 24 "
    "d9 41 3c d8 4e 28 d9 41 38 d8 4e 24 "
    "80 7e 18 00 75 08 d9 e0 d9 c9 d9 e0 d9 c9 "
    "d9 f3 d9 9a 50 6d 52 00 eb 0a "
    "c7 82 50 6d 52 00 00 00 00 00 "
    "ff 05 44 6d 52 00 8b 56 34 8b 44 24 4c e9 6d ff ff ff"
)
OFF_ARROW_EPILOGUE  = 0x1B888
ARROW_EPILOGUE_BYTES = bytes.fromhex(
    "a1 44 6d 52 00 a3 3c 6d 52 00 c7 05 44 6d 52 00 00 00 00 00 "
    "ff 05 40 6d 52 00 e9 1b 00 00 00"
)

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
    minimap_mode: str  # "numbers", "arrows", or "oem"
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
    if exe[OFF_MINIMAP_HOOK:OFF_MINIMAP_HOOK + len(MINIMAP_HOOK_PATCH)] == MINIMAP_HOOK_PATCH:
        if exe[OFF_MINIMAP_CAVE:OFF_MINIMAP_CAVE + len(MINIMAP_ARROW_CAVE)] == MINIMAP_ARROW_CAVE:
            mm_mode = "arrows"
        else:
            mm_mode = "numbers"
    else:
        mm_mode = "oem"
    return PatchStatus(
        default_max_opp=exe[OFF_DEFAULT_MAX_OPP],
        morecars_max_opp=exe[OFF_MORECARS_OPP],
        hud_32_cars=(ref1 == VA_HUD_CAVE_TABLE),
        collision_guard=coll_ok,
        minimap_mode=mm_mode,
        endurance_minutes=mins,
        bamms_sqrt_guard=sqrt_ok,
    )


def apply_exe_patches(
    game_root: Path,
    max_opponents: int,
    endurance_minutes: int,
    minimap_mode: str = "numbers",
) -> None:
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

    # Patch Minimap::Init & Minimap::Draw (2-digit numbers OR smooth HD arrows OR OEM)
    if minimap_mode == "oem":
        orig_exe = (game_root / "!Backup_oem" / "Big Scale Racing.exe").read_bytes()
        for off, orig_b, _patch_b in MINIMAP_INIT_SITES:
            buf[off:off + len(orig_b)] = orig_b
        buf[OFF_MINIMAP_HOOK:OFF_MINIMAP_HOOK + len(MINIMAP_HOOK_ORIG)] = MINIMAP_HOOK_ORIG
        buf[OFF_MINIMAP_SKIP2:OFF_MINIMAP_SKIP2 + len(MINIMAP_SKIP2_ORIG)] = MINIMAP_SKIP2_ORIG
        buf[OFF_MINIMAP_CAVE:0x1B8C2] = orig_exe[OFF_MINIMAP_CAVE:0x1B8C2]
    else:
        for off, orig_b, patch_b in MINIMAP_INIT_SITES:
            cur = bytes(buf[off:off + len(orig_b)])
            if cur not in (orig_b, patch_b):
                raise ValueError(f"Nieoczekiwane bajty przy Minimap::Init @ 0x{off:X}")
            buf[off:off + len(patch_b)] = patch_b

        if bytes(buf[OFF_MINIMAP_HOOK:OFF_MINIMAP_HOOK + len(MINIMAP_HOOK_ORIG)]) not in (MINIMAP_HOOK_ORIG, MINIMAP_HOOK_PATCH):
            raise ValueError("Nieoczekiwane bajty przy Minimap::Draw hook")
        if bytes(buf[OFF_MINIMAP_SKIP2:OFF_MINIMAP_SKIP2 + len(MINIMAP_SKIP2_ORIG)]) not in (
            MINIMAP_SKIP2_ORIG, MINIMAP_SKIP2_PATCH, MINIMAP_SKIP2_ARROW
        ):
            raise ValueError("Nieoczekiwane bajty przy Minimap::Draw Loop 2")
        buf[OFF_MINIMAP_HOOK:OFF_MINIMAP_HOOK + len(MINIMAP_HOOK_PATCH)] = MINIMAP_HOOK_PATCH
        if minimap_mode == "arrows":
            buf[OFF_MINIMAP_SKIP2:OFF_MINIMAP_SKIP2 + len(MINIMAP_SKIP2_ARROW)] = MINIMAP_SKIP2_ARROW
            buf[OFF_MINIMAP_CAVE:OFF_MINIMAP_CAVE + len(MINIMAP_ARROW_CAVE)] = MINIMAP_ARROW_CAVE
            buf[OFF_ARROW_EPILOGUE:OFF_ARROW_EPILOGUE + len(ARROW_EPILOGUE_BYTES)] = ARROW_EPILOGUE_BYTES
        else:
            buf[OFF_MINIMAP_SKIP2:OFF_MINIMAP_SKIP2 + len(MINIMAP_SKIP2_PATCH)] = MINIMAP_SKIP2_PATCH
            buf[OFF_MINIMAP_CAVE:OFF_MINIMAP_CAVE + len(MINIMAP_CAVE_PATCH)] = MINIMAP_CAVE_PATCH

    exe_path.write_bytes(buf)


# Crisp 5x7 bold bitmap digits 0..9 for high-contrast minimap badges
_DIGIT_5X7 = [
    ["01110", "11011", "11011", "11011", "11011", "11011", "01110"],  # 0
    ["00110", "01110", "00110", "00110", "00110", "00110", "01111"],  # 1
    ["01110", "11011", "00011", "00110", "01100", "11000", "11111"],  # 2
    ["01110", "11011", "00011", "00110", "00011", "11011", "01110"],  # 3
    ["00110", "01110", "11010", "11010", "11111", "00010", "00010"],  # 4
    ["11111", "11000", "11110", "00011", "00011", "11011", "01110"],  # 5
    ["01110", "11000", "11110", "11011", "11011", "11011", "01110"],  # 6
    ["11111", "00011", "00110", "00110", "01100", "01100", "01100"],  # 7
    ["01110", "11011", "11011", "01110", "11011", "11011", "01110"],  # 8
    ["01110", "11011", "11011", "01111", "00011", "00110", "01100"],  # 9
]


def _make_arrow_bitmap(angle_deg: float) -> list[list[int]]:
    """Generate crisp 9x11 racing dart arrow (0=empty, 1=outline, 2=fill) for screen angle_deg."""
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    poly = [(3.9, 0.0), (-3.1, 3.2), (-1.2, 0.0), (-3.1, -3.2)]

    def pt_in_poly(px: float, py: float) -> bool:
        inside = False
        n = len(poly)
        for i in range(n):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n]
            if ((y1 > py) != (y2 > py)) and (px < (x2 - x1) * (py - y1) / (y2 - y1 + 1e-9) + x1):
                inside = not inside
        return inside

    fill = [[0] * 9 for _ in range(11)]
    for ry in range(11):
        for rx in range(9):
            hits = 0
            for sy in (-0.3, 0.0, 0.3):
                for sx in (-0.3, 0.0, 0.3):
                    dx = (rx + sx) - 4.0
                    dy = (ry + sy) - 5.0
                    lx = dx * ca + dy * sa
                    ly = -dx * sa + dy * ca
                    if pt_in_poly(lx, ly):
                        hits += 1
            if hits >= 4:
                fill[ry][rx] = 2
    out = [row[:] for row in fill]
    for ry in range(11):
        for rx in range(9):
            if fill[ry][rx] == 0:
                if any(
                    0 <= ry + dy < 11 and 0 <= rx + dx < 9 and fill[ry + dy][rx + dx] == 2
                    for dy in (-1, 0, 1)
                    for dx in (-1, 0, 1)
                    if (dx or dy)
                ):
                    out[ry][rx] = 1
    return out


def ensure_hd_arrow_tga(game_root: Path, overwrite: bool = False) -> Path:
    """Create sleek anti-aliased 32x32 HD racing arrow TGA at Data\\minimap_arrow.tga (editable by user!)."""
    tga_path = game_root / "Data" / "minimap_arrow.tga"
    if tga_path.exists() and not overwrite:
        return tga_path
    w = h = 32
    rgba = bytearray(w * h * 4)
    poly_outer = [(13.8, 0.0), (-11.2, 11.2), (-6.2, 0.0), (-11.2, -11.2)]
    poly_inner = [(10.2, 0.0), (-8.5, 7.6), (-3.8, 0.0), (-8.5, -7.6)]

    def pt_in_poly(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
        inside = False
        n = len(poly)
        for i in range(n):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n]
            if ((y1 > py) != (y2 > py)) and (px < (x2 - x1) * (py - y1) / (y2 - y1 + 1e-9) + x1):
                inside = not inside
        return inside

    ss = 4
    for y in range(h):
        for x in range(w):
            in_o = in_i = 0
            for sy in range(ss):
                for sx in range(ss):
                    px = (x + (sx + 0.5) / ss) - 15.5
                    py = (y + (sy + 0.5) / ss) - 15.5
                    if pt_in_poly(px, py, poly_outer):
                        in_o += 1
                    if pt_in_poly(px, py, poly_inner):
                        in_i += 1
            ao = in_o / (ss * ss)
            ai = in_i / (ss * ss)
            if ao > 0.0:
                v = int(20 * (1.0 - ai / ao) + 255 * (ai / ao))
                a = int(round(ao * 255))
                off = (y * w + x) * 4
                rgba[off:off + 4] = bytes([v, v, v, a])

    hdr = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, w, h, 32, 0x28)
    bgra = bytearray(w * h * 4)
    for i in range(0, w * h * 4, 4):
        bgra[i] = rgba[i + 2]
        bgra[i + 1] = rgba[i + 1]
        bgra[i + 2] = rgba[i]
        bgra[i + 3] = rgba[i + 3]
    tga_path.write_bytes(hdr + bgra)
    return tga_path


def upgrade_minimap_font(game_root: Path, mode: str = "numbers") -> list[Path]:
    """Update font_minimap.fsp (Maps_high & Maps_low) and Data\\minimap_arrow.tga for 'numbers', 'arrows', or 'oem'."""
    updated: list[Path] = []
    if mode == "arrows":
        updated.append(ensure_hd_arrow_tga(game_root, overwrite=False))
        # Restore OEM font_minimap.fsp so Time Trial icons stay crisp while HD overlay draws arrows!
        for sub in ("Maps_high", "Maps_low"):
            src = game_root / "!Backup_oem" / "Data" / sub / "font_minimap.fsp"
            dst = game_root / "Data" / sub / "font_minimap.fsp"
            if src.exists():
                shutil.copy2(src, dst)
                updated.append(dst)
        return updated
    if mode == "oem":
        for sub in ("Maps_high", "Maps_low"):
            src = game_root / "!Backup_oem" / "Data" / sub / "font_minimap.fsp"
            dst = game_root / "Data" / sub / "font_minimap.fsp"
            if src.exists():
                shutil.copy2(src, dst)
                updated.append(dst)
        return updated

    # (y_top, bg_or_fill, border_or_outline, digit_fg) matching exact 4Space red-bar bands:
    row_styles_numbers = [
        (105, (20, 24, 34, 245),  (185, 195, 210, 255), (255, 255, 255, 255)),  # Other AI (dark badge + white)
        (93,  (22, 195, 70, 255), (225, 255, 230, 255), (0, 0, 0, 255)),        # Player (bright green + black)
        (81,  (30, 115, 245, 255),(195, 230, 255, 255), (255, 255, 255, 255)),  # Car behind (blue + white)
        (69,  (255, 200, 20, 255),(110, 75, 0, 255),    (0, 0, 0, 255)),        # Car ahead (gold + black)
        (57,  (225, 35, 45, 255), (255, 215, 215, 255), (255, 255, 255, 255)),  # Leader #1 (red + white)
    ]
    # For arrows: (y_top, arrow_fill, arrow_outline)
    row_styles_arrows = [
        (105, (235, 240, 250, 255), (15, 18, 25, 255)),   # Other AI (crisp white dart + black outline)
        (93,  (25, 220, 75, 255),   (0, 45, 10, 255)),    # Player (bright green dart + dark outline)
        (81,  (45, 140, 255, 255),  (5, 25, 75, 255)),    # Car behind (vibrant blue dart + dark navy outline)
        (69,  (255, 210, 25, 255),  (30, 20, 0, 255)),    # Car ahead (bright gold dart + dark outline)
        (57,  (240, 35, 45, 255),   (55, 0, 8, 255)),     # Leader #1 (bright red dart + dark crimson outline)
    ]
    arrow_bmps = [_make_arrow_bitmap(d * 45.0) for d in range(8)]

    for sub in ("Maps_high", "Maps_low"):
        src = game_root / "!Backup_oem" / "Data" / sub / "font_minimap.fsp"
        dst = game_root / "Data" / sub / "font_minimap.fsp"
        if not src.exists():
            continue
        w, h, _fmt, rgba_bytes = decode_fsp_to_rgba(src)
        px = bytearray(rgba_bytes)

        if mode == "arrows":
            for y0, fill_c, out_c in row_styles_arrows:
                for d in range(10):
                    x0 = d * 10 + 1
                    bmp = arrow_bmps[d % 8]
                    # Vertically flipped for BSR bottom-up .fsp font texture
                    for ry, row_vals in enumerate(reversed(bmp)):
                        yy = y0 + ry
                        for rx, v in enumerate(row_vals):
                            xx = x0 + rx
                            off = (yy * w + xx) * 4
                            if v == 2:
                                px[off:off + 4] = bytes(fill_c)
                            elif v == 1:
                                px[off:off + 4] = bytes(out_c)
                            else:
                                px[off:off + 4] = b"\x00\x00\x00\x00"
        else:
            for y0, bg, border, fg in row_styles_numbers:
                for d in range(10):
                    x0 = d * 10 + 1  # Keep red delimiter bar at x = d*10 untouched!
                    for ry in range(11):
                        yy = y0 + ry
                        is_tb = (ry == 0 or ry == 10)
                        for rx in range(9):
                            xx = x0 + rx
                            col = border if is_tb else bg
                            off = (yy * w + xx) * 4
                            px[off:off + 4] = bytes(col)
                    glyph = _DIGIT_5X7[d]
                    for gy, row_str in enumerate(reversed(glyph)):
                        yy = y0 + 2 + gy
                        for gx, ch in enumerate(row_str):
                            if ch == "1":
                                xx = x0 + 2 + gx
                                off = (yy * w + xx) * 4
                                px[off:off + 4] = bytes(fg)

        tga_hdr = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, w, h, 32, 0x28)
        bgra = bytearray(w * h * 4)
        for i in range(0, w * h * 4, 4):
            bgra[i]     = px[i + 2]
            bgra[i + 1] = px[i + 1]
            bgra[i + 2] = px[i]
            bgra[i + 3] = px[i + 3]
        with tempfile.NamedTemporaryFile(suffix=".tga", delete=False) as tf:
            tf.write(tga_hdr)
            tf.write(bgra)
            tmp_tga = Path(tf.name)
        try:
            tga_to_fsp(tmp_tga, dst)
        finally:
            tmp_tga.unlink(missing_ok=True)
        updated.append(dst)
    return updated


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
    for sub in ("Maps_high", "Maps_low"):
        src = game_root / "!Backup_oem" / "Data" / sub / "font_minimap.fsp"
        if src.exists():
            shutil.copy2(src, game_root / "Data" / sub / "font_minimap.fsp")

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
    return PatchStatus(
        default_max_opp=exe[OFF_DEFAULT_MAX_OPP],
        morecars_max_opp=exe[OFF_MORECARS_OPP],
        hud_32_cars=(ref1 == VA_HUD_CAVE_TABLE),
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

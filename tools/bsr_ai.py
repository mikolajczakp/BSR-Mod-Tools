"""AI Difficulty Tuner for Big Scale Racing (Data\\class_AI_*.bin).

Each `class_AI_<track>.bin` is 16-byte XOR encrypted and contains 312 fixed 260-byte
AI driver records (13 classes x 24 drivers).

Verified float offsets inside each 260-byte AIParams record:
  +0x4C: throttle_aggression     (OEM ~0.85..0.91)
  +0x50: braking_distance        (OEM ~4.38..5.19; MEASURED: x0.80 makes the AI 5.8 pts slower, x1.25 makes it 2-3 pts faster)
  +0x5C: stuck_timer_seconds     (OEM ~1.97..2.09s; DO NOT LOWER! Lowering triggers reverse-unstuck on start!)
  +0x64: traffic_stop_gap        (OEM ~1.08..1.12m; if dist <= gap -> FULL STOP at 0x422854!)
  +0x68: traffic_caution_factor  (OEM 0.50; multiplied by rel_vel at 0x4228B0, lower = keeps speed!)
  +0x74: throttle_limit_normal   (OEM ~0.79..1.00; clamped at 0x41E32F)
  +0x78: corner_scale_ahead      (OEM ~0.50..0.90; rubber-band slowdown when ahead)
  +0x7C: corner_scale_far_ahead  (OEM ~0.45..0.85; stronger rubber-band slowdown)
  +0x80: throttle_limit_ahead    (OEM ~0.71..0.90; rubber-band throttle cap)
  +0x84: throttle_limit_far_ahead(OEM ~0.67..0.85; stronger rubber-band throttle cap)
  +0x88: max_throttle_cap        (OEM ~0.54..1.00; hard cap at 0x41E40B)
  +0xA8: corner_scale_normal     (OEM 1.00; multiplied at 0x422DA3)
  +0xAC: corner_speed_mult       (OEM ~1.09..1.12; multiplied at 0x422CA5)
"""

from dataclasses import dataclass
from pathlib import Path
import shutil
import struct

from bsr_crypto import xor_transform

AI_TRACKS = (
    "real80",
    "baanbreker",
    "de_sluis",
    "evmc",
    "KZS",
    "mach",
    "velodrome",
    "Zwolle",
)

RECORD_STRIDE = 260


@dataclass
class AIDifficultyConfig:
    throttle_floor: float = 0.85   # Minimum throttle cap for all AI (0.50..1.00)
    corner_scale: float = 1.00     # Cornering target speed multiplier (0.75..1.35)
    brake_dist_mul: float = 1.00   # Braking distance multiplier (0.60..1.30; lower = later)
    disable_rubberband: bool = False  # If True, AI never slows down when ahead of player!
    traffic_aggression: float = 0.0   # 0.0 = OEM polite city braking, 1.0 = fearless bumper-to-bumper racing!


# Difficulty comes from the AI's driving style only (class_AI parameters). No level gives the AI more engine power
# than stock. Every lever below was measured on mach / Junior STD (REPORTS/AI_DIFFICULTY_ANALYSIS.md, experiments E1-E4),
# pace of the fastest AI relative to the player:
#   OEM 83.9%  |  no throttle caps + no rubber-band +5.0 pts  |  corners x1.15 +2.8 pts  |  braking distance x1.25 +2..3 pts
#   |  braking distance x0.80 -5.8 pts (a shorter distance makes the AI SLOWER)  |  all three levers together 93.4% (plateau).
PRESETS: dict[str, tuple[str, AIDifficultyConfig]] = {
    "easy": (
        "Łatwy (wolniejsze AI)",
        AIDifficultyConfig(throttle_floor=0.55, corner_scale=0.78, brake_dist_mul=1.00, disable_rubberband=False, traffic_aggression=0.0),
    ),
    "normal": (
        "Normalny (Oryginał OEM)",
        AIDifficultyConfig(throttle_floor=0.85, corner_scale=1.00, brake_dist_mul=1.00, disable_rubberband=False, traffic_aggression=0.0),
    ),
    # traffic_aggression stays 0.0 in every preset: the measured recipe (E3/E4) never used it, and the first build that
    # did (0.30 / 0.55 / 0.80) ended the game silently a few seconds after the start of a NIGHTMARE race (2026-12-08).
    "hard": (
        "Trudny (bez limitów gazu)",
        AIDifficultyConfig(throttle_floor=1.00, corner_scale=1.00, brake_dist_mul=1.00, disable_rubberband=True, traffic_aggression=0.0),
    ),
    "expert": (
        "Ekspert (szybsze zakręty)",
        AIDifficultyConfig(throttle_floor=1.00, corner_scale=1.08, brake_dist_mul=1.00, disable_rubberband=True, traffic_aggression=0.0),
    ),
    "nightmare": (
        "Koszmar (maks. z jazdy)",
        AIDifficultyConfig(throttle_floor=1.00, corner_scale=1.15, brake_dist_mul=1.25, disable_rubberband=True, traffic_aggression=0.0),
    ),
}


def read_ai_summary(game_root: Path) -> dict[str, float]:
    """Read average AI throttle, corner speed, rubber-band, and braking distance from class_AI_real80.bin."""
    p = game_root / "Data" / "class_AI_real80.bin"
    if not p.exists():
        return {"throttle": 0.0, "corner": 0.0, "ahead_corner": 0.0, "brake": 0.0}
    raw = xor_transform(p.read_bytes())
    n = len(raw) // RECORD_STRIDE
    if n == 0:
        return {"throttle": 0.0, "corner": 0.0, "ahead_corner": 0.0, "brake": 0.0}
    t_sum = c_sum = a_sum = b_sum = g_sum = 0.0
    for i in range(n):
        base = i * RECORD_STRIDE
        t_sum += struct.unpack_from("<f", raw, base + 0x74)[0]
        c_sum += struct.unpack_from("<f", raw, base + 0xA8)[0]
        a_sum += struct.unpack_from("<f", raw, base + 0x78)[0]
        b_sum += struct.unpack_from("<f", raw, base + 0x50)[0]
        g_sum += struct.unpack_from("<f", raw, base + 0x64)[0]
    return {
        "throttle": t_sum / n,
        "corner": c_sum / n,
        "ahead_corner": a_sum / n,
        "brake": b_sum / n,
        "stop_gap": g_sum / n,
    }


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _tune_record(raw: bytearray, b: int, cfg: AIDifficultyConfig) -> None:
    """Rewrite the driving parameters of the 260-byte AI record at offset `b` in place.

    Harder side (`throttle_floor` >= 0.85, `corner_scale` >= 1.0) reproduces the measured recipe exactly: throttle caps
    and rubber-band off (+0x74/+0x80/+0x84/+0x88 = 1.0, +0x78/+0x7C = +0xA8), corners x (+0xA8 only), braking distance
    (+0x50). +0x4C and +0xAC stay untouched there (E2/E4: no measurable effect). Easier side scales the throttle limits,
    +0x4C and the corner speeds down. +0x5C (stuck timer) is never touched.
    """

    def rd(off: int) -> float:
        return struct.unpack_from("<f", raw, b + off)[0]

    def wr(off: int, v: float) -> None:
        struct.pack_into("<f", raw, b + off, float(v))

    agg, brk, sgap, caut = rd(0x4C), rd(0x50), rd(0x64), rd(0x68)
    thr, c_ah1, c_ah2 = rd(0x74), rd(0x78), rd(0x7C)
    t_ah1, t_ah2, t_cap = rd(0x80), rd(0x84), rd(0x88)
    c_nrm, c_mul = rd(0xA8), rd(0xAC)

    scale_t = cfg.throttle_floor / 0.85 if cfg.throttle_floor < 0.85 else 1.0
    if cfg.throttle_floor < 0.85:
        new_thr = _clamp(thr * scale_t, 0.45, 1.0)
        new_cap = _clamp(t_cap * scale_t, 0.45, 1.0)
        new_agg = _clamp(agg * scale_t, 0.50, 1.0)
    else:
        new_thr = min(1.0, max(thr, cfg.throttle_floor))
        new_cap = min(1.0, max(t_cap, cfg.throttle_floor))
        new_agg = agg

    # A field is rewritten only when its factor differs from 1.0, so OEM values outside the clamp ranges stay as they are.
    new_c_nrm = _clamp(c_nrm * cfg.corner_scale, 0.65, 1.60) if cfg.corner_scale != 1.0 else c_nrm
    if cfg.corner_scale < 1.0:
        new_c_mul = _clamp(c_mul * (1.0 + (cfg.corner_scale - 1.0) * 0.85), 0.75, 1.65)
    else:
        new_c_mul = c_mul
    new_brk = _clamp(brk * cfg.brake_dist_mul, 1.0, 12.0) if cfg.brake_dist_mul != 1.0 else brk

    if cfg.disable_rubberband:
        new_c_ah1 = new_c_ah2 = new_c_nrm
        new_t_ah1 = new_t_ah2 = new_thr
    else:
        new_c_ah1 = _clamp(c_ah1 * cfg.corner_scale, 0.40, 1.40)
        new_c_ah2 = _clamp(c_ah2 * cfg.corner_scale, 0.35, 1.40)
        new_t_ah1 = _clamp(t_ah1 * scale_t, 0.40, 1.0)
        new_t_ah2 = _clamp(t_ah2 * scale_t, 0.35, 1.0)

    # Traffic aggression: less polite city-traffic braking in 31-car packs (no measurable pace effect, E4).
    ta = _clamp(cfg.traffic_aggression, 0.0, 1.0)
    new_sgap = max(0.18, sgap * (1.0 - 0.82 * ta)) if ta > 0.0 else sgap
    new_caut = max(0.10, caut * (1.0 - 0.78 * ta)) if ta > 0.0 else caut

    wr(0x4C, new_agg)
    wr(0x50, new_brk)
    wr(0x64, new_sgap)
    wr(0x68, new_caut)
    wr(0x74, new_thr)
    wr(0x78, new_c_ah1)
    wr(0x7C, new_c_ah2)
    wr(0x80, new_t_ah1)
    wr(0x84, new_t_ah2)
    wr(0x88, new_cap)
    wr(0xA8, new_c_nrm)
    wr(0xAC, new_c_mul)


def tune_class_ai_bytes(encrypted: bytes, cfg: AIDifficultyConfig) -> bytes:
    """Apply `cfg` to every record of an encrypted class_AI_<track>.bin and return the encrypted result."""
    raw = bytearray(xor_transform(encrypted))
    for i in range(len(raw) // RECORD_STRIDE):
        _tune_record(raw, i * RECORD_STRIDE, cfg)
    return xor_transform(bytes(raw))


def apply_ai_difficulty(game_root: Path, cfg: AIDifficultyConfig) -> int:
    """Apply AIDifficultyConfig across all 8 Data\\class_AI_*.bin files (always sourced from !Backup_oem)."""
    count = 0
    for track in AI_TRACKS:
        src = game_root / "!Backup_oem" / "Data" / f"class_AI_{track}.bin"
        dst = game_root / "Data" / f"class_AI_{track}.bin"
        if not src.exists():
            continue
        dst.write_bytes(tune_class_ai_bytes(src.read_bytes(), cfg))
        count += 1
    return count


def generate_all_ai_presets(game_root: Path) -> int:
    """Generate all 5 AI difficulty presets into Data\\AI_Presets\\<key>\\class_AI_<track>.bin for in-game switching."""
    total = 0
    for key, (_label, cfg) in PRESETS.items():
        out_dir = game_root / "Data" / "AI_Presets" / key
        out_dir.mkdir(parents=True, exist_ok=True)
        for track in AI_TRACKS:
            src = game_root / "!Backup_oem" / "Data" / f"class_AI_{track}.bin"
            dst = out_dir / f"class_AI_{track}.bin"
            if not src.exists():
                continue
            if key == "normal":
                shutil.copy2(src, dst)
            else:
                dst.write_bytes(tune_class_ai_bytes(src.read_bytes(), cfg))
            total += 1
    return total


def restore_ai_oem(game_root: Path) -> int:
    """Restore all 8 Data\\class_AI_*.bin files from !Backup_oem."""
    count = 0
    for track in AI_TRACKS:
        src = game_root / "!Backup_oem" / "Data" / f"class_AI_{track}.bin"
        dst = game_root / "Data" / f"class_AI_{track}.bin"
        if src.exists():
            shutil.copy2(src, dst)
            count += 1
    return count

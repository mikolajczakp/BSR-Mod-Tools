"""AI Difficulty Tuner for Big Scale Racing (Data\\class_AI_*.bin).

Each `class_AI_<track>.bin` is 16-byte XOR encrypted and contains 312 fixed 260-byte
AI driver records (13 classes x 24 drivers).

Verified float offsets inside each 260-byte AIParams record:
  +0x4C: throttle_aggression     (OEM ~0.85..0.91)
  +0x50: braking_distance        (OEM ~4.38..5.19; lower = later braking!)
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


PRESETS: dict[str, tuple[str, AIDifficultyConfig]] = {
    "easy": (
        "Łatwy (Relaks)",
        AIDifficultyConfig(throttle_floor=0.72, corner_scale=0.86, brake_dist_mul=1.18, disable_rubberband=False, traffic_aggression=0.0),
    ),
    "normal": (
        "Normalny (Oryginał OEM)",
        AIDifficultyConfig(throttle_floor=0.85, corner_scale=1.00, brake_dist_mul=1.00, disable_rubberband=False, traffic_aggression=0.0),
    ),
    "hard": (
        "Trudny (Wyzwanie)",
        AIDifficultyConfig(throttle_floor=0.95, corner_scale=1.08, brake_dist_mul=0.88, disable_rubberband=True, traffic_aggression=0.55),
    ),
    "expert": (
        "Ekspert (PRO AI)",
        AIDifficultyConfig(throttle_floor=1.00, corner_scale=1.14, brake_dist_mul=0.80, disable_rubberband=True, traffic_aggression=0.80),
    ),
    "nightmare": (
        "Koszmar (F1 Alien)",
        AIDifficultyConfig(throttle_floor=1.00, corner_scale=1.22, brake_dist_mul=0.70, disable_rubberband=True, traffic_aggression=0.95),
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


def apply_ai_difficulty(game_root: Path, cfg: AIDifficultyConfig) -> int:
    """Apply AIDifficultyConfig across all 8 Data\\class_AI_*.bin files (always sourced from !Backup_oem)."""
    count = 0
    for track in AI_TRACKS:
        src = game_root / "!Backup_oem" / "Data" / f"class_AI_{track}.bin"
        dst = game_root / "Data" / f"class_AI_{track}.bin"
        if not src.exists():
            continue
        raw = bytearray(xor_transform(src.read_bytes()))
        n = len(raw) // RECORD_STRIDE

        for i in range(n):
            b = i * RECORD_STRIDE
            agg = struct.unpack_from("<f", raw, b + 0x4C)[0]
            brk = struct.unpack_from("<f", raw, b + 0x50)[0]
            sgap = struct.unpack_from("<f", raw, b + 0x64)[0]
            caut = struct.unpack_from("<f", raw, b + 0x68)[0]
            thr = struct.unpack_from("<f", raw, b + 0x74)[0]
            c_ah1 = struct.unpack_from("<f", raw, b + 0x78)[0]
            c_ah2 = struct.unpack_from("<f", raw, b + 0x7C)[0]
            t_ah1 = struct.unpack_from("<f", raw, b + 0x80)[0]
            t_ah2 = struct.unpack_from("<f", raw, b + 0x84)[0]
            t_cap = struct.unpack_from("<f", raw, b + 0x88)[0]
            c_nrm = struct.unpack_from("<f", raw, b + 0xA8)[0]
            c_mul = struct.unpack_from("<f", raw, b + 0xAC)[0]

            # Throttle cap adjustment
            if cfg.throttle_floor < 0.85:
                scale_t = cfg.throttle_floor / 0.85
                new_thr = max(0.45, min(1.0, thr * scale_t))
                new_cap = max(0.45, min(1.0, t_cap * scale_t))
                new_agg = max(0.50, min(1.0, agg * scale_t))
            else:
                new_thr = min(1.0, max(thr, cfg.throttle_floor))
                new_cap = min(1.0, max(t_cap, cfg.throttle_floor))
                new_agg = min(1.0, max(agg, cfg.throttle_floor))

            # Cornering speed & braking
            new_c_nrm = max(0.65, min(1.50, c_nrm * cfg.corner_scale))
            new_c_mul = max(0.75, min(1.65, c_mul * (1.0 + (cfg.corner_scale - 1.0) * 0.85)))
            new_brk = max(2.20, min(8.00, brk * cfg.brake_dist_mul))

            # Rubber-banding (when AI is ahead of player)
            if cfg.disable_rubberband:
                new_c_ah1 = new_c_nrm
                new_c_ah2 = new_c_nrm
                new_t_ah1 = new_thr
                new_t_ah2 = new_thr
            else:
                new_c_ah1 = max(0.40, min(1.40, c_ah1 * cfg.corner_scale))
                new_c_ah2 = max(0.35, min(1.40, c_ah2 * cfg.corner_scale))
                scale_t = cfg.throttle_floor / 0.85 if cfg.throttle_floor < 0.85 else 1.0
                new_t_ah1 = max(0.40, min(1.0, t_ah1 * scale_t))
                new_t_ah2 = max(0.35, min(1.0, t_ah2 * scale_t))

            # Traffic aggression: reduce polite city-traffic braking in 31-car packs!
            # NOTE: NEVER touch +0x5C (stuck_timer_seconds, OEM ~2.09s) — lowering it makes AI
            # trigger reverse-unstuck mode during the race start countdown!
            ta = max(0.0, min(1.0, cfg.traffic_aggression))
            new_sgap = max(0.18, sgap * (1.0 - 0.82 * ta))
            new_caut = max(0.10, caut * (1.0 - 0.78 * ta))

            struct.pack_into("<f", raw, b + 0x4C, new_agg)
            struct.pack_into("<f", raw, b + 0x50, new_brk)
            struct.pack_into("<f", raw, b + 0x64, new_sgap)
            struct.pack_into("<f", raw, b + 0x68, new_caut)
            struct.pack_into("<f", raw, b + 0x74, new_thr)
            struct.pack_into("<f", raw, b + 0x78, new_c_ah1)
            struct.pack_into("<f", raw, b + 0x7C, new_c_ah2)
            struct.pack_into("<f", raw, b + 0x80, new_t_ah1)
            struct.pack_into("<f", raw, b + 0x84, new_t_ah2)
            struct.pack_into("<f", raw, b + 0x88, new_cap)
            struct.pack_into("<f", raw, b + 0xA8, new_c_nrm)
            struct.pack_into("<f", raw, b + 0xAC, new_c_mul)

        dst.write_bytes(xor_transform(bytes(raw)))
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
                total += 1
                continue
            raw = bytearray(xor_transform(src.read_bytes()))
            n = len(raw) // RECORD_STRIDE
            for i in range(n):
                b = i * RECORD_STRIDE
                agg = struct.unpack_from("<f", raw, b + 0x4C)[0]
                brk = struct.unpack_from("<f", raw, b + 0x50)[0]
                sgap = struct.unpack_from("<f", raw, b + 0x64)[0]
                caut = struct.unpack_from("<f", raw, b + 0x68)[0]
                thr = struct.unpack_from("<f", raw, b + 0x74)[0]
                c_ah1 = struct.unpack_from("<f", raw, b + 0x78)[0]
                c_ah2 = struct.unpack_from("<f", raw, b + 0x7C)[0]
                t_ah1 = struct.unpack_from("<f", raw, b + 0x80)[0]
                t_ah2 = struct.unpack_from("<f", raw, b + 0x84)[0]
                t_cap = struct.unpack_from("<f", raw, b + 0x88)[0]
                c_nrm = struct.unpack_from("<f", raw, b + 0xA8)[0]
                c_mul = struct.unpack_from("<f", raw, b + 0xAC)[0]

                if cfg.throttle_floor < 0.85:
                    scale_t = cfg.throttle_floor / 0.85
                    new_thr = max(0.45, min(1.0, thr * scale_t))
                    new_cap = max(0.45, min(1.0, t_cap * scale_t))
                    new_agg = max(0.50, min(1.0, agg * scale_t))
                else:
                    new_thr = min(1.0, max(thr, cfg.throttle_floor))
                    new_cap = min(1.0, max(t_cap, cfg.throttle_floor))
                    new_agg = min(1.0, max(agg, cfg.throttle_floor))

                new_c_nrm = max(0.65, min(1.50, c_nrm * cfg.corner_scale))
                new_c_mul = max(0.75, min(1.65, c_mul * (1.0 + (cfg.corner_scale - 1.0) * 0.85)))
                new_brk = max(2.20, min(8.00, brk * cfg.brake_dist_mul))

                if cfg.disable_rubberband:
                    new_c_ah1 = new_c_nrm
                    new_c_ah2 = new_c_nrm
                    new_t_ah1 = new_thr
                    new_t_ah2 = new_thr
                else:
                    new_c_ah1 = max(0.40, min(1.40, c_ah1 * cfg.corner_scale))
                    new_c_ah2 = max(0.35, min(1.40, c_ah2 * cfg.corner_scale))
                    scale_t = cfg.throttle_floor / 0.85 if cfg.throttle_floor < 0.85 else 1.0
                    new_t_ah1 = max(0.40, min(1.0, t_ah1 * scale_t))
                    new_t_ah2 = max(0.35, min(1.0, t_ah2 * scale_t))

                ta = max(0.0, min(1.0, cfg.traffic_aggression))
                new_sgap = max(0.18, sgap * (1.0 - 0.82 * ta))
                new_caut = max(0.10, caut * (1.0 - 0.78 * ta))

                struct.pack_into("<f", raw, b + 0x4C, new_agg)
                struct.pack_into("<f", raw, b + 0x50, new_brk)
                struct.pack_into("<f", raw, b + 0x64, new_sgap)
                struct.pack_into("<f", raw, b + 0x68, new_caut)
                struct.pack_into("<f", raw, b + 0x74, new_thr)
                struct.pack_into("<f", raw, b + 0x78, new_c_ah1)
                struct.pack_into("<f", raw, b + 0x7C, new_c_ah2)
                struct.pack_into("<f", raw, b + 0x80, new_t_ah1)
                struct.pack_into("<f", raw, b + 0x84, new_t_ah2)
                struct.pack_into("<f", raw, b + 0x88, new_cap)
                struct.pack_into("<f", raw, b + 0xA8, new_c_nrm)
                struct.pack_into("<f", raw, b + 0xAC, new_c_mul)

            dst.write_bytes(xor_transform(bytes(raw)))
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

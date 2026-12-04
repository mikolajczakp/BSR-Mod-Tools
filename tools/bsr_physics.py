"""Physics file (bamms_*_high.bin) reader/writer for Big Scale Racing."""

from dataclasses import dataclass
from pathlib import Path
import shutil
import struct

TRACKS = [
    "real80", "baanbreker", "de_sluis", "evmc",
    "KZS", "mach", "Velodrome", "Zwolle",
]

CAR_CLASSES = [
    "junior_std", "junior_hop",
    "skilled_std", "skilled_hop",
    "trained_std", "trained_hop",
    "expert_std", "expert_hop",
    "pro_std", "pro_hop",
    "formula", "Micro", "Monster",
]

# Byte offsets inside bamms_*_high.bin (21,944 bytes = 2,743 IEEE-754 doubles)
OFFSETS = {
    "CGRAV_Z":    (0x0238,),
    "M_CAR":      (0x04D8,),
    "M_TOTAL":    (0x0580,),
    "SPRL_FRONT": (0x0630,),
    "DMPI_FRONT": (0x0640,),
    "SPRL_REAR":  (0x0660,),
    "DMPI_REAR":  (0x0670,),
    "STEER_RAT":  (0x0888,),
    # Engine params have both parameter slot and pre-initialized runtime copy:
    "ENG_TC_MX":  (0x1820, 0x1CB0),
    "ENG_RP_MX":  (0x1828, 0x1CA8),
    "ENG_PW_RR":  (0x18C8,),
    "ENG_PW_FR":  (0x18E0,),
    "BRAKE_MAX":  (0x1DF8,),
    "BRAKE_FRN":  (0x1E10,),
    "CW_CAR":     (0x1E50,),
}


@dataclass
class CarPhysics:
    rpm_max: float
    torque_max: float
    mass_car: float
    brake_max: float
    gravity: float
    steer_ratio: float
    front_drive_pct: float  # 0 = RWD, 50 = 4x4, 100 = FWD
    drag_cw: float
    spring_front: float
    spring_rear: float


def bamms_path(game_root: Path, track: str, car_class: str, from_backup: bool = False) -> Path:
    base = (game_root / "!Backup_oem" / "Data" / "Cars") if from_backup else (game_root / "Data" / "Cars")
    return base / track / f"bamms_{car_class}_high.bin"


def _read_double(buf: bytes, offset: int) -> float:
    return struct.unpack_from("<d", buf, offset)[0]


def _write_double(buf: bytearray, offsets: tuple[int, ...], value: float) -> None:
    packed = struct.pack("<d", value)
    for off in offsets:
        buf[off:off + 8] = packed


def load_physics(path: Path) -> CarPhysics:
    data = path.read_bytes()
    return CarPhysics(
        rpm_max=_read_double(data, OFFSETS["ENG_RP_MX"][0]),
        torque_max=_read_double(data, OFFSETS["ENG_TC_MX"][0]),
        mass_car=_read_double(data, OFFSETS["M_CAR"][0]),
        brake_max=_read_double(data, OFFSETS["BRAKE_MAX"][0]),
        gravity=_read_double(data, OFFSETS["CGRAV_Z"][0]),
        steer_ratio=_read_double(data, OFFSETS["STEER_RAT"][0]),
        front_drive_pct=_read_double(data, OFFSETS["ENG_PW_FR"][0]) * 100.0,
        drag_cw=_read_double(data, OFFSETS["CW_CAR"][0]),
        spring_front=_read_double(data, OFFSETS["SPRL_FRONT"][0]),
        spring_rear=_read_double(data, OFFSETS["SPRL_REAR"][0]),
    )


def save_physics(path: Path, phys: CarPhysics) -> None:
    buf = bytearray(path.read_bytes())
    fr = max(0.0, min(1.0, phys.front_drive_pct / 100.0))
    rr = 1.0 - fr
    _write_double(buf, OFFSETS["ENG_RP_MX"], phys.rpm_max)
    _write_double(buf, OFFSETS["ENG_TC_MX"], phys.torque_max)
    _write_double(buf, OFFSETS["M_CAR"], phys.mass_car)
    _write_double(buf, OFFSETS["M_TOTAL"], phys.mass_car + 1.5)
    _write_double(buf, OFFSETS["BRAKE_MAX"], phys.brake_max)
    _write_double(buf, OFFSETS["CGRAV_Z"], phys.gravity)
    _write_double(buf, OFFSETS["STEER_RAT"], phys.steer_ratio)
    _write_double(buf, OFFSETS["ENG_PW_FR"], fr)
    _write_double(buf, OFFSETS["ENG_PW_RR"], rr)
    _write_double(buf, OFFSETS["CW_CAR"], phys.drag_cw)
    _write_double(buf, OFFSETS["SPRL_FRONT"], phys.spring_front)
    _write_double(buf, OFFSETS["SPRL_REAR"], phys.spring_rear)
    path.write_bytes(buf)


def restore_physics(game_root: Path, tracks: list[str], classes: list[str]) -> int:
    count = 0
    for t in tracks:
        for c in classes:
            src = bamms_path(game_root, t, c, from_backup=True)
            dst = bamms_path(game_root, t, c, from_backup=False)
            if src.exists():
                shutil.copy2(src, dst)
                count += 1
    return count

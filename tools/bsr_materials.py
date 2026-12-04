"""Surface & collision materials editor (Data/Materials.bin) for Big Scale Racing."""

from dataclasses import dataclass
from pathlib import Path
import shutil
import struct

from bsr_crypto import xor_transform

HEADER_SIZE = 12
RECORD_SIZE = 192


@dataclass
class SurfaceMaterial:
    index: int
    name: str
    stiffness: float    # +16
    damping: float      # +20
    roughness: float    # +24 (rolling resistance / bumpiness)
    friction_a: float   # +28
    friction_b: float   # +32
    rolling_drag: float # +36
    grip_mu: float      # +104 (surface grip multiplier)


def materials_path(game_root: Path, from_backup: bool = False) -> Path:
    if from_backup:
        return game_root / "!Backup_oem" / "Data" / "Materials.bin"
    return game_root / "Data" / "Materials.bin"


def load_materials(path: Path) -> tuple[bytes, bytearray, list[SurfaceMaterial]]:
    raw = path.read_bytes()
    header = raw[:HEADER_SIZE]
    payload = bytearray(xor_transform(raw, HEADER_SIZE)[HEADER_SIZE:])
    count = len(payload) // RECORD_SIZE
    items: list[SurfaceMaterial] = []
    for i in range(count):
        base = i * RECORD_SIZE
        name = payload[base:base + 16].split(b"\x00", 1)[0].decode("latin-1", errors="replace")
        stiff, damp, rough, fa, fb, rdrag = struct.unpack_from("<6f", payload, base + 16)
        grip_mu = struct.unpack_from("<f", payload, base + 104)[0]
        items.append(SurfaceMaterial(
            index=i,
            name=name,
            stiffness=stiff,
            damping=damp,
            roughness=rough,
            friction_a=fa,
            friction_b=fb,
            rolling_drag=rdrag,
            grip_mu=grip_mu,
        ))
    return header, payload, items


def save_materials(path: Path, header: bytes, payload: bytearray, items: list[SurfaceMaterial]) -> None:
    out_payload = bytearray(payload)
    for m in items:
        base = m.index * RECORD_SIZE
        struct.pack_into(
            "<6f", out_payload, base + 16,
            m.stiffness, m.damping, m.roughness,
            m.friction_a, m.friction_b, m.rolling_drag,
        )
        struct.pack_into("<f", out_payload, base + 104, m.grip_mu)
    full = bytearray(header) + out_payload
    enc = xor_transform(bytes(full), HEADER_SIZE)
    path.write_bytes(enc)


def restore_materials(game_root: Path) -> bool:
    src = materials_path(game_root, from_backup=True)
    dst = materials_path(game_root, from_backup=False)
    if src.exists():
        shutil.copy2(src, dst)
        return True
    return False

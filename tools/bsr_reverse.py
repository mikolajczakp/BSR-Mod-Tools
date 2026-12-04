"""Reverse Track generator for Big Scale Racing (*_meta.fso).

Reverses a track's direction cleanly in-place without changing file size:
  1. Reverses vertex order of all `m_meta_gridposXX` (rotates starting grid 180 deg)
  2. Reverses order of checkpoints 02..N (keeping checkpoint01 as start/finish)
     and flips each checkpoint's vertex order (reversing crossing normal 180 deg)
  3. Reverses vertex order of all AI racing lines (`m_meta_aiiXX`) and track
     borders (`m_meta_aislXX` / `m_meta_aisrXX`), swapping left/right border names.
"""

from pathlib import Path
import re
import shutil
import struct


def _parse_meta_fso(data: bytes) -> tuple[list[tuple[int, str]], list[tuple[int, int]]]:
    """Return (nodes[(node_off, name)], meshes[(v_start, nv)])."""
    # Find first node starting with m_meta_ or meta_
    m = re.search(rb"(?:m_meta_|meta_)[a-zA-Z0-9_]+\x00", data)
    if not m:
        raise ValueError("Could not find meta nodes in .fso")
    start = m.start()
    while start - 0x48 >= 0 and data[start - 0x48 - 1] == 0x01:
        start -= 0x48

    nodes: list[tuple[int, str]] = []
    off = start
    while off + 0x48 <= len(data):
        name = data[off:off + 24].split(b"\x00", 1)[0].decode("latin-1", errors="replace")
        if not name or not name[0].isalpha():
            break
        nodes.append((off, name))
        off += 0x48

    # Deterministic mesh walk: mesh 0 starts at off - 2, each mesh is 0x95 + nv*12 + 15 bytes
    moff = off - 2
    meshes: list[tuple[int, int]] = []
    for _ in range(len(nodes)):
        nv = struct.unpack_from("<I", data, moff + 0x61)[0]
        v_start = moff + 0x95
        meshes.append((v_start, nv))
        moff = moff + 0x95 + nv * 12 + 15

    return nodes, meshes


def _read_verts(buf: bytearray, v_start: int, nv: int) -> list[bytes]:
    return [bytes(buf[v_start + i * 12:v_start + (i + 1) * 12]) for i in range(nv)]


def _write_verts(buf: bytearray, v_start: int, verts: list[bytes]) -> None:
    for i, v in enumerate(verts):
        buf[v_start + i * 12:v_start + (i + 1) * 12] = v


def _flip_segment(verts: list[bytes]) -> list[bytes]:
    """Flip a 6-vertex BSR segment [A, A, p1, B, p2, B] -> [B, B, p2, A, p1, A]."""
    if len(verts) == 6:
        return [verts[3], verts[5], verts[4], verts[0], verts[2], verts[1]]
    return list(reversed(verts))


def reverse_track_meta(src_path: Path, dst_path: Path) -> dict[str, int]:
    """Generate a reversed *_meta.fso from an original backup."""
    buf = bytearray(src_path.read_bytes())
    nodes, meshes = _parse_meta_fso(bytes(buf))

    grid_slots: list[tuple[int, int, int]] = []  # (grid_num, v_start, nv)
    ai_count = 0
    checkpoints: list[tuple[int, int, int]] = []  # (cp_num, v_start, nv)

    for (node_off, name), (v_start, nv) in zip(nodes, meshes):
        low = name.lower()

        # 1. Starting grid positions -> collect to flip 180 deg and reverse order of 01..08
        if "gridpos" in low:
            m_num = re.search(r"gridpos(\d+)", low)
            if m_num:
                grid_slots.append((int(m_num.group(1)), v_start, nv))

        # 2. Regular lap checkpoints -> collect for order reversal + flip normal
        #    (skip Bonus/Prize checkpoints ending with 'p', e.g. m_meta_checkpoint12P!)
        elif "checkpoint" in low and not low.endswith("p"):
            m_num = re.search(r"checkpoint(\d+)$", low)
            if m_num:
                checkpoints.append((int(m_num.group(1)), v_start, nv))

        # 3. AI racing lines & borders -> reverse vertex order!
        elif any(k in low for k in ("_aii", "_aisl", "_aisr")):
            verts = _read_verts(buf, v_start, nv)
            verts.reverse()
            _write_verts(buf, v_start, verts)
            # Swap left/right border names so left becomes right in reverse
            if "_aisl" in low:
                idx = buf[node_off:node_off + 24].lower().find(b"_aisl")
                if idx != -1:
                    buf[node_off + idx + 4] = ord("r")
            elif "_aisr" in low:
                idx = buf[node_off:node_off + 24].lower().find(b"_aisr")
                if idx != -1:
                    buf[node_off + idx + 4] = ord("l")
            ai_count += 1

    # Reverse checkpoint 01's vertices in-place (keeps start/finish line, flips direction)
    # and swap vertices of checkpoint 02..N in reverse order (also flipping each!)
    # Flip all gridpos 180 deg AND reverse order of main grid 01..08
    # so Pole Position (01) is at the front of the reversed straight and player starts at the back!
    grid_slots.sort(key=lambda x: x[0])
    flipped_grid = [_flip_segment(_read_verts(buf, vs, nv)) for _, vs, nv in grid_slots]
    if len(flipped_grid) >= 8:
        flipped_grid[:8] = list(reversed(flipped_grid[:8]))
    for (_, vs, nv), vv in zip(grid_slots, flipped_grid):
        if len(vv) == nv:
            _write_verts(buf, vs, vv)

    # Reverse ALL regular lap checkpoints [cp01..cpN] -> [cpN..cp01], flip each normal,
    # and shift start/finish line 2 checkpoints further ahead along the reverse track!
    checkpoints.sort(key=lambda x: x[0])
    if checkpoints:
        flipped = [_flip_segment(_read_verts(buf, vs, nv)) for _, vs, nv in checkpoints]
        flipped.reverse()
        if len(flipped) > 2:
            flipped = flipped[2:] + flipped[:2]
        for (_, vs, nv), vv in zip(checkpoints, flipped):
            if len(vv) == nv:
                _write_verts(buf, vs, vv)

    dst_path.write_bytes(buf)
    return {
        "gridpos": len(grid_slots),
        "checkpoints": len(checkpoints),
        "ai_lines": ai_count,
    }


def is_track_reversed(game_root: Path, track: str) -> bool:
    src = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}_meta.fso"
    dst = game_root / "Data" / "Tracks" / f"{track}_meta.fso"
    if not src.exists() or not dst.exists():
        return False
    return src.read_bytes() != dst.read_bytes()


def restore_track_meta(game_root: Path, track: str) -> bool:
    src = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}_meta.fso"
    dst = game_root / "Data" / "Tracks" / f"{track}_meta.fso"
    if src.exists():
        shutil.copy2(src, dst)
        return True
    return False

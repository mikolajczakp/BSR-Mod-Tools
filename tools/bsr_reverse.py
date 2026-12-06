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


def expand_gridpos_to_32(meta_path: Path) -> int:
    """Expand a *_meta.fso from 24 gridpos up to 32 gridpos (gridpos25..32) natively."""
    data = bytearray(meta_path.read_bytes())
    nodes, meshes = _parse_meta_fso(bytes(data))
    existing = [n for _, n in nodes if "gridpos" in n.lower()]
    if len(existing) >= 32:
        return len(existing)

    # Find template node & mesh from the last existing gridpos (e.g. gridpos24)
    tmpl_idx = None
    prefix = "m_meta_gridpos"
    for i, (_off, name) in enumerate(nodes):
        if "gridpos" in name.lower():
            tmpl_idx = i
            if name.lower().startswith("meta_gridpos"):
                prefix = "meta_gridpos"
            else:
                prefix = "m_meta_gridpos"
    if tmpl_idx is None:
        raise ValueError("No gridpos found in .fso")

    n_old = len(nodes)
    add_count = 32 - len(existing)
    n_new = n_old + add_count

    # Locate exact section boundaries
    node_start = nodes[0][0]
    node_end = node_start + n_old * 0x48  # byte right after last node (inside mesh0 prefix: mesh0 starts at node_end - 2!)
    # Careful: in FSO, the 2-byte boundary between node table and mesh 0 is at `node_end - 2`?
    # Let's verify: last node ends at `node_end - 2` + 2 bytes of mesh0 start,
    # Wait: node stride is 0x48; last node starts at `node_start + (n_old-1)*0x48`.
    # Bytes +0x00..+0x45 of last node are the node, and bytes +0x46..+0x47 are the start of mesh 0!
    # Actually: between node i and node i+1, byte -1 of node i+1 is 0x01 (type tag).
    # So each node record is actually [0x01][name...][...][0x06 00 00 00 00 00 00 00] = 0x48 bytes starting at `node_start - 1`!
    node_rec_start = node_start - 1
    node_rec_end = node_rec_start + n_old * 0x48  # exact end of node table!

    # Mesh section: mesh 0 starts at `node_rec_end - 1`? Earlier `moff = off - 2` where `off = node_start + n_old*0x48 = node_rec_end + 1`, so `moff = node_rec_end - 1`!
    # Wait: let's compute exact mesh_end from our deterministic walk!
    moff = node_start + n_old * 0x48 - 2
    mesh_offsets = []
    for _ in range(n_old):
        nv = struct.unpack_from("<I", data, moff + 0x61)[0]
        next_m = moff + 0x95 + nv * 12 + 15
        mesh_offsets.append((moff, next_m))
        moff = next_m
    mesh_end = moff  # exact start of material entries (n_old * 24 bytes)!
    mat_end = mesh_end + n_old * 24

    # Extract templates
    tmpl_node_off = node_rec_start + tmpl_idx * 0x48
    tmpl_node = bytearray(data[tmpl_node_off:tmpl_node_off + 0x48])
    # Fix last node's trailing bytes if template was not last, or use node 0's trailer (06 00 00 00 00 00 00 00)
    # Note: the last node (index n_old-1) has 0x00 CD CD... in its last 6 bytes because mesh 0 follows it;
    # non-last nodes have `06 00 00 00 00 00 00 00` at +0x40..+0x47.
    # Let's copy `node[0]`'s bytes +0x40..+0x47 into the old last node, and put old last node's +0x40..+0x47 onto our new last node!
    old_last_off = node_rec_start + (n_old - 1) * 0x48
    old_last_tail = bytes(data[old_last_off + 0x40:old_last_off + 0x48])
    normal_tail = bytes(data[node_rec_start + 0x40:node_rec_start + 0x48])

    m_s, m_e = mesh_offsets[tmpl_idx]
    tmpl_mesh = bytes(data[m_s:m_e])  # 234 bytes for 6-vertex gridpos!
    tmpl_mat = bytes(data[mesh_end + tmpl_idx * 24:mesh_end + (tmpl_idx + 1) * 24])

    # Build new nodes, meshes, and material entries
    new_nodes = bytearray()
    new_meshes = bytearray()
    new_mats = bytearray()

    start_num = len(existing) + 1
    for k in range(add_count):
        new_id = n_old + k
        gnum = start_num + k
        nd = bytearray(tmpl_node)
        # Clear name area (+1..+25) and write new name
        for j in range(1, 25):
            nd[j] = 0
        nm_bytes = f"{prefix}{gnum:02d}".encode("ascii")
        nd[1:1 + len(nm_bytes)] = nm_bytes
        # Write new mesh_id at +0x38 and +0x3C (relative to node_rec_start, which is +0x37/+0x3B from name)
        struct.pack_into("<I", nd, 0x38, new_id)
        struct.pack_into("<I", nd, 0x3C, new_id)
        nd[0x40:0x48] = old_last_tail if (k == add_count - 1) else normal_tail
        new_nodes.extend(nd)
        new_meshes.extend(tmpl_mesh)
        new_mats.extend(tmpl_mat)

    # Patch old last node's tail to normal_tail
    data[old_last_off + 0x40:old_last_off + 0x48] = normal_tail

    # Update header num_nodes at 0x49
    struct.pack_into("<I", data, 0x49, n_new)

    # Update footer counts and section sizes before splicing!
    # Footer starts at mat_end; footer layout:
    # +0x05: uint32 n_nodes, +0x09: uint32 n_meshes
    # Last 16 bytes of file: node_sec_size, mesh_sec_size, mat_sec_size, footer_size
    struct.pack_into("<I", data, mat_end + 5, n_new)
    struct.pack_into("<I", data, mat_end + 9, n_new)
    node_sz, mesh_sz, mat_sz, foot_sz = struct.unpack_from("<4I", data, len(data) - 16)
    struct.pack_into(
        "<4I", data, len(data) - 16,
        node_sz + len(new_nodes),
        mesh_sz + len(new_meshes),
        mat_sz + len(new_mats),
        foot_sz,
    )

    # Splice in reverse offset order (mat_end, mesh_end, node_rec_end) so earlier offsets stay valid!
    out = bytearray(data)
    out[mat_end:mat_end] = new_mats
    out[mesh_end:mesh_end] = new_meshes
    out[node_rec_end:node_rec_end] = new_nodes

    meta_path.write_bytes(out)
    return 32


def restore_track_meta(game_root: Path, track: str) -> bool:
    src = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}_meta.fso"
    dst = game_root / "Data" / "Tracks" / f"{track}_meta.fso"
    if src.exists():
        shutil.copy2(src, dst)
        return True
    return False

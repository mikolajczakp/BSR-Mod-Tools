"""Reverse Track generator for Big Scale Racing (*_meta.fso).

Reverses a track's direction cleanly in-place without changing file size:
  1. Reverses vertex order of all `m_meta_gridposXX` (rotates starting grid 180 deg)
  2. Reverses order of checkpoints 02..N (keeping checkpoint01 as start/finish)
     and flips each checkpoint's vertex order (reversing crossing normal 180 deg)
  3. Reverses vertex order of all AI racing lines (`m_meta_aiiXX`) and track
     borders (`m_meta_aislXX` / `m_meta_aisrXX`), swapping left/right border names.
"""

from pathlib import Path
import math
import re
import shutil
import struct

from bsr_crypto import xor_transform

TRACKS = ("real80", "baanbreker", "de_sluis", "evmc", "KZS", "mach", "velodrome", "Zwolle")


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


def _reverse_bezier_spline(verts: list[bytes]) -> list[bytes]:
    """Reverse Vesc/3dsMax cubic Bezier triplets [Anchor, In, Out] -> [Anchor, Out, In]."""
    if len(verts) >= 3 and len(verts) % 3 == 0:
        out: list[bytes] = []
        for k in range(len(verts) - 3, -1, -3):
            out.append(verts[k])      # Anchor stays at index 0 of triplet
            out.append(verts[k + 2])  # old HandleOut becomes new HandleIn
            out.append(verts[k + 1])  # old HandleIn becomes new HandleOut
        return out
    return list(reversed(verts))


def _pack_seg6(ax: float, ay: float, az: float, bx: float, by: float, bz: float) -> list[bytes]:
    dx, dy, dz = bx - ax, by - ay, bz - az
    pts = [
        (ax, ay, az),
        (ax, ay, az),
        (ax + dx / 3.0, ay + dy / 3.0, az + dz / 3.0),
        (bx, by, bz),
        (ax + 2.0 * dx / 3.0, ay + 2.0 * dy / 3.0, az + 2.0 * dz / 3.0),
        (bx, by, bz),
    ]
    return [struct.pack("<3f", *p) for p in pts]


def reverse_track_meta(src_path: Path, dst_path: Path, update_bin: bool = True) -> dict[str, int]:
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

        # 3. AI racing lines & borders -> reverse Bezier triplets [Anchor, In, Out] -> [Anchor, Out, In]!
        elif any(k in low for k in ("_aii", "_aisl", "_aisr")):
            verts = _read_verts(buf, v_start, nv)
            verts = _reverse_bezier_spline(verts)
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

    # Keep checkpoint01 at the ACTUAL painted start/finish line (flipped 180 deg)
    # and reverse checkpoint02..N -> checkpointN..02 (each flipped 180 deg)!
    checkpoints.sort(key=lambda x: x[0])
    if checkpoints:
        flipped = [_flip_segment(_read_verts(buf, vs, nv)) for _, vs, nv in checkpoints]
        flipped = [flipped[0]] + list(reversed(flipped[1:]))
        for (_, vs, nv), vv in zip(checkpoints, flipped):
            if len(vv) == nv:
                _write_verts(buf, vs, vv)

    dst_path.write_bytes(buf)
    # Also reverse the minimap red checkpoint dots in <track>.bin (sizes S/M/L at 0x3A0/0x4A0/0x5A0)
    if update_bin and dst_path.name.endswith("_meta.fso"):
        src_bin = src_path.with_name(src_path.name.replace("_meta.fso", ".bin"))
        dst_bin = dst_path.with_name(dst_path.name.replace("_meta.fso", ".bin"))
        if src_bin.exists():
            reverse_track_bin_minimap_dots(src_bin, dst_bin, len(checkpoints))

    # Expand to 32 gridpos slots AND place a clean 32-car F1 grid right behind CP1!
    total_grid = expand_gridpos_to_32(dst_path)
    auto_place_grid_behind_cp1(dst_path)
    return {
        "gridpos": total_grid,
        "checkpoints": len(checkpoints),
        "ai_lines": ai_count,
    }


def reverse_track_bin_minimap_dots(src_bin: Path, dst_bin: Path, reg_cp_count: int) -> None:
    """Reverse minimap checkpoint dot order (dots[1..reg_cp-1]) in <track>.bin for all 3 minimap sizes."""
    raw = bytearray(xor_transform(src_bin.read_bytes()))
    n_dots = reg_cp_count - 1  # dot[0]=(0,0), dot[1..reg_cp-1] = CP2..CP_last
    if n_dots >= 2 and len(raw) >= 0x6A0:
        for table_off in (0x03A0, 0x04A0, 0x05A0):
            entries = [raw[table_off + i * 8:table_off + (i + 1) * 8] for i in range(1, n_dots + 1)]
            entries.reverse()
            for idx, entry in enumerate(entries, start=1):
                raw[table_off + idx * 8:table_off + (idx + 1) * 8] = entry
    dst_bin.write_bytes(xor_transform(bytes(raw)))


def auto_place_grid_behind_cp1(meta_path: Path, row_step: float = 1.6, col_off: float = 0.70) -> int:
    """Place all gridpos (up to 32) in a clean staggered 2-column F1 grid starting 2.2m behind CP1."""
    buf = bytearray(meta_path.read_bytes())
    nodes, meshes = _parse_meta_fso(bytes(buf))

    ai_raw: list[tuple[float, float, float]] = []
    cp1_pts: list[tuple[float, float, float]] = []
    grid_slots: list[tuple[int, int, int]] = []

    for (_off, name), (vs, nv) in zip(nodes, meshes):
        low = name.lower()
        if "_aii01" in low and not ai_raw:
            ai_raw = [struct.unpack_from("<3f", buf, vs + i * 12) for i in range(nv)]
        elif low.endswith("checkpoint01") and nv >= 4:
            cp1_pts = [struct.unpack_from("<3f", buf, vs + i * 12) for i in range(nv)]
        elif "gridpos" in low:
            m = re.search(r"gridpos(\d+)", low)
            if m and nv == 6:
                grid_slots.append((int(m.group(1)), vs, nv))

    if len(ai_raw) < 9 or len(cp1_pts) < 4 or not grid_slots:
        return len(grid_slots)

    anchors = ai_raw[0::3] if len(ai_raw) % 3 == 0 else ai_raw
    pts = [anchors[0]]
    for p in anchors[1:]:
        if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 0.05:
            pts.append(p)
    n_ai = len(pts)

    cx = (cp1_pts[0][0] + cp1_pts[3][0]) / 2.0
    cy = (cp1_pts[0][1] + cp1_pts[3][1]) / 2.0
    start_idx = min(range(n_ai), key=lambda i: math.hypot(pts[i][0] - cx, pts[i][1] - cy))

    def sample_back(dist_m: float) -> tuple[float, float, float, float, float]:
        rem = dist_m
        cur = start_idx
        for _ in range(n_ai * 2):
            prv = (cur - 1) % n_ai
            pc, pp = pts[cur], pts[prv]
            seg = math.hypot(pp[0] - pc[0], pp[1] - pc[1])
            if seg >= rem and seg > 1e-5:
                t = rem / seg
                x = pc[0] + (pp[0] - pc[0]) * t
                y = pc[1] + (pp[1] - pc[1]) * t
                z = pc[2] + (pp[2] - pc[2]) * t
                pa = pts[(cur + 2) % n_ai]
                pb = pts[(prv - 2) % n_ai]
                tx, ty = pa[0] - pb[0], pa[1] - pb[1]
                tl = math.hypot(tx, ty) or 1.0
                return x, y, z, tx / tl, ty / tl
            rem -= seg
            cur = prv
        p0 = pts[start_idx]
        return p0[0], p0[1], p0[2], 1.0, 0.0

    grid_slots.sort(key=lambda g: g[0])
    half_len = 0.41
    for idx, (_gnum, vs, _nv) in enumerate(grid_slots):
        dist = 2.2 + idx * (row_step * 0.68)
        side = -col_off if (idx % 2 == 0) else col_off
        x, y, z, tx, ty = sample_back(dist)
        mx = x + ty * side
        my = y - tx * side
        dx = tx * half_len
        dy = ty * half_len
        _write_verts(buf, vs, _pack_seg6(mx - dx, my - dy, z, mx + dx, my + dy, z))

    meta_path.write_bytes(buf)
    return len(grid_slots)


def get_track_meta_info(game_root: Path, track: str) -> tuple[bool, int]:
    """Return (is_reversed_direction, num_gridpos) by checking actual AI spline direction."""
    src = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}_meta.fso"
    dst = game_root / "Data" / "Tracks" / f"{track}_meta.fso"
    if not dst.exists():
        return False, 0
    dst_bytes = dst.read_bytes()
    d_nodes, d_meshes = _parse_meta_fso(dst_bytes)
    num_grid = sum(1 for _, n in d_nodes if "gridpos" in n.lower())
    if not src.exists():
        return False, num_grid
    src_bytes = src.read_bytes()
    if src_bytes == dst_bytes:
        return False, num_grid
    # Compare CP1 orientation vector (p3 - p0) against OEM to detect Reverse even when CP1 stays in place!
    s_nodes, s_meshes = _parse_meta_fso(src_bytes)
    s_cp1 = next(((vs, nv) for (_, n), (vs, nv) in zip(s_nodes, s_meshes) if n.lower().endswith("checkpoint01")), None)
    d_cp1 = next(((vs, nv) for (_, n), (vs, nv) in zip(d_nodes, d_meshes) if n.lower().endswith("checkpoint01")), None)
    if s_cp1 and d_cp1 and s_cp1[1] >= 4 and d_cp1[1] >= 4:
        sp0 = struct.unpack_from("<3f", src_bytes, s_cp1[0])
        sp3 = struct.unpack_from("<3f", src_bytes, s_cp1[0] + 3 * 12)
        dp0 = struct.unpack_from("<3f", dst_bytes, d_cp1[0])
        dp3 = struct.unpack_from("<3f", dst_bytes, d_cp1[0] + 3 * 12)
        dot = (sp3[0] - sp0[0]) * (dp3[0] - dp0[0]) + (sp3[1] - sp0[1]) * (dp3[1] - dp0[1])
        if dot < 0.0:
            return True, num_grid
    return False, num_grid


def is_track_reversed(game_root: Path, track: str) -> bool:
    rev, _ = get_track_meta_info(game_root, track)
    return rev


def _cp1_vector(data: bytes) -> tuple[float, float] | None:
    """XY vector (p3 - p0) of Checkpoint01 in a meta .fso, or None when the node is missing."""
    nodes, meshes = _parse_meta_fso(data)
    cp1 = next(((vs, nv) for (_, n), (vs, nv) in zip(nodes, meshes) if n.lower().endswith("checkpoint01")), None)
    if not cp1 or cp1[1] < 4:
        return None
    p0 = struct.unpack_from("<3f", data, cp1[0])
    p3 = struct.unpack_from("<3f", data, cp1[0] + 3 * 12)
    return p3[0] - p0[0], p3[1] - p0[1]


def get_track_pair_info(game_root: Path, track: str) -> dict[str, int | bool]:
    """Status of the permanent files the in-game DIRECTION option loads (read-only).

    Returns {"normal_grid": n, "rev_grid": n, "rev_flipped": bool}. A grid count of 0 means the file is
    missing or unreadable; `rev_flipped` is True when the Checkpoint01 direction of `<track>_meta_rev.fso`
    is opposite to the OEM (or, without a backup, the normal) file.
    """
    tracks_dir = game_root / "Data" / "Tracks"
    normal = tracks_dir / f"{track}_meta.fso"
    rev = tracks_dir / f"{track}_meta_rev.fso"
    info: dict[str, int | bool] = {"normal_grid": 0, "rev_grid": 0, "rev_flipped": False}
    blobs: dict[str, bytes] = {}
    for key, path in (("normal", normal), ("rev", rev)):
        if not path.exists():
            continue
        try:
            data = path.read_bytes()
            nodes, _meshes = _parse_meta_fso(data)
        except Exception:
            continue
        blobs[key] = data
        info[f"{key}_grid"] = sum(1 for _, n in nodes if "gridpos" in n.lower())
    if "rev" in blobs:
        oem = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}_meta.fso"
        ref = oem.read_bytes() if oem.exists() else blobs.get("normal")
        if ref is not None:
            v_ref, v_rev = _cp1_vector(ref), _cp1_vector(blobs["rev"])
            if v_ref and v_rev:
                info["rev_flipped"] = (v_ref[0] * v_rev[0] + v_ref[1] * v_rev[1]) < 0.0
    return info


def prepare_normal_track_32(game_root: Path, track: str) -> int:
    """Restore normal track (.fso + .bin minimap dots) from !Backup_oem AND expand + align 32 grid slots."""
    src = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}_meta.fso"
    dst = game_root / "Data" / "Tracks" / f"{track}_meta.fso"
    if not src.exists():
        return 0
    shutil.copy2(src, dst)
    src_bin = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}.bin"
    dst_bin = game_root / "Data" / "Tracks" / f"{track}.bin"
    if src_bin.exists():
        shutil.copy2(src_bin, dst_bin)
    total = expand_gridpos_to_32(dst)
    auto_place_grid_behind_cp1(dst)
    return total


def expand_gridpos_to_32(meta_path: Path) -> int:
    """Expand a *_meta.fso from 24 gridpos up to 32 gridpos (gridpos25..32) using exact footer section sizes."""
    data = bytearray(meta_path.read_bytes())
    nodes, _meshes = _parse_meta_fso(bytes(data))
    existing = [n for _, n in nodes if "gridpos" in n.lower()]
    if len(existing) >= 32:
        return len(existing)

    tmpl_idx = None
    prefix = "m_meta_gridpos"
    for i, (_off, name) in enumerate(nodes):
        if "gridpos" in name.lower():
            tmpl_idx = i
            prefix = "meta_gridpos" if name.lower().startswith("meta_gridpos") else "m_meta_gridpos"
    if tmpl_idx is None:
        raise ValueError("No gridpos found in .fso")

    n_old = len(nodes)
    add_count = 32 - len(existing)
    n_new = n_old + add_count

    # Exact section boundaries from the file's own 16-byte footer [node_sz, mesh_sz, mat_sz, foot_sz]
    node_sz, mesh_sz, mat_sz, foot_sz = struct.unpack_from("<4I", data, len(data) - 16)
    foot_start = len(data) - 16 - foot_sz
    mat_start  = foot_start - mat_sz
    mesh_start = mat_start - mesh_sz

    # Node table: 0x48 bytes per node, ending exactly at mesh_start!
    # Note: node[i] spans [mesh_start - (n_old - i)*0x48 .. mesh_start - (n_old - i - 1)*0x48]
    # Wait: node 0's name starts at `nodes[0][0]` = 0x56, and 0x56 + 63*0x48 = 0x120E,
    # whereas mesh_start = 0x1205 (9 bytes earlier = node[0] starts at 0x4D: 06 00 00 00 00 00 00 00 01 <name> ...)!
    node_rec_start = mesh_start - n_old * 0x48
    tmpl_node_off = node_rec_start + tmpl_idx * 0x48
    tmpl_node = bytes(data[tmpl_node_off:tmpl_node_off + 0x48])

    # Walk exact mesh boundaries starting at mesh_start (each mesh starts with EE EE EE EE CD CD CD CD 01 00 CD CD)
    moff = mesh_start
    mesh_offsets = []
    for _ in range(n_old):
        # nv is at moff + 0x68 (since previous moff was 7 bytes later at 0x120C, 0x120C+0x61 = 0x126D = 0x1205+0x68!)
        nv = struct.unpack_from("<I", data, moff + 0x68)[0]
        next_m = moff + 0x9C + nv * 12 + 8  # exact stride: 0x9C + nv*12 + 8 == 0x95 + nv*12 + 15!
        mesh_offsets.append((moff, next_m))
        moff = next_m
    if moff != mat_start:
        raise ValueError(f"Mesh walk mismatch: 0x{moff:X} != mat_start 0x{mat_start:X}")

    m_s, m_e = mesh_offsets[tmpl_idx]
    tmpl_mesh = bytes(data[m_s:m_e])

    # Walk exact variable-length material records (16-byte header + null-terminated name,
    # e.g. 24 B for "default\0" on most tracks, 20 B for "mmm\0" on KZS and mixed on Zwolle!)
    mat_recs: list[bytes] = []
    mp = mat_start
    while mp < foot_start:
        z = data.index(b"\x00", mp + 16)
        mat_recs.append(bytes(data[mp:z + 1]))
        mp = z + 1
    if mp != foot_start or len(mat_recs) != n_old:
        raise ValueError(f"Material table mismatch: walked {len(mat_recs)} recs (expected {n_old}), end 0x{mp:X} != 0x{foot_start:X}")
    tmpl_mat = mat_recs[tmpl_idx]

    # Name inside each 0x48 node record (starting at node_rec_start + i*0x48) is at offset +9 (0x56 - 0x4D = 9)
    name_rel = nodes[tmpl_idx][0] - tmpl_node_off
    # Mesh IDs (two uint32s == tmpl_idx) inside node record:
    id_rel = name_rel + 0x37  # verified: 0x5AE + 0x37 = 0x5E5 -> 0x13 (19)

    new_nodes = bytearray()
    new_meshes = bytearray()
    new_mats = bytearray()

    start_num = len(existing) + 1
    for k in range(add_count):
        new_id = n_old + k
        gnum = start_num + k
        nd = bytearray(tmpl_node)
        for j in range(name_rel, name_rel + 20):
            nd[j] = 0
        nm_bytes = f"{prefix}{gnum:02d}".encode("ascii")
        nd[name_rel:name_rel + len(nm_bytes)] = nm_bytes
        struct.pack_into("<I", nd, id_rel, new_id)
        struct.pack_into("<I", nd, id_rel + 4, new_id)
        new_nodes.extend(nd)
        new_meshes.extend(tmpl_mesh)
        new_mats.extend(tmpl_mat)

    # Update header num_nodes at 0x49 AND 16-byte footer section sizes (leaving footer floats untouched!)
    struct.pack_into("<I", data, 0x49, n_new)
    struct.pack_into(
        "<4I", data, len(data) - 16,
        node_sz + len(new_nodes),
        mesh_sz + len(new_meshes),
        mat_sz + len(new_mats),
        foot_sz,
    )

    # Splice cleanly at exact section ends (reverse order so offsets stay valid)
    out = bytearray(data)
    out[foot_start:foot_start] = new_mats
    out[mat_start:mat_start] = new_meshes
    out[mesh_start:mesh_start] = new_nodes

    meta_path.write_bytes(out)
    return 32


def build_permanent_reverse_tracks(game_root: Path) -> list[tuple[str, int, int]]:
    """Build permanent 32-slot normal (*_meta.fso) and reversed (*_meta_rev.fso) files for all 8 tracks.

    Restores clean OEM Data\\Tracks\\<track>.bin (minimap red dots are flipped live in memory by bamms.dll!).
    """
    results: list[tuple[str, int, int]] = []
    tracks_dir = game_root / "Data" / "Tracks"
    for track in TRACKS:
        oem_meta = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}_meta.fso"
        oem_bin = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}.bin"
        if not oem_meta.exists():
            continue
        # 1. Build clean 32-slot reversed track -> <track>_meta_rev.fso
        rev_dst = tracks_dir / f"{track}_meta_rev.fso"
        reverse_track_meta(oem_meta, rev_dst, update_bin=False)
        rev_n = sum(1 for _, nm in _parse_meta_fso(rev_dst.read_bytes())[0] if "gridpos" in nm.lower())

        # 2. Build clean 32-slot normal track -> <track>_meta.fso & restore OEM <track>.bin
        norm_n = prepare_normal_track_32(game_root, track)
        if oem_bin.exists():
            shutil.copy2(oem_bin, tracks_dir / f"{track}.bin")
        results.append((track, norm_n, rev_n))
    return results


def restore_track_meta(game_root: Path, track: str) -> bool:
    src = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}_meta.fso"
    dst = game_root / "Data" / "Tracks" / f"{track}_meta.fso"
    src_bin = game_root / "!Backup_oem" / "Data" / "Tracks" / f"{track}.bin"
    dst_bin = game_root / "Data" / "Tracks" / f"{track}.bin"
    if src_bin.exists():
        shutil.copy2(src_bin, dst_bin)
    if src.exists():
        shutil.copy2(src, dst)
        return True
    return False

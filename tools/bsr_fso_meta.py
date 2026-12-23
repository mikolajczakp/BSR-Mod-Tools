"""Container of a track's meta file (Data\\Tracks\\<track>_meta.fso, header `FSO_Database`).

The file is a sequence of sections, all sizes are repeated in the 16 byte tail:

    prefix | node table (n * 0x48) | meshes | materials | footer | tail <4I node_sz, mesh_sz, mat_sz, foot_sz>

* `n` (number of nodes) is the u32 at offset 0x49.
* A node record is 0x48 bytes: the name (24 bytes, zero padded) at +9 and the index of its mesh and of its material
  (two equal u32) at +0x40 / +0x44. Node `i` owns mesh `i` and material `i`.
* A mesh is a 0x9C byte header, `nv` vertices of 3 x f32, and 8 trailing bytes; `nv` is the u32 at +0x68 of the header.
* A material record is 16 bytes plus the material name and its zero byte (variable length).

`MetaFso.parse(data).serialize()` gives back the identical bytes (`selftest`). Nodes can be cloned, removed and moved
around; the indices and all sizes are rewritten. Changing the vertex count of an existing mesh is not supported (other
header fields may depend on it; the editor resamples a line to the vertex count of the template instead).
"""

from __future__ import annotations

import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

NODE_SIZE = 0x48
NAME_REL = 9
NAME_LEN = 24
ID_REL = NAME_REL + 0x37
MESH_HEADER = 0x9C
MESH_TRAILER = 8
NV_REL = 0x68
NUM_NODES_OFFSET = 0x49

Vec3 = tuple[float, float, float]


def node_name(node: bytes | bytearray) -> str:
    raw = bytes(node[NAME_REL:NAME_REL + NAME_LEN]).split(b"\x00", 1)[0]
    return raw.decode("latin-1", errors="replace")


def classify(name: str) -> tuple[str, int, bool]:
    """(kind, number, is_bonus). kind: grid, gate, ai_line, ai_left, ai_right or other."""
    low = name.lower()
    m = re.search(r"gridpos(\d+)$", low)
    if m:
        return "grid", int(m.group(1)), False
    m = re.search(r"checkpoint(\d+)(p?)$", low)
    if m:
        return "gate", int(m.group(1)), m.group(2) == "p"
    m = re.search(r"_aii(\d+)$", low)
    if m:
        return "ai_line", int(m.group(1)), False
    m = re.search(r"_aisl(\d+)$", low)
    if m:
        return "ai_left", int(m.group(1)), False
    m = re.search(r"_aisr(\d+)$", low)
    if m:
        return "ai_right", int(m.group(1)), False
    return "other", 0, False


def mesh_with_points(mesh: bytes, pts: list[Vec3]) -> bytes:
    """A copy of a mesh record with new vertices. `nv` (+0x68 of the header) and the trailer word (u16 at +2 of the 8
    trailing bytes, `nv // 3`: the number of Bezier knots) follow the new count; the other header words (stale addresses
    of the exporting program) are kept."""
    hdr = bytearray(mesh[:MESH_HEADER])
    struct.pack_into("<I", hdr, NV_REL, len(pts))
    trailer = bytearray(mesh[-MESH_TRAILER:])
    struct.pack_into("<H", trailer, 2, len(pts) // 3)
    body = b"".join(struct.pack("<3f", *p) for p in pts)
    return bytes(hdr) + body + bytes(trailer)


@dataclass
class MetaFso:
    prefix: bytes
    nodes: list[bytearray]
    meshes: list[bytes]
    mats: list[bytes]
    footer: bytes
    node_sz: int
    orig_n: int = 0
    notes: list[str] = field(default_factory=list)

    # --- reading ------------------------------------------------------------------------------------------------------

    @classmethod
    def parse(cls, data: bytes) -> "MetaFso":
        if len(data) < 0x60:
            raise ValueError("file too short")
        node_sz, mesh_sz, mat_sz, foot_sz = struct.unpack_from("<4I", data, len(data) - 16)
        foot_start = len(data) - 16 - foot_sz
        mat_start = foot_start - mat_sz
        mesh_start = mat_start - mesh_sz
        n = struct.unpack_from("<I", data, NUM_NODES_OFFSET)[0]
        if not (0 < n < 5000) or mesh_start < n * NODE_SIZE:
            raise ValueError(f"implausible node count {n} or section sizes")
        node_start = mesh_start - n * NODE_SIZE
        notes: list[str] = []
        if node_sz != n * NODE_SIZE:
            notes.append(f"node section size {node_sz} != n*0x48 ({n * NODE_SIZE})")
        nodes = [bytearray(data[node_start + i * NODE_SIZE:node_start + (i + 1) * NODE_SIZE]) for i in range(n)]
        meshes: list[bytes] = []
        moff = mesh_start
        for i in range(n):
            nv = struct.unpack_from("<I", data, moff + NV_REL)[0]
            size = MESH_HEADER + nv * 12 + MESH_TRAILER
            if moff + size > mat_start:
                raise ValueError(f"mesh {i} runs past the mesh section")
            meshes.append(bytes(data[moff:moff + size]))
            moff += size
        if moff != mat_start:
            raise ValueError(f"mesh walk ended at 0x{moff:X}, expected 0x{mat_start:X}")
        mats: list[bytes] = []
        mp = mat_start
        while mp < foot_start:
            z = data.index(b"\x00", mp + 16)
            mats.append(bytes(data[mp:z + 1]))
            mp = z + 1
        if mp != foot_start or len(mats) != n:
            raise ValueError(f"material walk: {len(mats)} records (expected {n}), end 0x{mp:X} vs 0x{foot_start:X}")
        for i, nd in enumerate(nodes):
            a, b = struct.unpack_from("<2I", nd, ID_REL)
            if a != i or b != i:
                notes.append(f"node {i} ({node_name(nd)}) has ids {a},{b}")
        return cls(bytes(data[:node_start]), nodes, meshes, mats, bytes(data[foot_start:foot_start + foot_sz]), node_sz, n, notes)

    @classmethod
    def load(cls, path: Path) -> "MetaFso":
        return cls.parse(Path(path).read_bytes())

    # --- writing ------------------------------------------------------------------------------------------------------

    def serialize(self) -> bytes:
        n = len(self.nodes)
        if not (len(self.meshes) == len(self.mats) == n):
            raise ValueError("nodes, meshes and materials must have the same length")
        nodes = []
        for i, nd in enumerate(self.nodes):
            nd = bytearray(nd)
            struct.pack_into("<2I", nd, ID_REL, i, i)
            nodes.append(bytes(nd))
        prefix = bytearray(self.prefix)
        struct.pack_into("<I", prefix, NUM_NODES_OFFSET, n)
        node_blob = b"".join(nodes)
        mesh_blob = b"".join(self.meshes)
        mat_blob = b"".join(self.mats)
        # The tail's node size grows with the node table (the same rule `expand_gridpos_to_32` applies).
        node_sz = self.node_sz + (n - self.orig_n) * NODE_SIZE
        tail = struct.pack("<4I", node_sz, len(mesh_blob), len(mat_blob), len(self.footer))
        return bytes(prefix) + node_blob + mesh_blob + mat_blob + self.footer + tail

    # --- nodes --------------------------------------------------------------------------------------------------------

    def names(self) -> list[str]:
        return [node_name(nd) for nd in self.nodes]

    def find(self, kind: str) -> list[int]:
        """Indices of the nodes of a kind, sorted by their number."""
        found = [(classify(node_name(nd))[1], i) for i, nd in enumerate(self.nodes) if classify(node_name(nd))[0] == kind]
        return [i for _, i in sorted(found)]

    def nv(self, i: int) -> int:
        return struct.unpack_from("<I", self.meshes[i], NV_REL)[0]

    def verts(self, i: int) -> list[Vec3]:
        m = self.meshes[i]
        return [struct.unpack_from("<3f", m, MESH_HEADER + k * 12) for k in range(self.nv(i))]

    def set_verts(self, i: int, pts: list[Vec3]) -> None:
        if len(pts) != self.nv(i):
            raise ValueError(f"mesh {i} has {self.nv(i)} vertices, got {len(pts)}")
        m = bytearray(self.meshes[i])
        for k, p in enumerate(pts):
            struct.pack_into("<3f", m, MESH_HEADER + k * 12, *p)
        self.meshes[i] = bytes(m)

    def set_points(self, i: int, pts: list[Vec3]) -> None:
        """Replaces the vertices of mesh `i` by any number of points (see `mesh_with_points`)."""
        self.meshes[i] = mesh_with_points(self.meshes[i], pts)

    def trailer_rule_holds(self, i: int) -> bool:
        return struct.unpack_from("<H", self.meshes[i], len(self.meshes[i]) - MESH_TRAILER + 2)[0] == self.nv(i) // 3

    def set_name(self, i: int, name: str) -> None:
        raw = name.encode("ascii")
        if len(raw) >= NAME_LEN:
            raise ValueError("node name too long")
        nd = self.nodes[i]
        nd[NAME_REL:NAME_REL + NAME_LEN] = raw + b"\x00" * (NAME_LEN - len(raw))

    def clone(self, i: int, name: str) -> int:
        """Appends a copy of node `i` (with its mesh and material) under a new name; returns its index."""
        self.nodes.append(bytearray(self.nodes[i]))
        self.meshes.append(self.meshes[i])
        self.mats.append(self.mats[i])
        j = len(self.nodes) - 1
        self.set_name(j, name)
        return j

    def remove(self, indices: list[int]) -> None:
        drop = set(indices)
        keep = [i for i in range(len(self.nodes)) if i not in drop]
        self.nodes = [self.nodes[i] for i in keep]
        self.meshes = [self.meshes[i] for i in keep]
        self.mats = [self.mats[i] for i in keep]


# --- report and self test -------------------------------------------------------------------------------------------------


def describe(meta: MetaFso, title: str) -> str:
    lines = [f"== {title}: {len(meta.nodes)} nodes, prefix {len(meta.prefix)} B, footer {len(meta.footer)} B"]
    for note in meta.notes:
        lines.append(f"   note: {note}")
    counts: dict[str, int] = {}
    for i, nd in enumerate(meta.nodes):
        name = node_name(nd)
        kind, num, bonus = classify(name)
        counts[kind] = counts.get(kind, 0) + 1
        pts = meta.verts(i)
        first = pts[0] if pts else (0, 0, 0)
        last = pts[-1] if pts else (0, 0, 0)
        mat = meta.mats[i][16:-1].decode("latin-1", errors="replace")
        flag = nd[NAME_REL + NAME_LEN:NAME_REL + NAME_LEN + 8].hex()
        lines.append(
            f"   {i:3d} {name:<26} {kind:<8} nv={len(pts):<4} mat={mat:<8} flags={flag} first=({first[0]:.2f},{first[1]:.2f},{first[2]:.2f}) last=({last[0]:.2f},{last[1]:.2f},{last[2]:.2f})"
        )
    lines.append("   kinds: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return "\n".join(lines)


def header_words(meta: MetaFso, i: int) -> list[int]:
    return list(struct.unpack_from(f"<{MESH_HEADER // 4}I", meta.meshes[i], 0))


def nv_dependent_words(meta: MetaFso) -> str:
    """Which words of the mesh header differ between meshes of the same kind (and whether they follow `nv`)."""
    by_kind: dict[str, list[int]] = {}
    for i, nd in enumerate(meta.nodes):
        by_kind.setdefault(classify(node_name(nd))[0], []).append(i)
    out = []
    for kind, idx in sorted(by_kind.items()):
        words = [header_words(meta, i) for i in idx]
        varying = [w for w in range(MESH_HEADER // 4) if len({ws[w] for ws in words}) > 1]
        detail = []
        for w in varying[:12]:
            follow = all(ws[w] in (ws[NV_REL // 4], ws[NV_REL // 4] * 12, ws[NV_REL // 4] * 3, ws[NV_REL // 4] // 3) for ws in words)
            detail.append(f"word {w} (+0x{w * 4:X}){' follows nv' if follow else ''}")
        out.append(f"   {kind}: {len(idx)} meshes, header words that differ: {', '.join(detail) if detail else 'none'}")
    return "\n".join(out)


def selftest(game_root: Path, report: Path | None = None) -> bool:
    tracks = ("real80", "baanbreker", "de_sluis", "evmc", "KZS", "mach", "velodrome", "Zwolle")
    ok = True
    parts: list[str] = []
    for source in ("!Backup_oem", ""):
        base = game_root / source / "Data" / "Tracks" if source else game_root / "Data" / "Tracks"
        for track in tracks:
            for suffix in ("_meta.fso", "_meta_rev.fso"):
                path = base / f"{track}{suffix}"
                if not path.exists():
                    continue
                label = f"{source or 'Data'}\\{track}{suffix}"
                data = path.read_bytes()
                try:
                    meta = MetaFso.parse(data)
                    same = meta.serialize() == data
                except Exception as exc:  # noqa: BLE001 - the self test reports every failure
                    parts.append(f"FAIL {label}: {exc}")
                    ok = False
                    continue
                bad_trailer = [node_name(meta.nodes[i]) for i in range(len(meta.nodes)) if not meta.trailer_rule_holds(i)]
                other_trailer = {meta.meshes[i][-MESH_TRAILER:][:2] + meta.meshes[i][-MESH_TRAILER:][4:] for i in range(len(meta.nodes))}
                # mutation test: a new vertex count must survive serialize + parse
                probe = MetaFso.parse(data)
                ai = probe.find("ai_line")
                mutated = True
                if ai:
                    pts = probe.verts(ai[0])
                    probe.set_points(ai[0], pts[:150] if len(pts) > 150 else pts + pts[-3:])
                    again = MetaFso.parse(probe.serialize())
                    mutated = again.nv(ai[0]) == probe.nv(ai[0]) and again.trailer_rule_holds(ai[0]) and again.serialize() == probe.serialize()
                parts.append(
                    f"{'ok  ' if same else 'DIFF'} {label}: {len(meta.nodes)} nodes, round trip {'identical' if same else 'DIFFERENT'}, "
                    f"trailer rule {'holds' if not bad_trailer else 'BROKEN for ' + ','.join(bad_trailer[:4])}, other trailer bytes {sorted(t.hex() for t in other_trailer)}, "
                    f"new vertex count {'ok' if mutated else 'FAILED'}"
                )
                ok = ok and same and not bad_trailer and mutated
                if source == "!Backup_oem" and suffix == "_meta.fso":
                    parts.append(describe(meta, label))
                    parts.append(nv_dependent_words(meta))
    text = "\n".join(parts)
    if report:
        report.write_text(text, encoding="utf-8")
    return ok


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    print("SELFTEST", "PASS" if selftest(root, out) else "FAIL")

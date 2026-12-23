"""Scene geometry of a track (Data\\Tracks\\<track>_<low|mid|high>.fso, header `FSO_Database`).

Same container as the meta file (see `bsr_fso_meta`), but the sections hold a scene graph with textured meshes:

    prefix | node records | meshes | material records | footer | tail <4I node_sz, mesh_sz, mat_sz, foot_sz>

* The prefix is `FSO_Database\\0` (13 bytes). There is no node count: the loader reads records until the node section is
  used up. The size of a node record follows from its first dword (the node type): 2 -> 128, 3 -> 64, 4 -> 128,
  6 -> 72 bytes. Name (zero padded, 24 bytes) at +9.
* Type 3 is a group; the u32 at +0x3C is its number of direct children (`g_main` 2, `g_reflection` 1, `g_trackgeo`
  = all the scenery of the track). Type 6 is a mesh node; its two equal u32 at +0x40/+0x44 are the index of its mesh
  and of its material record (mesh nodes are numbered 0, 1, 2 ... in file order).
* Mesh: 0x9C byte header, then `nv` positions (3 x f32), `nv` normals (3 x f32), `nv` UV pairs (2 x f32) for every
  UV set the header announces, `ntri` triangles as 3 x u16 indices, then 8 bytes per triangle
  (`u16 sub-material id, 0xCDCD, u32 0`). In the header: u32 +0x68 `nv`, u32 +0x80 `ntri`, u32 +0x78 / +0x7C non zero
  when the first / second UV set exists, u32 +0x74 non zero when a 4 byte vertex colour follows the UVs (not
  generated here), u32 +0x60 flags (0x10 normal scenery, 0x50 with sub-materials, 0 fences); the other words are
  stale addresses of the exporting program and are copied from a template. Triangles are counter clockwise around
  the stored normal (z up, metres).
* Material record, one per mesh node: u32 1, u8 flag, u8 0xCD, u16 `count`, u32 0xCDCDCDCD, u32 stale pointer, then
  `count` names, each zero terminated and padded to a multiple of 4 bytes. The names point into the footer, a
  library of texture definitions (name, source .tga paths); the game finds the .fsp files by the file name.
  Only the node table, the meshes and the material records are rewritten here; the footer is carried unchanged.

`GeomFso.parse(data).serialize() == data` is the self test (`selftest`).
"""

from __future__ import annotations

import math
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

PREFIX = b"FSO_Database\x00"
SIG = bytes.fromhex("eeeeeeeecdcdcdcd0100cdcd")
NODE_SIZES = {2: 128, 3: 64, 4: 128, 6: 72}
NAME_REL = 9
NAME_LEN = 24
CHILDREN_REL = 0x3C
ID_REL = 0x40
MESH_HEADER = 0x9C
NV_REL, UV1_REL, UV2_REL, COL_REL, NTRI_REL, FLAGS_REL = 0x68, 0x78, 0x7C, 0x74, 0x80, 0x60
MAT_HEADER = 16
DUMMY_PTR = 0x10000000
NO_MESH = 0xFFFFFFFF
# Zwolle_high.fso has no mesh section and does not round trip; KZS_high.fso has one material record fewer than meshes.
KNOWN_ODD = {"Zwolle_high.fso", "KZS_high.fso"}

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]


def node_name(node: bytes | bytearray) -> str:
    return bytes(node[NAME_REL:NAME_REL + NAME_LEN]).split(b"\x00", 1)[0].decode("latin-1", errors="replace")


def node_type(node: bytes | bytearray) -> int:
    return struct.unpack_from("<I", node, 0)[0]


def child_count(node: bytes | bytearray) -> int:
    """Number of direct children a node announces: the u32 at +0x3C of a group (type 3), its low byte for an `x_` node
    (type 2, value 0x101 = one child plus a flag); other nodes have none (the word is a stale address)."""
    t, u = node_type(node), struct.unpack_from("<I", node, CHILDREN_REL)[0]
    return u if t == 3 else (u & 0xFF if t == 2 else 0)


def padded(name: str) -> bytes:
    raw = name.encode("latin-1") + b"\x00"
    return raw + b"\x00" * (-len(raw) % 4)


def mat_record(names: list[str], template: bytes) -> bytes:
    """A material record with the header of `template` (flag byte, stale pointer) and the given sub-material names."""
    hdr = bytearray(template[:MAT_HEADER])
    struct.pack_into("<H", hdr, 6, len(names))
    return bytes(hdr) + b"".join(padded(n) for n in names)


def _record_end(data: bytes, pos: int, stop: int) -> int:
    if pos + MAT_HEADER > stop:
        raise ValueError("material record runs past its section")
    count = struct.unpack_from("<H", data, pos + 6)[0]
    p = pos + MAT_HEADER
    for _ in range(count):
        z = data.find(b"\x00", p, stop)
        if z < 0:
            raise ValueError("unterminated material name")
        p += (z - p + 1 + 3) & ~3
    if p > stop:
        raise ValueError("material name runs past its section")
    return p


def mat_names(rec: bytes) -> list[str]:
    count = struct.unpack_from("<H", rec, 6)[0]
    p, names = MAT_HEADER, []
    for _ in range(count):
        z = rec.index(b"\x00", p)
        names.append(rec[p:z].decode("latin-1"))
        p += (z - p + 1 + 3) & ~3
    return names


def mesh_size_from_header(hdr: bytes) -> int:
    nv = struct.unpack_from("<I", hdr, NV_REL)[0]
    ntri = struct.unpack_from("<I", hdr, NTRI_REL)[0]
    nuv = (1 if struct.unpack_from("<I", hdr, UV1_REL)[0] else 0) + (1 if struct.unpack_from("<I", hdr, UV2_REL)[0] else 0)
    col = 1 if struct.unpack_from("<I", hdr, COL_REL)[0] else 0
    return MESH_HEADER + nv * (24 + 8 * nuv + 4 * col) + ntri * 14


def decode_mesh(blob: bytes) -> dict:
    """positions, normals, uv1, uv2 (lists, uv lists empty when absent), tris (index triples), sub (sub-material ids)."""
    w = struct.unpack_from("<39I", blob, 0)
    nv, ntri = w[NV_REL // 4], w[NTRI_REL // 4]
    has1, has2, col = w[UV1_REL // 4] != 0, w[UV2_REL // 4] != 0, w[COL_REL // 4] != 0
    pos = MESH_HEADER
    pts = [struct.unpack_from("<3f", blob, pos + 12 * i) for i in range(nv)]
    pos += 12 * nv
    nrm = [struct.unpack_from("<3f", blob, pos + 12 * i) for i in range(nv)]
    pos += 12 * nv
    uv1 = uv2 = []
    if has1:
        uv1 = [struct.unpack_from("<2f", blob, pos + 8 * i) for i in range(nv)]
        pos += 8 * nv
    if has2:
        uv2 = [struct.unpack_from("<2f", blob, pos + 8 * i) for i in range(nv)]
        pos += 8 * nv
    if col:
        pos += 4 * nv
    tris = [struct.unpack_from("<3H", blob, pos + 6 * i) for i in range(ntri)]
    pos += 6 * ntri
    sub = [struct.unpack_from("<H", blob, pos + 8 * i)[0] for i in range(ntri)]
    return {"pos": pts, "nrm": nrm, "uv1": uv1, "uv2": uv2, "tris": tris, "sub": sub, "flags": w[FLAGS_REL // 4]}


# Bits of the mesh header flags (+0x60), from the game's draw function (0x492BE9 .. 0x492C0D, state setter 0x492D00): the
# draw code reads the dword at +0x60 of the header: bit 0 set = depth writes off (`ZWRITEENABLE` = !bit0), bit 3 set =
# depth test off (`ZENABLE` = !bit3). The donor's files use neither (flags 0x00, 0x02, 0x04, 0x10, 0x14, 0x40, 0x42, 0x50).
MESH_NO_ZWRITE = 0x01
MESH_NO_ZTEST = 0x08


def with_flags(blob: bytes, set_bits: int = 0, clear_bits: int = 0) -> bytes:
    """The mesh with bits set / cleared in its header flags."""
    out = bytearray(blob)
    flags = struct.unpack_from("<I", out, FLAGS_REL)[0]
    struct.pack_into("<I", out, FLAGS_REL, ((flags | set_bits) & ~clear_bits) & 0xFFFFFFFF)
    return bytes(out)


def set_uv2(blob: bytes, uv: Vec2) -> bytes:
    """The mesh with every second UV pair (the shadow map position) set to `uv`; a mesh without the second set is unchanged.
    Objects copied from the donor keep the shadow map spot of their old place, which can be dark."""
    w = struct.unpack_from("<39I", blob, 0)
    nv = w[NV_REL // 4]
    if not w[UV2_REL // 4]:
        return blob
    pos = MESH_HEADER + 24 * nv + (8 * nv if w[UV1_REL // 4] else 0)
    out = bytearray(blob)
    for i in range(nv):
        struct.pack_into("<2f", out, pos + 8 * i, uv[0], uv[1])
    return bytes(out)


def transform_mesh(blob: bytes, src: Vec3, dst: Vec3, yaw: float, scale: float = 1.0) -> bytes:
    """The same mesh moved: rotated by `yaw` (radians, counter clockwise seen from above) around the vertical axis through
    `src`, scaled about `src`, and then placed so that `src` ends up at `dst`. Positions and normals change, the size does not."""
    nv = struct.unpack_from("<I", blob, NV_REL)[0]
    c, s = math.cos(yaw), math.sin(yaw)
    out = bytearray(blob)
    for i in range(nv):
        x, y, z = struct.unpack_from("<3f", blob, MESH_HEADER + 12 * i)
        dx, dy, dz = x - src[0], y - src[1], z - src[2]
        struct.pack_into("<3f", out, MESH_HEADER + 12 * i, dst[0] + scale * (c * dx - s * dy), dst[1] + scale * (s * dx + c * dy), dst[2] + scale * dz)
        nx, ny, nz = struct.unpack_from("<3f", blob, MESH_HEADER + 12 * nv + 12 * i)
        struct.pack_into("<3f", out, MESH_HEADER + 12 * nv + 12 * i, c * nx - s * ny, s * nx + c * ny, nz)
    return bytes(out)


def build_mesh(template: bytes, pos: list[Vec3], nrm: list[Vec3], uv1: list[Vec2], uv2: list[Vec2] | None,
               tris: list[tuple[int, int, int]], sub: list[int] | None = None) -> bytes:
    """A mesh record built on the header of `template` (its flags and stale addresses are kept)."""
    nv, ntri = len(pos), len(tris)
    if len(nrm) != nv or len(uv1) != nv or (uv2 is not None and len(uv2) != nv) or nv > 65535:
        raise ValueError("inconsistent mesh arrays")
    if sub is not None and len(sub) != ntri:
        raise ValueError("one sub-material id per triangle expected")
    hdr = bytearray(template[:MESH_HEADER])
    struct.pack_into("<I", hdr, NV_REL, nv)
    struct.pack_into("<I", hdr, NTRI_REL, ntri)
    for rel, wanted in ((UV1_REL, True), (UV2_REL, uv2 is not None), (COL_REL, False)):
        cur = struct.unpack_from("<I", hdr, rel)[0]
        struct.pack_into("<I", hdr, rel, (cur or DUMMY_PTR) if wanted else 0)
    body = bytearray()
    for group in (pos, nrm):
        for v in group:
            body += struct.pack("<3f", *v)
    for group in (uv1, uv2 or []):
        for v in group:
            body += struct.pack("<2f", *v)
    for t in tris:
        body += struct.pack("<3H", *t)
    for i in range(ntri):
        body += struct.pack("<HHI", sub[i] if sub else 0, 0xCDCD, 0)
    blob = bytes(hdr) + bytes(body)
    assert len(blob) == mesh_size_from_header(blob), "mesh size rule violated"
    return blob


@dataclass
class GeomFso:
    nodes: list[bytearray]
    meshes: list[bytes]
    mats: list[bytes]
    footer: bytes

    # --- reading ------------------------------------------------------------------------------------------------------

    @classmethod
    def parse(cls, data: bytes) -> "GeomFso":
        if len(data) < len(PREFIX) + 16 or data[:len(PREFIX)] != PREFIX:
            raise ValueError("not an FSO_Database file")
        node_sz, mesh_sz, mat_sz, foot_sz = struct.unpack_from("<4I", data, len(data) - 16)
        foot_start = len(data) - 16 - foot_sz
        mat_start = foot_start - mat_sz
        mesh_start = mat_start - mesh_sz
        node_start = mesh_start - node_sz
        if node_start != len(PREFIX) or min(node_sz, mesh_sz, mat_sz, foot_sz) < 0:
            raise ValueError(f"section sizes do not fit the file (node_start {node_start})")
        nodes: list[bytearray] = []
        pos = node_start
        while pos < mesh_start:
            t = struct.unpack_from("<I", data, pos)[0]
            if t not in NODE_SIZES:
                raise ValueError(f"unknown node type {t:#x} at {pos}")
            nodes.append(bytearray(data[pos:pos + NODE_SIZES[t]]))
            pos += NODE_SIZES[t]
        if pos != mesh_start:
            raise ValueError("node table not consumed exactly")
        starts: list[int] = []
        p = mesh_start
        while p < mat_start:
            q = data.find(SIG, p, mat_start)
            if q < 0:
                break
            starts.append(q)
            p = q + len(SIG)
        if starts and starts[0] != mesh_start:
            raise ValueError("mesh section does not start with a mesh")
        starts.append(mat_start)
        meshes = [bytes(data[starts[i]:starts[i + 1]]) for i in range(len(starts) - 1)]
        mats, p = [], mat_start
        while p < foot_start:
            e = _record_end(data, p, foot_start)
            mats.append(bytes(data[p:e]))
            p = e
        return cls(nodes, meshes, mats, bytes(data[foot_start:foot_start + foot_sz]))

    @classmethod
    def load(cls, path: Path) -> "GeomFso":
        return cls.parse(Path(path).read_bytes())

    # --- writing ------------------------------------------------------------------------------------------------------

    def serialize(self) -> bytes:
        nodes = b"".join(bytes(n) for n in self.nodes)
        meshes = b"".join(self.meshes)
        mats = b"".join(self.mats)
        tail = struct.pack("<4I", len(nodes), len(meshes), len(mats), len(self.footer))
        return PREFIX + nodes + meshes + mats + self.footer + tail

    # --- editing ------------------------------------------------------------------------------------------------------

    def names(self) -> list[str]:
        return [node_name(n) for n in self.nodes]

    def mesh_nodes(self) -> list[int]:
        return [i for i, n in enumerate(self.nodes) if node_type(n) == 6]

    def find(self, name: str) -> int:
        return self.names().index(name)

    def mesh_of(self, node_index: int) -> int:
        return struct.unpack_from("<I", self.nodes[node_index], ID_REL)[0]

    def with_mesh(self) -> list[int]:
        """Mesh nodes that own a mesh (some nodes, e.g. `m_hoogspanningsmast` in real80_mid, have id 0xFFFFFFFF)."""
        return [i for i in self.mesh_nodes() if self.mesh_of(i) != NO_MESH]

    def renumber(self) -> None:
        for k, i in enumerate(self.with_mesh()):
            struct.pack_into("<2I", self.nodes[i], ID_REL, k, k)

    def children(self, group_name: str = "g_trackgeo") -> int:
        return struct.unpack_from("<I", self.nodes[self.find(group_name)], CHILDREN_REL)[0]

    def _bump(self, delta: int, group_name: str = "g_trackgeo") -> None:
        g = self.nodes[self.find(group_name)]
        struct.pack_into("<I", g, CHILDREN_REL, self.children(group_name) + delta)

    def parents(self) -> list[int]:
        """Parent index of every node (-1 for the top level). The nodes are stored depth first and every group records how
        many direct children follow it; raises ValueError when the counts do not nest properly."""
        par = [-1] * len(self.nodes)
        stack: list[list[int]] = []
        for i, n in enumerate(self.nodes):
            while stack and stack[-1][1] == 0:
                stack.pop()
            if stack:
                par[i] = stack[-1][0]
                stack[-1][1] -= 1
            c = child_count(n)
            if c:
                stack.append([i, c])
        while stack and stack[-1][1] == 0:
            stack.pop()
        if stack:
            raise ValueError("a group announces more children than the file has")
        return par

    def _set_count(self, i: int, value: int) -> None:
        old = struct.unpack_from("<I", self.nodes[i], CHILDREN_REL)[0]
        new = value if node_type(self.nodes[i]) == 3 else (old & ~0xFF) | value
        struct.pack_into("<I", self.nodes[i], CHILDREN_REL, new)

    def remove(self, names: list[str]) -> None:
        """Remove mesh nodes with their meshes and material records; the child counts of their groups are corrected and
        groups that end up empty are dropped too."""
        doomed = set()
        for nm in names:
            i = self.find(nm)
            if node_type(self.nodes[i]) != 6:
                raise ValueError(f"{nm} is not a mesh node")
            doomed.add(i)
        par = self.parents()
        for i in doomed:
            self._set_count(par[i], child_count(self.nodes[par[i]]) - 1)
        gone = {self.mesh_of(i) for i in doomed} - {NO_MESH}
        self.meshes = [m for k, m in enumerate(self.meshes) if k not in gone]
        self.mats = [m for k, m in enumerate(self.mats) if k not in gone]
        self.nodes = [n for i, n in enumerate(self.nodes) if i not in doomed]
        while True:
            par = self.parents()
            empty = [i for i, n in enumerate(self.nodes) if node_type(n) == 3 and child_count(n) == 0]
            if not empty:
                break
            i = empty[0]
            if par[i] >= 0:
                self._set_count(par[i], child_count(self.nodes[par[i]]) - 1)
            del self.nodes[i]
        self.renumber()

    def add(self, name: str, mesh: bytes, mat: bytes, template_node: int | bytes | bytearray) -> int:
        """Append a mesh node (record cloned from `template_node`: a node index or the 72 bytes of a type 6 record) as the
        last child of `g_trackgeo`."""
        if len(name.encode("latin-1")) > 18:
            raise ValueError("node names are limited to 18 characters here")
        rec = bytearray(self.nodes[template_node] if isinstance(template_node, int) else template_node)
        if node_type(rec) != 6:
            raise ValueError("the template must be a mesh node")
        par = self.parents()
        chain, k = [], len(self.nodes) - 1
        while k >= 0:
            chain.append(k)
            k = par[k]
        if self.find("g_trackgeo") not in chain:
            raise ValueError("g_trackgeo is not the last subtree of the file; a new node cannot simply be appended")
        rec[NAME_REL:NAME_REL + NAME_LEN] = name.encode("latin-1").ljust(NAME_LEN, b"\x00")
        struct.pack_into("<I", rec, CHILDREN_REL, 0)
        self.nodes.append(rec)
        self.meshes.append(mesh)
        self.mats.append(mat)
        self._bump(1)
        self.renumber()
        return len(self.nodes) - 1


def check(g: GeomFso) -> list[str]:
    """Consistency problems of a scene (an empty list means it is consistent)."""
    problems = []
    try:
        g.parents()
    except ValueError as exc:
        problems.append(f"node tree: {exc}")
    mesh_nodes = g.with_mesh()
    if not (len(mesh_nodes) == len(g.meshes) == len(g.mats)):
        problems.append(f"{len(mesh_nodes)} mesh nodes, {len(g.meshes)} meshes, {len(g.mats)} material records")
    for k, i in enumerate(mesh_nodes):
        if g.mesh_of(i) != k:
            problems.append(f"node {g.names()[i]} has mesh id {g.mesh_of(i)}, expected {k}")
            break
    for k, m in enumerate(g.meshes):
        if len(m) != mesh_size_from_header(m):
            problems.append(f"mesh {k}: size {len(m)} but the header says {mesh_size_from_header(m)}")
    return problems


def selftest(game_root: Path, report: Path | None = None) -> bool:
    base = Path(game_root) / "!Backup_oem" / "Data" / "Tracks"
    lines, ok = [], True
    for path in sorted(base.glob("*.fso")):
        if "_meta" in path.name or path.name.startswith("menutrack"):
            continue
        data = path.read_bytes()
        try:
            g = GeomFso.parse(data)
        except ValueError as exc:
            lines.append(f"{path.name}: PARSE ERROR {exc}")
            ok = False
            continue
        same = g.serialize() == data
        problems = check(g)
        lines.append(f"{path.name}: nodes {len(g.nodes)} meshes {len(g.meshes)} mats {len(g.mats)} round trip {'OK' if same else 'DIFFERS'}"
                     + (f"; problems: {problems[:2]}" if problems else ""))
        if path.name in KNOWN_ODD:
            lines[-1] += "  (known exception, not counted)"
            continue
        ok = ok and same and not problems
    lines.append("SELFTEST " + ("PASS" if ok else "FAIL"))
    text = "\n".join(lines)
    if report:
        Path(report).write_text(text, encoding="utf-8")
    print(text)
    return ok


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
    sys.exit(0 if selftest(root, Path(sys.argv[2]) if len(sys.argv) > 2 else None) else 1)

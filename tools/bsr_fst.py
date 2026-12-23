"""Collision terrain of a track (Data\\Tracks\\<track>_<lod>.fst, header `FST_Terrain`).

Layout (from the game's loader `0x487090` and writer `0x486E10`, checked against the real files):

    "FST_Terrain\\0"                12 bytes
    u32 nverts, u32 ntris
    nverts * 12 bytes               vertices, 3 x f32 (x, y, z), metres, z up
    ntris  * 60 bytes               triangles (see `Tri`)
    tree                            quadtree over the triangles, written depth first (see `Node`)

A triangle record is 15 words (measured on all 8 tracks, `EXPERIMENTS\fst_words.py`, `fst_tree2.py`):

    +0x00  f32  `h`: height of the plane when the triangle is horizontal (z of its vertices), 1e6 (0x49742400) otherwise
    +0x04  u32 x3  vertex indices
    +0x10  u32  surface material: an index (13 values on real80: 3, 5, 6, 8, 13, 14, 15, 17, 18, 23, 26, 29, 36),
                presumably the row of `Data\\Materials.bin` (tarmac, grass, ...; not yet matched to names)
    +0x14  f32 x3  unit normal of the plane (right hand rule on the vertices); zero for horizontal triangles
    +0x20  f32  plane distance d = -n . p0 (0xCDCDCDCD, an uninitialised fill, for horizontal triangles)
    +0x24  f32 x3  bounding box minimum (x, y, z)    (equal to the real box in 2558 of 2558 triangles)
    +0x30  f32 x3  bounding box maximum (x, y, z)

A tree node is 0x30 bytes: `count` (u32, the number of triangles of a leaf, 0 for an inner node), a pointer slot (garbage
in the file), the cell `(xmin, ymin, xmax, ymax)` as four f32 at +8..+0x17, two more floats at +0x18/+0x1C (z range of
the cell, not exactly the min/max of its triangles), and four child flags at +0x20, +0x24, +0x28, +0x2C. A child is
exactly half the size of its parent in x and y; the slots are the quadrants +0x28 = (x-, y-), +0x20 = (x-, y+),
+0x2C = (x+, y-), +0x24 = (x+, y+). With `count > 0` the node is a leaf and `count` u32 triangle indices follow it. With
`count == 0` the children whose flag is not zero follow, depth first, in the order +0x28, +0x20, +0x2C, +0x24 (the order
of the loader `0x486FB0`). The root cell is a square that covers all vertices; depth is 8 in every file. A triangle is
listed in the leaves whose cell its x/y bounding box overlaps (no leaf lists a triangle it does not overlap).

`parse(data).serialize() == data` is the self test (`selftest`).
"""

from __future__ import annotations

import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

MAGIC = b"FST_Terrain\x00"
TRI_SIZE = 60
NODE_SIZE = 0x30
CHILD_ORDER = (0x28, 0x20, 0x2C, 0x24)
MAX_NODES = 400_000
MAX_DEPTH = 64

Vec3 = tuple[float, float, float]


@dataclass
class Tri:
    kind: int
    idx: tuple[int, int, int]
    aux: int
    rest: bytes  # words 5..14 (40 bytes: +0x14 .. +0x3B)

    def pack(self) -> bytes:
        return struct.pack("<5I", self.kind, *self.idx, self.aux) + self.rest

    @property
    def normal(self) -> Vec3:
        return struct.unpack_from("<3f", self.rest, 0)

    @property
    def plane_d(self) -> float:
        return struct.unpack_from("<f", self.rest, 12)[0]


@dataclass
class Node:
    header: bytes  # the 0x30 bytes as read, child flags are rewritten on serialize
    tris: list[int] = field(default_factory=list)
    children: dict[int, "Node"] = field(default_factory=dict)  # keyed by the flag offset

    @property
    def count(self) -> int:
        return struct.unpack_from("<I", self.header, 0)[0]

    @property
    def bounds(self) -> tuple[float, ...]:
        return struct.unpack_from("<6f", self.header, 8)


@dataclass
class Fst:
    verts: list[Vec3]
    tris: list[Tri]
    root: Node | None
    tail: bytes = b""

    # --- reading ------------------------------------------------------------------------------------------------------

    @classmethod
    def parse(cls, data: bytes) -> "Fst":
        if data[:12] != MAGIC:
            raise ValueError("not an FST_Terrain file")
        nverts, ntris = struct.unpack_from("<2I", data, 12)
        pos = 20
        if nverts > 2_000_000 or ntris > 2_000_000 or pos + nverts * 12 + ntris * TRI_SIZE > len(data):
            raise ValueError(f"implausible counts {nverts}, {ntris}")
        verts = [struct.unpack_from("<3f", data, pos + i * 12) for i in range(nverts)]
        pos += nverts * 12
        tris = []
        for i in range(ntris):
            w = struct.unpack_from("<5I", data, pos)
            tris.append(Tri(w[0], (w[1], w[2], w[3]), w[4], bytes(data[pos + 20:pos + TRI_SIZE])))
            pos += TRI_SIZE
        counter = [0]

        def read_node(depth: int) -> tuple[Node, int]:
            nonlocal pos
            counter[0] += 1
            if counter[0] > MAX_NODES or depth > MAX_DEPTH or pos + NODE_SIZE > len(data):
                raise ValueError("tree runs away or past the end of the file")
            node = Node(bytes(data[pos:pos + NODE_SIZE]))
            pos += NODE_SIZE
            if node.count:
                if node.count > ntris * 4 or pos + node.count * 4 > len(data):
                    raise ValueError("leaf with implausible count")
                node.tris = list(struct.unpack_from(f"<{node.count}I", data, pos))
                pos += node.count * 4
            else:
                for off in CHILD_ORDER:
                    if struct.unpack_from("<I", node.header, off)[0]:
                        child, _ = read_node(depth + 1)
                        node.children[off] = child
            return node, pos

        root, _ = read_node(0)
        return cls(verts, tris, root, bytes(data[pos:]))

    @classmethod
    def load(cls, path: Path) -> "Fst":
        return cls.parse(Path(path).read_bytes())

    # --- writing ------------------------------------------------------------------------------------------------------

    def serialize(self) -> bytes:
        out = bytearray(MAGIC)
        out += struct.pack("<2I", len(self.verts), len(self.tris))
        out += b"".join(struct.pack("<3f", *v) for v in self.verts)
        out += b"".join(t.pack() for t in self.tris)

        def write_node(node: Node) -> None:
            hdr = bytearray(node.header)
            for off in CHILD_ORDER:
                flag = struct.unpack_from("<I", hdr, off)[0]
                if off in node.children and not flag:
                    struct.pack_into("<I", hdr, off, 1)
                if off not in node.children and flag:
                    struct.pack_into("<I", hdr, off, 0)
            struct.pack_into("<I", hdr, 0, len(node.tris))
            out.extend(hdr)
            if node.tris:
                out.extend(struct.pack(f"<{len(node.tris)}I", *node.tris))
            else:
                for off in CHILD_ORDER:
                    if off in node.children:
                        write_node(node.children[off])

        if self.root is not None:
            write_node(self.root)
        out += self.tail
        return bytes(out)

    # --- helpers ------------------------------------------------------------------------------------------------------

    def tri_points(self, t: Tri) -> tuple[Vec3, Vec3, Vec3]:
        return tuple(self.verts[i] for i in t.idx)  # type: ignore[return-value]

    def walk(self):
        stack = [(self.root, 0)]
        while stack:
            node, depth = stack.pop()
            if node is None:
                continue
            yield node, depth
            for child in node.children.values():
                stack.append((child, depth + 1))


def plane_of(p0: Vec3, p1: Vec3, p2: Vec3) -> tuple[Vec3, float]:
    """Unit normal (right hand rule on p0, p1, p2) and the plane distance d = -n . p0."""
    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    ln = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
    nx, ny, nz = nx / ln, ny / ln, nz / ln
    return (nx, ny, nz), -(nx * p0[0] + ny * p0[1] + nz * p0[2])


# --- building a new terrain ---------------------------------------------------------------------------------------------
#
# Measured on the original files (`EXPERIMENTS\fst_rules.py`): the root cell starts at the minimum x/y of the vertices and is
# a square of the larger of the two extents; the two floats at +0x18/+0x1C of a node are the centre (x, y) of its cell; an
# inner node either has all four children or none (an empty cell is a node with count 0 and no children); the
# originals split by an unknown rule down to depth 8 (leaves of up to 100 triangles occur above depth 8), so any
# consistent split is accepted here: a cell with more than `leaf_max` triangles is split until depth 8.

HORIZONTAL_BITS = 0x49742400  # f32 1e6 in the `kind` word of a sloped triangle
FILL = b"\xcd\xcd\xcd\xcd"


def make_tri(verts: list[Vec3], idx: tuple[int, int, int], material: int) -> Tri:
    """A triangle record. Horizontal triangles store their height in `kind`, a zero normal and an uninitialised plane d."""
    pts = [verts[i] for i in idx]
    zs = [p[2] for p in pts]
    bmin = (min(p[0] for p in pts), min(p[1] for p in pts), min(zs))
    bmax = (max(p[0] for p in pts), max(p[1] for p in pts), max(zs))
    if max(zs) - min(zs) <= 1e-6:
        kind = struct.unpack("<I", struct.pack("<f", zs[0]))[0]
        head = struct.pack("<3f", 0.0, 0.0, 0.0) + FILL
    else:
        kind = HORIZONTAL_BITS
        normal, d = plane_of(*pts)
        head = struct.pack("<3f", *normal) + struct.pack("<f", d)
    return Tri(kind, tuple(idx), material, head + struct.pack("<3f", *bmin) + struct.pack("<3f", *bmax))  # type: ignore[arg-type]


def _cell_header(count: int, cell: tuple[float, float, float, float]) -> bytes:
    x0, y0, x1, y1 = cell
    return struct.pack("<2I6f4I", count, 0, x0, y0, x1, y1, (x0 + x1) / 2, (y0 + y1) / 2, 0, 0, 0, 0)


QUADRANTS = ((0x28, 0, 0), (0x20, 0, 1), (0x2C, 1, 0), (0x24, 1, 1))  # (flag offset, x half, y half)


def build_tree(verts: list[Vec3], tris: list[Tri], leaf_max: int = 16, max_depth: int = 8) -> Node:
    boxes = []
    for t in tris:
        p = [verts[i] for i in t.idx]
        boxes.append((min(q[0] for q in p), min(q[1] for q in p), max(q[0] for q in p), max(q[1] for q in p)))
    x0 = min(v[0] for v in verts)
    y0 = min(v[1] for v in verts)
    side = max(max(v[0] for v in verts) - x0, max(v[1] for v in verts) - y0) or 1.0

    def make(cell: tuple[float, float, float, float], ids: list[int], depth: int) -> Node:
        if not ids:
            return Node(_cell_header(0, cell))
        if len(ids) <= leaf_max or depth >= max_depth:
            return Node(_cell_header(len(ids), cell), tris=list(ids))
        cx, cy = (cell[0] + cell[2]) / 2, (cell[1] + cell[3]) / 2
        node = Node(_cell_header(0, cell))
        for off, hx, hy in QUADRANTS:
            sub = (cx if hx else cell[0], cy if hy else cell[1], cell[2] if hx else cx, cell[3] if hy else cy)
            sub_ids = [i for i in ids if boxes[i][0] <= sub[2] and boxes[i][2] >= sub[0] and boxes[i][1] <= sub[3] and boxes[i][3] >= sub[1]]
            node.children[off] = make(sub, sub_ids, depth + 1)
        return node

    return make((x0, y0, x0 + side, y0 + side), list(range(len(tris))), 0)


def new_fst(verts: list[Vec3], tris: list[Tri], leaf_max: int = 16) -> Fst:
    return Fst(list(verts), list(tris), build_tree(verts, tris, leaf_max), b"")


def query(fst: Fst, x: float, y: float) -> list[int]:
    """The triangle indices listed in the leaf that contains the point (what the game's search sees)."""
    node = fst.root
    while node is not None and not node.count:
        if not node.children:
            return []
        b = node.bounds
        cx, cy = b[4], b[5]
        off = (0x2C if y < cy else 0x24) if x >= cx else (0x28 if y < cy else 0x20)
        node = node.children.get(off)
    return list(node.tris) if node is not None else []


def verify_tree(fst: Fst, samples: int = 3000, seed: int = 1) -> int:
    """Number of sample points for which a triangle that covers the point is missing from the leaf of that point."""
    import random

    rnd = random.Random(seed)
    bad = 0
    for _ in range(samples):
        t = rnd.randrange(len(fst.tris))
        p = fst.tri_points(fst.tris[t])
        w = rnd.random(), rnd.random()
        if w[0] + w[1] > 1:
            w = 1 - w[0], 1 - w[1]
        x = p[0][0] + w[0] * (p[1][0] - p[0][0]) + w[1] * (p[2][0] - p[0][0])
        y = p[0][1] + w[0] * (p[1][1] - p[0][1]) + w[1] * (p[2][1] - p[0][1])
        if t not in query(fst, x, y):
            bad += 1
    return bad


def selftest_build(game_root: Path, report: Path | None = None) -> bool:
    """Rebuild the tree of every original file from its triangles: it must parse back and answer every query."""
    ok = True
    lines: list[str] = []
    base = game_root / "!Backup_oem" / "Data" / "Tracks"
    for path in sorted(base.glob("*.fst")):
        orig = Fst.load(path)
        rebuilt = new_fst(orig.verts, orig.tris)
        data = rebuilt.serialize()
        again = Fst.parse(data)
        same = again.serialize() == data and not again.tail
        bad_orig = verify_tree(orig)
        bad_new = verify_tree(again)
        lines.append(f"{path.name}: original tree {len(orig.serialize())} B, rebuilt {len(data)} B, parse back {'ok' if same else 'FAIL'}, "
                     f"unanswered points original {bad_orig}, rebuilt {bad_new}")
        ok = ok and same and bad_new == 0
    lines.append("SELFTEST BUILD " + ("PASS" if ok else "FAIL"))
    text = "\n".join(lines)
    if report:
        report.write_text(text, encoding="utf-8")
    return ok


def selftest(game_root: Path, report: Path | None = None) -> bool:
    tracks = ("real80", "baanbreker", "de_sluis", "evmc", "KZS", "mach", "velodrome", "Zwolle")
    ok = True
    lines: list[str] = []
    base = game_root / "!Backup_oem" / "Data" / "Tracks"
    for track in tracks:
        for lod in ("low", "mid", "high"):
            for name in (f"{track}_{lod}.fst", f"{track}_{lod.capitalize()}.fst", f"{track}_{lod}.FST"):
                path = base / name
                if path.exists():
                    break
            else:
                continue
            data = path.read_bytes()
            try:
                fst = Fst.parse(data)
                same = fst.serialize() == data
                leaves = sum(1 for n, _ in fst.walk() if n.tris)
                nodes = sum(1 for _ in fst.walk())
                depth = max(d for _, d in fst.walk())
                lines.append(
                    f"{'ok  ' if same else 'DIFF'} {path.name}: {len(fst.verts)} verts, {len(fst.tris)} tris, {nodes} nodes ({leaves} leaves, depth {depth}), "
                    f"tail {len(fst.tail)} B, round trip {'identical' if same else 'DIFFERENT'}"
                )
                ok = ok and same and not fst.tail
            except Exception as exc:  # noqa: BLE001 - the self test reports every failure
                lines.append(f"FAIL {path.name}: {exc}")
                ok = False
    text = "\n".join(lines)
    if report:
        report.write_text(text, encoding="utf-8")
    return ok


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    print("SELFTEST", "PASS" if selftest(root, out) else "FAIL")
    out2 = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    print("SELFTEST BUILD", "PASS" if selftest_build(root, out2) else "FAIL")

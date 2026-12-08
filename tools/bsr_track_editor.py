"""BSR 2D Track & Starting Grid Editor v2 (*_meta.fso and *_meta_rev.fso).

Visual top-down editor for Big Scale Racing track metadata (variant NORMAL = <track>_meta.fso,
variant REVERSE = <track>_meta_rev.fso, the file the in-game DIRECTION = REVERSE option loads):
  - Draws every grid slot as a real 1:5 RC car hitbox rectangle (0.95m x 0.48m)
    with a forward arrow, highlighting overlapping/colliding cars in RED!
  - Mouse Wheel = Zoom in/out, Right-Click Drag = Pan, Left-Click Drag = Move car.
  - Direction-aware 'Auto-Siatka F1' works on BOTH Normal and Reverse tracks!
  - 'Rozszerz do 32 pól' expands *_meta.fso natively from 24 -> 32 gridpos!
"""

import math
from pathlib import Path
import re
import struct
import tkinter as tk
from tkinter import messagebox, ttk

from bsr_reverse import _parse_meta_fso, expand_gridpos_to_32, restore_track_meta, reverse_track_meta

VARIANTS = ("NORMAL", "REVERSE")

BG_DARK = "#181a22"
BG_CARD = "#232632"
FG_TEXT = "#ebedf5"
ACCENT = "#3b9eff"
GREEN = "#27ae60"
RED = "#c0392b"

# Real 1:5 scale RC car hitbox dimensions (meters)
CAR_LEN = 0.95
CAR_WID = 0.48

TRACK_LIST = [
    ("real80", "Real80"),
    ("baanbreker", "BaanBrekers"),
    ("de_sluis", "De Sluis"),
    ("evmc", "E.V.M.C."),
    ("KZS", "KZS"),
    ("mach", "Mach"),
    ("velodrome", "Velocity (Velodrome)"),
    ("Zwolle", "Zwolle"),
]


def _read_xyz_list(buf: bytes, v_start: int, nv: int) -> list[tuple[float, float, float]]:
    return [struct.unpack_from("<3f", buf, v_start + i * 12) for i in range(nv)]


def _write_seg6(buf: bytearray, v_start: int, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> None:
    p1 = (x0 + (x1 - x0) / 3.0, y0 + (y1 - y0) / 3.0, z0 + (z1 - z0) / 3.0)
    p2 = (x0 + 2.0 * (x1 - x0) / 3.0, y0 + 2.0 * (y1 - y0) / 3.0, z0 + 2.0 * (z1 - z0) / 3.0)
    pts = [(x0, y0, z0), (x0, y0, z0), p1, (x1, y1, z1), p2, (x1, y1, z1)]
    for i, (x, y, z) in enumerate(pts):
        struct.pack_into("<3f", buf, v_start + i * 12, x, y, z)


def _car_corners(mx: float, my: float, angle_deg: float) -> list[tuple[float, float]]:
    """Return 4 world-space corners of the car hitbox rectangle."""
    rad = math.radians(angle_deg)
    fx, fy = math.cos(rad) * (CAR_LEN / 2.0), math.sin(rad) * (CAR_LEN / 2.0)
    rx, ry = math.sin(rad) * (CAR_WID / 2.0), -math.cos(rad) * (CAR_WID / 2.0)
    return [
        (mx + fx - rx, my + fy - ry),  # front-left
        (mx + fx + rx, my + fy + ry),  # front-right
        (mx - fx + rx, my - fy + ry),  # rear-right
        (mx - fx - rx, my - fy - ry),  # rear-left
    ]


def _boxes_overlap(a: dict, b: dict) -> bool:
    """Fast SAT overlap check between two oriented car hitbox rectangles."""
    # Broad phase
    if (a["mx"] - b["mx"]) ** 2 + (a["my"] - b["my"]) ** 2 > (CAR_LEN * 1.15) ** 2:
        return False
    ca = _car_corners(a["mx"], a["my"], a["angle"])
    cb = _car_corners(b["mx"], b["my"], b["angle"])
    for poly in (ca, cb):
        for i in range(2):
            p1, p2 = poly[i], poly[i + 1]
            ax, ay = -(p2[1] - p1[1]), (p2[0] - p1[0])
            pa = [p[0] * ax + p[1] * ay for p in ca]
            pb = [p[0] * ax + p[1] * ay for p in cb]
            if max(pa) < min(pb) or max(pb) < min(pa):
                return False
    return True


class TrackEditorWindow(tk.Toplevel):
    def __init__(self, master, game_root: Path, initial_track: str = "real80", initial_variant: str = "NORMAL"):
        super().__init__(master)
        self.game_root = game_root
        self.variant_var = tk.StringVar(value=initial_variant if initial_variant in VARIANTS else "NORMAL")
        self.title("BSR 2D Track & Grid Editor v2 (Hitbox + 32 pola)")
        self.geometry("1100x740")
        self.configure(bg=BG_DARK)

        self.buf = bytearray()
        self.borders: list[list[tuple[float, float, float]]] = []
        self.ai_line: list[tuple[float, float, float]] = []
        self.checkpoints: list[tuple[int, int, list[tuple[float, float, float]]]] = []
        self.grids: list[dict] = []
        self.selected_grid: int | None = None
        self.dragging = False
        self.panning = False
        self._pan_last = (0, 0)

        self.scale = 10.0
        self.cx_off = 400.0
        self.cy_off = 340.0
        self._did_initial_fit = False

        self._build_ui(initial_track)
        self.load_track(initial_track)

    def _build_ui(self, initial_track: str):
        top = tk.Frame(self, bg=BG_CARD, pady=8, padx=10)
        top.pack(fill="x")

        tk.Label(top, text="Tor:", bg=BG_CARD, fg=FG_TEXT, font=("Segoe UI", 10, "bold")).pack(side="left")
        self.track_var = tk.StringVar(value=initial_track)
        cmb = ttk.Combobox(
            top, textvariable=self.track_var, state="readonly", width=15,
            values=[k for k, _ in TRACK_LIST]
        )
        cmb.pack(side="left", padx=(6, 6))
        cmb.bind("<<ComboboxSelected>>", lambda _e: self.load_track(self.track_var.get()))

        cmb_dir = ttk.Combobox(
            top, textvariable=self.variant_var, state="readonly", width=9, values=list(VARIANTS)
        )
        cmb_dir.pack(side="left", padx=(0, 10))
        cmb_dir.bind("<<ComboboxSelected>>", lambda _e: self.load_track(self.track_var.get()))

        tk.Button(
            top, text="Auto-Siatka za CP1 (32 pola)", bg=ACCENT, fg="white",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=5,
            command=self._auto_align_behind_cp1
        ).pack(side="left", padx=3)

        tk.Button(
            top, text="Auto-Siatka za #1", bg="#2d6da3", fg="white",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=5,
            command=self._auto_align_grid
        ).pack(side="left", padx=3)

        tk.Button(
            top, text="Rozszerz do 32 pól", bg="#8e44ad", fg="white",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=5,
            command=self._expand_to_32
        ).pack(side="left", padx=3)

        tk.Button(
            top, text="Dopasuj widok", bg="#3d4254", fg="white",
            relief="flat", font=("Segoe UI", 9), padx=10, pady=5,
            command=self._fit_view
        ).pack(side="left", padx=3)

        tk.Button(
            top, text="Zapisz plik toru", bg=GREEN, fg="white",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=12, pady=5,
            command=self._save_track
        ).pack(side="left", padx=3)

        tk.Button(
            top, text="Przywróć oryginał", bg=RED, fg="white",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=5,
            command=self._restore_track
        ).pack(side="right", padx=3)

        body = tk.Frame(self, bg=BG_DARK)
        body.pack(fill="both", expand=True, padx=10, pady=8)

        self.canvas = tk.Canvas(body, bg="#111319", highlightthickness=1, highlightbackground="#34394a")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._on_pan_start)
        self.canvas.bind("<B3-Motion>", self._on_pan_move)
        self.canvas.bind("<ButtonRelease-3>", self._on_pan_end)
        self.canvas.bind("<MouseWheel>", self._on_zoom)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        side = tk.Frame(body, bg=BG_CARD, width=260, padx=12, pady=10)
        side.pack(side="right", fill="y", padx=(10, 0))
        side.pack_propagate(False)

        tk.Label(side, text="Wybrane pole startowe", bg=BG_CARD, fg=ACCENT, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.sel_lbl = tk.Label(side, text="Kliknij prostokąt 1..32", bg=BG_CARD, fg=FG_TEXT, font=("Segoe UI", 9))
        self.sel_lbl.pack(anchor="w", pady=(4, 6))

        self.overlap_lbl = tk.Label(side, text="Kolizje hitboxów: 0", bg=BG_CARD, fg="#8ce0a0", font=("Segoe UI", 9, "bold"))
        self.overlap_lbl.pack(anchor="w", pady=(0, 10))

        tk.Label(side, text="Kąt obrotu (stopnie):", bg=BG_CARD, fg=FG_TEXT).pack(anchor="w")
        self.angle_var = tk.DoubleVar(value=0.0)
        tk.Scale(
            side, variable=self.angle_var, from_=0, to=360, resolution=1,
            orient="horizontal", length=230, bg=BG_CARD, fg=FG_TEXT,
            troughcolor="#3a3f52", activebackground=ACCENT, highlightthickness=0,
            command=self._on_angle_change,
        ).pack(anchor="w", pady=(2, 8))

        tk.Button(
            side, text="Obróć wybrane o 180°", bg="#3d4254", fg="white", relief="flat",
            padx=10, pady=5, command=self._flip_selected_180
        ).pack(fill="x", pady=3)

        tk.Label(side, text="Ustawienia Auto-Siatki F1:", bg=BG_CARD, fg=ACCENT, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(14, 4))
        tk.Label(side, text="Odstęp wzdłuż toru (m):", bg=BG_CARD, fg=FG_TEXT).pack(anchor="w")
        self.row_spacing_var = tk.DoubleVar(value=1.6)
        tk.Scale(
            side, variable=self.row_spacing_var, from_=1.0, to=4.0, resolution=0.1,
            orient="horizontal", length=230, bg=BG_CARD, fg=FG_TEXT,
            troughcolor="#3a3f52", activebackground=ACCENT, highlightthickness=0,
        ).pack(anchor="w")

        tk.Label(side, text="Rozstaw 2 kolumn (±m):", bg=BG_CARD, fg=FG_TEXT).pack(anchor="w", pady=(6, 0))
        self.col_offset_var = tk.DoubleVar(value=0.7)
        tk.Scale(
            side, variable=self.col_offset_var, from_=0.3, to=2.0, resolution=0.05,
            orient="horizontal", length=230, bg=BG_CARD, fg=FG_TEXT,
            troughcolor="#3a3f52", activebackground=ACCENT, highlightthickness=0,
        ).pack(anchor="w")

        tk.Label(
            side,
            text="\nSterowanie i legenda:\n"
                 "• Lewy klik + przeciągnij: przesuń auto\n"
                 "• Prawy klik + przeciągnij: przesuń mapę\n"
                 "• Kółko myszy: przybliż / oddal (Zoom)\n"
                 "• Prostokąt = realny hitbox auta (0.95×0.48m)\n"
                 "• CZERWONY = auta na siebie nachodzą!\n"
                 "• Wskazówka: ustaw ręcznie pole #1,\n"
                 "  a potem kliknij 'Auto-Siatka F1'!",
            bg=BG_CARD, fg="#a0a8bd", justify="left", font=("Segoe UI", 8)
        ).pack(anchor="w", pady=(12, 0))

        self.status_var = tk.StringVar(value="Gotowy.")
        tk.Label(self, textvariable=self.status_var, bg=BG_DARK, fg="#8ce0a0", anchor="w", padx=12, pady=4).pack(fill="x")

    def _on_canvas_configure(self, _event):
        if not self._did_initial_fit and self.borders:
            self._did_initial_fit = True
            self._fit_view()

    def _meta_name(self, track: str) -> str:
        suffix = "_meta_rev.fso" if self.variant_var.get() == "REVERSE" else "_meta.fso"
        return f"{track}{suffix}"

    def _meta_path(self, track: str) -> Path:
        return self.game_root / "Data" / "Tracks" / self._meta_name(track)

    def load_track(self, track: str):
        p = self._meta_path(track)
        if not p.exists():
            messagebox.showerror("Brak pliku", f"Nie znaleziono {p}")
            return
        self.buf = bytearray(p.read_bytes())
        nodes, meshes = _parse_meta_fso(bytes(self.buf))

        self.borders.clear()
        self.ai_line.clear()
        self.checkpoints.clear()
        self.grids.clear()
        self.selected_grid = None

        for (_off, name), (vs, nv) in zip(nodes, meshes):
            low = name.lower()
            pts = _read_xyz_list(self.buf, vs, nv)
            if "_aisl" in low or "_aisr" in low:
                self.borders.append(pts[0::3] if (len(pts) >= 9 and len(pts) % 3 == 0) else pts)
            elif "_aii01" in low and not self.ai_line:
                # BSR AI lines store Bezier triplets [Anchor, HandleIn, HandleOut] -> index 0::3 are Anchors!
                self.ai_line = pts[0::3] if (len(pts) >= 9 and len(pts) % 3 == 0) else pts
            elif "checkpoint" in low and not low.endswith("p"):
                m = re.search(r"checkpoint(\d+)$", low)
                if m and nv >= 4:
                    self.checkpoints.append((int(m.group(1)), vs, pts))
            elif "gridpos" in low:
                m = re.search(r"gridpos(\d+)", low)
                if m and nv >= 4:
                    v0, v3 = pts[0], pts[3]
                    mx = (v0[0] + v3[0]) / 2.0
                    my = (v0[1] + v3[1]) / 2.0
                    z = (v0[2] + v3[2]) / 2.0
                    dx, dy = v3[0] - v0[0], v3[1] - v0[1]
                    half_len = max(0.35, math.hypot(dx, dy) / 2.0)
                    ang = math.degrees(math.atan2(dy, dx)) % 360.0
                    self.grids.append({
                        "num": int(m.group(1)), "vs": vs, "nv": nv,
                        "mx": mx, "my": my, "z": z, "angle": ang, "half_len": half_len,
                    })

        self.grids.sort(key=lambda g: g["num"])
        self.checkpoints.sort(key=lambda c: c[0])
        self._did_initial_fit = True
        self._fit_view()
        self.status_var.set(f"Wczytano {p.name} ({len(self.grids)} pól startowych, {len(self.checkpoints)} bramek).")

    def _fit_view(self):
        all_pts = []
        for b in self.borders:
            all_pts.extend(b)
        if not all_pts:
            all_pts.extend(self.ai_line)
        if not all_pts:
            return
        xs = [p[0] for p in all_pts]
        ys = [p[1] for p in all_pts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        w = max(200, self.canvas.winfo_width())
        h = max(200, self.canvas.winfo_height())
        pad = 40.0
        sx = (w - 2 * pad) / max(1.0, max_x - min_x)
        sy = (h - 2 * pad) / max(1.0, max_y - min_y)
        self.scale = min(sx, sy)
        mid_x = (min_x + max_x) / 2.0
        mid_y = (min_y + max_y) / 2.0
        self.cx_off = w / 2.0 - mid_x * self.scale
        self.cy_off = h / 2.0 + mid_y * self.scale
        self.redraw()

    def _w2c(self, x: float, y: float) -> tuple[float, float]:
        return (x * self.scale + self.cx_off, -y * self.scale + self.cy_off)

    def _c2w(self, cx: float, cy: float) -> tuple[float, float]:
        return ((cx - self.cx_off) / self.scale, -(cy - self.cy_off) / self.scale)

    def redraw(self):
        self.canvas.delete("all")
        for b in self.borders:
            if len(b) >= 2:
                coords = []
                for p in b:
                    coords.extend(self._w2c(p[0], p[1]))
                self.canvas.create_line(*coords, fill="#5a6278", width=2)

        if len(self.ai_line) >= 2:
            coords = []
            for p in self.ai_line:
                coords.extend(self._w2c(p[0], p[1]))
            self.canvas.create_line(*coords, fill="#227799", width=1, dash=(4, 3))

        for num, _vs, pts in self.checkpoints:
            x0, y0 = self._w2c(pts[0][0], pts[0][1])
            x1, y1 = self._w2c(pts[3][0], pts[3][1])
            color = "#2ecc71" if num == 1 else "#d4ac0d"
            self.canvas.create_line(x0, y0, x1, y1, fill=color, width=3 if num == 1 else 2)
            self.canvas.create_text((x0 + x1) / 2, (y0 + y1) / 2 - 8, text=f"CP{num}", fill=color, font=("Segoe UI", 8, "bold"))

        # Check hitbox overlaps between all cars
        colliding: set[int] = set()
        for i in range(len(self.grids)):
            for j in range(i + 1, len(self.grids)):
                if _boxes_overlap(self.grids[i], self.grids[j]):
                    colliding.add(i)
                    colliding.add(j)

        if colliding:
            self.overlap_lbl.configure(text=f"UWAGA! Kolizje hitboxów: {len(colliding)} aut!", fg="#ff6b6b")
        else:
            self.overlap_lbl.configure(text="Kolizje hitboxów: 0 (Czysto!)", fg="#8ce0a0")

        # Draw each grid slot as a real car hitbox rectangle + direction arrow
        for idx, g in enumerate(self.grids):
            corners_w = _car_corners(g["mx"], g["my"], g["angle"])
            poly_c = []
            for wx, wy in corners_w:
                poly_c.extend(self._w2c(wx, wy))

            is_sel = (idx == self.selected_grid)
            is_col = (idx in colliding)
            fill_col = "#c0392b" if is_col else ("#2980b9" if is_sel else "#2c3e50")
            out_col = "#ff4757" if is_col else ("#ffffff" if is_sel else "#ffa502")
            self.canvas.create_polygon(*poly_c, fill=fill_col, outline=out_col, width=2)

            # Forward arrow at the front nose only (keeps center completely clear for the number!)
            rad = math.radians(g["angle"])
            fx, fy = math.cos(rad), math.sin(rad)
            x0, y0 = self._w2c(g["mx"] + fx * (CAR_LEN * 0.42), g["my"] + fy * (CAR_LEN * 0.42))
            x1, y1 = self._w2c(g["mx"] + fx * (CAR_LEN * 0.92), g["my"] + fy * (CAR_LEN * 0.92))
            self.canvas.create_line(x0, y0, x1, y1, fill="#ffd32a" if not is_col else "#ffffff", width=2, arrow=tk.LAST, arrowshape=(7, 9, 3))

            # High-contrast readable number centered inside the car hitbox
            mx, my = self._w2c(g["mx"], g["my"])
            fsize = max(8, min(13, int(self.scale * 0.34)))
            self.canvas.create_text(mx + 1, my + 1, text=str(g["num"]), fill="#000000", font=("Segoe UI", fsize, "bold"))
            self.canvas.create_text(mx, my, text=str(g["num"]), fill="#ffffff", font=("Segoe UI", fsize, "bold"))

    def _on_zoom(self, event):
        factor = 1.18 if event.delta > 0 else (1.0 / 1.18)
        new_scale = max(2.0, min(160.0, self.scale * factor))
        wx, wy = self._c2w(event.x, event.y)
        self.scale = new_scale
        self.cx_off = event.x - wx * self.scale
        self.cy_off = event.y + wy * self.scale
        self.redraw()

    def _on_pan_start(self, event):
        self.panning = True
        self._pan_last = (event.x, event.y)

    def _on_pan_move(self, event):
        if not self.panning:
            return
        dx = event.x - self._pan_last[0]
        dy = event.y - self._pan_last[1]
        self._pan_last = (event.x, event.y)
        self.cx_off += dx
        self.cy_off += dy
        self.redraw()

    def _on_pan_end(self, _event):
        self.panning = False

    def _on_click(self, event):
        best_i = None
        best_d = max(16.0, CAR_LEN * self.scale * 0.6)
        for idx, g in enumerate(self.grids):
            gx, gy = self._w2c(g["mx"], g["my"])
            d = math.hypot(event.x - gx, event.y - gy)
            if d < best_d:
                best_d = d
                best_i = idx
        self.selected_grid = best_i
        if best_i is not None:
            g = self.grids[best_i]
            self.sel_lbl.configure(text=f"Pole #{g['num']}  ({g['mx']:.2f}, {g['my']:.2f})")
            self.angle_var.set(round(g["angle"]))
            self.dragging = True
        else:
            self.sel_lbl.configure(text="Kliknij prostokąt 1..32")
        self.redraw()

    def _on_drag(self, event):
        if not self.dragging or self.selected_grid is None:
            return
        wx, wy = self._c2w(event.x, event.y)
        g = self.grids[self.selected_grid]
        g["mx"], g["my"] = wx, wy
        self.sel_lbl.configure(text=f"Pole #{g['num']}  ({wx:.2f}, {wy:.2f})")
        self.redraw()

    def _on_release(self, _event):
        self.dragging = False

    def _on_angle_change(self, val):
        if self.selected_grid is None:
            return
        self.grids[self.selected_grid]["angle"] = float(val) % 360.0
        self.redraw()

    def _flip_selected_180(self):
        if self.selected_grid is None:
            return
        g = self.grids[self.selected_grid]
        g["angle"] = (g["angle"] + 180.0) % 360.0
        self.angle_var.set(round(g["angle"]))
        self.redraw()

    def _ensure_32_slots(self) -> None:
        if len(self.grids) < 32:
            t = self.track_var.get()
            p = self._meta_path(t)
            self._save_track()
            expand_gridpos_to_32(p)
            self.load_track(t)

    def _auto_align_behind_cp1(self):
        """Expand to 32 slots if needed, place #1 2.2m behind green CP1, align all 32, and save."""
        self._ensure_32_slots()
        cp1 = next((pts for num, _vs, pts in self.checkpoints if num == 1), None)
        if not cp1 or len(self.ai_line) < 10 or not self.grids:
            self._auto_align_grid()
            return

        pts = [self.ai_line[0]]
        for p in self.ai_line[1:]:
            if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 0.05:
                pts.append(p)
        n_ai = len(pts)

        cx = (cp1[0][0] + cp1[3][0]) / 2.0
        cy = (cp1[0][1] + cp1[3][1]) / 2.0
        start_idx = min(range(n_ai), key=lambda i: math.hypot(pts[i][0] - cx, pts[i][1] - cy))
        self._place_f1_from_ai_index(pts, start_idx, base_dist=2.2)
        self._save_track()
        self.status_var.set(f"Ułożono i ZAPISANO {len(self.grids)} pól startowych tuż za zielonym CP1!")

    def _auto_align_grid(self):
        """Direction-aware F1 grid placement behind current Pole Position #1 (auto-expands to 32 & saves)."""
        self._ensure_32_slots()
        if len(self.ai_line) < 10 or not self.grids:
            messagebox.showwarning("Brak linii AI", "Nie znaleziono linii AI (aii01) na tym torze.")
            return

        pts = [self.ai_line[0]]
        for p in self.ai_line[1:]:
            if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 0.05:
                pts.append(p)
        n_ai = len(pts)

        g0 = self.grids[0]
        g0_rad = math.radians(g0["angle"])
        g0_fx, g0_fy = math.cos(g0_rad), math.sin(g0_rad)

        def score_idx(i: int) -> float:
            p = pts[i]
            nxt = pts[(i + 1) % n_ai]
            prv = pts[(i - 1) % n_ai]
            tx, ty = nxt[0] - prv[0], nxt[1] - prv[1]
            ln = math.hypot(tx, ty) or 1.0
            dot = (tx / ln) * g0_fx + (ty / ln) * g0_fy
            dist = math.hypot(p[0] - g0["mx"], p[1] - g0["my"])
            return dist + (0.0 if dot > 0.0 else 50.0)

        start_idx = min(range(n_ai), key=score_idx)
        self._place_f1_from_ai_index(pts, start_idx, base_dist=0.0)
        self._save_track()
        self.status_var.set(f"Ułożono i ZAPISANO równą siatkę F1 ({len(self.grids)} pól) za polem #1!")

    def _place_f1_from_ai_index(self, pts: list[tuple[float, float, float]], start_idx: int, base_dist: float):
        n_ai = len(pts)
        row_step = self.row_spacing_var.get()
        col_off = self.col_offset_var.get()

        def sample_back(dist_m: float) -> tuple[float, float, float, float, float]:
            rem = dist_m
            cur = start_idx
            for _ in range(n_ai * 2):
                prv = (cur - 1) % n_ai
                p_cur = pts[cur]
                p_prv = pts[prv]
                seg = math.hypot(p_prv[0] - p_cur[0], p_prv[1] - p_cur[1])
                if seg >= rem and seg > 1e-5:
                    t = rem / seg
                    x = p_cur[0] + (p_prv[0] - p_cur[0]) * t
                    y = p_cur[1] + (p_prv[1] - p_cur[1]) * t
                    z = p_cur[2] + (p_prv[2] - p_cur[2]) * t
                    p_ahead = pts[(cur + 2) % n_ai]
                    p_behind = pts[(prv - 2) % n_ai]
                    tx = p_ahead[0] - p_behind[0]
                    ty = p_ahead[1] - p_behind[1]
                    tlen = math.hypot(tx, ty) or 1.0
                    return x, y, z, tx / tlen, ty / tlen
                rem -= seg
                cur = prv
            p = pts[start_idx]
            return p[0], p[1], p[2], 1.0, 0.0

        for idx, g in enumerate(self.grids):
            dist = base_dist + idx * (row_step * 0.68)
            side = -col_off if (idx % 2 == 0) else col_off
            x, y, z, tx, ty = sample_back(dist)
            g["mx"] = x + ty * side
            g["my"] = y - tx * side
            g["z"] = z
            g["angle"] = math.degrees(math.atan2(ty, tx)) % 360.0

        self.redraw()

    def _expand_to_32(self):
        t = self.track_var.get()
        p = self._meta_path(t)
        if len(self.grids) >= 32:
            messagebox.showinfo("Już ma 32 pola", f"{p.name} ma już {len(self.grids)} pól startowych!")
            return
        try:
            # Save current edits first, then expand to 32, then auto-align and reload
            self._save_track()
            count = expand_gridpos_to_32(p)
            self.load_track(t)
            self._auto_align_behind_cp1()
            self.status_var.set(f"Rozszerzono i zapisano {p.name} ({count} pól startowych za CP1)!")
        except Exception as e:
            messagebox.showerror("Błąd rozszerzania", str(e))

    def _save_track(self):
        for g in self.grids:
            rad = math.radians(g["angle"])
            dx = math.cos(rad) * g["half_len"]
            dy = math.sin(rad) * g["half_len"]
            _write_seg6(
                self.buf, g["vs"],
                g["mx"] - dx, g["my"] - dy, g["z"],
                g["mx"] + dx, g["my"] + dy, g["z"],
            )
        p = self._meta_path(self.track_var.get())
        p.write_bytes(self.buf)
        self.status_var.set(f"Zapisano zmiany ({len(self.grids)} pól) w {p.name}!")

    def _restore_track(self):
        t = self.track_var.get()
        if self.variant_var.get() == "REVERSE":
            # The reversed file is generated from the OEM meta (32 slots); there is no stock *_meta_rev.fso.
            oem = self.game_root / "!Backup_oem" / "Data" / "Tracks" / f"{t}_meta.fso"
            if not oem.exists():
                messagebox.showerror("Brak oryginału", f"Nie znaleziono {oem}")
                return
            reverse_track_meta(oem, self._meta_path(t), update_bin=False)
            self.load_track(t)
            self.status_var.set(f"Odtworzono {self._meta_name(t)} z oryginału !Backup_oem (odwrócony, 32 pola).")
        elif restore_track_meta(self.game_root, t):
            self.load_track(t)
            self.status_var.set(f"Przywrócono oryginalny {t}_meta.fso z !Backup_oem.")


if __name__ == "__main__":
    root = tk.Tk()
    root.withdraw()
    game_dir = Path(__file__).resolve().parents[2]
    win = TrackEditorWindow(root, game_dir)
    win.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()

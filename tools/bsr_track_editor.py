"""BSR 2D Track & Starting Grid Editor (*_meta.fso).

Visual top-down editor for Big Scale Racing track metadata:
  - Renders track borders (aisl/aisr), AI racing line (aii01), checkpoints, and all 24 grid positions.
  - Click & drag any gridpos (1..24) to move it; adjust heading angle with slider or Q/E.
  - 'Auto-Siatka F1 (24 pola)' automatically places all 24 cars in a clean 2-column
    staggered F1 starting grid along the AI racing line!
  - Saves directly to Data/Tracks/<track>_meta.fso (with 1-click restore from !Backup_oem).
"""

import math
from pathlib import Path
import re
import struct
import tkinter as tk
from tkinter import messagebox, ttk

from bsr_reverse import _parse_meta_fso, restore_track_meta

BG_DARK = "#181a22"
BG_CARD = "#232632"
FG_TEXT = "#ebedf5"
ACCENT = "#3b9eff"
GREEN = "#27ae60"
RED = "#c0392b"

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
    """Write a 6-vertex BSR segment [A, A, 1/3, B, 2/3, B]."""
    p1 = (x0 + (x1 - x0) / 3.0, y0 + (y1 - y0) / 3.0, z0 + (z1 - z0) / 3.0)
    p2 = (x0 + 2.0 * (x1 - x0) / 3.0, y0 + 2.0 * (y1 - y0) / 3.0, z0 + 2.0 * (z1 - z0) / 3.0)
    pts = [(x0, y0, z0), (x0, y0, z0), p1, (x1, y1, z1), p2, (x1, y1, z1)]
    for i, (x, y, z) in enumerate(pts):
        struct.pack_into("<3f", buf, v_start + i * 12, x, y, z)


class TrackEditorWindow(tk.Toplevel):
    def __init__(self, master, game_root: Path, initial_track: str = "real80"):
        super().__init__(master)
        self.game_root = game_root
        self.title("BSR 2D Track & Grid Editor")
        self.geometry("1040x720")
        self.configure(bg=BG_DARK)

        self.buf = bytearray()
        self.borders: list[list[tuple[float, float, float]]] = []
        self.ai_line: list[tuple[float, float, float]] = []
        self.checkpoints: list[tuple[int, int, list[tuple[float, float, float]]]] = []
        self.grids: list[dict] = []  # {num, vs, nv, mx, my, z, angle, half_len}
        self.selected_grid: int | None = None
        self.dragging = False

        # World -> Canvas transform
        self.scale = 10.0
        self.cx_off = 380.0
        self.cy_off = 320.0

        self._build_ui(initial_track)
        self.load_track(initial_track)

    def _build_ui(self, initial_track: str):
        # Top toolbar
        top = tk.Frame(self, bg=BG_CARD, pady=8, padx=10)
        top.pack(fill="x")

        tk.Label(top, text="Tor:", bg=BG_CARD, fg=FG_TEXT, font=("Segoe UI", 10, "bold")).pack(side="left")
        self.track_var = tk.StringVar(value=initial_track)
        cmb = ttk.Combobox(
            top, textvariable=self.track_var, state="readonly", width=18,
            values=[k for k, _ in TRACK_LIST]
        )
        cmb.pack(side="left", padx=(6, 14))
        cmb.bind("<<ComboboxSelected>>", lambda _e: self.load_track(self.track_var.get()))

        tk.Button(
            top, text="Auto-Siatka F1 (24 pola wzdłuż toru)", bg=ACCENT, fg="white",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=12, pady=5,
            command=self._auto_align_grid
        ).pack(side="left", padx=4)

        tk.Button(
            top, text="Zapisz *_meta.fso", bg=GREEN, fg="white",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=14, pady=5,
            command=self._save_track
        ).pack(side="left", padx=4)

        tk.Button(
            top, text="Przywróć oryginał", bg=RED, fg="white",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=12, pady=5,
            command=self._restore_track
        ).pack(side="right", padx=4)

        # Main split: Canvas left + Inspector right
        body = tk.Frame(self, bg=BG_DARK)
        body.pack(fill="both", expand=True, padx=10, pady=8)

        self.canvas = tk.Canvas(body, bg="#111319", highlightthickness=1, highlightbackground="#34394a")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Configure>", lambda _e: self._fit_view())

        # Right panel
        side = tk.Frame(body, bg=BG_CARD, width=250, padx=12, pady=10)
        side.pack(side="right", fill="y", padx=(10, 0))
        side.pack_propagate(False)

        tk.Label(side, text="Wybrane pole startowe", bg=BG_CARD, fg=ACCENT, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.sel_lbl = tk.Label(side, text="Kliknij pole 1..24 na mapie", bg=BG_CARD, fg=FG_TEXT, font=("Segoe UI", 9))
        self.sel_lbl.pack(anchor="w", pady=(4, 10))

        tk.Label(side, text="Kąt obrotu (stopnie):", bg=BG_CARD, fg=FG_TEXT).pack(anchor="w")
        self.angle_var = tk.DoubleVar(value=0.0)
        self.angle_scale = tk.Scale(
            side, variable=self.angle_var, from_=0, to=360, resolution=1,
            orient="horizontal", length=220, bg=BG_CARD, fg=FG_TEXT,
            troughcolor="#3a3f52", activebackground=ACCENT, highlightthickness=0,
            command=self._on_angle_change,
        )
        self.angle_scale.pack(anchor="w", pady=(2, 10))

        tk.Button(
            side, text="Obróć wybrane o 180°", bg="#3d4254", fg="white", relief="flat",
            padx=10, pady=5, command=self._flip_selected_180
        ).pack(fill="x", pady=4)

        tk.Label(side, text="Rozstaw Auto-Siatki F1:", bg=BG_CARD, fg=ACCENT, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(16, 4))
        tk.Label(side, text="Odstęp między rzędami (m):", bg=BG_CARD, fg=FG_TEXT).pack(anchor="w")
        self.row_spacing_var = tk.DoubleVar(value=2.0)
        tk.Scale(
            side, variable=self.row_spacing_var, from_=1.2, to=4.0, resolution=0.1,
            orient="horizontal", length=220, bg=BG_CARD, fg=FG_TEXT,
            troughcolor="#3a3f52", activebackground=ACCENT, highlightthickness=0,
        ).pack(anchor="w")

        tk.Label(side, text="Szerokość 2 kolumn (m):", bg=BG_CARD, fg=FG_TEXT).pack(anchor="w", pady=(6, 0))
        self.col_offset_var = tk.DoubleVar(value=0.9)
        tk.Scale(
            side, variable=self.col_offset_var, from_=0.4, to=2.5, resolution=0.1,
            orient="horizontal", length=220, bg=BG_CARD, fg=FG_TEXT,
            troughcolor="#3a3f52", activebackground=ACCENT, highlightthickness=0,
        ).pack(anchor="w")

        tk.Label(
            side,
            text="\nLegenda:\n• Szare linie: krawędzie toru\n• Cyjan: linia jazdy AI\n• Zielone: checkpointy (CP1..N)\n• Pomarańczowe strzałki: pola 1..24\n\nPrzeciągnij myszką dowolne pole,\naby je przestawić!",
            bg=BG_CARD, fg="#a0a8bd", justify="left", font=("Segoe UI", 8)
        ).pack(anchor="w", pady=(14, 0))

        self.status_var = tk.StringVar(value="Gotowy.")
        tk.Label(self, textvariable=self.status_var, bg=BG_DARK, fg="#8ce0a0", anchor="w", padx=12, pady=4).pack(fill="x")

    def load_track(self, track: str):
        p = self.game_root / "Data" / "Tracks" / f"{track}_meta.fso"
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
                self.borders.append(pts)
            elif "_aii01" in low and not self.ai_line:
                self.ai_line = pts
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
        self._fit_view()
        self.status_var.set(f"Wczytano {track}_meta.fso ({len(self.grids)} pól startowych, {len(self.checkpoints)} bramek).")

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
        # Borders
        for b in self.borders:
            if len(b) >= 2:
                coords = []
                for p in b:
                    coords.extend(self._w2c(p[0], p[1]))
                self.canvas.create_line(*coords, fill="#5a6278", width=2)

        # AI line
        if len(self.ai_line) >= 2:
            coords = []
            for p in self.ai_line:
                coords.extend(self._w2c(p[0], p[1]))
            self.canvas.create_line(*coords, fill="#227799", width=1, dash=(4, 3))

        # Checkpoints
        for num, _vs, pts in self.checkpoints:
            x0, y0 = self._w2c(pts[0][0], pts[0][1])
            x1, y1 = self._w2c(pts[3][0], pts[3][1])
            color = "#2ecc71" if num == 1 else "#d4ac0d"
            self.canvas.create_line(x0, y0, x1, y1, fill=color, width=3 if num == 1 else 2)
            self.canvas.create_text((x0 + x1) / 2, (y0 + y1) / 2 - 8, text=f"CP{num}", fill=color, font=("Segoe UI", 8, "bold"))

        # Grid positions
        for idx, g in enumerate(self.grids):
            rad = math.radians(g["angle"])
            dx = math.cos(rad) * max(g["half_len"], 0.6)
            dy = math.sin(rad) * max(g["half_len"], 0.6)
            x0, y0 = self._w2c(g["mx"] - dx, g["my"] - dy)
            x1, y1 = self._w2c(g["mx"] + dx, g["my"] + dy)
            is_sel = (idx == self.selected_grid)
            col = "#ff4757" if is_sel else "#ffa502"
            self.canvas.create_line(x0, y0, x1, y1, fill=col, width=3 if is_sel else 2, arrow=tk.LAST, arrowshape=(8, 10, 4))
            mx, my = self._w2c(g["mx"], g["my"])
            self.canvas.create_text(mx, my - 10, text=str(g["num"]), fill="#ffffff" if is_sel else "#ffd380", font=("Segoe UI", 8, "bold"))

    def _on_click(self, event):
        best_i = None
        best_d = 18.0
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
            self.sel_lbl.configure(text="Kliknij pole 1..24 na mapie")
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

    def _auto_align_grid(self):
        """Place all 24 cars in a clean 2-column staggered F1 grid walking backwards along AI line."""
        if len(self.ai_line) < 10 or not self.grids:
            messagebox.showwarning("Brak linii AI", "Nie znaleziono linii AI (aii01) na tym torze.")
            return

        # Find point on AI line closest to current gridpos01
        g0 = self.grids[0]
        n_ai = len(self.ai_line)
        start_idx = min(
            range(n_ai),
            key=lambda i: (self.ai_line[i][0] - g0["mx"]) ** 2 + (self.ai_line[i][1] - g0["my"]) ** 2
        )

        # Build cumulative distance walking BACKWARDS along AI line from start_idx
        row_step = self.row_spacing_var.get()
        col_off = self.col_offset_var.get()

        def sample_back(dist_m: float) -> tuple[float, float, float, float, float]:
            rem = dist_m
            cur = start_idx
            for _ in range(n_ai * 2):
                prv = (cur - 1) % n_ai
                p_cur = self.ai_line[cur]
                p_prv = self.ai_line[prv]
                seg = math.hypot(p_prv[0] - p_cur[0], p_prv[1] - p_cur[1])
                if seg >= rem and seg > 1e-5:
                    t = rem / seg
                    x = p_cur[0] + (p_prv[0] - p_cur[0]) * t
                    y = p_cur[1] + (p_prv[1] - p_cur[1]) * t
                    z = p_cur[2] + (p_prv[2] - p_cur[2]) * t
                    # Forward tangent points from prv -> cur!
                    tx = (p_cur[0] - p_prv[0]) / seg
                    ty = (p_cur[1] - p_prv[1]) / seg
                    return x, y, z, tx, ty
                rem -= seg
                cur = prv
            p = self.ai_line[start_idx]
            return p[0], p[1], p[2], 1.0, 0.0

        for idx, g in enumerate(self.grids):
            # Staggered F1 grid: car 0 at 0m left, car 1 at 0.5*step right, car 2 at 1.0*step left...
            dist = idx * (row_step * 0.65)
            side = -col_off if (idx % 2 == 0) else col_off
            x, y, z, tx, ty = sample_back(dist)
            # Perpendicular right vector = (ty, -tx)
            px, py = x + ty * side, y - tx * side
            g["mx"] = px
            g["my"] = py
            g["z"] = z
            g["angle"] = math.degrees(math.atan2(ty, tx)) % 360.0

        self.redraw()
        self.status_var.set("Ułożono równą 2-rzędową siatkę F1 dla wszystkich 24 pól wzdłuż linii AI! Kliknij 'Zapisz'.")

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
        p = self.game_root / "Data" / "Tracks" / f"{self.track_var.get()}_meta.fso"
        p.write_bytes(self.buf)
        self.status_var.set(f"Zapisano zmiany w {p.name}!")

    def _restore_track(self):
        t = self.track_var.get()
        if restore_track_meta(self.game_root, t):
            self.load_track(t)
            self.status_var.set(f"Przywrócono oryginalny {t}_meta.fso z !Backup_oem.")


if __name__ == "__main__":
    root = tk.Tk()
    root.withdraw()
    game_dir = Path(__file__).resolve().parents[2]
    win = TrackEditorWindow(root, game_dir)
    win.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()

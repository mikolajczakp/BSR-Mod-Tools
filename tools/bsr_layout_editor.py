"""BSR 2D Layout Editor: draw a closed track and build it with `bsr_track_gen`.

The lap is a closed spline through control points (plan view, metres). The first point is the start line, the order of the points is
the direction of travel. Left mouse: move a point; Ctrl + left click: new point on the nearest part of the lap; Delete or double click:
remove; right or middle mouse drag: pan; wheel: zoom. Every option of `bsr_track_gen.Layout` (width, fence, curbs, gates, racing line,
hills, trees, lamps, ads, cones, start lights, grid marks) is on the right. "Test in game" generates the track and installs it over the
donor track `real80` (originals are kept in `BSR_AI_WORKSPACE\\CUSTOM_TRACKS\\_originals`; "Restore" puts them back).

    python bsr_layout_editor.py [game_root] [layout.json]
"""

from __future__ import annotations

import copy
import math
import queue
import re
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import bsr_track_gen as T
import bsr_editor_diagnostics as D

BG_DARK = "#181a22"
BG_CARD = "#232632"
FG_TEXT = "#ebedf5"
FG_MUTED = "#9aa0b4"
ACCENT = "#3b9eff"
GAME_EXE = "Big Scale Racing.exe"
WORK_SUBDIR = ("BSR_AI_WORKSPACE", "CUSTOM_TRACKS")
SNAP = 0.5          # control points snap to this grid (m)


def game_running() -> bool:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH"], capture_output=True, text=True, timeout=10, creationflags=flags).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return GAME_EXE.lower() in out.lower()


def set_ground3d_marker(game_root: Path, on: bool) -> str:
    """The marker file `bamms_ground3d.txt` makes the mod (bamms.dll, from the build `ground3d1`) switch the engine to the height-aware ground
    query, which a track with a bridge needs; the first-triangle query of the engine puts a car on a bridge down on the road below it."""
    marker = Path(game_root) / "bamms_ground3d.txt"
    if on:
        marker.write_text("Marker for bamms.dll: the installed custom track has crossings (bridges), so the mod keeps the engine's height-aware "
                          "ground query switched on. Written by bsr_layout_editor.py.\n", encoding="utf-8")
        return "Tor ma skrzyżowania: zapisano bamms_ground3d.txt (mod przełącza silnik na zapytanie o grunt z wysokością; potrzebna DLL 'ground3d1')."
    if marker.exists():
        marker.unlink()
        return "Usunięto bamms_ground3d.txt (tor bez skrzyżowań)."
    return "Tor bez skrzyżowań: znacznik bamms_ground3d.txt nie jest potrzebny."


def set_custom_active(game_root: Path, name: str) -> str:
    """Writes `custom=<name>` into `bsr_mod.ini` (an empty name switches back). While it names an installed custom track, the mod (bamms.dll)
    reads the files of the track REAL80 from `CustomTracks\\<name>`; the other tracks stay as they are."""
    ini = Path(game_root) / "bsr_mod.ini"
    lines = ini.read_text(encoding="utf-8").splitlines() if ini.exists() else []
    lines = [ln for ln in lines if not ln.strip().lower().startswith("custom=")]
    lines.append(f"custom={name}")
    ini.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"Włączono tor własny '{name}' dla toru REAL80 (bsr_mod.ini)." if name else "Wyłączono tor własny: REAL80 jest oryginalny (bsr_mod.ini)."


def _num(text: str, default: float) -> float:
    try:
        return float(str(text).replace(",", "."))
    except ValueError:
        return default


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _dist_point_segment(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy
    t = 0.0 if ll == 0 else _clamp(((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll, 0.0, 1.0)
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


class LayoutEditorWindow(tk.Toplevel):
    def __init__(self, master, game_root: Path, layout: "T.Layout | None" = None):
        super().__init__(master)
        self.game_root = Path(game_root)
        self.work = self.game_root.joinpath(*WORK_SUBDIR)
        self.title("BSR Edytor własnych tras (2D)")
        self.geometry(f"1280x{max(600, min(820, self.winfo_screenheight() - 90))}")
        self.configure(bg=BG_DARK)
        self.layout = layout or copy.deepcopy(T.DEMO)
        if self.layout.name == "demo":
            self.layout.name = "moj_tor"
        self.ring: "T.Ring | None" = None
        self.sel: "int | None" = None
        self.drag: "int | None" = None
        self.zoom = 4.0
        self.vx = self.vy = 0.0
        self.cw, self.ch = 860, 600
        self.busy = False
        self.queue: "queue.Queue" = queue.Queue()
        self._pan: "tuple[int, int] | None" = None
        self._check_job = None
        self._quiet = False
        self._info: list[tuple[str, str]] = []
        self._marks: list[tuple[int, str]] = []
        self._plan: list = []
        self._last_check = None
        self._last_error = {}
        self._install_callback_log()
        self._event("editor_open")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._build_ui()
        self._push_vars()
        self.rebuild()
        self.after(100, self.fit_view)

    # ---------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        style = ttk.Style(self)
        style.configure("Ed.TLabel", background=BG_CARD, foreground=FG_TEXT, font=("Segoe UI", 9))
        style.configure("Ed.TCheckbutton", background=BG_CARD, foreground=FG_TEXT, font=("Segoe UI", 9))
        style.configure("Ed.TLabelframe", background=BG_CARD, foreground=ACCENT)
        style.configure("Ed.TLabelframe.Label", background=BG_CARD, foreground=ACCENT, font=("Segoe UI", 9, "bold"))
        left = tk.Frame(self, bg=BG_DARK)
        left.pack(side="left", fill="both", expand=True, padx=(8, 4), pady=8)
        right = tk.Frame(self, bg=BG_CARD, width=330)
        right.pack(side="right", fill="y", padx=(4, 8), pady=8)
        right.pack_propagate(False)

        self.canvas = tk.Canvas(left, bg="#10121a", highlightthickness=0, width=860, height=400)
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Control-ButtonPress-1>", self._ctrl_press)
        self.canvas.bind("<Double-ButtonPress-1>", self._double)
        for b in (2, 3):
            self.canvas.bind(f"<ButtonPress-{b}>", self._pan_start)
            self.canvas.bind(f"<B{b}-Motion>", self._pan_move)
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.bind("<Delete>", self._delete_key)
        self.bind("<Key>", self._key)

        bar = tk.Frame(left, bg=BG_DARK)
        for text, cmd in (("Ustaw zaznaczony punkt jako start", self.make_start), ("Odwróć kierunek jazdy", self.reverse), ("Dopasuj widok", self.fit_view)):
            tk.Button(bar, text=text, command=cmd, bg="#3a3f55", fg="white", relief="flat", padx=8, pady=2).pack(side="left", padx=(0, 6))
        self.profile = tk.Canvas(left, bg="#10121a", highlightthickness=0, height=110)
        self._prof_pts: list[tuple[float, float]] = []
        self._prof_axes = (-0.5, 2.0)
        self._prof_range: "tuple[float, float] | None" = None
        self._prof_drag: "int | None" = None
        self.profile.bind("<ButtonPress-1>", self._prof_press)
        self.profile.bind("<B1-Motion>", self._prof_motion)
        self.profile.bind("<ButtonRelease-1>", self._prof_release)
        self.log = tk.Text(left, height=7, bg="#0c0e14", fg="#c8f0d0", font=("Consolas", 9), relief="flat")
        self.log.pack(side="bottom", fill="x", pady=(4, 0))
        self.profile.pack(side="bottom", fill="x", pady=(4, 0))
        bar.pack(side="bottom", fill="x", pady=(4, 0))
        self.canvas.pack(fill="both", expand=True)
        self._log("Przeciągnij punkt, Ctrl+klik = nowy punkt, Delete / dwuklik = usuń, PPM = przesuwanie widoku, kółko = zoom.")

        self.tabs = ttk.Notebook(right)
        self.tabs.pack(side="top", fill="x", padx=4, pady=(6, 0))

        def box(title: str, tab: bool = True) -> tk.Widget:
            if tab:
                f = tk.Frame(self.tabs, bg=BG_CARD)
                self.tabs.add(f, text=title.split(" (")[0])
                return f
            f = ttk.LabelFrame(right, text=title, style="Ed.TLabelframe")
            f.pack(side="bottom", fill="x", padx=8, pady=(6, 0))
            return f

        self.vars: dict[str, tk.Variable] = {}

        def entry(parent, row: int, label: str, key: str, init, width: int = 8, spin: "tuple | None" = None) -> None:
            ttk.Label(parent, text=label, style="Ed.TLabel").grid(row=row, column=0, sticky="w", padx=4, pady=2)
            var = tk.StringVar(value=str(init))
            self.vars[key] = var
            if spin:
                w = tk.Spinbox(parent, from_=spin[0], to=spin[1], increment=spin[2], textvariable=var, width=width, bg="#2e3242", fg=FG_TEXT, buttonbackground=BG_CARD, insertbackground=FG_TEXT, relief="flat")
            else:
                w = tk.Entry(parent, textvariable=var, width=width + 8, bg="#2e3242", fg=FG_TEXT, insertbackground=FG_TEXT, relief="flat")
            w.grid(row=row, column=1, sticky="e", padx=4, pady=2)
            parent.columnconfigure(0, weight=1)
            var.trace_add("write", self._on_change)

        def check(parent, row: int, label: str, key: str, init: bool) -> None:
            var = tk.BooleanVar(value=init)
            self.vars[key] = var
            ttk.Checkbutton(parent, text=label, variable=var, style="Ed.TCheckbutton").grid(row=row, column=0, columnspan=2, sticky="w", padx=4)
            var.trace_add("write", self._on_change)

        L = self.layout
        d = {**T.DECOR_DEFAULT, **L.decor}
        b = box("Tor")
        entry(b, 0, "Nazwa", "name", L.name, 8)
        entry(b, 1, "Szerokość jezdni (m)", "width", L.width, spin=(4, 12, 0.5))
        entry(b, 2, "Odstęp płotu od jezdni (m)", "gap", L.fence_gap, spin=(1, 8, 0.5))
        entry(b, 3, "Bramki (4 do 16)", "gates", L.gates, spin=(4, 16, 1))
        entry(b, 4, "Linia wyścigowa AI (0 do 100 %)", "racing", round(L.racing_line * 100), spin=(0, 100, 10))
        check(b, 5, "Płot z kolizją", "walls", L.walls)
        check(b, 6, "Krawężniki w zakrętach", "curbs", L.curbs)
        check(b, 7, "Znaczniki pól startowych", "marks", L.grid_marks)
        entry(b, 8, "Góry w tle (0 = brak, 3 = wysokie)", "mount", L.mountains, spin=(0, 3, 1))
        b = box("Wzniesienia")
        check(b, 0, "Wzniesienia włączone", "hills", bool(L.heights))
        entry(b, 1, "Maks. nachylenie (%)", "grade", round(L.max_grade * 100), spin=(1, 15, 1))
        entry(b, 2, "Wysokość zaznaczonego punktu (m)", "height", "0.0", spin=(-5, 15, 0.1))
        entry(b, 3, "Losowe wzniesienia: wysokość (m)", "amp", "2.0", spin=(0.5, 10, 0.5))
        self.hint = ttk.Label(b, text="", style="Ed.TLabel", foreground=FG_MUTED, wraplength=300, justify="left")
        self.hint.grid(row=4, column=0, columnspan=2, sticky="w", padx=4)
        hb = tk.Frame(b, bg=BG_CARD)
        hb.grid(row=5, column=0, columnspan=2, sticky="ew", padx=4, pady=3)
        for text, cmd in (("Losuj wzniesienia", self.random_hills), ("Wyzeruj", self.flatten)):
            tk.Button(hb, text=text, command=cmd, bg="#3a3f55", fg="white", relief="flat", padx=8, pady=2).pack(side="left", padx=(0, 6))
        self._seed = 1
        b = box("Dekoracje (odstęp w metrach, 0 = brak)")
        entry(b, 0, "Drzewa co", "trees", d["trees"], spin=(0, 100, 2))
        entry(b, 1, "Lampy co", "lamps", d["lamps"], spin=(0, 200, 4))
        entry(b, 2, "Reklamy co", "ads", d["ads"], spin=(0, 50, 1))
        check(b, 3, "Pachołki przy bramkach", "cones", bool(d["cones"]))
        check(b, 4, "Światła startowe", "lights", bool(d["lights"]))
        check(b, 5, "Pokaż dekoracje na planie", "show", True)
        b = box("Skrzyżowania")
        self.cr_list = tk.Listbox(b, height=4, bg="#2e3242", fg=FG_TEXT, selectbackground=ACCENT, relief="flat", exportselection=False, width=40)
        self.cr_list.grid(row=0, column=0, columnspan=2, sticky="ew", padx=4, pady=(6, 2))
        self.cr_list.bind("<<ListboxSelect>>", self._cr_select)
        self.cr_mode = tk.StringVar(value="most")
        self.cr_up = tk.IntVar(value=1)
        self._cr_items: list = []
        ttk.Radiobutton(b, text="Most (jeden odcinek jedzie nad drugim)", variable=self.cr_mode, value="most", command=self._cr_change).grid(row=1, column=0, columnspan=2, sticky="w", padx=4)
        ttk.Radiobutton(b, text="Bez mostu (obie drogi na jednej wysokości)", variable=self.cr_mode, value="poziom", command=self._cr_change).grid(row=2, column=0, columnspan=2, sticky="w", padx=4)
        self.cr_up0 = ttk.Radiobutton(b, text="Wyżej: pierwszy odcinek", variable=self.cr_up, value=0, command=self._cr_change)
        self.cr_up0.grid(row=3, column=0, columnspan=2, sticky="w", padx=4, pady=(6, 0))
        self.cr_up1 = ttk.Radiobutton(b, text="Wyżej: drugi odcinek", variable=self.cr_up, value=1, command=self._cr_change)
        self.cr_up1.grid(row=4, column=0, columnspan=2, sticky="w", padx=4)
        ttk.Label(b, text="Skrzyżowania wykrywane są same, gdy odcinki toru się przetną (pod kątem co najmniej 30°). Przy moście wyższy odcinek\n"
                          "sam się podnosi i dostaje zjazdy, przy skrzyżowaniu bez mostu obie drogi dostają wspólną wysokość.",
                  style="Ed.TLabel", foreground=FG_MUTED, wraplength=300, justify="left").grid(row=5, column=0, columnspan=2, sticky="w", padx=4, pady=6)
        b = box("Plik i gra", tab=False)
        grid = tk.Frame(b, bg=BG_CARD)
        grid.grid(row=0, column=0, sticky="ew", padx=4, pady=4)
        buttons = (("Nowy", self.new_layout, "#3a3f55"), ("Otwórz…", self.open_layout, "#3a3f55"), ("Zapisz…", self.save_layout, "#3a3f55"),
                   ("Generuj", lambda: self.start_job(False), "#1f7a8c"), ("Zainstaluj w grze", lambda: self.start_job(True), "#27ae60"),
                   ("Przywróć oryginał", self.restore_original, "#c0392b"))
        for i, (text, cmd, color) in enumerate(buttons):
            tk.Button(grid, text=text, command=cmd, bg=color, fg="white", relief="flat", padx=6, pady=4, font=("Segoe UI", 9, "bold")).grid(row=i // 3, column=i % 3, padx=2, pady=2, sticky="ew")
        self.status = ttk.Label(right, text="", style="Ed.TLabel", wraplength=310, justify="left")
        self.status.pack(side="bottom", fill="x", padx=10, pady=8)

    def _event(self, action, **fields):
        D.event(self.game_root, action, track=self.layout.name, **fields)

    def _on_destroy(self, event):
        if event.widget is self:
            self._event("editor_close", busy=self.busy)

    def _install_callback_log(self):
        # Tk routes all child callback failures to its root. Only record frames
        # belonging to this editor and preserve the host's normal error handling.
        root = self._root()
        if getattr(root, "_bsr_layout_errors", False):
            return
        original = root.report_callback_exception

        def handle(kind, exc, tb):
            try:
                for frame, _ in traceback.walk_tb(tb):
                    window = frame.f_locals.get("self")
                    if isinstance(window, LayoutEditorWindow):
                        D.event(window.game_root, "callback_error", callback=frame.f_code.co_name,
                                traceback="".join(traceback.format_exception(kind, exc, tb)))
                        break
            finally:
                original(kind, exc, tb)

        root.report_callback_exception = handle
        root._bsr_layout_errors = True

    def _preview_error(self, action):
        detail = traceback.format_exc()
        if self._last_error.get(action) != detail:
            self._last_error[action] = detail
            self._event(action, traceback=detail)

    def _log(self, text: str) -> None:
        self._event("message", text=text)
        self.log.insert("end", text + "\n")
        self.log.see("end")

    # ---------------------------------------------------------------- layout <-> variables
    def _push_vars(self) -> None:
        """Layout -> widgets (after a new layout is loaded)."""
        L = self.layout
        d = {**T.DECOR_DEFAULT, **L.decor}
        self._quiet = True
        try:
            for key, val in (("name", L.name), ("width", L.width), ("gap", L.fence_gap), ("gates", L.gates), ("racing", round(L.racing_line * 100)),
                             ("walls", L.walls), ("curbs", L.curbs), ("marks", L.grid_marks), ("hills", bool(L.heights)), ("grade", round(L.max_grade * 100)),
                             ("mount", L.mountains),
                             ("trees", d["trees"]), ("lamps", d["lamps"]), ("ads", d["ads"]), ("cones", bool(d["cones"])), ("lights", bool(d["lights"]))):
                self.vars[key].set(val)
        finally:
            self._quiet = False
        self._sel_changed()

    def _on_change(self, *_args) -> None:
        if self._quiet or self.busy:
            return
        v = self.vars
        L = self.layout
        L.name = v["name"].get()
        L.width = _clamp(_num(v["width"].get(), L.width), 3.0, 14.0)
        L.fence_gap = _clamp(_num(v["gap"].get(), L.fence_gap), 0.5, 12.0)
        L.gates = int(_clamp(_num(v["gates"].get(), L.gates), 4, 16))
        L.racing_line = _clamp(_num(v["racing"].get(), L.racing_line * 100) / 100.0, 0.0, 1.0)
        L.walls, L.curbs, L.grid_marks = bool(v["walls"].get()), bool(v["curbs"].get()), bool(v["marks"].get())
        L.mountains = int(_clamp(_num(v["mount"].get(), L.mountains), 0, 3))
        L.max_grade = _clamp(_num(v["grade"].get(), L.max_grade * 100) / 100.0, 0.01, 0.15)
        L.decor = {"trees": _clamp(_num(v["trees"].get(), 12), 0, 100), "lamps": _clamp(_num(v["lamps"].get(), 36), 0, 400),
                   "ads": _clamp(_num(v["ads"].get(), 5), 0, 100), "cones": int(bool(v["cones"].get())), "lights": int(bool(v["lights"].get()))}
        want_hills = bool(v["hills"].get())
        if want_hills and not L.heights:
            L.heights = [0.0] * len(L.ctrl)
        elif not want_hills and L.heights:
            L.heights = []
        if self.sel is not None and L.heights and self.sel < len(L.heights):
            h = round(_clamp(_num(v["height"].get(), L.heights[self.sel]), -5.0, 15.0), 3)
            if abs(h - L.heights[self.sel]) > 0.004:
                self.set_height(self.sel, h, rebuild=False)
        self.rebuild()

    def _sel_changed(self) -> None:
        L = self.layout
        self._quiet = True
        try:
            if self.sel is not None and L.heights and self.sel < len(L.heights):
                self.vars["height"].set(f"{L.heights[self.sel]:.1f}")
        finally:
            self._quiet = False
        self._update_hint()

    def _update_hint(self) -> None:
        L = self.layout
        if self.ring is None or self.sel is None or not L.heights:
            self.hint.configure(text="Włącz wzniesienia i zaznacz punkt." if not L.heights else "Zaznacz punkt.")
            return
        try:
            lo, hi = T.height_range(L.heights, self.ring.knot_s, self.ring.length, L.max_grade, self.sel)
            self.hint.configure(text=f"Punkt {self.sel}: dozwolone {lo:.1f} do {hi:.1f} m przy sąsiadach")
        except Exception:      # noqa: BLE001 - a hint only
            self._preview_error("height_hint_error")
            self.hint.configure(text="")

    # ---------------------------------------------------------------- geometry
    def rebuild(self) -> None:
        L = self.layout
        try:
            T.set_gates(L.gates)
            self.ring = T.build_ring(L, crossings=self.drag is None)
            self.ring.hills = None
            self._plan = []
            if self.vars["show"].get() and self.drag is None:
                try:
                    self._plan = T.decor_plan(L, self.ring)
                except Exception:      # noqa: BLE001 - decorations are only a preview
                    self._preview_error("decor_preview_error")
                    self._plan = []
        except Exception as err:      # noqa: BLE001
            self._preview_error("ring_error")
            self.ring = None
            self._marks = []
            self._info = [(f"Nie można zbudować pętli: {err}", "#ff7a7a")]
        if self.drag is None:
            self._cr_refresh()
        self.redraw()
        self._update_hint()
        if self._check_job is not None:
            self.after_cancel(self._check_job)
        self._check_job = self.after(350, self.checks)

    # ---------------------------------------------------------------- crossings
    def _cr_refresh(self) -> None:
        items = list(self.ring.crossings) if self.ring is not None else []
        keep = self.cr_list.curselection()
        self._cr_items = items
        self.cr_list.delete(0, "end")
        for cr in items:
            up = cr.a if cr.upper == 0 else cr.b
            self.cr_list.insert("end", f"Punkty {cr.a} i {cr.b}: {'most' if cr.mode == 'most' else 'bez mostu'}, wyżej przy punkcie {up}")
        if items:
            idx = keep[0] if keep and keep[0] < len(items) else 0
            self.cr_list.selection_set(idx)
            self._cr_load(idx)

    def _cr_load(self, idx: int) -> None:
        cr = self._cr_items[idx]
        self.cr_mode.set(cr.mode)
        self.cr_up.set(cr.upper)
        self.cr_up0.configure(text=f"Wyżej: odcinek przy punkcie {cr.a}")
        self.cr_up1.configure(text=f"Wyżej: odcinek przy punkcie {cr.b}")

    def _cr_select(self, _event=None) -> None:
        sel = self.cr_list.curselection()
        if sel and sel[0] < len(self._cr_items):
            self._cr_load(sel[0])

    def _cr_change(self) -> None:
        sel = self.cr_list.curselection()
        if not sel or sel[0] >= len(self._cr_items) or self.busy:
            return
        cr = self._cr_items[sel[0]]
        entry = next((e for e in self.layout.crossings if int(e.get("a", -9)) == cr.a and int(e.get("b", -9)) == cr.b), None)
        if entry is None:
            entry = {"a": cr.a, "b": cr.b}
            self.layout.crossings.append(entry)
        entry["mode"], entry["upper"] = self.cr_mode.get(), int(self.cr_up.get())
        self._event("crossing", setting=entry)
        self.rebuild()

    def checks(self) -> None:
        self._check_job = None
        L, ring = self.layout, self.ring
        if ring is None:
            return
        info = [(f"Długość pętli {ring.length:.0f} m, {len(L.ctrl)} punktów, najciaśniejszy zakręt: promień {ring.min_radius():.1f} m", FG_TEXT)]
        colors = {"błąd": "#ff7a7a", "uwaga": "#ffb347", "info": "#9ad0ff"}
        marks: list[tuple[int, str]] = []
        findings = T.analyze(L, ring, on_error=self._preview_error)
        snapshot = L.to_json()
        if snapshot != self._last_check:
            self._event("layout_check", points=len(L.ctrl), length_m=round(ring.length, 2),
                        width=L.width, gates=L.gates, hills=bool(L.heights), issues=findings)
            self._last_check = snapshot
        for level, text, pts in findings:
            info.append((f"{level.upper()}: {text}", colors.get(level, FG_TEXT)))
            marks += [(i, colors.get(level, FG_TEXT)) for i in pts]
        self._info = info
        self._marks = marks
        self.redraw()

    # ---------------------------------------------------------------- drawing
    def w2s(self, x: float, y: float) -> tuple[float, float]:
        return self.cw / 2 + (x - self.vx) * self.zoom, self.ch / 2 - (y - self.vy) * self.zoom

    def s2w(self, sx: float, sy: float) -> tuple[float, float]:
        return self.vx + (sx - self.cw / 2) / self.zoom, self.vy - (sy - self.ch / 2) / self.zoom

    def _on_resize(self, event) -> None:
        self.cw, self.ch = max(100, event.width), max(100, event.height)
        self.redraw()

    def fit_view(self) -> None:
        pts = self.layout.ctrl
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        bw, bh = max(20.0, max(xs) - min(xs) + 40.0), max(20.0, max(ys) - min(ys) + 40.0)
        self.vx, self.vy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        self.zoom = _clamp(min(self.cw / bw, self.ch / bh), 0.3, 60.0)
        self.redraw()

    def redraw(self) -> None:
        c = self.canvas
        c.delete("all")
        L, ring = self.layout, self.ring
        step = 10.0 if self.zoom >= 3 else 50.0
        x0, y1 = self.s2w(0, 0)
        x1, y0 = self.s2w(self.cw, self.ch)
        gx = math.floor(x0 / step) * step
        while gx <= x1:
            sx, _ = self.w2s(gx, 0)
            c.create_line(sx, 0, sx, self.ch, fill="#1c2030")
            gx += step
        gy = math.floor(y0 / step) * step
        while gy <= y1:
            _, sy = self.w2s(0, gy)
            c.create_line(0, sy, self.cw, sy, fill="#1c2030")
            gy += step
        if ring is not None:
            n = max(8, int(ring.length))
            centre = [ring.pos(ring.length * k / n) for k in range(n + 1)]
            flat = [v for p in centre for v in self.w2s(*p)]
            c.create_line(*flat, fill="#585e74", width=max(2.0, L.width * self.zoom), capstyle="round", joinstyle="round")
            for zones, color in ((ring.bridge_zones, "#a88f4a"), (ring.level_zones, "#4f78a8")):
                for lo, hi in zones:
                    m = max(2, int(hi - lo))
                    zp = [v for k in range(m + 1) for v in self.w2s(*ring.pos(lo + (hi - lo) * k / m))]
                    c.create_line(*zp, fill=color, width=max(2.0, L.width * self.zoom), capstyle="butt")
            if L.walls:
                off = L.width / 2 + L.fence_gap
                for side in (1, -1):
                    pts = [ring.offset(ring.length * k / n, side * off) for k in range(n + 1)]
                    c.create_line(*[v for p in pts for v in self.w2s(*p)], fill="#e0662e", width=1)
            c.create_line(*flat, fill="#8890aa", dash=(4, 4))
            for cr in ring.crossings:
                sx, sy = self.w2s(cr.x, cr.y)
                c.create_line(sx - 9, sy - 9, sx + 9, sy + 9, fill="#ffd24d", width=3)
                c.create_line(sx - 9, sy + 9, sx + 9, sy - 9, fill="#ffd24d", width=3)
                c.create_text(sx + 12, sy + 12, text="most" if cr.mode == "most" else "bez mostu", fill="#ffd24d", font=("Segoe UI", 8, "bold"), anchor="w")
            for pl in self._plan:
                sx, sy = self.w2s(pl.x, pl.y)
                if pl.kind == "tree":
                    r = max(2.0, 1.6 * pl.scale * self.zoom)
                    c.create_oval(sx - r, sy - r, sx + r, sy + r, fill="#2f7d3c", outline="")
                elif pl.kind == "lamp":
                    c.create_oval(sx - 2, sy - 2, sx + 2, sy + 2, fill="#f0e060", outline="")
                elif pl.kind == "cone":
                    c.create_polygon(sx, sy - 4, sx - 3, sy + 3, sx + 3, sy + 3, fill="#ff8c1a", outline="")
                elif pl.kind == "light":
                    c.create_rectangle(sx - 3, sy - 3, sx + 3, sy + 3, fill="#ff3030", outline="")
            s0 = T.STRIPE_T / 2
            for k in range(L.gates):
                s = s0 if k == 0 else T.gate_s(ring.length, k)
                (ax, ay), (bx, by) = ring.offset(s, L.width / 2), ring.offset(s, -L.width / 2)
                p, q = self.w2s(ax, ay), self.w2s(bx, by)
                c.create_line(*p, *q, fill="#ffffff" if k == 0 else "#f5d742", width=3 if k == 0 else 2)
                if k:
                    c.create_text((p[0] + q[0]) / 2, (p[1] + q[1]) / 2 - 10, text=str(k + 1), fill="#f5d742", font=("Segoe UI", 8))
            x, y, tx, ty = ring.at(8.0)
            hx, hy = self.w2s(x, y)
            ex, ey = self.w2s(x + tx * 2.5, y + ty * 2.5)
            c.create_line(hx, hy, ex, ey, fill="#78f0a0", width=3, arrow="last")
        hilly = bool(L.heights) and len(L.heights) == len(L.ctrl)
        for i, (x, y) in enumerate(L.ctrl):
            sx, sy = self.w2s(x, y)
            fill = "#ffe14d" if i == self.sel else "#27ae60" if i == 0 else "#ffffff"
            for j, color in self._marks:
                if j == i:
                    c.create_oval(sx - 12, sy - 12, sx + 12, sy + 12, outline=color, width=3)
            c.create_oval(sx - 6, sy - 6, sx + 6, sy + 6, fill=fill, outline="#10121a", width=2)
            label = str(i) + (f"  {L.heights[i]:+.1f} m" if hilly else "")
            c.create_text(sx + 10, sy - 10, text=label, fill="#c8cde0", font=("Segoe UI", 8), anchor="w")
        yy = 8
        for text, color in self._info:
            item = c.create_text(10, yy, text=text, fill=color, anchor="nw", font=("Segoe UI", 9), width=max(200, self.cw - 30))
            box = c.bbox(item)
            yy = (box[3] if box else yy + 16) + 2
        self._draw_profile()

    def _draw_profile(self) -> None:
        p = self.profile
        p.delete("all")
        L, ring = self.layout, self.ring
        w = max(100, p.winfo_width())
        h = max(60, p.winfo_height())
        self._prof_pts = []
        if ring is None or not L.heights:
            p.create_text(8, h / 2, text="Profil wysokości: tor płaski (włącz wzniesienia albo kliknij 'Losuj wzniesienia')", fill=FG_MUTED, anchor="w", font=("Segoe UI", 9))
            return
        n = 200
        zs = [ring.z(ring.length * k / n) for k in range(n + 1)]
        if self._prof_range is not None:
            lo, hi = self._prof_range
        else:
            lo, hi = min(zs + L.heights + [0.0]) - 0.3, max(zs + L.heights + [1.0]) + 0.3
        self._prof_axes = (lo, hi)
        span = max(0.5, hi - lo)

        def yy(z: float) -> float:
            return h - 8 - (h - 16) * (z - lo) / span

        pts = []
        for k, z in enumerate(zs):
            pts += [6 + (w - 12) * k / n, yy(z)]
        p.create_line(6, yy(0.0), w - 6, yy(0.0), fill="#3a3f55")
        p.create_line(*pts, fill="#78d2ff", width=2)
        for i, s in enumerate(ring.knot_s):
            x, y = 6 + (w - 12) * s / ring.length, yy(L.heights[i])
            self._prof_pts.append((x, y))
            c = "#ffe14d" if i == self.sel else "#27ae60" if i == 0 else "#ffffff"
            p.create_oval(x - 5, y - 5, x + 5, y + 5, fill=c, outline="#10121a")
            p.create_text(x, y - 12, text=str(i), fill="#8a90a8", font=("Segoe UI", 7))
        p.create_text(8, 3, text=f"Profil wysokości {min(zs):.2f} do {max(zs):.2f} m: przeciągnij punkt w górę lub w dół, sąsiednie punkty dopasują się same", fill=FG_MUTED, anchor="nw", font=("Segoe UI", 8))

    # ---------------------------------------------------------------- mouse and keys
    def _hit(self, sx: float, sy: float) -> "int | None":
        best, bd = None, 10.0
        for i, (x, y) in enumerate(self.layout.ctrl):
            px, py = self.w2s(x, y)
            d = math.hypot(px - sx, py - sy)
            if d < bd:
                best, bd = i, d
        return best

    def _press(self, event) -> None:
        self.canvas.focus_set()
        if self.busy:
            return
        self.sel = self.drag = self._hit(event.x, event.y)
        self._sel_changed()
        self.redraw()

    def _motion(self, event) -> None:
        if self.drag is None or self.busy:
            return
        x, y = self.s2w(event.x, event.y)
        self.layout.ctrl[self.drag] = (round(x / SNAP) * SNAP, round(y / SNAP) * SNAP)
        self.rebuild()

    def _release(self, _event) -> None:
        if self.drag is not None:
            self._event("point_move", index=self.drag, xy=self.layout.ctrl[self.drag])
            self.drag = None
            self.rebuild()

    def _ctrl_press(self, event) -> None:
        self.canvas.focus_set()
        if self.busy:
            return
        x, y = self.s2w(event.x, event.y)
        ctrl = self.layout.ctrl
        n = len(ctrl)
        i = min(range(n), key=lambda k: _dist_point_segment((x, y), ctrl[k], ctrl[(k + 1) % n]))
        ctrl.insert(i + 1, (round(x / SNAP) * SNAP, round(y / SNAP) * SNAP))
        hs = self.layout.heights
        if hs:
            hs.insert(i + 1, round((hs[i] + hs[(i + 1) % n]) / 2, 3))
        self._event("point_add", index=i+1, xy=ctrl[i+1])
        self.sel = i + 1
        self._sel_changed()
        self.rebuild()

    def _double(self, event) -> None:
        i = self._hit(event.x, event.y)
        if i is not None:
            self.sel = i
            self.delete_selected()

    def _delete_key(self, _event) -> None:
        if not isinstance(self.focus_get(), (tk.Entry, tk.Spinbox)):
            self.delete_selected()

    def delete_selected(self) -> None:
        L = self.layout
        if self.busy or self.sel is None:
            return
        if len(L.ctrl) <= 4:
            self.status.configure(text="Tor musi mieć co najmniej 4 punkty.")
            return
        self._event("point_delete", index=self.sel)
        del L.ctrl[self.sel]
        if L.heights:
            del L.heights[self.sel]
        self.sel = None
        self._sel_changed()
        self.rebuild()

    def _pan_start(self, event) -> None:
        self._pan = (event.x, event.y)

    def _pan_move(self, event) -> None:
        if self._pan is None:
            return
        self.vx -= (event.x - self._pan[0]) / self.zoom
        self.vy += (event.y - self._pan[1]) / self.zoom
        self._pan = (event.x, event.y)
        self.redraw()

    def _wheel(self, event) -> None:
        wx, wy = self.s2w(event.x, event.y)
        self.zoom = _clamp(self.zoom * (1.15 ** (event.delta / 120.0)), 0.3, 60.0)
        self.vx = wx - (event.x - self.cw / 2) / self.zoom
        self.vy = wy + (event.y - self.ch / 2) / self.zoom
        self.redraw()

    def _key(self, event) -> None:
        if isinstance(self.focus_get(), (tk.Entry, tk.Spinbox)) or self.sel is None or self.busy:
            return
        L = self.layout
        dx = dy = 0.0
        if event.keysym == "Left":
            dx = -SNAP
        elif event.keysym == "Right":
            dx = SNAP
        elif event.keysym == "Up":
            dy = SNAP
        elif event.keysym == "Down":
            dy = -SNAP
        elif event.keysym in ("Prior", "Next") and L.heights:
            self.set_height(self.sel, L.heights[self.sel] + (0.1 if event.keysym == "Prior" else -0.1))
            return
        if dx or dy:
            x, y = L.ctrl[self.sel]
            L.ctrl[self.sel] = (x + dx, y + dy)
            self.rebuild()

    # ---------------------------------------------------------------- heights
    def set_height(self, i: int, value: float, rebuild: bool = True) -> None:
        """Sets the height of control point i; the neighbours follow so that the road rises and falls gently (a ramp on both sides)."""
        L = self.layout
        if not L.heights or self.ring is None or self.busy:
            return
        soft = max(0.02, L.max_grade * 0.6)
        value = round(_clamp(value, -5.0, 15.0), 3)
        L.heights = [round(h, 3) for h in T.propagate_height(L.heights, self.ring.knot_s, self.ring.length, i, value, soft)]
        self._sel_changed()
        if rebuild:
            self.rebuild()

    def random_hills(self) -> None:
        if self.busy:
            return
        L = self.layout
        amp = _clamp(_num(self.vars["amp"].get(), 2.0), 0.5, 10.0)
        L.heights = T.auto_heights(L, amp, self._seed)
        self._log(f"Losowe wzniesienia, wariant {self._seed}: wysokość drogi 0 do {max(L.heights):.1f} m. Kliknij ponownie dla innego wariantu.")
        self._seed += 1
        self._quiet = True
        try:
            self.vars["hills"].set(True)
        finally:
            self._quiet = False
        self._sel_changed()
        self.rebuild()

    def flatten(self) -> None:
        if self.busy:
            return
        if self.layout.heights:
            self._event("flatten")
            self.layout.heights = [0.0] * len(self.layout.ctrl)
        self.rebuild()

    def _prof_press(self, event) -> None:
        if self.busy or not self.layout.heights or self.ring is None:
            return
        best, bd = None, 12.0
        for i, (x, y) in enumerate(self._prof_pts):
            d = math.hypot(x - event.x, y - event.y)
            if d < bd:
                best, bd = i, d
        if best is not None:
            self.sel = self._prof_drag = best
            self._prof_range = self._prof_axes
            self._sel_changed()
            self.redraw()

    def _prof_motion(self, event) -> None:
        if self._prof_drag is None or self._prof_range is None:
            return
        lo, hi = self._prof_range
        h = max(60, self.profile.winfo_height())
        z = lo + (h - 8 - event.y) / (h - 16) * (hi - lo)
        self.set_height(self._prof_drag, round(z * 10) / 10)

    def _prof_release(self, _event) -> None:
        if self._prof_drag is not None:
            self._event("height_drag", index=self._prof_drag)
        self._prof_drag = None
        self._prof_range = None
        self.redraw()

    # ---------------------------------------------------------------- point operations
    def make_start(self) -> None:
        L = self.layout
        if self.busy or self.sel is None or self.sel == 0:
            return
        k = self.sel
        self._event("start_point", index=k)
        L.ctrl = L.ctrl[k:] + L.ctrl[:k]
        if L.heights:
            L.heights = L.heights[k:] + L.heights[:k]
        self.sel = 0
        self.rebuild()

    def reverse(self) -> None:
        L = self.layout
        if self.busy:
            return
        self._event("reverse")
        L.ctrl = [L.ctrl[0]] + L.ctrl[:0:-1]
        if L.heights:
            L.heights = [L.heights[0]] + L.heights[:0:-1]
        self.sel = None
        self.rebuild()

    # ---------------------------------------------------------------- files, generation, game
    def _safe_name(self) -> str:
        name = re.sub(r"[^A-Za-z0-9_-]+", "_", self.layout.name.strip()) or "moj_tor"
        return name[:24]            # (the mod's CUSTOM TRACK row lists folders of at most 24 plain characters)

    def new_layout(self) -> None:
        if self.busy:
            return
        self.layout = copy.deepcopy(T.DEMO)
        self.layout.name = "moj_tor"
        self._event("new_layout")
        self.sel = None
        self._push_vars()
        self.rebuild()
        self.fit_view()

    def open_layout(self) -> None:
        if self.busy:
            return
        self.work.mkdir(parents=True, exist_ok=True)
        path = filedialog.askopenfilename(parent=self, initialdir=str(self.work), filetypes=[("Układ toru (JSON)", "*.json")])
        if not path:
            return
        try:
            self.layout = T.Layout.from_json(Path(path))
        except (OSError, ValueError, KeyError) as err:
            self._event("open_error", path=path, traceback=traceback.format_exc())
            messagebox.showerror("Edytor tras", f"Nie można wczytać pliku: {err}", parent=self)
            return
        self.sel = None
        self._push_vars()
        self.rebuild()
        self.fit_view()
        self._log(f"Wczytano {path}")

    def save_layout(self) -> None:
        folder = self.work / self._safe_name()
        folder.mkdir(parents=True, exist_ok=True)
        path = filedialog.asksaveasfilename(parent=self, initialdir=str(folder), initialfile="layout.json", defaultextension=".json", filetypes=[("Układ toru (JSON)", "*.json")])
        if path:
            Path(path).write_text(self.layout.to_json(), encoding="utf-8")
            self._log(f"Zapisano {path}")

    def start_job(self, install: bool) -> None:
        if self.busy:
            return
        if self.ring is None:
            messagebox.showwarning("Edytor tras", "Pętla toru jest niepoprawna.", parent=self)
            return
        name = self._safe_name()
        layout = copy.deepcopy(self.layout)
        layout.name = name
        out_dir = self.work / name / "out"
        self.busy = True
        self.status.configure(text="Generowanie trwa, to potrwa około minuty…")
        self._log(f"Generuję '{name}'" + (" i instaluję w grze…" if install else "…"))

        def job() -> None:
            run = D.Generation(self.game_root, name, out_dir, "editor", install)
            try:
                with run:
                    lines = T.generate(self.game_root, layout, out_dir, report=run)
                    if install:
                        run.step("Instalacja CustomTracks")
                        bridges = bool(T.find_crossings(T.Ring(layout.ctrl), layout.width))
                        done = T.install_custom(self.game_root, out_dir, name, bridges)
                        lines.append(f"Zainstalowano jako własny tor '{name}': {len(done)} plików w CustomTracks\\{name} (folder Data bez zmian).")
                        run.data["installed"] = len(done)
                        run.step("Aktywacja trasy")
                        lines.append(set_custom_active(self.game_root, name))
                        lines.append("W grze wybierz tor REAL80 (Quick Race lub Time Trial): wczyta się Twój tor, a w wyścigu zobaczysz napis CUSTOM TRACK. Pozostałe tory są oryginalne.")
                        lines.append("Tor wybierzesz też w grze: Options → Display → CUSTOM TRACK (lista torów z folderu CustomTracks jest wczytywana przy starcie gry, więc nowy tor zobaczysz tam po jej ponownym uruchomieniu).")
                        lines.append("Zmianę z edytora gra przyjmuje w ciągu sekundy, bez restartu; wyłączysz tor przyciskiem 'Przywróć oryginał' albo wybierając OFF w grze.")
                kind = "ok"
            except Exception:
                kind = "err"
                lines = list(run.data["messages"])
                lines.append(f"B\u0141\u0104D ({run.data.get('failed_stage', '?')}): {run.data.get('error', '')}")
            if run.saved:
                lines.append(f"Raport: {run.path / 'summary.md'}")
            else:
                lines.append("Nie zapisano raportu diagnostycznego.")
            self.queue.put((kind, lines, layout if kind == "ok" else None))

        threading.Thread(target=job, daemon=True).start()
        self.after(300, self._poll)

    def _poll(self) -> None:
        try:
            kind, lines, layout = self.queue.get_nowait()
        except queue.Empty:
            self.after(300, self._poll)
            return
        self.busy = False
        for line in lines:
            self._log(line)
        if kind == "ok" and layout is not None:
            if self.layout.heights and len(layout.heights) == len(self.layout.heights):
                self.layout.heights = list(layout.heights)      # the generator fits the heights to the largest slope
            self.status.configure(text="Gotowe.")
            self.rebuild()
        else:
            self.status.configure(text="Generowanie nie powiodło się, zobacz dziennik.")

    def restore_original(self) -> None:
        if game_running():
            messagebox.showwarning("Edytor tras", f"Zamknij grę ({GAME_EXE}) przed przywróceniem toru.", parent=self)
            return
        backup = self.work / "_originals"
        done = T.restore(self.game_root, backup)
        set_ground3d_marker(self.game_root, False)
        self._log(set_custom_active(self.game_root, ""))
        if done:
            self._log(f"Przywrócono też pliki REAL80 po starej instalacji: {len(done)} plików.")


def main(argv: list[str]) -> int:
    game_root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[2]
    try:
        layout = T.Layout.from_json(Path(argv[2])) if len(argv) > 2 else None
    except Exception:
        D.event(game_root, "open_error", traceback=traceback.format_exc())
        raise
    root = tk.Tk()
    root.withdraw()
    win = LayoutEditorWindow(root, game_root, layout)
    win.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

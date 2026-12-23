"""BSR Mod Suite v3.0 — Python GUI for Big Scale Racing modding."""

import ctypes
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from bsr_ai import (
    AIDifficultyConfig,
    PRESETS as AI_PRESETS,
    apply_ai_difficulty,
    generate_all_ai_presets,
    read_ai_summary,
    restore_ai_oem,
)
from bsr_crypto import decode_fs3_to_mp3, parse_language_bin
from bsr_fsp import decode_fsp_to_rgba, fsp_to_tga, rgba_to_ppm, tga_to_fsp
from bsr_materials import (
    load_materials,
    materials_path,
    restore_materials,
    save_materials,
)
from bsr_patches import (
    apply_bamms_sqrt_guard,
    apply_exe_patches,
    read_status,
    restore_binaries,
    upgrade_minimap_font,
)
from bsr_reverse import (
    build_permanent_reverse_tracks,
    get_track_pair_info,
)
from bsr_track_editor import TrackEditorWindow
from bsr_layout_editor import LayoutEditorWindow
from bsr_physics import (
    CAR_CLASSES,
    TRACKS,
    CarPhysics,
    bamms_path,
    load_physics,
    restore_physics,
    save_physics,
)

BG_DARK = "#1c1e26"
BG_CARD = "#252834"
FG_TEXT = "#ebedf5"
FG_MUTED = "#a0a8bd"
ACCENT = "#3b9eff"
GREEN = "#27ae60"
RED = "#c0392b"


class BSRModSuite(tk.Tk):
    def __init__(self, game_root: Path):
        super().__init__()
        self.game_root = game_root
        self.title("BSR Mod Suite v3.0 — Big Scale Racing")
        self.geometry("740x680")
        self.resizable(False, False)
        self.configure(bg=BG_DARK)

        self._setup_style()
        self._build_ui()
        self._load_physics_ui()
        self._load_materials_ui()
        self._refresh_tracks_ui()
        self._refresh_ai_status()
        self._refresh_patch_status()
        self._load_fsp_folder()

    def _setup_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TNotebook", background=BG_DARK, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background=BG_CARD,
            foreground=FG_TEXT,
            padding=(14, 7),
            font=("Segoe UI", 10, "bold"),
        )
        style.map("TNotebook.Tab", background=[("selected", ACCENT)], foreground=[("selected", "#ffffff")])
        style.configure("Card.TFrame", background=BG_CARD)
        style.configure("TLabel", background=BG_CARD, foreground=FG_TEXT, font=("Segoe UI", 9))
        style.configure("Muted.TLabel", background=BG_CARD, foreground=FG_MUTED, font=("Segoe UI", 8))
        style.configure("Val.TLabel", background=BG_CARD, foreground="#78d2ff", font=("Segoe UI", 9, "bold"))
        style.configure("TCheckbutton", background=BG_CARD, foreground=FG_TEXT, font=("Segoe UI", 9))
        style.configure("TRadiobutton", background=BG_CARD, foreground=FG_TEXT, font=("Segoe UI", 9))
        style.configure("TLabelframe", background=BG_CARD, foreground=FG_TEXT)
        style.configure("TLabelframe.Label", background=BG_CARD, foreground=ACCENT, font=("Segoe UI", 9, "bold"))

    def _build_ui(self):
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=12, pady=(12, 6))

        self.tab_phys = ttk.Frame(self.nb, style="Card.TFrame")
        self.tab_trk = ttk.Frame(self.nb, style="Card.TFrame")
        self.tab_ai = ttk.Frame(self.nb, style="Card.TFrame")
        self.tab_mat = ttk.Frame(self.nb, style="Card.TFrame")
        self.tab_patch = ttk.Frame(self.nb, style="Card.TFrame")
        self.tab_dec = ttk.Frame(self.nb, style="Card.TFrame")

        self.nb.add(self.tab_phys, text="Fizyka Aut")
        self.nb.add(self.tab_trk, text="Tory i Siatka")
        self.nb.add(self.tab_ai, text="Trudność AI")
        self.nb.add(self.tab_mat, text="Nawierzchnie")
        self.nb.add(self.tab_patch, text="Patche i Limity")
        self.nb.add(self.tab_dec, text="Dekoder Plików")

        self._build_physics_tab()
        self._build_tracks_tab()
        self._build_ai_tab()
        self._build_materials_tab()
        self._build_patches_tab()
        self._build_decoder_tab()

        # Bottom bar
        bottom = tk.Frame(self, bg=BG_DARK)
        bottom.pack(fill="x", padx=12, pady=(2, 12))

        has_bak = (self.game_root / "!Backup_oem").exists()
        self.status_var = tk.StringVar(
            value=f"Gotowy | Kopia zapasowa: {'!Backup_oem (OK)' if has_bak else 'BRAK !Backup_oem!'}"
        )
        tk.Label(
            bottom, textvariable=self.status_var, bg=BG_DARK, fg="#8ce0a0",
            font=("Segoe UI", 9), anchor="w"
        ).pack(side="left", fill="x", expand=True)

        tk.Button(
            bottom, text="Uruchom grę", bg=ACCENT, fg="white", relief="flat",
            font=("Segoe UI", 9, "bold"), padx=16, pady=6, command=self._launch_game
        ).pack(side="right")

    # ---------------- TAB 1: PHYSICS ----------------
    def _build_physics_tab(self):
        top = ttk.Frame(self.tab_phys, style="Card.TFrame")
        top.pack(fill="x", padx=14, pady=(12, 6))

        ttk.Label(top, text="Tor:").pack(side="left")
        self.track_var = tk.StringVar(value="real80")
        cmb_t = ttk.Combobox(
            top, textvariable=self.track_var, state="readonly", width=18,
            values=TRACKS + ["[WSZYSTKIE TORY]"]
        )
        cmb_t.pack(side="left", padx=(6, 16))
        cmb_t.bind("<<ComboboxSelected>>", lambda _e: self._load_physics_ui())

        ttk.Label(top, text="Klasa:").pack(side="left")
        self.class_var = tk.StringVar(value="junior_std")
        cmb_c = ttk.Combobox(
            top, textvariable=self.class_var, state="readonly", width=18,
            values=CAR_CLASSES + ["[WSZYSTKIE KLASY]"]
        )
        cmb_c.pack(side="left", padx=(6, 14))
        cmb_c.bind("<<ComboboxSelected>>", lambda _e: self._load_physics_ui())

        tk.Button(
            top, text="Wczytaj", bg="#3d4254", fg="white", relief="flat",
            padx=10, pady=3, command=self._load_physics_ui
        ).pack(side="right")

        sliders_frame = ttk.Frame(self.tab_phys, style="Card.TFrame")
        sliders_frame.pack(fill="both", expand=True, padx=14, pady=4)

        self.phys_vars: dict[str, tk.DoubleVar] = {}
        specs = [
            ("rpm_max",         "Maks. obroty (ENG_RP_MX)",       3000,  30000, 100,  "{:.0f} RPM"),
            ("torque_max",      "Moment silnika (ENG_TC_MX)",     0.10,  3.00,  0.01, "{:.2f} Nm"),
            ("mass_car",        "Masa nadwozia (M_CAR)",          2.0,   25.0,  0.1,  "{:.1f} kg"),
            ("brake_max",       "Siła hamulców (BRAKE_MAX)",      0.5,   5.0,   0.1,  "{:.1f}x"),
            ("gravity",         "Grawitacja (CGRAV)",             1.0,   25.0,  0.1,  "{:.2f} m/s²"),
            ("steer_ratio",     "Czułość skrętu (STEER_RAT)",     0.20,  1.00,  0.01, "{:.2f}"),
            ("front_drive_pct", "Napęd Przód % (0=RWD 50=4x4)",   0,     100,   5,    "{:.0f}%"),
            ("drag_cw",         "Opór powietrza (CW_CAR)",        0.05,  1.50,  0.01, "{:.2f}"),
            ("spring_front",    "Sprężyny przód (SPRL_FRONT)",    500,   6000,  50,   "{:.0f}"),
            ("spring_rear",     "Sprężyny tył (SPRL_REAR)",       500,   6000,  50,   "{:.0f}"),
        ]

        for row, (key, label, vmin, vmax, res, fmt) in enumerate(specs):
            ttk.Label(sliders_frame, text=label, width=28).grid(row=row, column=0, sticky="w", pady=3)
            var = tk.DoubleVar(value=vmin)
            self.phys_vars[key] = var
            val_lbl = ttk.Label(sliders_frame, text="", style="Val.TLabel", width=13, anchor="e")
            val_lbl.grid(row=row, column=2, sticky="e", padx=(8, 0))

            def _make_cb(v=var, lbl=val_lbl, f=fmt):
                return lambda *_a: lbl.configure(text=f.format(v.get()))

            cb = _make_cb()
            var.trace_add("write", cb)
            scale = tk.Scale(
                sliders_frame, variable=var, from_=vmin, to=vmax, resolution=res,
                orient="horizontal", length=310, showvalue=False,
                bg=BG_CARD, fg=FG_TEXT, troughcolor="#3a3f52",
                activebackground=ACCENT, highlightthickness=0, bd=0,
            )
            scale.grid(row=row, column=1, padx=6, pady=2)
            cb()

        # Presets
        pre = ttk.Frame(self.tab_phys, style="Card.TFrame")
        pre.pack(fill="x", padx=14, pady=(6, 4))
        ttk.Label(pre, text="Presety:").pack(side="left", padx=(0, 8))
        for name, vals in [
            ("Rakieta", {"rpm_max": 22000, "torque_max": 1.40, "brake_max": 3.0, "front_drive_pct": 50}),
            ("Księżyc", {"gravity": 2.0}),
            ("Drift RWD", {"rpm_max": 18000, "torque_max": 1.15, "front_drive_pct": 0, "steer_ratio": 0.55}),
            ("F1 Przyklejony", {"gravity": 16.0, "mass_car": 6.5, "brake_max": 3.5, "drag_cw": 0.15}),
        ]:
            tk.Button(
                pre, text=name, bg="#3a4052", fg="white", relief="flat", padx=10, pady=4,
                command=lambda v=vals, n=name: self._apply_preset(n, v)
            ).pack(side="left", padx=4)

        # Save / Restore buttons
        btns = ttk.Frame(self.tab_phys, style="Card.TFrame")
        btns.pack(fill="x", padx=14, pady=(8, 12))
        tk.Button(
            btns, text="Zapisz zmiany fizyki", bg=GREEN, fg="white", relief="flat",
            font=("Segoe UI", 10, "bold"), pady=8, command=self._save_physics_ui
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        tk.Button(
            btns, text="Przywróć oryginał z !Backup_oem", bg=RED, fg="white", relief="flat",
            font=("Segoe UI", 10, "bold"), pady=8, command=self._restore_physics_ui
        ).pack(side="right", fill="x", expand=True, padx=(6, 0))

    def _apply_preset(self, name: str, values: dict[str, float]):
        for k, v in values.items():
            self.phys_vars[k].set(v)
        self.status_var.set(f"Załadowano preset '{name}' — kliknij 'Zapisz zmiany fizyki'.")

    def _load_physics_ui(self):
        t = self.track_var.get()
        c = self.class_var.get()
        if t == "[WSZYSTKIE TORY]":
            t = "real80"
        if c == "[WSZYSTKIE KLASY]":
            c = "junior_std"
        p = bamms_path(self.game_root, t, c, from_backup=False)
        if not p.exists():
            self.status_var.set(f"Brak pliku: {p}")
            return
        phys = load_physics(p)
        for field_name, var in self.phys_vars.items():
            var.set(getattr(phys, field_name))
        self.status_var.set(f"Wczytano fizykę: {t} / {c}")

    def _save_physics_ui(self):
        tracks = TRACKS if self.track_var.get() == "[WSZYSTKIE TORY]" else [self.track_var.get()]
        classes = CAR_CLASSES if self.class_var.get() == "[WSZYSTKIE KLASY]" else [self.class_var.get()]
        phys = CarPhysics(**{k: v.get() for k, v in self.phys_vars.items()})
        count = 0
        for t in tracks:
            for c in classes:
                p = bamms_path(self.game_root, t, c, from_backup=False)
                if p.exists():
                    save_physics(p, phys)
                    count += 1
        self.status_var.set(f"Zapisano fizykę w {count} pliku/plikach!")

    def _restore_physics_ui(self):
        tracks = TRACKS if self.track_var.get() == "[WSZYSTKIE TORY]" else [self.track_var.get()]
        classes = CAR_CLASSES if self.class_var.get() == "[WSZYSTKIE KLASY]" else [self.class_var.get()]
        count = restore_physics(self.game_root, tracks, classes)
        self._load_physics_ui()
        self.status_var.set(f"Przywrócono {count} oryginalnych plików fizyki z !Backup_oem.")

    # ---------------- TAB 2: TRACKS + START GRID ----------------
    def _build_tracks_tab(self):
        ttk.Label(
            self.tab_trk,
            text="Kierunek jazdy wybierasz w grze: QUICK RACE / TIME TRIAL → DIRECTION (NORMAL / REVERSE).\n"
                 "Odwracanie torów robi mod (bamms.dll), więc ta zakładka niczego nie odwraca. Mod ładuje\n"
                 "Data\\Tracks\\<tor>_meta.fso (NORMAL) albo <tor>_meta_rev.fso (REVERSE) i odwraca kropki minimapy\n"
                 "w pamięci. Tutaj sprawdzasz, czy oba pliki mają 32 pola startowe, i edytujesz siatkę startową.",
            style="Muted.TLabel", justify="left"
        ).pack(anchor="w", padx=14, pady=(14, 8))

        grid_frame = ttk.Frame(self.tab_trk, style="Card.TFrame")
        grid_frame.pack(fill="both", expand=True, padx=14, pady=4)

        self._trk_keys = [
            ("real80",     "Real80"),
            ("baanbreker", "BaanBrekers"),
            ("de_sluis",   "De Sluis"),
            ("evmc",       "E.V.M.C."),
            ("KZS",        "KZS"),
            ("mach",       "Mach"),
            ("velodrome",  "Velocity (Velodrome)"),
            ("Zwolle",     "Zwolle"),
        ]
        self._trk_lbls: dict[str, tuple[ttk.Label, ttk.Label]] = {}

        for col, head in ((0, "Tor"), (1, "NORMAL (_meta.fso)"), (3, "REVERSE (_meta_rev.fso)")):
            ttk.Label(grid_frame, text=head, font=("Segoe UI", 9, "bold"), foreground=ACCENT).grid(
                row=0, column=col, sticky="w", padx=6, pady=(0, 6)
            )

        for row, (key, label) in enumerate(self._trk_keys, start=1):
            ttk.Label(grid_frame, text=label, width=18, font=("Segoe UI", 10, "bold")).grid(
                row=row, column=0, sticky="w", pady=5
            )
            n_lbl = ttk.Label(grid_frame, text="", width=17, anchor="w")
            n_lbl.grid(row=row, column=1, padx=6, sticky="w")
            tk.Button(
                grid_frame, text="Edytuj", bg="#8e44ad", fg="white", relief="flat",
                padx=8, pady=3, command=lambda k=key: self._open_grid_editor(k, "NORMAL")
            ).grid(row=row, column=2, padx=(0, 10))
            r_lbl = ttk.Label(grid_frame, text="", width=26, anchor="w")
            r_lbl.grid(row=row, column=3, padx=6, sticky="w")
            tk.Button(
                grid_frame, text="Edytuj", bg="#8e44ad", fg="white", relief="flat",
                padx=8, pady=3, command=lambda k=key: self._open_grid_editor(k, "REVERSE")
            ).grid(row=row, column=4, padx=3)
            self._trk_lbls[key] = (n_lbl, r_lbl)

        btns = ttk.Frame(self.tab_trk, style="Card.TFrame")
        btns.pack(fill="x", padx=14, pady=(12, 6))
        tk.Button(
            btns, text="Edytor 2D siatki startowej (32 pola)",
            bg="#8e44ad", fg="white", relief="flat", font=("Segoe UI", 9, "bold"), pady=8,
            command=lambda: self._open_grid_editor("real80", "NORMAL")
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        tk.Button(
            btns, text="Odtwórz komplet torów z OEM (16 plików)",
            bg="#1f7a8c", fg="white", relief="flat", font=("Segoe UI", 9, "bold"), pady=8,
            command=self._build_permanent_tracks_ui
        ).pack(side="right", fill="x", expand=True, padx=(6, 0))
        btns2 = ttk.Frame(self.tab_trk, style="Card.TFrame")
        btns2.pack(fill="x", padx=14, pady=(0, 6))
        tk.Button(
            btns2, text="Edytor własnych tras (rysowanie, wzniesienia, generator, test w grze)",
            bg="#27ae60", fg="white", relief="flat", font=("Segoe UI", 9, "bold"), pady=8,
            command=lambda: LayoutEditorWindow(self, self.game_root)
        ).pack(fill="x", expand=True)

        ttk.Label(
            self.tab_trk,
            text="Przycisk 'Edytuj' otwiera edytor siatki na pliku NORMAL albo REVERSE (wariant można zmienić też w edytorze).\n"
                 "'Odtwórz komplet' nadpisuje oba pliki z oryginału OEM (ręczne zmiany siatki z edytora przepadną).",
            style="Muted.TLabel", justify="left"
        ).pack(anchor="w", padx=14, pady=(0, 12))

        # Refresh the status whenever the user comes back to this tab (e.g. after using the editor).
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    def _on_tab_changed(self, _event=None):
        if self.nb.select() == str(self.tab_trk):
            self._refresh_tracks_ui()

    @staticmethod
    def _grid_status(n_grid: int) -> tuple[str, str]:
        if n_grid <= 0:
            return "brak pliku", "#ff7a7a"
        if n_grid < 32:
            return f"za mało pól ({n_grid}, OEM)", "#e0a030"
        return f"OK ({n_grid} pola)", "#78f0a0"

    def _refresh_tracks_ui(self):
        for key, _label in self._trk_keys:
            info = get_track_pair_info(self.game_root, key)
            n_lbl, r_lbl = self._trk_lbls[key]
            n_txt, n_col = self._grid_status(int(info["normal_grid"]))
            r_txt, r_col = self._grid_status(int(info["rev_grid"]))
            if int(info["rev_grid"]) > 0 and not info["rev_flipped"]:
                r_txt, r_col = f"{info['rev_grid']} pola, NIE odwrócony", "#e0a030"
            n_lbl.configure(text=n_txt, foreground=n_col)
            r_lbl.configure(text=r_txt, foreground=r_col)

    def _open_grid_editor(self, key: str, variant: str = "NORMAL"):
        win = TrackEditorWindow(self, self.game_root, key, variant)
        win.bind("<Destroy>", lambda e, w=win: self._refresh_tracks_ui() if e.widget is w else None)

    def _build_permanent_tracks_ui(self):
        if not messagebox.askyesno(
            "Odtworzyć komplet torów?",
            "Zostanie nadpisanych 16 plików w Data\\Tracks (8 × NORMAL + 8 × REVERSE, po 32 pola) "
            "na podstawie oryginału z !Backup_oem.\n\nRęczne zmiany siatki z edytora przepadną. Kontynuować?"
        ):
            return
        try:
            res = build_permanent_reverse_tracks(self.game_root)
            self._refresh_tracks_ui()
            self.status_var.set(
                f"Gotowe! Odtworzono {len(res)} par torów (16 plików NORMAL + REVERSE po 32 pola) dla opcji DIRECTION w grze."
            )
        except PermissionError:
            messagebox.showerror("Plik zablokowany", "Najpierw zamknij grę Big Scale Racing.exe!")
        except Exception as e:
            messagebox.showerror("Błąd", str(e))

    # ---------------- TAB 3: MATERIALS (Materials.bin) ----------------
    def _build_materials_tab(self):
        top = ttk.Frame(self.tab_mat, style="Card.TFrame")
        top.pack(fill="x", padx=14, pady=(14, 8))

        ttk.Label(top, text="Materiał nawierzchni:").pack(side="left")
        self.mat_var = tk.StringVar(value="")
        self.cmb_mat = ttk.Combobox(top, textvariable=self.mat_var, state="readonly", width=28)
        self.cmb_mat.pack(side="left", padx=(8, 12))
        self.cmb_mat.bind("<<ComboboxSelected>>", lambda _e: self._select_material_ui())

        ttk.Label(
            top, text="(np. tarmac, indoor tarmac, velowood, grass)", style="Muted.TLabel"
        ).pack(side="left")

        sf = ttk.Frame(self.tab_mat, style="Card.TFrame")
        sf.pack(fill="x", padx=14, pady=6)

        self.mat_vars: dict[str, tk.DoubleVar] = {}
        mat_specs = [
            ("grip_mu",      "Przyczepność (mu)",         0.05, 3.00, 0.05, "{:.2f}"),
            ("friction_b",   "Tarcie główne",             0.05, 2.50, 0.05, "{:.2f}"),
            ("friction_a",   "Tarcie pomocnicze (mokre)", 0.00, 2.00, 0.05, "{:.2f}"),
            ("roughness",    "Nierówność / wyboje",       0.00, 12.0, 0.10, "{:.2f}"),
            ("rolling_drag", "Opór toczenia",             0.001, 0.50, 0.005, "{:.3f}"),
            ("stiffness",    "Sztywność kolizji",         500,  20000, 250,  "{:.0f}"),
            ("damping",      "Tłumienie kolizji",         1.0,  150.0, 1.0,  "{:.1f}"),
        ]
        for row, (key, label, vmin, vmax, res, fmt) in enumerate(mat_specs):
            ttk.Label(sf, text=label, width=28).grid(row=row, column=0, sticky="w", pady=5)
            var = tk.DoubleVar(value=vmin)
            self.mat_vars[key] = var
            val_lbl = ttk.Label(sf, text="", style="Val.TLabel", width=12, anchor="e")
            val_lbl.grid(row=row, column=2, sticky="e", padx=(8, 0))

            def _mk(v=var, lbl=val_lbl, f=fmt):
                return lambda *_a: lbl.configure(text=f.format(v.get()))

            cb = _mk()
            var.trace_add("write", cb)
            tk.Scale(
                sf, variable=var, from_=vmin, to=vmax, resolution=res,
                orient="horizontal", length=310, showvalue=False,
                bg=BG_CARD, fg=FG_TEXT, troughcolor="#3a3f52",
                activebackground=ACCENT, highlightthickness=0, bd=0,
            ).grid(row=row, column=1, padx=6, pady=3)
            cb()

        # Global surface presets
        pre = ttk.Frame(self.tab_mat, style="Card.TFrame")
        pre.pack(fill="x", padx=14, pady=(14, 6))
        ttk.Label(pre, text="Presety dla torów:").pack(side="left", padx=(0, 8))
        tk.Button(
            pre, text="Lodowisko (Śliski Asfalt)", bg="#3a4052", fg="white", relief="flat",
            padx=10, pady=5, command=lambda: self._apply_surface_preset("ice")
        ).pack(side="left", padx=4)
        tk.Button(
            pre, text="Super Klej (2.2x Grip)", bg="#3a4052", fg="white", relief="flat",
            padx=10, pady=5, command=lambda: self._apply_surface_preset("glue")
        ).pack(side="left", padx=4)
        tk.Button(
            pre, text="Trawa jak Asfalt", bg="#3a4052", fg="white", relief="flat",
            padx=10, pady=5, command=lambda: self._apply_surface_preset("fastgrass")
        ).pack(side="left", padx=4)

        btns = ttk.Frame(self.tab_mat, style="Card.TFrame")
        btns.pack(fill="x", padx=14, pady=(18, 12))
        tk.Button(
            btns, text="Zapisz zmiany Materials.bin", bg=GREEN, fg="white", relief="flat",
            font=("Segoe UI", 10, "bold"), pady=8, command=self._save_material_ui
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        tk.Button(
            btns, text="Przywróć oryginał Materials.bin", bg=RED, fg="white", relief="flat",
            font=("Segoe UI", 10, "bold"), pady=8, command=self._restore_materials_ui
        ).pack(side="right", fill="x", expand=True, padx=(6, 0))

    def _load_materials_ui(self):
        p = materials_path(self.game_root, from_backup=False)
        if not p.exists():
            return
        self._mat_hdr, self._mat_payload, self._mat_items = load_materials(p)
        names = [f"{m.index:02d}: {m.name}" for m in self._mat_items]
        self.cmb_mat["values"] = names
        # Default to 'tarmac' (index 4)
        default_idx = 4 if len(names) > 4 else 0
        self.cmb_mat.current(default_idx)
        self._select_material_ui()

    def _select_material_ui(self):
        idx = self.cmb_mat.current()
        if idx < 0 or not hasattr(self, "_mat_items"):
            return
        m = self._mat_items[idx]
        for k, var in self.mat_vars.items():
            var.set(getattr(m, k))

    def _save_material_ui(self):
        idx = self.cmb_mat.current()
        if idx < 0:
            return
        m = self._mat_items[idx]
        for k, var in self.mat_vars.items():
            setattr(m, k, var.get())
        save_materials(materials_path(self.game_root), self._mat_hdr, self._mat_payload, self._mat_items)
        self.status_var.set(f"Zapisano materiał '{m.name}' w Data\\Materials.bin!")

    def _apply_surface_preset(self, mode: str):
        p = materials_path(self.game_root)
        if mode == "ice":
            for m in self._mat_items:
                if any(k in m.name.lower() for k in ("tarmac", "velowood", "curbe", "concrete", "brick")):
                    m.grip_mu = 0.20
                    m.friction_b = 0.25
                    m.friction_a = 0.15
            msg = "Zastosowano preset: LODOWISKO (śliski asfalt/tor)!"
        elif mode == "glue":
            for m in self._mat_items:
                if any(k in m.name.lower() for k in ("tarmac", "velowood", "curbe", "concrete")):
                    m.grip_mu = 2.20
                    m.friction_b = 1.80
            msg = "Zastosowano preset: SUPER KLEJ (2.2x przyczepność)!"
        else:
            for m in self._mat_items:
                if "grass" in m.name.lower():
                    m.grip_mu = 1.0
                    m.roughness = 0.5
                    m.rolling_drag = 0.015
                    m.friction_b = 1.0
            msg = "Zastosowano preset: Trawa jeździ jak asfalt!"
        save_materials(p, self._mat_hdr, self._mat_payload, self._mat_items)
        self._select_material_ui()
        self.status_var.set(msg)

    def _restore_materials_ui(self):
        if restore_materials(self.game_root):
            self._load_materials_ui()
            self.status_var.set("Przywrócono oryginalny Data\\Materials.bin z !Backup_oem.")

    # ---------------- TAB 3: PATCHES & LIMITS ----------------
    def _build_patches_tab(self):
        # Opponents & Race Time
        grp1 = ttk.LabelFrame(self.tab_patch, text="Limity wyścigu (Big Scale Racing.exe)")
        grp1.pack(fill="x", padx=14, pady=(14, 8))

        self.opp_var = tk.IntVar(value=19)
        row1 = ttk.Frame(grp1, style="Card.TFrame")
        row1.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Label(row1, text="Maks. przeciwników AI (Single Race):", width=32).pack(side="left")
        self.opp_lbl = ttk.Label(row1, text="19 AI (20 aut)", style="Val.TLabel", width=15, anchor="e")
        self.opp_lbl.pack(side="right")
        tk.Scale(
            row1, variable=self.opp_var, from_=7, to=30, orient="horizontal", length=210,
            showvalue=False, bg=BG_CARD, fg=FG_TEXT, troughcolor="#3a3f52",
            activebackground=ACCENT, highlightthickness=0, bd=0,
            command=lambda v: self.opp_lbl.configure(text=f"{int(float(v))} AI ({int(float(v))+1} aut)")
        ).pack(side="right", padx=8)

        ttk.Label(
            grp1,
            text="Odblokowuje limit do 30 AI (31 aut na torze + Player2 = pełne 32 sloty silnika!) i instaluje HUD 32 aut.\n"
                 "Uwaga: w RACE TYPE = CUP RACE gra bierze przeciwników tylko z klasy gracza (24 kierowców w puli, czyli max 25 aut).\n"
                 "Pełne 31 aut daje RACE TYPE = OPEN RACE.",
            style="Muted.TLabel", justify="left"
        ).pack(anchor="w", padx=10, pady=(0, 8))

        self.mins_var = tk.IntVar(value=20)
        row2 = ttk.Frame(grp1, style="Card.TFrame")
        row2.pack(fill="x", padx=10, pady=(6, 4))
        ttk.Label(row2, text="Czas dla opcji '20 MINS' (wyścig długi):", width=32).pack(side="left")
        self.mins_lbl = ttk.Label(row2, text="20 min", style="Val.TLabel", width=15, anchor="e")
        self.mins_lbl.pack(side="right")
        tk.Scale(
            row2, variable=self.mins_var, from_=10, to=120, resolution=5, orient="horizontal", length=210,
            showvalue=False, bg=BG_CARD, fg=FG_TEXT, troughcolor="#3a3f52",
            activebackground=ACCENT, highlightthickness=0, bd=0,
            command=lambda v: self.mins_lbl.configure(text=f"{int(float(v))} min")
        ).pack(side="right", padx=8)

        ttk.Label(
            grp1,
            text="Wybierz '20 MINS' w menu gry — faktyczny czas wyścigu wyniesie ustawioną tu liczbę minut (np. 60 min).",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=10, pady=(0, 10))

        # Bamms.dll guard + Minimap style
        grp_mm = ttk.LabelFrame(self.tab_patch, text="Styl znaczników na minimapie (Big Scale Racing.exe + font_minimap.fsp)")
        grp_mm.pack(fill="x", padx=14, pady=6)
        self.minimap_mode_var = tk.StringVar(value="arrows")
        mm_row = ttk.Frame(grp_mm, style="Card.TFrame")
        mm_row.pack(fill="x", padx=10, pady=(8, 4))
        ttk.Radiobutton(
            mm_row, text="Strzałki HD (natywny D3D7 — Fullscreen i Okno!)",
            variable=self.minimap_mode_var, value="arrows"
        ).pack(side="left", padx=(0, 14))
        ttk.Radiobutton(
            mm_row, text="Cyfry 1..31 z tłem",
            variable=self.minimap_mode_var, value="numbers"
        ).pack(side="left", padx=(0, 14))
        ttk.Radiobutton(
            mm_row, text="Oryginał (1..9)",
            variable=self.minimap_mode_var, value="oem"
        ).pack(side="left")
        ttk.Label(
            grp_mm,
            text="Kolory (w obu trybach): Zielony = Ty | Czerwony = Lider #1 | Żółty = przed Tobą | Niebieski = za Tobą | Biały/Ciemny = reszta AI.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=10, pady=(0, 8))

        grp2 = ttk.LabelFrame(self.tab_patch, text="Stabilność silnika fizyki (bamms.dll)")
        grp2.pack(fill="x", padx=14, pady=6)

        self.sqrt_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            grp2, text="Ochrona przed crashem 'M6201: MATH - sqrt: DOMAIN error' (zalecane!)",
            variable=self.sqrt_var
        ).pack(anchor="w", padx=10, pady=(10, 4))
        ttk.Label(
            grp2,
            text="Zamienia ujemny argument pierwiastka (np. przy resecie AI w belę siana) na 0.0 zamiast wywalać grę.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=10, pady=(0, 10))

        # Live status
        grp3 = ttk.LabelFrame(self.tab_patch, text="Aktualny stan plików binarnych")
        grp3.pack(fill="x", padx=14, pady=8)
        self.patch_status_var = tk.StringVar(value="")
        ttk.Label(grp3, textvariable=self.patch_status_var, foreground="#e0e696").pack(
            anchor="w", padx=10, pady=10
        )

        # Action buttons
        btns = ttk.Frame(self.tab_patch, style="Card.TFrame")
        btns.pack(fill="x", padx=14, pady=(14, 12))
        tk.Button(
            btns, text="Zastosuj patche EXE i bamms.dll", bg=GREEN, fg="white", relief="flat",
            font=("Segoe UI", 10, "bold"), pady=8, command=self._apply_patches_ui
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        tk.Button(
            btns, text="Przywróć oryginał EXE i bamms.dll", bg=RED, fg="white", relief="flat",
            font=("Segoe UI", 10, "bold"), pady=8, command=self._restore_binaries_ui
        ).pack(side="right", fill="x", expand=True, padx=(6, 0))

    def _refresh_patch_status(self):
        try:
            st = read_status(self.game_root)
            self.opp_var.set(max(7, min(30, st.default_max_opp)))
            self.opp_lbl.configure(text=f"{st.default_max_opp} AI ({st.default_max_opp + 1} aut)")
            self.mins_var.set(max(10, min(120, st.endurance_minutes)))
            self.mins_lbl.configure(text=f"{st.endurance_minutes} min")
            self.sqrt_var.set(st.bamms_sqrt_guard)
            self.minimap_mode_var.set(st.minimap_mode)
            mm_lbl = {"arrows": "Strzałki HD (D3D7)", "numbers": "Cyfry 1..31 z tłem", "oem": "Oryginał"}.get(st.minimap_mode, st.minimap_mode)
            self.patch_status_var.set(
                f"EXE: Limit AI = {st.default_max_opp} | HUD: {'32 auta' if st.hud_32_cars else '12'} | "
                f"Kolizje/AI-line: {'OK' if st.collision_guard else 'Brak'} | Minimapa: {mm_lbl} | 20 MINS = {st.endurance_minutes}m\n"
                f"bamms: Ochrona sqrt DOMAIN error = {'WŁĄCZONA' if st.bamms_sqrt_guard else 'Wyłączona (oryginał)'}"
            )
        except Exception as e:
            self.patch_status_var.set(f"Nie udało się odczytać stanu: {e}")

    def _apply_patches_ui(self):
        try:
            mm_mode = self.minimap_mode_var.get()
            apply_exe_patches(self.game_root, self.opp_var.get(), self.mins_var.get(), minimap_mode=mm_mode)
            apply_bamms_sqrt_guard(self.game_root, self.sqrt_var.get())
            upgrade_minimap_font(self.game_root, mode=mm_mode)
            self._refresh_patch_status()
            self.status_var.set(f"Patche EXE, bamms i minimapa ({mm_mode}) zapisane pomyślnie!")
        except PermissionError:
            messagebox.showerror("Plik zablokowany", "Najpierw zamknij grę Big Scale Racing.exe!")
        except Exception as e:
            messagebox.showerror("Błąd", str(e))

    # ---------------- TAB AI: DIFFICULTY LEVELS ----------------
    def _build_ai_tab(self):
        ttk.Label(
            self.tab_ai,
            text="Poziomy trudności AI (modyfikuje wszystkie 8 plików Data\\class_AI_*.bin — 312 kierowców na każdym torze):",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=14, pady=(14, 8))

        pre_grp = ttk.LabelFrame(self.tab_ai, text="Szybkie presety poziomu trudności (1 kliknięcie)")
        pre_grp.pack(fill="x", padx=14, pady=6)
        pre_row = ttk.Frame(pre_grp, style="Card.TFrame")
        pre_row.pack(fill="x", padx=10, pady=10)
        preset_colors = {
            "easy": "#2d7d5e",
            "normal": "#3d4254",
            "hard": "#2b6cb0",
            "expert": "#d35400",
            "nightmare": "#c0392b",
        }
        for key, (label, _cfg) in AI_PRESETS.items():
            tk.Button(
                pre_row, text=label, bg=preset_colors.get(key, ACCENT), fg="white", relief="flat",
                font=("Segoe UI", 9, "bold"), padx=10, pady=7,
                command=lambda k=key: self._apply_ai_preset(k)
            ).pack(side="left", fill="x", expand=True, padx=3)

        tune_grp = ttk.LabelFrame(self.tab_ai, text="Własne dostrajanie parametrów AI")
        tune_grp.pack(fill="x", padx=14, pady=8)

        self.ai_thr_var = tk.DoubleVar(value=0.95)
        self.ai_cor_var = tk.DoubleVar(value=1.08)
        self.ai_brk_var = tk.DoubleVar(value=1.00)
        self.ai_agg_var = tk.DoubleVar(value=0.85)
        self.ai_norb_var = tk.BooleanVar(value=True)

        ai_specs = [
            (self.ai_thr_var, "Min. limit gazu AI (OEM ~0.85):",             0.55, 1.00, 0.01, "{:.0%}"),
            (self.ai_cor_var, "Prędkość AI w zakrętach (OEM 1.00x):",        0.75, 1.35, 0.02, "{:.2f}x"),
            (self.ai_brk_var, "Dystans hamowania (OEM 1.00x; więcej = szybsze AI):", 0.60, 1.30, 0.02, "{:.2f}x"),
            (self.ai_agg_var, "Agresja w tłoku (100% = nie staje w korku!):", 0.00, 1.00, 0.05, "{:.0%}"),
        ]
        sf = ttk.Frame(tune_grp, style="Card.TFrame")
        sf.pack(fill="x", padx=10, pady=(8, 4))
        for row, (var, label, vmin, vmax, res, fmt) in enumerate(ai_specs):
            ttk.Label(sf, text=label, width=38).grid(row=row, column=0, sticky="w", pady=6)
            val_lbl = ttk.Label(sf, text="", style="Val.TLabel", width=10, anchor="e")
            val_lbl.grid(row=row, column=2, sticky="e", padx=(8, 0))

            def _mk(v=var, lbl=val_lbl, f=fmt):
                return lambda *_a: lbl.configure(text=f.format(v.get()))

            cb = _mk()
            var.trace_add("write", cb)
            tk.Scale(
                sf, variable=var, from_=vmin, to=vmax, resolution=res,
                orient="horizontal", length=250, showvalue=False,
                bg=BG_CARD, fg=FG_TEXT, troughcolor="#3a3f52",
                activebackground=ACCENT, highlightthickness=0, bd=0,
            ).grid(row=row, column=1, padx=6, pady=3)
            cb()

        ttk.Checkbutton(
            tune_grp,
            text="Wyłącz rubber-banding (AI NIE zwalnia sztucznie o 15-50%, gdy jest przed Tobą!)",
            variable=self.ai_norb_var
        ).pack(anchor="w", padx=10, pady=(6, 10))

        st_grp = ttk.LabelFrame(self.tab_ai, text="Aktualny stan AI w grze (średnia na Real80)")
        st_grp.pack(fill="x", padx=14, pady=6)
        self.ai_status_var = tk.StringVar(value="")
        ttk.Label(st_grp, textvariable=self.ai_status_var, foreground="#e0e696").pack(anchor="w", padx=10, pady=10)

        btns = ttk.Frame(self.tab_ai, style="Card.TFrame")
        btns.pack(fill="x", padx=14, pady=(8, 6))
        tk.Button(
            btns, text="Zastosuj własne ustawienia AI (8 torów)", bg=GREEN, fg="white", relief="flat",
            font=("Segoe UI", 9, "bold"), pady=7, command=self._apply_ai_custom
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        tk.Button(
            btns, text="Wygeneruj 5 presetów do menu gry (40 plików)", bg="#1f7a8c", fg="white", relief="flat",
            font=("Segoe UI", 9, "bold"), pady=7, command=self._generate_ai_presets_ui
        ).pack(side="left", fill="x", expand=True, padx=4)
        tk.Button(
            btns, text="Przywróć OEM (!Backup_oem)", bg=RED, fg="white", relief="flat",
            font=("Segoe UI", 9, "bold"), pady=7, command=self._restore_ai_ui
        ).pack(side="right", fill="x", expand=True, padx=(4, 0))

        ttk.Label(
            self.tab_ai,
            text="Menu w grze: OPTIONS->DISPLAY (UI Scale, UI Filter) | QUICK RACE (Direction, AI Skill + fizyka, Start Pos, Ghost/Eliminator)",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=14, pady=(2, 10))

    def _refresh_ai_status(self):
        info = read_ai_summary(self.game_root)
        self.ai_status_var.set(
            f"Gaz: {info['throttle']:.0%} | Zakręty: {info['corner']:.2f}x | "
            f"Prowadzenie: {info['ahead_corner']:.2f}x | Hamowanie: {info['brake']:.2f}m | "
            f"Dystans stop w tłoku: {info.get('stop_gap', 0.0):.2f}m"
        )

    def _apply_ai_preset(self, key: str):
        label, cfg = AI_PRESETS[key]
        self.ai_thr_var.set(cfg.throttle_floor)
        self.ai_cor_var.set(cfg.corner_scale)
        self.ai_brk_var.set(cfg.brake_dist_mul)
        self.ai_agg_var.set(cfg.traffic_aggression)
        self.ai_norb_var.set(cfg.disable_rubberband)
        if key == "normal":
            n = restore_ai_oem(self.game_root)
        else:
            n = apply_ai_difficulty(self.game_root, cfg)
        self._refresh_ai_status()
        self.status_var.set(f"Ustawiono poziom trudności AI: {label} ({n} plików class_AI_*.bin)!")

    def _apply_ai_custom(self):
        cfg = AIDifficultyConfig(
            throttle_floor=self.ai_thr_var.get(),
            corner_scale=self.ai_cor_var.get(),
            brake_dist_mul=self.ai_brk_var.get(),
            disable_rubberband=self.ai_norb_var.get(),
            traffic_aggression=self.ai_agg_var.get(),
        )
        n = apply_ai_difficulty(self.game_root, cfg)
        self._refresh_ai_status()
        self.status_var.set(f"Zapisano własne parametry trudności AI w {n} plikach!")

    def _generate_ai_presets_ui(self):
        try:
            n = generate_all_ai_presets(self.game_root)
            self._refresh_ai_status()
            self.status_var.set(f"Wygenerowano {n} plików w Data\\AI_Presets\\* dla menu AI SKILL w grze!")
        except Exception as e:
            messagebox.showerror("Błąd", str(e))

    def _restore_ai_ui(self):
        n = restore_ai_oem(self.game_root)
        self._refresh_ai_status()
        self.status_var.set(f"Przywrócono oryginalne AI z !Backup_oem ({n} plików).")

    def _restore_binaries_ui(self):
        try:
            restore_binaries(self.game_root)
            self._refresh_patch_status()
            self.status_var.set("Przywrócono oryginalne Big Scale Racing.exe i bamms.dll z !Backup_oem.")
        except PermissionError:
            messagebox.showerror("Plik zablokowany", "Najpierw zamknij grę Big Scale Racing.exe!")

    # ---------------- TAB 5: FILE DECODER & .FSP TEXTURES ----------------
    def _build_decoder_tab(self):
        grp_fsp = ttk.LabelFrame(self.tab_dec, text="Przeglądarka tekstur (.fsp ↔ .tga)")
        grp_fsp.pack(fill="x", padx=14, pady=(12, 8))

        # Folder selector row
        frow = ttk.Frame(grp_fsp, style="Card.TFrame")
        frow.pack(fill="x", padx=10, pady=(8, 4))
        ttk.Label(frow, text="Folder:").pack(side="left")

        maps_high = self.game_root / "Data" / "Maps_high"
        folder_choices = ["Maps_high (główne)"]
        if maps_high.exists():
            for sub in sorted(p.name for p in maps_high.iterdir() if p.is_dir()):
                folder_choices.append(f"Maps_high\\{sub}")

        self.fsp_folder_var = tk.StringVar(value=folder_choices[0])
        self.cmb_fsp_folder = ttk.Combobox(
            frow, textvariable=self.fsp_folder_var, state="readonly", width=26, values=folder_choices
        )
        self.cmb_fsp_folder.pack(side="left", padx=(6, 12))
        self.cmb_fsp_folder.bind("<<ComboboxSelected>>", lambda _e: self._load_fsp_folder())

        self.fsp_counter_var = tk.StringVar(value="0 / 0")
        ttk.Label(frow, textvariable=self.fsp_counter_var, style="Val.TLabel").pack(side="right")

        # Main preview + navigation row
        fsp_mid = ttk.Frame(grp_fsp, style="Card.TFrame")
        fsp_mid.pack(fill="x", padx=10, pady=4)

        left_col = ttk.Frame(fsp_mid, style="Card.TFrame")
        left_col.pack(side="left", fill="both", expand=True, padx=(0, 12))

        nav_row = ttk.Frame(left_col, style="Card.TFrame")
        nav_row.pack(fill="x", pady=(2, 8))
        tk.Button(
            nav_row, text="◀ Poprzedni", bg="#3d4254", fg="white", relief="flat",
            font=("Segoe UI", 9, "bold"), padx=14, pady=5, command=lambda: self._step_fsp(-1)
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            nav_row, text="Następny ▶", bg="#3d4254", fg="white", relief="flat",
            font=("Segoe UI", 9, "bold"), padx=14, pady=5, command=lambda: self._step_fsp(1)
        ).pack(side="left")

        self.fsp_source_var = tk.StringVar(value="Źródło: —")
        ttk.Label(left_col, textvariable=self.fsp_source_var, style="Val.TLabel").pack(anchor="w")

        self.fsp_path_var = tk.StringVar(value="Ścieżka: —")
        ttk.Label(left_col, textvariable=self.fsp_path_var, style="Muted.TLabel", wraplength=390).pack(
            anchor="w", pady=(2, 2)
        )

        self.fsp_info_var = tk.StringVar(value="Wymiary: —")
        ttk.Label(left_col, textvariable=self.fsp_info_var, style="Muted.TLabel").pack(anchor="w", pady=(0, 8))

        act_row = ttk.Frame(left_col, style="Card.TFrame")
        act_row.pack(fill="x", pady=(2, 4))
        tk.Button(
            act_row, text="Eksportuj .tga", bg=ACCENT, fg="white", relief="flat",
            padx=10, pady=5, command=self._export_current_fsp
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            act_row, text="Podmień z .tga", bg=GREEN, fg="white", relief="flat",
            padx=10, pady=5, command=self._import_tga_to_current_fsp
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            act_row, text="Przywróć oryg.", bg=RED, fg="white", relief="flat",
            padx=10, pady=5, command=self._restore_current_fsp
        ).pack(side="left")

        self.fsp_preview_lbl = tk.Label(
            fsp_mid, text="Podgląd .fsp", bg="#14161e", fg=FG_MUTED,
            width=190, height=160, relief="solid", bd=1, cursor="hand2"
        )
        self.fsp_preview_lbl.pack(side="right", padx=4, pady=4)
        self.fsp_preview_lbl.bind("<Button-1>", lambda _e: self._open_full_fsp_preview())
        self._fsp_photo = None
        self._fsp_full_ppm: bytes | None = None
        self._fsp_files: list[Path] = []
        self._fsp_idx: int = 0

        grp_m = ttk.LabelFrame(self.tab_dec, text="Muzyka (.fs3 → .mp3)")
        grp_m.pack(fill="x", padx=14, pady=6)
        ttk.Label(
            grp_m,
            text="Rozkoduj dowolny plik muzyczny .fs3 z folderu Data\\Music do standardowego MP3.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=10, pady=(6, 4))
        tk.Button(
            grp_m, text="Wybierz plik .fs3 i zapisz jako .mp3", bg=ACCENT, fg="white",
            relief="flat", padx=14, pady=5, command=self._decode_fs3_ui
        ).pack(anchor="w", padx=10, pady=(0, 8))

        grp_l = ttk.LabelFrame(self.tab_dec, text="Pliki językowe (Data\\Languages\\*.bin → .txt)")
        grp_l.pack(fill="x", padx=14, pady=6)
        ttk.Label(
            grp_l,
            text="Wyeksportuj wszystkie napisy gry (np. Polish.bin lub English.bin) do czytelnego pliku tekstowego.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=10, pady=(6, 4))
        tk.Button(
            grp_l, text="Eksportuj plik językowy .bin do .txt", bg=ACCENT, fg="white",
            relief="flat", padx=14, pady=5, command=self._decode_lang_ui
        ).pack(anchor="w", padx=10, pady=(0, 8))

    def _load_fsp_folder(self):
        sel = self.fsp_folder_var.get()
        if sel == "Maps_high (główne)":
            folder = self.game_root / "Data" / "Maps_high"
        else:
            folder = self.game_root / "Data" / sel
        if not folder.exists():
            self._fsp_files = []
            self._fsp_idx = 0
            self.fsp_counter_var.set("0 / 0")
            return
        self._fsp_files = sorted(folder.glob("*.fsp"), key=lambda p: p.name.lower())
        self._fsp_idx = 0
        self._show_current_fsp()

    def _step_fsp(self, delta: int):
        if not self._fsp_files:
            return
        self._fsp_idx = (self._fsp_idx + delta) % len(self._fsp_files)
        self._show_current_fsp()

    def _show_current_fsp(self):
        if not self._fsp_files:
            self.fsp_counter_var.set("0 / 0")
            self.fsp_source_var.set("Źródło: brak plików .fsp")
            self.fsp_path_var.set("Ścieżka: —")
            self.fsp_info_var.set("Wymiary: —")
            self.fsp_preview_lbl.configure(image="", text="Brak plików")
            return
        p = self._fsp_files[self._fsp_idx]
        self.fsp_counter_var.set(f"{self._fsp_idx + 1} / {len(self._fsp_files)}")
        sel = self.fsp_folder_var.get()
        if sel == "Maps_high (główne)":
            src_desc = "Źródło: Główne tekstury gry (Maps_high)"
        else:
            sub = sel.split("\\", 1)[1]
            src_desc = f"Źródło: Podfolder / Trasa '{sub}'"
        self.fsp_source_var.set(src_desc)
        try:
            rel = p.relative_to(self.game_root)
        except ValueError:
            rel = p
        self.fsp_path_var.set(f"Ścieżka: {rel}")

        try:
            w, h, fmt, rgba = decode_fsp_to_rgba(p)
            fmt_name = {2: "16-bit RGB565", 4: "16-bit ARGB1555", 5: "16-bit ARGB4444", 7: "24-bit BGR", 11: "32-bit BGRA"}.get(fmt, f"fmt={fmt}")
            self.fsp_info_var.set(f"Wymiary: {w} × {h} px  |  Format: {fmt_name}")
            ppm = rgba_to_ppm(w, h, rgba)
            self._fsp_full_ppm = ppm
            img = tk.PhotoImage(data=ppm)
            step = max(1, max(w, h) // 155)
            if step > 1:
                img = img.subsample(step, step)
            self._fsp_photo = img
            self.fsp_preview_lbl.configure(image=img, text="")
        except Exception as e:
            self._fsp_photo = None
            self._fsp_full_ppm = None
            self.fsp_preview_lbl.configure(image="", text=f"Nieobsługiwany\nformat\n({p.name})")
            self.fsp_info_var.set(f"Uwaga: {e}")

    def _open_full_fsp_preview(self):
        if not self._fsp_files or not self._fsp_full_ppm:
            return
        p = self._fsp_files[self._fsp_idx]
        win = tk.Toplevel(self)
        win.title(f"Podgląd 1:1 — {p.name}")
        win.configure(bg=BG_DARK)
        full_img = tk.PhotoImage(data=self._fsp_full_ppm)
        lbl = tk.Label(win, image=full_img, bg="#111319", bd=0)
        lbl.image = full_img  # keep reference alive
        lbl.pack(padx=12, pady=12)
        tk.Label(
            win, text=f"{p.name} ({full_img.width()} × {full_img.height()} px)  —  kliknij Esc, aby zamknąć",
            bg=BG_DARK, fg=FG_MUTED, font=("Segoe UI", 9)
        ).pack(pady=(0, 10))
        win.bind("<Escape>", lambda _e: win.destroy())

    def _export_current_fsp(self):
        if not self._fsp_files:
            return
        src_p = self._fsp_files[self._fsp_idx]
        dst = filedialog.asksaveasfilename(
            title="Zapisz jako .tga",
            initialfile=src_p.with_suffix(".tga").name,
            defaultextension=".tga",
            filetypes=[("Targa Image (*.tga)", "*.tga")],
        )
        if not dst:
            return
        try:
            w, h, _fmt = fsp_to_tga(src_p, Path(dst))
            self.status_var.set(f"Wyeksportowano {src_p.name} ({w}x{h}) → {Path(dst).name}")
        except Exception as e:
            messagebox.showerror("Błąd eksportu .fsp", str(e))

    def _import_tga_to_current_fsp(self):
        if not self._fsp_files:
            return
        dst_p = self._fsp_files[self._fsp_idx]
        src = filedialog.askopenfilename(
            title=f"Wybierz plik .tga do podmiany {dst_p.name}",
            filetypes=[("Targa Image (*.tga)", "*.tga")],
        )
        if not src:
            return
        try:
            w, h, fmt = tga_to_fsp(Path(src), dst_p)
            self._show_current_fsp()
            self.status_var.set(f"Podmieniono {dst_p.name} ({w}x{h}, fmt={fmt})!")
        except Exception as e:
            messagebox.showerror("Błąd importu .tga", str(e))

    def _restore_current_fsp(self):
        if not self._fsp_files:
            return
        dst_p = self._fsp_files[self._fsp_idx]
        try:
            rel = dst_p.relative_to(self.game_root)
            bak_p = self.game_root / "!Backup_oem" / rel
            if not bak_p.exists():
                messagebox.showwarning("Brak kopii", f"Nie znaleziono oryginału w:\n{bak_p}")
                return
            dst_p.write_bytes(bak_p.read_bytes())
            self._show_current_fsp()
            self.status_var.set(f"Przywrócono oryginalną teksturę {dst_p.name} z !Backup_oem.")
        except Exception as e:
            messagebox.showerror("Błąd przywracania", str(e))

    def _decode_fs3_ui(self):
        src = filedialog.askopenfilename(
            title="Wybierz plik .fs3",
            initialdir=str(self.game_root / "Data" / "Music"),
            filetypes=[("BSR Music (*.fs3)", "*.fs3")],
        )
        if not src:
            return
        src_p = Path(src)
        dst = filedialog.asksaveasfilename(
            title="Zapisz jako MP3",
            initialfile=src_p.with_suffix(".mp3").name,
            defaultextension=".mp3",
            filetypes=[("MP3 Audio (*.mp3)", "*.mp3")],
        )
        if not dst:
            return
        decode_fs3_to_mp3(src_p, Path(dst))
        self.status_var.set(f"Rozkodowano {src_p.name} → {Path(dst).name}")

    def _decode_lang_ui(self):
        src = filedialog.askopenfilename(
            title="Wybierz plik językowy .bin",
            initialdir=str(self.game_root / "Data" / "Languages"),
            filetypes=[("BSR Language (*.bin)", "*.bin")],
        )
        if not src:
            return
        src_p = Path(src)
        entries = parse_language_bin(src_p)
        dst = filedialog.asksaveasfilename(
            title="Zapisz eksport jako .txt",
            initialfile=src_p.with_suffix(".txt").name,
            defaultextension=".txt",
            filetypes=[("Text file (*.txt)", "*.txt")],
        )
        if not dst:
            return
        lines = [f"[{sid:04d}] {key} = {val}" for sid, key, val in entries]
        Path(dst).write_text("\n".join(lines), encoding="utf-8")
        self.status_var.set(f"Wyeksportowano {len(entries)} napisów z {src_p.name}!")

    def _launch_game(self):
        exe = self.game_root / "Big Scale Racing.exe"
        if not exe.exists():
            messagebox.showerror("Brak pliku", f"Nie znaleziono:\n{exe}")
            return
        try:
            res = ctypes.windll.shell32.ShellExecuteW(
                None, "open", str(exe), None, str(self.game_root), 1
            )
            if res <= 32:
                messagebox.showerror("Błąd uruchamiania", f"ShellExecuteW zwrócił kod błędu: {res}")
            else:
                self.status_var.set("Uruchomiono Big Scale Racing.exe")
        except Exception as e:
            messagebox.showerror("Błąd uruchamiania", str(e))


if __name__ == "__main__":
    # Game root is parent of BSR_ModTools/
    root_dir = Path(__file__).resolve().parents[2]
    app = BSRModSuite(root_dir)
    app.mainloop()

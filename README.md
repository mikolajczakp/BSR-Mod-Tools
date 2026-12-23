# BSR Mod Tools

**10A.4 · Windows source preview** — [Download ZIP](https://github.com/mikolajczakp/BSR-Mod-Tools/archive/refs/heads/preview-10a4.zip)

**PL** To wersja źródłowa. Rozpakuj jako `BSR_ModTools`. Skrypt `build-preview.cmd` kompiluje i testuje bibliotekę x86. Nie zmienia instalacji gry. Pełny tryb Championship wymaga przygotowanego środowiska 5X2. Instalator dla czystej gry jest jeszcze w przygotowaniu.

**EN** This branch contains the source for the track editor, launcher and expanded championships. Run `build-preview.cmd` on Windows with Rust, the i686 MSVC target, Visual Studio C++ Build Tools and Windows SDK installed. It builds and tests the proxy without installing it. The installation instructions below cover the base mod only.

### Championship preview

In a provisioned 5X2 installation, open **Single-Player → Championship**. Original retains the stock career. Sprint Cup has four dry rounds of two minutes. World Championship has eight rounds with optional two-minute qualifying and four-minute races. Each series has 12 drivers. Select **New Season** or **Continue**. After qualifying, open **Standings** and press Enter to inspect the starting grid.

A clean checkout does not provision the separate 5X2 game directory, generated grids, track library, local car models or build-specific launcher manifest. Installing the DLL alone will not enable this menu. Keep existing saves and original game files separate. The qualifying grid survived a restart in the Real80 test. End-of-race championship points still need an in-game check.

Mod and toolkit for **Big Scale Racing v1.11 B** (BumbleBeast, 4Space engine, Direct3D 7).

The project has two parts that work together:

| Part | Folder | What it is |
| :--- | :--- | :--- |
| **Game mod** | [`modmenu/`](modmenu) | A 32-bit Rust proxy `bamms.dll`. It loads the original physics DLL and hooks the game in memory. It adds new race modes, menu rows, HUD elements and up to 31 cars in every race type. |
| **BSR Mod Suite** | [`tools/`](tools) | A Python/Tkinter desktop tool: car physics editor, AI difficulty presets, track grid editor, EXE patcher, file decoders. |

Research notes on file formats and engine internals are in [`docs/`](docs).

> This repository contains **only original code and documentation**. No game files (executables, textures, models, sounds, data tables) are included or accepted. You need your own copy of the game.

## What the mod adds

All options appear as extra rows in the game's own menus (**QUICK RACE**, **TIME TRIAL**, **OPTIONS > DISPLAY**).

| Feature | Description |
| :--- | :--- |
| **31 cars in every race** | Up to 30 opponents in OPEN RACE and in CUP RACE. The stock game limits CUP RACE to 24 opponents because each class has only 24 drivers. The mod tops up the driver pool in memory (copies of the class drivers with unique names). Game data files are not changed. |
| **DIRECTION** | `NORMAL` / `REVERSE` / `MIRROR` / `MIRROR REV`. Every track can be driven backwards. Reverse tracks use their own start grid (`*_meta_rev.fso`). `MIRROR` drives a track as its mirror image: the 3D view, the minimap (with the car arrows and sector rings) and your steering are flipped, while the HUD and texts stay readable. No track file is changed. Experimental: texts on the cars and the track still appear mirrored and the sound is not panned the other way. |
| **RACE MODE** | `STANDARD`, `ELIMINATOR`, `SECTORS`, `CLASS`, `TEAMS`. See [docs/race-modes.md](docs/race-modes.md). |
| **AI SKILL** | Five levels, `EASY` to `NIGHTMARE`. Difficulty comes from the AI's driving style only (throttle limits, rubber-banding, cornering speed, braking distance). No level gives the AI extra engine power. `NORMAL` is the original game AI and `EASY` also has a weaker engine. |
| **START POS** | `BACK` / `MIDDLE` / `FRONT` / `RANDOM`. |
| **GHOST MODE** | Cars do not collide with each other. Works in every race mode. |
| **UI SCALE / UI FILTER** | 100% to 200% HUD and menu scale, sharp or smooth scaling, for HD displays. |
| **CAMERA FOV** | Widens the horizontal field of view of the race cameras by 5 to 30 degrees (stock: 80). Set it in `OPTIONS > DISPLAY`, in the `DISPLAY` entry of the pause menu, or in the live menu. |
| **LAP DELTA** | `OFF` / `ON`. A panel in the lower left corner shows the time difference to your best lap while you drive (green = faster, orange = slower), and the last and best lap times. Set it in `OPTIONS > DISPLAY` or in the `DISPLAY` entry of the pause menu. |
| **Live physics menu** | `Insert` opens a trainer-style menu drawn in Direct3D 7 (works in exclusive fullscreen). Numpad keys change torque, RPM, gravity, drivetrain, grip, steering and brakes of your car while you drive. See [modmenu/README.md](modmenu/README.md). |
| **Minimap** | Native vector arrows and two-digit position badges. |
| **Crash fixes** | Fixes for crashes with 13+ cars (HUD position table, collision pair buffers) and for AI line lookups on tracks with fewer AI lines. |

The settings are stored in `bsr_mod.ini` in the game folder.

## Requirements

- Big Scale Racing **v1.11 B**, Windows.
- A **clean backup of the original game files**. The tools read originals from a folder named `!Backup_oem` inside the game directory (the EXE, `bamms.dll` and the `Data` folder with the original structure, for example `!Backup_oem\Data\Tracks\...`). Create it before you change anything.
- [Microsoft Visual C++ Redistributable 2015-2022 (x86)](https://aka.ms/vs/17/release/vc_redist.x86.exe). The mod DLL needs `vcruntime140.dll`. The 32-bit version is required, even on 64-bit Windows.
- To run the Mod Suite: Python 3.9 or newer with Tkinter (developed on 3.12). No `pip` packages are needed. The installer from python.org includes Tkinter.
- To build the mod yourself: Rust with the `i686-pc-windows-msvc` target.

## Base mod installation

1. Put this repository **inside the game folder**, so the path is `<game folder>\BSR_ModTools`. The Mod Suite finds the game folder as the parent of the repository folder.
2. Create the `!Backup_oem` backup described above.
3. Rename the game's `bamms.dll` to `bamms_orig.dll`.
4. Build the mod (see below) and copy the resulting `bamms.dll` into the game folder.
5. Start `tools/run_suite.bat`, open **Patche i Limity** and apply the patches. They raise the opponent limit, fix the HUD table and fix the crashes listed above. The EXE is always patched starting from the original in `!Backup_oem`.
6. Open the **Tory i Siatka** tab and click *Odtwórz komplet torów z OEM*. It builds the 32-position start grids for all tracks, including the `REVERSE` files, from your backup. Every track should then show 32 positions in both columns. Without these files `DIRECTION = REVERSE` has no effect.
7. Open the **Trudność AI** tab and click *Wygeneruj 5 presetów do menu gry (40 plików)*. It creates `Data\AI_Presets` for the `AI SKILL` row. Without these files `AI SKILL` falls back to the stock AI files.
8. Start the game and open **QUICK RACE**.

The mod does not ship any game data. The grids and presets in steps 6 and 7 are generated from your own copy of the game.

To uninstall, delete the mod `bamms.dll` and rename `bamms_orig.dll` back to `bamms.dll`. Restore patched files from `!Backup_oem`.

## Building the mod

```powershell
rustup target add i686-pc-windows-msvc
cargo build --manifest-path modmenu/Cargo.toml --release --target i686-pc-windows-msvc
```

The result is `modmenu/target/i686-pc-windows-msvc/release/bamms.dll`. The project has no external crates. The release profile uses LTO, so the build takes a minute. Close the game before copying the new DLL, because Windows locks it while the game runs.

The proxy exports the same functions as the original physics library (`modmenu/bamms.def`) and forwards them to `bamms_orig.dll`.

## BSR Mod Suite

Start it with `tools/run_suite.bat` or `python tools/bsr_suite.py`. The suite treats the parent of the repository folder as the game folder (see Installation).

| Tab | Purpose |
| :--- | :--- |
| **Fizyka Aut** | Edit car physics (`bamms_*_mid.bin` and `bamms_*_high.bin`): mass, torque, RPM, springs, brakes, aerodynamics. |
| **Tory i Siatka** | Status of the `NORMAL` and `REVERSE` start grids for all 8 tracks, 2D grid editor (32 positions, both variants), rebuild from the backup. |
| **Trudność AI** | Generate `class_AI_*.bin` presets for the five difficulty levels. |
| **Nawierzchnie** | Edit surface physics (`Materials.bin`). |
| **Patche i Limity** | Patch `Big Scale Racing.exe` and the physics DLL (opponent limit, HUD table, crash fixes, minimap badges). |
| **Dekoder Plików** | Decode and inspect game formats (`.fsp`, `.fso`, encrypted `.bin`, `.fs3`). |

Each module in `tools/` can also be imported on its own (`bsr_crypto`, `bsr_fsp`, `bsr_physics`, `bsr_ai`, `bsr_reverse`, `bsr_patches`, `bsr_materials`, `bsr_track_editor`).

## Repository layout

```
modmenu/            Rust proxy DLL (the in-game mod)
  src/lib.rs        hooks, menu rows, Eliminator, Ghost, driver pool, AI
  src/sectors.rs    SECTORS mode and shared D3D7 drawing helpers
  src/classes.rs    CLASS mode
  src/teams.rs      TEAMS mode
  src/hudlist.rs    HUD list under the minimap
tools/              Python Mod Suite and format libraries
docs/               file formats, engine notes, race modes
```

## Status

The mod was developed and tested by playing the game. It is a hobby project and is not affiliated with BumbleBeast. Back up your game before use. Online play is not supported.

Known limitations:

- The mod depends on fixed addresses in `Big Scale Racing.exe` v1.11 B. Other versions are not supported.
- 31 cars is the current maximum. The engine allocates 32 car slots.

See [CHANGELOG.md](CHANGELOG.md) for the release history.

## License

[MIT](LICENSE). The license covers the code and documentation in this repository only. Big Scale Racing and its files belong to their owners.

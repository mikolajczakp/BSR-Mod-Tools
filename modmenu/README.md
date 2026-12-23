# bamms.dll: the in-game mod

A 32-bit Rust DLL (`cdylib`, no external crates) that replaces the physics library `bamms.dll` of Big Scale Racing v1.11 B. It exports the same 10 functions (`bamms.def`) and forwards every call to the original library, which must be renamed to `bamms_orig.dll`. On load it patches the running game in memory: new menu rows, race modes, HUD panels and the driver pool for 31 cars.

For installation, features and the Mod Suite see the [main README](../README.md). The race modes are described in [docs/race-modes.md](../docs/race-modes.md).

## Build

```powershell
rustup target add i686-pc-windows-msvc
cargo build --release --target i686-pc-windows-msvc
```

The result is `target/i686-pc-windows-msvc/release/bamms.dll`. The build has no warnings. Keep it that way.

## Source layout

| File | Content |
| :--- | :--- |
| `src/lib.rs` | DLL entry, forwarding of the original exports, memory hooks, extra menu rows and `bsr_mod.ini`, Eliminator, Ghost, driver pool (31 cars), AI difficulty (preset files, EASY engine handicap), minimap arrows, live physics settings. |
| `src/sectors.rs` | SECTORS mode. Also the shared Direct3D 7 drawing helpers (`draw_tris`, `push_quad`, `text_extent`) used by every HUD panel. |
| `src/classes.rs` | CLASS mode (class mix, grid order, ranking inside the player's class). |
| `src/teams.rs` | TEAMS mode (teams, skins, place points, regrouped results). |
| `src/hudlist.rs` | The list under the minimap shared by CLASS and TEAMS. |
| `src/livemenu.rs` | The live physics menu (`Insert` + Numpad) and its Direct3D 7 panel. |

## Live physics menu

Press `Insert` during a race. The menu works in exclusive fullscreen and in a window. It changes the physics of the **player's** car while you drive.

| Key | Action |
| :--- | :--- |
| `Insert` | Open or close the menu. |
| `Numpad 8` / `Numpad 2` | Select the row above or below. |
| `Numpad 4` / `Numpad 6` | Decrease or increase the value. |
| `Numpad 5` | Reset the selected row to stock, or run the preset. |

| Row | Range | Step |
| :--- | :--- | :--- |
| `ENGINE TORQUE` | 0.5x to 5.0x | 0.1 |
| `MAX RPM` | 0.5x to 3.0x | 0.1 |
| `GRAVITY` | `STOCK`, or 1.0 to 25.0 m/s2 | 0.5 |
| `DRIVETRAIN` | `STOCK`, `RWD (0/100)`, `SPORT (30/70)`, `4X4 (50/50)`, `FWD (100/0)` | |
| `FRONT GRIP`, `REAR GRIP` | 0.15x to 2.50x | 0.05 |
| `STEERING` | 0.5x to 2.5x | 0.1 |
| `BRAKES` | 0.5x to 4.0x | 0.25 |
| `CAMERA FOV` | `STOCK`, `+5 DEG` to `+30 DEG` | 5 degrees |
| `PRESET: DRIFT` | rear-wheel drive, loose rear, deep steering | |
| `RESET PHYSICS` | all physics rows back to stock (does not touch `CAMERA FOV`) | |

`CAMERA FOV` is not a physics value. It is the same saved setting as `OPTIONS > DISPLAY > CAMERA FOV`: it widens the horizontal view angle of the race cameras (stock 80 degrees), takes effect at once and is kept in `bsr_mod.ini`.

The arrow keys are never used, so steering is not affected. The keys are read only while a race is drawn on screen. Numpad presses in the game menus change nothing.

The panel is drawn with the engine's own HUD fonts and Direct3D 7 quads. An earlier version used a layered Win32 window, which is invisible in exclusive fullscreen.

## Logs

The mod writes `bsr_debug.log` and `bsr_modmenu.log` into the game folder. They contain the hook installation checks, the driver pool top-up and per-lap telemetry. Attach `bsr_debug.log` to bug reports.

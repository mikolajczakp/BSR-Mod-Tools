# Changelog

## Early Access 11A

- Added Install.cmd, local x86 build, isolated launcher, OEM grids, EA_Loop and Polish setup guide.

## Unreleased

### 10A.4 source preview

- Added the 3D track editor, weather and season controls, launcher and grouped race setup.
- Added Sprint Cup and World Championship, separate season saves, standings and qualifying grid persistence.
- Added a Windows x86 build and offline test script. Full 5X2 setup on a clean installation is pending.

### Game mod (`bamms.dll`)

- **CAMERA FOV**: `STOCK` and `+5` to `+30 DEG` for the race cameras. Set it in `OPTIONS > DISPLAY`, in the new `DISPLAY` entry of the pause menu (under `SOUND`), or in the live menu. The change is applied at once, without switching the camera.
- The in-race `DISPLAY` menu also has `UI SCALE` and `UI FILTER`. All rows stay in step with each other.

## 1.0.0

First complete release. It follows the first upload (Mod Suite 2.2, Numpad menu 0.4, reverse tracks).

### Game mod (`bamms.dll`)

- **31 cars in every race**, including CUP RACE (the stock limit is 24 opponents).
- **DIRECTION** `NORMAL` / `REVERSE` with separate start grids for reversed tracks.
- **RACE MODE**: `STANDARD`, `ELIMINATOR`, `SECTORS`, `CLASS`, `TEAMS` (see [docs/race-modes.md](docs/race-modes.md)).
- **ELIM TIME** replaces `RACE LENGTH` in Eliminator.
- **AI SKILL** with five levels, **START POS**, **GHOST MODE**.
- **UI SCALE** (100% to 200%) and **UI FILTER** in `OPTIONS > DISPLAY`.
- **Live physics menu** (`Insert` + Numpad) is now drawn in Direct3D 7 and works in exclusive fullscreen. It reacts only while a race is on screen.
- Native minimap arrows and two-digit position badges. Fixes for crashes with 13 or more cars.
- Settings are saved in `bsr_mod.ini`.

### BSR Mod Suite (Python)

- New tab **Tory i Siatka**: status of the `NORMAL` and `REVERSE` start grids, a 2D grid editor with 32 positions for both variants, rebuild from the backup.
- The patcher no longer creates `Data\minimap_arrow.tga`. The game does not read it, because the minimap arrows are drawn as vectors.

### Documentation

- `README.md` rewritten. New `docs/race-modes.md`. `modmenu/README.md` describes the build and the live menu.

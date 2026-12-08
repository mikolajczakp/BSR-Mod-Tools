# Changelog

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

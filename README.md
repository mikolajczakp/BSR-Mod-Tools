# BSR Mod Tools — Big Scale Racing Modding Suite

Open-source modding toolkit and documentation for **Big Scale Racing (v1.11 B)** by BumbleBeast.

## Structure
- `tools/` — Python **BSR Mod Suite** (GUI tweaker, physics editor, binary decoders, `.exe` & `bamms.dll` patcher)
- `modmenu/` — *(Upcoming)* Native 32-bit Rust `.dll` for live in-game Mod Menu
- `docs/` — Reverse-engineered file formats, XOR encryption, `bamms.dll` physics map, and engine offsets

## Quick Start
1. Make sure you have a clean backup of original game files in `!Backup_oem/` inside the game directory.
2. Run `tools/run_suite.bat` (or `python tools/bsr_suite.py`).

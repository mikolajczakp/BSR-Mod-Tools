# Big Scale Racing (v1.11 B) — Reverse Engineering & File Format Reference

## 1. File Formats & XOR Encryption
Repeating 16-byte XOR key used by `.fs3`, `Data\Languages\*.bin`, `Data\Tracks\*.bin`, `Data\weather*.bin`, `Data\class_AI_*.bin`, and `Data\Materials.bin` (starting at byte offset 12):

```
47 C3 F5 12 38 E9 B5 91 25 63 06 D9 AA 6F 3A 73
```

| Extension | Format | Notes |
| :--- | :--- | :--- |
| `.tga` | Standard Targa image | Unencrypted (car skins, wheels, SkinEditor) |
| `.fsw` | Standard RIFF WAVE (`.wav`) | Unencrypted, renamed extension |
| `.fs3` | MP3 audio | XOR-encrypted with 16-byte key from offset `0` |
| `.fsp` | Custom texture | 20-byte header (`width`, `height`, `fmt`, `flags`, `payloadSize`) + compressed pixel payload |
| `.fso` | 3D scene/mesh | Header `FSO_Database` |
| `.fsm` | Material table | Header `FSO_Mattable` |
| `.fst` | Track terrain | Header `FST_Terrain` |
| `Materials.bin` | Surface physics | 12-byte unencrypted header (3 floats: `0.033, 0.075, 1.0`), then XOR-encrypted from offset `12` |
| `Languages\*.bin` | Localization strings | XOR from offset `0`: `uint32 count`, then `[uint32 id][key\0][val\0]` |

---

## 2. Car Physics (`bamms.dll` & `Data\Cars\<track>\bamms_*.bin`)
`bamms.dll` is a 32-bit Fortran/C++ multibody vehicle dynamics simulator exporting `bamms_GetVarIndex(int modelId, const char* varName)` (1-based Fortran index).

- **Model 1 (`bamms_*_mid.bin`)**: `1,963` doubles (`15,704` bytes)
- **Model 2 (`bamms_*_high.bin`)**: `2,743` doubles (`21,944` bytes) — unencrypted array of IEEE-754 64-bit `double`s

Key offsets in `bamms_*_high.bin`:
- `0x0238`: `CGRAV` (Z-axis gravity, default `9.80766`)
- `0x04D8`: `M_CAR` (chassis mass in kg)
- `0x0580`: `M_TOTAL` (total mass in kg)
- `0x0630` / `0x0660`: `SPRL_FRONT` / `SPRL_REAR` (spring stiffness)
- `0x0640` / `0x0670`: `DMPI_FRONT` / `DMPI_REAR` (damper compression)
- `0x0888`: `STEER_RAT` (steering ratio)
- `0x1820` & `0x1CB0`: `ENG_TC_MX` (max engine torque + pre-initialized runtime copy)
- `0x1828` & `0x1CA8`: `ENG_RP_MX` (max engine RPM + pre-initialized runtime copy)
- `0x18C8` / `0x18E0`: `ENG_PW_RR` / `ENG_PW_FR` (rear/front drivetrain torque split)
- `0x1DF8`: `BRAKE_MAX` (max brake force)
- `0x1E50`: `CW_CAR` (aerodynamic drag coefficient)

---

## 3. Executable & DLL Patch Offsets (`Big Scale Racing.exe` v1.11 B, ImageBase `0x00400000`)
- **`0x31DC8`**: Single Race default max opponents spinner (`0x07` = 7 AI / 8 cars)
- **`0x3DED5`**: `morecars` cheat max opponents (`0x0A` = 10 AI / 11 cars)
- **`0x39BED`**: Open Race max cars per class (`0x02` = 2 per class × 10 classes = 20 cars cap; raise to `0x1F` for up to 32 cars)
- **`0x37074`**: Race length `"20 MINS"` duration in minutes (`uint32`, default `20`)
- **`0x5948A` & `0x594CD`**: References to HUD position string pointer table (`0x004DE4D8`, originally only 12 entries `"1"`..`"12"`, causing `0xc0000005` crash at `0x0047AACB` on 13+ cars). Relocated to `.rdata` cave at `0x004D4C00` (`0xD4C00`) with 33 entries (`""`, `"1"`..`"32"`).
- **`bamms.dll` `0x91D80`**: Fortran `sqrt` domain-error branch (`DB 2D 80 DE 10 10` → `D9 EE 5A C3 90 90`, returning `0.0` instead of crashing with `run-time error M6201: MATH - sqrt: DOMAIN error`).
- **`Big Scale Racing.exe` `0x82F59` & `0x83109` (`CollisionWorld::Step` at `0x482B68`)**: Original stack arrays `int pair_a[20]` (`[ebp-0x160]`) and `int pair_b[20]` (`[ebp-0x50]`) had no bounds check on `pair_count` (`[ebp-0x68]`), overflowing into `Body* overlapping_bodies[20]` (`[ebp-0x110]`) and crashing at `0x0048431A` whenever >= 20 car pairs overlapped in broadphase. Relocated to `.data` BSS (`0x00526920` / `0x00526B20`) with `pair_count < 127` guard.
- **`Big Scale Racing.exe` `0x21790`, `0x218B7`, `0x21C4F`, `0x21CEA`, `0x2234D` (AI line index NULL deref crash `0x004223A8` on KZS / Zwolle)**: Switching from a 6-AI-line track (Real80/EVMC/etc.) to KZS (`1` AI line `meta_aii01`) or Zwolle (`4` AI lines `meta_aii01..04`) leaves `Player1->ai_line_index` (`+0xF8`) stale (`1..4 >= num_ai_lines`), causing `ai_lines[idx]` lookups to return `NULL`. Patched all 5 sites to clamp out-of-bounds indices to `ai_lines[0]`.
- **`FSO_Database` Material Table**: Variable-length per-node records (`16 B header + null-terminated material name`): 24 B (`"default\0"`) on 6 tracks, 20 B (`"mmm\0"`) on `KZS`, and mixed 20 B / 24 B on `Zwolle`.
- **Minimap Checkpoint Dots (`Data/Tracks/<track>.bin`)**: After 16-byte XOR decrypt, `0x039C` holds `uint32 num_cp` (`reg_cp + 1`), and `0x03A0` (S), `0x04A0` (M), `0x05A0` (L) each hold 32 `int32 (x, y)` pairs where indices `1 .. reg_cp - 1` correspond to `CP2 .. CP_last`.
- **Minimap 2-Digit Badges (`Big Scale Racing.exe` `0x1B244`, `0x1B669`, `0x1B6BE`, `0x1B6CD` + `font_minimap.fsp`)**: Expanded sprite batch buffer `66 → 127`, skipped dead Loop 2 (`0x41B6BE → 0x41B8C2`), and installed 2-digit emitter (`1..99`, `ix ± 4`) using upgraded high-contrast solid pill badges in `font_minimap.fsp`.
- **Single Race Menu UI (`Big Scale Racing.exe` `0x431B00..0x431E20`)**: Builds rows dynamically via `Menu::AddItem` (`0x4188FE`) / `Menu::GetItem` (`0x419707`) with localized IDs (`103` GO, `105` CLASS, `107` TEAM, `104` TRACK, `108` RACE LENGTH, `110` RACE TYPE, `2201` OPPONENTS, `132` WEATHER) — ready for injecting a native `REVERSE: OFF/ON` toggle via `bamms.dll`.
- **Engine Car / Collision Capacities**:
  - `GameApp::players[32]` (`Player1` + `Player2` + up to `30` AI = 32 slots).
  - `Race::gridpos[32]` (`[race+0xEBC]`, count at `[race+0x920]`): if `num_gridpos <= car_idx` (`0x453AB1`), cars fall back to off-track `(car_idx * 5.0, 0.0, ground_z)`.
  - `CollisionWorld::AddBody` (`0x482A73`): `[this+0x08]` capped at `40` (`0x28`) rigid bodies.
- **`FSO_Database` (`*_meta.fso`) Splines & Segments**:
  - `m_meta_gridposXX` / `m_meta_checkpointXX`: 6-vertex segments `[A, A, 1/3, B, 2/3, B]`.
  - `m_meta_aiiXX`, `m_meta_aislXX`, `m_meta_aisrXX`: Vesc/3dsMax cubic Bezier triplets `[Anchor, HandleIn, HandleOut]` (`nv % 3 == 0`); reversing requires reversing triplet order AND swapping `(HandleIn, HandleOut)`.

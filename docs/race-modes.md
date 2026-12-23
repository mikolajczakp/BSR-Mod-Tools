# Race modes and menu options

The mod adds rows to the game's **QUICK RACE** menu. The choices are saved to `bsr_mod.ini` in the game folder.

Row order in QUICK RACE: `CLASS`, `TEAM`, `TRACK`, `DIRECTION`, `RACE MODE`, `RACE LENGTH` (`ELIM TIME` in Eliminator), `RACE TYPE`, `OPPONENTS`, `AI SKILL`, `START POS`, `GHOST MODE`, `WEATHER`.
`UI SCALE` and `UI FILTER` are in `OPTIONS > DISPLAY`. `DIRECTION` is also in `TIME TRIAL`.

## Common options

| Option | Values | Notes |
| :--- | :--- | :--- |
| `DIRECTION` | `NORMAL`, `REVERSE` | `REVERSE` drives the track backwards and uses `<track>_meta_rev.fso`, a reversed track file with its own 32-position grid. Edit the grids in the Mod Suite, tab *Tory i Siatka*. |
| `AI SKILL` | `EASY` to `NIGHTMARE` | Selects one of five generated `class_AI` presets. `NORMAL (OEM)` is the unmodified game AI. `EASY` drives with lower throttle limits and slower corners and has 0.78x engine torque. `HARD` removes the throttle limits and the rubber-banding (the AI no longer slows down when it is ahead). `EXPERT` adds faster corners (1.08x). `NIGHTMARE` adds faster corners (1.15x) and a longer braking distance (1.25x), the best combination measured. No level gives the AI more engine power than the stock car. |
| `START POS` | `BACK`, `MIDDLE`, `FRONT`, `RANDOM` | Player grid slot. In `CLASS` mode it applies inside the player's own class block. |
| `GHOST MODE` | `OFF`, `ON` | No car-to-car collisions. Walls and track stay solid. Works with every race mode. |
| `OPPONENTS` | up to 30 | 31 cars including the player. In CUP RACE the mod tops up the in-memory driver pool, so the stock limit of 24 per class does not apply. |

## ELIMINATOR

Last man standing. `ELIM TIME` replaces `RACE LENGTH` and sets the interval between eliminations (10, 15, 20, 25, 30 or 45 seconds; default 15). The first elimination comes 5 seconds after the first interval, so the field can spread out.

- At every interval the car in last place is eliminated. This can be the player.
- Eliminated cars disappear from the track and from the minimap.
- The remaining time to the next elimination is shown in the top right tile of the HUD. `ESC` pauses the countdown.
- The race ends when one car is left. The full `RACE RESULTS` table and the 3D podium follow, with eliminated cars in the order they dropped out.
- Restarting the race brings all cars back.

## SECTORS

Points per sector, in the style of the Sector Shootout in Need for Speed: ProStreet.

- The track is split into 4 sectors at gates that lie at about 1/4, 2/4 and 3/4 of the track length (plus the start line).
- On entering a sector, 1000 points are at stake. They fall linearly and reach 0 after twice the reference time of the sector. The reference time is the time of the first car that finished the sector. Until then the mod uses an estimate based on the sector length.
- A car's score for a sector is the number of points left when it leaves the sector. Only the best score over the whole race counts.
- The car with the best score in a sector owns it. The sum of the four sector scores ranks the cars.
- A sector counts only if the car passes all its gates in order. A missed or out-of-order gate voids the measurement until the next sector border.
- HUD: a bar of four fields at the top (green: you own the sector, red: someone else does, dark: no score yet), the falling points counter, and the list `SECTOR POINTS` under the minimap. The ends of sectors 1 to 3 are marked `S1` to `S3` on the minimap.
- `RACE LENGTH` is the stock row. The final classification (HUD, results, podium) follows the sector points.

## CLASS

Cars of several classes race on one track. You are ranked only against the cars of your own class.

- `RACE TYPE` becomes a `CLASSES` spinner (2 to 12). All 13 classes remain eligible. Older `class_count=11` settings are capped at index 10 (12 classes).
- `OPPONENTS` follows the number of classes `k`: the minimum is `2k-1` and the value changes in steps of `2k`.
- The grid is ordered by the strength of the class (computed from engine torque and RPM in the physics files): the weakest class starts last. The player is placed in the block of their own class according to `START POS`.
- The standings and the position shown in the HUD count only the player's class. A list of the classes is shown under the minimap, and the minimap shows only the arrows of your class.

## TEAMS

Equal teams, points for places.

- `RACE TYPE` becomes a `TEAMS` spinner (2 to 8). `OPPONENTS` follows the number of teams `t`: the minimum is `2t-1`, in steps of `t`.
- Every team has the same number of cars and one skin. The player's team uses the skin chosen in the menu. The other teams use the next standard skins and are named after them (for example Solar, Killroy, YinYang).
- The driver name gets a three-letter team prefix, for example `NUK Dagger`.
- A car finishing in place `p` of `N` cars gets `N-p+1` points. The team with the most points wins.
- The `TEAM POINTS` list under the minimap shows the team table. Arrows on the minimap use team colours (your team is green). The results table is regrouped: the best team is on top, also on the podium.

## UI SCALE and UI FILTER

`UI SCALE` scales the HUD and the menus from 100% to 200%. `UI FILTER` selects `SHARP` (pixel-crisp) or `SMOOTH` (linear) scaling. Both help on HD displays, where the original HUD is small.

## Technical background

The file formats, engine structures and addresses are in [formats.md](formats.md). The game runs on the 4Space engine with Direct3D 7. The mod hooks the running game from `bamms.dll`, which the game loads as its physics library.

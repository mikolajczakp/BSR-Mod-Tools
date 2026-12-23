//! MIRROR: drive a track as its mirror image (left and right swapped), without touching any track file.
//!
//! The world, the collision and the AI stay as the game made them. Only what the player sees and does is mirrored:
//!
//! * **View.** The 3D scene is drawn through the Direct3D 7 device. While MIRROR is on, the perspective projection that
//!   the engine sets with `SetTransform(PROJECTION)` gets its first column negated (`x' = -x`), so the image is flipped
//!   left to right. HUD, menus and text are drawn with an orthographic projection or with transformed vertices and
//!   stay as they are. The engine's own visibility tests work in world space and the view frustum is symmetric, so
//!   nothing is culled wrongly.
//! * **Culling.** A mirrored image reverses the winding of every triangle. `D3DRENDERSTATE_CULLMODE` is therefore
//!   swapped (CW <-> CCW) on `SetRenderState` and swapped back on `GetRenderState`, so the engine and the other hooks of
//!   this mod keep seeing the values they set. The swap is on only between the scene projection and the next other
//!   projection (the engine sets the HUD projection after the scene each frame); the HUD is not mirrored and must keep
//!   the original culling, otherwise all its sprites and texts are culled away.
//! * **Steering.** The game writes the player's steering (normalised, ramps from -1 to 1 by about 0.04 per step with the
//!   arrow keys) into an input slot of the model data. At the start of every call the physics library copies that slot
//!   into `STEER` (and derives `ANG_WHEEL`, `ANG_SCOR` and the wheel angles from it), so changing `STEER` or `ANG_WHEEL`
//!   has no effect. The slot is found at run time: it is the one that held the new `STEER` value before the call
//!   (`find_source`). It is negated for the call of the model and put back afterwards (`steer_end`), so left on the
//!   keyboard is left on the screen.
//!
//! The device hooks are installed on the first race frame with MIRROR on, so a game that never uses it is untouched.
//! They switch on and off with the race itself (`mirror_now`), and `sync_mode` repairs the device state at every switch
//! (cull mode, last projection matrix).
//!
//! * **Minimap.** `Minimap::DrawMap` draws the map image and the checkpoint dots through the device, with vertex buffers
//!   (`DrawPrimitiveVB`). While it runs (the "window", `map_begin` .. `map_close`) every such draw gets the HUD
//!   projection with its x negated about the centre of the map image (`with_mirror_matrix`), with culling off. The
//!   centre is learned from the x range of the draws of the window (the vertex buffer is locked read-only for a
//!   moment, `vb_capture`) and from the texture of the map image (`texture_content_range`: the columns that are not
//!   transparent, because the track outline does not fill the image and the mirrored outline must land where the normal
//!   one is), so the first frame after a change of size, position or UI scale is still drawn normally.
//!   Draws with plain vertex arrays are mirrored by changing the vertices (`window_vertices`). The car arrows and the
//!   sector rings are drawn by this mod; they ask `map_flip_x` / `map_flipped` for the mirrored position.
//!
//! * **Cars.** A mirrored view shows the numbers and stickers of the cars mirrored. The body of every car is therefore
//!   mirrored once more in its own space: the world matrix of a car body (recognised by its translation, which lies on
//!   the position of a car of the race) gets its lateral row negated (`car_body_matrix`), and the culling of that draw is
//!   the original one (two mirrorings cancel). The car looks as in a normal race, only its place and heading are
//!   mirrored. The lateral axis of the body mesh is found from the extents of its vertex buffer (`body_vote`).
//!
//! Not done yet: the sound is not panned the other way, and texts on the track appear mirrored. See
//! `KNOWLEDGE\\MIRROR_STUDY.md`.

use super::*;
use std::sync::atomic::{AtomicU32, AtomicU64};

/// 0 = off, 1 = on. Saved as `mirror` in `bsr_mod.ini`; the DIRECTION spinner value is `reverse | mirror << 1`.
pub(crate) static IN_GAME_MIRROR: AtomicI32 = AtomicI32::new(0);

type SetTransformFn = unsafe extern "system" fn(usize, u32, *const f32) -> i32;
type SetRsFn = unsafe extern "system" fn(usize, u32, u32) -> i32;
type GetRsFn = unsafe extern "system" fn(usize, u32, *mut u32) -> i32;

/// `IDirect3DDevice7` vtable offsets.
const VT_SET_TRANSFORM: usize = 0x2C;
const VT_MULTIPLY_TRANSFORM: usize = 0x38;
const VT_SET_RS: usize = 0x50;
const VT_GET_RS: usize = 0x54;
const RS_CULLMODE: u32 = 22;
const TS_PROJECTION: u32 = 3;

static ORIG_SET_TRANSFORM: AtomicUsize = AtomicUsize::new(0);
static ORIG_MULTIPLY: AtomicUsize = AtomicUsize::new(0);
static ORIG_SET_RS: AtomicUsize = AtomicUsize::new(0);
static ORIG_GET_RS: AtomicUsize = AtomicUsize::new(0);
static INSTALLED: AtomicBool = AtomicBool::new(false);
/// True while the device shows the mirrored state (cull mode swapped, projection mirrored).
static APPLIED: AtomicBool = AtomicBool::new(false);
/// True while the device holds the swapped `CULLMODE` (the mirrored scene is being drawn).
static CULL_SWAPPED: AtomicBool = AtomicBool::new(false);

const ZERO: AtomicU32 = AtomicU32::new(0);
/// Last logged signature per transform state, and the log budget (the probe lines show what the engine really sets).
static PROBE_SIG: [AtomicU32; 32] = [ZERO; 32];
static PROBE_LEFT: AtomicI32 = AtomicI32::new(120);

/// Counters for the flight recorder report (`status_text`).
static N_SET_TRANSFORM: AtomicU32 = AtomicU32::new(0);
static N_SET_RS: AtomicU32 = AtomicU32::new(0);
static N_GET_RS: AtomicU32 = AtomicU32::new(0);
static N_SCENE_MIRRORED: AtomicU32 = AtomicU32::new(0);
static N_HUD_PROJ: AtomicU32 = AtomicU32::new(0);
static N_STEER_CALLS: AtomicU32 = AtomicU32::new(0);
static N_STEER_ON: AtomicU32 = AtomicU32::new(0);
static N_STEER_CHANGED: AtomicU32 = AtomicU32::new(0);
static N_STEER_KEPT: AtomicU32 = AtomicU32::new(0);
/// Bits of the last scene projection `m11` and of the last other projection `m11`.
static LAST_SCENE_M11: AtomicU32 = AtomicU32::new(0);
static LAST_OTHER_M11: AtomicU32 = AtomicU32::new(0);

/// `GetTickCount` of the last race frame seen by `frame` (the minimap sprite hook runs once per race frame only).
static FRAME_TICK: AtomicU32 = AtomicU32::new(0);
/// A race frame this recent counts as "a race is on screen". Short on purpose: after the race the menu background
/// (the rotating transmitter) must not be drawn mirrored. A frame takes 16 to 33 ms.
const FRAME_WINDOW_MS: u32 = 90;

// Quick Race fills CURRENT_RACE_PTR in the grid hook. Practice bypasses
// that hook. Bind the solo physics pulse to the race observed during HUD draw.
static SOLO_RACE: AtomicUsize = AtomicUsize::new(0);
static SOLO_TICK: AtomicU32 = AtomicU32::new(0);
static SOLO_BRIDGE: AtomicBool = AtomicBool::new(false);

pub(crate) fn clear_frame() {
    FRAME_TICK.store(0, Ordering::Relaxed);
    SOLO_RACE.store(0, Ordering::Relaxed);
    SOLO_TICK.store(0, Ordering::Relaxed);
    SOLO_BRIDGE.store(false, Ordering::Relaxed);
}

fn recent(now: u32, tick: u32) -> bool {
    tick != 0 && now.wrapping_sub(tick) < FRAME_WINDOW_MS
}

unsafe fn solo_id() -> usize {
    let race = safe_read_u32(0x004E_9804).unwrap_or(0) as usize;
    if race >= 0x10000 && race <= usize::MAX - 0x1804 && safe_read_u32(race + 0x930) == Some(1) {
        race
    } else {
        0
    }
}

// Model 2 continues to run even when Practice stops submitting HUD sprites.
// Validate at physics time, not on every Direct3D call.
fn pulse(now: u32, live: impl FnOnce() -> usize) {
    let bound = SOLO_RACE.load(Ordering::Relaxed);
    if bound == 0 { return; }
    let previous = SOLO_TICK.load(Ordering::Relaxed);
    if previous != 0 && now.wrapping_sub(previous) < 16 { return; }
    let hud = FRAME_TICK.load(Ordering::Relaxed);
    if hud == 0 || live() != bound {
        SOLO_TICK.store(0, Ordering::Relaxed);
        return;
    }
    SOLO_TICK.store(now, Ordering::Relaxed);
    if !recent(now, hud) && !SOLO_BRIDGE.swap(true, Ordering::Relaxed) {
        #[cfg(not(test))]
        log_debug(&format!("[MirrorPractice] physics active race={bound:#x} hud_age_ms={}", now.wrapping_sub(hud)));
    }
}

pub(crate) fn solo_live() -> bool {
    selected() && SOLO_RACE.load(Ordering::Relaxed) != 0
        && recent(unsafe { GetTickCount() }.max(1), SOLO_TICK.load(Ordering::Relaxed))
}

/// True when `0x004E_9804` points to the active race (keeps Mirror ON across Practice finish/lap transitions
/// where the minimap hides for >90 ms while the 3D car is still driving).
unsafe fn race_still_live() -> bool {
    let cur = CURRENT_RACE_PTR.load(Ordering::Relaxed);
    if cur < 0x10000 || safe_read_u32(0x004E_9804) != Some(cur as u32) {
        return false;
    }
    let Some(n) = safe_read_u32(cur + 0x930) else {
        return false;
    };
    if !(1..=32).contains(&n) {
        return false;
    }
    let Some(cp) = safe_read_u32(cur + 0x6FC).map(|v| v as usize) else {
        return false;
    };
    cp >= 0x10000 && safe_read_u32(cp + 12).is_some_and(|ncp| (2..=32).contains(&ncp))
}

/// MIRROR is on and either a race frame was drawn a moment ago or the live race is in a minimap-less transition.
fn mirror_now() -> bool {
    if IN_GAME_MIRROR.load(Ordering::Relaxed) == 0 {
        return false;
    }
    active_at(unsafe { GetTickCount() }.max(1))
}

fn active_at(now: u32) -> bool {
    let last = FRAME_TICK.load(Ordering::Relaxed);
    if last == 0 {
        return false;
    }
    if recent(now, last) {
        return true;
    }
    if SOLO_RACE.load(Ordering::Relaxed) != 0 {
        return recent(now, SOLO_TICK.load(Ordering::Relaxed));
    }
    unsafe { race_still_live() }
}

/// MIRROR is chosen in the menu (whether or not a race is on screen).
pub(crate) fn selected() -> bool {
    IN_GAME_MIRROR.load(Ordering::Relaxed) != 0
}

/// MIRROR is acting right now (chosen, and a race frame was drawn a moment ago).
pub(crate) fn is_active() -> bool {
    mirror_now()
}

/// State and counters of the view and steering hooks, for the flight recorder report.
pub(crate) fn status_text() -> String {
    let age = unsafe { GetTickCount() }.wrapping_sub(FRAME_TICK.load(Ordering::Relaxed));
    let m = |a: &AtomicU32| f32::from_bits(a.load(Ordering::Relaxed));
    let mut s = format!(
        "mirror selected={} active_now={} view_applied={} cull_swapped={} device_hooks_installed={} last_race_frame_age_ms={}\n\
         device hook calls: SetTransform={} SetRenderState={} GetRenderState={}\n\
         projections: scene mirrored={} other(HUD)={} last scene m11={:.3} last other m11={:.4}\n\
         steering: model-2 calls seen={} with mirror active={} calls that changed a value={} values the model rewrote (not restored)={}\n\
         steering indices (1-based, 0 = unknown): STEER={} ANG_WHEEL={} input slot (source)={} (search hits {})",
        selected(),
        mirror_now(),
        APPLIED.load(Ordering::Relaxed),
        CULL_SWAPPED.load(Ordering::Relaxed),
        INSTALLED.load(Ordering::Relaxed),
        age,
        N_SET_TRANSFORM.load(Ordering::Relaxed),
        N_SET_RS.load(Ordering::Relaxed),
        N_GET_RS.load(Ordering::Relaxed),
        N_SCENE_MIRRORED.load(Ordering::Relaxed),
        N_HUD_PROJ.load(Ordering::Relaxed),
        m(&LAST_SCENE_M11),
        m(&LAST_OTHER_M11),
        N_STEER_CALLS.load(Ordering::Relaxed),
        N_STEER_ON.load(Ordering::Relaxed),
        N_STEER_CHANGED.load(Ordering::Relaxed),
        N_STEER_KEPT.load(Ordering::Relaxed),
        WATCH_IDX[WATCH_STEER].load(Ordering::Relaxed),
        WATCH_IDX[WATCH_ANG_WHEEL].load(Ordering::Relaxed),
        SRC_IDX.load(Ordering::Relaxed),
        N_SRC_HITS.load(Ordering::Relaxed)
    );
    s.push('\n');
    s.push_str(&map_status());
    s.push('\n');
    s.push_str(&cars_status());
    s
}

fn swap_cull(v: u32) -> u32 {
    match v {
        2 => 3, // CW <-> CCW
        3 => 2,
        x => x,
    }
}

/// A perspective-form projection has `_34 != 0` and `_44 == 0`.
fn is_perspective(m: &[f32; 16]) -> bool {
    m[11].abs() > 1e-6 && m[15].abs() < 1e-6
}

/// The projection of the 3D scene. The engine draws its 2D HUD, texts and sprites through a matrix of the same form
/// (`m11 = 2 / screen width`, about 0.001, `m33 = 2`, `m43 = -2`), which must stay as it is; the scene has `m11` of 1 or more.
fn is_scene_projection(m: &[f32; 16]) -> bool {
    is_perspective(m) && m[0].abs() > 0.05
}

/// Negates the clip-space x of a row-vector matrix: the whole first column.
fn mirrored(m: &[f32; 16]) -> [f32; 16] {
    let mut o = *m;
    for r in 0..4 {
        o[r * 4] = -m[r * 4];
    }
    o
}

/// Logs a transform when its kind changes (state, perspective or not, scale of x and y).
fn probe(name: &str, state: u32, m: &[f32; 16]) {
    let s = (state as usize).min(31);
    let persp = is_perspective(m);
    let sig = ((persp as u32) << 31) ^ ((m[0] * 1000.0) as i32 as u32) ^ (((m[5] * 1000.0) as i32 as u32).rotate_left(13)) | 1;
    if PROBE_SIG[s].swap(sig, Ordering::Relaxed) == sig || PROBE_LEFT.fetch_sub(1, Ordering::Relaxed) <= 0 {
        return;
    }
    log_debug(&format!(
        "[Mirror] {} state={} persp={} applied={} m11={:.4} m22={:.4} m33={:.4} m34={:.4} m43={:.4} m44={:.4} m41={:.4}",
        name,
        state,
        persp,
        APPLIED.load(Ordering::Relaxed),
        m[0],
        m[5],
        m[10],
        m[11],
        m[14],
        m[15],
        m[12]
    ));
}

/// Makes the device hold the swapped (`want`) or the normal `CULLMODE`; the engine's own idea of the value does not change.
unsafe fn set_cull_swap(dev: usize, want: bool) {
    if CULL_SWAPPED.load(Ordering::Relaxed) == want {
        return;
    }
    let get_rs: GetRsFn = std::mem::transmute(ORIG_GET_RS.load(Ordering::Relaxed));
    let set_rs: SetRsFn = std::mem::transmute(ORIG_SET_RS.load(Ordering::Relaxed));
    let was = CULL_SWAPPED.swap(want, Ordering::Relaxed);
    let mut dev_cull = 0u32;
    if get_rs(dev, RS_CULLMODE, &mut dev_cull) >= 0 && dev_cull != 0 {
        let logical = if was { swap_cull(dev_cull) } else { dev_cull };
        set_rs(dev, RS_CULLMODE, if want { swap_cull(logical) } else { logical });
    }
}

/// Brings the device in line with `mirror_now()`. Called at the top of every hooked device method. Switching on happens
/// with the next scene projection (`hook_set_transform`); switching off restores the culling at once.
unsafe fn sync_mode(dev: usize) {
    let now = mirror_now();
    if now == APPLIED.load(Ordering::Relaxed) {
        return;
    }
    APPLIED.store(now, Ordering::Relaxed);
    if !now {
        SCENE_PHASE.store(false, Ordering::Relaxed);
        BODY_ACTIVE.store(false, Ordering::Relaxed);
        set_cull_swap(dev, false);
    }
    log_debug(&format!("[Mirror] view mirror {}", if now { "ON" } else { "OFF" }));
}

// --- cars -------------------------------------------------------------------------------------------------------------

const TS_WORLD: u32 = 1;
const MAX_CARS: usize = 40;
/// A world matrix whose translation is this close to a car counts as a part of that car.
const CAR_TOL: f32 = 0.6;
/// Per car: node position (`Car+0x1C` -> `+0x58..`) then physics position (`Car+0xE0..`), 3 floats each.
static CAR_POS: [AtomicU32; MAX_CARS * 6] = [ZERO; MAX_CARS * 6];
static CAR_N: AtomicUsize = AtomicUsize::new(0);
/// The scene projection was set (mirrored) and no other projection followed yet: scene objects are being drawn.
static SCENE_PHASE: AtomicBool = AtomicBool::new(false);
/// How a car position reads as the translation of a D3D world matrix: 0 node (x,y,z), 1 node (x,z,y), 2 physics (x,y,z),
/// 3 physics (x,z,y). The one that puts a car under the most world matrices wins.
static CAND_HITS: [AtomicU32; 4] = [ZERO; 4];
static CAND_BEST: AtomicI32 = AtomicI32::new(-1);
/// Lateral axis (0..2) of the car body mesh in its own space, -1 = not known yet, and the votes for each axis.
static LAT_AXIS: AtomicI32 = AtomicI32::new(-1);
static LAT_VOTES: [AtomicU32; 3] = [ZERO; 3];
/// The world matrix just set is a car body: the draws until the next world matrix are its meshes. The 3x3 part of the
/// matrix and the index of the vertical component of the world are kept for the vote.
static BODY_ACTIVE: AtomicBool = AtomicBool::new(false);
static BODY_ROWS: [AtomicU32; 9] = [ZERO; 9];
static BODY_UP: AtomicI32 = AtomicI32::new(2);
static N_WORLD_SETS: AtomicU32 = AtomicU32::new(0);
static N_WORLD_MULT: AtomicU32 = AtomicU32::new(0);
static N_BODY_MATCH: AtomicU32 = AtomicU32::new(0);
static N_BODY_FLIPPED: AtomicU32 = AtomicU32::new(0);
static N_BODY_VB: AtomicU32 = AtomicU32::new(0);
static N_BODY_OTHER: AtomicU32 = AtomicU32::new(0);
static N_VOTE_FAIL: AtomicU32 = AtomicU32::new(0);
static N_VOTE_LOGGED: AtomicU32 = AtomicU32::new(0);
static CARS_LOG_TICK: AtomicU32 = AtomicU32::new(0);
static CARS_LOGGED: AtomicU32 = AtomicU32::new(0);
/// Smallest distance between any world matrix of the scene and a car seen so far (f32 bits, starts at f32::MAX).
static DMIN_BITS: AtomicU32 = AtomicU32::new(0x7F7F_FFFF);

fn car_f(i: usize) -> f32 {
    f32::from_bits(CAR_POS[i].load(Ordering::Relaxed))
}

/// Distance from `t` to the nearest car, reading the car positions the way candidate `cand` says.
fn nearest_car(cand: usize, t: &[f32; 3]) -> f32 {
    let n = CAR_N.load(Ordering::Relaxed).min(MAX_CARS);
    let (src, map) = (cand / 2, cand % 2);
    let mut best = f32::MAX;
    for i in 0..n {
        let b = i * 6 + src * 3;
        let (x, y, z) = (car_f(b), car_f(b + 1), car_f(b + 2));
        let p = if map == 0 { [x, y, z] } else { [x, z, y] };
        let d = ((p[0] - t[0]).powi(2) + (p[1] - t[1]).powi(2) + (p[2] - t[2]).powi(2)).sqrt();
        if d < best {
            best = d;
        }
    }
    best
}

/// Once per race frame: reads the position of every car of the race (CheckpointMgr roster -> Player -> Car).
unsafe fn cars_frame() {
    let race = CURRENT_RACE_PTR.load(Ordering::Relaxed);
    if race < 0x10000 {
        CAR_N.store(0, Ordering::Relaxed);
        return;
    }
    let Some(cp_mgr) = safe_read_u32(race + 0x6FC).map(|v| v as usize) else { return };
    let mut n = 0usize;
    for (_, pl) in cp_roster(cp_mgr) {
        if pl < 0x10000 || n >= MAX_CARS {
            continue;
        }
        let Some(car) = safe_read_u32(pl + 0x34).map(|v| v as usize) else { continue };
        if car < 0x10000 {
            continue;
        }
        let node = safe_read_u32(car + 0x1C).map(|v| v as usize).unwrap_or(0);
        let mut v = [f32::NAN; 6];
        if node >= 0x10000 {
            for k in 0..3 {
                v[k] = safe_read_f32(node + 0x58 + 4 * k).unwrap_or(f32::NAN);
            }
        }
        for k in 0..3 {
            v[3 + k] = safe_read_f32(car + 0xE0 + 4 * k).unwrap_or(f32::NAN);
        }
        // A car without a usable position is parked far away; positions that are not finite are skipped.
        if !v.iter().all(|x| x.is_finite()) {
            continue;
        }
        for (k, x) in v.iter().enumerate() {
            CAR_POS[n * 6 + k].store(x.to_bits(), Ordering::Relaxed);
        }
        n += 1;
    }
    CAR_N.store(n, Ordering::Relaxed);
    let now = GetTickCount();
    if n > 0 && CARS_LOGGED.load(Ordering::Relaxed) < 4 && now.wrapping_sub(CARS_LOG_TICK.load(Ordering::Relaxed)) > 2500 {
        CARS_LOG_TICK.store(now, Ordering::Relaxed);
        CARS_LOGGED.fetch_add(1, Ordering::Relaxed);
        log_debug(&format!(
            "[Mirror] cars: {} tracked; car 0 node=({:.2},{:.2},{:.2}) physics=({:.2},{:.2},{:.2})",
            n,
            car_f(0),
            car_f(1),
            car_f(2),
            car_f(3),
            car_f(4),
            car_f(5)
        ));
    }
}

/// A world matrix that sits on a car: returns it with the lateral row negated (the body mesh mirrored in its own space).
/// Also learns which reading of the car positions fits the matrices. `None` = leave the matrix as it is.
unsafe fn car_body_matrix(raw: &[f32; 16]) -> Option<[f32; 16]> {
    if CAR_N.load(Ordering::Relaxed) == 0 {
        return None;
    }
    let t = [raw[12], raw[13], raw[14]];
    if !t.iter().all(|v| v.is_finite()) {
        return None;
    }
    // Static scenery (the track itself) is drawn with a matrix that has no translation: never a car, even when a car
    // stands near the origin of the world.
    if t.iter().all(|v| v.abs() < 0.02) {
        return None;
    }
    // A transform of a mesh: the three rows (the local axes) are not degenerate.
    for r in 0..3 {
        let l = (raw[r * 4].powi(2) + raw[r * 4 + 1].powi(2) + raw[r * 4 + 2].powi(2)).sqrt();
        if !(0.2..5.0).contains(&l) {
            return None;
        }
    }
    let best = CAND_BEST.load(Ordering::Relaxed);
    if best < 0 {
        for c in 0..4 {
            let d = nearest_car(c, &t);
            if d < f32::from_bits(DMIN_BITS.load(Ordering::Relaxed)) {
                DMIN_BITS.store(d.to_bits(), Ordering::Relaxed);
            }
            if d < CAR_TOL {
                CAND_HITS[c].fetch_add(1, Ordering::Relaxed);
            }
        }
        let hits: Vec<u32> = CAND_HITS.iter().map(|h| h.load(Ordering::Relaxed)).collect();
        let (bi, bh) = hits.iter().enumerate().max_by_key(|(_, h)| **h).map(|(i, h)| (i, *h)).unwrap_or((0, 0));
        let second = hits.iter().enumerate().filter(|(i, _)| *i != bi).map(|(_, h)| *h).max().unwrap_or(0);
        if bh >= 40 && bh >= second.saturating_mul(2) {
            CAND_BEST.store(bi as i32, Ordering::Relaxed);
            log_debug(&format!(
                "[Mirror] cars: world matrices sit on the cars when the position is read as {} (hits {:?})",
                ["node (x,y,z)", "node (x,z,y)", "physics (x,y,z)", "physics (x,z,y)"][bi],
                hits
            ));
        }
        return None;
    }
    let d = nearest_car(best as usize, &t);
    if d < f32::from_bits(DMIN_BITS.load(Ordering::Relaxed)) {
        DMIN_BITS.store(d.to_bits(), Ordering::Relaxed);
    }
    if d >= CAR_TOL {
        return None;
    }
    let n_match = N_BODY_MATCH.fetch_add(1, Ordering::Relaxed);
    BODY_UP.store(if best % 2 == 0 { 2 } else { 1 }, Ordering::Relaxed);
    for r in 0..3 {
        for c in 0..3 {
            BODY_ROWS[r * 3 + c].store(raw[r * 4 + c].to_bits(), Ordering::Relaxed);
        }
    }
    BODY_ACTIVE.store(true, Ordering::Relaxed);
    if n_match < 4 {
        let det = raw[0] * (raw[5] * raw[10] - raw[6] * raw[9]) - raw[1] * (raw[4] * raw[10] - raw[6] * raw[8]) + raw[2] * (raw[4] * raw[9] - raw[5] * raw[8]);
        log_debug(&format!(
            "[Mirror] cars: body matrix #{} at ({:.2},{:.2},{:.2}), {:.2} from a car, rows ({:.2},{:.2},{:.2}) ({:.2},{:.2},{:.2}) ({:.2},{:.2},{:.2}), det {:.3}",
            n_match, t[0], t[1], t[2], d, raw[0], raw[1], raw[2], raw[4], raw[5], raw[6], raw[8], raw[9], raw[10], det
        ));
    }
    let lat = LAT_AXIS.load(Ordering::Relaxed);
    if lat < 0 {
        return None;
    }
    let mut m = *raw;
    for c in 0..4 {
        m[lat as usize * 4 + c] = -m[lat as usize * 4 + c];
    }
    Some(m)
}

/// The vertex range of a vertex-buffer draw: lowest and highest position on each axis (the buffer is locked read-only).
unsafe fn vb_extents3(vb: usize, start: u32, count: u32) -> Option<([f32; 3], [f32; 3])> {
    if vb < 0x10000 || count == 0 || count > 65536 {
        return None;
    }
    let vt = safe_read_u32(vb)? as usize;
    if vt < 0x10000 || IsBadReadPtr((vt + 0x18) as *const c_void, 4) != 0 {
        return None;
    }
    let get_desc: VbDescFn = std::mem::transmute(*((vt + 0x18) as *const usize));
    let lock: VbLockFn = std::mem::transmute(*((vt + 0x0C) as *const usize));
    let unlock: VbUnlockFn = std::mem::transmute(*((vt + 0x10) as *const usize));
    let mut desc = [16u32, 0, 0, 0];
    if get_desc(vb, &mut desc) < 0 {
        return None;
    }
    let (fvf, nverts) = (desc[2], desc[3]);
    let stride = fvf_stride(fvf)?;
    if start as usize + count as usize > nverts as usize {
        return None;
    }
    let mut ptr: *mut c_void = std::ptr::null_mut();
    let mut size = 0u32;
    if lock(vb, 0x1 | 0x10, &mut ptr, &mut size) < 0 || ptr.is_null() {
        return None;
    }
    let first = ptr as usize + start as usize * stride;
    let (mut lo, mut hi) = ([f32::MAX; 3], [f32::MIN; 3]);
    if IsBadReadPtr(first as *const c_void, count as usize * stride) == 0 {
        for i in 0..count as usize {
            for a in 0..3 {
                let v = ((first + i * stride + a * 4) as *const f32).read_unaligned();
                if v.is_finite() {
                    lo[a] = lo[a].min(v);
                    hi[a] = hi[a].max(v);
                }
            }
        }
    }
    unlock(vb);
    if hi[0] > lo[0] && hi[1] > lo[1] && hi[2] > lo[2] {
        Some((lo, hi))
    } else {
        None
    }
}

/// A vertex-buffer draw of a car body: the lateral axis of the mesh is the shorter of the two horizontal ones (the local
/// axis that points up in the world is left out; the length of a car is more than its width).
unsafe fn body_vote(vb: usize, start: u32, count: u32) {
    if count < 150 || LAT_AXIS.load(Ordering::Relaxed) >= 0 {
        return;
    }
    let Some((lo, hi)) = vb_extents3(vb, start, count) else {
        N_VOTE_FAIL.fetch_add(1, Ordering::Relaxed);
        return;
    };
    let ext = [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]];
    let up_comp = BODY_UP.load(Ordering::Relaxed).clamp(0, 2) as usize;
    let (mut up, mut up_v) = (0usize, 0.0f32);
    for r in 0..3 {
        let v = f32::from_bits(BODY_ROWS[r * 3 + up_comp].load(Ordering::Relaxed)).abs();
        if v > up_v {
            up_v = v;
            up = r;
        }
    }
    let (a, b) = match up {
        0 => (1, 2),
        1 => (0, 2),
        _ => (0, 1),
    };
    let (lat, lon) = if ext[a] < ext[b] { (a, b) } else { (b, a) };
    let ratio = ext[lon] / ext[lat].max(1e-6);
    if N_VOTE_LOGGED.fetch_add(1, Ordering::Relaxed) < 10 {
        log_debug(&format!(
            "[Mirror] cars: body mesh {} vertices, extents ({:.2},{:.2},{:.2}), up axis {} (component {:.2}), length/width {:.2} => lateral axis {}",
            count, ext[0], ext[1], ext[2], up, up_v, ratio, lat
        ));
    }
    // The mesh must be as large as a car and have a clear length and width; a track-sized buffer is not a car.
    let longest = ext[0].max(ext[1]).max(ext[2]);
    if ratio < 1.15 || up_v < 0.7 || longest > 15.0 || count > 30_000 {
        return;
    }
    LAT_VOTES[lat].fetch_add(1, Ordering::Relaxed);
    let votes: Vec<u32> = LAT_VOTES.iter().map(|v| v.load(Ordering::Relaxed)).collect();
    let total: u32 = votes.iter().sum();
    let (ia, va) = votes.iter().enumerate().max_by_key(|(_, v)| **v).map(|(i, v)| (i, *v)).unwrap_or((0, 0));
    if total >= 6 && va * 3 >= total * 2 {
        LAT_AXIS.store(ia as i32, Ordering::Relaxed);
        log_debug(&format!("[Mirror] cars: lateral axis of the body mesh = local {} (votes {:?}); car bodies are mirrored from now on", ia, votes));
    }
}

fn cars_status() -> String {
    format!(
        "cars: tracked={} | readings node_xyz={} node_xzy={} physics_xyz={} physics_xzy={} chosen={} | world sets={} (multiply {}) on a car={} mirrored={} | lateral axis={} votes=[{},{},{}] vote reads failed={} | body draws vb={} other={} | nearest car to any world matrix={:.2}",
        CAR_N.load(Ordering::Relaxed),
        CAND_HITS[0].load(Ordering::Relaxed),
        CAND_HITS[1].load(Ordering::Relaxed),
        CAND_HITS[2].load(Ordering::Relaxed),
        CAND_HITS[3].load(Ordering::Relaxed),
        CAND_BEST.load(Ordering::Relaxed),
        N_WORLD_SETS.load(Ordering::Relaxed),
        N_WORLD_MULT.load(Ordering::Relaxed),
        N_BODY_MATCH.load(Ordering::Relaxed),
        N_BODY_FLIPPED.load(Ordering::Relaxed),
        LAT_AXIS.load(Ordering::Relaxed),
        LAT_VOTES[0].load(Ordering::Relaxed),
        LAT_VOTES[1].load(Ordering::Relaxed),
        LAT_VOTES[2].load(Ordering::Relaxed),
        N_VOTE_FAIL.load(Ordering::Relaxed),
        N_BODY_VB.load(Ordering::Relaxed),
        N_BODY_OTHER.load(Ordering::Relaxed),
        f32::from_bits(DMIN_BITS.load(Ordering::Relaxed))
    )
}

unsafe extern "system" fn hook_set_transform(this: usize, state: u32, m: *const f32) -> i32 {
    let orig: SetTransformFn = std::mem::transmute(ORIG_SET_TRANSFORM.load(Ordering::Relaxed));
    N_SET_TRANSFORM.fetch_add(1, Ordering::Relaxed);
    sync_mode(this);
    if m.is_null() || IsBadReadPtr(m as *const c_void, 64) != 0 {
        return orig(this, state, m);
    }
    let raw: [f32; 16] = *(m as *const [f32; 16]);
    probe("SetTransform", state, &raw);
    if state == TS_PROJECTION {
        if is_scene_projection(&raw) {
            LAST_SCENE_M11.store(raw[0].to_bits(), Ordering::Relaxed);
        } else {
            LAST_OTHER_M11.store(raw[0].to_bits(), Ordering::Relaxed);
            N_HUD_PROJ.fetch_add(1, Ordering::Relaxed);
        }
        if is_scene_projection(&raw) && APPLIED.load(Ordering::Relaxed) {
            N_SCENE_MIRRORED.fetch_add(1, Ordering::Relaxed);
            set_cull_swap(this, true);
            SCENE_PHASE.store(true, Ordering::Relaxed);
            let mm = mirrored(&raw);
            return orig(this, state, mm.as_ptr());
        }
        // The HUD projection (or any other) follows the scene: normal culling again.
        SCENE_PHASE.store(false, Ordering::Relaxed);
        BODY_ACTIVE.store(false, Ordering::Relaxed);
        set_cull_swap(this, false);
    }
    if state == TS_WORLD && SCENE_PHASE.load(Ordering::Relaxed) && APPLIED.load(Ordering::Relaxed) {
        N_WORLD_SETS.fetch_add(1, Ordering::Relaxed);
        BODY_ACTIVE.store(false, Ordering::Relaxed);
        if let Some(mm) = car_body_matrix(&raw) {
            // The body is mirrored in its own space on top of the mirrored view: the winding is the original one again.
            N_BODY_FLIPPED.fetch_add(1, Ordering::Relaxed);
            set_cull_swap(this, false);
            return orig(this, state, mm.as_ptr());
        }
        set_cull_swap(this, true);
    }
    orig(this, state, m)
}

/// Only observed (the log shows whether the engine builds its projection with it).
unsafe extern "system" fn hook_multiply_transform(this: usize, state: u32, m: *const f32) -> i32 {
    let orig: SetTransformFn = std::mem::transmute(ORIG_MULTIPLY.load(Ordering::Relaxed));
    sync_mode(this);
    if !m.is_null() && IsBadReadPtr(m as *const c_void, 64) == 0 {
        let raw: [f32; 16] = *(m as *const [f32; 16]);
        probe("MultiplyTransform", state, &raw);
        if state == TS_WORLD && SCENE_PHASE.load(Ordering::Relaxed) {
            N_WORLD_MULT.fetch_add(1, Ordering::Relaxed);
        }
    }
    orig(this, state, m)
}

unsafe extern "system" fn hook_set_render_state(this: usize, state: u32, value: u32) -> i32 {
    let orig: SetRsFn = std::mem::transmute(ORIG_SET_RS.load(Ordering::Relaxed));
    N_SET_RS.fetch_add(1, Ordering::Relaxed);
    sync_mode(this);
    let v = if state == RS_CULLMODE && CULL_SWAPPED.load(Ordering::Relaxed) { swap_cull(value) } else { value };
    orig(this, state, v)
}

unsafe extern "system" fn hook_get_render_state(this: usize, state: u32, out: *mut u32) -> i32 {
    let orig: GetRsFn = std::mem::transmute(ORIG_GET_RS.load(Ordering::Relaxed));
    N_GET_RS.fetch_add(1, Ordering::Relaxed);
    sync_mode(this);
    let r = orig(this, state, out);
    if state == RS_CULLMODE && r >= 0 && !out.is_null() && CULL_SWAPPED.load(Ordering::Relaxed) {
        *out = swap_cull(*out);
    }
    r
}

/// Once per race frame (minimap sprite hook): installs the device hooks the first time MIRROR is on.
pub(crate) unsafe fn frame(renderer: usize) {
    if IN_GAME_MIRROR.load(Ordering::Relaxed) == 0 {
        return;
    }
    let id = solo_id();
    if SOLO_RACE.swap(id, Ordering::Relaxed) != id {
        SOLO_TICK.store(0, Ordering::Relaxed);
        SOLO_BRIDGE.store(false, Ordering::Relaxed);
        if id != 0 {
            log_debug(&format!("[MirrorPractice] bound race={id:#x} grid={:#x}", CURRENT_RACE_PTR.load(Ordering::Relaxed)));
        }
    }
    FRAME_TICK.store(GetTickCount().max(1), Ordering::Relaxed);
    cars_frame();
    if INSTALLED.load(Ordering::Relaxed) || renderer < 0x10000 {
        return;
    }
    let Some(dev) = safe_read_u32(renderer + 0xF0).map(|v| v as usize) else { return };
    let Some(vt) = safe_read_u32(dev).map(|v| v as usize) else { return };
    if dev < 0x10000 || vt < 0x10000 {
        return;
    }
    INSTALLED.store(true, Ordering::Relaxed);
    let slots: [(usize, usize, &AtomicUsize); 8] = [
        (VT_SET_TRANSFORM, hook_set_transform as *const () as usize, &ORIG_SET_TRANSFORM),
        (VT_MULTIPLY_TRANSFORM, hook_multiply_transform as *const () as usize, &ORIG_MULTIPLY),
        (VT_SET_RS, hook_set_render_state as *const () as usize, &ORIG_SET_RS),
        (VT_GET_RS, hook_get_render_state as *const () as usize, &ORIG_GET_RS),
        (VT_DRAW_PRIM, hook_draw_prim as *const () as usize, &ORIG_DRAW_PRIM),
        (VT_DRAW_IDX, hook_draw_idx as *const () as usize, &ORIG_DRAW_IDX),
        (VT_DRAW_PRIM_VB, hook_draw_prim_vb as *const () as usize, &ORIG_DRAW_PRIM_VB),
        (VT_DRAW_IDX_VB, hook_draw_idx_vb as *const () as usize, &ORIG_DRAW_IDX_VB),
    ];
    // The originals are stored before any slot is patched, because a patched slot can be called at once.
    for (off, _, store) in &slots {
        store.store(*((vt + off) as *const usize), Ordering::Relaxed);
    }
    if slots.iter().any(|(_, _, s)| s.load(Ordering::Relaxed) < 0x10000) {
        log_debug("[Mirror] device vtable looks wrong, hooks not installed");
        return;
    }
    for (off, hook, _) in &slots {
        patch_ptr(vt + off, *hook);
    }
    log_debug(&format!("[Mirror] Direct3D device hooks installed (device=0x{:08X}, vtable=0x{:08X})", dev, vt));
}

// --- steering ---------------------------------------------------------------------------------------------------------

/// Variables looked up once for the player's model: `STEER` and `ANG_WHEEL` are negated, the others are only logged (the
/// log shows which of them follow the keys).
const WATCH_NAMES: [&[u8]; 5] = [b"THROTTLE\0", b"BRAKE\0", b"STEER\0", b"CSTEER\0", b"ANG_WHEEL\0"];
const WATCH_STEER: usize = 2;
const WATCH_ANG_WHEEL: usize = 4;
const NO_WATCH: AtomicI32 = AtomicI32::new(0);
const ZERO64: AtomicU64 = AtomicU64::new(0);
/// 1-based index of each watched variable in the model data (0 = unknown).
static WATCH_IDX: [AtomicI32; 5] = [NO_WATCH; 5];
static WATCH_LAST: [AtomicU64; 5] = [ZERO64; 5];
static WATCH_ASKED: AtomicBool = AtomicBool::new(false);
static WATCH_LEFT: AtomicI32 = AtomicI32::new(40);
static SWAP_LOGGED: AtomicU32 = AtomicU32::new(0);

/// 1-based index, in the model data, of the steering input the game writes (0 = not found yet). At the start of every
/// call the physics library copies this slot into `STEER`, so negating `STEER` alone is overwritten before the model
/// reads it. The flight recorder showed it: after a call `STEER` always equals this slot, never the negated value put in.
static SRC_IDX: AtomicI32 = AtomicI32::new(0);
/// Slots that held exactly the value `STEER` received from the library, intersected over several calls.
static SRC_CANDS: Mutex<Option<Vec<usize>>> = Mutex::new(None);
/// The model data before a call, kept while the source is searched.
static SCAN_PRE: Mutex<Vec<f64>> = Mutex::new(Vec::new());
const SCAN_N: usize = 4096;
const SCAN_CHUNK: usize = 512;
static N_SRC_HITS: AtomicU32 = AtomicU32::new(0);
static N_SRC_LOGGED: AtomicU32 = AtomicU32::new(0);

/// What `steer_begin` changed, to be undone by `steer_end`.
#[derive(Clone, Copy, Default)]
pub(crate) struct SteerSaved {
    /// The steering input slot of the game: address and original value.
    src: Option<(usize, f64)>,
    /// `STEER` and `ANG_WHEEL`, negated only while the input slot is not known yet.
    fallback: [Option<(usize, f64)>; 2],
    /// Source search in this call: model data address and the `STEER` value before the call.
    search: Option<(usize, f64)>,
}

impl SteerSaved {
    /// True when a value of the model data was negated for this call.
    pub(crate) fn changed(&self) -> bool {
        self.src.is_some() || self.fallback.iter().any(|s| s.is_some())
    }
}

unsafe fn slot_addr(data: usize, idx1: i32) -> Option<usize> {
    if idx1 <= 0 || idx1 > 20_000 {
        return None;
    }
    let addr = data + (idx1 as usize - 1) * 8;
    if IsBadReadPtr(addr as *const c_void, 8) != 0 {
        None
    } else {
        Some(addr)
    }
}

/// Negates one double of the model data; returns its address and original value.
unsafe fn negate_slot(data: usize, idx1: i32) -> Option<(usize, f64)> {
    let addr = slot_addr(data, idx1)?;
    let v = *(addr as *const f64);
    if !v.is_finite() || v.abs() > 1000.0 {
        return None;
    }
    *(addr as *mut f64) = -v;
    Some((addr, v))
}

/// Copies the first `SCAN_N` doubles of the model data (the readable pieces) for the source search.
unsafe fn snapshot_scan(data: usize) -> bool {
    let Ok(mut pre) = SCAN_PRE.try_lock() else { return false };
    if pre.len() != SCAN_N {
        pre.resize(SCAN_N, f64::NAN);
    }
    let mut ok = 0usize;
    for (ci, chunk) in pre.chunks_mut(SCAN_CHUNK).enumerate() {
        let a = data + ci * SCAN_CHUNK * 8;
        if IsBadReadPtr(a as *const c_void, chunk.len() * 8) != 0 {
            chunk.fill(f64::NAN);
        } else {
            std::ptr::copy_nonoverlapping(a as *const f64, chunk.as_mut_ptr(), chunk.len());
            ok += chunk.len();
        }
    }
    ok > 0
}

/// Negates the player's steering for one call of the physics model.
pub(crate) unsafe fn steer_begin(model_id: usize, data: usize) -> SteerSaved {
    let mut saved = SteerSaved::default();
    if model_id != 2 {
        return saved;
    }
    N_STEER_CALLS.fetch_add(1, Ordering::Relaxed);
    if data >= 0x10000 && selected() && SOLO_RACE.load(Ordering::Relaxed) != 0 {
        pulse(GetTickCount().max(1), || solo_id());
    }
    if !mirror_now() || data < 0x10000 {
        return saved;
    }
    N_STEER_ON.fetch_add(1, Ordering::Relaxed);
    watch_vars(model_id, data);

    let src = SRC_IDX.load(Ordering::Relaxed);
    if src > 0 {
        saved.src = negate_slot(data, src);
        if let Some((_, v)) = saved.src {
            N_STEER_CHANGED.fetch_add(1, Ordering::Relaxed);
            if v.abs() > 0.001 && SWAP_LOGGED.fetch_add(1, Ordering::Relaxed) < 24 {
                log_debug(&format!("[Mirror] steering input (index {}) {:.3} -> {:.3}", src, v, -v));
            }
        }
        return saved;
    }

    // The input slot is not known yet: look for it while the arrow keys ramp the steering (the model copies the slot into
    // STEER, so the slot is the one that held the new STEER value before the call).
    let steer_idx = WATCH_IDX[WATCH_STEER].load(Ordering::Relaxed);
    if let Some(addr) = slot_addr(data, steer_idx) {
        let v = *(addr as *const f64);
        if v.is_finite() && v.abs() > 0.005 && v.abs() < 0.97 && snapshot_scan(data) {
            saved.search = Some((data, v));
        }
    }
    saved.fallback[0] = negate_slot(data, steer_idx);
    saved.fallback[1] = negate_slot(data, WATCH_IDX[WATCH_ANG_WHEEL].load(Ordering::Relaxed));
    if saved.changed() {
        N_STEER_CHANGED.fetch_add(1, Ordering::Relaxed);
    }
    saved
}

/// After a call that started a search: the library has put the value of the input slot into `STEER`. Every slot that held
/// exactly that value before the call is a candidate; the intersection over several calls is the input slot.
unsafe fn find_source(data: usize, orig: f64) {
    let steer_idx = WATCH_IDX[WATCH_STEER].load(Ordering::Relaxed);
    let Some(addr) = slot_addr(data, steer_idx) else { return };
    let u = *(addr as *const f64);
    // Not rewritten by the model (still the negated value), unchanged, or outside the ramp: nothing to learn.
    if !u.is_finite() || u.abs() < 0.005 || u.abs() > 0.97 || (u - orig).abs() < 1e-12 || (u + orig).abs() < 1e-12 {
        return;
    }
    let Ok(pre) = SCAN_PRE.try_lock() else { return };
    let found: Vec<usize> = (0..pre.len()).filter(|&i| i + 1 != steer_idx as usize && pre[i].to_bits() == u.to_bits()).map(|i| i + 1).collect();
    let Ok(mut cands) = SRC_CANDS.lock() else { return };
    let merged: Vec<usize> = match cands.as_ref() {
        None => found.clone(),
        Some(v) => v.iter().copied().filter(|i| found.contains(i)).collect(),
    };
    let hits = N_SRC_HITS.fetch_add(1, Ordering::Relaxed) + 1;
    if N_SRC_LOGGED.fetch_add(1, Ordering::Relaxed) < 30 {
        log_debug(&format!(
            "[Mirror] steering source search #{}: STEER {:.4} -> {:.4}, {} slots held that value, candidates left {:?}",
            hits,
            orig,
            u,
            found.len(),
            &merged[..merged.len().min(8)]
        ));
    }
    if merged.is_empty() {
        *cands = None;
        N_SRC_HITS.store(0, Ordering::Relaxed);
        return;
    }
    if merged.len() == 1 && hits >= 3 {
        SRC_IDX.store(merged[0] as i32, Ordering::Relaxed);
        log_debug(&format!("[Mirror] steering input slot found: index {} (1-based); it is negated from now on", merged[0]));
    }
    *cands = Some(merged);
}

/// After the call of the physics model: puts the negated values back, but only where the model left them as they were (an
/// input). A value the model wrote itself is a result and stays.
pub(crate) unsafe fn steer_end(saved: SteerSaved) {
    if let Some((data, orig)) = saved.search {
        find_source(data, orig);
    }
    for (addr, original) in saved.src.into_iter().chain(saved.fallback.into_iter().flatten()) {
        if IsBadReadPtr(addr as *const c_void, 8) != 0 {
            continue;
        }
        let now = *(addr as *const f64);
        if (now + original).abs() < 1e-12 {
            *(addr as *mut f64) = original;
        } else {
            N_STEER_KEPT.fetch_add(1, Ordering::Relaxed);
        }
    }
}

/// Asks the physics library for the index of each watched variable once, then logs their values (when one of them moved)
/// so the log shows what really follows the keys. Only for the player's model.
unsafe fn watch_vars(model_id: usize, data: usize) {
    if !WATCH_ASKED.swap(true, Ordering::Relaxed) {
        for (i, name) in WATCH_NAMES.iter().enumerate() {
            let r = (orig().get_var_index)(model_id, name.as_ptr() as usize);
            WATCH_IDX[i].store(r, Ordering::Relaxed);
        }
        log_debug(&format!(
            "[Mirror] watch indices THROTTLE={} BRAKE={} STEER={} CSTEER={} ANG_WHEEL={} (model data at 0x{:08X})",
            WATCH_IDX[0].load(Ordering::Relaxed),
            WATCH_IDX[1].load(Ordering::Relaxed),
            WATCH_IDX[2].load(Ordering::Relaxed),
            WATCH_IDX[3].load(Ordering::Relaxed),
            WATCH_IDX[4].load(Ordering::Relaxed),
            data
        ));
    }
    if WATCH_LEFT.load(Ordering::Relaxed) <= 0 {
        return;
    }
    let mut vals = [f64::NAN; 5];
    let mut moved = false;
    for i in 0..5 {
        let idx = WATCH_IDX[i].load(Ordering::Relaxed);
        if idx <= 0 || idx > 20_000 {
            continue;
        }
        let addr = data + (idx as usize - 1) * 8;
        if IsBadReadPtr(addr as *const c_void, 8) != 0 {
            continue;
        }
        vals[i] = *(addr as *const f64);
        let last = f64::from_bits(WATCH_LAST[i].load(Ordering::Relaxed));
        if !vals[i].is_finite() || (vals[i] - last).abs() > 0.02 {
            moved = true;
        }
    }
    if !moved {
        return;
    }
    for i in 0..5 {
        WATCH_LAST[i].store(vals[i].to_bits(), Ordering::Relaxed);
    }
    if WATCH_LEFT.fetch_sub(1, Ordering::Relaxed) > 0 {
        log_debug(&format!(
            "[Mirror] vars THROTTLE={:.3} BRAKE={:.3} STEER={:.3} CSTEER={:.3} ANG_WHEEL={:.3}",
            vals[0], vals[1], vals[2], vals[3], vals[4]
        ));
    }
}

// --- minimap ----------------------------------------------------------------------------------------------------------

const VT_DRAW_PRIM: usize = 0x64;
const VT_DRAW_IDX: usize = 0x68;
const VT_DRAW_PRIM_VB: usize = 0x7C;
const VT_DRAW_IDX_VB: usize = 0x80;

type DrawPrimFn = unsafe extern "system" fn(usize, u32, u32, *const c_void, u32, u32) -> i32;
type DrawIdxFn = unsafe extern "system" fn(usize, u32, u32, *const c_void, u32, *const u16, u32, u32) -> i32;
type DrawPrimVbFn = unsafe extern "system" fn(usize, u32, usize, u32, u32, u32) -> i32;
type DrawIdxVbFn = unsafe extern "system" fn(usize, u32, usize, u32, u32, *const u16, u32, u32) -> i32;

static ORIG_DRAW_PRIM: AtomicUsize = AtomicUsize::new(0);
static ORIG_DRAW_IDX: AtomicUsize = AtomicUsize::new(0);
static ORIG_DRAW_PRIM_VB: AtomicUsize = AtomicUsize::new(0);
static ORIG_DRAW_IDX_VB: AtomicUsize = AtomicUsize::new(0);

/// True from the start of `Minimap::DrawMap` to the first sprite hook call (the mod's own arrows and panels).
static WIN_OPEN: AtomicBool = AtomicBool::new(false);
static WIN_KEY: AtomicU64 = AtomicU64::new(0);
static WIN_ORIGIN_X: AtomicI32 = AtomicI32::new(0);
/// Widest draw of the current window (the map image): span, lowest x, highest x, and whether the vertices are transformed.
static CAP_SPAN: AtomicU32 = AtomicU32::new(0);
static CAP_MIN: AtomicU32 = AtomicU32::new(0);
static CAP_MAX: AtomicU32 = AtomicU32::new(0);
static CAP_TL: AtomicBool = AtomicBool::new(false);
/// Centre of the map image in vertex space and in the virtual units of the HUD (the units of the minimap origin).
static MAP_XC: AtomicU32 = AtomicU32::new(0);
static MAP_XCV: AtomicU32 = AtomicU32::new(0);
static MAP_XC_OK: AtomicBool = AtomicBool::new(false);
/// The last window drew at least one mirrored call, so the arrows and rings must be mirrored too.
static FLIP_EFFECTIVE: AtomicBool = AtomicBool::new(false);
static N_FRAME_FLIPPED: AtomicU32 = AtomicU32::new(0);
static N_WIN_PRIM: AtomicU32 = AtomicU32::new(0);
static N_WIN_IDX: AtomicU32 = AtomicU32::new(0);
static N_WIN_VB: AtomicU32 = AtomicU32::new(0);
static N_WIN_FLIPPED: AtomicU32 = AtomicU32::new(0);
static N_WIN_SKIPPED: AtomicU32 = AtomicU32::new(0);
static MAP_LOGGED: AtomicU32 = AtomicU32::new(0);

/// Size in bytes of one vertex of a fixed-function vertex format (positions as floats, 2D texture coordinates only).
fn fvf_stride(fvf: u32) -> Option<usize> {
    if fvf >> 16 != 0 {
        return None;
    }
    let mut s = match fvf & 0xE {
        0x2 => 12,
        0x4 => 16,
        _ => return None,
    };
    if fvf & 0x10 != 0 {
        s += 12;
    }
    if fvf & 0x20 != 0 {
        s += 4;
    }
    if fvf & 0x40 != 0 {
        s += 4;
    }
    if fvf & 0x80 != 0 {
        s += 4;
    }
    s += ((fvf >> 8) & 0xF) as usize * 8;
    Some(s)
}

/// Adds the x range of one draw of the window to the range of the whole map (the map image can be several quads).
fn cap_extend(lo: f32, hi: f32, tl: bool) {
    if !(hi > lo) || hi - lo > 4000.0 {
        return;
    }
    let l = f32::from_bits(CAP_MIN.load(Ordering::Relaxed)).min(lo);
    let h = f32::from_bits(CAP_MAX.load(Ordering::Relaxed)).max(hi);
    CAP_MIN.store(l.to_bits(), Ordering::Relaxed);
    CAP_MAX.store(h.to_bits(), Ordering::Relaxed);
    CAP_SPAN.store((h - l).to_bits(), Ordering::Relaxed);
    CAP_TL.store(tl, Ordering::Relaxed);
}

/// One draw call inside the window: remembers the x range (`cap_extend`) and, when the centre of the map is known, returns the
/// vertices mirrored about it (x' = 2 * centre - x).
unsafe fn window_vertices(fvf: u32, verts: *const c_void, vcount: u32) -> Option<Vec<u8>> {
    let Some(stride) = fvf_stride(fvf) else {
        N_WIN_SKIPPED.fetch_add(1, Ordering::Relaxed);
        return None;
    };
    let n = vcount as usize;
    if verts.is_null() || n == 0 || n > 8192 || IsBadReadPtr(verts, n * stride) != 0 {
        N_WIN_SKIPPED.fetch_add(1, Ordering::Relaxed);
        return None;
    }
    let p = verts as *const u8;
    let (mut lo, mut hi) = (f32::MAX, f32::MIN);
    for i in 0..n {
        let x = (p.add(i * stride) as *const f32).read_unaligned();
        if x.is_finite() {
            lo = lo.min(x);
            hi = hi.max(x);
        }
    }
    if hi > lo {
        cap_extend(lo, hi, fvf & 0x4 != 0);
    }
    if !MAP_XC_OK.load(Ordering::Relaxed) {
        return None;
    }
    let xc = f32::from_bits(MAP_XC.load(Ordering::Relaxed));
    let mut copy = std::slice::from_raw_parts(p, n * stride).to_vec();
    for i in 0..n {
        let q = copy.as_mut_ptr().add(i * stride) as *mut f32;
        q.write_unaligned(2.0 * xc - q.read_unaligned());
    }
    N_FRAME_FLIPPED.fetch_add(1, Ordering::Relaxed);
    Some(copy)
}

/// Runs `f` with culling off (a mirrored quad has the other winding), then puts the culling back.
unsafe fn with_cull_none<R>(dev: usize, f: impl FnOnce() -> R) -> R {
    let get_rs: GetRsFn = std::mem::transmute(ORIG_GET_RS.load(Ordering::Relaxed));
    let set_rs: SetRsFn = std::mem::transmute(ORIG_SET_RS.load(Ordering::Relaxed));
    let mut cur = 0u32;
    let known = get_rs(dev, RS_CULLMODE, &mut cur) >= 0 && cur != 1;
    if known {
        set_rs(dev, RS_CULLMODE, 1);
    }
    let r = f();
    if known {
        set_rs(dev, RS_CULLMODE, cur);
    }
    r
}

unsafe extern "system" fn hook_draw_prim(this: usize, ptype: u32, fvf: u32, verts: *const c_void, vcount: u32, flags: u32) -> i32 {
    let orig: DrawPrimFn = std::mem::transmute(ORIG_DRAW_PRIM.load(Ordering::Relaxed));
    if BODY_ACTIVE.load(Ordering::Relaxed) {
        N_BODY_OTHER.fetch_add(1, Ordering::Relaxed);
    }
    if WIN_OPEN.load(Ordering::Relaxed) {
        N_WIN_PRIM.fetch_add(1, Ordering::Relaxed);
        if let Some(copy) = window_vertices(fvf, verts, vcount) {
            N_WIN_FLIPPED.fetch_add(1, Ordering::Relaxed);
            return with_cull_none(this, || orig(this, ptype, fvf, copy.as_ptr() as *const c_void, vcount, flags));
        }
    }
    orig(this, ptype, fvf, verts, vcount, flags)
}

unsafe extern "system" fn hook_draw_idx(this: usize, ptype: u32, fvf: u32, verts: *const c_void, vcount: u32, idx: *const u16, icount: u32, flags: u32) -> i32 {
    let orig: DrawIdxFn = std::mem::transmute(ORIG_DRAW_IDX.load(Ordering::Relaxed));
    if BODY_ACTIVE.load(Ordering::Relaxed) {
        N_BODY_OTHER.fetch_add(1, Ordering::Relaxed);
    }
    if WIN_OPEN.load(Ordering::Relaxed) {
        N_WIN_IDX.fetch_add(1, Ordering::Relaxed);
        if let Some(copy) = window_vertices(fvf, verts, vcount) {
            N_WIN_FLIPPED.fetch_add(1, Ordering::Relaxed);
            return with_cull_none(this, || orig(this, ptype, fvf, copy.as_ptr() as *const c_void, vcount, idx, icount, flags));
        }
    }
    orig(this, ptype, fvf, verts, vcount, idx, icount, flags)
}

type VbLockFn = unsafe extern "system" fn(usize, u32, *mut *mut c_void, *mut u32) -> i32;
type VbUnlockFn = unsafe extern "system" fn(usize) -> i32;
type VbDescFn = unsafe extern "system" fn(usize, *mut [u32; 4]) -> i32;

type GetTransformFn = unsafe extern "system" fn(usize, u32, *mut f32) -> i32;
const VT_GET_TRANSFORM: usize = 0x30;

static SCREEN_W: AtomicI32 = AtomicI32::new(0);
/// The map image is drawn with transformed vertices (the matrix would not apply).
static MAP_TL: AtomicBool = AtomicBool::new(false);
static CAP_FVF: AtomicU32 = AtomicU32::new(0);
static N_VB_CAP_OK: AtomicU32 = AtomicU32::new(0);
static N_VB_CAP_FAIL: AtomicU32 = AtomicU32::new(0);
static N_VB_TRIES: AtomicU32 = AtomicU32::new(0);
static N_MATRIX_SKIPPED: AtomicU32 = AtomicU32::new(0);
static N_DRAW_LOGGED: AtomicU32 = AtomicU32::new(0);
/// The columns of the map texture that are not transparent, as fractions of its width (0 = left edge, 1 = right edge).
static CONTENT_F0: AtomicU32 = AtomicU32::new(0);
static CONTENT_F1: AtomicU32 = AtomicU32::new(0);
static CONTENT_OK: AtomicBool = AtomicBool::new(false);
static TEX_TRIED: AtomicBool = AtomicBool::new(false);

type GetTextureFn = unsafe extern "system" fn(usize, u32, *mut usize) -> i32;
type SurfDescFn = unsafe extern "system" fn(usize, *mut u32) -> i32;
type SurfLockFn = unsafe extern "system" fn(usize, *const c_void, *mut u32, u32, usize) -> i32;
type SurfUnlockFn = unsafe extern "system" fn(usize, *const c_void) -> i32;
type ReleaseFn = unsafe extern "system" fn(usize) -> u32;

/// Reads the texture of stage 0 (the map image while the first draw of the window runs) and returns the first and the
/// last column that are not transparent, as fractions of the texture width. `IDirectDrawSurface7`: GetSurfaceDesc
/// 0x58, Lock 0x64, Unlock 0x80; `DDSURFACEDESC2` is 124 bytes (height at 8, width at 0xC, pitch at 0x10, surface at
/// 0x24, pixel format at 0x48: bit count +0xC, alpha mask +0x1C).
unsafe fn texture_content_range(dev: usize) -> Option<(f32, f32)> {
    let vt = safe_read_u32(dev)? as usize;
    if vt < 0x10000 || IsBadReadPtr((vt + 0x88) as *const c_void, 4) != 0 {
        return None;
    }
    let get_tex: GetTextureFn = std::mem::transmute(*((vt + 0x88) as *const usize));
    let mut surf = 0usize;
    if get_tex(dev, 0, &mut surf) < 0 || surf < 0x10000 {
        return None;
    }
    let svt = safe_read_u32(surf).map(|v| v as usize).unwrap_or(0);
    let result = if svt > 0x10000 && IsBadReadPtr((svt + 0x80) as *const c_void, 4) == 0 { scan_surface(surf, svt) } else { None };
    if svt > 0x10000 && IsBadReadPtr((svt + 8) as *const c_void, 4) == 0 {
        let release: ReleaseFn = std::mem::transmute(*((svt + 8) as *const usize));
        release(surf);
    }
    result
}

unsafe fn scan_surface(surf: usize, svt: usize) -> Option<(f32, f32)> {
    let get_desc: SurfDescFn = std::mem::transmute(*((svt + 0x58) as *const usize));
    let lock: SurfLockFn = std::mem::transmute(*((svt + 0x64) as *const usize));
    let unlock: SurfUnlockFn = std::mem::transmute(*((svt + 0x80) as *const usize));
    let mut d = [0u32; 31];
    d[0] = 124;
    if get_desc(surf, d.as_mut_ptr()) < 0 {
        return None;
    }
    let (h, w, bits, amask) = (d[2] as usize, d[3] as usize, d[0x48 / 4 + 3], d[0x48 / 4 + 7]);
    log_debug(&format!("[Mirror] map texture {}x{}, {} bit, alpha mask 0x{:08X}, pixel format flags 0x{:X}", w, h, bits, amask, d[0x48 / 4 + 1]));
    if w == 0 || h == 0 || w > 4096 || h > 4096 || amask == 0 || (bits != 16 && bits != 32) {
        return None;
    }
    let mut s = [0u32; 31];
    s[0] = 124;
    // DDLOCK_WAIT | DDLOCK_READONLY
    if lock(surf, std::ptr::null(), s.as_mut_ptr(), 0x1 | 0x10, 0) < 0 {
        log_debug("[Mirror] map texture: Lock failed");
        return None;
    }
    let (pitch, base) = (s[4] as usize, s[9] as usize);
    let shift = amask.trailing_zeros();
    let amax = (amask >> shift).max(1) as f32;
    let bytes = (bits / 8) as usize;
    let (mut c0, mut c1) = (usize::MAX, 0usize);
    if base > 0x10000 && pitch >= w * bytes {
        for y in 0..h {
            let row = base + y * pitch;
            if IsBadReadPtr(row as *const c_void, w * bytes) != 0 {
                break;
            }
            for x in 0..w {
                let px = if bytes == 4 { (row as *const u32).add(x).read_unaligned() } else { (row as *const u16).add(x).read_unaligned() as u32 };
                if (((px & amask) >> shift) as f32 / amax) > 0.06 {
                    c0 = c0.min(x);
                    c1 = c1.max(x);
                }
            }
        }
    }
    unlock(surf, std::ptr::null());
    if c0 == usize::MAX {
        return None;
    }
    Some((c0 as f32 / w as f32, (c1 + 1) as f32 / w as f32))
}

/// The vertices of a vertex-buffer draw: locks the buffer read-only for a moment and remembers the widest draw of the
/// window (the map image).
unsafe fn vb_capture(vb: usize, start: u32, count: u32) {
    let try_no = N_VB_TRIES.fetch_add(1, Ordering::Relaxed);
    if try_no > 400 || vb < 0x10000 || count == 0 || count > 8192 {
        return;
    }
    let Some(vt) = safe_read_u32(vb).map(|v| v as usize) else { return };
    if vt < 0x10000 || IsBadReadPtr((vt + 0x18) as *const c_void, 4) != 0 {
        return;
    }
    let get_desc: VbDescFn = std::mem::transmute(*((vt + 0x18) as *const usize));
    let lock: VbLockFn = std::mem::transmute(*((vt + 0x0C) as *const usize));
    let unlock: VbUnlockFn = std::mem::transmute(*((vt + 0x10) as *const usize));
    let mut desc = [16u32, 0, 0, 0];
    if get_desc(vb, &mut desc) < 0 {
        N_VB_CAP_FAIL.fetch_add(1, Ordering::Relaxed);
        return;
    }
    let (fvf, nverts) = (desc[2], desc[3]);
    CAP_FVF.store(fvf, Ordering::Relaxed);
    let Some(stride) = fvf_stride(fvf) else {
        N_VB_CAP_FAIL.fetch_add(1, Ordering::Relaxed);
        return;
    };
    if start as usize + count as usize > nverts as usize {
        N_VB_CAP_FAIL.fetch_add(1, Ordering::Relaxed);
        return;
    }
    let mut ptr: *mut c_void = std::ptr::null_mut();
    let mut size = 0u32;
    // DDLOCK_WAIT | DDLOCK_READONLY
    if lock(vb, 0x1 | 0x10, &mut ptr, &mut size) < 0 || ptr.is_null() {
        N_VB_CAP_FAIL.fetch_add(1, Ordering::Relaxed);
        return;
    }
    let first = ptr as usize + start as usize * stride;
    let (mut lo, mut hi) = (f32::MAX, f32::MIN);
    let (mut ylo, mut yhi) = (f32::MAX, f32::MIN);
    if IsBadReadPtr(first as *const c_void, count as usize * stride) == 0 {
        for i in 0..count as usize {
            let x = ((first + i * stride) as *const f32).read_unaligned();
            let y = ((first + i * stride + 4) as *const f32).read_unaligned();
            if x.is_finite() {
                lo = lo.min(x);
                hi = hi.max(x);
            }
            if y.is_finite() {
                ylo = ylo.min(y);
                yhi = yhi.max(y);
            }
        }
    }
    unlock(vb);
    if hi > lo {
        N_VB_CAP_OK.fetch_add(1, Ordering::Relaxed);
        cap_extend(lo, hi, fvf & 0x4 != 0);
        if try_no < 8 && N_DRAW_LOGGED.fetch_add(1, Ordering::Relaxed) < 24 {
            log_debug(&format!(
                "[Mirror] minimap draw #{}: vertices {} (start {}) x {:.1}..{:.1} y {:.1}..{:.1} fvf 0x{:X} stride {}",
                try_no, count, start, lo, hi, ylo, yhi, fvf, stride
            ));
        }
    } else {
        N_VB_CAP_FAIL.fetch_add(1, Ordering::Relaxed);
    }
}

/// The projection can mirror this draw: the vertices are not transformed (transformed ones ignore the matrix).
fn vb_flip_possible() -> bool {
    !MAP_TL.load(Ordering::Relaxed)
}

/// Runs `f` with the current (HUD) projection mirrored about the centre of the map image (x' = 2 * centre - x) and
/// culling off; the projection is put back afterwards. Does nothing special when the current projection is not a HUD one.
unsafe fn with_mirror_matrix<R>(dev: usize, f: impl FnOnce() -> R) -> R {
    let Some(vt) = safe_read_u32(dev).map(|v| v as usize) else { return f() };
    if vt < 0x10000 || IsBadReadPtr((vt + VT_GET_TRANSFORM) as *const c_void, 4) != 0 {
        return f();
    }
    let get_t: GetTransformFn = std::mem::transmute(*((vt + VT_GET_TRANSFORM) as *const usize));
    let set_t: SetTransformFn = std::mem::transmute(ORIG_SET_TRANSFORM.load(Ordering::Relaxed));
    let mut hud = [0f32; 16];
    if get_t(dev, TS_PROJECTION, hud.as_mut_ptr()) < 0 || !is_perspective(&hud) || is_scene_projection(&hud) || hud[0].abs() < 1e-7 {
        N_MATRIX_SKIPPED.fetch_add(1, Ordering::Relaxed);
        return f();
    }
    let xc = f32::from_bits(MAP_XC.load(Ordering::Relaxed));
    let mut m = hud;
    m[12] = hud[12] + 2.0 * hud[0] * xc;
    m[0] = -hud[0];
    set_t(dev, TS_PROJECTION, m.as_ptr());
    let r = with_cull_none(dev, f);
    set_t(dev, TS_PROJECTION, hud.as_ptr());
    r
}

/// Once per learning round (the first draw of the window is the map image): the transparent margins of the map texture.
unsafe fn learn_texture(dev: usize) {
    if TEX_TRIED.swap(true, Ordering::Relaxed) {
        return;
    }
    match texture_content_range(dev) {
        Some((f0, f1)) => {
            CONTENT_F0.store(f0.to_bits(), Ordering::Relaxed);
            CONTENT_F1.store(f1.to_bits(), Ordering::Relaxed);
            CONTENT_OK.store(true, Ordering::Relaxed);
        }
        None => CONTENT_OK.store(false, Ordering::Relaxed),
    }
}

unsafe extern "system" fn hook_draw_prim_vb(this: usize, ptype: u32, vb: usize, start: u32, count: u32, flags: u32) -> i32 {
    let orig: DrawPrimVbFn = std::mem::transmute(ORIG_DRAW_PRIM_VB.load(Ordering::Relaxed));
    if WIN_OPEN.load(Ordering::Relaxed) {
        N_WIN_VB.fetch_add(1, Ordering::Relaxed);
        if !MAP_XC_OK.load(Ordering::Relaxed) {
            learn_texture(this);
            vb_capture(vb, start, count);
        } else if vb_flip_possible() {
            N_FRAME_FLIPPED.fetch_add(1, Ordering::Relaxed);
            N_WIN_FLIPPED.fetch_add(1, Ordering::Relaxed);
            return with_mirror_matrix(this, || orig(this, ptype, vb, start, count, flags));
        }
    } else if BODY_ACTIVE.load(Ordering::Relaxed) {
        N_BODY_VB.fetch_add(1, Ordering::Relaxed);
        body_vote(vb, start, count);
    }
    orig(this, ptype, vb, start, count, flags)
}

unsafe extern "system" fn hook_draw_idx_vb(this: usize, ptype: u32, vb: usize, start: u32, count: u32, idx: *const u16, icount: u32, flags: u32) -> i32 {
    let orig: DrawIdxVbFn = std::mem::transmute(ORIG_DRAW_IDX_VB.load(Ordering::Relaxed));
    if WIN_OPEN.load(Ordering::Relaxed) {
        N_WIN_VB.fetch_add(1, Ordering::Relaxed);
        if !MAP_XC_OK.load(Ordering::Relaxed) {
            learn_texture(this);
            vb_capture(vb, start, count);
        } else if vb_flip_possible() {
            N_FRAME_FLIPPED.fetch_add(1, Ordering::Relaxed);
            N_WIN_FLIPPED.fetch_add(1, Ordering::Relaxed);
            return with_mirror_matrix(this, || orig(this, ptype, vb, start, count, idx, icount, flags));
        }
    } else if BODY_ACTIVE.load(Ordering::Relaxed) {
        N_BODY_VB.fetch_add(1, Ordering::Relaxed);
        body_vote(vb, start, count);
    }
    orig(this, ptype, vb, start, count, idx, icount, flags)
}

/// Start of `Minimap::DrawMap` (size 0..2 = S, M, L; origin = bottom-left corner of the map in virtual HUD units).
pub(crate) unsafe fn map_begin(size: usize, origin_x: i32, origin_y: i32, renderer: usize) {
    if !mirror_now() {
        WIN_OPEN.store(false, Ordering::Relaxed);
        FLIP_EFFECTIVE.store(false, Ordering::Relaxed);
        return;
    }
    if renderer > 0x10000 {
        if let Some(w) = safe_read_u32(renderer + 0x0C) {
            SCREEN_W.store(w as i32, Ordering::Relaxed);
        }
    }
    // The centre depends on everything that moves or scales the map.
    let ui = (current_ui_scale() * 1000.0) as u64;
    let key = [size as u64, origin_x as u32 as u64, origin_y as u32 as u64, ui, SCREEN_W.load(Ordering::Relaxed) as u64]
        .iter()
        .fold(1469598103934665603u64, |h, v| (h ^ v).wrapping_mul(1099511628211));
    if WIN_KEY.swap(key, Ordering::Relaxed) != key {
        MAP_XC_OK.store(false, Ordering::Relaxed);
        N_VB_TRIES.store(0, Ordering::Relaxed);
        TEX_TRIED.store(false, Ordering::Relaxed);
    }
    WIN_ORIGIN_X.store(origin_x, Ordering::Relaxed);
    CAP_SPAN.store(0, Ordering::Relaxed);
    CAP_MIN.store(f32::MAX.to_bits(), Ordering::Relaxed);
    CAP_MAX.store(f32::MIN.to_bits(), Ordering::Relaxed);
    N_FRAME_FLIPPED.store(0, Ordering::Relaxed);
    WIN_OPEN.store(true, Ordering::Relaxed);
}

/// First sprite hook call of the frame (the mod's arrows and panels follow): the mirrored part is over. Learns the
/// centre of the map from the widest draw of the window.
pub(crate) unsafe fn map_close() {
    if !WIN_OPEN.swap(false, Ordering::Relaxed) {
        return;
    }
    FLIP_EFFECTIVE.store(N_FRAME_FLIPPED.load(Ordering::Relaxed) > 0, Ordering::Relaxed);
    let span = f32::from_bits(CAP_SPAN.load(Ordering::Relaxed));
    if span < 40.0 {
        return;
    }
    let (lo, hi) = (f32::from_bits(CAP_MIN.load(Ordering::Relaxed)), f32::from_bits(CAP_MAX.load(Ordering::Relaxed)));
    let tl = CAP_TL.load(Ordering::Relaxed);
    let ui_s = current_ui_scale().max(0.01);
    let ox = WIN_ORIGIN_X.load(Ordering::Relaxed);
    // The mirror axis is the middle of the outline in the texture (the image margins are transparent and uneven), or the
    // middle of the image when the texture could not be read.
    let content = CONTENT_OK.load(Ordering::Relaxed);
    let (f0, f1) = (f32::from_bits(CONTENT_F0.load(Ordering::Relaxed)), f32::from_bits(CONTENT_F1.load(Ordering::Relaxed)));
    let xc = if content { lo + (f0 + f1) * 0.5 * span } else { (lo + hi) * 0.5 };
    // Virtual HUD units (the units of the minimap origin): the map starts at the origin and the vertex units of the
    // untransformed HUD draws are the same units. The second value (centred HUD space: the projection maps +-1/m11 to
    // the screen edges) is only logged to cross-check the first.
    let sw = SCREEN_W.load(Ordering::Relaxed) as f32;
    let xcv_origin = ox as f32 + (if tl { span / ui_s } else { span }) * 0.5;
    // Centred HUD space: x_virtual = x_vertex + screen width / 2 (the origin based value only matches when the first quad
    // starts exactly at the origin).
    // Vertex x = HUD x * ui scale - screen width / 2 (the arrows and rings multiply by the ui scale themselves).
    let xcv_screen = if sw > 100.0 { (xc + sw * 0.5) / ui_s } else { f32::NAN };
    let xcv = if xcv_screen.is_finite() { xcv_screen } else { xcv_origin };
    // Both stores must run (no short-circuit): the centre in HUD units is what the arrows and the rings use.
    let c1 = MAP_XC.swap(xc.to_bits(), Ordering::Relaxed) != xc.to_bits();
    let c2 = MAP_XCV.swap(xcv.to_bits(), Ordering::Relaxed) != xcv.to_bits();
    let changed = c1 || c2;
    MAP_TL.store(tl, Ordering::Relaxed);
    MAP_XC_OK.store(true, Ordering::Relaxed);
    if changed && MAP_LOGGED.fetch_add(1, Ordering::Relaxed) < 12 {
        log_debug(&format!(
            "[Mirror] minimap image: vertex x {:.1}..{:.1} (span {:.1}, {} fvf 0x{:X}), texture outline columns {:.3}..{:.3} (read: {}), origin x {}, screen w {}, ui scale {:.2} => axis {:.1} (vertex), {:.1} (HUD units; from screen width {:.1}, from origin {:.1}); window draws so far prim={} idx={} vb={}",
            lo,
            hi,
            span,
            if tl { "transformed" } else { "untransformed" },
            CAP_FVF.load(Ordering::Relaxed),
            f0,
            f1,
            content,
            ox,
            sw,
            ui_s,
            xc,
            xcv,
            xcv_screen,
            xcv_origin,
            N_WIN_PRIM.load(Ordering::Relaxed),
            N_WIN_IDX.load(Ordering::Relaxed),
            N_WIN_VB.load(Ordering::Relaxed)
        ));
    }
}

/// End of `Minimap::DrawMap`.
pub(crate) unsafe fn map_end() {
    map_close();
}

/// The minimap is drawn mirrored (the arrows and rings drawn by this mod must follow).
pub(crate) fn map_flipped() -> bool {
    FLIP_EFFECTIVE.load(Ordering::Relaxed) && MAP_XC_OK.load(Ordering::Relaxed) && mirror_now()
}

/// Mirrors a x position of the minimap (virtual HUD units) about the centre of the map; unchanged when not mirrored.
pub(crate) fn map_flip_x(x: f32) -> f32 {
    if map_flipped() {
        2.0 * f32::from_bits(MAP_XCV.load(Ordering::Relaxed)) - x
    } else {
        x
    }
}

fn map_status() -> String {
    format!(
        "minimap: window draws prim={} idx={} vb={} (vb reads ok={} failed={}, last fvf 0x{:X}, matrix skipped={}) mirrored calls={} skipped={} | image x {:.1}..{:.1} transformed={} | centre vertex={:.1} virtual={:.1} known={} effective={}",
        N_WIN_PRIM.load(Ordering::Relaxed),
        N_WIN_IDX.load(Ordering::Relaxed),
        N_WIN_VB.load(Ordering::Relaxed),
        N_VB_CAP_OK.load(Ordering::Relaxed),
        N_VB_CAP_FAIL.load(Ordering::Relaxed),
        CAP_FVF.load(Ordering::Relaxed),
        N_MATRIX_SKIPPED.load(Ordering::Relaxed),
        N_WIN_FLIPPED.load(Ordering::Relaxed),
        N_WIN_SKIPPED.load(Ordering::Relaxed),
        f32::from_bits(CAP_MIN.load(Ordering::Relaxed)),
        f32::from_bits(CAP_MAX.load(Ordering::Relaxed)),
        CAP_TL.load(Ordering::Relaxed),
        f32::from_bits(MAP_XC.load(Ordering::Relaxed)),
        f32::from_bits(MAP_XCV.load(Ordering::Relaxed)),
        MAP_XC_OK.load(Ordering::Relaxed),
        FLIP_EFFECTIVE.load(Ordering::Relaxed)
    )
}

#[cfg(test)]
#[test]
fn practice_without_minimap() {
    // Real80 Mirrored Reverse, final HUD tick and four lost samples from 20 Dec.
    // Keep the solo path independent of the Quick Race grid pointer.
    clear_frame();
    const A: usize = 0x1394a058;
    const HUD: u32 = 22684140;
    SOLO_RACE.store(A, Ordering::Relaxed);
    FRAME_TICK.store(HUD, Ordering::Relaxed);
    let mut tick = HUD;
    for sample in [22684234, 22684328, 22684437, 22684531, HUD + 120000] {
        while tick < sample {
            pulse(tick, || A);
            assert!(active_at(tick));
            tick += 4;
        }
        assert!(active_at(sample));
    }
    assert!(SOLO_BRIDGE.load(Ordering::Relaxed));
    assert!(!active_at(tick + FRAME_WINDOW_MS));
    pulse(tick + 200, || A);
    assert!(active_at(tick + 201));
    pulse(tick + 220, || A + 4096);
    assert!(!active_at(tick + 221));
    pulse(tick + 240, || 0);
    assert!(!active_at(tick + 241));
    clear_frame();
    pulse(tick + 260, || A);
    assert!(!active_at(tick + 261));
    assert!(recent(15, u32::MAX - 30));
    assert!(!recent(90, 0));
}

//! FREE CAMERA: a camera that flies free of the car, for taking pictures (Live Menu row, `livemenu.rs`).
//!
//! Keys (read here, while the camera is on): W A S D move along the view and sideways, Page Up / Page Down move up and
//! down, the arrow keys turn the view, Shift is fast, Ctrl is slow. The player's car is parked while the camera is on
//! (`apply_live_mods` cuts the engine and brakes hard, as for an eliminated player), so the same keys do not drive it.
//!
//! What the engine does (measured with the transform probe of `mirror.rs` and with this module's own log, `bsr_debug.log`):
//! * It does NOT put the camera into the `VIEW` transform. `VIEW` is set once per frame to a constant matrix that swaps the
//!   y and z axes (engine camera space: x right, y forward, z up; Direct3D: x right, y up, z forward). The camera is inside
//!   the `WORLD` matrices of the objects (object matrix times camera matrix); the scenery has no matrix of its own, so the most
//!   often set `WORLD` matrix of a frame is the camera matrix itself (22 sets against 1 for every other one).
//! * It does not draw what is outside the view of the game camera: `Camera::IsSphereOutside (0x45C800, thiscall, ret 8,
//!   returns 1 when the sphere, given in camera space, is outside the near / far planes or one of the four side planes)` is
//!   called from three places (0x45F594, 0x46218B, 0x49BE83).
//!
//! How it works: this module hooks `IDirect3DDevice7::SetTransform` (vtable +0x2C, the slot `mirror.rs` hooks too; the hooks
//! chain). While the free camera is on, `VIEW` becomes `T * VIEW` during the 3D scene (after the scene projection is set) and is
//! given back during the HUD (after the 2D projection is set; the HUD text and menus are drawn through `VIEW` as well and
//! disappear when it is moved). `T` moves the camera in the engine's camera space: a point at `c` in the game camera's space
//! ends up at `(c - p) . [r f u]` of the free camera. At switch-on `T` is the identity, so the picture does not jump. The
//! three culling calls are redirected so that nothing is culled while the camera is on.
//!
//! The camera turns about the world up axis (read at switch-on from the camera matrix: its third row), so the horizon stays level
//! although the game camera looks down by about 20 degrees.

use super::*;
use std::sync::atomic::AtomicU32;

type SetTransformFn = unsafe extern "system" fn(usize, u32, *const f32) -> i32;

/// `IDirect3DDevice7` vtable offset of `SetTransform` and the transform states.
const VT_SET_TRANSFORM: usize = 0x2C;
const TS_WORLD: u32 = 1;
const TS_VIEW: u32 = 2;
const TS_PROJECTION: u32 = 3;

/// `Camera::IsSphereOutside` and the calls of it that are redirected.
const VA_SPHERE_OUTSIDE: usize = 0x0045_C800;
const SPHERE_SITES: [usize; 3] = [0x0045_F594, 0x0046_218B, 0x0049_BE83];
type SphereFn = unsafe extern "fastcall" fn(usize, usize, *const f32, f32) -> i32;

/// Billboards (tree crowns): the matrix of a billboard is changed so that it keeps facing the free camera. Switched off: the
/// position the engine gives (`q`) does not follow the camera matrix of the scenery (the crowns came loose from the trunks and
/// swayed when the car moved), so what `q` is has to be measured first (`log_draw`, written at every switch-on).
const BILLBOARD_FIX: bool = true;

/// `IDirect3DDevice7` draw calls (vtable offsets), logged only to find out how the engine draws billboards.
const VT_DRAW_PRIM: usize = 0x64;
const VT_DRAW_IDX: usize = 0x68;
const VT_DRAW_PRIM_VB: usize = 0x7C;
const VT_DRAW_IDX_VB: usize = 0x80;
type DrawPrimFn = unsafe extern "system" fn(usize, u32, u32, *const c_void, u32, u32) -> i32;
type DrawIdxFn = unsafe extern "system" fn(usize, u32, u32, *const c_void, u32, *const u16, u32, u32) -> i32;
type DrawPrimVbFn = unsafe extern "system" fn(usize, u32, usize, u32, u32, u32) -> i32;
type DrawIdxVbFn = unsafe extern "system" fn(usize, u32, usize, u32, u32, *const u16, u32, u32) -> i32;
type VbLockFn = unsafe extern "system" fn(usize, u32, *mut *mut c_void, *mut u32) -> i32;
type VbUnlockFn = unsafe extern "system" fn(usize) -> i32;
type VbDescFn = unsafe extern "system" fn(usize, *mut [u32; 4]) -> i32;

const VK_SHIFT: c_int = 0x10;
const VK_CONTROL: c_int = 0x11;
const VK_PRIOR: c_int = 0x21; // Page Up
const VK_NEXT: c_int = 0x22; // Page Down
const VK_LEFT: c_int = 0x25;
const VK_UP: c_int = 0x26;
const VK_RIGHT: c_int = 0x27;
const VK_DOWN: c_int = 0x28;
const VK_A: c_int = 0x41;
const VK_D: c_int = 0x44;
const VK_S: c_int = 0x53;
const VK_W: c_int = 0x57;

/// Metres per second, radians per second, and the factors of Shift and Ctrl.
const MOVE_SPEED: f32 = 4.0;
const TURN_SPEED: f32 = 1.05;
const FAST: f32 = 5.0;
const SLOW: f32 = 0.2;
const MAX_PITCH: f32 = 1.5;

/// The camera is switched off when no race frame was drawn for this long (menus, end of the race).
const RACE_GONE_MS: u128 = 1500;

#[link(name = "user32")]
extern "system" {
    fn GetForegroundWindow() -> *mut c_void;
    fn GetWindowThreadProcessId(hwnd: *mut c_void, pid: *mut u32) -> u32;
}

#[link(name = "kernel32")]
extern "system" {
    fn GetCurrentProcessId() -> u32;
}

type V3 = [f32; 3];

/// Pose of the free camera in the space of the game camera at switch-on (x right, y forward, z up).
#[derive(Clone, Copy)]
struct Pose {
    pos: V3,
    yaw: f32,
    pitch: f32,
    /// World up in camera space, and the two horizontal axes the heading is measured in (`h1` = horizontal forward).
    up: V3,
    h1: V3,
    h2: V3,
    /// +1: right = up x forward, -1: the other way round (the engine's camera space is right handed, so -1).
    hand: f32,
    /// Sign of the yaw change that turns the view to the left.
    left: f32,
}

/// One distinct transform seen in a frame and how often it was set (the probe for `dump_state` and the world up axis).
#[derive(Clone, Copy)]
struct Seen {
    state: u32,
    key: u64,
    count: u32,
    m: [f32; 16],
}

static POSE: Mutex<Option<Pose>> = Mutex::new(None);
/// The `VIEW` matrix the engine set last (the constant axis swap).
static GAME_VIEW: Mutex<Option<[f32; 16]>> = Mutex::new(None);
/// Distinct WORLD / PROJECTION matrices of the frame being drawn and of the one before it.
static FRAME: Mutex<Vec<Seen>> = Mutex::new(Vec::new());
static PREV: Mutex<Vec<Seen>> = Mutex::new(Vec::new());
/// The camera matrix of the game in the frame before (the most often set WORLD matrix), and at switch-on.
static CUR_V0: Mutex<Option<[f32; 16]>> = Mutex::new(None);
static ACT_V0: Mutex<Option<[f32; 16]>> = Mutex::new(None);
static ACTIVE: AtomicBool = AtomicBool::new(false);
static INSTALLED: AtomicBool = AtomicBool::new(false);
static THREAD_STARTED: AtomicBool = AtomicBool::new(false);
/// The last projection set was the one of the 3D scene (not the 2D HUD).
static PROJ_IS_SCENE: AtomicBool = AtomicBool::new(false);
static ORIG_SET_TRANSFORM: AtomicUsize = AtomicUsize::new(0);
static ORIG_DRAW_PRIM: AtomicUsize = AtomicUsize::new(0);
static ORIG_DRAW_IDX: AtomicUsize = AtomicUsize::new(0);
static ORIG_DRAW_PRIM_VB: AtomicUsize = AtomicUsize::new(0);
static ORIG_DRAW_IDX_VB: AtomicUsize = AtomicUsize::new(0);
/// The WORLD matrix set last, and how many draws of billboards / of the scenery are still to be logged.
static LAST_WORLD: Mutex<Option<[f32; 16]>> = Mutex::new(None);
static LOG_BB_LEFT: AtomicI32 = AtomicI32::new(0);
static LOG_SCENERY_LEFT: AtomicI32 = AtomicI32::new(0);
static N_VIEWS: AtomicU32 = AtomicU32::new(0);
static N_REPLACED: AtomicU32 = AtomicU32::new(0);
static N_CULL_SKIPPED: AtomicU32 = AtomicU32::new(0);

pub(crate) fn is_active() -> bool {
    ACTIVE.load(Ordering::Relaxed)
}

fn dot(a: V3, b: V3) -> f32 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

fn cross(a: V3, b: V3) -> V3 {
    [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
}

fn scale(a: V3, k: f32) -> V3 {
    [a[0] * k, a[1] * k, a[2] * k]
}

fn add(a: V3, b: V3) -> V3 {
    [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
}

fn unit(a: V3) -> V3 {
    let l = dot(a, a).sqrt();
    if l < 1e-6 {
        a
    } else {
        scale(a, 1.0 / l)
    }
}

/// The 3 x 3 block of a row-major 4 x 4 matrix is a rotation and the matrix has no projective part.
fn is_rigid(v: &[f32; 16]) -> bool {
    if v.iter().any(|x| !x.is_finite()) {
        return false;
    }
    let col = |c: usize| [v[c], v[4 + c], v[8 + c]];
    let (r, u, f) = (col(0), col(1), col(2));
    let unit_len = |a: V3| (dot(a, a).sqrt() - 1.0).abs() < 0.02;
    unit_len(r)
        && unit_len(u)
        && unit_len(f)
        && dot(r, u).abs() < 0.02
        && dot(r, f).abs() < 0.02
        && dot(u, f).abs() < 0.02
        && v[3].abs() < 1e-3
        && v[7].abs() < 1e-3
        && v[11].abs() < 1e-3
        && (v[15] - 1.0).abs() < 1e-3
}

/// A perspective-form projection of the 3D scene (the HUD uses a perspective-form matrix with `m11` about 0.001).
fn is_scene_projection(m: &[f32; 16]) -> bool {
    m[11].abs() > 1e-6 && m[15].abs() < 1e-6 && m[0].abs() > 0.05
}

/// The camera matrix of a frame: the most often set rigid WORLD matrix (the scenery has no matrix of its own, so it is
/// drawn with the camera matrix itself, 21 to 26 times in a frame; the cars have one matrix per part and the billboards
/// one each).
fn dominant_world(list: &[Seen]) -> Option<[f32; 16]> {
    list.iter().filter(|s| s.state == TS_WORLD && s.count >= 8 && is_rigid(&s.m)).max_by_key(|s| s.count).map(|s| s.m)
}

#[path = "dust_camera.rs"]
pub(crate) mod dust_camera;

/// `b` is the camera matrix `a` of the frame before, moved by what a camera moves in one frame.
fn is_same_camera(a: &[f32; 16], b: &[f32; 16]) -> bool {
    (0..12).all(|i| (a[i] - b[i]).abs() < 0.02) && (12..15).all(|i| (a[i] - b[i]).abs() < 0.5)
}

/// A billboard (a tree crown, a particle) is drawn with a WORLD matrix that is a pure translation: its quad is stored around the
/// origin in camera space axes and the translation is the camera space position of its centre. The engine itself makes it
/// face the camera that way.
fn is_billboard(v: &[f32; 16]) -> bool {
    let id = (0..3).all(|i| (0..3).all(|j| (v[i * 4 + j] - if i == j { 1.0 } else { 0.0 }).abs() < 1e-3));
    id && v.iter().all(|x| x.is_finite()) && v[3].abs() < 1e-3 && v[7].abs() < 1e-3 && v[11].abs() < 1e-3 && (v[15] - 1.0).abs() < 1e-3
        && v[12].abs() + v[13].abs() + v[14].abs() > 0.5
}

/// Rigid inverse of a row-vector matrix `[R; t]`: `[R^T; -t R^T]`.
fn rigid_inverse(m: &[f32; 16]) -> [f32; 16] {
    let mut o = [0.0f32; 16];
    for i in 0..3 {
        for j in 0..3 {
            o[i * 4 + j] = m[j * 4 + i];
        }
    }
    for j in 0..3 {
        o[12 + j] = -(0..3).map(|k| m[12 + k] * m[j * 4 + k]).sum::<f32>();
    }
    o[15] = 1.0;
    o
}

/// World up in the game camera's space: the third row of the camera matrix at switch-on (a level camera has no roll).
fn world_up(v0: &[f32; 16]) -> V3 {
    let up = unit([v0[8], v0[9], v0[10]]);
    if up[2] > 0.3 {
        up
    } else {
        [0.0, 0.0, 1.0]
    }
}

fn start_pose(up: V3) -> Pose {
    let f0 = [0.0, 1.0, 0.0];
    let r0 = [1.0, 0.0, 0.0];
    let d = dot(f0, up).clamp(-1.0, 1.0);
    let h1 = unit(add(f0, scale(up, -d)));
    let h2 = cross(up, h1);
    let hand = if dot(r0, cross(up, f0)) < 0.0 { -1.0 } else { 1.0 };
    let left = if dot(h2, r0) > 0.0 { -1.0 } else { 1.0 };
    Pose { pos: [0.0; 3], yaw: 0.0, pitch: d.asin(), up, h1, h2, hand, left }
}

/// Forward, right and up axes of the free camera, in the space of the game camera.
fn axes(p: &Pose) -> (V3, V3, V3) {
    let (cy, sy, cp, sp) = (p.yaw.cos(), p.yaw.sin(), p.pitch.cos(), p.pitch.sin());
    let f = unit(add(add(scale(p.h1, cp * cy), scale(p.h2, cp * sy)), scale(p.up, sp)));
    let r = scale(unit(cross(p.up, f)), p.hand);
    let u = scale(cross(f, r), p.hand);
    (f, r, u)
}

/// `T`: the columns are the free camera's right, forward and up axes, the last row moves the origin to the camera.
fn pose_matrix(p: &Pose) -> [f32; 16] {
    let (f, r, u) = axes(p);
    [
        r[0], f[0], u[0], 0.0,
        r[1], f[1], u[1], 0.0,
        r[2], f[2], u[2], 0.0,
        -dot(p.pos, r), -dot(p.pos, f), -dot(p.pos, u), 1.0,
    ]
}

/// Row-vector matrix product `a * b` (`a` is applied first).
fn mul(a: &[f32; 16], b: &[f32; 16]) -> [f32; 16] {
    let mut o = [0.0f32; 16];
    for i in 0..4 {
        for j in 0..4 {
            o[i * 4 + j] = (0..4).map(|k| a[i * 4 + k] * b[k * 4 + j]).sum();
        }
    }
    o
}

/// `T`: from the space of the game camera of this frame to the space of the free camera. The free camera stands still in the
/// world: what the engine draws with the camera matrix `V0cur` of this frame is moved to the camera matrix `V0act * M` of
/// the free camera, `M` being the movement of the pose in the space of the game camera at switch-on. `T = V0cur^-1 * V0act * M`,
/// so a game camera that moves (the car is pushed, the camera is changed with C) does not carry the picture along. `V0cur` is
/// the camera matrix of the frame before until the first scenery draw of this frame sets the exact one.
fn current_t() -> Option<[f32; 16]> {
    let pose = POSE.try_lock().ok().and_then(|p| *p)?;
    let cur = CUR_V0.try_lock().ok().and_then(|c| *c)?;
    let act = ACT_V0.try_lock().ok().and_then(|c| *c)?;
    Some(mul(&mul(&rigid_inverse(&cur), &act), &pose_matrix(&pose)))
}

/// The view of the free camera for the 3D scene: `T * VIEW`.
fn shifted(view: &[f32; 16]) -> Option<[f32; 16]> {
    Some(mul(&current_t()?, view))
}

/// The WORLD matrix of a billboard for the free camera (measured with the draw log of `freecam7`). The vertex buffer of a
/// billboard holds a quad in WORLD coordinates around its centre `c`, lying in the world xz plane, and the engine sets
/// `WORLD = translation(q - c)` with `q = c * V0` the centre in the space of the game camera: the quad is then drawn at
/// `q + d` (`d` the offsets of its corners), parallel to the screen because the engine's camera space has the same axes
/// as the world (x right, y forward, z up). For the free camera `VIEW` applies `T` after `WORLD`; to get the quad at
/// `q T + d` the matrix is `[T_rot^T; t + c (I - T_rot^T)]` (`t` the translation the engine set, `T_rot` the rotation of `T`):
/// `((c + d) T_rot^T + t + c - c T_rot^T) T = q T + d`.
fn billboard_matrix(v: &[f32; 16], t: &[f32; 16], c: V3) -> [f32; 16] {
    let mut o = *v;
    for i in 0..3 {
        for j in 0..3 {
            o[i * 4 + j] = t[j * 4 + i];
        }
    }
    for j in 0..3 {
        o[12 + j] = v[12 + j] + c[j] - (0..3).map(|k| c[k] * t[j * 4 + k]).sum::<f32>();
    }
    o
}

/// Called before a vertex buffer draw: when the WORLD matrix set last is a billboard's, the matrix is replaced by the one
/// for the free camera (the centre of the quad is the mean of its four vertices).
unsafe fn fix_billboard(dev: usize, vb: usize, start: u32, count: u32) {
    if !BILLBOARD_FIX || count != 4 || !ACTIVE.load(Ordering::Relaxed) || !PROJ_IS_SCENE.load(Ordering::Relaxed) {
        return;
    }
    let Some(w) = LAST_WORLD.try_lock().ok().and_then(|w| *w) else { return };
    if !is_billboard(&w) {
        return;
    }
    let Some(t) = current_t() else { return };
    let Some((_, pos)) = vb_positions(vb, start, count) else { return };
    if pos.len() < 4 {
        return;
    }
    let c = [0, 1, 2].map(|a| pos.iter().take(4).map(|p| p[a]).sum::<f32>() / 4.0);
    let wb = billboard_matrix(&w, &t, c);
    let set: SetTransformFn = std::mem::transmute(ORIG_SET_TRANSFORM.load(Ordering::Relaxed));
    set(dev, TS_WORLD, wb.as_ptr());
}

fn key_of(state: u32, m: &[f32; 16]) -> u64 {
    let mut h: u64 = 0xcbf2_9ce4_8422_2325 ^ state as u64;
    for x in m {
        h ^= x.to_bits() as u64;
        h = h.wrapping_mul(0x0000_0100_0000_01b3);
    }
    h
}

/// Counts a WORLD or PROJECTION matrix in the frame being drawn.
fn note(state: u32, m: &[f32; 16]) {
    if let Ok(mut f) = FRAME.try_lock() {
        let key = key_of(state, m);
        if let Some(s) = f.iter_mut().find(|s| s.key == key) {
            s.count += 1;
        } else if f.len() < 160 {
            f.push(Seen { state, key, count: 1, m: *m });
        }
    }
}

/// `VIEW` is set once per frame: the frame being drawn becomes the previous one.
fn frame_boundary() {
    if let (Ok(mut f), Ok(mut p)) = (FRAME.try_lock(), PREV.try_lock()) {
        if !f.is_empty() {
            std::mem::swap(&mut *f, &mut *p);
            f.clear();
            if let (Some(v0), Ok(mut cur)) = (dominant_world(&p), CUR_V0.try_lock()) {
                *cur = Some(v0);
            }
        }
    }
}

unsafe extern "system" fn hook_set_transform(this: usize, state: u32, m: *const f32) -> i32 {
    let orig: SetTransformFn = std::mem::transmute(ORIG_SET_TRANSFORM.load(Ordering::Relaxed));
    if (state == TS_WORLD || state == TS_VIEW || state == TS_PROJECTION) && !m.is_null() && IsBadReadPtr(m as *const c_void, 64) == 0 {
        let v: [f32; 16] = *(m as *const [f32; 16]);
        if super::surface::enabled() && (super::surface_hud::DUST.load(Ordering::Relaxed) || super::surface::snowfall()>0) {
            dust_camera::observe(this, state, v);
        }
        match state {
            TS_VIEW => {
                N_VIEWS.fetch_add(1, Ordering::Relaxed);
                frame_boundary();
                if let Ok(mut g) = GAME_VIEW.try_lock() {
                    *g = Some(v);
                }
                if ACTIVE.load(Ordering::Relaxed) && PROJ_IS_SCENE.load(Ordering::Relaxed) {
                    if let Some(nv) = shifted(&v) {
                        N_REPLACED.fetch_add(1, Ordering::Relaxed);
                        return orig(this, state, nv.as_ptr());
                    }
                }
            }
            TS_PROJECTION => {
                let scene = is_scene_projection(&v);
                PROJ_IS_SCENE.store(scene, Ordering::Relaxed);
                note(state, &v);
                if ACTIVE.load(Ordering::Relaxed) {
                    // The 3D scene gets the moved view, the HUD the engine's own.
                    let game = GAME_VIEW.try_lock().ok().and_then(|g| *g);
                    if let Some(g) = game {
                        let view = if scene { shifted(&g) } else { Some(g) };
                        if let Some(nv) = view {
                            orig(this, TS_VIEW, nv.as_ptr());
                        }
                    }
                }
            }
            _ => {
                note(state, &v);
                if let Ok(mut w) = LAST_WORLD.try_lock() {
                    *w = Some(v);
                }
                if ACTIVE.load(Ordering::Relaxed) && PROJ_IS_SCENE.load(Ordering::Relaxed) {
                    // The scenery is drawn with the camera matrix itself: take the exact matrix of this frame (it moves by
                    // centimetres a frame when the car is pushed) and give the free view the matching `T`.
                    let cur = CUR_V0.try_lock().ok().and_then(|c| *c);
                    if let Some(cur) = cur {
                        if is_rigid(&v) && is_same_camera(&cur, &v) {
                            if let Ok(mut c) = CUR_V0.try_lock() {
                                *c = Some(v);
                            }
                            let game = GAME_VIEW.try_lock().ok().and_then(|g| *g);
                            if let Some(nv) = game.and_then(|g| shifted(&g)) {
                                orig(this, TS_VIEW, nv.as_ptr());
                            }
                        }
                    }
                    // Billboards are corrected in the draw call (`fix_billboard`): their centre is needed and only the
                    // vertex buffer holds it.
                }
            }
        }
    }
    orig(this, state, m)
}

/// Size of a vertex of a fixed format (positions, normal, colours, texture coordinates with two floats each).
fn fvf_stride(fvf: u32) -> usize {
    let mut s = if fvf & 0x4 != 0 { 16 } else { 12 };
    if fvf & 0x10 != 0 {
        s += 12;
    }
    if fvf & 0x40 != 0 {
        s += 4;
    }
    if fvf & 0x80 != 0 {
        s += 4;
    }
    s + 8 * ((fvf >> 8) & 0xF) as usize
}

/// The first positions of the vertices a draw call uses.
unsafe fn first_positions(base: usize, stride: usize, count: u32) -> Vec<[f32; 3]> {
    let n = count.min(5) as usize;
    if base < 0x10000 || IsBadReadPtr(base as *const c_void, n * stride) != 0 {
        return Vec::new();
    }
    (0..n).map(|i| [0, 1, 2].map(|a| ((base + i * stride + a * 4) as *const f32).read_unaligned())).collect()
}

/// Positions of the first vertices of a vertex buffer draw (the buffer is locked read-only).
unsafe fn vb_positions(vb: usize, start: u32, count: u32) -> Option<(u32, Vec<[f32; 3]>)> {
    if vb < 0x10000 || count == 0 {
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
    let stride = fvf_stride(fvf);
    if start as usize + count as usize > nverts as usize {
        return None;
    }
    let mut ptr: *mut c_void = std::ptr::null_mut();
    let mut size = 0u32;
    if lock(vb, 0x1 | 0x10, &mut ptr, &mut size) < 0 || ptr.is_null() {
        return None;
    }
    let pos = first_positions(ptr as usize + start as usize * stride, stride, count);
    unlock(vb);
    Some((fvf, pos))
}

/// Logs a few draws of billboards and of the scenery after the free camera was switched on: the WORLD matrix of the draw and
/// the first vertex positions it uses (are they around the origin, or in world coordinates?).
unsafe fn log_draw(kind: &str, fvf: u32, vb: usize, verts: *const c_void, start: u32, count: u32) {
    if LOG_BB_LEFT.load(Ordering::Relaxed) <= 0 && LOG_SCENERY_LEFT.load(Ordering::Relaxed) <= 0 {
        return;
    }
    let Some(w) = LAST_WORLD.try_lock().ok().and_then(|w| *w) else { return };
    let bb = is_billboard(&w);
    let cam = CUR_V0.try_lock().ok().and_then(|c| *c);
    let scenery = cam.map_or(false, |c| is_rigid(&w) && is_same_camera(&c, &w));
    let left = if bb {
        &LOG_BB_LEFT
    } else if scenery {
        &LOG_SCENERY_LEFT
    } else {
        return;
    };
    if left.fetch_sub(1, Ordering::Relaxed) <= 0 {
        return;
    }
    let (fvf, pos) = if vb != 0 {
        match vb_positions(vb, start, count) {
            Some(r) => r,
            None => (0, Vec::new()),
        }
    } else {
        (fvf, first_positions(verts as usize, fvf_stride(fvf), count))
    };
    let text: Vec<String> = pos.iter().map(|p| format!("({:.3}, {:.3}, {:.3})", p[0], p[1], p[2])).collect();
    log_debug(&format!(
        "[FreeCam] draw {} {} fvf=0x{:X} vertices={} W.t=({:.3}, {:.3}, {:.3}) first positions: {}",
        kind,
        if bb { "BILLBOARD" } else { "SCENERY" },
        fvf,
        count,
        w[12],
        w[13],
        w[14],
        text.join(" ")
    ));
}

unsafe extern "system" fn hook_draw_prim(this: usize, ptype: u32, fvf: u32, verts: *const c_void, vcount: u32, flags: u32) -> i32 {
    log_draw("DrawPrimitive", fvf, 0, verts, 0, vcount);
    let orig: DrawPrimFn = std::mem::transmute(ORIG_DRAW_PRIM.load(Ordering::Relaxed));
    orig(this, ptype, fvf, verts, vcount, flags)
}

unsafe extern "system" fn hook_draw_idx(this: usize, ptype: u32, fvf: u32, verts: *const c_void, vcount: u32, idx: *const u16, icount: u32, flags: u32) -> i32 {
    log_draw("DrawIndexedPrimitive", fvf, 0, verts, 0, vcount);
    let orig: DrawIdxFn = std::mem::transmute(ORIG_DRAW_IDX.load(Ordering::Relaxed));
    orig(this, ptype, fvf, verts, vcount, idx, icount, flags)
}

unsafe extern "system" fn hook_draw_prim_vb(this: usize, ptype: u32, vb: usize, start: u32, count: u32, flags: u32) -> i32 {
    log_draw("DrawPrimitiveVB", 0, vb, std::ptr::null(), start, count);
    fix_billboard(this, vb, start, count);
    let orig: DrawPrimVbFn = std::mem::transmute(ORIG_DRAW_PRIM_VB.load(Ordering::Relaxed));
    orig(this, ptype, vb, start, count, flags)
}

unsafe extern "system" fn hook_draw_idx_vb(this: usize, ptype: u32, vb: usize, start: u32, count: u32, idx: *const u16, icount: u32, flags: u32) -> i32 {
    log_draw("DrawIndexedPrimitiveVB", 0, vb, std::ptr::null(), start, count);
    fix_billboard(this, vb, start, count);
    let orig: DrawIdxVbFn = std::mem::transmute(ORIG_DRAW_IDX_VB.load(Ordering::Relaxed));
    orig(this, ptype, vb, start, count, idx, icount, flags)
}

/// Replacement for the calls of `Camera::IsSphereOutside`: nothing is outside while the free camera is on.
unsafe extern "fastcall" fn hook_sphere_outside(this: usize, edx: usize, center: *const f32, radius: f32) -> i32 {
    if ACTIVE.load(Ordering::Relaxed) {
        N_CULL_SKIPPED.fetch_add(1, Ordering::Relaxed);
        return 0;
    }
    let orig: SphereFn = std::mem::transmute(VA_SPHERE_OUTSIDE);
    orig(this, edx, center, radius)
}

/// Redirects the three calls of `Camera::IsSphereOutside`. Called once from `install_early_hooks`.
pub(crate) unsafe fn install() {
    let mut patched = 0;
    for &site in &SPHERE_SITES {
        if site_calls(site, VA_SPHERE_OUTSIDE) {
            patch_rel32(site, 0xE8, hook_sphere_outside as *const () as usize);
            patched += 1;
        }
    }
    log_debug(&format!("[FreeCam] culling test redirected on {} of {} call sites", patched, SPHERE_SITES.len()));
}

/// Once per race frame (minimap sprite hook): hooks `SetTransform` of the device the first time.
pub(crate) unsafe fn frame(renderer: usize) {
    if INSTALLED.load(Ordering::Relaxed) || renderer < 0x10000 {
        return;
    }
    let Some(dev) = safe_read_u32(renderer + 0xF0).map(|v| v as usize) else { return };
    let Some(vt) = safe_read_u32(dev).map(|v| v as usize) else { return };
    if dev < 0x10000 || vt < 0x10000 {
        return;
    }
    let orig = *((vt + VT_SET_TRANSFORM) as *const usize);
    if orig < 0x10000 {
        log_debug("[FreeCam] device vtable looks wrong, hook not installed");
        return;
    }
    INSTALLED.store(true, Ordering::Relaxed);
    ORIG_SET_TRANSFORM.store(orig, Ordering::Relaxed);
    let draws: [(usize, usize, &AtomicUsize); 4] = [
        (VT_DRAW_PRIM, hook_draw_prim as *const () as usize, &ORIG_DRAW_PRIM),
        (VT_DRAW_IDX, hook_draw_idx as *const () as usize, &ORIG_DRAW_IDX),
        (VT_DRAW_PRIM_VB, hook_draw_prim_vb as *const () as usize, &ORIG_DRAW_PRIM_VB),
        (VT_DRAW_IDX_VB, hook_draw_idx_vb as *const () as usize, &ORIG_DRAW_IDX_VB),
    ];
    // The originals are stored before any slot is patched, because a patched slot can be called at once.
    for (off, _, store) in &draws {
        store.store(*((vt + off) as *const usize), Ordering::Relaxed);
    }
    if draws.iter().all(|(_, _, s)| s.load(Ordering::Relaxed) > 0x10000) {
        for (off, hook, _) in &draws {
            patch_ptr(vt + off, *hook);
        }
    }
    patch_ptr(vt + VT_SET_TRANSFORM, hook_set_transform as *const () as usize);
    log_debug(&format!("[FreeCam] SetTransform and draw calls hooked (device=0x{:08X}, vtable=0x{:08X})", dev, vt));
}

fn matrix_text(m: &[f32; 16]) -> String {
    m.iter().map(|x| format!("{:.4}", x)).collect::<Vec<_>>().join(" ")
}

/// Writes the state of the hook and the most often set matrices of the last frame to the log.
fn dump_state() {
    log_debug(&format!(
        "[FreeCam] state: installed={} VIEW sets={} replaced={} culling tests skipped={}",
        INSTALLED.load(Ordering::Relaxed),
        N_VIEWS.load(Ordering::Relaxed),
        N_REPLACED.load(Ordering::Relaxed),
        N_CULL_SKIPPED.load(Ordering::Relaxed)
    ));
    if let Ok(p) = PREV.lock() {
        let mut list: Vec<Seen> = p.clone();
        list.sort_by(|a, b| b.count.cmp(&a.count));
        log_debug(&format!("[FreeCam] previous frame: {} distinct WORLD / PROJECTION matrices, most set first", list.len()));
        for s in list.iter().take(200) {
            let name = if s.state == TS_WORLD { "WORLD" } else { "PROJECTION" };
            log_debug(&format!("[FreeCam]   {} x{}: {}", name, s.count, matrix_text(&s.m)));
        }
    }
}

/// Switches the camera on or off. On failure the text says why (shown in the live menu).
pub(crate) fn set_active(on: bool) -> Result<(), &'static str> {
    if !on {
        ACTIVE.store(false, Ordering::Relaxed);
        log_debug("[FreeCam] off");
        return Ok(());
    }
    dump_state();
    if !INSTALLED.load(Ordering::Relaxed) {
        return Err("FREE CAM: NOT READY YET");
    }
    if GAME_VIEW.lock().ok().and_then(|g| *g).is_none() {
        return Err("FREE CAM: NO CAMERA VIEW SEEN YET");
    }
    let Some(v0) = CUR_V0.lock().ok().and_then(|c| *c) else {
        return Err("FREE CAM: NO CAMERA MATRIX SEEN YET");
    };
    log_debug(&format!("[FreeCam] game camera matrix at switch-on: {}", matrix_text(&v0)));
    let up = world_up(&v0);
    let pose = start_pose(up);
    if let Ok(mut a) = ACT_V0.lock() {
        *a = Some(v0);
    }
    if let Ok(mut p) = POSE.lock() {
        *p = Some(pose);
    }
    LOG_BB_LEFT.store(3, Ordering::Relaxed);
    LOG_SCENERY_LEFT.store(2, Ordering::Relaxed);
    ACTIVE.store(true, Ordering::Relaxed);
    start_thread();
    log_debug(&format!(
        "[FreeCam] on: world up in camera space ({:.3}, {:.3}, {:.3}), pitch {:.1} deg, hand {}, left {}",
        up[0],
        up[1],
        up[2],
        pose.pitch.to_degrees(),
        pose.hand,
        pose.left
    ));
    Ok(())
}

fn start_thread() {
    if THREAD_STARTED.swap(true, Ordering::SeqCst) {
        return;
    }
    thread::spawn(|| unsafe {
        let mut last = Instant::now();
        let mut gone_since: Option<Instant> = None;
        loop {
            thread::sleep(Duration::from_millis(4));
            let now = Instant::now();
            let dt = now.duration_since(last).as_secs_f32().min(0.1);
            last = now;
            if !ACTIVE.load(Ordering::Relaxed) {
                gone_since = None;
                continue;
            }
            // Switched off when the race is no longer on screen (menus, results).
            if livemenu::race_on_screen() {
                gone_since = None;
            } else if gone_since.get_or_insert(now).elapsed().as_millis() > RACE_GONE_MS {
                ACTIVE.store(false, Ordering::Relaxed);
                log_debug("[FreeCam] off (the race is no longer on screen)");
                continue;
            }
            if !game_has_focus() {
                continue;
            }
            let down = |vk: c_int| (GetAsyncKeyState(vk) as u16 & 0x8000) != 0;
            let k = if down(VK_SHIFT) {
                FAST
            } else if down(VK_CONTROL) {
                SLOW
            } else {
                1.0
            };
            let step = MOVE_SPEED * k * dt;
            let turn = TURN_SPEED * if down(VK_SHIFT) { 2.0 } else { 1.0 } * dt;
            let axis = |plus: c_int, minus: c_int| (down(plus) as i32 - down(minus) as i32) as f32;
            let (fwd, side, rise) = (axis(VK_W, VK_S), axis(VK_D, VK_A), axis(VK_PRIOR, VK_NEXT));
            let (look_left, look_up) = (axis(VK_LEFT, VK_RIGHT), axis(VK_UP, VK_DOWN));
            if fwd == 0.0 && side == 0.0 && rise == 0.0 && look_left == 0.0 && look_up == 0.0 {
                continue;
            }
            if let Ok(mut guard) = POSE.lock() {
                if let Some(p) = guard.as_mut() {
                    p.yaw += p.left * look_left * turn;
                    p.pitch = (p.pitch + look_up * turn).clamp(-MAX_PITCH, MAX_PITCH);
                    let (f, r, _) = axes(p);
                    p.pos = add(p.pos, scale(f, fwd * step));
                    p.pos = add(p.pos, scale(r, side * step));
                    p.pos = add(p.pos, scale(p.up, rise * step));
                }
            }
        }
    });
}

/// The foreground window belongs to this process (the keys are global, so other programs must not move the camera).
pub(crate) unsafe fn game_has_focus() -> bool {
    let hwnd = GetForegroundWindow();
    if hwnd.is_null() {
        return false;
    }
    let mut pid = 0u32;
    GetWindowThreadProcessId(hwnd, &mut pid);
    pid == GetCurrentProcessId()
}

/// One line for the flight recorder report.
#[allow(dead_code)]
pub(crate) fn status_text() -> String {
    format!(
        "free camera active={} installed={} VIEW sets seen={} replaced={} culling tests skipped={}",
        is_active(),
        INSTALLED.load(Ordering::Relaxed),
        N_VIEWS.load(Ordering::Relaxed),
        N_REPLACED.load(Ordering::Relaxed),
        N_CULL_SKIPPED.load(Ordering::Relaxed)
    )
}

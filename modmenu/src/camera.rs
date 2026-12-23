//! CAMERA FOV: a wider horizontal field of view for the race cameras (OPTIONS -> DISPLAY).
//!
//! `Camera::SetFov (0x45C9B0, thiscall, ret 8)` takes the horizontal and the vertical view angle in radians. A vertical
//! angle of 0 means "derive it from the aspect ratio of the viewport", and every call of the game passes 0 there, so the
//! stock 80 degrees (`0x3FB2B8C7` = 1.3963 rad) are a horizontal angle. The angles become the frustum size
//! `2 * tan(angle / 2)` stored in the camera object (+0x50 / +0x54), and `0x45C540` derives the clip planes from it.
//!
//! Only the callers that belong to the race cameras are redirected here: the setup at the start of a race (`0x426D6E`,
//! `0x42741E`) and the camera controller code that re-applies the angle every frame (`0x401135`, `0x401208`,
//! `0x401314`). The 3D previews in the menus (50 and 70 degrees, `0x438E84` ...) keep the original angles.
//! With the value STOCK the hook forwards every call unchanged.
//!
//! Changing the value while a race is running (Live Menu, pause menu): the game only sets the angle when a camera is
//! set up (race start, camera change), nothing re-applies it every frame. So `tick` (called every HUD frame) notices a
//! new value and calls `Camera::SetFov` once on the live race camera, with the base angle that `hook_set_fov` saw last.
//! The camera controllers (`0x401170` setup, `0x401120` angle setter) are hooked too: mode 1 of the setup restores the
//! frustum from `controller+0x74`, which would bring the old angle back after a reset, so a stale controller gets its
//! own setter called once with the base angle kept at `controller+0xB8`.

use super::*;
use std::sync::atomic::AtomicU32;

/// Menu value (index into `FOV_STEPS_DEG`), saved as `cam_fov` in `bsr_mod.ini`.
pub(crate) static IN_GAME_CAM_FOV: AtomicI32 = AtomicI32::new(0);

/// Degrees added to the horizontal field of view for each menu value.
pub(crate) const FOV_STEPS_DEG: [f32; 7] = [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0];
pub(crate) const OPTION_COUNT: i32 = FOV_STEPS_DEG.len() as i32;

pub(crate) static LBL_CAM_FOV: &[u8] = b"CAMERA FOV\0";
pub(crate) static HLP_CAM_FOV: &[u8] = b"Wider field of view in the race cameras. STOCK is the original 80 degrees.\0";
static OPT_0: &[u8] = b"STOCK\0";
static OPT_1: &[u8] = b"+5 DEG\0";
static OPT_2: &[u8] = b"+10 DEG\0";
static OPT_3: &[u8] = b"+15 DEG\0";
static OPT_4: &[u8] = b"+20 DEG\0";
static OPT_5: &[u8] = b"+25 DEG\0";
static OPT_6: &[u8] = b"+30 DEG\0";
pub(crate) static mut OPTS_CAM_FOV: [*const c_char; 7] = [ptr::null(); 7];

pub(crate) unsafe fn init_options() {
    OPTS_CAM_FOV = [
        OPT_0.as_ptr() as *const c_char,
        OPT_1.as_ptr() as *const c_char,
        OPT_2.as_ptr() as *const c_char,
        OPT_3.as_ptr() as *const c_char,
        OPT_4.as_ptr() as *const c_char,
        OPT_5.as_ptr() as *const c_char,
        OPT_6.as_ptr() as *const c_char,
    ];
}

const VA_SET_FOV: usize = 0x0045_C9B0;
/// Calls of `Camera::SetFov` that belong to the race cameras (each is verified before it is patched).
const FOV_SITES: [usize; 5] = [0x0040_1135, 0x0040_1208, 0x0040_1314, 0x0042_6D6E, 0x0042_741E];
/// Plausible range of an incoming horizontal angle (radians); anything else is forwarded unchanged.
const H_RANGE: std::ops::Range<f32> = 0.2..2.6;
/// Upper limit of the widened angle (about 157 degrees) so that `tan(angle / 2)` stays finite.
const H_MAX: f32 = 2.75;

type SetFovFn = unsafe extern "fastcall" fn(usize, usize, f32, f32);

/// Camera controller: `+8` camera object, `+0xB8` base horizontal angle (radians, before the offset of this mod).
const VA_CTRL_UPDATE: usize = 0x0040_1170;
const VA_CTRL_SET_ANGLE: usize = 0x0040_1120;
/// Direct calls of the controller update, plus the `jmp 0x401170` of the thunk at `0x458070` (the per-frame path).
const CTRL_UPDATE_CALLS: [usize; 4] = [0x0042_CBB3, 0x0045_5084, 0x0045_805D, 0x0045_81B4];
const CTRL_UPDATE_JMP: usize = 0x0045_8073;
const CTRL_SLOTS: usize = 8;
const CAM_SLOTS: usize = 6;

type CtrlUpdateFn = unsafe extern "fastcall" fn(usize, usize);
type CtrlSetAngleFn = unsafe extern "fastcall" fn(usize, usize, f32);

const NO_PTR: AtomicUsize = AtomicUsize::new(0);
const NO_IDX: AtomicI32 = AtomicI32::new(0);
/// Controllers seen so far and the menu value each one was last set up with.
static CTRL_PTR: [AtomicUsize; CTRL_SLOTS] = [NO_PTR; CTRL_SLOTS];
static CTRL_IDX: [AtomicI32; CTRL_SLOTS] = [NO_IDX; CTRL_SLOTS];
static CTRL_NEXT: AtomicUsize = AtomicUsize::new(0);
/// Camera objects that went through `hook_set_fov` (the race cameras): only their controllers are refreshed.
static CAM_PTR: [AtomicUsize; CAM_SLOTS] = [NO_PTR; CAM_SLOTS];
static CAM_NEXT: AtomicUsize = AtomicUsize::new(0);
/// Base (unmodified) horizontal and vertical angle (f32 bits) last passed to `SetFov` for each camera.
const NO_BITS: AtomicU32 = AtomicU32::new(0);
static CAM_BASE_H: [AtomicU32; CAM_SLOTS] = [NO_BITS; CAM_SLOTS];
static CAM_BASE_V: [AtomicU32; CAM_SLOTS] = [NO_BITS; CAM_SLOTS];
/// Menu value the cameras were last set to (-1 = no camera set up yet).
static APPLIED_IDX: AtomicI32 = AtomicI32::new(-1);
static LIVE_LOGGED: AtomicU32 = AtomicU32::new(0);
static REFRESH_LOGGED: AtomicU32 = AtomicU32::new(0);

/// Remembers a camera and the base angles it was given; returns its slot.
fn note_camera(cam: usize, h: f32, v: f32) -> usize {
    let n = match CAM_PTR.iter().position(|c| c.load(Ordering::Relaxed) == cam) {
        Some(n) => n,
        None => {
            let n = CAM_NEXT.fetch_add(1, Ordering::Relaxed) % CAM_SLOTS;
            CAM_PTR[n].store(cam, Ordering::Relaxed);
            n
        }
    };
    if h.is_finite() && H_RANGE.contains(&h) {
        CAM_BASE_H[n].store(h.to_bits(), Ordering::Relaxed);
        CAM_BASE_V[n].store(v.to_bits(), Ordering::Relaxed);
    }
    n
}

fn is_race_camera(cam: usize) -> bool {
    cam != 0 && CAM_PTR.iter().any(|c| c.load(Ordering::Relaxed) == cam)
}

static LOGGED: AtomicU32 = AtomicU32::new(0);
const LOG_LIMIT: u32 = 6;

unsafe extern "fastcall" fn hook_set_fov(cam: usize, _edx: usize, h: f32, v: f32) {
    diag::enter(diag::H_CAMERA);
    note_camera(cam, h, v);
    let orig: SetFovFn = std::mem::transmute(VA_SET_FOV);
    let idx = IN_GAME_CAM_FOV.load(Ordering::Relaxed).clamp(0, OPTION_COUNT - 1) as usize;
    APPLIED_IDX.store(idx as i32, Ordering::Relaxed);
    let add = FOV_STEPS_DEG[idx].to_radians();
    if add <= 0.0 || !h.is_finite() || !H_RANGE.contains(&h) {
        orig(cam, 0, h, v);
        return;
    }
    let (h2, v2) = widen(h, v, add);
    if LOGGED.fetch_add(1, Ordering::Relaxed) < LOG_LIMIT {
        log_debug(&format!(
            "[Camera] FOV +{:.0} deg: camera=0x{:08X} h {:.1} -> {:.1} deg, v {:.3} -> {:.3}",
            FOV_STEPS_DEG[idx],
            cam,
            h.to_degrees(),
            h2.to_degrees(),
            v,
            v2
        ));
    }
    orig(cam, 0, h2, v2);
}

/// Horizontal angle plus `add`, and the vertical angle kept in proportion (the game passes 0 = derive from the aspect).
fn widen(h: f32, v: f32, add: f32) -> (f32, f32) {
    let h2 = (h + add).min(H_MAX);
    let v2 = if v.is_finite() && v > 0.0 {
        2.0 * ((v * 0.5).tan() * ((h2 * 0.5).tan() / (h * 0.5).tan())).atan()
    } else {
        v
    };
    (h2, v2)
}

/// Called every frame from the HUD hook (game thread, race running): applies a changed value to the live race camera.
pub(crate) unsafe fn tick() {
    let cur = IN_GAME_CAM_FOV.load(Ordering::Relaxed).clamp(0, OPTION_COUNT - 1);
    let applied = APPLIED_IDX.load(Ordering::Relaxed);
    if applied < 0 || applied == cur {
        return;
    }
    let Some(app) = safe_read_u32(VA_APP_GLOBAL) else { return };
    let cam = safe_read_u32(app as usize + 0x2D6B8).unwrap_or(0) as usize;
    let Some(slot) = CAM_PTR.iter().position(|c| c.load(Ordering::Relaxed) == cam && cam != 0) else { return };
    let h = f32::from_bits(CAM_BASE_H[slot].load(Ordering::Relaxed));
    let v = f32::from_bits(CAM_BASE_V[slot].load(Ordering::Relaxed));
    if !h.is_finite() || !H_RANGE.contains(&h) {
        return;
    }
    diag::enter(diag::H_CAMERA);
    let (h2, v2) = widen(h, v, FOV_STEPS_DEG[cur as usize].to_radians());
    let orig: SetFovFn = std::mem::transmute(VA_SET_FOV);
    orig(cam, 0, h2, v2);
    APPLIED_IDX.store(cur, Ordering::Relaxed);
    if LIVE_LOGGED.fetch_add(1, Ordering::Relaxed) < 16 {
        log_debug(&format!(
            "[Camera] FOV live: camera=0x{:08X} base {:.1} deg -> {:.1} deg (+{:.0})",
            cam,
            h.to_degrees(),
            h2.to_degrees(),
            FOV_STEPS_DEG[cur as usize]
        ));
    }
}

fn set_index(idx: i32) {
    let idx = idx.clamp(0, OPTION_COUNT - 1);
    if IN_GAME_CAM_FOV.swap(idx, Ordering::Relaxed) == idx {
        return;
    }
    // The DISPLAY menu rows follow this value through `sync_menu_spinner_values`; the cameras follow it through
    // `refresh_controller` on the next frame.
    save_mod_ini();
    log_debug(&format!("[Camera] CAMERA FOV set to +{:.0} deg from the live menu", FOV_STEPS_DEG[idx as usize]));
}

/// Live menu: one step towards a wider (`dir > 0`) or narrower view, clamped to the available values.
pub(crate) fn step(dir: i32) {
    set_index(IN_GAME_CAM_FOV.load(Ordering::Relaxed) + dir);
}

/// Live menu: back to the stock angle.
pub(crate) fn reset() {
    set_index(0);
}

/// Text of the live menu row, for example `< +15 DEG >`.
pub(crate) fn live_label() -> String {
    let idx = IN_GAME_CAM_FOV.load(Ordering::Relaxed).clamp(0, OPTION_COUNT - 1) as usize;
    if idx == 0 {
        "< STOCK >".to_string()
    } else {
        format!("< +{:.0} DEG >", FOV_STEPS_DEG[idx])
    }
}

/// Re-applies the angle of one camera controller when the menu value changed since it was set up.
unsafe fn refresh_controller(ctrl: usize) {
    if ctrl < 0x10000 {
        return;
    }
    let cur = IN_GAME_CAM_FOV.load(Ordering::Relaxed).clamp(0, OPTION_COUNT - 1);
    let Some(i) = CTRL_PTR.iter().position(|p| p.load(Ordering::Relaxed) == ctrl) else {
        // First sight of this controller: it was set up through `hook_set_fov` with the current value.
        let n = CTRL_NEXT.fetch_add(1, Ordering::Relaxed) % CTRL_SLOTS;
        CTRL_PTR[n].store(ctrl, Ordering::Relaxed);
        CTRL_IDX[n].store(cur, Ordering::Relaxed);
        return;
    };
    if CTRL_IDX[i].load(Ordering::Relaxed) == cur {
        return;
    }
    CTRL_IDX[i].store(cur, Ordering::Relaxed);
    let cam = safe_read_u32(ctrl + 8).unwrap_or(0) as usize;
    let base = safe_read_f32(ctrl + 0xB8).unwrap_or(0.0);
    if !is_race_camera(cam) || !base.is_finite() || !H_RANGE.contains(&base) {
        return;
    }
    let set_angle: CtrlSetAngleFn = std::mem::transmute(VA_CTRL_SET_ANGLE);
    set_angle(ctrl, 0, base);
    if REFRESH_LOGGED.fetch_add(1, Ordering::Relaxed) < 12 {
        log_debug(&format!(
            "[Camera] FOV refresh: controller=0x{:08X} camera=0x{:08X} base {:.1} deg, now +{:.0} deg",
            ctrl,
            cam,
            base.to_degrees(),
            FOV_STEPS_DEG[cur as usize]
        ));
    }
}

/// Replacement for the calls of the camera controller update (`0x401170`, thiscall, no arguments).
unsafe extern "fastcall" fn hook_ctrl_update(ctrl: usize, _edx: usize) {
    diag::enter(diag::H_CAMERA);
    refresh_controller(ctrl);
    let orig: CtrlUpdateFn = std::mem::transmute(VA_CTRL_UPDATE);
    orig(ctrl, 0);
}

/// True when `site` holds `E9 rel32` that jumps exactly to `target`.
unsafe fn site_jumps(site: usize, target: usize) -> bool {
    if IsBadReadPtr(site as *const c_void, 5) != 0 || *(site as *const u8) != 0xE9 {
        return false;
    }
    let rel = *((site + 1) as *const i32);
    (site as isize + 5 + rel as isize) as usize == target
}

/// Redirects the race-camera calls of `Camera::SetFov` to the hook. Called once from `install_early_hooks`.
pub(crate) unsafe fn install() {
    let mut patched = 0;
    for &site in &FOV_SITES {
        if site_calls(site, VA_SET_FOV) {
            patch_rel32(site, 0xE8, hook_set_fov as *const () as usize);
            patched += 1;
        }
    }
    log_debug(&format!("[Camera] CAMERA FOV hook installed on {} of {} call sites", patched, FOV_SITES.len()));

    let mut upd = 0;
    for &site in &CTRL_UPDATE_CALLS {
        if site_calls(site, VA_CTRL_UPDATE) {
            patch_rel32(site, 0xE8, hook_ctrl_update as *const () as usize);
            upd += 1;
        }
    }
    if site_jumps(CTRL_UPDATE_JMP, VA_CTRL_UPDATE) {
        patch_rel32(CTRL_UPDATE_JMP, 0xE9, hook_ctrl_update as *const () as usize);
        upd += 1;
    }
    log_debug(&format!("[Camera] camera controller update hooked on {} of {} sites", upd, CTRL_UPDATE_CALLS.len() + 1));
}

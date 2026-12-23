//! Live physics menu for the player's car (Insert + Numpad), drawn natively in Direct3D 7.
//!
//! Keys (never touch the arrow keys used for steering):
//!   Insert        open / close the menu
//!   Numpad 8 / 2  move up / down
//!   Numpad 4 / 6  decrease / increase the selected value
//!   Numpad 5      reset the selected value, or run the preset
//!
//! For keyboards without a Numpad the letters I K J L U do the same as Numpad 8 2 4 6 5 (only while the menu is open
//! and the game window has the focus). The Numpad keys stay as they were.
//!
//! The CAMERA FOV row is not a physics value: it is the saved display setting of `camera.rs`, so it works in every race
//! and stays after the game is closed.
//!
//! The old menu was a layered Win32 window. It is invisible in Direct3D 7 exclusive fullscreen, so the panel is now
//! drawn with the same primitives as the other HUD panels: coloured quads (`sectors::draw_tris`) and the game's own
//! HUD fonts. The panel is drawn from the minimap sprite hook once per frame. A frame that was drawn is also the proof
//! that a race is on screen: the keys are read only while frames are being drawn, so Numpad presses in the game menus
//! change nothing.
//!
//! Text rules (same as `hudlist.rs`): the engine draws text from the bottom of the glyph cell upwards. The HUD font
//! texture shows capital letters only, so every string is upper case. `Font::Layout` handles at most 50 glyphs per
//! call, so a string stays shorter than that.

use super::sectors::{app_font, draw_tris, push_quad, text_extent, Quad, APP_FONT_GREEN, APP_FONT_WHITE};
use super::*;
use std::sync::atomic::AtomicU32;

struct ToastState {
    text: String,
    until: Option<Instant>,
}
static TOAST: OnceLock<Mutex<ToastState>> = OnceLock::new();

fn toast_lock() -> &'static Mutex<ToastState> {
    TOAST.get_or_init(|| {
        Mutex::new(ToastState {
            text: String::new(),
            until: None,
        })
    })
}

/// Shows a one-line message next to the menu position for `ms` milliseconds.
fn show_toast(msg: &str, ms: u64) {
    if let Ok(mut t) = toast_lock().lock() {
        t.text = msg.to_string();
        t.until = Some(Instant::now() + Duration::from_millis(ms));
    }
}

fn active_toast() -> Option<String> {
    let t = toast_lock().lock().ok()?;
    match t.until {
        Some(u) if Instant::now() < u => Some(t.text.clone()),
        _ => None,
    }
}

/// `GetTickCount` of the last frame in which `draw_panel` ran (0 = never).
static LAST_DRAW_TICK: AtomicU32 = AtomicU32::new(0);
/// The "press Insert" hint is shown once per session, at the first race.
static HINT_SHOWN: AtomicBool = AtomicBool::new(false);

/// A frame was drawn less than this many milliseconds ago: a race is on screen.
const LIVE_WINDOW_MS: u32 = 500;
/// Index of the CAMERA FOV row (a display setting, kept outside `ModConfig`).
const ROW_FOV: usize = 8;
/// Letter keys that work like the Numpad keys while the menu is open: I = Num 8, K = Num 2, J = Num 4, L = Num 6, U = Num 5.
const VK_I: c_int = 0x49;
const VK_J: c_int = 0x4A;
const VK_K: c_int = 0x4B;
const VK_L: c_int = 0x4C;
const VK_U: c_int = 0x55;
/// Index of the FREE CAMERA row (on / off, see `freecam.rs`).
const ROW_FREECAM: usize = 11;
const ROW_SPEEDO: usize = 12;
const ROW_NITRO: usize = 13;
const ROW_SLIP: usize = 14;
const HINT_MS: u64 = 5000;

/// Longest values the rows can show. They keep the panel width constant while a value changes.
const WIDEST_VALUES: [&str; 4] = ["< SPORT (30/70) >", "< 25.0 M/S2 >", "< 2.50X >", "< +30 DEG >"];

pub(crate) fn race_on_screen() -> bool {
    let last = LAST_DRAW_TICK.load(Ordering::Relaxed);
    last != 0 && unsafe { GetTickCount() }.wrapping_sub(last) < LIVE_WINDOW_MS
}

/// Polls the keys and keeps the in-game menu rows in sync with the settings (`sync_menu_spinner_values`).
pub(crate) fn start_input_thread() {
    if THREAD_STARTED.swap(true, Ordering::SeqCst) {
        return;
    }
    thread::spawn(|| unsafe {
        // (key that is polled, key whose action it triggers): the Numpad keys, and the letters I K J L U for keyboards
        // without a Numpad (laptops). The letters only count while the game window has the focus.
        let keys: [(c_int, c_int); 11] = [
            (VK_INSERT, VK_INSERT),
            (VK_NUMPAD8, VK_NUMPAD8),
            (VK_NUMPAD2, VK_NUMPAD2),
            (VK_NUMPAD4, VK_NUMPAD4),
            (VK_NUMPAD6, VK_NUMPAD6),
            (VK_NUMPAD5, VK_NUMPAD5),
            (VK_I, VK_NUMPAD8),
            (VK_K, VK_NUMPAD2),
            (VK_J, VK_NUMPAD4),
            (VK_L, VK_NUMPAD6),
            (VK_U, VK_NUMPAD5),
        ];
        let mut prev = [false; 11];
        loop {
            let live = race_on_screen();
            if !live {
                MENU_OPEN.store(false, Ordering::Relaxed);
            }
            let focus = freecam::game_has_focus();
            for (i, &(poll, action)) in keys.iter().enumerate() {
                let down = (GetAsyncKeyState(poll) as u16 & 0x8000) != 0 && (poll == action || focus);
                if down && !prev[i] && live {
                    handle_key(action);
                }
                prev[i] = down;
            }
            sync_menu_spinner_values();
            thread::sleep(Duration::from_millis(30));
        }
    });
}

/// Applies one key press. The beep is played after the settings lock is released, because the physics thread reads
/// the same settings every step.
unsafe fn handle_key(vk: c_int) {
    let is_open = MENU_OPEN.load(Ordering::Relaxed);
    let (freq, ms) = if vk == VK_INSERT {
        MENU_OPEN.store(!is_open, Ordering::Relaxed);
        (if is_open { 520 } else { 880 }, 45)
    } else if is_open && matches!(vk, VK_NUMPAD4 | VK_NUMPAD5 | VK_NUMPAD6) && cfg_lock().lock().unwrap().selected == ROW_FOV {
        // The camera row is a saved display setting, so it is changed without holding the physics settings lock
        // (saving the ini file takes a moment and the physics thread reads those settings every step).
        match vk {
            VK_NUMPAD4 => {
                camera::step(-1);
                (480, 25)
            }
            VK_NUMPAD6 => {
                camera::step(1);
                (720, 25)
            }
            _ => {
                camera::reset();
                (900, 50)
            }
        }
    } else if is_open && matches!(vk, VK_NUMPAD4 | VK_NUMPAD5 | VK_NUMPAD6) && cfg_lock().lock().unwrap().selected == ROW_FREECAM {
        // Free camera: Num 6 on, Num 4 off, Num 5 toggles. The menu closes so that the hint line shows.
        let want = match vk {
            VK_NUMPAD4 => false,
            VK_NUMPAD6 => true,
            _ => !freecam::is_active(),
        };
        match freecam::set_active(want) {
            Ok(()) => {
                if want {
                    MENU_OPEN.store(false, Ordering::Relaxed);
                    show_toast("FREE CAM: WASD MOVE  ARROWS LOOK  PGUP/PGDN", 7000);
                }
                (if want { 720 } else { 480 }, 40)
            }
            Err(msg) => {
                MENU_OPEN.store(false, Ordering::Relaxed);
                show_toast(msg, 4000);
                (200, 80)
            }
        }
    } else if is_open && matches!(vk, VK_NUMPAD4 | VK_NUMPAD5 | VK_NUMPAD6) && matches!(cfg_lock().lock().unwrap().selected, ROW_SPEEDO | ROW_NITRO | ROW_SLIP) {
        let sel = cfg_lock().lock().unwrap().selected;
        let on = arcade::toggle(sel);
        (if on { 720 } else { 480 }, 30)
    } else if is_open {
        let mut c = cfg_lock().lock().unwrap();
        match vk {
            VK_NUMPAD8 => {
                c.selected = (c.selected + MENU_ITEMS - 1) % MENU_ITEMS;
                (620, 25)
            }
            VK_NUMPAD2 => {
                c.selected = (c.selected + 1) % MENU_ITEMS;
                (560, 25)
            }
            VK_NUMPAD4 => {
                adjust_selected(&mut c, -1.0);
                (480, 25)
            }
            VK_NUMPAD6 => {
                adjust_selected(&mut c, 1.0);
                (720, 25)
            }
            VK_NUMPAD5 => {
                activate_selected(&mut c);
                (900, 50)
            }
            _ => return,
        }
    } else {
        return;
    };
    Beep(freq, ms);
}

/// Label, value and "differs from stock" flag of every row.
fn menu_rows(c: &ModConfig) -> [(String, String, bool); MENU_ITEMS] {
    let changed = |v: f64| (v - 1.0).abs() > 0.01;
    [
        ("ENGINE TORQUE".into(), format!("< {:.2}X >", c.torque_mul), changed(c.torque_mul)),
        ("MAX RPM".into(), format!("< {:.2}X >", c.rpm_mul), changed(c.rpm_mul)),
        (
            "GRAVITY".into(),
            if c.gravity <= 0.01 { "< STOCK >".into() } else { format!("< {:.1} M/S2 >", c.gravity) },
            c.gravity > 0.01,
        ),
        ("DRIVETRAIN".into(), format!("< {} >", drive_label(c.drive_mode).to_uppercase()), c.drive_mode != 0),
        ("FRONT GRIP".into(), format!("< {:.2}X >", c.front_grip), changed(c.front_grip)),
        ("REAR GRIP".into(), format!("< {:.2}X >", c.rear_grip), changed(c.rear_grip)),
        ("STEERING".into(), format!("< {:.2}X >", c.steer_mul), changed(c.steer_mul)),
        ("BRAKES".into(), format!("< {:.2}X >", c.brake_mul), changed(c.brake_mul)),
        ("CAMERA FOV".into(), camera::live_label(), camera::IN_GAME_CAM_FOV.load(Ordering::Relaxed) != 0),
        ("PRESET: DRIFT".into(), "NUM 5".into(), false),
        ("RESET PHYSICS".into(), "NUM 5".into(), false),
        (
            "FREE CAMERA".into(),
            if freecam::is_active() { "< ON >".into() } else { "< OFF >".into() },
            freecam::is_active(),
        ),
        (
            "SPEEDOMETER".into(),
            if arcade::SPEEDO_ON.load(Ordering::Relaxed) { "< ON >".into() } else { "< OFF >".into() },
            arcade::SPEEDO_ON.load(Ordering::Relaxed),
        ),
        (
            "NITRO (LSHIFT)".into(),
            if arcade::NITRO_ON.load(Ordering::Relaxed) { "< ON >".into() } else { "< OFF >".into() },
            arcade::NITRO_ON.load(Ordering::Relaxed),
        ),
        (
            "SLIPSTREAM".into(),
            if arcade::SLIP_ON.load(Ordering::Relaxed) { "< ON >".into() } else { "< OFF >".into() },
            arcade::SLIP_ON.load(Ordering::Relaxed),
        ),
    ]
}

/// Draws the panel (menu open) or the hint line (just after the first race start). Called once per frame.
pub(crate) unsafe fn draw_panel(renderer: usize) {
    if renderer < 0x10000 {
        return;
    }
    LAST_DRAW_TICK.store(GetTickCount().max(1), Ordering::Relaxed);
    if !HINT_SHOWN.swap(true, Ordering::Relaxed) {
        show_toast("LIVE MOD MENU: PRESS INSERT", HINT_MS);
    }
    let menu_open = MENU_OPEN.load(Ordering::Relaxed);
    let toast = if menu_open { None } else { active_toast() };
    if !menu_open && toast.is_none() {
        return;
    }
    let Some(app) = safe_read_u32(0x004E_827C).map(|v| v as usize) else { return };
    if app < 0x10000 {
        return;
    }
    let white = app_font(app, APP_FONT_WHITE);
    let green = app_font(app, APP_FONT_GREEN);
    if white == 0 || green == 0 {
        return;
    }
    let rw = *((renderer + 0x0C) as *const i32) as f32;
    let rh = *((renderer + 0x10) as *const i32) as f32;
    let s = current_ui_scale();
    let vw = rw / s;
    let vh = rh / s;
    let h = {
        let h = text_extent(white, "0").1 as f32;
        if (6.0..=64.0).contains(&h) { h } else { 16.0 }
    };
    let width_of = |font: usize, t: &str| text_extent(font, t).0 as f32;
    let pad = 8.0f32;
    let row_h = h + 5.0;

    // Lines are numbered from the top: 0 = title, 1..=MENU_ITEMS = rows, then the help lines.
    let title = "LIVE MOD MENU (INSERT)";
    let help = ["NUM 8/2 OR I/K: SELECT   NUM 4/6 OR J/L: CHANGE", "NUM 5 OR U: RESET OR PRESET   INSERT: CLOSE"];
    let c = *cfg_lock().lock().unwrap();
    let rows = menu_rows(&c);

    let (panel_w, panel_h) = if let Some(msg) = &toast {
        (width_of(green, msg) + pad * 2.0, pad * 2.0 + row_h)
    } else {
        let label_w = rows.iter().map(|r| width_of(white, &r.0)).fold(0.0f32, f32::max);
        let value_w = rows
            .iter()
            .map(|r| width_of(white, &r.1))
            .chain(WIDEST_VALUES.iter().map(|v| width_of(white, v)))
            .fold(0.0f32, f32::max);
        let inner = (label_w + 24.0 + value_w)
            .max(width_of(white, title))
            .max(width_of(white, help[0]))
            .max(width_of(white, help[1]));
        let lines = 1 + MENU_ITEMS + help.len();
        (inner + pad * 2.0, pad * 2.0 + lines as f32 * row_h + 4.0)
    };
    let panel_w = panel_w.min(vw * 0.6);
    let x1 = vw - 12.0;
    let x0 = x1 - panel_w;
    let top = (vh * 0.5 + panel_h * 0.5).min(vh - 40.0);
    let bottom = top - panel_h;
    // Baseline (bottom of the glyph cells) of line `k`; the help lines sit 4 units lower than the rows.
    let baseline = |k: usize| {
        let extra = if toast.is_none() && k > MENU_ITEMS { 4.0 } else { 0.0 };
        top - pad - h - k as f32 * row_h - extra
    };

    let px = |x: f32| x * s;
    let py = |y: f32| rh - y * s;
    let mut verts: Vec<D3dTlVertex> = Vec::with_capacity(48);
    let mut quad = |xa: f32, ya: f32, xb: f32, yb: f32, argb: u32| {
        push_quad(&mut verts, Quad { x0: px(xa), y0: py(ya), x1: px(xb), y1: py(yb), argb });
    };
    quad(x0, top, x1, bottom, 0xB010_1018);
    let edge = 1.5f32;
    let border = 0xFF3B_9EFF;
    quad(x0, top, x1, top - edge, border);
    quad(x0, bottom + edge, x1, bottom, border);
    quad(x0, top, x0 + edge, bottom, border);
    quad(x1 - edge, top, x1, bottom, border);
    if toast.is_none() {
        let y = baseline(1 + c.selected.min(MENU_ITEMS - 1));
        quad(x0 + 3.0, y + h + 3.0, x1 - 3.0, y - 3.0, 0xC02A_4A76);
        quad(x0 + 3.0, y + h + 3.0, x0 + 6.0, y - 3.0, 0xFF5F_C3FF);
    }
    draw_tris(renderer, &verts);

    let draw_txt: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    let text = |font: usize, x: f32, y: f32, msg: &str| {
        if let Ok(cs) = CString::new(msg) {
            draw_txt(font, 0, renderer, x.round() as i32, y.round() as i32, cs.as_ptr());
        }
    };
    let left = x0 + pad;
    let right = x1 - pad;
    if let Some(msg) = &toast {
        text(green, left, baseline(0), msg);
        return;
    }
    text(white, left, baseline(0), title);
    for (i, (label, value, modified)) in rows.iter().enumerate() {
        let y = baseline(1 + i);
        text(if i == c.selected { green } else { white }, left, y, label);
        text(if *modified { green } else { white }, right - width_of(white, value), y, value);
    }
    for (j, line) in help.iter().enumerate() {
        text(white, left, baseline(1 + MENU_ITEMS + j), line);
    }
}

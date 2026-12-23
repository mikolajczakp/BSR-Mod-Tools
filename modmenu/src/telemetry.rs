//! LAP DELTA: the time difference to the best lap of the session, updated at every gate (bottom left of the screen).
//!
//! The race clock of every gate crossing comes from the `GameApp::TriggerEvent` hook (`hook_cp_event`): type 1 = gate
//! `idx` crossed (gate 0 is the start/finish line), type 2 = the car skipped a gate, type 0 = lap completed (same clock
//! value as the type 1 event of gate 0). A lap starts at a type 0 event, so the partial first lap from the grid never
//! counts. A lap is a candidate for the best lap only when no gate was skipped and the same gates were crossed as in the
//! best lap. The delta shown after a gate is `time since the lap start - time of the best lap at the same gate`
//! (green = faster, orange = slower); after the finish line it is the result of the lap against the previous best.
//!
//! The panel is drawn from the minimap sprite hook, like `livemenu.rs`. Text rules are the same as there: capital letters,
//! digits and `+ - . :` only, drawn from the bottom of the glyph cell upwards.

use super::sectors::{app_font, draw_tris, push_quad, text_extent, Quad, APP_FONT_GREEN, APP_FONT_WHITE};
use super::*;

/// 0 = OFF, 1 = ON (saved as `lap_delta` in `bsr_mod.ini`).
pub(crate) static IN_GAME_LAP_DELTA: AtomicI32 = AtomicI32::new(0);

pub(crate) static LBL_LAP_DELTA: &[u8] = b"LAP DELTA\0";
pub(crate) static HLP_LAP_DELTA: &[u8] =
    b"\nShows the time difference to your best lap at every gate (bottom left of the screen).\0";
static OPT_0: &[u8] = b"OFF\0";
static OPT_1: &[u8] = b"ON\0";
pub(crate) static mut OPTS_LAP_DELTA: [*const c_char; 2] = [ptr::null(); 2];

pub(crate) unsafe fn init_options() {
    OPTS_LAP_DELTA = [OPT_0.as_ptr() as *const c_char, OPT_1.as_ptr() as *const c_char];
}

/// `GameApp` slot of the orange `font_laptimes75` font.
const APP_FONT_ORANGE: usize = 0x50370;
const MAX_GATES: usize = 32;
/// Bottom edge of the panel above the bottom of the screen, in virtual (UI scaled) units. The stock speedometer sits
/// below this line.
const PANEL_BOTTOM: f32 = 170.0;
const PANEL_LEFT: f32 = 12.0;

struct State {
    race: usize,
    last_elapsed: f32,
    /// Race clock of the last lap start (a type 0 event); `None` until the first crossing of the line.
    lap_start: Option<f32>,
    /// False when a gate of the running lap was skipped.
    lap_valid: bool,
    /// Time of each gate of the running lap, relative to the lap start (NaN = not crossed yet).
    cur: [f32; MAX_GATES],
    best: Option<[f32; MAX_GATES]>,
    best_time: f32,
    last_time: Option<f32>,
    /// Last delta shown and whether it is the result of a whole lap.
    delta: Option<(f32, bool)>,
}

impl State {
    fn new() -> Self {
        Self {
            race: 0,
            last_elapsed: 0.0,
            lap_start: None,
            lap_valid: false,
            cur: [f32::NAN; MAX_GATES],
            best: None,
            best_time: f32::MAX,
            last_time: None,
            delta: None,
        }
    }

    fn crossed(arr: &[f32; MAX_GATES]) -> usize {
        arr.iter().filter(|v| v.is_finite()).count()
    }
}

static STATE: OnceLock<Mutex<State>> = OnceLock::new();

fn state() -> &'static Mutex<State> {
    STATE.get_or_init(|| Mutex::new(State::new()))
}

/// Feed of `hook_cp_event`: only the events of the player's own car count.
pub(crate) fn on_event(ev: u32, player: usize, idx: u32, t: f32) {
    let p1 = PLAYER1_OBJ.load(Ordering::Relaxed);
    if p1 == 0 || player != p1 || !t.is_finite() {
        return;
    }
    let Ok(mut st) = state().lock() else { return };
    let idx = idx as usize;
    match ev {
        1 => {
            if (1..MAX_GATES).contains(&idx) {
                if let Some(start) = st.lap_start {
                    let rel = t - start;
                    st.cur[idx] = rel;
                    if let Some(best) = st.best {
                        if best[idx].is_finite() {
                            st.delta = Some((rel - best[idx], false));
                        }
                    }
                }
            }
        }
        2 => st.lap_valid = false,
        0 => {
            if let Some(start) = st.lap_start {
                let lap = t - start;
                let gates = State::crossed(&st.cur);
                let same_gates = st.best.map_or(true, |b| State::crossed(&b) == gates);
                if st.lap_valid && gates >= 1 && same_gates && lap > 3.0 {
                    st.last_time = Some(lap);
                    if st.best.is_some() {
                        st.delta = Some((lap - st.best_time, true));
                    }
                    if st.best.is_none() || lap < st.best_time {
                        st.best = Some(st.cur);
                        st.best_time = lap;
                    }
                }
            }
            st.lap_start = Some(t);
            st.lap_valid = true;
            st.cur = [f32::NAN; MAX_GATES];
        }
        _ => {}
    }
}

/// Once per frame (HUD draw, race running): a new race forgets everything, a restart only the running lap.
pub(crate) unsafe fn tick(race: usize) {
    let Some(cp_mgr) = safe_read_u32(race + 0x6FC).map(|v| v as usize) else { return };
    let Some(elapsed) = safe_read_f32(cp_mgr + 0x04) else { return };
    if cp_mgr < 0x10000 || !elapsed.is_finite() {
        return;
    }
    let Ok(mut st) = state().lock() else { return };
    if st.race != race {
        *st = State::new();
        st.race = race;
    } else if elapsed + 1.0 < st.last_elapsed {
        st.lap_start = None;
        st.lap_valid = false;
        st.cur = [f32::NAN; MAX_GATES];
        st.delta = None;
    }
    st.last_elapsed = elapsed;
}

fn fmt_time(t: Option<f32>) -> String {
    match t {
        Some(t) if t.is_finite() && t >= 0.0 => {
            if t >= 60.0 {
                format!("{}:{:06.3}", (t / 60.0) as u32, t % 60.0)
            } else {
                format!("{:.3}", t)
            }
        }
        _ => "--".to_string(),
    }
}

/// Draws the panel (when LAP DELTA is ON). Called once per frame from the minimap sprite hook.
pub(crate) unsafe fn draw_panel(renderer: usize) {
    if IN_GAME_LAP_DELTA.load(Ordering::Relaxed) == 0 || renderer < 0x10000 {
        return;
    }
    let Some(app) = safe_read_u32(0x004E_827C).map(|v| v as usize) else { return };
    if app < 0x10000 {
        return;
    }
    let white = app_font(app, APP_FONT_WHITE);
    let green = app_font(app, APP_FONT_GREEN);
    let orange = app_font(app, APP_FONT_ORANGE);
    if white == 0 || green == 0 || orange == 0 {
        return;
    }
    let (delta, last, best) = if let Some(times)=crate::records::session(){times}else{
        let Ok(st) = state().lock() else { return };
        (st.delta, st.last_time, st.best.map(|_| st.best_time))
    };

    let (line1, font1) = match delta {
        Some((d, lap)) => {
            let d = d.clamp(-99.99, 99.99);
            let font = if d < -0.0005 {
                green
            } else if d > 0.0005 {
                orange
            } else {
                white
            };
            (format!("{} {:+.2}", if lap { "LAP" } else { "DELTA" }, d), font)
        }
        None => ("DELTA --".to_string(), white),
    };
    let line2 = format!("LAST {}  BEST {}", fmt_time(last), fmt_time(best));

    let rw = *((renderer + 0x0C) as *const i32) as f32;
    let rh = *((renderer + 0x10) as *const i32) as f32;
    let s = current_ui_scale();
    let h = {
        let h = text_extent(white, "0").1 as f32;
        if (6.0..=64.0).contains(&h) { h } else { 16.0 }
    };
    let width_of = |font: usize, t: &str| text_extent(font, t).0 as f32;
    let pad = 6.0f32;
    let row_h = h + 5.0;
    let w = width_of(font1, &line1).max(width_of(white, &line2)).max(width_of(white, "LAST 0:00.000  BEST 0:00.000"));
    let x0 = PANEL_LEFT;
    let x1 = x0 + w + pad * 2.0;
    let bottom = PANEL_BOTTOM;
    let top = bottom + pad * 2.0 + row_h * 2.0 - 5.0;

    let px = |x: f32| x * s;
    let py = |y: f32| rh - y * s;
    let _ = rw;
    let mut verts: Vec<D3dTlVertex> = Vec::with_capacity(12);
    push_quad(&mut verts, Quad { x0: px(x0), y0: py(top), x1: px(x1), y1: py(bottom), argb: 0xA010_1018 });
    draw_tris(renderer, &verts);

    let draw_txt: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    let text = |font: usize, y: f32, msg: &str| {
        if let Ok(cs) = CString::new(msg) {
            draw_txt(font, 0, renderer, (x0 + pad).round() as i32, y.round() as i32, cs.as_ptr());
        }
    };
    text(font1, top - pad - h, &line1);
    text(white, top - pad - h - row_h, &line2);
}

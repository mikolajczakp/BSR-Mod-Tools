//! ROADMAP-04: Digital KM/H speedometer, NITRO / BOOST (Left Shift), and SLIPSTREAM drafting.
//! Speedometer is read-only HUD; Nitro and Slipstream default to OFF until enabled in Live Mod Menu (Insert).
use super::sectors::{app_font, draw_tris, push_quad, text_extent, Quad, APP_FONT_GREEN, APP_FONT_WHITE};
use super::*;

pub(crate) static SPEEDO_ON: AtomicBool = AtomicBool::new(true);
pub(crate) static NITRO_ON: AtomicBool = AtomicBool::new(false);
pub(crate) static SLIP_ON: AtomicBool = AtomicBool::new(false);

const VK_LSHIFT: c_int = 0xA0;
const NITRO_DRAIN_PER_SEC: f32 = 1.0 / 3.2;
const NITRO_REFILL_PER_SEC: f32 = 1.0 / 12.0;
const NITRO_TORQUE_MUL: f64 = 1.40;
const NITRO_RPM_MUL: f64 = 1.20;
const SLIP_TORQUE_MAX: f64 = 0.18;
const SLIP_RPM_MAX: f64 = 0.10;

struct ArcadeState {
    race: usize,
    last_tick: u32,
    last_pos: Option<[f32; 3]>,
    dir: [f32; 2],
    speed_ms: f32,
    nitro: f32,
    boosting: bool,
    slip: f32,
}

impl Default for ArcadeState {
    fn default() -> Self {
        Self {
            race: 0,
            last_tick: 0,
            last_pos: None,
            dir: [1.0, 0.0],
            speed_ms: 0.0,
            nitro: 1.0,
            boosting: false,
            slip: 0.0,
        }
    }
}

static STATE: OnceLock<Mutex<ArcadeState>> = OnceLock::new();

fn state() -> &'static Mutex<ArcadeState> {
    STATE.get_or_init(|| Mutex::new(ArcadeState::default()))
}

pub(crate) fn toggle(row: usize) -> bool {
    match row {
        12 => {
            let v = !SPEEDO_ON.load(Ordering::Relaxed);
            SPEEDO_ON.store(v, Ordering::Relaxed);
            v
        }
        13 => {
            let v = !NITRO_ON.load(Ordering::Relaxed);
            NITRO_ON.store(v, Ordering::Relaxed);
            if !v {
                if let Ok(mut s) = state().lock() {
                    s.boosting = false;
                }
            }
            v
        }
        14 => {
            let v = !SLIP_ON.load(Ordering::Relaxed);
            SLIP_ON.store(v, Ordering::Relaxed);
            if !v {
                if let Ok(mut s) = state().lock() {
                    s.slip = 0.0;
                }
            }
            v
        }
        _ => false,
    }
}

fn slipstream_factor(me: [f32; 3], fwd: [f32; 2], speed: f32, others: &[[f32; 3]]) -> f32 {
    if speed < 4.0 {
        return 0.0;
    }
    let right = [fwd[1], -fwd[0]];
    let mut best = 0.0f32;
    for &p in others {
        if (p[2] - me[2]).abs() > 0.7 {
            continue;
        }
        let dx = p[0] - me[0];
        let dy = p[1] - me[1];
        let ahead = dx * fwd[0] + dy * fwd[1];
        let lateral = (dx * right[0] + dy * right[1]).abs();
        if (1.4..=9.0).contains(&ahead) && lateral < 1.15 {
            let dist_f = 1.0 - (ahead - 1.4) / 7.6;
            let lat_f = 1.0 - lateral / 1.15;
            best = best.max(dist_f * lat_f);
        }
    }
    best.clamp(0.0, 1.0)
}

/// Returns `(torque_mul, rpm_mul)` for the player car only.
pub(crate) fn multipliers() -> (f64, f64) {
    let nitro_on = NITRO_ON.load(Ordering::Relaxed);
    let slip_on = SLIP_ON.load(Ordering::Relaxed);
    if !nitro_on && !slip_on {
        return (1.0, 1.0);
    }
    let Ok(s) = state().try_lock() else {
        return (1.0, 1.0);
    };
    let mut tq = 1.0;
    let mut rpm = 1.0;
    if nitro_on && s.boosting && s.nitro > 0.02 {
        tq *= NITRO_TORQUE_MUL;
        rpm *= NITRO_RPM_MUL;
    }
    if slip_on && s.slip > 0.01 {
        let f = s.slip as f64;
        tq *= 1.0 + SLIP_TORQUE_MAX * f;
        rpm *= 1.0 + SLIP_RPM_MAX * f;
    }
    (tq, rpm)
}

unsafe fn step_state(now: u32, race: usize) -> Option<(f32, f32, bool, f32)> {
    let human = diagrec::solo_player().unwrap_or_else(|| PLAYER1_OBJ.load(Ordering::Relaxed));
    let pos = diagrec::car_pos(human).map(|(x, y, z)| [x, y, z])?;

    let mut others = Vec::new();
    if SLIP_ON.load(Ordering::Relaxed) && race >= 0x10000 {
        if let Some(cp) = safe_read_u32(race + 0x6FC).map(|v| v as usize) {
            if cp >= 0x10000 {
                for (_, p) in cp_roster(cp) {
                    if p != human {
                        if let Some((x, y, z)) = diagrec::car_pos(p) {
                            others.push([x, y, z]);
                        }
                    }
                }
            }
        }
    }

    let key_held = NITRO_ON.load(Ordering::Relaxed) && (GetAsyncKeyState(VK_LSHIFT) as u16 & 0x8000) != 0;

    let mut s = state().lock().ok()?;
    if s.race != race || s.last_tick == 0 {
        *s = ArcadeState {
            race,
            last_tick: now,
            last_pos: Some(pos),
            ..ArcadeState::default()
        };
        return Some((0.0, s.nitro, false, 0.0));
    }
    let dt = (now.wrapping_sub(s.last_tick) as f32 * 0.001).clamp(0.0, 0.25);
    s.last_tick = now;

    if let Some(prev) = s.last_pos {
        if dt >= 0.01 {
            let dx = pos[0] - prev[0];
            let dy = pos[1] - prev[1];
            let dist = dx.hypot(dy);
            let inst = dist / dt;
            if inst < 45.0 {
                s.speed_ms = s.speed_ms * 0.72 + inst * 0.28;
                if dist > 0.03 {
                    s.dir = [dx / dist, dy / dist];
                }
            } else {
                // Teleport / restart
                s.speed_ms = 0.0;
                s.nitro = 1.0;
                s.slip = 0.0;
            }
        }
    }
    s.last_pos = Some(pos);

    if SLIP_ON.load(Ordering::Relaxed) {
        let target = slipstream_factor(pos, s.dir, s.speed_ms, &others);
        s.slip = s.slip * 0.85 + target * 0.15;
    } else {
        s.slip = 0.0;
    }

    if NITRO_ON.load(Ordering::Relaxed) {
        if key_held && s.nitro > 0.02 && s.speed_ms > 0.5 {
            s.boosting = true;
            s.nitro = (s.nitro - NITRO_DRAIN_PER_SEC * dt).max(0.0);
        } else {
            s.boosting = false;
            let bonus = 1.0 + 1.5 * s.slip;
            s.nitro = (s.nitro + NITRO_REFILL_PER_SEC * bonus * dt).min(1.0);
        }
    } else {
        s.boosting = false;
    }

    Some((s.speed_ms, s.nitro, s.boosting, s.slip))
}

pub(crate) unsafe fn draw_hud(renderer: usize) {
    if renderer < 0x10000 {
        return;
    }
    let show_speedo = SPEEDO_ON.load(Ordering::Relaxed);
    let show_nitro = NITRO_ON.load(Ordering::Relaxed);
    let show_slip = SLIP_ON.load(Ordering::Relaxed);
    if !show_speedo && !show_nitro && !show_slip {
        return;
    }
    let race = CURRENT_RACE_PTR.load(Ordering::Relaxed);
    let now = GetTickCount();
    let Some((speed_ms, nitro, boosting, slip)) = step_state(now, race) else {
        return;
    };
    if !show_speedo && !show_nitro {
        return;
    }
    let Some(app) = safe_read_u32(0x004E_827C).map(|v| v as usize) else {
        return;
    };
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
    if rw < 100.0 || rh < 100.0 {
        return;
    }
    let s = current_ui_scale();
    let vw = rw / s;
    let h = (text_extent(white, "0").1 as f32).clamp(12.0, 32.0);
    let pad = 6.0f32;
    let bar_h = if show_nitro { 7.0 } else { 0.0 };
    let kmh = (speed_ms * 3.6).round().clamp(0.0, 999.0) as u32;
    let msg = if boosting {
        format!("{kmh:3} KM/H  BOOST")
    } else if show_slip && slip > 0.25 {
        format!("{kmh:3} KM/H  SLIP")
    } else {
        format!("{kmh:3} KM/H")
    };
    let box_w = text_extent(white, "000 KM/H  BOOST").0.max(120) as f32 + pad * 2.0;
    let box_h = (if show_speedo { h + pad * 2.0 } else { pad }) + (if show_nitro { bar_h + pad } else { 0.0 });
    let x0 = (vw - box_w) * 0.5;
    let x1 = x0 + box_w;
    let bottom = 14.0f32;
    let top = bottom + box_h;

    let mut verts = Vec::with_capacity(24);
    let px = |x: f32| x * s;
    let py = |y: f32| rh - y * s;
    push_quad(&mut verts, Quad { x0: px(x0), y0: py(top), x1: px(x1), y1: py(bottom), argb: 0xB010_141C });
    if show_nitro {
        let bx0 = x0 + pad;
        let bx1 = x1 - pad;
        let by0 = bottom + pad;
        let by1 = by0 + bar_h;
        push_quad(&mut verts, Quad { x0: px(bx0), y0: py(by1), x1: px(bx1), y1: py(by0), argb: 0xC02A_3240 });
        let fill = bx0 + (bx1 - bx0) * nitro.clamp(0.0, 1.0);
        let col = if boosting {
            0xFF38_D8FF
        } else if nitro > 0.25 {
            0xFF42_C46E
        } else {
            0xFFE0_7A38
        };
        if fill > bx0 + 0.5 {
            push_quad(&mut verts, Quad { x0: px(bx0), y0: py(by1), x1: px(fill), y1: py(by0), argb: col });
        }
    }
    draw_tris(renderer, &verts);

    if show_speedo {
        let font = if boosting || (show_slip && slip > 0.25) { green } else { white };
        let draw_txt: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
        if let Ok(cs) = CString::new(msg) {
            draw_txt(font, 0, renderer, (x0 + pad).round() as i32, (top - pad - h).round() as i32, cs.as_ptr());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn slipstream_geometry() {
        assert_eq!(slipstream_factor([0., 0., 0.], [1., 0.], 2.0, &[[3., 0., 0.]]), 0.0);
        assert!(slipstream_factor([0., 0., 0.], [1., 0.], 8.0, &[[3., 0., 0.]]) > 0.7);
        assert_eq!(slipstream_factor([0., 0., 0.], [1., 0.], 8.0, &[[3., 2.0, 0.]]), 0.0);
        assert_eq!(slipstream_factor([0., 0., 0.], [1., 0.], 8.0, &[[-3., 0., 0.]]), 0.0);
        assert_eq!(slipstream_factor([0., 0., 0.], [1., 0.], 8.0, &[[3., 0., 2.0]]), 0.0);
    }

    #[test]
    fn boost_multipliers_default_off() {
        SPEEDO_ON.store(true, Ordering::Relaxed);
        NITRO_ON.store(false, Ordering::Relaxed);
        SLIP_ON.store(false, Ordering::Relaxed);
        assert_eq!(multipliers(), (1.0, 1.0));
    }
}

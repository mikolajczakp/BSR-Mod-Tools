//! Flight recorder for the steering of the MIRROR mode (and for any other physics question).
//!
//! It answers in one test what the earlier ones could not: where does the steering enter the physics, does the physics
//! react to the changed value, and which way does the car really turn.
//!
//! * **Physics calls.** Every `bamms_CallModel` call is counted per (model, mode, data pointer). For the player's model
//!   (2) a copy of the model data is taken about every 40 ms before the mod changes anything (`pre`) and after the call
//!   (`post`).
//! * **Variable names.** In small steps (a few hundred per call, so the game never stalls) every upper-case token of
//!   `bamms_orig.dll` is offered to the library's own `GetVarIndex`; the ones it knows give a map `index -> name`.
//! * **Recorder thread** (every 50 ms while a race is on screen): the arrow keys, the mirror state, the player's position
//!   (`Player+0x34 -> Car+0xE0`), the course angle and the yaw rate derived from it, and the newest snapshot. For each
//!   (mirror off/on) x (no key / LEFT / RIGHT) it sums every variable of `pre` and `post`.
//! * **Output.** `bsr_mirror_trace.csv` (10 samples a second, started fresh with the game) and `bsr_mirror_report.txt`,
//!   rewritten every 8 seconds and when the race ends: counters of every hook, the call table, the measured yaw per key,
//!   a verdict on the steering, and the variables that differ most between LEFT and RIGHT (with names).

use super::*;
use std::fmt::Write as _;
use std::sync::atomic::AtomicU32;

const SNAP_N: usize = 2800;
/// Snapshots are copied in pieces of this many doubles, so a model data block shorter than `SNAP_N` is still read.
const CHUNK: usize = 512;
/// Key classes: 0 = neither, 1 = LEFT only, 2 = RIGHT only.
const CLASSES: usize = 3;
const SAMPLE_MS: u64 = 50;
const SNAP_EVERY_MS: u32 = 40;
const REPORT_EVERY_MS: u32 = 8000;
const NAMES_PER_CALL: usize = 300;
const TRACE_FILE: &str = "bsr_mirror_trace.csv";
const REPORT_FILE: &str = "bsr_mirror_report.txt";
const TRACE_HEADER: &str = "t_ms,session,mirror,applied,L,R,U,D,steer_pre,ang_pre,thr_pre,brk_pre,steer_post,ang_post,x,y,speed,yaw_rate\n";

struct Snap {
    pre: Vec<f64>,
    post: Vec<f64>,
    seq: u32,
    ready: bool,
    applied: bool,
}

struct NameJob {
    tokens: Vec<[u8; 16]>,
    cursor: usize,
    started: Instant,
}

static SNAP: OnceLock<Mutex<Snap>> = OnceLock::new();
static LAST_SNAP_TICK: AtomicU32 = AtomicU32::new(0);
static CALL_TABLE: OnceLock<Mutex<Vec<(usize, usize, usize, u32)>>> = OnceLock::new();
static NAMES: OnceLock<Mutex<HashMap<usize, String>>> = OnceLock::new();
/// 0 = not started, 1 = running, 2 = done.
static NAME_STATE: AtomicU32 = AtomicU32::new(0);
static NAME_JOB: Mutex<Option<NameJob>> = Mutex::new(None);
/// 1-based indices asked by exact name: STEER, ANG_WHEEL, THROTTLE, BRAKE (0 = unknown).
static KEY_IDX: [AtomicUsize; 4] = [AtomicUsize::new(0), AtomicUsize::new(0), AtomicUsize::new(0), AtomicUsize::new(0)];
const KEY_NAMES: [&[u8]; 4] = [b"STEER\0", b"ANG_WHEEL\0", b"THROTTLE\0", b"BRAKE\0"];
static THREAD_UP: AtomicBool = AtomicBool::new(false);

fn snap() -> &'static Mutex<Snap> {
    SNAP.get_or_init(|| Mutex::new(Snap { pre: vec![0.0; SNAP_N], post: vec![0.0; SNAP_N], seq: 0, ready: false, applied: false }))
}

fn call_table() -> &'static Mutex<Vec<(usize, usize, usize, u32)>> {
    CALL_TABLE.get_or_init(|| Mutex::new(Vec::new()))
}

fn names() -> &'static Mutex<HashMap<usize, String>> {
    NAMES.get_or_init(|| Mutex::new(HashMap::new()))
}

/// Collects the upper-case tokens of `bamms_orig.dll` (3 to 14 characters, digits, `_`, `(`, `)` allowed).
fn collect_tokens() -> Vec<[u8; 16]> {
    let Ok(bytes) = std::fs::read("bamms_orig.dll") else {
        log_debug("[Diag] cannot read bamms_orig.dll, variable names unknown");
        return Vec::new();
    };
    let mut seen: HashSet<Vec<u8>> = HashSet::new();
    let mut out: Vec<[u8; 16]> = Vec::new();
    let mut i = 0usize;
    while i < bytes.len() && out.len() < 40_000 {
        if !bytes[i].is_ascii_uppercase() {
            i += 1;
            continue;
        }
        let mut j = i;
        while j < bytes.len() && j - i < 14 && (bytes[j].is_ascii_uppercase() || bytes[j].is_ascii_digit() || matches!(bytes[j], b'_' | b'(' | b')')) {
            j += 1;
        }
        if j - i >= 3 && seen.insert(bytes[i..j].to_vec()) {
            let mut buf = [0u8; 16];
            buf[..j - i].copy_from_slice(&bytes[i..j]);
            out.push(buf);
        }
        i = j.max(i + 1);
    }
    out
}

/// One small step of the name search: runs inside a physics call of the player's model, never for long.
unsafe fn names_step(model_id: usize) {
    match NAME_STATE.load(Ordering::Relaxed) {
        2 => return,
        0 => {
            NAME_STATE.store(1, Ordering::Relaxed);
            for (i, n) in KEY_NAMES.iter().enumerate() {
                let r = (orig().get_var_index)(model_id, n.as_ptr() as usize);
                KEY_IDX[i].store(r.max(0) as usize, Ordering::Relaxed);
            }
            let tokens = collect_tokens();
            log_debug(&format!(
                "[Diag] model {} indices STEER={} ANG_WHEEL={} THROTTLE={} BRAKE={}; {} name tokens to try",
                model_id,
                KEY_IDX[0].load(Ordering::Relaxed),
                KEY_IDX[1].load(Ordering::Relaxed),
                KEY_IDX[2].load(Ordering::Relaxed),
                KEY_IDX[3].load(Ordering::Relaxed),
                tokens.len()
            ));
            if let Ok(mut j) = NAME_JOB.lock() {
                *j = Some(NameJob { tokens, cursor: 0, started: Instant::now() });
            }
            return;
        }
        _ => {}
    }
    let Ok(mut guard) = NAME_JOB.try_lock() else { return };
    let Some(job) = guard.as_mut() else {
        NAME_STATE.store(2, Ordering::Relaxed);
        return;
    };
    let end = (job.cursor + NAMES_PER_CALL).min(job.tokens.len());
    let mut found: Vec<(usize, String)> = Vec::new();
    for k in job.cursor..end {
        let r = (orig().get_var_index)(model_id, job.tokens[k].as_ptr() as usize);
        if r > 0 && (r as usize) <= 20_000 {
            let len = job.tokens[k].iter().position(|&b| b == 0).unwrap_or(16);
            found.push((r as usize, String::from_utf8_lossy(&job.tokens[k][..len]).to_string()));
        }
    }
    job.cursor = end;
    if let Ok(mut m) = names().lock() {
        for (idx, name) in found {
            let e = m.entry(idx).or_default();
            if e.is_empty() {
                *e = name;
            } else if e.len() < 40 && !e.split('|').any(|p| p == name) {
                e.push('|');
                e.push_str(&name);
            }
        }
    }
    if end >= job.tokens.len() {
        let n = names().lock().map(|m| m.len()).unwrap_or(0);
        log_debug(&format!("[Diag] variable names: {} tokens offered, {} indices named, {} ms", job.tokens.len(), n, job.started.elapsed().as_millis()));
        *guard = None;
        NAME_STATE.store(2, Ordering::Relaxed);
    }
}

fn name_of(idx1: usize) -> String {
    names().lock().ok().and_then(|m| m.get(&idx1).cloned()).unwrap_or_else(|| "?".to_string())
}

/// Copies up to `dst.len()` doubles from `src`, piece by piece; unreadable pieces become NaN. Returns the doubles copied.
unsafe fn copy_readable(src: usize, dst: &mut [f64]) -> usize {
    let mut ok = 0usize;
    for (ci, chunk) in dst.chunks_mut(CHUNK).enumerate() {
        let a = src + ci * CHUNK * 8;
        if IsBadReadPtr(a as *const c_void, chunk.len() * 8) != 0 {
            chunk.iter_mut().for_each(|v| *v = f64::NAN);
        } else {
            std::ptr::copy_nonoverlapping(a as *const f64, chunk.as_mut_ptr(), chunk.len());
            ok += chunk.len();
        }
    }
    ok
}

/// Called before every `bamms_CallModel`: counts it and, for the player's model, takes the `pre` snapshot.
/// Returns true when a snapshot was started (then `after` must be called).
pub(crate) unsafe fn before(model_id: usize, mode: usize, data: usize) -> bool {
    if let Ok(mut t) = call_table().try_lock() {
        if let Some(e) = t.iter_mut().find(|e| e.0 == model_id && e.1 == mode && e.2 == data) {
            e.3 = e.3.wrapping_add(1);
        } else if t.len() < 64 {
            t.push((model_id, mode, data, 1));
        }
    }
    if model_id != 2 || data < 0x10000 {
        return false;
    }
    names_step(model_id);
    let now = GetTickCount();
    if now.wrapping_sub(LAST_SNAP_TICK.load(Ordering::Relaxed)) < SNAP_EVERY_MS {
        return false;
    }
    let Ok(mut s) = snap().try_lock() else { return false };
    if copy_readable(data, &mut s.pre) < CHUNK {
        return false;
    }
    s.ready = false;
    LAST_SNAP_TICK.store(now, Ordering::Relaxed);
    true
}

/// Called after the physics call when `before` returned true: takes the `post` snapshot.
pub(crate) unsafe fn after(data: usize, applied: bool) {
    if let Ok(mut s) = snap().lock() {
        copy_readable(data, &mut s.post);
        s.applied = applied;
        s.seq = s.seq.wrapping_add(1);
        s.ready = true;
    }
}

/// Once per race frame (minimap sprite hook): starts the recorder thread the first time.
pub(crate) fn tick() {
    if THREAD_UP.swap(true, Ordering::Relaxed) {
        return;
    }
    thread::spawn(recorder_main);
}

// --- recorder thread --------------------------------------------------------------------------------------------------

struct Acc {
    n: [u32; 2 * CLASSES],
    sum_pre: Vec<f64>,
    sq_pre: Vec<f64>,
    sum_post: Vec<f64>,
    sq_post: Vec<f64>,
    yaw_n: [u32; 2 * CLASSES],
    yaw_sum: [f64; 2 * CLASSES],
    yaw_pos: [u32; 2 * CLASSES],
    spd_sum: [f64; 2 * CLASSES],
    applied_n: [u32; 2 * CLASSES],
    steer_pre_sum: [f64; 2 * CLASSES],
    steer_post_sum: [f64; 2 * CLASSES],
    samples: u32,
}

impl Acc {
    fn new() -> Self {
        let sz = 2 * CLASSES * SNAP_N;
        Acc {
            n: [0; 2 * CLASSES],
            sum_pre: vec![0.0; sz],
            sq_pre: vec![0.0; sz],
            sum_post: vec![0.0; sz],
            sq_post: vec![0.0; sz],
            yaw_n: [0; 2 * CLASSES],
            yaw_sum: [0.0; 2 * CLASSES],
            yaw_pos: [0; 2 * CLASSES],
            spd_sum: [0.0; 2 * CLASSES],
            applied_n: [0; 2 * CLASSES],
            steer_pre_sum: [0.0; 2 * CLASSES],
            steer_post_sum: [0.0; 2 * CLASSES],
            samples: 0,
        }
    }
}

// Single-car sessions don't go through the Quick Race player hook.
pub(crate) unsafe fn solo_player() -> Option<usize> {
    let race = safe_read_u32(0x004E_9804)? as usize;
    solo_in_race(race)
}

pub(crate) unsafe fn solo_in_race(race:usize) -> Option<usize> {
    if race<0x10000 || safe_read_u32(race+0x930)?!=1 { return None; }
    let player = safe_read_u32(race+0x1800)? as usize;
    if player>=0x10000 && car_pos(player).is_some() { return Some(player); }
    let mgr = safe_read_u32(race+0x6FC)? as usize;
    let roster = cp_roster(mgr);
    if roster.len()==1 && roster[0].1>=0x10000 {Some(roster[0].1)} else {None}
}

pub(crate) unsafe fn player_pos() -> Option<(f32, f32, f32)> {
    car_pos(solo_player().unwrap_or_else(||PLAYER1_OBJ.load(Ordering::Relaxed)))
}

pub(crate) unsafe fn car_pos(p1:usize) -> Option<(f32, f32, f32)> {
    if p1 < 0x10000 {
        return None;
    }
    let car = safe_read_u32(p1 + 0x34)? as usize;
    if car < 0x10000 {
        return None;
    }
    let (x, y, z) = (safe_read_f32(car + 0xE0)?, safe_read_f32(car + 0xE4)?, safe_read_f32(car + 0xE8)?);
    if x.is_finite() && y.is_finite() && z.is_finite() {
        Some((x, y, z))
    } else {
        None
    }
}

fn wrap_pi(mut a: f64) -> f64 {
    while a > std::f64::consts::PI {
        a -= 2.0 * std::f64::consts::PI;
    }
    while a < -std::f64::consts::PI {
        a += 2.0 * std::f64::consts::PI;
    }
    a
}

fn recorder_main() {
    unsafe {
        let _ = std::fs::write(TRACE_FILE, TRACE_HEADER);
        let mut acc = Acc::new();
        let mut csv = String::new();
        let mut live = false;
        let mut session = 0u32;
        let mut last_seq = 0u32;
        let mut last_report = 0u32;
        let mut last_flush = 0u32;
        let mut prev: Option<(f32, f32, u32)> = None;
        let mut prev_psi: Option<f64> = None;
        let mut csv_phase = 0u32;
        // steer_pre, ang_pre, thr_pre, brk_pre, steer_post, ang_post
        let mut cur = [f64::NAN; 6];
        let mut applied_now = false;
        loop {
            thread::sleep(Duration::from_millis(SAMPLE_MS));
            let now_live = livemenu::race_on_screen() || mirror::solo_live();
            let tick = GetTickCount();
            if now_live && !live {
                live = true;
                session += 1;
                prev = None;
                prev_psi = None;
                last_report = tick;
                log_debug(&format!("[Diag] session {} start (mirror selected: {})", session, mirror::selected()));
            }
            if !now_live && live {
                live = false;
                flush_csv(&mut csv);
                write_report(&acc);
                log_debug(&format!("[Diag] session {} end, report written", session));
            }
            if !live {
                continue;
            }

            // keys
            let key = |vk: c_int| (GetAsyncKeyState(vk) as u16 & 0x8000) != 0;
            let (kl, kr, ku, kd) = (key(0x25), key(0x27), key(0x26), key(0x28));
            let class = if kl && !kr {
                1
            } else if kr && !kl {
                2
            } else {
                0
            };
            let mir = mirror::is_active() as usize;
            let slot = mir * CLASSES + class;

            // position, speed, course angle, yaw rate
            let mut speed = f64::NAN;
            let mut yaw = f64::NAN;
            let mut pos = (f32::NAN, f32::NAN);
            if let Some((x, y, _z)) = player_pos() {
                pos = (x, y);
                if let Some((px, py, pt)) = prev {
                    let dt = tick.wrapping_sub(pt) as f64 / 1000.0;
                    if dt > 0.01 && dt < 0.5 {
                        let (vx, vy) = ((x - px) as f64 / dt, (y - py) as f64 / dt);
                        speed = (vx * vx + vy * vy).sqrt();
                        if speed > 0.5 {
                            let psi = vy.atan2(vx);
                            if let Some(pp) = prev_psi {
                                yaw = wrap_pi(psi - pp) / dt;
                            }
                            prev_psi = Some(psi);
                        } else {
                            prev_psi = None;
                        }
                    }
                }
                prev = Some((x, y, tick));
            }
            if yaw.is_finite() && yaw.abs() < 20.0 {
                acc.yaw_n[slot] += 1;
                acc.yaw_sum[slot] += yaw;
                acc.spd_sum[slot] += speed;
                if yaw > 0.0 {
                    acc.yaw_pos[slot] += 1;
                }
            }

            // newest physics snapshot
            if let Ok(s) = snap().try_lock() {
                if s.ready && s.seq != last_seq {
                    last_seq = s.seq;
                    applied_now = s.applied;
                    let base = slot * SNAP_N;
                    for i in 0..SNAP_N {
                        let (a, b) = (s.pre[i], s.post[i]);
                        if a.is_finite() && b.is_finite() {
                            acc.sum_pre[base + i] += a;
                            acc.sq_pre[base + i] += a * a;
                            acc.sum_post[base + i] += b;
                            acc.sq_post[base + i] += b * b;
                        }
                    }
                    acc.n[slot] += 1;
                    acc.samples += 1;
                    if s.applied {
                        acc.applied_n[slot] += 1;
                    }
                    let pick = |v: &Vec<f64>, k: usize| {
                        let i = KEY_IDX[k].load(Ordering::Relaxed);
                        if i > 0 && i <= SNAP_N {
                            v[i - 1]
                        } else {
                            f64::NAN
                        }
                    };
                    cur = [pick(&s.pre, 0), pick(&s.pre, 1), pick(&s.pre, 2), pick(&s.pre, 3), pick(&s.post, 0), pick(&s.post, 1)];
                    if cur[0].is_finite() {
                        acc.steer_pre_sum[slot] += cur[0];
                    }
                    if cur[4].is_finite() {
                        acc.steer_post_sum[slot] += cur[4];
                    }
                }
            }

            // trace: every second sample
            csv_phase += 1;
            if csv_phase % 2 == 0 && csv.len() < 1_000_000 {
                let _ = writeln!(
                    csv,
                    "{},{},{},{},{},{},{},{},{:.4},{:.4},{:.4},{:.4},{:.4},{:.4},{:.2},{:.2},{:.2},{:.3}",
                    tick, session, mir, applied_now as u8, kl as u8, kr as u8, ku as u8, kd as u8, cur[0], cur[1], cur[2], cur[3], cur[4], cur[5], pos.0, pos.1, speed, yaw
                );
            }
            if tick.wrapping_sub(last_flush) > 3000 {
                last_flush = tick;
                flush_csv(&mut csv);
            }
            if tick.wrapping_sub(last_report) > REPORT_EVERY_MS {
                last_report = tick;
                write_report(&acc);
            }
        }
    }
}

fn flush_csv(csv: &mut String) {
    if csv.is_empty() {
        return;
    }
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(TRACE_FILE) {
        let _ = f.write_all(csv.as_bytes());
    }
    csv.clear();
}

const CLASS_NAME: [&str; CLASSES] = ["no key", "LEFT", "RIGHT"];

fn write_report(acc: &Acc) {
    let mut r = String::new();
    let _ = writeln!(r, "BSR MIRROR / STEERING FLIGHT RECORDER (diagrec.rs)");
    let _ = writeln!(r, "samples with physics snapshot: {}", acc.samples);
    let _ = writeln!(r, "\n== VIEW AND HOOKS ==\n{}", mirror::status_text());

    let _ = writeln!(r, "\n== PHYSICS CALLS (model, mode, data pointer, count) ==");
    if let Ok(t) = call_table().lock() {
        for e in t.iter() {
            let _ = writeln!(r, "model {} mode {} data 0x{:08X} calls {}", e.0, e.1, e.2, e.3);
        }
    }
    let _ = writeln!(
        r,
        "\nindices (1-based) of the player's model: STEER {} ANG_WHEEL {} THROTTLE {} BRAKE {}  (name search state {}, 2 = done)",
        KEY_IDX[0].load(Ordering::Relaxed),
        KEY_IDX[1].load(Ordering::Relaxed),
        KEY_IDX[2].load(Ordering::Relaxed),
        KEY_IDX[3].load(Ordering::Relaxed),
        NAME_STATE.load(Ordering::Relaxed)
    );

    let _ = writeln!(r, "\n== KEYS -> PHYSICS (per mirror state and key) ==");
    let _ = writeln!(r, "mirror key       n(phys) n(yaw) steer_pre  steer_post  applied%  yaw_mean[rad/s] yaw>0%  speed");
    for m in 0..2 {
        for c in 0..CLASSES {
            let s = m * CLASSES + c;
            let n = acc.n[s].max(1) as f64;
            let ny = acc.yaw_n[s].max(1) as f64;
            let _ = writeln!(
                r,
                "{:<6} {:<9} {:>7} {:>6} {:>10.3} {:>10.3} {:>8.0} {:>14.3} {:>8.0} {:>7.2}",
                if m == 0 { "OFF" } else { "ON" },
                CLASS_NAME[c],
                acc.n[s],
                acc.yaw_n[s],
                acc.steer_pre_sum[s] / n,
                acc.steer_post_sum[s] / n,
                100.0 * acc.applied_n[s] as f64 / n,
                acc.yaw_sum[s] / ny,
                100.0 * acc.yaw_pos[s] as f64 / ny,
                acc.spd_sum[s] / ny
            );
        }
    }

    // verdict
    let yaw = |m: usize, c: usize| {
        let s = m * CLASSES + c;
        if acc.yaw_n[s] >= 10 {
            Some(acc.yaw_sum[s] / acc.yaw_n[s] as f64)
        } else {
            None
        }
    };
    let _ = writeln!(r, "\n== VERDICT ==");
    let (off_l, off_r, on_l, on_r) = (yaw(0, 1), yaw(0, 2), yaw(1, 1), yaw(1, 2));
    let _ = writeln!(r, "yaw LEFT  OFF {:?}  ON {:?}\nyaw RIGHT OFF {:?}  ON {:?}", off_l, on_l, off_r, on_r);
    let sign = |v: f64| {
        if v > 0.05 {
            1
        } else if v < -0.05 {
            -1
        } else {
            0
        }
    };
    // Reference: what LEFT does physically with the stock steering. Measured in a normal race if there is one, else assumed (+ = counter-clockwise).
    let (ref_txt, ref_sign) = match off_l.map(sign).filter(|s| *s != 0) {
        Some(s) => ("measured in a normal race", s),
        None => ("ASSUMED (+ = counter-clockwise = left); drive a normal race too for a measured reference", 1),
    };
    let _ = writeln!(r, "reference for LEFT with stock steering: {} ({})", ref_sign, ref_txt);
    match (on_l.map(sign), on_r.map(sign)) {
        (Some(l), Some(rr)) if l != 0 && rr != 0 => {
            let ok_l = l == -ref_sign;
            let ok_r = rr == ref_sign;
            let _ = writeln!(
                r,
                "MIRROR: LEFT turns physically {} (needed {}), RIGHT {} (needed {}) => {}",
                l,
                -ref_sign,
                rr,
                ref_sign,
                if ok_l && ok_r {
                    "STEERING CORRECT (on screen LEFT is left)"
                } else if !ok_l && !ok_r {
                    "STEERING NOT MIRRORED: the physics ignores the changed value, or the wrong variable is changed"
                } else {
                    "MIXED: inconsistent"
                }
            );
        }
        _ => {
            let _ = writeln!(r, "MIRROR: not enough data (drive with LEFT and RIGHT for a few seconds each, with MIRROR on)");
        }
    }

    // variables that differ between LEFT and RIGHT
    for m in 0..2 {
        for (which, label) in [(0usize, "pre (what the game wrote)"), (1usize, "post (after the model)")] {
            let (sl, sr) = (m * CLASSES + 1, m * CLASSES + 2);
            let (nl, nr) = (acc.n[sl] as f64, acc.n[sr] as f64);
            if nl < 5.0 || nr < 5.0 {
                continue;
            }
            let (sum, sq) = if which == 0 { (&acc.sum_pre, &acc.sq_pre) } else { (&acc.sum_post, &acc.sq_post) };
            let mut rows: Vec<(f64, usize, f64, f64)> = Vec::new();
            for i in 0..SNAP_N {
                let (ml, mr) = (sum[sl * SNAP_N + i] / nl, sum[sr * SNAP_N + i] / nr);
                let (vl, vr) = ((sq[sl * SNAP_N + i] / nl - ml * ml).max(0.0), (sq[sr * SNAP_N + i] / nr - mr * mr).max(0.0));
                let diff = (ml - mr).abs();
                if diff < 1e-6 {
                    continue;
                }
                let t = diff / ((vl / nl + vr / nr).sqrt() + 1e-12);
                rows.push((t.min(1e9), i, ml, mr));
            }
            rows.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
            let _ = writeln!(r, "\n== VARIABLES THAT DIFFER MOST BETWEEN LEFT AND RIGHT: mirror {} / {} ==", if m == 0 { "OFF" } else { "ON" }, label);
            let _ = writeln!(r, "index(1-based) name          score    mean_LEFT    mean_RIGHT");
            let (named, other): (Vec<_>, Vec<_>) = rows.iter().partition(|row| name_of(row.1 + 1) != "?");
            for (t, i, ml, mr) in named.iter().take(14).chain(other.iter().take(6)) {
                let _ = writeln!(r, "{:>6} {:<14} {:>9.1} {:>12.4} {:>12.4}", i + 1, name_of(i + 1), t, ml, mr);
            }
        }
    }
    let _ = std::fs::write(REPORT_FILE, r);
}

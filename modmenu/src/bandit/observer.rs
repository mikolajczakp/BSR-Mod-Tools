//! Practice-only observer. No writes through game pointers.
use super::sim::{Car, Input, Sim};
use super::*;
use std::io::{BufWriter, Write};
use std::sync::Mutex;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

static WATCH: AtomicUsize = AtomicUsize::new(0);
static SESSION: Mutex<Option<Session>> = Mutex::new(None);

pub(super) fn bind(phys: usize) {
    WATCH.store(0, Relaxed);
    let Ok(mut slot) = SESSION.lock() else { return };
    *slot = None;
    if phys == 0 || std::fs::read("Jobs/8b1.enabled").ok().as_deref() != Some(b"1") {
        return;
    }
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let name = format!(
        "Bandit{}-{}-{stamp}.csv",
        super::variant(),
        std::process::id()
    );
    let Ok(f) = std::fs::File::create_new(&name) else {
        log_debug("[8B3a] cannot create CSV");
        return;
    };
    let mut out = BufWriter::with_capacity(32768, f);
    if writeln!(out,"t,segment,ticks,bsr_x,bsr_y,bsr_z,bsr_ms,sim_x,sim_y,sim_yaw,sim_ms,steer,gas,brake,gear,mode1,mode2,sequence_errors,arg_time,world_dt,axis_ok,reset,observer_us,observer_calls,dx1,da1,db1,dx2,da2,db2,front_deg,rear_deg,sim_lateral_mps,sim_yaw_rad_s,sim_front_slip_deg,sim_rear_slip_deg,sim_z_m,sim_roll_deg,sim_pitch_deg,load_fl,load_fr,load_rl,load_rr,mesh_mask").is_err(){return}
    *slot = Some(Session {
        out,
        sim: Sim::default(),
        prev: None,
        measured: None,
        segment: 0,
        expected: 0,
        errors: 0,
        counts: [0; 2],
        diff: [0.; 6],
        elapsed: 0,
        calls: 0,
        rows: 0,
        reset: false,
        axis_ok: false,
    });
    WATCH.store(phys, Relaxed);
    log_debug(&format!("[Bandit] Practice read-only {name}"));
}
struct Session {
    out: BufWriter<std::fs::File>,
    sim: Sim,
    prev: Option<(f64, f64)>,
    measured: Option<(f64, f64, f64)>,
    segment: u32,
    expected: usize,
    errors: u64,
    counts: [u64; 2],
    diff: [f64; 6],
    elapsed: u128,
    calls: u64,
    rows: u32,
    reset: bool,
    axis_ok: bool,
}
#[derive(Clone, Copy)]
struct Buffers([[f64; 47]; 3]);
unsafe fn buffers(p: usize) -> Option<Buffers> {
    if safe_read_u32(p) != Some(0x4cd890) || safe_read_u32(p + 0x3d0) != Some(47) {
        return None;
    }
    let mut b = Buffers([[0.; 47]; 3]);
    for (arr, off) in b.0.iter_mut().zip([0x53d8, 0x5550, 0xb070]) {
        let ptr = (p + off) as *const [f64; 47];
        if IsBadReadPtr(ptr.cast(), 376) != 0 {
            return None;
        }
        *arr = ptr.read_unaligned();
    }
    Some(b)
}

pub(crate) struct Probe {
    phys: usize,
    mode: usize,
    stamp: f64,
    initial: Option<Buffers>,
    start_cost: u128,
    input: [f64; 4],
}
pub(crate) unsafe fn before(
    model: usize,
    data: usize,
    mode: usize,
    lo: usize,
    hi: usize,
) -> Option<Probe> {
    let phys = WATCH.load(Relaxed);
    if phys == 0 || model != 2 || !(1..=2).contains(&mode) || phys != PHYS.load(Relaxed) {
        return None;
    }
    let start = Instant::now();
    if phys > 0x7ffe0000
        || safe_read_u32(VA_CUR_CAR_PHYSICS)? as usize != phys
        || data < 65536
        || data > 0x7fff0000
        || resolve_player_phys(DRIVER.load(Relaxed)) != phys
    {
        return None;
    }
    let p = (data + 0x51c8) as *const f64;
    if IsBadReadPtr(p.cast(), 48) != 0 {
        return None;
    }
    let input = [0, 1, 2, 4].map(|i| ptr::read_unaligned(p.add(i)));
    if !input.iter().all(|v| v.is_finite() && v.abs() <= 1.01) {
        return None;
    }
    let stamp = f64::from_bits((lo as u64) | ((hi as u64) << 32));
    let initial = buffers(phys);
    Some(Probe {
        phys,
        mode,
        stamp,
        initial,
        start_cost: start.elapsed().as_nanos(),
        input,
    })
}
impl Probe {
    pub(crate) unsafe fn after(self) {
        let start = Instant::now();
        if WATCH.load(Relaxed) != self.phys {
            return;
        }
        let Ok(mut guard) = SESSION.try_lock() else {
            return;
        };
        let Some(s) = guard.as_mut() else { return };
        s.counts[self.mode - 1] += 1;
        if self.mode != [1, 2, 1][s.expected] {
            s.errors += 1;
            s.expected = if self.mode == 2 { 1 } else { 0 };
        }
        s.expected = (s.expected + 1) % 3;
        let offset = (self.mode - 1) * 3;
        if let (Some(a), Some(b)) = (self.initial, buffers(self.phys)) {
            for i in 0..3 {
                for j in 0..47 {
                    let d = (a.0[i][j] - b.0[i][j]).abs();
                    if d.is_finite() {
                        s.diff[offset + i] = s.diff[offset + i].max(d)
                    }
                }
            }
        } else {
            s.diff[offset..offset + 3].fill(-1.);
        }
        if self.mode == 2 && (s.update(self.stamp, self.input).is_err() || s.rows >= 18000) {
            WATCH.store(0, Relaxed);
            *guard = None;
            log_debug("[8B3a] CSV closed (limit or IO)");
            return;
        }
        s.elapsed += self.start_cost + start.elapsed().as_nanos();
        s.calls += 1;
    }
}
// Axle inclination relative to horizontal, including road banking and suspension travel.
fn inclination([x, y, z]: [f32; 3]) -> Option<f32> {
    let flat = x.hypot(y);
    if !(0.15..0.55).contains(&flat.hypot(z)) {
        return None;
    }
    Some(z.atan2(flat).to_degrees())
}
unsafe fn axle(car: usize, index: usize) -> Option<f32> {
    if !(65536..0x7fff_ff00).contains(&car) {
        return None;
    }
    let a = safe_read_u32(car + 0x20 + index * 8)? as usize;
    let b = safe_read_u32(car + 0x24 + index * 8)? as usize;
    if ![a, b].iter().all(|n| (65536..0x7fff_ff00).contains(n)) {
        return None;
    }
    let mut delta = [0.; 3];
    for (i, d) in delta.iter_mut().enumerate() {
        *d = safe_read_f32(a + 0x58 + 4 * i)? - safe_read_f32(b + 0x58 + 4 * i)?;
    }
    inclination(delta)
}
#[test]
fn axle_angles() {
    assert_eq!(inclination([0., 0.31, 0.]), Some(0.));
    assert_eq!(inclination([0., 0., 0.31]), Some(90.));
    assert!(inclination([0.; 3]).is_none());
}
unsafe fn heading(car: usize) -> Option<f64> {
    let w = trace6::wheels(car);
    let a = |k: usize| (w[k] + w[k + 2] - w[k + 4] - w[k + 6]) * 0.5;
    let (x, y) = (a(0), a(1));
    if !(0.38..0.65).contains(&x.hypot(y)) {
        return None;
    }
    Some((y as f64).atan2(x as f64))
}
impl Session {
    unsafe fn update(
        &mut self,
        stamp: f64,
        [steer, gas, brake, gear]: [f64; 4],
    ) -> std::io::Result<()> {
        let player = DRIVER.load(Relaxed);
        let race = safe_read_u32(0x4e9804).unwrap_or(0) as usize;
        if race < 65536 || player < 65536 {
            return Ok(());
        }
        let cp = safe_read_u32(race + 0x6fc).unwrap_or(0) as usize;
        if cp < 65536 {
            return Ok(());
        }
        let Some(t) = safe_read_f32(cp + 4).filter(|v| v.is_finite() && *v >= 0.) else {
            return Ok(());
        };
        let t = t as f64;
        let Some((x, y, z)) = diagrec::car_pos(player) else {
            return Ok(());
        };
        let (x, y) = (x as f64, y as f64);
        let car = safe_read_u32(player + 0x34).unwrap_or(0) as usize;
        let reset = safe_read_u32(player + 0x58).is_some_and(|v| v & 255 != 0);
        let jump = self.prev.is_some_and(|(a, b)| (x - a).hypot(y - b) > 1.5);
        let edge = reset != self.reset;
        self.prev = Some((x, y));
        self.reset = reset;
        if reset && !edge {
            return Ok(());
        }
        let u = Input {
            steer,
            pedal: if gear < 0. { brake - gas } else { gas - brake },
        };
        let mut anchor = Car::at(x, y, 0.);
        let sync = self
            .sim
            .terrain(t, u, anchor, jump || edge, crate::surface::bandit_heights);
        if sync {
            let angle = heading(car);
            self.axis_ok = angle.is_some();
            anchor.yaw = angle.unwrap_or(0.);
            let heights = crate::surface::bandit_heights([[x, y, z as f64]; 4]);
            anchor.body.start(heights[0].unwrap_or(z as f64));
            self.sim.car = anchor;
            self.segment += 1;
            self.measured = None;
        }
        let speed = if let Some((t0, x0, y0)) = self.measured {
            if !self.axis_ok && self.sim.ticks < 50 {
                if let Some(a) = heading(car) {
                    self.sim.car.yaw = a;
                    self.axis_ok = true;
                }
            }
            if t - t0 < 0.0499 {
                return Ok(());
            }
            (x - x0).hypot(y - y0) / (t - t0)
        } else {
            0.
        };
        self.measured = Some((t, x, y));
        let cw = safe_read_u32(race + 0x664).unwrap_or(0) as usize;
        let dt = safe_read_f32(cw + 4).unwrap_or_default();
        let c = self.sim.car;
        let [m1, m2] = self.counts;
        write!(self.out,"{t:.6},{},{},{x:.5},{y:.5},{z:.4},{speed:.4},{:.5},{:.5},{:.5},{:.4},{steer:.3},{gas:.3},{brake:.3},{gear:.1},{m1},{m2},{},{stamp:.6},{dt:.6},{},{},{},{}",self.segment,self.sim.ticks,c.x,c.y,c.yaw,c.v,self.errors,self.axis_ok as u8,reset as u8,self.elapsed/1000,self.calls)?;
        for v in self.diff {
            write!(self.out, ",{v:.5e}")?
        }
        let front = axle(car, 0).unwrap_or(f32::NAN);
        let rear = axle(car, 1).unwrap_or(f32::NAN);
        write!(
            self.out,
            ",{front:.2},{rear:.2},{:.5},{:.5},{:.3},{:.3}",
            c.lateral,
            c.yaw_rate,
            c.slip_front.to_degrees(),
            c.slip_rear.to_degrees()
        )?;
        let b = c.body;
        let [fl, fr, rl, rr] = b.loads;
        writeln!(
            self.out,
            ",{:.4},{:.3},{:.3},{fl:.4},{fr:.4},{rl:.4},{rr:.4},{}",
            b.z,
            b.roll.to_degrees(),
            b.pitch.to_degrees(),
            b.measured
        )?;
        self.diff = [0.; 6];
        if self.rows % 10 == 0 {
            self.out.flush()?;
        }
        self.rows += 1;
        Ok(())
    }
}

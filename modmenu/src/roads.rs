//! Per-car road coefficient for the MID solver. Never scale the previous tick.
use super::*;
// MID copies input -> MURD -> MUN before the four tyre force multiplications.
const WHEELS: [usize; 4] = [930, 1028, 492, 627];
const MURD: [usize; 4] = [932, 1030, 494, 629];
const MUN: [usize; 4] = [995, 1093, 579, 714];
static LAYOUT: OnceLock<bool> = OnceLock::new();
static LAST: Mutex<[u32; 33]> = Mutex::new([0; 33]);
pub fn reset() {
    if let Ok(mut l) = LAST.lock() {
        *l = [0; 33];
    }
}
fn due(slot: usize, t: u32) -> bool {
    let Ok(mut l) = LAST.lock() else { return false };
    if l[slot] != 0 && t.wrapping_sub(l[slot]) < 1500 {
        return false;
    }
    l[slot] = t.max(1);
    true
}
pub(crate) unsafe fn driver(phys: usize) -> Option<(usize, usize, [f32; 3])> {
    if phys < 65536 || phys == PLAYER1_PHYS.load(Ordering::Relaxed) {
        return None;
    }
    let race = safe_read_u32(0x004E9804)? as usize;
    if race < 65536 {
        return None;
    }
    let n = safe_read_u32(race + 0x930)? as usize;
    if !(2..=32).contains(&n) {
        return None;
    }
    let human = PLAYER1_OBJ.load(Ordering::Relaxed);
    let find = |i, p: usize| {
        if p < 65536 || p == human || resolve_player_phys(p) != phys {
            return None;
        }
        let (x, y, z) = diagrec::car_pos(p)?;
        Some((i, p, [x, y, z]))
    };
    for i in 0..n {
        if let Some(p) = safe_read_u32(race + 0x1800 + i * 4) {
            if let Some(hit) = find(i, p as usize) {
                return Some(hit);
            }
        }
    }
    let cp = safe_read_u32(race + 0x6FC)? as usize;
    if cp < 65536 {
        return None;
    }
    cp_roster(cp)
        .into_iter()
        .take(32)
        .enumerate()
        .find_map(|(i, (_, p))| find(i, p))
}
unsafe fn sample(phys: usize) -> Option<(usize, usize, surface::Sample)> {
    let (slot, id, pos) = driver(phys)?;
    Some((slot, id, surface::opponent(pos, GetTickCount())?))
}
pub unsafe fn high(phys: usize) -> f64 {
    if !surface::grip_enabled() {
        return 1.;
    }
    sample(phys).map_or(1., |(_, _, s)| s.pct as f64 / 100.)
}
// SetEarthDataFunction receives a cdecl callback. The solver refreshes
// the contact record immediately before copying its seventh double to MURD.
type Earth = unsafe extern "C" fn(usize, usize, usize, usize, usize) -> usize;
static EARTH: AtomicUsize = AtomicUsize::new(0);
#[derive(Clone, Copy)]
struct Scope {
    data: usize,
    factor: [f64; 2],
    seen: u8,
    expected: [f64; 4],
}
thread_local! {static ACTIVE:std::cell::Cell<Option<Scope>>=const{std::cell::Cell::new(None)};}
pub fn register(addr: usize) -> usize {
    if addr == 0 {
        return 0;
    }
    EARTH.store(addr, Ordering::Release);
    contact as *const () as usize
}
unsafe extern "C" fn contact(out: usize, b: usize, c: usize, d: usize, e: usize) -> usize {
    let earth: Earth = std::mem::transmute(EARTH.load(Ordering::Acquire));
    let result = earth(out, b, c, d, e);
    adjust(out);
    result
}
unsafe fn adjust(out: usize) {
    ACTIVE.with(|cell| {
        let Some(mut s) = cell.get() else { return };
        let Some(i) = WHEELS.iter().position(|&w| s.data + (w - 6) * 8 == out) else {
            return;
        };
        let v = (out as *mut f64).add(6);
        if !(0.0..=4.0).contains(&*v) {
            return;
        }
        *v *= s.factor[i / 2];
        s.seen |= 1 << i;
        s.expected[i] = *v;
        cell.set(Some(s));
    });
}
pub struct Change {
    pub driver: Option<(usize, usize, [f32; 3])>,
    pub custom: Option<bandit::ai::Step>,
    prior: Option<Scope>,
    report: bool,
}
impl Change {
    fn set(data: usize, pct: u8, report: bool, custom: Option<bandit::ai::Step>) -> Self {
        let scope = Scope {
            data,
            factor: custom
                .as_ref()
                .map_or([1.; 2], |c| c.grip)
                .map(|g| g * (pct as f64 / 100.)),
            seen: 0,
            expected: [0.; 4],
        };
        Self {
            driver: None,
            custom,
            prior: ACTIVE.with(|c| c.replace(Some(scope))),
            report,
        }
    }
    pub unsafe fn restore(self) -> usize {
        if let Some(c) = self.custom {
            c.restore();
        }
        let Some(s) = ACTIVE.with(|c| c.replace(self.prior)) else {
            return 0;
        };
        if !self.report && !cfg!(test) {
            return 0;
        }
        let actual = MUN.map(|i| *((s.data as *const f64).add(i)));
        let matched = (0..4)
            .filter(|&i| s.seen & (1 << i) != 0 && (actual[i] - s.expected[i]).abs() < 1e-6)
            .count();
        if self.report {
            log_debug(&format!(
                "[Grip5U3a] contacts={:04b} MUN_match={matched}/4 expected={:?} actual={actual:?}",
                s.seen, s.expected
            ))
        }
        matched
    }
}
pub unsafe fn begin(data: usize) -> Option<Change> {
    let surface_on = surface::grip_enabled();
    if (!surface_on && !bandit::ai::active())
        || data < 65536
        || data % 8 != 0
        || IsBadReadPtr(data as *const c_void, 1963 * 8) != 0
    {
        return None;
    }
    let ptr = data as *mut f64;
    if !(3000.0..30000.0).contains(&*ptr.add(MID_IDX_RPM)) {
        return None;
    }
    if !*LAYOUT.get_or_init(|| {
        let ok = [
            b"MURD_2100\0".as_slice(),
            b"MURD_2200\0",
            b"MURD_2300\0",
            b"MURD_2400\0",
        ]
        .into_iter()
        .zip(MURD)
        .chain(
            [
                b"MUN2100\0".as_slice(),
                b"MUN2200\0",
                b"MUN2300\0",
                b"MUN2400\0",
            ]
            .into_iter()
            .zip(MUN),
        )
        .all(|(name, i)| (orig().get_var_index)(1, name.as_ptr() as usize) == (i + 1) as i32);
        log_debug(&format!("[Grip5U3] MID layout={ok}"));
        ok
    }) {
        return None;
    }
    let phys = safe_read_u32(VA_CUR_CAR_PHYSICS)? as usize;
    let Some((slot, id, pos)) = driver(phys) else {
        if phys >= 65536 && due(32, GetTickCount()) {
            log_debug("[Grip5U3] MID unmatched, neutral")
        }
        return None;
    };
    let sample = if surface_on {
        surface::opponent(pos, GetTickCount())
    } else {
        None
    };
    let custom = bandit::ai::begin(data, id, pos);
    if sample.is_none() && custom.is_none() {
        return None;
    }
    let report = due(slot, GetTickCount());
    let mut change = Change::set(data, sample.as_ref().map_or(100, |s| s.pct), report, custom);
    change.driver = Some((slot, id, pos));
    if let Some(s) = sample.filter(|_| report) {
        log_debug(&format!(
            "[Grip5U3] MID slot={slot} phys={phys:x} kind={:?} pct={} pos={:?} factor={:.2}",
            s.kind,
            s.pct,
            s.pos,
            s.pct as f64 / 100.
        ))
    }
    Some(change)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn wet_custom_contacts() {
        let mut a = [1f64; 1963];
        a[43] = 9.81;
        a[727] = 9300.;
        let base = a;
        for pct in [100, 56, 82, 100] {
            unsafe {
                let ptr = a.as_mut_ptr();
                let step = bandit::ai::install(ptr as usize, 1, 0., 1).unwrap();
                let change = Change::set(ptr as usize, pct, false, Some(step));
                for (i, w) in WHEELS.into_iter().enumerate() {
                    a[w] = 1.;
                    adjust(ptr.add(w - 6) as usize);
                    let expected = if i < 2 { 1.23 } else { 1.49 };
                    assert!(
                        (a[w] - expected * (pct as f64 / 100.) * ai_phys_mul(1).1).abs() < 1e-8
                    );
                    a[MUN[i]] = a[w];
                }
                assert_eq!(change.restore(), 4);
                assert_eq!(a[727], base[727]);
                assert_eq!(a[43], base[43]);
                a[930] = 1.;
                adjust(ptr.add(924) as usize);
                assert_eq!(a[930], 1.);
            }
        }
    }
    #[test]
    fn solver_isolation() {
        let mut a = [1f64; 1963];
        let mut b = a;
        for pct in [82, 56, 100, 49, 82] {
            unsafe {
                let change = Change::set(a.as_mut_ptr() as usize, pct, false, None);
                for _ in 0..3 {
                    for i in 0..4 {
                        let w = WHEELS[i];
                        a[w] = 0.8;
                        adjust(a.as_mut_ptr().add(w - 6) as usize);
                        adjust(b.as_mut_ptr().add(w - 6) as usize);
                        assert_eq!(b[w], 1.);
                        assert_eq!(a[w], 0.8 * (pct as f64 / 100.));
                        a[MURD[i]] = a[w];
                        a[MUN[i]] = a[MURD[i]];
                    }
                }
                assert_eq!(change.restore(), 4);
                a[930] = 1.;
                adjust(a.as_mut_ptr().add(924) as usize);
                assert_eq!(a[930], 1.);
            }
        }
    }
}

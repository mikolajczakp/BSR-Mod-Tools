//! Per-driver MID overrides, scoped to one solver call. Skin IDs are not physics IDs.
use super::*;
struct Rival {
    race: usize,
    driver: usize,
    id: usize,
    speed: Speed,
    last: Option<f32>,
}
static GRID: Mutex<Vec<Rival>> = Mutex::new(Vec::new());
static COUNT: AtomicUsize = AtomicUsize::new(0);
pub fn active() -> bool {
    COUNT.load(Relaxed) != 0
}
pub fn reset() {
    let mut g = GRID.lock().unwrap_or_else(|e| e.into_inner());
    g.clear();
    COUNT.store(0, Relaxed);
}
pub fn bind(race: usize, driver: usize, id: usize) {
    if id >= NAMES.len() || race == 0 || driver == 0 {
        return;
    }
    let mut g = GRID.lock().unwrap_or_else(|e| e.into_inner());
    g.retain(|a| a.race == race && a.driver != driver);
    g.push(Rival {
        race,
        driver,
        id,
        speed: Speed::default(),
        last: None,
    });
    COUNT.store(g.len(), Relaxed);
    drop(g);
    log_debug(&format!(
        "[8D2] grid race={race:x} driver={driver:x} car={}",
        NAMES[id]
    ));
}
// Expert STD MID, zero based. Torque already includes the native difficulty modifier.
// TC, RPM, CGRAV Z, STEER_RAT, AST_MAX, PW_RR, PW_RC, PW_FR, BRAKE_MAX.
const F: [usize; 9] = [
    MID_IDX_TORQUE,
    MID_IDX_RPM,
    43,
    217,
    218,
    732,
    749,
    750,
    800,
];
pub struct Step {
    data: usize,
    old: [f64; 9],
    pub grip: [f64; 2],
    pub planning: f32,
}
impl Step {
    pub unsafe fn restore(self) {
        let ptr = self.data as *mut f64;
        for (i, v) in F.into_iter().zip(self.old) {
            *ptr.add(i) = v;
        }
    }
}
// Called only after roads::begin validates the MID layout and data range.
pub(crate) unsafe fn install(data: usize, id: usize, v: f64, tier: usize) -> Option<Step> {
    let ptr = data as *mut f64;
    let old = F.map(|i| *ptr.add(i));
    let [tc, rpm, g, steer, ast, _, _, _, brake] = old;
    if !old.iter().all(|v| v.is_finite())
        || !(5.0..25.).contains(&g)
        || !(0.01..3.).contains(&steer)
        || !(0.01..5.).contains(&ast)
        || !(0.01..5.).contains(&brake)
        || !(3000.0..30000.).contains(&rpm)
        || !(0.0..4.).contains(&tc)
        || !v.is_finite()
    {
        return None;
    }
    let c = tune(id);
    let (front, rear) = match c.drive_mode {
        2 => (0.3, 0.7),
        3 => (0.5, 0.5),
        4 => (1., 0.),
        _ => return None,
    };
    let scale = road_limit(v * 45. / CAPS[id]);
    let vals = [
        tc * c.torque_mul * scale,
        rpm * c.rpm_mul,
        c.gravity,
        steer * c.steer_mul,
        ast * c.steer_mul,
        rear,
        rear,
        front,
        brake * c.brake_mul,
    ];
    let skill = ai_phys_mul(tier).1;
    let grip = [c.front_grip * skill, c.rear_grip * skill];
    // Relative to Bandit B. Keep the existing surface and skill curves.
    let planning = ((grip[0].min(grip[1]) * c.gravity / (2.10 * 16.)).sqrt()
        * (c.brake_mul / 2.2).powf(0.15))
    .clamp(0.70, 1.05) as f32;
    for (i, value) in F.into_iter().zip(vals) {
        *ptr.add(i) = value;
    }
    Some(Step {
        data,
        old,
        grip,
        planning,
    })
}
pub unsafe fn begin(data: usize, driver: usize, pos: [f32; 3]) -> Option<Step> {
    if !active() {
        return None;
    }
    let race = CURRENT_RACE_PTR.load(Relaxed);
    let t = pace::clock().unwrap_or(0.);
    let mut grid = GRID.lock().ok()?;
    let a = grid
        .iter_mut()
        .find(|a| a.race == race && a.driver == driver)?;
    let id = a.id;
    let speed = a.speed.sample(t, pos[0], pos[1]);
    let report = a.last.map_or(true, |old| t < old || t - old >= 10.);
    if report {
        a.last = Some(t)
    }
    drop(grid);
    let tier = IN_GAME_AI_TIER.load(Relaxed).clamp(0, 4) as usize;
    let step = install(data, id, speed, tier);
    if report {
        let fields = F.map(|i| *(data as *const f64).add(i));
        log_debug(&format!("[8D2] MID driver={driver:x} car={} tier={tier} kph={:.1} fields={fields:?} grip/plan={:?}",NAMES[id],speed*3.6,step.as_ref().map(|s|(s.grip,s.planning))));
    }
    step
}
#[test]
fn profiles() {
    let Some(root) = std::env::var_os("BSR_GARAGE_FIXTURE") else {
        return;
    };
    let mut count = 0;
    for entry in std::fs::read_dir(std::path::PathBuf::from(root).join("Data/Cars"))
        .unwrap()
        .flatten()
    {
        let path = entry.path().join("bamms_expert_std_mid.bin");
        if !path.exists() {
            continue;
        }
        let mut a: Vec<_> = std::fs::read(path)
            .unwrap()
            .chunks_exact(8)
            .map(|b| f64::from_le_bytes(b.try_into().unwrap()))
            .collect();
        assert_eq!(a.len(), 1963);
        let base = a.clone();
        for tier in 0..4 {
            for id in 0..6 {
                let c = tune(id);
                a[726] = base[726] * ai_phys_mul(tier).0;
                let stock = a.clone();
                for v in [0., CAPS[id] / 3.6 + 0.01, 0.] {
                    unsafe {
                        let step = install(a.as_mut_ptr() as usize, id, v, tier).unwrap();
                        assert_eq!(
                            a[726],
                            if v == 0. {
                                stock[726] * c.torque_mul
                            } else {
                                0.
                            }
                        );
                        assert_eq!(a[727], base[727] * c.rpm_mul);
                        assert_eq!(a[43], c.gravity);
                        assert_eq!(a[750], [0.5, 0.5, 0.5, 0.3, 1., 0.5][id]);
                        assert_eq!(a[732] + a[750], 1.);
                        assert_eq!(a[800], base[800] * c.brake_mul);
                        assert_eq!(a[217], base[217] * c.steer_mul);
                        assert_eq!(
                            step.grip,
                            [c.front_grip, c.rear_grip].map(|x| x * ai_phys_mul(tier).1)
                        );
                        step.restore();
                        assert_eq!(a, stock);
                    }
                }
            }
        }
        count += 1;
    }
    assert!(count >= 8);
}

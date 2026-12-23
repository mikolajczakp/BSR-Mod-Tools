//! Visual-only Quick Race trails. Only read drivers still present in the live race.
use super::*;
struct Driver {
    player: usize,
    trail: Trail,
}
struct Fleet {
    race: usize,
    human: usize,
    drivers: Vec<Driver>,
    pct: u32,
    weather: Weather,
    sampled: Option<u32>,
    logged: Option<u32>,
}
static FLEET: Mutex<Fleet> = Mutex::new(Fleet {
    race: 0,
    human: 0,
    drivers: Vec::new(),
    pct: 70,
    weather: Weather::Dry,
    sampled: None,
    logged: None,
});
impl Fleet {
    fn start(&mut self, race: usize, human: usize, players: &[usize]) {
        self.race = race;
        self.human = human;
        self.drivers.clear();
        self.sampled = None;
        self.logged = None;
        for &player in players.iter().take(31) {
            if player < 0x10000
                || player == human
                || self.drivers.iter().any(|d| d.player == player)
            {
                continue;
            }
            self.drivers.push(Driver {
                player,
                trail: Trail {
                    last: None,
                    puffs: vec![],
                    report: None,
                    intensity: self.pct,
                    weather: self.weather,
                },
            });
        }
    }
}
pub(crate) fn grid(race: usize, human: usize, players: &[usize]) {
    if let Ok(mut f) = FLEET.lock() {
        f.start(race, human, players);
    }
}
pub(crate) fn configure(pct: u32, weather: Weather) {
    if let Ok(mut f) = FLEET.lock() {
        f.pct = pct;
        f.weather = weather;
        f.sampled = None;
        f.logged = None;
        for d in &mut f.drivers {
            d.trail.last = None;
            d.trail.puffs.clear();
            d.trail.intensity = pct;
            d.trail.weather = weather;
        }
    }
}
fn detail(m: &[f32; 16], p: [f32; 3]) -> Option<usize> {
    // Clip w is forward camera distance for the BSR perspective matrix.
    let z = p[0] * m[3] + p[1] * m[7] + p[2] * m[11] + m[15];
    if !z.is_finite() || !(-2.0..70.).contains(&z) {
        None
    } else if z < 12. {
        Some(1)
    } else if z < 28. {
        Some(2)
    } else {
        Some(4)
    }
}
unsafe fn live_players(f: &Fleet) -> Vec<usize> {
    let race = f.race;
    let n = safe_read_u32(race + 0x930).unwrap_or(0) as usize;
    let mut live = Vec::new();
    if (2..=32).contains(&n) {
        if let Some(mgr) = safe_read_u32(race + 0x6FC) {
            live.extend(cp_roster(mgr as usize).into_iter().map(|(_, p)| p));
        }
        if !live.contains(&f.human) {
            live.clear();
            live.extend(
                (0..n).filter_map(|i| safe_read_u32(race + 0x1800 + i * 4).map(|p| p as usize)),
            );
        }
    }
    if !live.contains(&f.human) {
        live.clear()
    }
    live
}

// Follow the current car position independently of trail emission intervals.
pub(super) unsafe fn shadow_positions(out: &mut Vec<[f32; 3]>) {
    let Ok(f) = FLEET.try_lock() else { return };
    if f.drivers.is_empty()
        || f.race < 0x10000
        || f.human != PLAYER1_OBJ.load(Ordering::Relaxed)
        || Some(f.race as u32) != safe_read_u32(0x004E_9804)
    {
        return;
    }
    let live = live_players(&f);
    for d in &f.drivers {
        if live.contains(&d.player) {
            if let Some((x, y, z)) = diagrec::car_pos(d.player) {
                out.push([x, y, z]);
            }
        }
    }
}

unsafe fn sample(f: &mut Fleet, tick: u32) {
    let live = live_players(f);
    for d in &mut f.drivers {
        let s = if live.contains(&d.player) {
            diagrec::car_pos(d.player).and_then(|(x, y, z)| surface::opponent([x, y, z], tick))
        } else {
            None
        };
        if let Some(s) = s {
            d.trail.step(s);
        } else {
            d.trail.last = None;
            d.trail.puffs.clear();
        }
    }
    f.sampled = Some(tick);
}
pub(super) unsafe fn draw(
    renderer: usize,
    now: u32,
    cam: Option<[f32; 16]>,
    w: f32,
    h: f32,
    tick: u32,
) {
    let Ok(mut f) = FLEET.try_lock() else { return };
    if f.pct == 0
        || f.drivers.is_empty()
        || f.race < 0x10000
        || f.human != PLAYER1_OBJ.load(Ordering::Relaxed)
        || Some(f.race as u32) != safe_read_u32(0x004E_9804)
    {
        return;
    }
    if f.sampled.map_or(true, |prev| tick.wrapping_sub(prev) >= 38) {
        sample(&mut f, tick);
    }
    let mut verts = Vec::new();
    let mut active = 0;
    let mut visible = 0;
    let mut levels = [0; 3];
    let mut surfaces = [0; 6];
    for d in &f.drivers {
        let Some(s) = d.trail.last else { continue };
        active += 1;
        surfaces[s.kind.unwrap_or(5)] += 1;
        let Some(m) = cam.as_ref() else { continue };
        let Some(stride) = detail(m, s.pos) else {
            continue;
        };
        let stride = if (f.weather == Weather::Wet || (f.weather==Weather::Snow && surface::wet_track())) && puddles::native_lab() {
            1
        } else {
            stride
        };
        levels[stride.trailing_zeros() as usize] += 1;
        if d.trail.puffs.is_empty() {
            continue;
        }
        let before = verts.len();
        render_trail(&d.trail, now, m, w, h, stride, &mut verts);
        if verts.len() > before {
            visible += 1;
        }
    }
    let report = f.logged.map_or(true, |t| now.wrapping_sub(t) >= 2000);
    if report {
        f.logged = Some(now);
    }
    let total = f.drivers.len();
    let pct = f.pct;
    drop(f);
    let hr = sectors::draw_layer(renderer, &verts, true);
    if report {
        log_debug(&format!("[DustAI] grid={total} tracked={active} drawn={visible} surfaces={surfaces:?} lod={levels:?} intensity={pct} triangles={} hr={hr:?}",verts.len()/3));
    }
}

#[cfg(test)]
pub(crate) fn check_race_on_loaded_map() {
    let mut race = vec![0u32; 0x1820 / 4];
    let mut cars = [[0f32; 64]; 8];
    let mut drivers = [[0u32; 16]; 8];
    let mut ids = [0usize; 8];
    for i in 0..8 {
        drivers[i][0x34 / 4] = cars[i].as_mut_ptr() as u32;
        ids[i] = drivers[i].as_mut_ptr() as usize;
        race[0x1800 / 4 + i] = ids[i] as u32;
        cars[i][0xE0 / 4..=0xE8 / 4].copy_from_slice(&[
            if i % 2 == 0 { 38. } else { -38. },
            0.,
            0.1,
        ]);
    }
    race[0x930 / 4] = 8;
    let mut f = Fleet {
        race: 0,
        human: 0,
        drivers: vec![],
        pct: 70,
        weather: Weather::Dry,
        sampled: None,
        logged: None,
    };
    f.start(race.as_ptr() as usize, ids[0], &ids);
    unsafe {
        sample(&mut f, 100);
    }
    for car in &mut cars {
        car[0xE4 / 4] += 0.4;
    }
    unsafe {
        sample(&mut f, 150);
    }
    assert_eq!(f.drivers.len(), 7);
    for (i, d) in f.drivers.iter().enumerate() {
        assert_eq!(d.trail.puffs.len(), 2);
        assert_eq!(
            d.trail.puffs[0].fx,
            if i % 2 == 0 { Fx::Sand } else { Fx::Gravel }
        );
    }
    race[0x930 / 4] = 7;
    unsafe {
        sample(&mut f, 200);
    }
    assert!(f.drivers[6].trail.puffs.is_empty());
}

#[test]
fn surface_ai_grid_and_distance() {
    let mut f = Fleet {
        race: 0,
        human: 0,
        drivers: vec![],
        pct: 70,
        weather: Weather::Dry,
        sampled: None,
        logged: None,
    };
    f.start(123, 100000, &[100000, 100001, 100001, 0, 100002]);
    assert_eq!(f.drivers.len(), 2);
    let mut m = [0.; 16];
    m[11] = 1.;
    for (z, lod) in [
        (5., Some(1)),
        (20., Some(2)),
        (40., Some(4)),
        (80., None),
        (-5., None),
    ] {
        assert_eq!(detail(&m, [0., 0., z]), lod);
    }
    for (d, kind) in f.drivers.iter_mut().zip([2, 3]) {
        let mut s = Sample {
            tick: 100,
            pos: [0., 0., 0.1],
            kind: Some(kind),
            dust: if kind == 2 { 0 } else { 1 },
            pct: 100,
            solo: false,
        };
        d.trail.step(s);
        s.pos[0] += 0.4;
        s.tick += 50;
        d.trail.step(s);
    }
    assert_eq!(f.drivers[0].trail.puffs[0].fx, Fx::Grass);
    assert_eq!(f.drivers[1].trail.puffs[0].fx, Fx::Sand);
    f.start(456, 100000, &[100002]);
    assert!(f.drivers[0].trail.puffs.is_empty());
}

#[test]
fn surface_menu_snapshot() {
    let mut row = [0u32; 14];
    row[10] = 2;
    row[11] = 8;
    row[12] = 123;
    unsafe {
        assert_eq!(diag::spinner_value(row.as_ptr() as usize, 123, 8), Some(2));
        assert_eq!(diag::spinner_value(row.as_ptr() as usize, 123, 7), None);
        assert_eq!(diag::spinner_value(usize::MAX, 123, 8), None);
    }
}

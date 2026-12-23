//! 6B: adjust the pending automatic reset before the native transform is consumed.
use super::*;
type Pos = [f32; 3];
type Node = [f32; 4];
#[derive(Default)]
struct Recovery {
    road: Vec<Node>,
    watches: HashMap<usize, Watch>,
    cooldown: f32,
    forced: HashMap<usize, f32>,
    level_reset: HashMap<usize,f32>,
    race: usize,
    human: usize,
    ai: Vec<usize>,
    reservations: Vec<(f32, Pos)>,
    last: f32,
    reports: u32,
    anchors: HashMap<usize, (f32, (usize, f32))>,
}
static STATE: Mutex<Option<Recovery>> = Mutex::new(None);
pub fn load(path: &[Node]) {
    REQUEST.store(0, Ordering::Relaxed);
    if let Ok(mut s) = STATE.lock() {
        *s = if path.len() >= 8 {
            Some(Recovery {
                road: path.to_vec(),
                ..Default::default()
            })
        } else {
            None
        };
    }
}
pub fn grid(race: usize, human: usize, ai: &[usize]) {
    if let Ok(mut guard) = STATE.lock() {
        if let Some(s) = guard.as_mut() {
            log_debug(&format!(
                "[6B] grid ai={} nodes={} installed={} monitor={}",
                ai.len(),
                s.road.len(),
                INSTALLED.load(Ordering::Relaxed),
                ACTIVE.load(Ordering::Relaxed)
            ));
            REQUEST.store(0, Ordering::Relaxed);
            s.watches.clear();
            s.forced.clear();
            s.level_reset.clear();
            s.cooldown = 0.;
            s.last = 0.;
            s.race = race;
            s.human = human;
            s.ai = ai.to_vec();
            s.anchors.clear();
            s.reservations.clear();
        }
    }
}
pub fn observe(t: f32, samples: &[(usize, Pos, Pos)]) {
    let Ok(mut guard) = STATE.try_lock() else {
        return;
    };
    let Some(s) = guard.as_mut() else { return };
    if t < s.last {
        s.anchors.clear();
        s.reservations.clear();
    }
    if t < s.last || t - s.last > 0.4 {
        s.watches.clear();
        s.forced.clear();
        s.level_reset.clear();
        s.cooldown = 0.;
        REQUEST.store(0, Ordering::Relaxed);
    }
    s.last = t;
    let enabled = ACTIVE.load(Ordering::Relaxed)
        && t > 1.
        && s.human >= 65536
        && s.race >= 65536
        && PLAYER1_OBJ.load(Ordering::Relaxed) == s.human
        && unsafe { safe_read_u32(0x004e9804) } == Some(s.race as u32);
    let mut request = None;
    for &(id, pos, _) in samples {
        if !s.ai.contains(&id) {
            continue;
        }
        if let Some(a) = project(&s.road, pos) {
            s.anchors.insert(id, (t, a));
            if enabled && id != s.human && id >= 65536 && !trace6f::native(id) {
                let w = s.watches.entry(id).or_default();
                if w.stuck(&s.road, a, t, pos)
                    && !pace::protect_reverse(t-w.since,trace6f::recent_reverse(id,t) || pace::group::recent(id,t))
                    && t >= s.cooldown
                    && request.is_none()
                    && unsafe { safe_read_u32(id + 0x58) }.is_some_and(|x| x & 255 == 0)
                {
                    if pace::skill_active() && unsafe { finished(s.race,id) } {
                        s.watches.remove(&id);
                        continue;
                    }
                    let field: Vec<_> = samples
                        .iter()
                        .filter(|v| v.0 != id)
                        .map(|v| v.1)
                        .chain(s.reservations.iter().filter(|r| r.0 > t).map(|r| r.1))
                        .collect();
                    if !field.is_empty() && choose_behind(&s.road, a, &field, 1.8).is_some() {
                        request = Some((id, pos));
                    }
                }
            }
        }
    }
    if let Some((id, pos)) = request {
        s.forced.insert(id, t);
        s.watches.remove(&id);
        s.cooldown = t + 1.2;
        REQUEST.store(id, Ordering::Release);
        log_debug(&format!("[6C] stuck t={t:.2} id={id:x} pos={pos:.2?}"));
    } else if t + 0.9 >= s.cooldown {
        REQUEST.store(0, Ordering::Release);
    }
}
fn clear(p: Pos, field: &[Pos]) -> bool {
    field
        .iter()
        .all(|q| (q[2] - p[2]).abs() > 0.52 || pace::dist(*q, p) > 1.45)
}
// Project onto segments, not isolated vertices. The height constraint
// disambiguates overpasses; walk backwards in spline order only.
pub(crate) fn project(road: &[Node], p: Pos) -> Option<(usize, f32)> {
    let mut best = 16.;
    let mut found = None;
    for (i, &[x, y, z, _]) in road.iter().enumerate() {
        let [a, b, c, _] = road[(i + 1) % road.len()];
        let (u, v) = (a - x, b - y);
        let len2 = u * u + v * v;
        if !(0.0001..=100.).contains(&len2) {
            continue;
        }
        let f = (((p[0] - x) * u + (p[1] - y) * v) / len2).clamp(0., 1.);
        let dz = p[2] - 0.075 - (z + f * (c - z));
        if dz.abs() > 0.40 {
            continue;
        }
        let d = (p[0] - x - f * u).powi(2) + (p[1] - y - f * v).powi(2) + 16. * dz * dz;
        if d < best {
            best = d;
            found = Some((i, f))
        }
    }
    found
}
fn choose(road: &[Node], at: (usize, f32), field: &[Pos]) -> Option<(Pos, f32)> {
    choose_behind(road, at, field, 0.)
}
fn choose_behind(
    road: &[Node],
    at: (usize, f32),
    field: &[Pos],
    minimum: f32,
) -> Option<(Pos, f32)> {
    let (mut i, mut f) = at;
    let mut back = 0.;
    for _ in 0..road.len() {
        let [x, y, z, _] = road[i];
        let [a, b, c, _] = road[(i + 1) % road.len()];
        let (u, v) = (a - x, b - y);
        let len = u.hypot(v);
        if !(0.01..=10.).contains(&len) || (c - z).abs() > 0.30 * len {
            break;
        }
        let end = back + len * f;
        while back <= end && back <= 12. {
            let frac = (end - back) / len;
            for side in [0., 0.55, -0.55, 0.9, -0.9] {
                let p = [
                    x + u * frac + side * v / len,
                    y + v * frac - side * u / len,
                    z + (c - z) * frac + 0.09,
                ];
                if back >= minimum && clear(p, field) {
                    return Some((p, v.atan2(u) - std::f32::consts::FRAC_PI_2));
                }
            }
            back += 0.5;
        }
        if end >= 12. {
            break;
        }
        // Continue from the segment boundary without skipping earlier lanes.
        back = end;
        i = (i + road.len() - 1) % road.len();
        f = 1.;
    }
    None
}
unsafe fn finished(race:usize,id:usize)->bool{
    let Some(cp)=safe_read_u32(race+0x6fc).filter(|v|*v>=65536) else{return false};
    cp_roster(cp as usize).into_iter().any(|(entry,driver)|driver==id && entry>=65536 &&
        safe_read_u32(entry+0xa8).is_some_and(|v|v&255!=0))
}
fn repeated_level(last:Option<f32>,t:f32)->bool{
    last.is_some_and(|prev|(0.1..=2.0).contains(&(t-prev)))
}
unsafe fn adjust(player: usize) -> Option<bool> {
    let mut guard = STATE.try_lock().ok()?;
    let s = guard.as_mut()?;
    if player < 65536
        || player == s.human
        || s.human < 65536
        || !s.ai.contains(&player)
        || s.race < 65536
        || safe_read_u32(0x004e9804)? as usize != s.race
        || PLAYER1_OBJ.load(Ordering::Relaxed) != s.human
    {
        return None;
    }
    let cp = safe_read_u32(s.race + 0x6fc)? as usize;
    if cp < 65536 {
        return None;
    }
    let t = safe_read_f32(cp + 4)?;
    if !t.is_finite() || t <= 0. {
        return None;
    }
    if t < s.last {
        s.reservations.clear()
    }
    s.last = t;
    s.reservations.retain(|(until, _)| *until > t);
    let (x, y, z) = diagrec::car_pos(player)?;
    let here = [x, y, z];
    let at = project(&s.road, here);
    let native = [
        safe_read_f32(player + 0x64)?,
        safe_read_f32(player + 0x68)?,
        safe_read_f32(player + 0x6c)?,
    ];
    let mut field: Vec<_> = s.reservations.iter().map(|r| r.1).collect();
    let mut seen = false;
    for (_, id) in cp_roster(cp) {
        if id == player {
            seen = true;
            continue;
        }
        if id < 65536 {
            continue;
        }
        let (a, b, c) = diagrec::car_pos(id)?;
        field.push([a, b, c]);
    }
    if !seen || field.is_empty() {
        return None;
    }
    let forced = s
        .forced
        .get(&player)
        .is_some_and(|start| t >= *start && t - *start < 1.5);
    s.watches.remove(&player);
    let occupied = !clear(native, &field);
    let level = (native[2] - here[2]).abs() > 0.45;
    if !forced
        && !level
        && !occupied
        && native.iter().all(|v| v.is_finite())
        && project(&s.road, native).is_some()
    {
        s.reservations.push((t + 0.4, native));
        return None;
    }
    // If the car is airborne, use the last reliable projection rather than the road below.
    let at = at.or_else(|| {
        s.anchors
            .get(&player)
            .copied()
            .filter(|(time, _)| t >= *time && t - *time < 3.)
            .map(|(_, a)| a)
    });
    let at = at.or_else(|| {
        if occupied && !level {
            project(&s.road, native)
        } else {
            None
        }
    });
    let elevated_retry=level && pace::skill_active() && repeated_level(s.level_reset.get(&player).copied(),t);
    let chosen = at.and_then(|a| {
        if elevated_retry {
            // Search backwards on this same branch, never advance past a checkpoint.
            choose_behind(&s.road,a,&field,4.5).or_else(||choose_behind(&s.road,a,&field,1.8)).or_else(||choose(&s.road,a,&field))
        } else if forced {
            choose_behind(&s.road, a, &field, 1.8)
        } else {
            choose(&s.road, a, &field)
        }
    });
    if at.is_none() && !occupied && native.iter().all(|v| v.is_finite()) {
        return None;
    }
    if s.reports < 80 {
        log_debug(&format!("[6B] t={t:.3} ai={player:x} pos={here:.2?} native={native:.2?} forced={forced} busy={occupied} level={level} chosen={chosen:.2?}"));
        s.reports += 1;
    }
    let Some((pos, yaw)) = chosen else {
        // Hold the middle of the existing fade and retry on the next update.
        ptr::write_unaligned((player + 0x5c) as *mut f32, 0.30);
        return Some(true);
    };
    for (j, value) in pos.into_iter().chain([0., 0., yaw]).enumerate() {
        ptr::write_unaligned((player + 0x64 + j * 4) as *mut f32, value);
    }
    if level {
        s.level_reset.insert(player,t);
        if elevated_retry {log_debug(&format!("[6F7] level retry t={t:.2} pos={pos:.2?}"));}
    }
    s.reservations.push((t + 0.4, pos));
    Some(false)
}
unsafe extern "C" fn wait_for_space(player: usize) -> u32 {
    adjust(player).unwrap_or(false) as u32
}
// 1.11B Player update, after the fade test and before SetTransform.
// ESI is Player*. Keep the original initialization, CP accounting and collision flow.
#[unsafe(naked)]
unsafe extern "C" fn before_reset() {
    core::arch::naked_asm!(
        "pushad","push esi","call {check}","add esp,4","test eax,eax","popad","jnz 2f",
        "mov edx,dword ptr [0x004e9804]","push 0x424328","ret",
        "2:","push 0x424414","ret",check=sym wait_for_space
    )
}
static INSTALLED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
pub unsafe fn install() {
    let site = 0x424322usize;
    if std::slice::from_raw_parts(site as *const u8, 9)
        == [0x8b, 0x15, 4, 0x98, 0x4e, 0, 0x8b, 0x4e, 0x34]
        && site_calls(0x424357, VA_CAR_RESET_TO_TRANSFORM)
        && std::slice::from_raw_parts(0x424414 as *const u8, 3) == [0xd9, 0x46, 0x5c]
    {
        patch_rel32(site, 0xe9, before_reset as *const () as usize);
        let gate = 0x423002usize;
        if *(site as *const u8) == 0xe9
            && std::slice::from_raw_parts(gate as *const u8, 6) == [0x8b, 0x96, 0x88, 0x59, 0, 0]
            && std::slice::from_raw_parts(0x422fc2 as *const u8, 4) == [0x6a, 0, 0x8b, 0xce]
            && site_calls(0x422fc6, 0x423c50)
        {
            patch_rel32(gate, 0xe9, request_reset as *const () as usize);
            ACTIVE.store(*(gate as *const u8) == 0xe9, Ordering::Relaxed);
        }
        INSTALLED.store(*(site as *const u8) == 0xe9, Ordering::Relaxed);
    }
}
#[test]
fn levels_and_occupancy() {
    let r = [
        [0., -3., 0., 10.],
        [0., 3., 0., 10.],
        [9., 3., 0., 10.],
        [9., 0., 1., 10.],
        [-9., 0., 1., 10.],
        [-9., -3., 0., 10.],
    ];
    let mut r = r.to_vec();
    r.insert(4, [0., 0., 1., 10.]);
    let p = [0., 0., 1.08];
    let low = [0., 0., 0.08];
    let a = project(&r, p).unwrap();
    let b = project(&r, low).unwrap();
    let (top, _) = choose(&r, a, &[low]).unwrap();
    assert!(top[2] > 1. && choose(&r, b, &[top]).unwrap().0[2] < 0.1);
    let (second, _) = choose(&r, a, &[top]).unwrap();
    assert!(second[0] > 1.45 && second[2] > 1.);
    assert!(project(&r, [0., 0., 4.]).is_none());
    assert!(choose(
        &r,
        a,
        &(0..=10).map(|i| [i as f32, 0., 1.]).collect::<Vec<_>>()
    )
    .is_none());
}

#[test]
fn recorded_bridge_recovery() {
    let Ok(root) = std::env::var("BSR_6B_REPLAY") else {
        return;
    };
    let game = std::path::Path::new(&root);
    let road = pace::parse(&std::fs::read(game.join("Jobs/zz0003-100-0.brake")).unwrap()).unwrap();
    let mut checked = 0;
    for name in [
        "1797776891257-28188-1",
        "1797776973124-28188-2",
        "1797777033472-20448-0",
    ] {
        let data = std::fs::read(game.join(format!("Telemetry6A/{name}.bsr6"))).unwrap();
        let rows = data.splitn(2, |v| *v == 10).nth(1).unwrap();
        let mut last = Vec::<Pos>::new();
        for frame in rows.chunks_exact(84 * 31) {
            let mut cars = vec![[0.; 3]; 31];
            for row in frame.chunks_exact(84) {
                let value = |j: usize| f32::from_le_bytes(row[j..j + 4].try_into().unwrap());
                cars[row[4] as usize] = [value(16), value(20), value(24)];
            }
            if !last.is_empty() {
                for k in [9, 11] {
                    if pace::dist(last[k], cars[k]) < 10. || last[k][2] < 1. || cars[k][2] > 0.4 {
                        continue;
                    }
                    let field: Vec<_> = last
                        .iter()
                        .enumerate()
                        .filter(|(i, _)| *i != k)
                        .map(|(_, p)| *p)
                        .collect();
                    let at = project(&road, last[k]).unwrap();
                    let (p, yaw) = choose(&road, at, &field).unwrap();
                    println!(
                        "{name} car={k} old={:.2?} new={p:.2?} yaw={yaw:.2}",
                        cars[k]
                    );
                    assert!(p[2] > 1. && clear(p, &field) && yaw.is_finite());
                    checked += 1;
                }
            }
            last = cars;
            if checked % 2 == 0 && last[11][2] < 0.4 {
                break;
            }
        }
    }
    assert_eq!(checked, 6);
}

static REQUEST: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
static ACTIVE: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
// ESI is Player*. Consume once before entering the game's own push 0 / reset path.
// That path rejoins this site after updating the native timer.
#[unsafe(naked)]
unsafe extern "C" fn request_reset() {
    core::arch::naked_asm!(
 "cmp esi,dword ptr [{req}]","jne 2f","mov dword ptr [{req}],0",
 "cmp byte ptr [esi+0x58],0","jne 2f","push 0x422fc2","ret",
 "2:","mov edx,dword ptr [esi+0x5988]","push 0x423008","ret",req=sym REQUEST)
}
#[derive(Default)]
struct Watch {
    last: Option<((usize, f32), Pos, f32)>,
    since: f32,
    progress: f32,
}
impl Watch {
    fn stuck(&mut self, road: &[Node], a: (usize, f32), t: f32, p: Pos) -> bool {
        let old = self.last.replace((a, p, t));
        let Some(((i, f), q, prev)) = old else {
            self.since = t;
            return false;
        };
        let n = road.len();
        let length = |k: usize| {
            let x = road[k];
            let y = road[(k + 1) % n];
            (x[0] - y[0]).hypot(x[1] - y[1])
        };
        let (j, g) = a;
        let ds = if i == j {
            (g - f) * length(i)
        } else if (i + 1) % n == j {
            (1. - f) * length(i) + g * length(j)
        } else if (j + 1) % n == i {
            -f * length(i) - (1. - g) * length(j)
        } else {
            10.
        };
        // Lateral wheelspin and repeated shuffling do not count as forward progress.
        self.progress += ds;
        if !(0.001..=0.35).contains(&(t - prev))
            || pace::dist(p, q) > 1.4
            || ds.abs() > 1.4
            || self.progress.abs() > 2.4
            || (p[2] - q[2]).abs() > 0.3
        {
            self.since = t;
            self.progress = 0.;
        }
        t - self.since >= 7.5 && ds.abs() < (t - prev) * 1.5
    }
}

#[test]
fn replay_6b_stalls() {
    let Ok(root) = std::env::var("BSR_6B_REPLAY") else {
        return;
    };
    let game = std::path::Path::new(&root);
    let road = pace::parse(&std::fs::read(game.join("Jobs/zz0003-100-0.brake")).unwrap()).unwrap();
    for (name, expected) in [
        ("1797777955334-12608-0", &[18usize, 19][..]),
        ("1797778020409-12608-1", &[20usize][..]),
    ] {
        let data = std::fs::read(game.join(format!("Telemetry6A/{name}.bsr6"))).unwrap();
        let mut watches = HashMap::<usize, Watch>::new();
        let mut found = HashMap::new();
        for frame in data
            .splitn(2, |v| *v == 10)
            .nth(1)
            .unwrap()
            .chunks_exact(84 * 31)
            .step_by(5)
        {
            let mut cars = [[0.; 3]; 31];
            for row in frame.chunks_exact(84) {
                let v = |i: usize| f32::from_le_bytes(row[i..i + 4].try_into().unwrap());
                cars[row[4] as usize] = [v(16), v(20), v(24)];
            }
            let t = f32::from_le_bytes(frame[..4].try_into().unwrap());
            if t < 1. {
                continue;
            }
            for (id, &p) in cars[..30].iter().enumerate() {
                let Some(a) = project(&road, p) else { continue };
                if watches.entry(id).or_default().stuck(&road, a, t, p) && !found.contains_key(&id)
                {
                    let field = cars
                        .iter()
                        .enumerate()
                        .filter(|(k, _)| *k != id)
                        .map(|(_, q)| *q)
                        .collect::<Vec<_>>();
                    if let Some((q, _)) = choose_behind(&road, a, &field, 1.8) {
                        assert!(clear(q, &field));
                        found.insert(id, (t, p, q));
                    }
                }
            }
        }
        println!("{name} {found:.2?}");
        for k in expected {
            assert!(found[k].0 < 15. && found[k].2[2] > 1.);
        }
    }
}

#[test]
fn retry_window(){
 assert!(!repeated_level(None,1.));
 assert!(repeated_level(Some(53.4),54.2));
 assert!(!repeated_level(Some(53.4),56.));
 assert!(!repeated_level(Some(53.4),0.));
}

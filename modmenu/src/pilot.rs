//! 6E.1. One registered MID opponent, simulation clock only.
use super::*;
#[path = "avoid_static.rs"]
mod avoid_static;
#[path = "duel.rs"]
mod duel;
#[path = "rejoin.rs"]
mod rejoin;
#[path = "rescue.rs"]
mod rescue;
type Road = [[f32; 4]];
type Command = [f64; 3];
const OVAL: &str = "50fe518c054e49b8943b0c3beaaeafe1c7411c2c53a22d73db3a3e63c5b3bb44";
#[derive(Default)]
pub(super) struct Trial {
    capture: Option<&'static str>,
    rejoin: rejoin::Rejoin,
    pub(super) drive: bool,
    avoid: bool,
    moving: bool,
    race: usize,
    human: usize,
    pub(super) id: usize,
    phys: usize,
    pub(super) stopped: bool,
    last: f32,
    report: f32,
    steps: u32,
    controller: Controller,
}
#[derive(Default)]
struct Controller {
    release: rejoin::Release,
    prior: Option<(f32, Pos, usize)>,
    speed: f32,
    command: Command,
    goal: f32,
    obstacle: avoid_static::Avoid,
    duel: duel::Duel,
    rescue: rescue::Rescue,
}
pub(crate) fn arm(sel: Option<records::Selection>, key: &str) {
    let Ok(mode) = std::fs::read("Jobs/6e1.mode") else {
        return;
    };
    let drive = match mode.as_slice() {
        b"drive" | b"avoid" | b"duel" | b"battle" => true,
        b"shadow" | b"native" | b"hybrid" | b"smart" | b"tempo" | b"group" | b"bridge" | b"handoff" | b"skill" => false,
        _ => return,
    };
    let Some(s) = sel else { return };
    let uid = std::fs::read_to_string("climate.tsv").unwrap_or_default();
    if s.oem.is_some()
        || s.practice
        || s.class != 3
        || s.dir != 0
        || s.tag != 100
        || key != format!("zz{:04x}", s.pos + 1)
        || uid
            .lines()
            .nth(s.pos)
            .and_then(|line| line.split('\t').next())
            != Some(OVAL)
    {
        log_debug("[6E1] off selection");
        return;
    }
    if let Ok(mut g) = STATE.lock() {
        if let Some(p) = g.as_mut().filter(|p| p.path.len() == 176) {
            if matches!(mode.as_slice(), b"group"|b"bridge"|b"handoff"|b"skill") {
                p.group.armed=std::fs::read("Jobs/6f.mode").ok().as_deref()==Some(mode.as_slice());
                p.bridge=Default::default();
                if mode!=b"group" && p.group.armed {
                    p.bridge.prepare(&p.path);
                    p.bridge.smooth=matches!(mode.as_slice(),b"handoff"|b"skill");
                    p.bridge.skill=mode==b"skill";
                    log_debug(&format!("[6F6] spans={}",p.bridge.count()));
                }
                return;
            }
            let capture = match (mode.as_slice(), std::fs::read("Jobs/6f.mode").as_deref()) {
                (b"native", Ok(b"native")) => Some("native"),
                (b"tempo", Ok(b"tempo")) => Some("tempo"),
                (b"smart", Ok(b"smart")) => Some("smart"),
                (b"hybrid", Ok(b"hybrid")) => Some("hybrid"),
                (b"battle", Ok(b"battle")) => Some("battle"),
                _ => None,
            };
            if matches!(mode.as_slice(), b"native" | b"hybrid" | b"smart" | b"tempo") && capture.is_none() {
                return;
            }
            p.trial = Some(Trial {
                capture,
                drive,
                avoid: matches!(mode.as_slice(), b"avoid" | b"duel" | b"battle"),
                moving: matches!(mode.as_slice(), b"duel" | b"battle"),
                controller: Controller {
                    duel: duel::Duel::new(mode == b"battle"),
                    ..Default::default()
                },
                ..Default::default()
            });
            log_debug(&format!(
                "[6E1] selected drive={drive} key={key} mode={}",
                String::from_utf8_lossy(&mode)
            ));
        }
    }
}
pub(crate) fn grid(race: usize, human: usize, ai: &[usize]) {
    trace6f::close();
    if let Ok(mut g) = STATE.lock() {
        if let Some(p)=g.as_mut().filter(|p|p.group.armed){
            p.cars=[Motion::default();32];
            p.released=false;
            let ok=p.group.bind(race,human,ai);
            if p.bridge.skill && ok {
                let tier=IN_GAME_AI_TIER.load(Ordering::Relaxed);
                log_debug(&format!("[6F7] tier={tier} profile={:?}",corner::profile(tier)));
            }
            log_debug(&format!("[6F5] group bound={ok} ai={} tier={}",ai.len(),IN_GAME_AI_TIER.load(Ordering::Relaxed)));
            return;
        }
        if let Some(a) = g.as_mut().and_then(|p| p.trial.as_mut()) {
            *a = Trial {
                drive: a.drive,
                capture: a.capture,
                avoid: a.avoid,
                moving: a.moving,
                controller: Controller {
                    duel: duel::Duel::new(a.controller.duel.battle),
                    ..Default::default()
                },
                ..Default::default()
            };
            if ai.len() == 1 && race >= 65536 && human >= 65536 && ai[0] >= 65536 && ai[0] != human
            {
                a.id = ai[0];
                a.race = race;
                a.human = human;
                if let Some(mode) = a.capture {
                    trace6f::bind(a.id, mode);
                }
                log_debug(&format!("[6E1] bound ai={:x} drive={}", a.id, a.drive));
            } else {
                log_debug("[6E1] off grid requires 1 AI");
            }
        }
    }
}
fn forward(p: Pos, w: [f32; 8]) -> Option<[f32; 2]> {
    if !w.iter().chain(p.iter()).all(|x| x.is_finite()) {
        return None;
    }
    let axis = |k: usize| ((w[k] - w[k + 4]) + (w[k + 2] - w[k + 6])) * 0.5;
    let (x, y) = (axis(0), axis(1));
    let len = x.hypot(y);
    let center = |k: usize| (w[k] + w[k + 2] + w[k + 4] + w[k + 6]) * 0.25 - p[k];
    if !(0.42..0.60).contains(&len) || center(0).hypot(center(1)) > 0.42 {
        return None;
    }
    Some([x / len, y / len])
}
impl Controller {
    fn step(&mut self, road: &Road, t: f32, p: Pos, w: [f32; 8]) -> Result<Command, &'static str> {
        if !t.is_finite() || road.len() < 8 {
            return Err("clock/path");
        }
        let [fx, fy] = forward(p, w).ok_or("wheels")?;
        let dt = self.prior.map_or(0.04, |r| t - r.0);
        if !(0.0..=0.18).contains(&dt) {
            return Err("stale");
        }
        if dt < 0.022 {
            return Ok(self.command);
        }
        let (i, f) = recovery::project(road, p).ok_or("projection")?;
        let n = road.len();
        if let Some((_, q, j)) = self.prior {
            let k = i.abs_diff(j);
            let v = dist(p, q) / dt;
            if k.min(n - k) > 3 || !v.is_finite() || v > 23. || (p[2] - q[2]).abs() > 0.45 {
                return Err("jump");
            }
            self.rescue.longitudinal = ((p[0] - q[0]) * fx + (p[1] - q[1]) * fy) / dt;
            self.speed += (v - self.speed) * (dt / (dt + 0.035));
        }
        let here = road[i];
        let next = road[(i + 1) % n];
        let dx = next[0] - here[0];
        let dy = next[1] - here[1];
        let len = dx.hypot(dy);
        if len < 0.01 || !self.duel.battle && (fx * dx + fy * dy) / len < 0.12 {
            return Err("heading");
        }
        let lateral = ((p[0] - here[0]) * dy - (p[1] - here[1]) * dx) / len;
        if lateral.abs() > if self.duel.battle { 2.1 } else { 1.68 } {
            return Err("off-road");
        }
        self.prior = Some((t, p, i));
        if self.duel.battle {
            let dot = (fx * dx + fy * dy) / len;
            let right = (fx * dy - fy * dx) / len;
            let front = self.rescue.other.is_some_and(|q| {
                (q[2] - p[2]).abs() < 0.45 && (q[0] - p[0]) * fx + (q[1] - p[1]) * fy > 0.
            });
            if let Some(cmd) = self.release.step(
                t,
                dt,
                self.rescue.longitudinal,
                lateral,
                dot,
                right,
                self.obstacle.active,
                front,
            ) {
                self.goal = 0.;
                self.command = cmd;
                return Ok(cmd);
            }
            if let Some(cmd) = self.rescue.update(
                t,
                dt,
                p,
                [fx, fy],
                lateral,
                (fx * dx + fy * dy) / len,
                (fx * dy - fy * dx) / len,
                self.command,
                self.duel.stop || self.obstacle.active.is_some_and(|a| a.stop),
            )? {
                self.command = cmd;
                self.goal = 0.;
                return Ok(cmd);
            }
        }
        // Pure pursuit in metres along the current deck. Preview braking before the bend.
        let pass = if self.duel.phase == duel::Phase::Pass {
            None
        } else {
            self.obstacle.active
        };
        let look = (1.35 + 0.23 * self.speed).clamp(1.35, 3.55);
        let mut point = None;
        let mut along = -len * f;
        let mut target = pass.map_or(8.2, |a| a.limit().min(8.2));
        if let Some(cap) = self.duel.cap {
            target = target.min(cap);
        }
        for j in i..i + n.min(32) {
            let a = road[j % n];
            let b = road[(j + 1) % n];
            let l = (b[0] - a[0]).hypot(b[1] - a[1]);
            if !(0.01..=10.).contains(&l) {
                return Err("segment");
            }
            if point.is_none() && along + l >= look {
                let part = ((look - along) / l).clamp(0., 1.);
                let mut aim = [a[0] + part * (b[0] - a[0]), a[1] + part * (b[1] - a[1])];
                let shift = pass.map_or(self.duel.shift, |a| a.shift(look));
                if shift.abs() > 0.0001 {
                    let normal = avoid_static::normal(road, j, part);
                    for k in 0..2 {
                        aim[k] += shift * normal[k];
                    }
                }
                point = Some(aim);
            }
            target = target.min(((a[3] * 0.79).powi(2) + 6.0 * (along - 1.0).max(0.)).sqrt());
            along += l;
            if along > 16. {
                break;
            }
        }
        let [x, y] = point.ok_or("preview")?;
        let (x, y) = (x - p[0], y - p[1]);
        if x * fx + y * fy < 0.1 && self.duel.battle {
            self.command = [
                (0.74 * ((dx * fy - dy * fx) / len)).clamp(-0.74, 0.74) as f64,
                if self.speed < 1.6 && !self.duel.stop {
                    0.25
                } else {
                    0.
                },
                if self.speed > 2. && self.rescue.longitudinal > 0.3 {
                    0.45
                } else {
                    0.
                },
            ];
            return Ok(self.command);
        }
        if x * fx + y * fy < 0.1 {
            return Err("target behind");
        }
        let curvature = 2. * (x * fy - y * fx) / (x * x + y * y).max(0.2);
        let steer = (1.22 * curvature).clamp(-0.74, 0.74);
        target = target.min((6.2 / curvature.abs().max(0.01)).sqrt().max(2.7));
        let error = target - self.speed;
        let brake = if self.duel.stop || pass.is_some_and(|a| a.stop) {
            0.92
        } else {
            ((-error - 0.18) * 0.46).clamp(0., 0.88)
        };
        let gas = if brake > 0. {
            0.
        } else {
            (0.30 + 0.27 * error).clamp(0., 0.86)
        };
        let brake = if self.duel.battle && self.rescue.longitudinal < 0.28 {
            0.
        } else {
            brake
        };
        let cmd = [steer as f64, gas as f64, brake as f64];
        if !cmd.iter().all(|v| v.is_finite()) {
            return Err("nonfinite");
        }
        self.goal = target;
        self.command = cmd;
        Ok(cmd)
    }
}
impl Trial {
    pub(super) unsafe fn apply(&self, p: *mut f64, old: Command, cmd: Command) -> Option<Inputs> {
        if self.stopped || !self.drive || self.rejoin.start.is_some() {
            return None;
        }
        ptr::copy_nonoverlapping(cmd.as_ptr(), p, 3);
        Some(Inputs(p, old))
    }
    pub(super) fn stop(&mut self, why: &str, t: f32) {
        if !self.stopped {
            log_debug(&format!(
                "[6E1] fallback t={t:.3} steps={} reason={why}",
                self.steps
            ));
        }
        self.stopped = true;
    }
    pub(super) unsafe fn compute(
        &mut self,
        road: &Road,
        t: f32,
        pos: Pos,
        old: Command,
    ) -> Result<Command, &'static str> {
        if !t.is_finite()
            || CURRENT_RACE_PTR.load(Ordering::Relaxed) != self.race
            || PLAYER1_OBJ.load(Ordering::Relaxed) != self.human
            || !old.iter().all(|x| x.is_finite())
            || t < self.last
        {
            return Err("session");
        }
        let car = safe_read_u32(self.id + 0x34).ok_or("car")? as usize;
        let phys = safe_read_u32(VA_CUR_CAR_PHYSICS).ok_or("phys")? as usize;
        if car < 65536
            || phys < 65536
            || phys == PLAYER1_PHYS.load(Ordering::Relaxed)
            || safe_read_u32(car + 0xc8) != Some(phys as u32)
            || (self.phys != 0 && self.phys != phys)
        {
            return Err("identity");
        }
        let flag = safe_read_u32(self.id + 0x58).ok_or("reset state")? & 255 != 0;
        let pending = self.controller.duel.battle && (flag || self.rejoin.start.is_some());
        if t - self.last > (if pending { 1.5 } else { 0.18 }) && self.steps > 0 {
            return Err("session");
        }
        if flag && !pending {
            return Err("reset");
        }
        self.phys = phys;
        if t >= self.report {
            if std::fs::read("Jobs/6e1.mode").ok().as_deref()
                != Some(if self.controller.duel.battle {
                    &b"battle"[..]
                } else if self.moving {
                    &b"duel"[..]
                } else if self.avoid {
                    &b"avoid"[..]
                } else if self.drive {
                    &b"drive"[..]
                } else {
                    &b"shadow"[..]
                })
            {
                return Err("switch");
            }
        }
        if pending {
            self.last = t;
            if !self.rejoin.ready(
                flag,
                t,
                road,
                pos,
                if flag { [0.; 8] } else { trace6::wheels(car) },
            )? {
                if t >= self.report {
                    self.report = t + 0.1;
                }
                return Ok(old);
            }
            self.controller = Controller {
                duel: duel::Duel::new(true),
                ..Default::default()
            };
            self.report = t;
        }
        let step_dt = self.controller.prior.map_or(0., |q| t - q.0);
        let cmd = if self.controller.prior.is_some_and(|q| t - q.0 < 0.022) {
            self.controller.command
        } else {
            if self.avoid {
                let player = (|| {
                    if safe_read_u32(self.human + 0x58)? & 255 != 0 {
                        return None;
                    }
                    let car = safe_read_u32(self.human + 0x34)? as usize;
                    if car < 65536
                        || safe_read_u32(car + 0xc8)? as usize
                            != PLAYER1_PHYS.load(Ordering::Relaxed)
                    {
                        return None;
                    }
                    let (x, y, z) = diagrec::car_pos(self.human)?;
                    Some(([x, y, z], trace6::wheels(car)))
                })();
                self.controller.rescue.other = player.map(|q| q.0);
                let watch = &mut self.controller.obstacle;
                let before = watch.active;
                watch.observe(t, player, road, pos);
                if self.moving {
                    let d = &mut self.controller.duel;
                    let prev = d.phase;
                    d.observe(
                        road,
                        t,
                        pos,
                        self.controller.speed,
                        player,
                        watch.active.is_some(),
                    );
                    if d.phase != prev || (d.phase != duel::Phase::Clear && t >= self.report) {
                        d.report(t);
                    }
                }
                if let Some(a) = watch.active {
                    if before.is_none_or(|b| b.stop != a.stop) || t >= self.report {
                        log_debug(&format!(
                            "[6E2] t={t:.2} gap={:.2} offset={:.2} lane={:.2} min={:.2} stop={}",
                            a.gap, a.offset, a.lane, a.min, a.stop
                        ));
                    }
                } else if let Some(a) = before {
                    log_debug(&format!(
                        "[6E2] end t={t:.2} gap={:.2} min={:.2}",
                        a.gap, watch.last_min
                    ));
                }
            }
            self.controller.step(road, t, pos, trace6::wheels(car))?
        };
        self.last = t;
        self.steps += 1;
        if t >= self.report {
            self.report = t + 0.5;
            log_debug(&format!("[6E1] t={t:.3} dt_ms={:.1} ai={:x} v={:.2} goal={:.2} raw={old:.2?} cmd={cmd:.2?} drive={}",1000.*step_dt,self.id,self.controller.speed,self.controller.goal,self.drive));
        }
        Ok(cmd)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    pub(super) fn wheels(p: Pos, angle: f32) -> [f32; 8] {
        let (s, c) = angle.sin_cos();
        let mut w = [0.; 8];
        for i in 0..4 {
            let x = if i < 2 { 0.255 } else { -0.255 };
            let y = if i % 2 == 0 { 0.155 } else { -0.155 };
            w[2 * i] = p[0] + x * c - y * s;
            w[2 * i + 1] = p[1] + x * s + y * c;
        }
        w
    }
    pub(super) fn road() -> Option<Vec<[f32; 4]>> {
        let g = std::env::var("BSR_6B_REPLAY").ok()?;
        Some(
            parse(
                &std::fs::read(std::path::Path::new(&g).join("Jobs/zz0003-100-0.brake")).unwrap(),
            )
            .unwrap(),
        )
    }
    #[test]
    fn oval_model() {
        let Some(r) = road() else { return };
        // Simplified yaw lag and longitudinal dynamics. No collision or tire model.
        for (gain, lag, dt) in [
            (0.81f32, 0.11f32, 0.02f32),
            (0.66, 0.16, 0.033),
            (1., 0.08, 0.016),
        ] {
            let mut state = Controller::default();
            let mut pos = [4.737232, -17.705647, 0.848788];
            let mut angle = 0.45f32;
            let (mut speed, mut yaw, mut laps, mut last, mut peak) =
                (0f32, 0f32, 0, 175usize, 0f32);
            for k in 1..16000 {
                let t = k as f32 * dt;
                let (i, f) = recovery::project(&r, pos).unwrap();
                let a = r[i];
                let b = r[(i + 1) % r.len()];
                let err =
                    (pos[0] - a[0] - f * (b[0] - a[0])).hypot(pos[1] - a[1] - f * (b[1] - a[1]));
                peak = peak.max(err);
                pos[2] = a[2] + f * (b[2] - a[2]) + 0.065;
                if i < last && last - i > 100 {
                    laps += 1;
                }
                assert!(i == last || i == (last + 1) % r.len());
                last = i;
                if laps == 4 {
                    println!("6E1 gain={gain} 3 laps after first crossing t={t:.1} peak={peak:.2}");
                    break;
                }
                let [steer, gas, brake] = state.step(&r, t, pos, wheels(pos, angle)).unwrap();
                assert!(gas * brake == 0.);
                speed = (speed
                    + dt * (6. * gas as f32 - 9. * brake as f32 - 0.032 * speed * speed))
                    .max(0.);
                yaw += dt / (lag + dt) * (-gain * steer as f32 * speed - yaw);
                angle += dt * yaw;
                pos[0] += dt * speed * angle.cos();
                pos[1] += dt * speed * angle.sin();
            }
            assert_eq!(laps, 4);
            assert!(peak < 1.6);
        }
    }
    #[test]
    fn isolate() {
        let mut a = Trial::default();
        let old = [1.7, 0.2, 0.];
        let cmd = [-0.1, 0., 0.4];
        let mut input = old;
        unsafe {
            assert!(a.apply(input.as_mut_ptr(), old, cmd).is_none());
            assert_eq!(input, old);
            a.drive = true;
            let backup = a.apply(input.as_mut_ptr(), old, cmd).unwrap();
            assert_eq!(input, cmd);
            backup.restore();
            assert_eq!(input, old);
            a.stopped = true;
            assert!(a.apply(input.as_mut_ptr(), old, cmd).is_none());
            assert_eq!(input, old);
        }
    }
    #[test]
    fn rejection() {
        let r: Vec<_> = (0..20).map(|i| [i as f32, 0., 0., 8.]).collect();
        let p = [0., 0., 0.06];
        let mut c = Controller::default();
        assert!(c.step(&r, 0.1, p, [f32::NAN; 8]).is_err());
        assert!(c.step(&r, 0.1, p, wheels(p, 3.14)).is_err());
        assert!(c.step(&r, 0.1, p, wheels(p, 0.)).unwrap()[1] > 0.);
        assert_eq!(c.step(&r, 0.5, p, wheels(p, 0.)), Err("stale"));
        let q = [7., 0., 0.06];
        assert_eq!(c.step(&r, 0.14, q, wheels(q, 0.)), Err("jump"));
    }
    #[test]
    fn telemetry_start() {
        let Some(r) = road() else { return };
        let g = std::env::var("BSR_6B_REPLAY").unwrap();
        for name in ["1797802902700-30680-0", "1797803005609-30680-1"] {
            let data =
                std::fs::read(std::path::Path::new(&g).join(format!("Telemetry6A/{name}.bsr6")))
                    .unwrap();
            let mut c = Controller::default();
            for frame in data
                .splitn(2, |x| *x == 10)
                .nth(1)
                .unwrap()
                .chunks_exact(31 * 84)
                .take(100)
            {
                let row = frame.chunks_exact(84).find(|r| r[4] == 0).unwrap();
                let v = |i: usize| f32::from_le_bytes(row[i..i + 4].try_into().unwrap());
                c.step(
                    &r,
                    v(0),
                    [v(16), v(20), v(24)],
                    std::array::from_fn(|i| v(52 + i * 4)),
                )
                .unwrap();
            }
            assert!(c.prior.unwrap().0 > 1.8);
        }
    }
}

#[cfg(test)]
mod obstacle_tests {
    use super::tests::{road, wheels};
    use super::*;
    #[test]
    fn static_pass() {
        let Some(r) = road() else { return };
        let mut worst = 10f32;
        let mut peak = 0f32;
        let mut cases = 0;
        for (gain, lag, dt) in [
            (0.81f32, 0.11f32, 0.02f32),
            (0.66, 0.16, 0.033),
            (1., 0.08, 0.016),
        ] {
            for (index, offset) in [
                (44usize, 0.6f32),
                (45, -0.6),
                (44, 0.),
                (0, 0.),
                (174, 0.55),
                (158, -0.55),
                (117, 0.),
                (63, 0.),
                (64, -0.55),
                (65, 0.55),
                (77, 0.),
                (82, 0.),
                (45, 0.55),
            ] {
                let mut state = Controller::default();
                let norm = avoid_static::normal(&r, index, 0.);
                let mut obj = [
                    r[index][0] + offset * norm[0],
                    r[index][1] + offset * norm[1],
                    r[index][2] + 0.065,
                ];
                let heading = norm[1].atan2(norm[0]);
                if index == 45 && offset > 0. {
                    obj = [-1.121, 2.917, 1.086];
                }
                if index == 44 && offset > 0. {
                    obj = [0.355, 2.856, 1.10];
                }
                let start = (index + r.len() - 13) % r.len();
                let s = avoid_static::normal(&r, start, 0.);
                let mut pos = [r[start][0], r[start][1], r[start][2] + 0.065];
                let mut angle = s[0].atan2(-s[1]);
                let (mut speed, mut yaw, mut min, mut side, mut passed) =
                    (0f32, 0f32, 20f32, 0f32, false);
                for k in 1..1600 {
                    let t = k as f32 * dt;
                    let (i, f) = recovery::project(&r, pos).unwrap();
                    let a = r[i];
                    let b = r[(i + 1) % r.len()];
                    let err = (pos[0] - a[0] - f * (b[0] - a[0]))
                        .hypot(pos[1] - a[1] - f * (b[1] - a[1]));
                    peak = peak.max(err);
                    pos[2] = a[2] + f * (b[2] - a[2]) + 0.065;
                    state
                        .obstacle
                        .observe(t, Some((obj, wheels(obj, heading))), &r, pos);
                    if let Some(a) = state.obstacle.active {
                        if side == 0. {
                            side = a.lane.signum();
                        }
                        assert_eq!(side, a.lane.signum());
                        min = min.min(a.min);
                    }
                    if i == (index + 7) % r.len() {
                        assert!(err < 0.5);
                        passed = true;
                        break;
                    }
                    let [steer, gas, brake] = state.step(&r, t, pos, wheels(pos, angle)).unwrap();
                    speed = (speed
                        + dt * (6. * gas as f32 - 9. * brake as f32 - 0.032 * speed * speed))
                        .max(0.);
                    yaw += dt / (lag + dt) * (-gain * steer as f32 * speed - yaw);
                    angle += dt * yaw;
                    pos[0] += dt * speed * angle.cos();
                    pos[1] += dt * speed * angle.sin();
                }
                assert!(
                    passed && side != 0. && min > 0.85 && state.obstacle.active.is_none(),
                    "idx={index} gain={gain} pass={passed} min={min}"
                );
                if offset != 0. {
                    assert_eq!(side, -offset.signum());
                }
                worst = worst.min(min);
                cases += 1;
            }
        }
        println!("6E2 cases={cases} min={worst:.3} peak={peak:.3}");
    }
    #[test]
    fn last_second_stop() {
        let Some(r) = road() else { return };
        let p = [r[44][0], r[44][1], r[44][2] + 0.065];
        let q = [p[0] - 1.25, p[1], p[2]];
        let mut c = Controller::default();
        for t in [1., 1.4] {
            c.obstacle.observe(t, Some((q, wheels(q, 1.57))), &r, p);
        }
        assert!(c.obstacle.active.unwrap().stop);
        let cmd = c.step(&r, 1.4, p, wheels(p, std::f32::consts::PI)).unwrap();
        assert_eq!(cmd[1], 0.);
        assert!(cmd[2] > 0.8);
    }
    #[test]
    fn ignore_motion_and_lower_deck() {
        let Some(r) = road() else { return };
        let mut a = avoid_static::Avoid::default();
        let p = [r[40][0], r[40][1], r[40][2] + 0.06];
        for i in 0..50 {
            let q = [r[44][0] + i as f32 * 0.06, r[44][1], r[44][2] + 0.06];
            a.observe(i as f32 * 0.04, Some((q, wheels(q, 0.))), &r, p);
            assert!(a.active.is_none());
        }
        let q = [r[44][0], r[44][1], r[44][2] - 1.];
        for t in [3., 4.] {
            a.observe(t, Some((q, wheels(q, 0.))), &r, p);
            assert!(a.active.is_none());
        }
        let q = [r[44][0], r[44][1], r[44][2] + 0.065];
        for t in [5., 6.] {
            a.observe(t, Some((q, wheels(q, 0.))), &r, p);
        }
        assert!(a.active.is_some());
        a.observe(6.1, None, &r, p);
        assert!(a.active.is_none());
    }
}

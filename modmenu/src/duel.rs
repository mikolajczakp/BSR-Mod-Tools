//! 6E.3. Single moving player on Oval_01. All distances in road coordinates.
use super::*;
#[derive(Default, Debug, Clone, Copy, PartialEq)]
pub(super) enum Phase {
    #[default]
    Clear,
    Follow,
    Pass,
    Yield,
    Return,
}
#[derive(Default)]
pub(super) struct Duel {
    pub(super) battle: bool,
    pressure: f32,
    last: Option<(f32, (usize, f32), f32, Pos)>,
    since: f32,
    speed: f32,
    drift: f32,
    side: f32,
    until: f32,
    pub(super) phase: Phase,
    pub(super) shift: f32,
    pub(super) cap: Option<f32>,
    pub(super) stop: bool,
    gap: f32,
    offset: f32,
    min: f32,
}
fn offset(road: &Road, p: Pos, (i, f): (usize, f32)) -> f32 {
    let a = road[i];
    let b = road[(i + 1) % road.len()];
    let norm = avoid_static::normal(road, i, f);
    (p[0] - a[0] - f * (b[0] - a[0])) * norm[0] + (p[1] - a[1] - f * (b[1] - a[1])) * norm[1]
}
impl Duel {
    pub(super) fn new(battle: bool) -> Self {
        Self {
            battle,
            ..Self::default()
        }
    }
    pub(super) fn observe(
        &mut self,
        road: &Road,
        t: f32,
        p: Pos,
        v: f32,
        player: Option<(Pos, [f32; 8])>,
        stationary: bool,
    ) {
        let Some((q, w)) = player else {
            *self = Self::new(self.battle);
            return;
        };
        if !q.iter().chain(p.iter()).all(|x| x.is_finite()) {
            *self = Self::new(self.battle);
            return;
        }
        let (Some(a), Some(b)) = (recovery::project(road, p), recovery::project(road, q)) else {
            *self = Self::new(self.battle);
            return;
        };
        let y = offset(road, q, b);
        let Some((time, prev, old, origin)) = self.last.replace((t, b, y, q)) else {
            self.since = t;
            return;
        };
        let dt = t - time;
        let ds = avoid_static::distance(road, prev, b);
        if !(0.001..=0.18).contains(&dt)
            || ds.abs() > dt * 22. + 0.10
            || dist(q, origin) > dt * 23. + 0.10
            || (q[2] - origin[2]).abs() > 0.45
        {
            *self = Self::new(self.battle);
            return;
        }
        let k = if time == self.since {
            1.
        } else {
            dt / (dt + 0.16)
        };
        self.speed += k * (ds / dt - self.speed);
        self.drift += k * ((y - old) / dt - self.drift);
        self.gap = avoid_static::distance(road, a, b);
        self.offset = y;
        self.cap = None;
        self.stop = false;
        let gap = self.gap;
        if gap > 16. || gap < -8. || y.abs() > 1.95 || stationary && self.phase != Phase::Pass {
            self.clear();
            return;
        }
        if t - self.since < 0.24 {
            return;
        }
        let ours = offset(road, p, a);
        let rel = v - self.speed;
        let norm = avoid_static::normal(road, b.0, b.1);
        let cross = forward(q, w).map_or(0.5, |h| (h[0] * norm[0] + h[1] * norm[1]).abs().min(1.));
        let forecast = (y + self.drift * (gap / rel.max(1.)).clamp(0.25, 1.1)).clamp(-1.8, 1.8);
        let margin = 1.09 + 0.17 * cross;
        let mut tight = false;
        let mut ahead = 0.;
        for j in a.0..a.0 + 20 {
            let u = road[j % road.len()];
            let r = road[(j + 1) % road.len()];
            tight |= u[3] < 7.3;
            ahead += (u[0] - r[0]).hypot(u[1] - r[1]);
            if ahead > (gap + 3. + self.speed.max(0.) * 1.35).clamp(6., 24.) {
                break;
            }
        }
        let mut aim = 0.;
        let parallel = self.battle && gap.abs() < 1.45 && (ours - y).abs() > 0.76;
        if parallel && self.phase != Phase::Pass {
            self.phase = Phase::Pass;
            self.side = (ours - y).signum();
            self.min = dist(p, q);
            self.pressure = 0.;
        }
        if self.phase == Phase::Pass && gap < -2.4 {
            self.phase = Phase::Return;
        }
        if self.phase == Phase::Return && gap > 0.5 {
            self.clear();
        }
        if self.phase == Phase::Return {
            if self.shift.abs() < 0.03 {
                self.clear();
                return;
            }
        } else {
            if self.phase != Phase::Pass {
                if gap <= 0.
                    || self.speed < 0.25 && self.phase == Phase::Clear
                    || gap > 12.
                    || gap > 5. && rel < 0.35 && self.phase == Phase::Clear
                {
                    self.clear();
                    return;
                }
                let side = if (y + forecast).abs() < 0.12 {
                    if ours < 0. {
                        -1.
                    } else {
                        1.
                    }
                } else {
                    -(y + forecast).signum()
                };
                let room = 1.24 - (side * y).max(side * forecast);
                let can_pass = t >= self.until
                    && rel >= -0.15
                    && !tight
                    && self.speed < 5.55
                    && self.speed > 0.35
                    && self.drift.abs() < 0.85
                    && room >= margin
                    && gap > 1.55
                    && gap < (rel.max(0.) * 1.6 + 4.0).clamp(5., 11.);
                if can_pass {
                    self.side = side;
                    self.phase = Phase::Pass;
                    self.min = dist(p, q);
                } else if self.phase != Phase::Yield || t >= self.until {
                    self.phase = Phase::Follow;
                }
            }
            if self.phase == Phase::Pass {
                self.min = self.min.min(dist(p, q));
                let toward = (self.side * y).max(self.side * forecast);
                let danger = 1.24 - toward < 0.86 + 0.15 * cross || self.side * self.drift > 1.15;
                let risk = danger || tight && gap > 3. || self.speed > v + 1. && gap > 2.;
                self.pressure = if risk { self.pressure + dt } else { 0. };
                let urgent = gap < 2.6 && danger && !parallel;
                if gap > 1.1
                    && risk
                    && (!self.battle
                        || urgent
                        || !parallel && self.pressure >= if danger { 0.10 } else { 0.20 })
                {
                    self.pressure = 0.;
                    self.phase = Phase::Yield;
                    self.until = t + 1.1;
                } else {
                    aim = self.side * (margin + toward).clamp(0.58, 1.24);
                    self.cap = Some((self.speed + 2.55).clamp(3.55, 7.65));
                    // When already overlapping, do not steer back across the player's path.
                    if self.battle && gap.abs() < 1.75 {
                        aim = self.side * (1.16 + toward).clamp(0.65, 1.24);
                    }
                    if gap.abs() <= 1.1 && danger {
                        aim = self.side * 1.24;
                    }
                    if gap > 0. && gap < 2.1 && (ours - y).abs() < 0.81 && !parallel {
                        self.cap = Some((self.speed - 0.8).max(0.));
                        self.stop = gap < 1.20;
                    }
                }
            }
            if matches!(self.phase, Phase::Follow | Phase::Yield) {
                let spacing = 2.1 + 0.20 * self.speed.max(0.);
                let target = (self.speed + 0.85 * (gap - spacing)).clamp(0., 8.2);
                self.cap = Some(target);
                self.stop = gap < 1.35 || target < 0.15;
            }
        }
        let rate = if self.phase == Phase::Pass { 1.95 } else { 1.0 };
        self.shift += (aim - self.shift).clamp(-rate * dt, rate * dt);
    }
    fn clear(&mut self) {
        self.phase = Phase::Clear;
        self.shift = 0.;
        self.cap = None;
        self.stop = false;
        self.side = 0.;
        self.pressure = 0.;
    }
    pub(super) fn report(&self, t: f32) {
        log_debug(&format!("[6E3] t={t:.2} {:?} gap={:.2} offset={:.2} speed={:.2} drift={:.2} lane={:.2} min={:.2} stop={}",self.phase,self.gap,self.offset,self.speed,self.drift,self.shift,self.min,self.stop));
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::{road, wheels};
    use super::*;
    fn sample(r: &Road, mut s: f32, off: f32) -> (Pos, f32) {
        for i in 0..r.len() * 3 {
            let a = r[i % r.len()];
            let b = r[(i + 1) % r.len()];
            let len = (a[0] - b[0]).hypot(a[1] - b[1]);
            if s <= len {
                let f = s / len;
                let n = avoid_static::normal(r, i % r.len(), f);
                return (
                    [
                        a[0] + f * (b[0] - a[0]) + off * n[0],
                        a[1] + f * (b[1] - a[1]) + off * n[1],
                        a[2] + f * (b[2] - a[2]) + 0.065,
                    ],
                    n[0].atan2(-n[1]),
                );
            }
            s -= len;
        }
        panic!()
    }
    #[test]
    fn overtake() {
        run(false)
    }
    #[test]
    fn battle() {
        run(true)
    }
    fn run(battle: bool) {
        let Some(r) = road() else { return };
        let mut worst = 20f32;
        let mut cases = 0;
        for dt in [0.02, 0.033] {
            for off in [-0.55, 0., 0.55] {
                for pace in [2.5, 3.5, 4.5] {
                    let mut state = Controller::default();
                    state.duel = Duel::new(battle);
                    let (mut pos, mut angle) = sample(&r, 0., 0.);
                    let (mut speed, mut yaw, mut min, mut returned, mut ok) =
                        (0f32, 0f32, 20f32, None, false);
                    for k in 1..1600 {
                        let t = k as f32 * dt;
                        let (i, f) = recovery::project(&r, pos).unwrap();
                        let a = r[i];
                        let b = r[(i + 1) % r.len()];
                        pos[2] = a[2] + f * (b[2] - a[2]) + 0.065;
                        let (obj, h) = sample(&r, 10. + pace * t, off);
                        let player = Some((obj, wheels(obj, h)));
                        state.obstacle.observe(t, player, &r, pos);
                        state.duel.observe(
                            &r,
                            t,
                            pos,
                            state.speed,
                            player,
                            state.obstacle.active.is_some(),
                        );
                        let d = &state.duel;
                        min = min.min(dist(pos, obj));
                        if d.phase == Phase::Return {
                            returned.get_or_insert(t);
                        }
                        if returned.is_some_and(|s| t > s + 2.)
                            && d.phase == Phase::Clear
                            && offset(&r, pos, (i, f)).abs() < 0.5
                        {
                            ok = true;
                            break;
                        }
                        let [steer, gas, brake] =
                            state.step(&r, t, pos, wheels(pos, angle)).unwrap();
                        speed = (speed
                            + dt * (6. * gas as f32 - 9. * brake as f32 - 0.032 * speed * speed))
                            .max(0.);
                        yaw += dt / (0.11 + dt) * (-0.81 * steer as f32 * speed - yaw);
                        angle += dt * yaw;
                        pos[0] += dt * speed * angle.cos();
                        pos[1] += dt * speed * angle.sin();
                    }
                    assert!(ok && min > 0.85, "{dt} {off} {pace} min={min} ok={ok}");
                    worst = worst.min(min);
                    cases += 1;
                }
            }
        }
        eprintln!("6E3 battle={battle} cases={cases} min={worst:.3}");
    }
    #[test]
    fn ignore_faster_or_lower() {
        let Some(r) = road() else { return };
        for (pace, z) in [(7., 0.), (2., -1.)] {
            let mut d = Duel::default();
            for k in 0..25 {
                let t = k as f32 * 0.033;
                let (p, _) = sample(&r, 6. * t, 0.);
                let (mut q, h) = sample(&r, 6. + pace * t, 0.);
                q[2] += z;
                d.observe(&r, t, p, 6., Some((q, wheels(q, h))), false);
                assert_eq!(d.phase, Phase::Clear);
            }
        }
    }
    #[test]
    fn parallel() {
        let Some(r) = road() else { return };
        for side in [-1., 1.] {
            let mut d = Duel::new(true);
            for k in 0..50 {
                let t = k as f32 * 0.03;
                let (p, _) = sample(&r, 5. * t, side * 0.56);
                let (q, h) = sample(&r, 5. * t + 0.35, -side * 0.56);
                d.observe(&r, t, p, 5., Some((q, wheels(q, h))), false);
                if k > 10 {
                    assert_eq!(d.phase, Phase::Pass);
                    assert!(!d.stop && d.shift * side > 0. && d.cap.unwrap() > 5.);
                }
            }
        }
    }
    #[test]
    fn closing_lane() {
        check_close(true);
        check_close(false);
    }
    fn check_close(battle: bool) {
        let Some(r) = road() else { return };
        let mut d = Duel::new(battle);
        for k in 0..16 {
            let t = k as f32 * 0.04;
            let (p, _) = sample(&r, 6. * t, 0.);
            let (q, h) = sample(&r, 6. + 2. * t, -0.5 + (t - 0.4).max(0.) * 3.);
            d.observe(&r, t, p, 6., Some((q, wheels(q, h))), false);
            if k == 9 {
                assert_eq!(d.phase, Phase::Pass);
            }
        }
        assert_eq!(d.phase, Phase::Yield);
        assert!(d.cap.unwrap() < 6.);
    }
}

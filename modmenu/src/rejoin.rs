//! 6E.4a: relinquish the inputs while the engine resets the same AI.
use super::*;
#[derive(Default)]
pub(super) struct Rejoin {
    pub(super) start: Option<f32>,
    stable: Option<f32>,
    last: Option<(f32, Pos, usize)>,
}
impl Rejoin {
    pub(super) fn ready(
        &mut self,
        flag: bool,
        t: f32,
        r: &Road,
        p: Pos,
        w: [f32; 8],
    ) -> Result<bool, &'static str> {
        if self.start.is_none() {
            if !flag {
                return Ok(true);
            }
            self.start = Some(t);
            log_debug(&format!("[6E4a] reset t={t:.3}"));
        }
        let elapsed = t - self.start.unwrap();
        if elapsed > 5. {
            return Err("reset timeout");
        }
        let valid = (|| {
            if flag || r.len() < 8 {
                return None;
            }
            let [fx, fy] = forward(p, w)?;
            let (i, f) = recovery::project(r, p)?;
            let a = r[i];
            let b = r[(i + 1) % r.len()];
            let dx = b[0] - a[0];
            let dy = b[1] - a[1];
            let len = dx.hypot(dy);
            if len < 0.01
                || fx * dx + fy * dy < 0.55 * len
                || (p[0] - a[0] - f * dx).hypot(p[1] - a[1] - f * dy) > 1.52
                || (p[2] - a[2] - f * (b[2] - a[2]) - 0.075).abs() > 0.24
            {
                return None;
            }
            Some(i)
        })();
        let Some(i) = valid else {
            self.stable = None;
            self.last = None;
            return Ok(false);
        };
        if let Some((s, q, j)) = self.last {
            let dt = t - s;
            if dt < 0.001 {
                return Ok(false);
            }
            let delta = i.abs_diff(j);
            if dt > 0.18 || delta.min(r.len() - delta) > 2 || dist(p, q) > dt * 18. + 0.035 {
                self.stable = None;
            }
        }
        self.last = Some((t, p, i));
        if t - *self.stable.get_or_insert(t) < 0.22 || elapsed < 0.48 {
            return Ok(false);
        }
        *self = Self::default();
        log_debug(&format!(
            "[6E4a] rejoin t={t:.3} elapsed={elapsed:.2} node={i}"
        ));
        Ok(true)
    }
}
// A stationary pass can request STOP at 1.65 m even outside the nose sensor.
// Create approach space before letting the normal lateral planner steer.
#[derive(Default)]
pub(super) struct Release {
    held: f32,
    reverse: Option<f32>,
    cooldown: f32,
}
impl Release {
    pub(super) fn step(
        &mut self,
        t: f32,
        dt: f32,
        v: f32,
        lat: f32,
        dot: f32,
        right: f32,
        pass: Option<avoid_static::Pass>,
        front: bool,
    ) -> Option<Command> {
        let safe = front && dot > 0.72 && lat.abs() < 1.45 && (lat - right * 1.25).abs() < 1.48;
        if let Some(start) = self.reverse {
            if safe && t - start < 1.40 && pass.is_some_and(|a| a.gap > 0. && a.gap < 2.85) {
                return Some([0., 0., if v > -1.32 { 0.51 } else { 0. }]);
            }
            if v < -0.12 && t - start < 2.05 {
                return Some([0., 0.46, 0.]);
            }
            self.reverse = None;
            self.cooldown = t + 0.9;
            log_debug(&format!(
                "[6E4a] release t={t:.2} gap={:.2}",
                pass.map_or(0., |a| a.gap)
            ));
        }
        if safe
            && t >= self.cooldown
            && v.abs() < 0.34
            && pass.is_some_and(|a| {
                a.stop && a.gap > 0. && a.gap < 1.66 && (a.lane - a.offset).abs() >= 0.9
            })
        {
            self.held += dt;
            if self.held >= 0.38 {
                self.reverse = Some(t);
                self.held = 0.;
                log_debug(&format!("[6E4a] make_room t={t:.2} lat={lat:.2}"));
                return Some([0., 0., 0.51]);
            }
        } else {
            self.held = 0.;
        }
        None
    }
}
#[cfg(test)]
mod tests {
    use super::super::tests::{road, wheels};
    use super::*;
    #[test]
    fn reset_guards() {
        let Some(r) = road() else { return };
        let mut trial = Trial {
            drive: true,
            ..Default::default()
        };
        let gate = &mut trial.rejoin;
        let p = [r[0][0], r[0][1], r[0][2] + 0.065];
        let angle = (r[1][1] - p[1]).atan2(r[1][0] - p[0]);
        assert!(!gate.ready(true, 0., &r, p, [0.; 8]).unwrap());
        for k in 1..50 {
            assert!(!gate
                .ready(false, k as f32 * 0.04, &r, p, wheels(p, angle + 3.14))
                .unwrap());
        }
        let mut cmd = [0.; 3];
        assert!(unsafe { trial.apply(cmd.as_mut_ptr(), cmd, [1.; 3]) }.is_none());
        assert_eq!(cmd, [0.; 3]);
        assert!(trial.rejoin.ready(true, 5.1, &r, p, [0.; 8]).is_err());
    }
    #[test]
    fn recorded() {
        let Some(r) = road() else { return };
        let path = std::path::PathBuf::from(std::env::var("BSR_6B_REPLAY").unwrap())
            .join("Telemetry6A/1797806031818-21492-0.bsr6");
        let Ok(bytes) = std::fs::read(path) else {
            return;
        };
        let mut c = Controller::default();
        c.duel = duel::Duel::new(true);
        let mut gate = Rejoin::default();
        let mut release = false;
        let mut suspended = false;
        let mut resumed = false;
        for pair in bytes
            .splitn(2, |b| *b == 10)
            .nth(1)
            .unwrap()
            .chunks_exact(168)
        {
            let base = if pair[5] == 0 { 0 } else { 84 };
            let read = |k: usize| f32::from_le_bytes(pair[k..k + 4].try_into().unwrap());
            let t = read(base);
            if t < 33.4 || t > 40. {
                continue;
            }
            let pos = |j| [read(j + 16), read(j + 20), read(j + 24)];
            let w = |k| std::array::from_fn(|j| read(k + 52 + j * 4));
            let p = pos(base);
            let q = pos(84 - base);
            if !gate
                .ready((37.044..37.12).contains(&t), t, &r, p, w(base))
                .unwrap()
            {
                suspended = true;
                continue;
            }
            if suspended && !resumed {
                assert!(t > 37.54 && t < 38.4);
                resumed = true;
                c = Controller::default();
                c.duel = duel::Duel::new(true);
                eprintln!("6E4a rejoin={t:.2}");
            }
            if c.prior.is_some_and(|o| t - o.0 < 0.022) {
                continue;
            }
            c.rescue.other = Some(q);
            c.obstacle.observe(t, Some((q, w(84 - base))), &r, p);
            let cmd = c.step(&r, t, p, w(base)).unwrap();
            if t < 35. && cmd[2] > 0.4 && c.release.reverse.is_some() && !release {
                release = true;
                eprintln!("6E4a reverse={t:.2}");
            }
        }
        assert!(release && resumed);
    }
    #[test]
    fn stopped_pass() {
        let Some(r) = road() else { return };
        for side in [-1., 1., 0.] {
            let mut c = Controller::default();
            c.duel = duel::Duel::new(true);
            let n = avoid_static::normal(&r, 0, 0.);
            let mut p = [r[0][0], r[0][1], r[0][2] + 0.065];
            let q = [
                p[0] - 1.51 * n[1] + side * 0.5 * n[0],
                p[1] + 1.51 * n[0] + side * 0.5 * n[1],
                p[2],
            ];
            let h = n[0].atan2(-n[1]);
            let (q, h) = if side == 0. {
                p = [-30.355, 7.807, -0.027];
                ([-28.79, 7.656, -0.064], -0.293224)
            } else {
                (q, h)
            };
            let mut a = h;
            let mut v = 0f32;
            let dt = 0.03;
            let mut min = 10f32;
            let mut ok = false;
            let mut backed = false;
            for k in 0..180 {
                let t = k as f32 * dt;
                let player = Some((q, wheels(q, if side == 0. { 0.668254 } else { h })));
                c.rescue.other = Some(q);
                if k == 0 {
                    c.obstacle.observe(0., player, &r, p);
                }
                c.obstacle.observe(t + 1., player, &r, p);
                c.duel
                    .observe(&r, t, p, c.speed, player, c.obstacle.active.is_some());
                let [s, g, b] = c.step(&r, t, p, wheels(p, a)).unwrap();
                v = (v + dt * (6. * g as f32 - 5. * b as f32 - 0.18 * v)).max(-1.5);
                backed |= v < -0.5;
                a -= dt * 0.81 * s as f32 * v;
                p[0] += v * dt * a.cos();
                p[1] += v * dt * a.sin();
                min = min.min(dist(p, q));
                if c.obstacle.active.is_some_and(|o| o.gap < -2.) {
                    ok = true;
                    break;
                }
            }
            eprintln!("6E4a side={side} min={min:.2} passed={ok}");
            assert!(ok && backed && min > 0.85);
        }
    }
}

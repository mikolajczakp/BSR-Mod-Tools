//! 6E.4: signed wheel-axis motion. Sustained brake engages reverse.
use super::*;
#[derive(Default)]
pub(super) struct Rescue {
    pub(super) other: Option<Pos>,
    pub(super) longitudinal: f32,
    since: Option<f32>,
    stalled: f32,
    pulse: Option<f32>,
    back: bool,
    turn: f32,
}
impl Rescue {
    pub(super) fn update(
        &mut self,
        t: f32,
        dt: f32,
        p: Pos,
        h: [f32; 2],
        lateral: f32,
        dot: f32,
        right: f32,
        cmd: Command,
        blocked: bool,
    ) -> Result<Option<Command>, &'static str> {
        let v = self.longitudinal;
        let mut front = false;
        let mut rear = false;
        if let Some(q) = self.other.filter(|q| (q[2] - p[2]).abs() < 0.45) {
            let x = q[0] - p[0];
            let y = q[1] - p[1];
            let along = x * h[0] + y * h[1];
            if (x * h[1] - y * h[0]).abs() < 0.64 {
                front = (0.0..1.32).contains(&along);
                rear = (-1.35..0.).contains(&along);
            }
        }
        if v.abs() < 0.34 && (cmd[1] > 0.18 || blocked && front) {
            self.stalled += dt;
        } else {
            self.stalled = 0.;
        }
        if self.since.is_none() {
            if dot > 0.42 && self.stalled <= 0.85 && v > -0.75 && lateral.abs() < 1.66 {
                return Ok(None);
            }
            self.since = Some(t);
            self.turn = if right.abs() > 0.1 {
                -right.signum()
            } else if lateral >= 0. {
                -1.
            } else {
                1.
            };
            self.back = front || lateral * right > 0.35;
            log_debug(&format!(
                "[6E4] recover t={t:.2} dot={dot:.2} lat={lateral:.2} v={v:.2} front={front}"
            ));
        }
        let elapsed = t - self.since.unwrap();
        if elapsed > 6.0 {
            return Err("recovery timeout");
        }
        if dot > 0.80 && lateral.abs() < 1.48 && v >= 0.48 && !front && elapsed > 0.18 {
            log_debug(&format!("[6E4] resumed t={t:.2} duration={elapsed:.2}"));
            self.since = None;
            self.pulse = None;
            self.stalled = 0.;
            return Ok(None);
        }
        // Move away from the occupied end. Bound reverse by time and corridor.
        let outward = lateral * right;
        let can_back =
            !rear && !(outward < -0.65) && !(dot < -0.6 && lateral.abs() > 1.4 && outward < 0.);
        if !can_back || self.pulse.is_some_and(|s| t - s > 0.65) {
            self.back = false;
        }
        if can_back
            && (front || outward > 0.82 || self.stalled > 0.9)
            && self.pulse.is_none_or(|s| t - s > 1.55)
        {
            self.back = true;
            self.pulse = Some(t);
            self.stalled = 0.;
        }
        if self.back {
            self.pulse.get_or_insert(t);
        }
        let turn = if dot < -0.85 {
            self.turn
        } else {
            (-1.5 * right - 0.58 * lateral).clamp(-0.74, 0.74)
        };
        let steer = if v < -0.08 || self.back && v <= 0.08 {
            -turn
        } else {
            turn
        };
        let (gas, brake) = if !self.back && (rear || front) && v < -0.18 {
            (0.42, 0.)
        } else if self.back {
            (0., if v > -1.0 { 0.52 } else { 0. })
        } else if v > 2.25 || (front || outward > 0.9) && v > 0.25 {
            (0., 0.68)
        } else if front || outward > 0.9 {
            (0., 0.)
        } else {
            (if v < 1.6 { 0.41 } else { 0.12 }, 0.)
        };
        Ok(Some([steer.clamp(-0.74, 0.74) as f64, gas, brake]))
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::{road, wheels};
    use super::*;
    #[test]
    fn recovery() {
        let Some(r) = road() else { return };
        for a in [90., -90., 145., -145., 180.] {
            let mut c = Controller::default();
            c.duel = duel::Duel::new(true);
            let mut p = [r[0][0], r[0][1], r[0][2] + 0.065];
            let mut h = (r[1][1] - p[1]).atan2(r[1][0] - p[0]) + a * std::f32::consts::PI / 180.;
            let mut v = 0f32;
            let dt = 0.03;
            let mut ok = false;
            for k in 0..201 {
                let t = k as f32 * dt;
                let [s, g, b] = c.step(&r, t, p, wheels(p, h)).unwrap();
                if c.rescue.since.is_none() && t > 0.1 {
                    ok = true;
                    break;
                }
                v = (v + dt * (6. * g as f32 - 5. * b as f32 - 0.8 * v)).max(-1.25);
                h -= dt * 0.81 * s as f32 * v;
                p[0] += v * dt * h.cos();
                p[1] += v * dt * h.sin();
            }
            assert!(ok, "angle {a}");
        }
    }
    #[test]
    fn blocked() {
        for (x, back) in [(0.8, true), (-0.8, false)] {
            let mut s = Rescue::default();
            s.other = Some([x, 0., 0.]);
            let mut reversed = false;
            for k in 1..36 {
                if let Some(cmd) = s
                    .update(
                        k as f32 * 0.03,
                        0.03,
                        [0.; 3],
                        [1., 0.],
                        0.,
                        1.,
                        0.,
                        [0., 0.6, 0.],
                        true,
                    )
                    .unwrap()
                {
                    reversed |= cmd[2] > 0.;
                }
            }
            assert_eq!(reversed, back);
        }
    }
    #[test]
    fn replay() {
        let Some(r) = road() else { return };
        let path = std::path::PathBuf::from(std::env::var("BSR_6B_REPLAY").unwrap())
            .join("Telemetry6A/1797805384480-25976-1.bsr6");
        let Ok(bytes) = std::fs::read(path) else {
            return;
        };
        let mut c = Controller::default();
        c.duel = duel::Duel::new(true);
        let mut seen = false;
        for pair in bytes
            .splitn(2, |b| *b == 10)
            .nth(1)
            .unwrap()
            .chunks_exact(168)
        {
            let base = if pair[5] == 0 { 0 } else { 84 };
            let read = |k: usize| f32::from_le_bytes(pair[k..k + 4].try_into().unwrap());
            let t = read(base);
            if t < 90.75 {
                continue;
            }
            let pos = |j| [read(j + 16), read(j + 20), read(j + 24)];
            c.rescue.other = Some(pos(84 - base));
            c.step(
                &r,
                t,
                pos(base),
                std::array::from_fn(|j| read(base + 52 + j * 4)),
            )
            .unwrap();
            seen |= c.rescue.since.is_some();
        }
        assert!(seen);
    }
}

// 7D.2. Quantities in m/s and m/s². Only the player's HIGH model.
use super::*;

#[derive(Default)]
pub(super) struct Motion {
    reverse: bool,
    stopped: Option<f32>,
    accel: f64,
    last_time: Option<f32>,
    last_speed: f64,
    coast_filter: Option<(f32, f64)>,
}
#[derive(Debug, Clone, Copy)]
pub(crate) struct Command {
    pub wheel: Option<f64>,
    pub gas: f64,
    pub brake: f64,
    pub gear: f64,
    pub torque: f64,
    pub target: f64,
}

const LIMIT: f64 = 11.065 / 0.769;
fn pull(v: f64) -> f64 {
    (11.065 - 0.769 * v).max(0.)
}
fn coast(v: f64) -> f64 {
    (1.311 * v + 0.288).min(11.0).min(2.0 * v)
}
fn stop(v: f64) -> f64 {
    (12.585 + 0.430 * v).min(17.)
}

impl Motion {
    pub(super) fn step(&mut self, t: f32, v: f64, [gas, brake, gear]: [f64; 3]) -> Option<Command> {
        if !t.is_finite()
            || t <= 0.
            || !(0.0..45.).contains(&v)
            || ![gas, brake].iter().all(|x| (0.0..=1.).contains(x))
            || gear.abs() != 1.
        {
            *self = Self::default();
            return None;
        }
        let dt = t - self.last_time.unwrap_or(t);
        if !(0.0..0.25).contains(&dt) {
            *self = Self::default();
        } else if dt >= 0.075 {
            let a = (v - self.last_speed) / dt as f64;
            if a.abs() > 36. {
                *self = Self::default();
            } else {
                self.accel = 0.55 * self.accel + 0.45 * a;
            }
        }
        if self.last_time.is_none() || dt >= 0.075 {
            self.last_speed = v;
            self.last_time = Some(t);
        }

        // Native reverse has priority. Emulate held brake only after a sustained stop.
        if gear < 0. {
            self.reverse = false;
            self.stopped = None;
        } else if v < 0.38 && brake > 0.15 && gas < 0.02 {
            if t - *self.stopped.get_or_insert(t) >= 0.08 {
                self.reverse = true;
            }
        } else {
            self.stopped = None;
        }
        if self.reverse && v < 0.38 && brake <= 0.15 {
            self.reverse = false;
        }
        let (g, b, dir) = if self.reverse {
            (brake, gas, -1.)
        } else {
            (gas, brake, gear)
        };
        let mut c = Command {
            wheel: None,
            gas: g,
            brake: b,
            gear: dir,
            torque: 0.35,
            target: 0.,
        };
        if b > 0.01 || g > 0.01 {
            self.coast_filter = None;
        }
        if b > 0.01 {
            c.gas = 0.;
            c.target = -stop(v) * b;
            c.brake = (b * (stop(v) / 17.) + 0.014 * (self.accel - c.target).clamp(-5., 5.) * b)
                .clamp(0., 1.);
        } else if g > 0.01 {
            // Previous dry run: 0.35 torque gave ~1.47 m/s². Feedback is bounded
            // so collisions cannot wind up the command. Do not clamp body velocity.
            let a = pull(v);
            c.target = g * a;
            let correction = (0.045 * (c.target - self.accel)).clamp(-0.25, 0.25);
            c.torque = ((0.35 / 1.47) * a + 0.25 + correction).clamp(0., 2.8) * taper(v, LIMIT);
        } else {
            c.gas = 0.;
            c.target = -coast(v);
            c.brake = ((coast(v) + 0.30 * (self.accel - c.target).clamp(-5., 5.)) / 17.)
                .clamp(0., 0.78)
                * (v / 0.8).min(1.);
            let (last, prev) = self.coast_filter.unwrap_or((t, 0.));
            c.brake += (prev - c.brake) * (-f64::from(t - last) / 0.085).exp();
            self.coast_filter = Some((t, c.brake));
        }
        Some(c)
    }
}

// Apply only during the solver call. The game, recorder and input handling
// must see the real pedals again immediately afterwards.
pub(crate) unsafe fn swap(data: usize, c: Command) -> [f64; 4] {
    let p = (data as *mut f64).add(0x51c8 / 8);
    let mut old = [0.; 4];
    for (i, (k, value)) in [
        (0, c.wheel.unwrap_or(*p)),
        (1, c.gas),
        (2, c.brake),
        (4, c.gear),
    ]
    .into_iter()
    .enumerate()
    {
        old[i] = ptr::replace(p.add(k), value);
    }
    old
}
pub(crate) unsafe fn restore(data: usize, old: [f64; 4]) {
    let p = (data as *mut f64).add(0x51c8 / 8);
    for (i, k) in [0, 1, 2, 4].into_iter().enumerate() {
        *p.add(k) = old[i];
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn soft_lift() {
        let mut m = Motion::default();
        let idle = [0., 0., 1.];
        assert_eq!(m.step(1., 8., idle).unwrap().brake, 0.);
        let b = m.step(1.02, 8., idle).unwrap().brake;
        assert!(b > 0. && b < 0.2);
        assert_eq!(b, m.step(1.02, 8., idle).unwrap().brake);
        assert!(m.step(1.03, 8., [0., 1., 1.]).unwrap().brake > 0.8);
        assert_eq!(m.step(1.04, 8., [1., 0., 1.]).unwrap().brake, 0.);
    }
    #[test]
    fn rvgl_reference() {
        // Replay 8.312..10.600, first straight. Start from the first moving sample.
        for (time, kmh) in [
            (0.208, 11.41),
            (0.832, 26.81),
            (1.664, 38.60),
            (2.288, 43.56),
        ] {
            let mut v = 4.4035 / 3.6;
            for _ in 0..(time * 1000.) as usize {
                v += pull(v) * 0.001;
            }
            assert!((v * 3.6 - kmh).abs() < 0.45, "{}", v * 3.6);
        }
        let mut v = 32.27 / 3.6;
        for _ in 0..500 {
            v -= coast(v) * 0.001;
        }
        assert!((v * 3.6 - 16.44).abs() < 0.5);
        v = 36.48 / 3.6;
        for _ in 0..624 {
            v -= stop(v) * 0.001;
        }
        assert!((v * 3.6 - 3.10).abs() < 1.2, "{}", v * 3.6);
    }
    #[test]
    fn hold_and_restore() {
        let mut m = Motion::default();
        let b = [0., 1., 1.];
        assert!(m.step(0., 0., b).is_none());
        assert_eq!(m.step(1., 5., b).unwrap().gas, 0.);
        assert_eq!(m.step(1.2, 0., b).unwrap().gear, 1.);
        let c = m.step(1.31, 0., b).unwrap();
        assert_eq!((c.gear, c.gas, c.brake), (-1., 1., 0.));
        let mut block = vec![0.; 0x51c8 / 8 + 6];
        block[0x51c8 / 8..].copy_from_slice(&[0.4, 0., 1., 0., 1., 0.]);
        let orig = block.clone();
        let data = block.as_mut_ptr() as usize;
        unsafe {
            let saved = swap(
                data,
                Command {
                    wheel: Some(-0.7),
                    ..c
                },
            );
            assert_eq!(block[0x51c8 / 8], -0.7);
            assert_eq!(block[0x51c8 / 8 + 4], -1.);
            restore(data, saved);
        }
        assert_eq!(orig, block);
        assert_eq!(m.step(1.4, 1., [1., 0., 1.]).unwrap().gas, 0.);
        assert_eq!(m.step(1.5, 0., [1., 0., 1.]).unwrap().gear, 1.);
        assert!(m.step(1.6, 0., [1., 0., 0.]).is_none());
        assert_eq!(m.step(1.7, 1., [1., 0., -1.]).unwrap().gear, -1.);
    }
    #[test]
    fn bounded() {
        let mut m = Motion::default();
        assert!(m.step(1., f64::NAN, [1., 0., 1.]).is_none());
        for i in 0..400 {
            let v = i as f64 / 10.;
            let c = m.step(1. + i as f32 / 60., v, [1., 0., 1.]).unwrap();
            assert!((0.0..=2.8).contains(&c.torque));
            if v > LIMIT {
                assert_eq!(c.torque, 0.);
            }
            let mut b = Motion::default();
            let coast = b.step(1., v, [0., 0., 1.]).unwrap();
            assert!(coast.brake < b.step(1., v, [0., 1., 1.]).unwrap().brake);
        }
    }
}

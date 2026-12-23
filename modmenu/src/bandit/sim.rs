//! Independent reference. SI units. No game memory or solver dependency.
pub const H: f64 = 0.005;
#[derive(Clone, Copy, Debug, Default)]
pub struct Car {
    pub x: f64,
    pub y: f64,
    pub yaw: f64,
    pub v: f64,
    pub lateral: f64,
    pub yaw_rate: f64,
    pub slip_front: f64,
    pub slip_rear: f64,
    steer: f64,
    pub body: Body,
}
#[derive(Clone, Copy, Debug, Default)]
pub struct Input {
    pub steer: f64,
    pub pedal: f64,
}
// FL FR RL RR. z is the height of the static ride plane, not the roof.
// Forces normalized by mass. Small-angle suspension, pitch positive nose up.
const CORNERS: [(f64, f64); 4] = [
    (0.254, 0.155),
    (0.254, -0.155),
    (-0.254, 0.155),
    (-0.254, -0.155),
];
#[derive(Clone, Copy, Debug, Default)]
pub struct Body {
    pub z: f64,
    pub roll: f64,
    pub pitch: f64,
    vz: f64,
    vr: f64,
    vp: f64,
    ax: f64,
    ay: f64,
    pub loads: [f64; 4],
    pub measured: u8,
    floor: f64,
    gap: u16,
}
impl Body {
    pub fn start(&mut self, z: f64) {
        *self = Self {
            z,
            floor: z,
            ..Self::default()
        };
    }
    fn step(&mut self, mut road: [Option<f64>; 4]) {
        const G: f64 = 9.81;
        // Probe from the last road level, never the rotating body. A single
        // wheel must not switch decks. Reacquire a coherent plane after a gap.
        let mut heights = [0.; 4];
        let mut n = 0;
        for h in road.iter().flatten().filter(|h| h.is_finite()) {
            heights[n] = *h;
            n += 1;
        }
        heights[..n].sort_by(f64::total_cmp);
        let mut center = self.floor;
        if n >= 3 {
            let mid = heights[n / 2];
            if (mid - center).abs() < 0.12 || self.gap >= 20 {
                center += (mid - center).clamp(-0.035, 0.035);
            }
        }
        self.measured = 0;
        let mut sum = 0.;
        for (i, h) in road.iter_mut().enumerate() {
            if let Some(z) = h.filter(|z| (z - center).abs() < 0.14) {
                sum += z;
                self.measured |= 1 << i;
            } else {
                *h = None;
            }
        }
        let count = self.measured.count_ones();
        if count >= 3 {
            self.floor += (sum / count as f64 - self.floor).clamp(-0.035, 0.035);
            self.gap = 0;
        } else {
            self.gap = self.gap.saturating_add(1);
            self.floor = center;
            // Under-determined plane: coast on the last known grade reference.
            // Keep the mask truthful. Rejected samples provide no measured slope.
            road = [Some(self.floor); 4];
        }
        let (mut az, mut roll, mut pitch) = (-G, -0.060 * self.ay, 0.060 * self.ax);
        for (i, (x, y)) in CORNERS.into_iter().enumerate() {
            let speed = self.vz + y * self.vr + x * self.vp;
            let load = road[i].map_or(0., |h| {
                let d = h - self.z - y * self.roll - x * self.pitch;
                if d < -0.035 {
                    0.
                } else {
                    (G / 4. + 210. * d - 10. * speed).clamp(0., G)
                }
            });
            self.loads[i] = load / G;
            az += load;
            roll += load * y;
            pitch += load * x;
        }
        // Progressive travel stops for the small-angle chassis, including
        // damping of free rotation when only one axle is supporting the body.
        let stop = |a: f64, r: f64| {
            let travel = (a.abs() - 0.20).max(0.);
            a.signum() * travel * 900. + r * (travel * 220.).min(45.)
        };
        self.vr -= H * stop(self.roll, self.vr);
        self.vp -= H * stop(self.pitch, self.vp);
        self.vz += az * H;
        self.vr += (roll / 0.019 - 2. * self.vr) * H;
        self.vp += (pitch / 0.048 - 2. * self.vp) * H;
        self.z += self.vz * H;
        // Inelastic chassis bottom-out. A deep landing must not store
        // arbitrary spring energy while the tires are below the surface.
        if self.z < self.floor - 0.045 {
            self.z = self.floor - 0.045;
            self.vz = self.vz.max(0.);
        }
        self.roll += self.vr * H;
        self.pitch += self.vp * H;
    }
}
impl Car {
    pub fn at(x: f64, y: f64, yaw: f64) -> Self {
        Self {
            x,
            y,
            yaw,
            ..Self::default()
        }
    }
    pub fn tick(&mut self, u: Input) {
        self.on_road(u, [Some(0.); 4])
    }
    pub fn probes(&self) -> [[f64; 3]; 4] {
        let (s, c) = self.yaw.sin_cos();
        CORNERS.map(|(x, y)| {
            [
                self.x + x * c - y * s,
                self.y + x * s + y * c,
                self.body.floor,
            ]
        })
    }
    fn on_road(&mut self, u: Input, road: [Option<f64>; 4]) {
        self.body.step(road);
        let [fl, fr, rl, rr] = self.body.loads;
        let normal = (fl + fr + rl + rr).min(1.);
        let pedal = u.pedal.clamp(-1., 1.);
        let speed = self.v.abs();
        let drag = (1.311 * speed + 0.288).min(11.).min(2. * speed);
        let force = if self.v * pedal < 0. {
            (12.585 + 0.430 * speed).min(17.)
        } else {
            (11.065 - 0.769 * speed).max(0.)
        };
        let accel = normal * (pedal * force - (1. - pedal.abs()) * self.v.signum() * drag);
        let old = self.v;
        self.v += accel * H;
        if self.v * old < 0. && self.v * pedal <= 0. {
            self.v = 0.;
        }
        if pedal == 0. && self.v.abs() < 0.015 {
            self.v = 0.;
        }
        // BSR donor wheelbase. Lateral cap and steering response provisional.
        self.steer += (u.steer.clamp(-1., 1.) * 0.50 - self.steer) * (H / 0.075);
        let v = (self.v + old) * 0.5;
        // Symmetric bicycle, forces per unit mass. Blend to rolling geometry
        // at walking speed and in reverse where tire slip is ill-conditioned.
        let a = 0.254;
        let delta = -self.steer;
        let speed = v.abs();
        let blend = ((v - 0.8) / 1.4).clamp(0., 1.);
        let max_rate = 12. / speed.max(0.1);
        let rolling = (v * delta.tan() / (2. * a)).clamp(-max_rate, max_rate);
        let old_lat = self.lateral;
        self.slip_front = blend * (delta - (old_lat + a * self.yaw_rate).atan2(speed));
        self.slip_rear = -blend * (old_lat - a * self.yaw_rate).atan2(speed);
        let budget = 6. * (1. - (accel / 17.).clamp(-0.9, 0.9).powi(2)).sqrt();
        let front =
            (2. * (fl + fr)).min(1.35) * budget * (5.5 * self.slip_front).tanh() * delta.cos();
        let rear = (2. * (rl + rr)).min(1.35) * budget * (5.5 * self.slip_rear).tanh();
        let rate = self.yaw_rate + H * (a * (front - rear) / 0.07 - 1.6 * self.yaw_rate);
        // Include the longitudinal component of front force and the
        // rotating body frame. Lateral scrub dissipates energy in a skid.
        self.v += H * blend * (old_lat * rate - front * delta.tan());
        let lat = old_lat + H * (front + rear - v * rate - 0.45 * old_lat * old_lat.abs());
        self.body.ax = accel;
        self.body.ay = front + rear;
        let w = blend * blend * (3. - 2. * blend);
        self.yaw_rate = rate + normal * (1. - w) * (rolling - rate);
        self.lateral = lat + normal * (1. - w) * (a * rolling - lat);
        let dyaw = self.yaw_rate * H;
        let (sin, cos) = (self.yaw + 0.5 * dyaw).sin_cos();
        let side = 0.5 * (old_lat + self.lateral);
        self.x += (v * cos - side * sin) * H;
        self.y += (v * sin + side * cos) * H;
        self.yaw += dyaw;
    }
}
#[derive(Default)]
pub struct Sim {
    pub car: Car,
    pub ticks: u64,
    last: Option<f64>,
    carry: f64,
    held: Input,
}
impl Sim {
    // Integrate the previous input until the new observation. Never simulate a pause.
    pub fn advance(&mut self, t: f64, u: Input, anchor: Car, reset: bool) -> bool {
        self.terrain(t, u, anchor, reset, |_| [Some(0.); 4])
    }
    pub fn terrain(
        &mut self,
        t: f64,
        u: Input,
        anchor: Car,
        reset: bool,
        ground: impl Fn([[f64; 3]; 4]) -> [Option<f64>; 4],
    ) -> bool {
        let dt = t - self.last.unwrap_or(t);
        if reset || self.last.is_none() || !(0.0..=0.20).contains(&dt) {
            *self = Self {
                car: anchor,
                last: Some(t),
                held: u,
                ..Self::default()
            };
            return true;
        }
        self.carry += dt;
        while self.carry + 1e-9 >= H {
            self.car.on_road(self.held, ground(self.car.probes()));
            self.ticks += 1;
            self.carry -= H;
        }
        self.last = Some(t);
        self.held = u;
        false
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bridge_gap() {
        let mut b = Body::default();
        b.start(1.);
        for _ in 0..400 {
            b.step([Some(1.), Some(1.), Some(0.), Some(0.)]);
            assert_eq!(b.measured, 3);
            assert!((b.z - 1.).abs() < 1e-6);
        }
        for _ in 0..300 {
            b.step([Some(0.); 4]);
        }
        assert!(b.z.abs() < 0.01 && b.measured == 15);
        for _ in 0..2000 {
            b.step([None, Some(0.), Some(0.), Some(0.)]);
        }
        assert!(b.roll.abs() < 0.4 && b.pitch.abs() < 0.4 && b.z.abs() < 0.2);
    }
    #[test]
    fn suspension() {
        let mut c = Car::default();
        c.tick(Input::default());
        assert_eq!(c.body.loads, [0.25; 4]);
        c.on_road(Input::default(), [None, Some(0.), Some(0.), Some(0.)]);
        assert_eq!(c.body.loads[0], 0.);
        assert_eq!(c.body.measured, 14);
        c.body.start(0.12);
        c.body.floor = 0.;
        c.tick(Input {
            steer: 1.,
            pedal: 1.,
        });
        assert_eq!(c.body.loads, [0.; 4]);
        assert_eq!(c.v, 0.);
        assert!(c.body.z < 0.12);
        for _ in 0..400 {
            c.tick(Input::default());
        }
        assert!(c.body.z.abs() < 1e-5);
        for _ in 0..400 {
            c.on_road(
                Input::default(),
                [Some(0.02), Some(0.), Some(0.02), Some(0.)],
            );
        }
        assert!((c.body.roll - 0.02 / 0.31).abs() < 0.001);
        assert!(c.body.pitch.abs() < 1e-6);
    }
    #[test]
    fn corner_and_release() {
        let mut l = Car::default();
        let mut r = l;
        for i in 0..1800 {
            let u = if (500..900).contains(&i) { 1. } else { 0. };
            l.tick(Input {
                steer: u,
                pedal: 1.,
            });
            r.tick(Input {
                steer: -u,
                pedal: 1.,
            });
            assert!((l.y + r.y).abs() < 1e-8 && l.lateral.abs() < 5. && l.yaw_rate.abs() < 5.);
            if i == 650 {
                assert!(l.slip_front.abs() > 0.01 && l.yaw_rate < 0.);
            }
        }
        assert!(l.lateral.abs() < 0.01 && l.yaw_rate.abs() < 0.01);
    }
    #[test]
    fn sustained_lock() {
        for pedal in [-1., 1.] {
            for steer in [0.2, 0.5, 1.] {
                let mut c = Car::default();
                for i in 0..6000 {
                    c.tick(Input {
                        steer: if i < 1000 { 0. } else { steer },
                        pedal,
                    });
                    assert!(c.lateral.abs() < 5. && c.yaw_rate.abs() < 5. && c.y.is_finite());
                }
                assert!(c.yaw_rate * pedal < 0.);
            }
        }
    }
    #[test]
    #[ignore]
    fn oval_mesh_replay() {
        let csv = std::fs::read_to_string(std::env::var("BSR_OVAL_INPUT").unwrap()).unwrap();
        let probe = crate::surface::test_probe(
            &std::fs::read(std::env::var("BSR_OVAL_MESH").unwrap()).unwrap(),
        );
        let mut sim = Sim::default();
        let mut peak = [0f64; 3];
        let mut n = 0;
        let mut full = 0;
        let mut max_clearance = 0f64;
        for row in csv.lines().skip(1) {
            let a: Vec<f64> = row
                .split(',')
                .take(15)
                .map(|v| v.parse().unwrap())
                .collect();
            let mut c = Car::at(a[3], a[4], a[9]);
            c.body
                .start(probe([[a[3], a[4], a[5]]; 4])[0].unwrap_or(a[5]));
            let u = Input {
                steer: a[11],
                pedal: (a[12] - a[13]) * a[14].signum(),
            };
            sim.terrain(a[0], u, c, false, &probe);
            let b = sim.car.body;
            for (p, v) in peak.iter_mut().zip([
                b.z.abs(),
                b.roll.to_degrees().abs(),
                b.pitch.to_degrees().abs(),
            ]) {
                assert!(v.is_finite());
                *p = p.max(v);
            }
            max_clearance = max_clearance.max(b.z - b.floor);
            assert!(b.z >= b.floor - 0.046);
            if b.measured == 15 {
                full += 1;
            }
            n += 1;
        }
        eprintln!("mesh {full}/{n} peaks {peak:?} clearance {max_clearance}");
        assert!(n > 1000 && peak[0] < 10. && peak[1] < 40. && peak[2] < 40.);
    }
    #[test]
    #[ignore]
    fn recorded_oval() {
        let csv = std::fs::read_to_string(std::env::var("BSR_OVAL_INPUT").unwrap()).unwrap();
        let mut s = Sim::default();
        let mut seg = -1.;
        let mut peak = 0f64;
        let mut n = 0;
        for row in csv.lines().skip(1) {
            let mut fields = row.split(',');
            let a: Vec<f64> = fields
                .by_ref()
                .take(15)
                .map(|v| v.parse().unwrap())
                .collect();
            let u = Input {
                steer: a[11],
                pedal: (a[12] - a[13]) * a[14].signum(),
            };
            s.advance(a[0], u, Car::at(a[3], a[4], a[9]), seg != a[1]);
            seg = a[1];
            assert!(s.car.x.is_finite() && s.car.y.is_finite() && s.car.lateral.abs() < 5.);
            peak = peak.max(s.car.lateral.abs());
            n += 1;
        }
        eprintln!("Oval inputs {n}, peak lateral {peak:.3} m/s");
        assert!(n > 100);
    }
    #[test]
    fn fps_pause_reset() {
        for fps in [30, 60, 144, 200, 300, 1000] {
            let mut s = Sim::default();
            for i in 0..=fps * 2 {
                let t = i as f64 / fps as f64;
                for _ in 0..3 {
                    s.advance(
                        t,
                        Input {
                            pedal: 1.,
                            steer: 0.,
                        },
                        Car::default(),
                        false,
                    );
                }
            }
            assert_eq!(s.ticks, 400);
            assert!((s.car.v * 3.6 - 40.73).abs() < 0.1);
            assert!(s.advance(0., Input::default(), Car::default(), false));
            assert_eq!(s.ticks, 0);
            assert!(s.advance(5., Input::default(), Car::default(), false));
            assert!(s.advance(5.01, Input::default(), Car::at(1., 2., 0.), true));
            assert_eq!(s.car.x, 1.);
        }
    }
    #[test]
    fn reverse_and_turn() {
        let mut car = Car::default();
        for _ in 0..400 {
            car.tick(Input {
                steer: 0.,
                pedal: 1.,
            })
        }
        for _ in 0..240 {
            car.tick(Input {
                steer: 0.,
                pedal: -1.,
            })
        }
        assert!(car.v < -1.);
        for _ in 0..600 {
            car.tick(Input {
                steer: 0.4,
                pedal: 0.,
            })
        }
        assert!(car.yaw > 0. && car.v.abs() < 0.2 && car.y.is_finite());
    }
    #[test]
    #[ignore = "set BSR_RVGL_CSV to local 7D1a directory"]
    fn bandit_replay() {
        let dir = std::path::PathBuf::from(std::env::var_os("BSR_RVGL_CSV").unwrap());
        let read = |name: &str| std::fs::read_to_string(dir.join(name)).unwrap();
        let events = read("rvgl_input.csv")
            .lines()
            .skip(1)
            .map(|row| {
                let mut f = row.split(',').take(3).map(|v| v.parse::<f64>().unwrap());
                (
                    f.next().unwrap() / 1000.,
                    Input {
                        steer: f.next().unwrap() / 127.,
                        pedal: -f.next().unwrap() / 127.,
                    },
                )
            })
            .collect::<Vec<_>>();
        let mut sim = Sim::default();
        let mut j = 0;
        let mut held = Input::default();
        let mut err = 0.;
        let mut n = 0;
        let mut time_prev = 0.;
        let mut coast = Car::at(0., 0., 0.);
        let mut stopping = coast;
        coast.v = 32.27 / 3.6;
        stopping.v = 36.48 / 3.6;
        for _ in 0..100 {
            coast.tick(Input::default());
        }
        for _ in 0..125 {
            stopping.tick(Input {
                steer: 0.,
                pedal: -1.,
            });
        }
        println!(
            "8B1 coast {:.3}, brake {:.3}",
            coast.v * 3.6,
            stopping.v * 3.6
        );
        assert!((coast.v * 3.6 - 16.44).abs() < 0.5);
        assert!((stopping.v * 3.6 - 3.1).abs() < 1.2);
        let mut feed = |sim: &mut Sim, t: f64, u: Input| {
            while time_prev + 0.1 < t {
                time_prev += 0.1;
                sim.advance(time_prev, sim.held, Car::default(), false);
            }
            sim.advance(t, u, Car::default(), false);
            time_prev = t;
        };
        for row in read("rvgl_state.csv").lines().skip(1) {
            let t = row.split(',').next().unwrap().parse::<f64>().unwrap();
            while j < events.len() && events[j].0 <= t {
                let (time, u) = events[j];
                feed(&mut sim, time, u);
                held = u;
                j += 1;
            }
            feed(&mut sim, t, held);
            if (8.312..=10.60).contains(&t) {
                let v = row.split(',').last().unwrap().parse::<f64>().unwrap();
                err += (sim.car.v * 3.6 - v).abs();
                n += 1;
            }
            assert!(sim.car.v.is_finite() && sim.car.x.is_finite() && sim.car.y.is_finite());
        }
        println!("8B1 RVGL n={n} MAE={:.3} km/h events={j}", err / n as f64);
        assert_eq!(n, 23);
        assert_eq!(j, 842);
        feed(&mut sim, events[j].0, events[j].1);
        assert_eq!(events.len(), 843);
        assert!(err / (n as f64) < 2.1);
    }
}

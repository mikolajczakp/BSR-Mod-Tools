//! Short-lived, forward-only assistance for blocked traffic.
use super::{dist, Inputs, Pos};
type Car = (usize, Pos, Pos);

#[derive(Default, Clone, Copy)]
pub(super) struct Move {
    time: f32,
    side: f32,
    gas: f64,
    brake: f64,
}
impl Move {
    pub fn flags(self, t: f32) -> u8 {
        if self.time > 0. && (0.0..0.14).contains(&(t - self.time)) {
            16 | if self.side != 0. { 32 } else { 0 }
        } else {
            0
        }
    }
    pub unsafe fn apply(self, t: f32, p: *mut f64, saved: Option<Inputs>) -> Option<Inputs> {
        if self.flags(t) == 0 {
            return saved;
        }
        let old = [*p, *p.add(1), *p.add(2)];
        if !old[0].is_finite() || !old[1..].iter().all(|v| (0.0..=1.01).contains(v)) {
            return saved;
        }
        // Positive native steering turns clockwise. Leave a stronger
        // native turn towards the same opening intact.
        if self.side != 0. {
            let sign = self.side.signum() as f64;
            *p = sign * (sign * old[0]).max(self.side.abs() as f64);
        }
        *p.add(1) = old[1].min(self.gas);
        *p.add(2) = old[2].max(self.brake);
        saved.or(Some(Inputs(p, old)))
    }
}

#[derive(Default)]
pub(super) struct Traffic {
    pub enabled: bool,
    pub moves: [Move; 32],
    lanes: Vec<(Pos, usize)>,
    last: f32,
}
impl Traffic {
    pub fn update(
        &mut self,
        group: &super::group::Group,
        path: &[[f32; 4]],
        t: f32,
        dt: f32,
        cars: &[Car],
        wheels: &[(usize, [f32; 8])],
    ) {
        if !self.enabled {
            return;
        }
        self.lanes.clear();
        if t < 2.5 || !(0.025..0.16).contains(&dt) || t < self.last {
            self.moves.fill(Move::default());
            self.last = t;
            return;
        }
        self.last = t;
        for &(id, p, prev) in cars {
            let Some(i) = group.slot(id) else { continue };
            let old = self.moves[i];
            self.moves[i] = Move::default();
            if group.sample(id, t) != 1 {
                continue;
            }
            let Some((_, w)) = wheels.iter().find(|(k, _)| *k == id) else {
                continue;
            };
            let axis = [
                (w[0] + w[2] - w[4] - w[6]) * 0.5,
                (w[1] + w[3] - w[5] - w[7]) * 0.5,
            ];
            let (action, target) = self.plan(
                path,
                t,
                dt,
                (id, p, prev),
                axis,
                cars,
                old,
                super::surface::lane_clear,
            );
            self.moves[i] = action;
            if let Some(q) = target {
                self.lanes.push((q, id));
            }
        }
    }

    fn plan(
        &self,
        path: &[[f32; 4]],
        t: f32,
        dt: f32,
        (id, p, prev): Car,
        axis: [f32; 2],
        cars: &[Car],
        old: Move,
        road: impl Fn(Pos) -> bool,
    ) -> (Move, Option<Pos>) {
        let none = (Move::default(), None);
        let len = axis[0].hypot(axis[1]);
        let speed = dist(p, prev) / dt;
        if !(0.42..0.60).contains(&len) || !(0.0..14.).contains(&speed) {
            return none;
        }
        let (x, y) = (axis[0] / len, axis[1] / len);
        let local = |q: Pos| {
            (
                (q[0] - p[0]) * x + (q[1] - p[1]) * y,
                (q[0] - p[0]) * y - (q[1] - p[1]) * x,
            )
        };
        if local(prev).0 > 0.025 {
            return none;
        }
        let mut nearest = 4.5;
        let mut offset = 0.;
        let mut blocked = false;
        for &(other, q, b) in cars {
            if other == id || (p[2] - q[2]).abs() > 0.34 {
                continue;
            }
            let (f, l) = local(q);
            let v = dist(q, b) / dt;
            if f > 0.22
                && f < nearest
                && l.abs() < 0.53
                && v < 1.6
                && f < 1.35 + 0.44 * speed
                && (v < 0.7 || speed > v + 0.8 || local(b).0 > f + 0.03)
            {
                nearest = f;
                offset = l;
                blocked = true;
            }
        }
        if !blocked {
            return none;
        }
        // Match the local direction and deck. Do not steer a spun car away
        // from the native reverse/reset sequence.
        let mut best = 6.25;
        let mut right = 0.;
        let mut aligned = false;
        for (i, a) in path.iter().enumerate() {
            let b = path[(i + 1) % path.len()];
            let (u, v) = (b[0] - a[0], b[1] - a[1]);
            let h = u.hypot(v).max(0.001);
            let (dx, dy) = (p[0] - a[0], p[1] - a[1]);
            let along = ((dx * u + dy * v) / (h * h)).clamp(0., 1.);
            let dz = p[2] - a[2] - along * (b[2] - a[2]);
            let score = (dx - along * u).powi(2) + (dy - along * v).powi(2) + 16. * dz * dz;
            if score < best && dz.abs() < 0.45 {
                best = score;
                right = (dx * v - dy * u) / h;
                aligned = (x * u + y * v) / h > 0.72;
            }
        }
        if !aligned {
            return none;
        }
        // Do not sustain a full-throttle shove into the queue. Leave
        // a little torque at walking speed, so a moving queue can restart.
        let mut result = Move {
            time: t,
            gas: if speed < 0.6 { 0.17 } else { 0. },
            brake: if speed > 1.3 { 0.48 } else { 0. },
            side: 0.,
        };
        if speed > 5.5 || nearest > 2.65 || nearest < 0.44 {
            return (result, None);
        }
        let preferred = if old.flags(t) & 32 != 0 {
            old.side.signum()
        } else if offset.abs() > 0.09 {
            -offset.signum()
        } else if right > 0.15 {
            -1.
        } else {
            1.
        };
        for side in [preferred, -preferred] {
            let shift = side * 0.83;
            if (right + shift).abs() > 1.55 || (offset - shift).abs() < 0.73 {
                continue;
            }
            let point = |f: f32, l: f32| [p[0] + x * f + y * l, p[1] + y * f - x * l, p[2]];
            let target = point(nearest, shift);
            if self
                .lanes
                .iter()
                .any(|(q, _)| (q[2] - p[2]).abs() < 0.35 && dist(*q, target) < 0.95)
            {
                continue;
            }
            let busy = cars.iter().any(|&(other, q, b)| {
                if other == id || (p[2] - q[2]).abs() > 0.38 {
                    return false;
                }
                let (f, l) = local(q);
                let (bf, bl) = local(b);
                [0., 0.14, 0.28].iter().any(|&h| {
                    let a = f + (f - bf) * h / dt;
                    let r = l + (l - bl) * h / dt;
                    (-0.65..nearest + 1.05).contains(&a) && (r - shift).abs() < 0.68
                })
            });
            if busy
                || !road(point(0.45, shift * 0.62))
                || !road(target)
                || !road(point(nearest + 0.65, shift))
            {
                continue;
            }
            result.side = side * if speed < 2. { 0.62 } else { 0.34 };
            if speed < 2.4 {
                result.gas = 0.56;
                result.brake = 0.;
            }
            return (result, Some(target));
        }
        (result, None)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    const PATH: [[f32; 4]; 2] = [[-3., 0., 0., 20.], [5., 0., 0., 20.]];
    fn car(id: usize, x: f32, y: f32, z: f32) -> Car {
        (id, [x, y, z], [x, y, z])
    }
    #[test]
    fn lanes() {
        let mut a = Traffic::default();
        let me = car(1, 0., 0., 0.);
        let block = car(2, 1., 0., 0.);
        let right = car(3, 0., -0.8, 0.);
        let left = car(4, 0., 0.8, 0.);
        let run = |a: &Traffic, c: &[Car]| {
            a.plan(&PATH, 5., 0.08, me, [0.5, 0.], c, Move::default(), |_| true)
        };
        assert_eq!(run(&a, &[car(2, 1., 0., 1.)]).0.flags(5.), 0);
        assert_eq!(run(&a, &[right]).0.flags(5.), 0);
        let (cmd, q) = run(&a, &[block]);
        assert!(cmd.side > 0. && cmd.flags(5.2) == 0);
        a.lanes.push((q.unwrap(), 5));
        assert!(run(&a, &[block]).0.side < 0.);
        a.lanes.clear();
        assert!(run(&a, &[block, right]).0.side < 0.);
        assert_eq!(run(&a, &[block, left, right]).0.flags(5.), 16);
        assert_eq!(
            a.plan(
                &PATH,
                5.,
                0.08,
                me,
                [0.5, 0.],
                &[block],
                Move::default(),
                |_| false
            )
            .0
            .flags(5.),
            16
        );
        let mut v = [-0.2, 1., 0., 0., 1., 0.];
        let old = v;
        unsafe {
            let saved = cmd.apply(5., v.as_mut_ptr(), None).unwrap();
            assert!(v[0] > 0. && v[1] < 1.);
            saved.restore();
        }
        assert_eq!(v, old);
    }
    #[test]
    fn approaching_and_restore() {
        let a = Traffic::default();
        let mut me = car(1, 0., 0., 0.);
        me.2[0] = -0.64;
        let block = car(2, 3., 0., 0.);
        let (cmd, target) = a.plan(
            &PATH,
            5.,
            0.08,
            me,
            [0.5, 0.],
            &[block],
            Move::default(),
            |_| true,
        );
        assert!(target.is_none() && cmd.brake > 0.);
        let mut v = [0., 0.5, 0.1, 0., 1., 0.];
        unsafe {
            let original = Inputs(v.as_mut_ptr(), [0., 1., 0.]);
            let saved = cmd.apply(5., v.as_mut_ptr(), Some(original)).unwrap();
            assert!(v[1] == 0. && v[2] > 0.1);
            saved.restore();
            assert_eq!(v, [0., 1., 0., 0., 1., 0.]);
        }
    }
    #[test]
    #[ignore = "local 6F.9 jams"]
    fn replay_queue() {
        let dir = std::path::Path::new("../../BSR_Diagnostics/5X2/Game");
        for (name, file, start, end) in [
            ("kzs-1", "1797848924200-19144-2", 16., 25.),
            ("zwolle-0", "1797849039561-19144-4", 38., 45.),
        ] {
            let path = super::super::parse(
                &std::fs::read(dir.join(format!("Jobs/oem-{name}.brake"))).unwrap(),
            )
            .unwrap();
            let b = std::fs::read(dir.join(format!("Telemetry6A/{file}.bsr6"))).unwrap();
            let mut prev = [None; 32];
            let mut last = 0.;
            let road = crate::surface::replay_lane(&dir.join(format!(
                "Data/Tracks/{}_meta.fso",
                name.split_once('-').unwrap().0
            )));
            let mut hits = [0; 2];
            let mut a = Traffic::default();
            let mut cmds = [Move::default(); 32];
            let mut slots = std::collections::BTreeSet::new();
            for frame in b[b.iter().position(|v| *v == 10).unwrap() + 1..].chunks_exact(84 * 31) {
                let t = f32::from_le_bytes(frame[..4].try_into().unwrap());
                if t < start || t > end || t - last < 0.079 {
                    continue;
                }
                let dt = t - last;
                last = t;
                let mut cars = vec![];
                let mut ai = vec![];
                for r in frame.chunks_exact(84) {
                    let f = |i: usize| f32::from_le_bytes(r[i..i + 4].try_into().unwrap());
                    let id = r[4] as usize;
                    let p = [f(16), f(20), f(24)];
                    if let Some(q) = prev[id].replace(p) {
                        cars.push((id, p, q));
                        if r[5] == 0 && r[11] == 1 {
                            ai.push((
                                (id, p, q),
                                [
                                    (f(52) + f(60) - f(68) - f(76)) * 0.5,
                                    (f(56) + f(64) - f(72) - f(80)) * 0.5,
                                ],
                            ));
                        }
                    }
                }
                a.lanes.clear();
                for (me, axis) in ai {
                    let i = me.0;
                    let (cmd, q) = a.plan(&path, t, dt, me, axis, &cars, cmds[i], &road);
                    cmds[i] = cmd;
                    if cmd.time > 0. {
                        hits[usize::from(q.is_some())] += 1;
                        slots.insert(i);
                    }
                    if let Some(p) = q {
                        a.lanes.push((p, i));
                    }
                }
            }
            println!("{name} yield/bypass={hits:?} slots={slots:?}");
            assert!(hits[0] > 0 && hits[1] > 0);
        }
    }
}

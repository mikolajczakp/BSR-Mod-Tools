use super::*;

// Signed coordinates along the road, including the seam at the finish.
// Adjacent decks and neighbouring switchbacks cannot become the same lane.
struct Body {
    id: usize,
    p: Pos,
    s: f32,
    y: f32,
    speed: f32,
    vy: f32,
    cross: f32,
    cap: f32,
}
pub(super) struct Scene {
    length: f32,
    cars: Vec<Body>,
}

fn sideways(w: &[f32; 8], p: Pos, f: [f32; 2]) -> Option<f32> {
    let (mut x, mut y) = (0., 0.);
    for a in w.chunks_exact(2) {
        x += a[0] * 0.25;
        y += a[1] * 0.25;
    }
    if (x - p[0]).hypot(y - p[1]) > 0.6 {
        return None;
    }
    let (mut along, mut across, mut cov) = (0., 0., 0.);
    for a in w.chunks_exact(2) {
        let d = [a[0] - x, a[1] - y];
        let u = dot(d, f);
        let v = dot(d, [f[1], -f[0]]);
        along += u * u;
        across += v * v;
        cov += u * v;
    }
    let size = along + across;
    let anis = (along - across).hypot(2. * cov);
    if !(0.01..4.).contains(&size) || !(0.12..0.98).contains(&(anis / size)) {
        return None;
    }
    Some(((1. - (along - across) / anis) * 0.5).clamp(0., 1.).sqrt())
}

impl Scene {
    pub(super) fn new(
        road: &[[f32; 4]],
        field: &[Car],
        wheels: &[(usize, [f32; 8])],
    ) -> Option<Self> {
        let n = road.len();
        if n < 8 {
            return None;
        }
        let mut s = vec![0.];
        for (i, p) in road.iter().enumerate() {
            let q = road[(i + 1) % n];
            s.push(s[i] + (q[0] - p[0]).hypot(q[1] - p[1]));
        }
        if s[n] < 24. {
            return None;
        }
        let cars = field
            .iter()
            .filter_map(|c| {
                let (i, a) = crate::recovery::project(road, c.p)?;
                let p = road[i];
                let q = road[(i + 1) % n];
                let f = unit([q[0] - p[0], q[1] - p[1]])?;
                let right = [f[1], -f[0]];
                let cross = wheels
                    .iter()
                    .find(|x| x.0 == c.id)
                    .and_then(|x| sideways(&x.1, c.p, f))
                    .unwrap_or(0.35);
                Some(Body {
                    id: c.id,
                    p: c.p,
                    s: s[i] + a * (s[i + 1] - s[i]),
                    y: dot([c.p[0] - p[0], c.p[1] - p[1]], right),
                    speed: dot(c.v, f),
                    vy: dot(c.v, right),
                    cross,
                    cap: p[3].min(q[3]),
                })
            })
            .collect();
        Some(Self { length: s[n], cars })
    }
    fn gap(&self, a: &Body, b: &Body) -> f32 {
        let d = b.s - a.s;
        if d > self.length / 2. {
            d - self.length
        } else if d < -self.length / 2. {
            d + self.length
        } else {
            d
        }
    }
    pub(super) fn route(
        &self,
        id: usize,
        prev: Plan,
        t: f32,
        reserved: &[(Pos, f32)],
        tier: i32,
    ) -> Option<Plan> {
        let me = self.cars.iter().find(|b| b.id == id)?;
        let v = me.speed;
        if !(-0.15..=22.).contains(&v) || me.y.abs() > 1.6 || me.vy.abs() > 3.5 {
            return None;
        }
        let skill = tier.clamp(0, 4) as f32 / 4.;
        let buffer = 1.20 - 0.18 * skill;
        let hold = prev.action.predict && prev.side != 0. && prev.until > t;
        let mut best = None;
        let mut risk = f32::INFINITY;
        for b in &self.cars {
            if b.id == id {
                continue;
            }
            let d = self.gap(me, b);
            let locked = hold && prev.action.target == b.id && d > -1.2;
            if d > 11. || (!locked && d < 0.24) {
                continue;
            }
            let closing = v - b.speed;
            let slow =
                b.speed < 1.6 || b.cross > 0.67 || closing > 3. || (b.vy - me.vy).abs() > 1.1;
            if !locked && (!slow || closing < 0.25 && (v > 1.5 || b.speed > v + 0.5)) {
                continue;
            }
            let horizon = (d / closing.max(0.5)).clamp(0., 1.35);
            let lateral = b.y - me.y;
            let future = lateral + (b.vy - me.vy) * horizon.min(0.75);
            let width = 0.67 + 0.22 * b.cross;
            let threshold = buffer + (closing.max(0.) * (1.38 - 0.16 * skill)).clamp(2.4, 9.7);
            if !locked
                && (d > threshold
                    || (lateral.abs() > width && future.abs() > width && lateral * future > 0.))
            {
                continue;
            }
            let urgency = if locked && d < 0. {
                2.
            } else {
                (d - buffer) / closing.max(1.)
            };
            if urgency < risk {
                risk = urgency;
                best = Some(b);
            }
        }
        let b = best?;
        let gap = self.gap(me, b);
        let close = (v - b.speed).max(0.);
        let mut plan = Plan::default();
        let a = &mut plan.action;
        a.predict = true;
        a.gap = gap;
        a.target = b.id;
        a.offset = me.y;
        let mut cost = f32::INFINITY;
        // Evaluate the swept corridor, including cars converging from behind.
        for lane in [-1.03f32, -0.65, 0., 0.65, 1.03] {
            let side = (lane - b.y).signum();
            if (lane - b.y).abs() < 0.76 + 0.21 * b.cross
                || (hold && side != prev.side)
                || reserved.iter().any(|&(p, r)| {
                    r == side && (p[2] - me.p[2]).abs() < 0.45 && crate::pace::dist(me.p, p) < 2.1
                })
            {
                continue;
            }
            let move_time = 0.40 + 0.31 * (lane - me.y).abs();
            let mut safe = true;
            for c in &self.cars {
                if c.id == id {
                    continue;
                }
                let d = self.gap(me, c);
                if !(-6.0..=13.).contains(&d) {
                    continue;
                }
                let rel = v - c.speed;
                let margin = 0.63 + 0.20 * c.cross + 0.08 * (1. - skill);
                for h in 0..=10 {
                    let dt = h as f32 * 0.13;
                    if (d - rel * dt).abs() > 1.03 + rel.abs() * 0.066 {
                        continue;
                    }
                    let k = (dt / move_time).min(1.);
                    let y = me.y + (lane - me.y) * k + me.vy * dt * (1. - k);
                    let other = c.y + c.vy * dt.min(0.65);
                    let now = (me.y - c.y).abs();
                    if (other - y).abs() < margin
                        && !(d.abs() < 1.03
                            && now < margin
                            && (other - y).abs() + 0.001 >= now
                            && (lane - c.y) * (me.y - c.y) > 0.)
                    {
                        safe = false;
                        break;
                    }
                }
                if !safe {
                    break;
                }
            }
            if !safe {
                continue;
            }
            let score = (lane - me.y).abs()
                + 0.22 * lane.abs()
                + if hold {
                    (prev.action.lane - lane).abs()
                } else {
                    0.
                };
            if score < cost {
                cost = score;
                a.lane = lane;
                plan.side = side;
            }
        }
        let free = plan.side != 0.;
        if free {
            plan.until = if hold {
                prev.until
            } else {
                t + 1.55 - 0.25 * skill
            };
            let gain = if v < 3. { 0.46 } else { 0.22 };
            let limit = if v < 3. { 0.42 } else { 0.15 + 0.04 * skill };
            a.steer = ((a.lane - me.y) * gain - me.vy * 0.095).clamp(-limit, limit) as f64;
            a.drive = (0.40 + 0.24 * skill) as f64;
            // Only release a light native hold at walking speed with room to steer.
            a.release = v < 0.7 && gap > 1.45 && a.steer.abs() > 0.12 && close < 0.75;
        }
        // Reduce approach speed first. Retain the game's steering when boxed in.
        let stop = buffer + close * (0.37 - 0.06 * skill) + close * close / 11.;
        if gap > 0.
            && (!free || (me.y - b.y).abs() < 0.68 + 0.19 * b.cross && (gap > 1. || v > 1.2))
        {
            let needed = if free { stop * 0.74 } else { stop };
            if gap < needed && (close > 0.25 || v > 0.4 || !free && gap < buffer) {
                a.brake = ((needed - gap) * 0.45 + 0.18).clamp(0.18, 0.96) as f64;
            }
        }
        if !free && gap <= 0. {
            return None;
        }
        if !free && !hold && gap > stop && close < 0.5 {
            return None;
        }
        if !free && a.brake == 0. && gap > buffer {
            a.drive = 0.25;
        }
        if v > me.cap {
            a.drive = 0.;
        }
        Some(plan)
    }
}

pub fn apply_prediction(old: [f64; 3], a: Action, demand: f64) -> Option<[f64; 3]> {
    if !old.iter().all(|v| v.is_finite())
        || old[0].abs() > 1.65
        || old[1] < 0.
        || old[1] > 1.01
        || !(0.0..=1.01).contains(&old[2])
    {
        return None;
    }
    let steer = if a.steer != 0. {
        (old[0] * 0.66 + a.steer).clamp(-1., 1.)
    } else {
        old[0]
    };
    let brake = if a.release && old[2] <= 0.35 && demand == 0. {
        0.
    } else {
        old[2].max(demand)
    };
    let gas = if brake > 0. {
        0.
    } else if a.steer != 0. && a.gap > 1.2 && a.drive > 0. {
        old[1].max(0.32).min(a.drive)
    } else {
        old[1].min(a.drive)
    };
    Some([steer, gas, brake])
}

#[cfg(test)]
mod tests {
    use super::*;
    fn car(id: usize, s: f32, y: f32, speed: f32) -> Body {
        Body {
            id,
            s,
            y,
            p: [s, -y, 0.],
            speed,
            vy: 0.,
            cross: 0.,
            cap: 15.,
        }
    }
    #[test]
    fn blockage() {
        let w = [-0.15, -0.25, 0.15, -0.25, -0.15, 0.25, 0.15, 0.25];
        assert!(sideways(&w, [0.; 3], [1., 0.]).unwrap() > 0.99);
        assert!(sideways(&w, [0.; 3], [0., 1.]).unwrap() < 0.01);
        assert!(sideways(&[f32::NAN; 8], [0.; 3], [0., 1.]).is_none());
        let mut s = Scene {
            length: 80.,
            cars: vec![
                car(1, 78., 0., 6.),
                car(2, 2., 0., 0.),
                car(3, 2., 1., 0.),
                car(4, 2., -1., 0.),
            ],
        };
        s.cars[1].cross = 1.;
        for k in 0..5 {
            let p = s.route(1, Plan::default(), 10., &[], k).unwrap();
            assert!(p.action.brake > 0. && p.side == 0.);
            let c = apply_prediction([1.2, 0.9, 0.], p.action, p.action.brake).unwrap();
            assert_eq!(c[1], 0.);
            assert!(c[2] > 0.);
        }
        s.cars.pop();
        s.cars[0].speed = 2.6;
        let pass = s.route(1, Plan::default(), 10., &[], 3).unwrap();
        assert!(pass.side < 0. && pass.action.steer < 0.);
        s.cars.pop();
        assert_eq!(s.route(1, pass, 10.2, &[], 3).unwrap().side, pass.side);
        s.cars.push(car(4, 1., -1., 0.));
        assert_eq!(s.route(1, pass, 10.3, &[], 3).unwrap().side, 0.);
    }
    #[test]
    fn crossing() {
        let mut s = Scene {
            length: 80.,
            cars: vec![car(1, 0., 0., 7.), car(2, 5., 1.5, 2.)],
        };
        assert!(s.route(1, Plan::default(), 10., &[], 3).is_none());
        s.cars[1].vy = -2.;
        let p = s.route(1, Plan::default(), 10., &[], 3).unwrap();
        assert!(p.action.brake > 0. || p.action.steer < 0.);
        s.cars[1].s = 40.;
        s.cars[1].y = 0.;
        assert!(s.route(1, Plan::default(), 10., &[], 3).is_none());
    }
    #[test]
    fn bridge_and_restart() {
        let road = [
            [0., -3., 0., 12.],
            [0., 3., 0., 12.],
            [5., 5., 0., 12.],
            [5., 0., 1., 12.],
            [0., 0., 1., 12.],
            [-5., 0., 1., 12.],
            [-5., -5., 0., 12.],
            [0., -5., 0., 12.],
        ];
        let cars = [
            Car {
                id: 1,
                p: [1., 0., 1.07],
                v: [-6., 0.],
            },
            Car {
                id: 2,
                p: [0., 0., 0.07],
                v: [0.; 2],
            },
        ];
        let s = Scene::new(&road, &cars, &[]).unwrap();
        assert_eq!(s.cars.len(), 2);
        assert!(s.route(1, Plan::default(), 5., &[], 0).is_none());
        let s = Scene {
            length: 80.,
            cars: vec![car(1, 0., 0., 0.), car(2, 2., 0., 0.)],
        };
        let a = s.route(1, Plan::default(), 5., &[], 0).unwrap().action;
        assert!(apply_prediction([0., 0., 0.3], a, 0.).unwrap()[1] > 0.);
        assert_eq!(apply_prediction([0., 0., 0.3], a, 0.6).unwrap()[1], 0.);
    }
    #[test]
    fn replay_6c() {
        let Ok(root) = std::env::var("BSR_6B_REPLAY") else {
            return;
        };
        let game = std::path::Path::new(&root);
        let road =
            crate::pace::parse(&std::fs::read(game.join("Jobs/zz0003-100-0.brake")).unwrap())
                .unwrap();
        for run in [1, 2] {
            let name = if run == 1 {
                "1797802140455-472-1"
            } else {
                "1797802242201-472-2"
            };
            let data = std::fs::read(game.join(format!("Telemetry6A/{name}.bsr6"))).unwrap();
            let mut last = None;
            let mut prev = HashMap::<usize, Plan>::new();
            let (mut steps, mut brake, mut steer, mut seen, mut ahead) = (0, 0, 0, 0, 0);
            let mut contacts = HashMap::new();
            for frame in data
                .splitn(2, |v| *v == 10)
                .nth(1)
                .unwrap()
                .chunks_exact(84 * 31)
                .step_by(5)
            {
                let mut pos = [[0.; 3]; 31];
                let mut wheels = Vec::new();
                for row in frame.chunks_exact(84) {
                    let v = |i: usize| f32::from_le_bytes(row[i..i + 4].try_into().unwrap());
                    let id = row[4] as usize;
                    pos[id] = [v(16), v(20), v(24)];
                    wheels.push((id + 1, std::array::from_fn(|j| v(52 + 4 * j))));
                }
                let t = f32::from_le_bytes(frame[..4].try_into().unwrap());
                let Some(old) = last.replace(pos) else {
                    continue;
                };
                if t < 2. {
                    continue;
                }
                let field: Vec<_> = (0..31)
                    .filter(|&i| crate::pace::dist(pos[i], old[i]) < 3.)
                    .map(|i| Car {
                        id: i + 1,
                        p: pos[i],
                        v: std::array::from_fn(|k| (pos[i][k] - old[i][k]) * 10.),
                    })
                    .collect();
                let s = Scene::new(&road, &field, &wheels).unwrap();
                let mut reserved = vec![];
                for id in 1..=30 {
                    steps += 1;
                    let prior = prev.remove(&id).unwrap_or_default();
                    if run == 2
                        && (65.0..70.).contains(&t)
                        && crate::pace::dist(pos[id - 1], pos[30]) < 0.85
                    {
                        contacts.entry(id).or_insert(t);
                    }
                    if let Some(p) = s.route(id, prior, t, &reserved, if run == 1 { 4 } else { 0 })
                    {
                        let a = p.action;
                        prev.insert(id, p);
                        if p.side != 0. {
                            reserved.push((pos[id - 1], p.side));
                            steer += 1;
                        }
                        if a.brake > 0. {
                            brake += 1;
                        }
                        assert!(a.steer.is_finite() && a.brake.is_finite());
                        if run == 2 && (64.5..70.).contains(&t) && a.target == 31 {
                            seen += 1;
                            if a.gap > 2.
                                && (a.brake > 0. || p.side != 0.)
                                && !contacts.contains_key(&id)
                            {
                                ahead += 1;
                                if ahead < 5 {
                                    println!(
                                        "early t={t:.2} slot={} d={:.2} brake={:.2} side={}",
                                        id - 1,
                                        a.gap,
                                        a.brake,
                                        p.side
                                    );
                                }
                            }
                        }
                    }
                }
            }
            println!(
                "run={run} steps={steps} brake={brake} steer={steer} seen={seen} early={ahead}"
            );
            assert!(brake > 0 && steer > 0);
            if run == 2 {
                assert!(ahead > 0);
            }
        }
    }
}

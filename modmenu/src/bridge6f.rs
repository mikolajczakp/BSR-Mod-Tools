use super::{corner, Inputs, Pos};
type Node = [f32; 4];
#[derive(Default)]
pub(super) struct Bridge {
    pub smooth: bool,
    pub skill: bool,
    spans: Vec<(Node, Node)>,
    field: Vec<(usize, Pos, Pos)>,
    stamp: f32,
    dt: f32,
}
#[derive(Default, Copy, Clone, Debug)]
pub(super) struct Guard {
    // Positive yaw error and offset mean right of the route.
    yaw: f32,
    offset: f32,
    start: bool,
    pub(super) active: bool,
    lift: f64,
}
impl Bridge {
    pub fn prepare(&mut self, path: &[Node]) {
        *self = Self::default();
        for (i, &a) in path.iter().enumerate() {
            let b = path[(i + 1) % path.len()];
            let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
            let len = dx.hypot(dy);
            if len < 0.1 {
                continue;
            }
            // Only straight sections, never flatten the steering into a bend.
            let prev = path[(i + path.len() - 1) % path.len()];
            let next = path[(i + 2) % path.len()];
            let parallel = |x: f32, y: f32| dx * x + dy * y > 0.996 * len * x.hypot(y);
            if !parallel(a[0] - prev[0], a[1] - prev[1])
                || !parallel(next[0] - b[0], next[1] - b[1])
            {
                continue;
            }
            if path.iter().enumerate().any(|(j, c)| {
                let d = path[(j + 1) % path.len()];
                let (u, v) = (d[0] - c[0], d[1] - c[1]);
                let gap = i.abs_diff(j);
                gap.min(path.len() - gap) > 6
                    && (dx * v - dy * u).abs() > 0.55 * len * u.hypot(v)
                    && ((a[0] + b[0]) * 0.5 - c[0]).hypot((a[1] + b[1]) * 0.5 - c[1]) < 4.6
                    && ((a[2] + b[2]) * 0.5 - c[2]).abs() > 0.8
            }) {
                self.spans.push((a, b));
            }
        }
    }
    pub fn count(&self) -> usize {
        self.spans.len()
    }
    pub fn sample(&mut self, t: f32, dt: f32, field: &[(usize, Pos, Pos)]) {
        if self.spans.is_empty() || t > 4. {
            return;
        }
        self.stamp = t;
        self.dt = dt;
        self.field.clear();
        self.field.extend_from_slice(field);
    }
    pub fn plan(&self, id: usize, t: f32, p: Pos, axis: [f32; 2], speed: f32) -> Guard {
        let [ax, ay] = axis;
        let base = ax.hypot(ay);
        let mut out = Guard::default();
        if !(0.42..0.60).contains(&base) || !(0.0..30.).contains(&speed) {
            return out;
        }
        let mut best = 6.25;
        for &(a, b) in &self.spans {
            let (x, y) = (b[0] - a[0], b[1] - a[1]);
            let len = x.hypot(y);
            let (x, y) = (x / len, y / len);
            let (u, v) = (p[0] - a[0], p[1] - a[1]);
            let along = u * x + v * y;
            let offset = u * y - v * x;
            let dz = p[2] - a[2] - (b[2] - a[2]) * (along / len).clamp(0., 1.);
            let score = offset * offset + 16. * dz * dz;
            if !(-0.15..=len + 0.15).contains(&along)
                || dz.abs() > 0.36
                || score >= best
                || (ax * x + ay * y) / base < 0.70
            {
                continue;
            }
            best = score;
            let yaw = (ax * y - ay * x) / base;
            out = Guard {
                yaw,
                offset,
                start: t <= 3.2,
                active: true,
                lift: 0.,
            };
            if t <= 4.
                && (0.0..=0.15).contains(&(t - self.stamp))
                && (0.01..0.2).contains(&self.dt)
                && speed > 0.8
            {
                for &(other, q, old) in &self.field {
                    if other == id || (p[2] - q[2]).abs() > 0.32 {
                        continue;
                    }
                    let (dx, dy) = (q[0] - p[0], q[1] - p[1]);
                    let ahead = dx * x + dy * y;
                    let closing = speed - ((q[0] - old[0]) * x + (q[1] - old[1]) * y) / self.dt;
                    if (0.45..1.55).contains(&ahead)
                        && (dx * y - dy * x).abs() < 0.5
                        && closing > 0.4
                        && ahead < 0.85 + 0.32 * closing
                    {
                        out.lift = 0.8;
                    }
                }
            }
        }
        out
    }
}
impl Guard {
    fn steer(self, raw: f64) -> f64 {
        if !self.active || !raw.is_finite() {
            return raw;
        }
        let projected = self.offset + self.yaw * 2.0;
        let mut steer = raw;
        if self.start {
            // Hold the existing lane, not the centre line shared by both columns.
            let limit = if self.yaw.abs() > 0.035 && raw * (self.yaw as f64) < 0. {
                0.32
            } else {
                0.085
            };
            steer = raw.clamp(-limit, limit);
            if self.yaw.abs() > 0.065 && raw * self.yaw as f64 >= 0. {
                steer = (-0.55 * self.yaw as f64).clamp(-0.22, 0.22);
            }
        }
        if projected.abs() > 1.55 && projected * self.yaw > 0. && steer * projected as f64 >= 0. {
            steer = (-0.8 * self.yaw as f64).clamp(-0.27, 0.27);
        }
        steer
    }
    pub unsafe fn apply(self, p: *mut f64, cmd: corner::Assist) -> Option<Inputs> {
        let old = [*p, *p.add(1), *p.add(2)];
        let saved = cmd.apply(p);
        if !self.active || !old.iter().all(|v| v.is_finite()) {
            return saved;
        }
        let next = self.steer(old[0]);
        if self.lift > 0. && (0.0..=1.).contains(&old[1]) {
            *p.add(1) = (*p.add(1)).min(old[1] * (1. - self.lift));
        }
        if next != old[0] || *p.add(1) != old[1] {
            *p = next;
            return Some(Inputs(p, old));
        }
        saved
    }
}
#[test]
fn levels_and_spacing() {
    let mut bridge = Bridge::default();
    bridge.spans = vec![
        ([0., -4., 1., 9.], [0., 4., 1., 9.]),
        ([-4., 0., 0., 9.], [4., 0., 0., 9.]),
    ];
    let at = |b: &Bridge, t| b.plan(10, t, [0., 0., 1.], [0., 0.5], 3.);
    assert_eq!(at(&bridge, 1.).steer(1.3), 0.085);
    assert_eq!(at(&bridge, 6.).steer(1.3), 1.3);
    assert!(bridge.plan(10, 1., [0., 0., 0.], [0.5, 0.], 3.).active);
    assert!(!bridge.plan(10, 1., [0., 0., 0.], [0., 0.5], 3.).active);
    assert!(!bridge.plan(10, 1., [0., 0., 1.], [0., -0.5], 3.).active);
    for (pos, expected) in [([0., 1., 0.], 0.), ([1., 1., 1.], 0.), ([0., 1., 1.], 0.8)] {
        bridge.sample(1., 0.08, &[(20, pos, pos)]);
        assert_eq!(at(&bridge, 1.).lift, expected);
    }
    let mut controls = [1.32, 1., 0.1, 0., 1., 0.];
    let old = controls;
    unsafe {
        let saved = at(&bridge, 1.)
            .apply(controls.as_mut_ptr(), corner::Assist::default())
            .unwrap();
        assert!(controls[1] < 0.21);
        assert_eq!(&controls[2..], &old[2..]);
        saved.restore();
        assert_eq!(controls, old);
    }
}
#[test]
#[ignore = "local 6F.5 start"]
fn replay_bridge() {
    let dir = std::path::Path::new("../../BSR_Diagnostics/5X2/Game");
    let path = super::parse(&std::fs::read(dir.join("Jobs/zz0003-100-0.brake")).unwrap()).unwrap();
    let data = std::fs::read(dir.join("Telemetry6A/1797841219254-1988-2.bsr6")).unwrap();
    let mut bridge = Bridge::default();
    bridge.prepare(&path);
    let mut counts = [0; 32];
    let mut peak = 0f64;
    for r in data[data.iter().position(|v| *v == 10).unwrap() + 1..].chunks_exact(84) {
        let f = |i: usize| f32::from_le_bytes(r[i..i + 4].try_into().unwrap());
        let t = f(0);
        if t > 1.5 {
            break;
        }
        if r[5] != 0 || r[11] & 1 == 0 || !f(28).is_finite() {
            continue;
        }
        let pos = [f(16), f(20), f(24)];
        let axis = [
            (f(52) + f(60) - f(68) - f(76)) * 0.5,
            (f(56) + f(64) - f(72) - f(80)) * 0.5,
        ];
        let g = bridge.plan(r[4] as usize, t, pos, axis, 1.);
        let steer = f(28) as f64;
        let out = g.steer(steer);
        if out != steer {
            counts[r[4] as usize] += 1;
        }
        if r[4] == 19 && t < 1. {
            peak = peak.max(out);
            assert!(out <= 0.086);
        }
    }
    println!("spans={} corrected={counts:?} peak={peak}", bridge.count());
    assert!(counts[19] > 20 && counts[17] > 10 && counts[21] == 0);
}

// Per MID car, in simulation time. Motion reset also clears a pending handoff.
#[derive(Default, Copy, Clone)]
pub(super) struct Handoff {
    last: Option<(f32, f64)>,
    released: Option<f32>,
    guide: Option<f64>,
    conflict: Option<f32>,
}
impl Handoff {
    pub fn pending(&self) -> bool {
        self.last.is_some() && self.released.is_none()
    }
    pub fn started(&self) -> bool {
        self.released.is_some()
    }
    pub fn preview(&mut self, path: &[Node], pos: Pos, axis: [f32; 2], guard: Guard) {
        if !guard.active && self.last.is_none() {
            return;
        }
        self.guide = None;
        let [ax, ay] = axis;
        let wheel = ax.hypot(ay);
        if !(0.42..0.60).contains(&wheel) {
            return;
        }
        let mut best = 10.;
        for (i, &a) in path.iter().enumerate() {
            let b = path[(i + 1) % path.len()];
            let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
            let len = dx.hypot(dy);
            if len < 0.1 {
                continue;
            }
            let u = (((pos[0] - a[0]) * dx + (pos[1] - a[1]) * dy) / (len * len)).clamp(0., 1.);
            let dz = pos[2] - a[2] - u * (b[2] - a[2]);
            let cost =
                (pos[0] - a[0] - u * dx).powi(2) + (pos[1] - a[1] - u * dy).powi(2) + 16. * dz * dz;
            if dz.abs() > 0.4 || cost >= best {
                continue;
            }
            best = cost;
            // Blend tangents towards the next bend without pulling both lanes to the centre.
            let c = path[(i + 2) % path.len()];
            let x = (1. - u) * dx + u * (c[0] - b[0]);
            let y = (1. - u) * dy + u * (c[1] - b[1]);
            let norm = wheel * x.hypot(y);
            self.guide = if norm > 0.01 && ax * x + ay * y > 0.55 * norm {
                Some((0.85 * (ay * x - ax * y) / norm).clamp(-0.3, 0.3) as f64)
            } else {
                None
            };
        }
    }
    // Stop the blend clock while native steering still points far off the road.
    // Always return control after a bounded extension, or on reset/time discontinuity.
    pub fn adaptive(&mut self, t: f32, raw: f64, guarded: f64) -> f64 {
        if raw != guarded || self.last.is_none() {
            self.conflict = None;
        }
        if raw == guarded
            && self.last.is_some()
            && self.guide.is_some_and(|g| (raw - g).abs() > 0.52)
        {
            let start = *self.conflict.get_or_insert(t);
            if t - start < 3.6 && self.released.is_some_and(|r| t - r < 1.6) {
                self.released = Some(t);
            }
        }
        self.filter(t, raw, guarded)
    }
    pub fn filter(&mut self, t: f32, raw: f64, guarded: f64) -> f64 {
        if !raw.is_finite() || !guarded.is_finite() {
            *self = Self::default();
            return guarded;
        }
        if raw != guarded {
            self.last = Some((t, guarded));
            self.released = None;
            return guarded;
        }
        let Some((prev, last)) = self.last else {
            return raw;
        };
        let dt = t - prev;
        if !(0.0..=0.15).contains(&dt) {
            *self = Self::default();
            return raw;
        }
        let age = t - *self.released.get_or_insert(t);
        let fade = ((age - 1.1) / 1.1).clamp(0., 1.) as f64;
        let weight = fade * fade * (3. - 2. * fade);
        let safe = if let Some(g) = self.guide {
            raw.clamp(g - 0.09, g + 0.09)
        } else {
            raw.clamp(-0.22, 0.22)
        };
        let target = safe + (raw - safe) * weight;
        let rate = (1.35 + 4.0 * weight) * dt as f64;
        let out = target.clamp(last - rate, last + rate);
        self.last = Some((t, out));
        if age >= 2.6 || (age >= 2.2 && (out - raw).abs() < 0.0001) {
            *self = Self::default();
            return raw;
        }
        out
    }
}
#[test]
fn handoff_bounds() {
    let mut h = Handoff::default();
    assert_eq!(h.filter(0., 2.3, 2.3), 2.3);
    h.filter(0.1, 2.3, -0.04);
    let mut prev = -0.04;
    for i in 1..=250 {
        let out = h.filter(0.1 + i as f32 * 0.01, 2.3, 2.3);
        assert!((out - prev).abs() < 0.055);
        if i < 100 {
            assert!(out <= 0.22)
        }
        prev = out;
    }
    assert_eq!(prev, 2.3);
    h.filter(3., 1., 0.08);
    assert_eq!(h.filter(2., 1., 1.), 1.);
    assert!(Handoff::default().last.is_none());
}
#[test]
#[ignore = "local 6F.6 starts"]
fn replay_handoff() {
    let dir = std::path::Path::new("../../BSR_Diagnostics/5X2/Game");
    let path = super::parse(&std::fs::read(dir.join("Jobs/zz0003-100-0.brake")).unwrap()).unwrap();
    let mut runs = 0;
    for entry in std::fs::read_dir(dir.join("Telemetry6A"))
        .unwrap()
        .flatten()
    {
        let name = entry.file_name().to_string_lossy().into_owned();
        if !name.contains("-21256-") || !name.ends_with(".bsr6") {
            continue;
        }
        let data = std::fs::read(entry.path()).unwrap();
        let mut h = Handoff::default();
        let mut last = 0.;
        let mut first = None;
        let mut peak = 0f64;
        for r in data[data.iter().position(|v| *v == 10).unwrap() + 1..].chunks_exact(84) {
            let f = |i: usize| f32::from_le_bytes(r[i..i + 4].try_into().unwrap());
            let t = f(0);
            if t > 5.8 {
                break;
            }
            if r[4] != 18 || t < 2. || r[11] & 1 == 0 {
                continue;
            }
            let pos = [f(16), f(20), f(24)];
            let axis = [
                (f(52) + f(60) - f(68) - f(76)) * 0.5,
                (f(56) + f(64) - f(72) - f(80)) * 0.5,
            ];
            let raw = f(28) as f64;
            let guarded = f(40) as f64;
            h.preview(
                &path,
                pos,
                axis,
                Guard {
                    active: raw != guarded,
                    ..Default::default()
                },
            );
            let out = h.filter(t, raw, guarded);
            if first.is_none() && guarded == raw && raw > 2. && t > 2.7 {
                assert!((out - last).abs() < 0.04);
                first = Some((t, raw, out));
            }
            if (2.9..3.9).contains(&t) {
                peak = peak.max(out.abs());
            }
            last = out;
        }
        println!("{name} first={first:?} peak={peak:.3}");
        assert!(first.is_some() && peak <= 0.391);
        runs += 1;
    }
    assert_eq!(runs, 3);
}

#[test]
#[ignore = "local 6F.6a starts"]
fn replay_skill() {
    let dir = std::path::Path::new("../../BSR_Diagnostics/5X2/Game");
    let path = super::parse(&std::fs::read(dir.join("Jobs/zz0003-100-0.brake")).unwrap()).unwrap();
    let mut runs = 0;
    for entry in std::fs::read_dir(dir.join("Telemetry6A"))
        .unwrap()
        .flatten()
    {
        let name = entry.file_name().to_string_lossy().into_owned();
        if !name.contains("-9644-") || !name.ends_with(".bsr6") {
            continue;
        }
        let data = std::fs::read(entry.path()).unwrap();
        let mut h = Handoff::default();
        let mut bridge = Bridge::default();
        bridge.prepare(&path);
        let mut first = None;
        let mut peak = 0f64;
        for r in data[data.iter().position(|v| *v == 10).unwrap() + 1..].chunks_exact(84) {
            let f = |i: usize| f32::from_le_bytes(r[i..i + 4].try_into().unwrap());
            let t = f(0);
            if t > 5.8 {
                break;
            }
            if r[4] != 18 || t < 2. || r[11] & 1 == 0 {
                continue;
            }
            let pos = [f(16), f(20), f(24)];
            let axis = [
                (f(52) + f(60) - f(68) - f(76)) * 0.5,
                (f(56) + f(64) - f(72) - f(80)) * 0.5,
            ];
            let raw = f(28) as f64;
            let guarded = bridge.plan(18, t, pos, axis, 3.).steer(raw);
            h.preview(
                &path,
                pos,
                axis,
                Guard {
                    active: raw != guarded,
                    ..Default::default()
                },
            );
            let out = h.adaptive(t, raw, guarded);
            if (4.1..4.85).contains(&t) {
                peak = peak.max(out.abs());
                if (f(40) as f64).abs() > 0.6 {
                    first = Some(t);
                }
            }
        }
        println!("{name} peak={peak:.3}");
        assert!(first.is_some() && peak < 0.4);
        runs += 1;
    }
    assert_eq!(runs, 3);
}

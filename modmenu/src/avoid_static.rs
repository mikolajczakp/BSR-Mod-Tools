//! 6E.2: stationary human car only, validated 3.60 m Oval_01 corridor.
use super::*;
#[derive(Default)]
pub(super) struct Avoid {
    anchor: Option<(f32, Pos)>,
    pub(super) active: Option<Pass>,
    pub(super) last_min: f32,
}
#[derive(Clone, Copy)]
pub(super) struct Pass {
    pub(super) gap: f32,
    pub(super) lane: f32,
    pub(super) min: f32,
    pub(super) offset: f32,
    pub(super) stop: bool,
}
fn smooth(v: f32) -> f32 {
    let x = v.clamp(0., 1.);
    x * x * (3. - 2. * x)
}
pub(super) fn distance(road: &Road, a: (usize, f32), b: (usize, f32)) -> f32 {
    let len = |i: usize| {
        let p = road[i];
        let q = road[(i + 1) % road.len()];
        (q[0] - p[0]).hypot(q[1] - p[1])
    };
    let n = road.len();
    // Stay on the ordered course, including the seam and the bridge.
    let mut d = b.1 * len(b.0) - a.1 * len(a.0);
    if (b.0 + n - a.0) % n <= n / 2 {
        for k in 0..(b.0 + n - a.0) % n {
            d += len((a.0 + k) % n);
        }
    } else {
        for k in 0..(a.0 + n - b.0) % n {
            d -= len((b.0 + k) % n);
        }
    }
    d
}
impl Avoid {
    pub(super) fn observe(&mut self, t: f32, car: Option<(Pos, [f32; 8])>, road: &Road, p: Pos) {
        let old = self.active.take();
        if let Some(pass) = old {
            self.last_min = pass.min;
        }
        let Some((q, w)) = car else {
            self.anchor = None;
            return;
        };
        if !q.iter().all(|v| v.is_finite()) {
            self.anchor = None;
            return;
        }
        let (since, origin) = *self.anchor.get_or_insert((t, q));
        if t < since
            || dist(origin, q) > if old.is_some() { 0.38 } else { 0.12 }
            || (origin[2] - q[2]).abs() > 0.25
        {
            self.anchor = Some((t, q));
            return;
        }
        if t - since < 0.32 {
            return;
        }
        let Some(a) = recovery::project(road, p) else {
            return;
        };
        let Some(b) = recovery::project(road, q) else {
            return;
        };
        let gap = distance(road, a, b);
        if !(-7.0..=15.).contains(&gap) || old.is_none() && gap <= 0. {
            return;
        }
        let u = road[b.0];
        let v = road[(b.0 + 1) % road.len()];
        let dx = v[0] - u[0];
        let dy = v[1] - u[1];
        let len = dx.hypot(dy);
        let offset = ((q[0] - u[0]) * dy - (q[1] - u[1]) * dx) / len;
        let cross = forward(q, w).map_or(1., |[x, y]| ((x * dy - y * dx) / len).abs().min(1.));
        let margin = 1.04 + 0.20 * cross;
        if old.is_none() && offset.abs() > margin {
            return;
        }
        // Keep the side until the rear clears. The lane centre remains >=0.56 m from either edge.
        let side = old.map_or_else(|| if offset > 0. { -1. } else { 1. }, |a| a.lane.signum());
        let desired = side * (margin + side * offset).clamp(0.52, 1.24);
        let lane = old.map_or(desired, |a| a.lane + (desired - a.lane).clamp(-0.02, 0.02));
        let min = dist(p, q).min(old.map_or(f32::INFINITY, |a| a.min));
        let start = road[a.0];
        let end = road[(a.0 + 1) % road.len()];
        let (x, y) = (end[0] - start[0], end[1] - start[1]);
        let lat = ((p[0] - start[0]) * y - (p[1] - start[1]) * x) / x.hypot(y);
        let stop = gap > 0.
            && ((lane - offset).abs() < 0.90 || (gap < 1.65 && (lat - offset).abs() < 0.76));
        self.active = Some(Pass {
            gap,
            lane,
            min,
            offset,
            stop,
        });
    }
}
impl Pass {
    pub(super) fn shift(self, look: f32) -> f32 {
        let d = self.gap - look;
        self.lane * smooth((8.5 - d) / 5.5) * smooth((6.5 + d) / 3.5)
    }
    pub(super) fn limit(self) -> f32 {
        if self.stop {
            return 0.;
        }
        (3.45f32.powi(2) + 5.0 * (self.gap - 4.0).max(0.) + 6.0 * (-self.gap - 1.0).max(0.)).sqrt()
    }
}
// Interpolate normals so the lateral target does not snap at segment boundaries.
pub(super) fn normal(road: &Road, i: usize, f: f32) -> [f32; 2] {
    let n = road.len();
    let tangent = |k: usize| {
        let a = road[(k + n - 1) % n];
        let b = road[(k + 1) % n];
        [b[0] - a[0], b[1] - a[1]]
    };
    let a = tangent(i);
    let b = tangent(i + 1);
    let x = a[0] + f * (b[0] - a[0]);
    let y = a[1] + f * (b[1] - a[1]);
    let len = x.hypot(y).max(0.001);
    [y / len, -x / len]
}

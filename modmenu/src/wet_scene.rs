use super::Point;
fn sub(a: Point, b: Point) -> Point {
    std::array::from_fn(|i| a[i] - b[i])
}
fn dot(a: Point, b: Point) -> f32 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}
fn cross(a: Point, b: Point) -> Point {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}
struct Face {
    a: Point,
    u: Point,
    v: Point,
    color: [u8; 3],
}
pub struct Scene {
    lo: Point,
    hi: Point,
    children: Option<Box<[Scene; 2]>>,
    faces: Vec<Face>,
}
impl Scene {
    pub fn load(meta: Option<&str>) -> Option<Self> {
        use std::io::Read;
        let path = std::path::Path::new(meta?)
            .parent()?
            .join("world_reflect.bin");
        let mut data = Vec::new();
        std::fs::File::open(path)
            .ok()?
            .take(9 + 39 * 250000)
            .read_to_end(&mut data)
            .ok()?;
        let rows = data.strip_prefix(b"BSRREF01")?;
        if rows.is_empty() || rows.len() % 39 != 0 {
            return None;
        }
        let mut faces = Vec::new();
        for row in rows.chunks_exact(39) {
            let p: [f32; 9] = std::array::from_fn(|i| {
                f32::from_le_bytes(row[i * 4..i * 4 + 4].try_into().unwrap())
            });
            if !p.iter().all(|v| v.abs() < 100000.) {
                return None;
            }
            let a = [p[0], p[1], p[2]];
            faces.push(Face {
                a,
                u: sub([p[3], p[4], p[5]], a),
                v: sub([p[6], p[7], p[8]], a),
                color: row[36..].try_into().ok()?,
            });
        }
        super::log_debug(&format!("[Puddles] reflection faces={}", faces.len()));
        Some(Self::build(faces))
    }
    fn build(mut faces: Vec<Face>) -> Self {
        let mut lo = [f32::MAX; 3];
        let mut hi = [f32::MIN; 3];
        for f in &faces {
            for i in 0..3 {
                lo[i] = lo[i].min(f.a[i] + f.u[i].min(f.v[i]).min(0.));
                hi[i] = hi[i].max(f.a[i] + f.u[i].max(f.v[i]).max(0.));
            }
        }
        let children = if faces.len() > 6 {
            let k = (0..3)
                .max_by(|&a, &b| (hi[a] - lo[a]).total_cmp(&(hi[b] - lo[b])))
                .unwrap();
            let center = |f: &Face| 3. * f.a[k] + f.u[k] + f.v[k];
            let mid = faces.len() / 2;
            faces.select_nth_unstable_by(mid, |a, b| center(a).total_cmp(&center(b)));
            let right = faces.split_off(mid);
            Some(Box::new([
                Self::build(std::mem::take(&mut faces)),
                Self::build(right),
            ]))
        } else {
            None
        };
        Self {
            lo,
            hi,
            children,
            faces,
        }
    }
    pub fn trace(&self, p: Point, d: Point) -> Option<([u8; 3], f32)> {
        let inv = d.map(|x| if x.abs() < 1e-8 { 1e8 } else { 1. / x });
        let mut hit = ([0; 3], 42.);
        self.cast(p, d, inv, &mut hit);
        (hit.1 < 42.).then_some(hit)
    }
    fn cast(&self, p: Point, d: Point, inv: Point, hit: &mut ([u8; 3], f32)) {
        let mut near = 0.005f32;
        let mut far = hit.1;
        for i in 0..3 {
            let a = (self.lo[i] - p[i]) * inv[i];
            let b = (self.hi[i] - p[i]) * inv[i];
            near = near.max(a.min(b));
            far = far.min(a.max(b));
            if near > far {
                return;
            }
        }
        if let Some(pair) = &self.children {
            for c in pair.iter() {
                c.cast(p, d, inv, hit)
            }
            return;
        }
        for f in &self.faces {
            let h = cross(d, f.v);
            let det = dot(f.u, h);
            if det.abs() < 1e-8 {
                continue;
            }
            let s = sub(p, f.a);
            let u = dot(s, h) / det;
            if !(0.0..=1.).contains(&u) {
                continue;
            }
            let q = cross(s, f.u);
            let v = dot(d, q) / det;
            if v < 0. || u + v > 1. {
                continue;
            }
            let t = dot(f.v, q) / det;
            if t > 0.005 && t < hit.1 {
                *hit = (f.color, t)
            }
        }
    }
}
#[test]
#[ignore = "installed laboratory"]
fn surface_reflections() {
    let scene = Scene::load(Some("../../CustomTracks/Grip_5Q/real80_meta.fso")).unwrap();
    let mut hits = 0;
    for i in 0..1000 {
        let x = scene.lo[0] + (scene.hi[0] - scene.lo[0]) * i as f32 / 1000.;
        if scene
            .trace([x, scene.lo[1] - 1., 0.22], [0., 1., 0.001])
            .is_some()
        {
            hits += 1
        }
    }
    println!("reflection hits {hits}");
    assert!(hits > 0);
}

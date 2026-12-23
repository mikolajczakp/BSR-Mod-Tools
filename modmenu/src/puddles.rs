//! Wet World V2 roads. Sample the same field as the two rear wheel emitters.
use super::*;
type Point = [f32; 3];
type Triangle = [[f32; 4]; 3];
static WET: AtomicBool = AtomicBool::new(false);
static NATIVE: AtomicBool = AtomicBool::new(false);
static SPRAY_MAP: AtomicBool = AtomicBool::new(false);

pub fn native_lab() -> bool {
    NATIVE.load(Ordering::Relaxed)
}

pub fn spray_file(rain: bool) {
    SPRAY_MAP.store(rain, Ordering::Relaxed);
    if native_lab() {
        log_debug(&format!("[Puddles] native spray opened rain={rain}"));
    }
}

pub fn native_spray() -> bool {
    native_lab() && SPRAY_MAP.load(Ordering::Relaxed)
}
static REPORTED: AtomicBool = AtomicBool::new(false);
#[path = "wet_scene.rs"]
mod wet_scene;
use wet_scene::Scene;
static MESH: Mutex<(Vec<Triangle>, Option<Scene>, bool)> = Mutex::new((Vec::new(), None, false));

pub fn set_wet(value: bool) {
    WET.store(value && !NATIVE.load(Ordering::Relaxed), Ordering::Relaxed);
}

fn tessellate(face: [f32; 9], out: &mut Vec<Triangle>) {
    // Sample within each road face, preserving banking and bridge elevations.
    let edge = |i: usize, j: usize| (face[i] - face[j]).hypot(face[i + 1] - face[j + 1]);
    let n = (edge(0, 3).max(edge(3, 6)).max(edge(6, 0)) / 0.22)
        .ceil()
        .clamp(1., 32.) as usize;
    let point = |i: usize, j: usize| {
        let u = i as f32 / n as f32;
        let v = j as f32 / n as f32;
        let axis = |k: usize| face[k] * (1. - u - v) + u * face[k + 3] + v * face[k + 6];
        let (x, y) = (axis(0), axis(1));
        [x, y, axis(2) + 0.006, puddle_at(x, y)]
    };
    let mut previous: Vec<_> = (0..=n).map(|j| point(0, j)).collect();
    let mut add = |a: [f32; 4], b: [f32; 4], c: [f32; 4]| {
        if a[3].max(b[3]).max(c[3]) > 0.015 {
            out.push([a, b, c]);
        }
    };
    for i in 1..=n {
        let mut left = point(i, 0);
        for j in 0..=n - i {
            add(previous[j], previous[j + 1], left);
            previous[j] = left;
            if j < n - i {
                let right = point(i, j + 1);
                add(left, previous[j + 1], right);
                left = right;
            }
        }
    }
}

// Grip_5Q is a flat ribbon of paired triangles with wide, level verges.
// Match longitudinal samples across the road/verge seam. The original
// barycentric grid oversampled short edges and smeared details across lanes.
fn fine_ribbon(roads: &[[f32; 9]]) -> Option<Vec<Triangle>> {
    if roads.len() != 884 {
        return None;
    }
    let mut mesh = Vec::new();
    for pair in roads.chunks_exact(2) {
        let (a, b) = (pair[0], pair[1]);
        if a[..3] != b[..3]
            || a[6..] != b[3..6]
            || [a[2], a[5], a[8], b[8]].iter().any(|&z| z != 0.)
        {
            return None;
        }
        let len = |i: usize, j: usize| (a[i] - a[j]).hypot(a[i + 1] - a[j + 1]);
        if !(4.99..5.01).contains(&len(3, 6)) || !(0.3..1.).contains(&len(0, 3)) {
            return None;
        }
        let n = (len(0, 3).max((b[3] - b[6]).hypot(b[4] - b[7])) / 0.046).ceil() as usize;
        if !(1..=24).contains(&n) {
            return None;
        }
        let mut prev = [[0.; 4]; 141];
        for i in 0..=n {
            let t = i as f32 / n as f32;
            let mut left = [0.; 4];
            for j in 0..=140 {
                let u = (j as f32 - 14.) / 112.;
                let axis = |k: usize| {
                    let start = a[k] * (1. - u) + b[k + 6] * u;
                    let end = a[k + 3] * (1. - u) + a[k + 6] * u;
                    start * (1. - t) + end * t
                };
                let (x, y) = (axis(0), axis(1));
                let s = (j.min(140 - j) as f32 / 14.).min(1.);
                let p = [x, y, 0.006, puddle_at(x, y) * s * s * (3. - 2. * s)];
                if i > 0 && j > 0 {
                    for tri in [[prev[j - 1], prev[j], p], [prev[j - 1], p, left]] {
                        if tri.iter().any(|v| v[3] > 0.015) {
                            mesh.push(tri)
                        }
                    }
                    prev[j - 1] = left;
                }
                if i == 0 || j == 140 {
                    prev[j] = p
                }
                left = p;
            }
        }
        if mesh.len() > 300000 {
            return None;
        }
    }
    Some(mesh)
}

pub fn prepare(roads: impl Iterator<Item = [f32; 9]>, meta: Option<&str>) {
    REPORTED.store(false, Ordering::Relaxed);
    set_wet(false);
    let lab = meta
        .and_then(|m| std::path::Path::new(m).parent()?.file_name()?.to_str())
        .is_some_and(|s| s.eq_ignore_ascii_case("Grip_5Q"));
    let native = meta.is_some_and(|m| native_marker(std::path::Path::new(m)));
    NATIVE.store(native, Ordering::Relaxed);
    SPRAY_MAP.store(false, Ordering::Relaxed);
    if native {
        if let Ok(mut active) = MESH.lock() {
            *active = (Vec::new(), None, false);
        }
        log_debug("[Puddles] native g_reflection, CPU layer off");
        return;
    }
    let mut roads = roads;
    let mut saved = Vec::new();
    let fine = if lab {
        saved.extend(roads.by_ref());
        fine_ribbon(&saved)
    } else {
        None
    };
    let detailed = fine.is_some();
    let mesh = if let Some(detail) = fine {
        log_debug("[Puddles] Grip_5Q fine ribbon 0.04464m verge 0.625m");
        detail
    } else {
        let mut mesh = Vec::new();
        for face in saved.into_iter().chain(roads) {
            if mesh.len() > 300_000 {
                log_debug("[Puddles] mesh budget exceeded");
                break;
            }
            tessellate(face, &mut mesh);
        }
        mesh
    };
    if let Ok(mut active) = MESH.lock() {
        log_debug(&format!("[Puddles] prepared triangles={}", mesh.len()));
        let scene = if mesh.is_empty() {
            None
        } else {
            Scene::load(meta)
        };
        *active = (mesh, scene, detailed);
    }
}

fn native_marker(meta: &std::path::Path) -> bool {
    use std::io::Read;
    const TAG: &[u8] = b"GRIP5Q_NATIVE_1\n";
    let Some(dir) = meta.parent() else {
        return false;
    };
    let Ok(file) = std::fs::File::open(dir.join("world_native_wet.txt")) else {
        return false;
    };
    let mut bytes = Vec::new();
    file.take(TAG.len() as u64 + 1)
        .read_to_end(&mut bytes)
        .is_ok()
        && (bytes == TAG || bytes == b"BSR_NATIVE_2\n")
}

#[test]
#[ignore = "installed laboratory"]
fn surface_native_lab() {
    use std::path::Path;
    assert!(native_marker(Path::new(
        "../../CustomTracks/Grip_5Q/real80_meta.fso"
    )));
    assert!(!native_marker(Path::new("../../Data/Tracks/real80_meta.fso")));
}

// Intersect the three planes clip.x = clip.y = clip.w = 0.
fn eye(m: &[f32; 16]) -> Option<Point> {
    let column = |i: usize| [m[i], m[i + 4], m[i + 8]];
    let cross = |a: Point, b: Point| {
        [
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        ]
    };
    let (a, b, c) = (column(0), column(1), column(3));
    let (u, v, w) = (cross(b, c), cross(c, a), cross(a, b));
    let det = a[0] * u[0] + a[1] * u[1] + a[2] * u[2];
    if !det.is_finite() || det.abs() < 1e-6 {
        return None;
    }
    Some(std::array::from_fn(|i| {
        -(m[12] * u[i] + m[13] * v[i] + m[15] * w[i]) / det
    }))
}

fn reflect(
    m: &[f32; 16],
    eye: Point,
    p: [f32; 4],
    w: f32,
    h: f32,
    scene: Option<&Scene>,
    cars: &[Point],
) -> Option<D3dTlVertex> {
    let [x, y, z, water] = p;
    let c = clip_coords(m, p);
    if c[3] < 0.001 {
        return None;
    }
    let rhw = 1. / c[3];
    let sx = (1. + (c[0] * rhw).clamp(-1., 1.)) * w * 0.5;
    let sy = (1. - (c[1] * rhw).clamp(-1., 1.)) * h * 0.5;
    let depth = (c[2] * rhw).clamp(0., 1.);
    let (dx, dy, dz) = (x - eye[0], y - eye[1], eye[2] - z);
    let distance = (dx * dx + dy * dy + dz * dz).sqrt().max(0.01);
    let grazing = 1. - (dz / distance).abs().min(1.);
    // A soft sky gradient with broad cloud bands and fine surface ripples.
    let ripple = (x * 7. + y * 11.).sin() * 0.13;
    let clouds = ((dx * 7. + dy * 4. + dz * 13.) / distance + ripple).sin();
    let band = ((dy * 12. - dx * 6. + dz * 5.) / distance - ripple).cos();
    let highlight = ((clouds + 0.4 * band - 0.28) * 1.25).clamp(0., 1.);
    let light = (62. + 37. * grazing + 97. * highlight + 13. * band) as u32;
    let mut rgb = (light << 16) | ((light + 14) << 8) | (light + 28);
    let mut gain = 1.;
    if dz > 0. && water > 0.01 && distance < 32. {
        if let Some((color, t)) =
            scene.and_then(|s| s.trace([x, y, z], [dx / distance, dy / distance, dz / distance]))
        {
            let fog = (t / 42.).min(1.);
            let channel = |i: usize| {
                (color[i] as f32 * 0.72 * (1. - fog) + fog * 108. + 10. + i as f32 * 5.) as u32
            };
            rgb = channel(0) << 16 | channel(1) << 8 | channel(2);
            gain = 1.28;
        }
    }
    // Keep the native contact shadow visible through a soft transition.
    let nearest = cars.iter().fold(0.79f32.powi(2), |best, q| {
        best.min((q[0] - x).powi(2) + (q[1] - y).powi(2) + (q[2] - z).powi(2))
    });
    let a = ((0.79 - nearest.sqrt()) / 0.42).clamp(0., 1.);
    let contact = a * a * (3. - 2. * a);
    let fade = ((32. - distance) / 12.).clamp(0., 1.);
    let alpha = (water * fade * (119. + 52. * grazing.powi(3)) * gain * (1. - contact)) as u32;
    Some(D3dTlVertex {
        x: sx,
        y: sy,
        z: depth,
        rhw,
        color: rgb | (alpha << 24),
    })
}

fn clip_coords(m: &[f32; 16], p: [f32; 4]) -> [f32; 4] {
    std::array::from_fn(|i| m[i] * p[0] + m[i + 4] * p[1] + m[i + 8] * p[2] + m[i + 12])
}
fn planes([x, y, z, w]: [f32; 4]) -> [f32; 7] {
    [w - 0.01, z, w - z, w + x, w - x, w + y, w - y]
}
fn clip_triangle(m: &[f32; 16], tri: &Triangle, poly: &mut Vec<[f32; 4]>, tmp: &mut Vec<[f32; 4]>) {
    poly.clear();
    let d = tri.map(|p| planes(clip_coords(m, p)));
    let mut mask = 0;
    for k in 0..7 {
        if d.iter().all(|v| v[k] < 0.) {
            return;
        }
        if d.iter().any(|v| v[k] < 0.) {
            mask |= 1 << k
        }
    }
    poly.extend_from_slice(tri);
    for k in 0..7 {
        if mask & (1 << k) == 0 {
            continue;
        }
        let Some(mut a) = poly.last().copied() else {
            return;
        };
        let mut da = planes(clip_coords(m, a))[k];
        tmp.clear();
        for &b in poly.iter() {
            let db = planes(clip_coords(m, b))[k];
            if (da < 0.) != (db < 0.) {
                let t = da / (da - db);
                tmp.push(std::array::from_fn(|i| a[i] + t * (b[i] - a[i])));
            }
            if db >= 0. {
                tmp.push(b)
            }
            a = b;
            da = db;
        }
        std::mem::swap(poly, tmp);
    }
}
#[test]
fn surface_puddle_edges() {
    let m = [
        1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1.,
    ];
    let (mut poly, mut tmp) = (vec![], vec![]);
    for axis in 0..2 {
        for side in [-1., 1.] {
            let mut tri = [[0., 0., 0.5, 1.], [0., 0., 0.5, 1.], [0., 0., 0.5, 0.]];
            tri[1][1 - axis] = 0.5;
            tri[2][axis] = 2. * side;
            clip_triangle(&m, &tri, &mut poly, &mut tmp);
            assert_eq!(poly.len(), 4);
            assert_eq!(
                poly.iter()
                    .filter(|v| v[axis] == side && v[3] == 0.5)
                    .count(),
                2
            );
        }
    }
}

pub unsafe fn draw(renderer: usize, m: &[f32; 16], w: f32, h: f32, sample: Option<Sample>) {
    if !WET.load(Ordering::Relaxed) {
        return;
    }
    let Ok(mesh) = MESH.try_lock() else { return };
    let Some(camera) = eye(m) else { return };
    let mut cars = Vec::with_capacity(8);
    if let Some(s) = sample {
        cars.push(s.pos);
        if mesh.2 && !s.solo {
            opponents::shadow_positions(&mut cars);
        }
    }
    let mut verts = Vec::new();
    let mut poly = Vec::with_capacity(12);
    let mut tmp = Vec::with_capacity(12);
    // Tessellation shares vertices among up to six faces. Cache only this view.
    let mut cache = vec![None; 4096];
    let mut samples = 0;
    let mut shade = |v: [f32; 4]| {
        let hash =
            v[0].to_bits().wrapping_mul(2654435761) ^ v[1].to_bits().wrapping_mul(2246822519);
        let slot = &mut cache[(hash >> 20) as usize];
        if let Some((key, value)) = *slot {
            if key == v {
                return Some(value);
            }
        }
        let value = reflect(m, camera, v, w, h, mesh.1.as_ref(), &cars)?;
        samples += 1;
        *slot = Some((v, value));
        Some(value)
    };
    for tri in mesh.0.iter() {
        let p = tri[0];
        if (p[0] - camera[0]).abs() > 33. || (p[1] - camera[1]).abs() > 33. {
            continue;
        }
        clip_triangle(m, tri, &mut poly, &mut tmp);
        if poly.len() < 3 {
            continue;
        }
        let Some(a) = shade(poly[0]) else { continue };
        let Some(mut b) = shade(poly[1]) else {
            continue;
        };
        for &v in &poly[2..] {
            let Some(c) = shade(v) else { break };
            if (a.color | b.color | c.color) >> 24 != 0 {
                verts.extend([a, b, c]);
            }
            b = c;
        }
    }
    drop(mesh);
    for batch in verts.chunks(12000) {
        let hr = sectors::draw_layer(renderer, batch, true);
        if !REPORTED.swap(true, Ordering::Relaxed) {
            log_debug(&format!(
                "[Puddles] visible triangles={} samples={samples} contacts={} first_batch={hr:?}",
                verts.len() / 3,
                cars.len()
            ));
        }
    }
}

#[test]
#[ignore = "requires installed Grip_5Q"]
fn surface_puddles_all_road_materials() {
    let data = std::fs::read("../../CustomTracks/Grip_5Q/world_grip.bin").unwrap();
    let mut counts = [0usize; 4];
    let mut roads = Vec::new();
    for row in data[20..].chunks_exact(37) {
        let kind = row[36] as usize;
        if kind >= counts.len() {
            continue;
        }
        let face =
            std::array::from_fn(|i| f32::from_le_bytes(row[i * 4..i * 4 + 4].try_into().unwrap()));
        let mut tris = Vec::new();
        roads.push(face);
        tessellate(face, &mut tris);
        counts[kind] += tris.len();
    }
    println!("GRIP_5Q water triangles {counts:?}");
    assert!(counts.iter().all(|n| *n > 0));
    assert!(counts.iter().sum::<usize>() < 300_000);
    let fine = fine_ribbon(&roads).unwrap();
    println!("GRIP_5Q detailed {}", fine.len());
    assert!(fine.len() >= 2 * 119300);
    assert!(fine
        .iter()
        .flatten()
        .any(|&[x, y, _, a]| a > 0.1 && a < puddle_at(x, y) * 0.7));
    for tri in &fine {
        for i in 0..3 {
            let (a, b) = (tri[i], tri[(i + 1) % 3]);
            assert!((a[0] - b[0]).hypot(a[1] - b[1]) < 0.11);
        }
    }
}

#[test]
fn surface_puddle_mesh_matches_spray() {
    let mut tris = vec![];
    tessellate([0., 0., 0., 8., 0., 0., 0., 8., 0.], &mut tris);
    tessellate([8., 8., 0., 8., 0., 0., 0., 8., 0.], &mut tris);
    assert!(!tris.is_empty());
    for &[x, y, z, water] in tris.iter().flatten() {
        assert_eq!(puddle_at(x, y), water);
        assert!((z - 0.006).abs() < 0.0001);
    }
    let m = [
        1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 1., -2., -3., -4.1, -4.,
    ];
    assert_eq!(eye(&m), Some([2., 3., 4.]));
    let near = reflect(&m, [2., 3., 4.], [2., 3., 5., 1.], 1280., 720., None, &[]).unwrap();
    let cars = [[8., 3., 5.], [2., 3., 5.1]];
    let wet = |x| {
        reflect(&m, [2., 3., 4.], [x, 3., 5., 1.], 1280., 720., None, &cars)
            .unwrap()
            .color
            >> 24
    };
    assert_eq!(wet(2.), 0);
    assert_eq!(wet(8.), 0);
    assert!(wet(2.6) > 0 && wet(2.6) < wet(3.));
    assert!(near.color >> 24 >= 119);
}

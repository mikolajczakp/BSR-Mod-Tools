//! A periodic volume in world space. Only wrap flakes outside the visible core.
use super::*;
use std::sync::atomic::AtomicU32;

static LAST_REPORT: AtomicU32 = AtomicU32::new(0);

fn flakes(
    level: u8,
    center: [f32; 3],
    now: u32,
    matrix: &[f32; 16],
    w: f32,
    h: f32,
) -> Vec<D3dTlVertex> {
    let count = match level {
        1 => 920,
        2 => 2880,
        3 => 5400,
        _ => return Vec::new(),
    };
    let t = (now % 1_000_000) as f32 * 0.001;
    let mut seed = 0x5a207_u32;
    let mut random = || {
        seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
        (seed >> 8) as f32 / 16777216.
    };
    let mut out = Vec::with_capacity(count * 3);
    for _ in 0..count {
        let speed = 0.48 + random() * 0.72;
        let drift = (0.12 + 0.12 * level as f32) * speed;
        let dx = (random() * 18. + drift * t - center[0]).rem_euclid(18.) - 9.;
        let dy = (random() * 18. + 0.08 * t - center[1]).rem_euclid(18.) - 9.;
        let dz = (random() * 5. - speed * t - center[2]).rem_euclid(5.) - 0.6;
        let size = 0.6 + random() * 0.8;
        let fade = ((9. - dx.abs().max(dy.abs())) * 0.7).clamp(0., 1.)
            * ((dz + 0.6)*2.).clamp(0., 1.)
            * (4.4 - dz).clamp(0., 1.);
        let p = [center[0] + dx, center[1] + dy, center[2] + dz];
        let Some([x, y, z, rhw]) = project(matrix, p, w, h) else {
            continue;
        };
        let radius = (size * h * (0.00155 + 0.007 * rhw)).clamp(1.65, 5.6);
        let alpha = (fade * 235. * (rhw * 9.).min(1.)) as u32;
        if alpha < 6 {
            continue;
        }
        let vertex = |u: f32, v: f32, a: u32| D3dTlVertex {
            x: x + radius * u,
            y: y + radius * v,
            z,
            rhw,
            color: (a << 24) | 0xEFF7FF,
        };
        for ((u, v), (s, b)) in [
            ((0., -1.), (1., 0.)),
            ((1., 0.), (0., 1.)),
            ((0., 1.), (-1., 0.)),
            ((-1., 0.), (0., -1.)),
        ] {
            out.extend([vertex(0., 0., alpha), vertex(u, v, 0), vertex(s, b, 0)]);
        }
    }
    out
}

pub(super) unsafe fn draw(
    renderer: usize,
    level: u8,
    center: [f32; 3],
    now: u32,
    m: &[f32; 16],
    w: f32,
    h: f32,
) {
    let verts = flakes(level, center, now, m, w, h);
    let hr = sectors::draw_layer(renderer, &verts, true);
    if now.wrapping_sub(LAST_REPORT.load(Ordering::Relaxed)) > 10000 {
        LAST_REPORT.store(now, Ordering::Relaxed);
        log_debug(&format!(
            "[Climate5S] snow={level} flakes={} hr={hr:?}",
            verts.len() / 12
        ));
    }
}

#[test]
fn snowfall_density() {
    let mut matrix = [0.; 16];
    matrix[0] = 0.08;
    matrix[5] = 0.08;
    matrix[14] = 0.5;
    matrix[15] = 1.;
    let n = |level| flakes(level, [0.; 3], 1500, &matrix, 1920., 1080.).len();
    assert!(n(0) == 0 && n(1) > 0 && n(1) < n(2) && n(2) < n(3));
}

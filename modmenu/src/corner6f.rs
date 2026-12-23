use super::{tier_cap, Inputs, Pos};
type Node = [f32; 4];
#[derive(Clone, Copy, Debug, Default)]
pub(super) struct Assist {
    pub cut: f32,
    brake: f32,
    node: usize,
    cap: f32,
    slip: f32,
}
impl Assist {
    pub unsafe fn apply(self, p: *mut f64) -> Option<Inputs> {
        let old = [*p, *p.add(1), *p.add(2)];
        // Native steer can exceed 1.0; only validate pedals, never clamp steer.
        if self.cut <= 0.
            || !old[0].is_finite()
            || !old[1..].iter().all(|v| (0.0..=1.01).contains(v))
        {
            return None;
        }
        let gas = old[1] * (1. - self.cut as f64);
        let brake = old[2].max(self.brake as f64);
        if gas == old[1] && brake == old[2] {
            return None;
        }
        *p.add(1) = gas;
        *p.add(2) = brake;
        Some(Inputs(p, old))
    }
}
fn delta(a: Node, b: Node) -> (f32, f32, f32) {
    let (x, y) = (b[0] - a[0], b[1] - a[1]);
    (x, y, x.hypot(y).max(0.001))
}
// Dry speed budget, throttle return and available exit bonus. Preserve the native motor preset.
pub(super) fn profile(tier: i32) -> (f32, f32, f32) {
    [
        (0.84, 0.70, 0.),
        (0.91, 0.80, 0.25),
        (0.94, 0.86, 0.45),
        (0.97, 0.93, 0.70),
        (1., 1., 1.),
    ][tier.clamp(0, 4) as usize]
}
pub(super) fn plan(
    path: &[Node],
    q: Pos,
    p: Pos,
    dt: f32,
    axis: [f32; 2],
    mu: f32,
    tier: i32,
    prev: Assist,
    tempo: bool,
    skill: bool,
) -> Assist {
    let n = path.len();
    let (vx, vy) = (p[0] - q[0], p[1] - q[1]);
    let len = vx.hypot(vy);
    let v = len / dt;
    if n < 8 || !(2.5..30.).contains(&v) || dt > 0.15 {
        return Assist::default();
    }
    let mut best = 16.;
    let mut node = 0;
    let mut along = 0.;
    for (i, &a) in path.iter().enumerate() {
        let b = path[(i + 1) % n];
        let (x, y, l) = delta(a, b);
        let u = (((p[0] - a[0]) * x + (p[1] - a[1]) * y) / (l * l)).clamp(0., 1.);
        let dz = p[2] - a[2] - u * (b[2] - a[2]);
        let d = (p[0] - a[0] - u * x).powi(2) + (p[1] - a[1] - u * y).powi(2) + 16. * dz * dz;
        if dz.abs() < 0.65 && d < best {
            best = d;
            node = i;
            along = u * l;
        }
    }
    if best >= 16. {
        return Assist::default();
    }
    let (x, y, l) = delta(path[node], path[(node + 1) % n]);
    let alignment = (vx * x + vy * y) / (l * len);
    if alignment < 0.25 {
        return Assist::default();
    }
    let [ax, ay] = axis;
    let wheel = ax.hypot(ay);
    let slip = if (0.42..0.60).contains(&wheel) {
        if vx * ax + vy * ay <= 0. {
            return Assist::default();
        }
        ((vx * ay - vy * ax) / (wheel * len)).abs().min(1.)
    } else {
        0.
    };
    let grip = mu.clamp(0.25, 1.1);
    let (budget, return_rate, bonus) = if skill { profile(tier) } else { (1., 1., 1.) };
    let mut distance = -along;
    let mut cap = 20f32;
    let mut faster = 20f32;
    // Relax only on a stable line. Unknown wheel data and poor grip retain Smart.
    let margin = if tempo && (0.42..0.60).contains(&wheel) {
        ((0.16 - slip) / 0.10).clamp(0., 1.)
            * ((alignment - 0.95) / 0.04).clamp(0., 1.)
            * ((grip - 0.8) / 0.2).clamp(0., 1.)
            * ((3.6 - best) / 2.).clamp(0., 1.)
    } else {
        0.
    };
    let margin = margin * bonus;
    // Practice laps 3/4: 7.4-8.9 m/s at R10 in the compound bend, 4.4-5.2 in the hairpin.
    for j in 0..n {
        let i = (node + j) % n;
        let a = path[(i + n - 1) % n];
        let b = path[i];
        let c = path[(i + 1) % n];
        let (dx, dy, h) = delta(a, b);
        let (ex, ey, k) = delta(b, c);
        let curve = 2. * (dx * ey - dy * ex).abs() / (h * k * delta(a, c).2);
        if curve > 0.045 {
            let lateral = 6.45 + 1.55 * ((0.1 - curve) / 0.05).clamp(0., 1.);
            let corner = (lateral * grip / curve).sqrt().max(2.6);
            let room = (distance - 1.6 - v * 0.19).max(0.);
            let energy = (2. * 4.2 * grip * room - 19.62 * (p[2] - b[2]).max(0.)).max(0.);
            cap = cap.min((corner * corner + energy).sqrt());
            if margin > 0. {
                // Keep the entire braking envelope for tight turns, including their approach.
                let gentle = ((0.125 - curve) / 0.025).clamp(0., 1.);
                let raised = corner * (1. + 0.065 * gentle * margin);
                faster = faster.min((raised * raised + energy).sqrt());
            }
        }
        distance += k;
        if distance > 34. {
            break;
        }
    }
    let risk = ((slip - 0.09) * 2.6 + (0.98 - alignment).max(0.) * 2.).clamp(0., 1.);
    let release = if margin > 0. && cap < 19.9 {
        let gain = (faster - cap).clamp(0., 0.55);
        cap = (cap + gain).min(19.89).max(cap);
        margin.min(gain / 0.28)
    } else if cap >= 19.9 {
        margin
    } else {
        0.
    };
    if cap < 19.9 {
        let scaled = if skill {
            (cap * budget).max(2.5).min(cap)
        } else {
            tier_cap(cap, tier)
        };
        cap = scaled * (1. - 0.16 * risk);
    }
    let excess = v - cap;
    // Give throttle back sooner below target, still zero by the braking threshold.
    let width = 0.8 - 0.30 * release;
    let target = ((excess + 0.55 - 0.30 * release) / width)
        .clamp(0., 1.)
        .max(risk);
    let cut = target.max(prev.cut - (2.8 + 3.2 * release) * return_rate * dt);
    let brake = ((excess - 0.25) * 0.46).clamp(0., 0.78) * (1. - 0.82 * risk);
    Assist {
        cut,
        brake,
        node,
        cap,
        slip,
    }
}
#[test]
fn pedals() {
    let mut a = [-1.8, 1., 0.6, 0., 1., 0.];
    let old = a;
    unsafe {
        let saved = Assist {
            cut: 1.,
            brake: 0.4,
            ..Default::default()
        }
        .apply(a.as_mut_ptr())
        .unwrap();
        assert_eq!(a, [-1.8, 0., 0.6, 0., 1., 0.]);
        saved.restore();
        assert_eq!(a, old);
    }
}
#[test]
fn geometry() {
    let road: Vec<_> = (0..64)
        .map(|i| {
            let a = i as f32 * std::f32::consts::TAU / 64.;
            [10. * a.cos(), 10. * a.sin(), 0., 20.]
        })
        .collect();
    let run = |grip, axis| {
        plan(
            &road,
            [10., -0.5, 0.],
            [10., 0., 0.],
            0.05,
            axis,
            grip,
            4,
            Assist::default(),
            false,
            false,
        )
    };
    let dry = run(1., [0., 0.5]);
    assert!(dry.cap > 7.9 && dry.cap < 8.2 && dry.brake > 0. && dry.cut == 1.);
    assert!(run(0.6, [0., 0.5]).cap < dry.cap);
    let drift = run(1., [0.3, 0.4]);
    assert!(drift.slip > 0.5 && drift.brake < dry.brake);
    assert_eq!(run(1., [0., -0.5]).cut, 0.);
}
#[test]
#[ignore = "uses local Hybrid 6F.2 recording"]
fn replay_smart() {
    let dir = std::path::Path::new("../../BSR_Diagnostics/5X2/Game");
    let path = super::parse(&std::fs::read(dir.join("Jobs/zz0003-100-0.brake")).unwrap()).unwrap();
    let data = std::fs::read(dir.join("Telemetry6A/1797810871431-30100-0.bsr6f")).unwrap();
    let mut last = None;
    let mut cmd = Assist::default();
    let mut hits = [0; 3];
    let mut protected = 0;
    let mut reverse = -10.;
    for row in data[data.iter().position(|v| *v == 10).unwrap() + 1..].chunks_exact(140) {
        let f = |i: usize| f32::from_le_bytes(row[i * 4..i * 4 + 4].try_into().unwrap());
        let (t, p) = (f(0), [f(28), f(29), f(30)]);
        if f(13) == -1. {
            reverse = t;
            protected += 1;
        }
        if !super::forward_drive(f(4).to_bits(), f(13) as f64, f(6).to_bits())
            || t - reverse <= 0.65
        {
            last = None;
            cmd = Assist::default();
            continue;
        }
        let (prev, q) = *last.get_or_insert((t, p));
        if t - prev < 0.05 {
            continue;
        }
        last = Some((t, p));
        cmd = plan(
            &path,
            q,
            p,
            t - prev,
            [f(31), f(32)],
            1.,
            4,
            cmd,
            false,
            false,
        );
        let mut a = [f(9) as f64, f(10) as f64, f(11) as f64];
        let old = a;
        unsafe {
            if let Some(saved) = cmd.apply(a.as_mut_ptr()) {
                assert_eq!(a[0], old[0]);
                assert!(a[1] <= old[1] && a[2] >= old[2]);
                for (i, start) in [43.1, 92.5, 140.4].iter().enumerate() {
                    if t < *start
                        && t > *start - 3.
                        && a[2] > old[2]
                        && (121..=140).contains(&cmd.node)
                    {
                        hits[i] += 1;
                    }
                }
                saved.restore();
                assert_eq!(old, a);
            }
        }
    }
    println!("pre-bend brake samples {hits:?} reverse {protected}");
    assert!(hits.iter().all(|n| *n > 0));
    assert_eq!(protected, 200);
}

#[test]
fn tempo_safety() {
    for (radius, grip, axis, faster) in [
        (4., 1., [0., 0.5], false),
        (10., 0.7, [0., 0.5], false),
        (10., 1., [0.2, 0.46], false),
        (10., 1., [0., 0.], false),
        (10., 1., [0., 0.5], true),
    ] {
        let road: Vec<_> = (0..64)
            .map(|i| {
                let a = i as f32 * std::f32::consts::TAU / 64.;
                [radius * a.cos(), radius * a.sin(), 0., 20.]
            })
            .collect();
        let run = |tempo| {
            plan(
                &road,
                [radius, -0.4, 0.],
                [radius, 0., 0.],
                0.05,
                axis,
                grip,
                4,
                Assist::default(),
                tempo,
                false,
            )
        };
        let (old, new) = (run(false), run(true));
        if faster {
            assert!(new.cap > old.cap && new.cut < old.cut)
        } else {
            assert_eq!((old.cut, old.brake, old.cap), (new.cut, new.brake, new.cap));
        }
    }
}
#[test]
#[ignore = "uses local Smart 6F.3 recording"]
fn replay_tempo() {
    let dir = std::path::Path::new("../../BSR_Diagnostics/5X2/Game");
    let path = super::parse(&std::fs::read(dir.join("Jobs/zz0003-100-0.brake")).unwrap()).unwrap();
    let data = std::fs::read(dir.join("Telemetry6A/1797811521109-27760-0.bsr6f")).unwrap();
    let mut last = None;
    let mut cmds = [Assist::default(); 2];
    let mut gas = [0.; 2];
    let (mut count, mut protected, mut extra) = (0, 0, 0);
    for row in data[data.iter().position(|v| *v == 10).unwrap() + 1..].chunks_exact(140) {
        let f = |i: usize| f32::from_le_bytes(row[i * 4..i * 4 + 4].try_into().unwrap());
        let (t, p) = (f(0), [f(28), f(29), f(30)]);
        if !super::forward_drive(f(4).to_bits(), f(13) as f64, f(6).to_bits()) {
            last = None;
            cmds = [Assist::default(); 2];
            continue;
        }
        let (prev, q) = *last.get_or_insert((t, p));
        if t - prev < 0.05 {
            continue;
        }
        last = Some((t, p));
        count += 1;
        for i in 0..2 {
            cmds[i] = plan(
                &path,
                q,
                p,
                t - prev,
                [f(31), f(32)],
                1.,
                4,
                cmds[i],
                i == 1,
                false,
            );
            let mut a = [f(9) as f64, f(10) as f64, f(11) as f64];
            let old = a;
            unsafe {
                if let Some(saved) = cmds[i].apply(a.as_mut_ptr()) {
                    assert_eq!(a[0], old[0]);
                    assert!(a[1] <= old[1] && a[2] >= old[2]);
                    gas[i] += a[1];
                    saved.restore();
                    assert_eq!(a, old);
                } else {
                    gas[i] += a[1];
                }
            }
        }
        let [old, new] = cmds;
        if old.cap > 0. && old.cap < 6. {
            assert_eq!((new.cap, new.brake), (old.cap, old.brake));
            protected += 1;
        }
        if new.cut < old.cut {
            extra += 1
        }
        assert!(new.cap <= old.cap + 0.551);
    }
    println!(
        "samples={count} extra={extra} tight={protected} gas={:?}",
        gas.map(|x| x / count as f64)
    );
    assert!(gas[1] > gas[0] && protected > 100);
}

#[test]
fn calibrated_tiers() {
    for radius in [4., 10., 15.] {
        let path: Vec<_> = (0..64)
            .map(|i| {
                let a = i as f32 * std::f32::consts::TAU / 64.;
                [radius * a.cos(), radius * a.sin(), 0., 20.]
            })
            .collect();
        let run = |tier, skill| {
            plan(
                &path,
                [radius, -0.4, 0.],
                [radius, 0., 0.],
                0.05,
                [0., 0.5],
                1.,
                tier,
                Assist::default(),
                true,
                skill,
            )
        };
        for i in 0..4 {
            assert!(run(i, true).cap < run(i + 1, true).cap);
        }
        let (a, b) = (run(4, false), run(4, true));
        assert_eq!((a.cut, a.brake, a.cap), (b.cut, b.brake, b.cap));
    }
}

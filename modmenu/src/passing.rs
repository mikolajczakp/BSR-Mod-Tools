use super::*;

// Local road coordinates. The target is a roster ID, never a pointer to read.
pub(super) fn route(
    me: Car,
    field: &[Car],
    prev: Plan,
    t: f32,
    reserved: &[(Pos, f32)],
    skill: f32,
    fwd: [f32; 2],
    offset: f32,
    cap: f32,
    bend: bool,
    gentle: bool,
) -> Option<Plan> {
    let right = [fwd[1], -fwd[0]];
    let speed = dot(me.v, fwd);
    let vy = dot(me.v, right);
    if speed < -0.05
        || vy.abs() > 1.75
        || offset.abs() > 1.30
        || cap < speed + 0.65
        || (bend && !gentle && speed > 1.6)
    {
        return None;
    }
    let slow = speed < 3.6;
    let look = (4.5 + speed * 0.52 + skill).min(10.);
    let relative = |c: &Car| {
        let dp = delta(c.p, me.p);
        (
            dot(dp, fwd),
            dot(dp, right),
            speed - dot(c.v, fwd),
            dot(c.v, right),
        )
    };
    let nearby = |c: &&Car| c.id != me.id && (c.p[2] - me.p[2]).abs() < 0.45;
    let mut leader = None;
    let mut beside = None;
    let mut held = None;
    for c in field.iter().filter(nearby) {
        let (x, y, dv, _) = relative(c);
        if x < -1.6 || x > look || y.abs() > 2.5 {
            continue;
        }
        if c.id == prev.action.target && prev.side != 0. && x > -1.45 {
            held = Some(c);
        }
        if x > 0.15
            && y.abs() < 0.62
            && (dv > 0.42 - 0.25 * skill || (slow && dv >= -0.15))
            && leader.is_none_or(|a| x < relative(a).0)
        {
            leader = Some(c);
        }
        if x.abs() < 1.45
            && (0.62..1.55).contains(&y.abs())
            && beside.is_none_or(|a| y.abs() < relative(a).1.abs())
        {
            beside = Some(c);
        }
    }
    let target = held.or(leader).or(beside)?;
    let (gap, side, dv, lat) = relative(target);
    let parallel = side.abs() >= 0.62;
    let same = held.is_some();
    let retry = same && speed < 0.6 && t >= prev.until;
    let pref = if retry {
        -prev.side
    } else if same {
        prev.side
    } else if side + offset > 0. {
        -1.
    } else {
        1.
    };
    let mut best = None;
    let mut score = f32::INFINITY;
    // Try multiple lateral positions, including a third car's current corridor.
    for sign in [pref, -pref] {
        if same && !retry && sign != prev.side {
            continue;
        }
        for lane in [offset, 0., sign * 0.52, sign * 0.90, sign * 1.10] {
            let shift = lane - offset;
            if lane.abs() > 1.12
                || (!parallel && (shift * sign <= 0. || (shift - side) * sign < 0.72))
                || (parallel && (side - shift) * side.signum() < 0.68)
            {
                continue;
            }
            if shift.abs() > 0.20
                && reserved.iter().any(|&(p, s)| {
                    s == sign && (p[2] - me.p[2]).abs() < 0.45 && crate::pace::dist(p, me.p) < 2.
                })
            {
                continue;
            }
            let blocked = field.iter().filter(nearby).any(|c| {
                let (x, y, closing, w) = relative(c);
                if x < -3. || x > look {
                    return false;
                }
                let end = x - closing * 0.55;
                if x < -1.35 && end < -1.35 {
                    return false;
                }
                let future = y + w.clamp(-1.5, 1.5) * 0.35;
                let swept = (x.abs() < 1.15 || (x > 0. && end < 0.7))
                    && y.abs() > 0.20
                    && y * (y - shift) <= 0.;
                swept
                    || (y - shift).abs() < 0.66
                    || (future - shift).abs() < 0.62
                    || (c.id != target.id && x > 0. && x.min(end) < 1.1 && y.abs() < 0.56)
            });
            if blocked {
                continue;
            }
            let cost = shift.abs()
                + lane.abs() * 0.16
                + if sign == pref { 0. } else { 0.22 }
                + if same && !retry {
                    (lane - prev.action.lane).abs() * 0.8
                } else {
                    0.
                };
            if cost < score {
                score = cost;
                best = Some((sign, lane));
            }
        }
    }
    let danger = field.iter().filter(nearby).any(|c| {
        let (x, y, closing, _) = relative(c);
        x > 0. && y.abs() < 0.60 && x < 0.91 + closing.max(0.) * 0.48
    });
    let closing_fast = field.iter().filter(nearby).any(|c| {
        let (x, y, closing, _) = relative(c);
        x > 0. && y.abs() < 0.60 && closing > 0.25 && x < 0.91 + closing * 0.48
    });
    let stop = || Plan {
        action: Action {
            brake: if danger && (speed > 1.2 || closing_fast) {
                0.5
            } else {
                0.
            },
            ..Default::default()
        },
        ..Default::default()
    };
    let Some((sign, lane)) = best else {
        return Some(stop());
    };
    // Avoid freezing behind a stopped car at low speed when a clear escape lane exists.
    if !parallel && speed > 1.8 && (gap < 0.76 || (dv > 0.65 && gap < 0.90 + dv * 0.42)) {
        return Some(stop());
    }
    let since = if prev.action.target == target.id {
        prev.waiting.unwrap_or(t)
    } else {
        t
    };
    let mut p = Plan {
        side: sign,
        until: if same && !retry && speed < 0.6 {
            prev.until
        } else {
            t + 1.25 - 0.4 * skill
        },
        waiting: Some(since),
        ..Default::default()
    };
    let a = &mut p.action;
    a.target = target.id;
    a.lane = lane;
    a.offset = offset;
    a.gap = gap;
    a.parallel = parallel;
    a.bend = bend;
    if speed < 0.6 && t - since < 0.38 - 0.22 * skill {
        return Some(p);
    }
    let limit = if slow {
        0.40 + 0.12 * skill
    } else {
        0.16 + 0.05 * skill
    };
    let gain = if slow { 0.54 } else { 0.24 };
    let gain = gain * (5. / speed.max(5.)).max(0.65);
    a.steer = ((lane - offset) * gain - vy * 0.10).clamp(-limit, limit) as f64;
    a.drive = if parallel {
        0.78 + 0.22 * skill
    } else if gap < 1.45 && speed > 1.8 {
        0.38 + 0.12 * skill
    } else if gap < 1.45 {
        0.52 + 0.14 * skill
    } else {
        0.64 + 0.26 * skill
    } as f64;
    // Keep momentum through gentle bends and side-by-side battles.
    if bend && !parallel && !gentle {
        a.drive = a.drive.min(0.78);
    }
    a.release = slow && !bend && (parallel || gap > 1.35 || speed < 1.8) && lat.abs() < 1.;
    Some(p)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn car(id: usize, x: f32, y: f32, v: f32) -> Car {
        Car {
            id,
            p: [x, -y, 0.],
            v: [v, 0.],
        }
    }
    fn run(me: Car, f: &[Car], prev: Plan, t: f32, k: f32) -> Plan {
        route(me, f, prev, t, &[], k, [1., 0.], -me.p[1], 20., false, true).unwrap_or_default()
    }
    #[test]
    fn follow_to_clearance() {
        for k in [0., 0.25, 0.5, 0.75, 1.] {
            let mut p = Plan::default();
            for (i, (x, y)) in [
                (6., 0.),
                (4., 0.25),
                (2., 0.62),
                (1., 0.85),
                (0., 0.9),
                (-1.3, 0.9),
            ]
            .into_iter()
            .enumerate()
            {
                p = run(
                    car(1, 0., y, 5.),
                    &[car(2, x, 0., 3.)],
                    p,
                    4. + i as f32 * 0.4,
                    k,
                );
                assert_eq!(p.action.target, 2);
                assert!(p.action.drive > 0. && p.side > 0.);
            }
            assert_eq!(
                run(car(1, 0., 0.9, 5.), &[car(2, -1.7, 0., 3.)], p, 6.6, k)
                    .action
                    .target,
                0
            );
        }
    }
    #[test]
    fn restart_in_pack() {
        let me = car(1, 0., 0., 0.);
        let front = car(2, 1., 0., 0.);
        let left = car(3, 0., -0.8, 0.);
        let right = car(4, 0., 0.8, 0.);
        let p = run(me, &[front], Plan::default(), 4., 1.);
        let go = run(me, &[front], p, 4.4, 1.);
        assert!(go.action.drive > 0.3 && go.action.release && go.action.steer > 0.);
        assert!(run(me, &[front], go, 5.5, 1.).action.steer < 0.);
        assert_eq!(run(me, &[front, left, right], go, 4.6, 1.).action.drive, 0.);
        let side = run(me, &[left, right], Plan::default(), 4., 1.);
        let free = run(me, &[left, right], side, 4.5, 1.);
        assert!(free.action.parallel && free.action.drive > 0.9);
        assert_eq!(free.action.steer, 0.);
        // At speed closing on a stopped car -> brake.
        assert!(run(car(1, 0., 0., 4.), &[car(2, 0.65, 0., 0.)], go, 4.6, 1.).action.brake > 0.);
    }

    // Kinematic sanity check only, no claim of matching the native tyre model.
    #[test]
    fn moving_pass() {
        for tier in 0..5 {
            for sign in [-1., 1.] {
                let mut p = Plan::default();
                let mut x = 0f32;
                let mut y = 0f32;
                let mut vy = 0f32;
                for j in 0..60 {
                    let t = j as f32 * 0.08;
                    let mut me = car(1, x, y, 4.);
                    me.v[1] = -vy;
                    let front = car(2, 4.5 + 2. * t, -sign * 0.12, 2.);
                    let gap = front.p[0] - x;
                    p = run(me, &[front], p, 4. + t, tier as f32 / 4.);
                    if gap > -1.45 {
                        assert_eq!(p.action.target, 2, "gap={gap} y={y} vy={vy} tier={tier}");
                        assert_eq!(p.side, sign);
                    }
                    if gap.abs() < 0.85 {
                        assert!((y + sign * 0.12).abs() > 0.62);
                    }
                    vy = 0.65 * vy + 0.35 * 4. * p.action.steer as f32;
                    y += vy * 0.08;
                    x += 4. * 0.08;
                    assert!(y.abs() < 1.25);
                }
                assert_eq!(p.action.target, 0);
            }
        }
    }
    #[test]
    fn stopped_behind_player_escapes() {
        let me = car(1, 0., 0., 0.);
        let player = car(2, 0.65, 0., 0.);
        let wait = run(me, &[player], Plan::default(), 4.0, 1.0);
        let p = run(me, &[player], wait, 4.4, 1.0);
        assert_eq!(p.action.brake, 0.);
        assert!(p.action.drive > 0.4);
        assert!(p.action.steer.abs() > 0.1);
        assert!(p.action.release);
    }
}

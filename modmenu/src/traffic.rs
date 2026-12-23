// Traffic assistance for MID only. Samples are owned positions, never dereferenced IDs.
use super::{log_debug, OnceLock};
use std::collections::HashMap;
#[path = "passing.rs"]
mod passing;
#[path="prediction.rs"]
mod prediction;
pub use prediction::apply_prediction;
type Pos = [f32; 3];
#[derive(Clone, Copy, Default)]
pub struct Action {
    pub steer: f64,
    pub deck_start: bool,
    pub predict: bool,
    pub brake: f64,
    pub parallel: bool,
    pub push: bool,
    pub bend: bool,
    pub drive: f64,
    pub release: bool,
    pub target: usize,
    pub lane: f32,
    pub offset: f32,
    pub gap: f32,
}
#[derive(Clone, Copy, Default)]
struct Plan {
    side: f32,
    until: f32,
    waiting: Option<f32>,
    action: Action,
}
#[derive(Default)]
pub struct Traffic {
    last: f32,
    plans: HashMap<usize, Plan>,
    logs: u32,
    predictions:u32,
}
pub fn mode() -> u8 {
    static MODE: OnceLock<u8> = OnceLock::new();
    *MODE.get_or_init(|| match std::fs::read("Jobs/traffic.enabled").as_deref() {
        Ok(b"5") => 5,
        Ok(b"4") => 4,
        Ok(b"3") => 3,
        Ok(b"2") => 2,
        Ok(b"1") => 1,
        _ => 0,
    })
}
pub fn enabled() -> bool {
    mode() != 0
}
#[derive(Clone, Copy)]
struct Car {
    id: usize,
    p: Pos,
    v: [f32; 2],
}
fn dot(a: [f32; 2], b: [f32; 2]) -> f32 {
    a[0] * b[0] + a[1] * b[1]
}
fn delta(a: Pos, b: Pos) -> [f32; 2] {
    [a[0] - b[0], a[1] - b[1]]
}
fn unit(v: [f32; 2]) -> Option<[f32; 2]> {
    let d = v[0].hypot(v[1]);
    (d > 0.05).then(|| [v[0] / d, v[1] / d])
}
fn profile(tier: i32) -> (f32, f32, f32) {
    // Minimum closing speed, lookahead and maximum steering correction.
    [
        (0.8, 4.2, 0.065),
        (0.45, 5.5, 0.09),
        (0.4, 5.6, 0.095),
        (0.35, 5.7, 0.10),
        (0.3, 5.8, 0.105),
    ][tier.clamp(0, 4) as usize]
}
fn plan(
    me: Car,
    field: &[Car],
    road: &[[f32; 4]],
    prev: Plan,
    t: f32,
    reserved: &[(Pos, f32)],
) -> Plan {
    decide(
        me,
        field,
        road,
        prev,
        t,
        reserved,
        super::IN_GAME_AI_TIER.load(std::sync::atomic::Ordering::Relaxed),
        mode() >= 2,
        mode() >= 3,
        mode() == 4,
        mode() == 5,
    )
}
// Only a straight, elevated crossing. A ramp or the road below must remain native.
fn deck_start(road: &[[f32;4]], i: usize, p: Pos, fwd: [f32;2]) -> bool {
    let [x,y,z,_]=road[i];
    if (p[2]-z).abs()>0.32 { return false; }
    for k in [i+road.len()-1,i,i+1] {
        let a=road[k%road.len()];
        let b=road[(k+1)%road.len()];
        if (b[2]-a[2]).abs()>0.09 || (b[0]-a[0])*fwd[0]+(b[1]-a[1])*fwd[1]
            < 0.995*(b[0]-a[0]).hypot(b[1]-a[1]) {return false;}
    }
    road.iter().any(|q|z-q[2]>0.65 && (q[0]-x).powi(2)+(q[1]-y).powi(2)<16.)
}

fn decide(
    me: Car,
    field: &[Car],
    road: &[[f32; 4]],
    prev: Plan,
    t: f32,
    reserved: &[(Pos, f32)],
    tier: i32,
    advanced: bool,
    race: bool,
    avoid: bool,
    passing: bool,
) -> Plan {
    let (mut closing_min, mut reach, mut steer_max) = profile(tier);
    if advanced {
        closing_min *= 0.72;
        reach += 1.35;
        steer_max *= 1.08;
    }
    let skill = tier.clamp(0, 4) as f32 / 4.;
    if race {
        closing_min *= 1.05 - 0.32 * skill;
        reach += 0.32 * skill;
    }
    let mut best = 6.;
    let mut at = None;
    for (i, &[x, y, z, _]) in road.iter().enumerate() {
        if (me.p[2]-z).abs()>0.45 {continue;}
        let d = (me.p[0] - x).powi(2) + (me.p[1] - y).powi(2) + 16. * (me.p[2] - z).powi(2);
        if d < best {
            best = d;
            at = Some(i)
        }
    }
    let Some(i) = at else { return Plan::default() };
    let pt = |k: usize| {
        let [x, y, z, _] = road[k % road.len()];
        [x, y, z]
    };
    let Some(fwd) = unit(delta(pt(i + 1), pt(i + road.len() - 1))) else {
        return Plan::default();
    };
    let right = [fwd[1], -fwd[0]];
    let offset = dot(delta(me.p, pt(i)), right);
    let speed = dot(me.v, fwd);
    let launch = race && t < 2.;
    let active = avoid && !launch;
    if speed
        < (if launch || active || passing {
            -0.1
        } else {
            1.5
        })
        || offset.abs() > (if launch { 1.75 } else { 1.35 })
    {
        return Plan::default();
    }
    let grade = (pt(i + 1)[2] - pt(i + road.len() - 1)[2])
        / super::pace::dist(pt(i + 1), pt(i + road.len() - 1)).max(0.1);
    let mut bend = false;
    let mut gentle = true;
    let mut straight = speed > 3. && offset.abs() < 1.05;
    // Require a clear approach in metres, independent of spline spacing.
    let mut length = 0.;
    let needed = (speed * 0.82).clamp(5., 11.);
    for k in i..i + if advanced { 12.min(road.len()) } else { 6 } {
        let heading = unit(delta(pt(k + 1), pt(k))).unwrap_or_default();
        let safe = road[k % road.len()][3];
        if race {
            let alignment = dot(heading, fwd);
            bend |= alignment < 0.975 || safe < 7.;
            gentle &= alignment > 0.966 - 0.035 * skill && safe > (speed + 1.6).max(7.5);
        }
        straight &= if advanced {
            dot(heading, fwd) > 0.975 && safe > speed + 1.5 && safe > 7.
        } else {
            dot(heading, fwd) > 0.986 && safe > 19.9
        };
        length += super::pace::dist(pt(k + 1), pt(k));
        if advanced && length >= needed {
            break;
        }
    }
    if race && gentle && speed > 3. && offset.abs() < 0.85 {
        straight = true;
    }
    if advanced && length < needed {
        straight = false;
    }
    if passing && !launch {
        if let Some(p) = passing::route(
            me, field, prev, t, reserved, skill, fwd, offset, road[i][3], bend, gentle,
        ) {
            return p;
        }
        if speed < 1.5 {
            return Plan::default();
        }
    }
    let horizon = if advanced { 7.5 } else { 6. };
    let mut gap = horizon;
    let mut passing_room = [true; 2];
    let mut alongside = false;
    let mut tight = false;
    let mut flank = [false; 2];
    let mut separation = 0_f32;
    let mut closing = 0.;
    let mut lateral = 0.;
    let mut clear = [true; 2];
    let lanes = if advanced {
        [-0.88, 0.88]
    } else {
        [-0.78, 0.78]
    };
    for car in field {
        if car.id == me.id || (car.p[2] - me.p[2]).abs() > 0.45 {
            continue;
        }
        let rel = delta(car.p, me.p);
        let ahead = dot(rel, fwd);
        let side = dot(rel, right);
        if !(-3.0..=horizon).contains(&ahead) {
            continue;
        }
        let dv = speed - dot(car.v, fwd);
        // Predict overlap in our own corridor, including cars cutting across it.
        let drift = dot(car.v, right) - dot(me.v, right);
        let lateral_future = side + drift.clamp(-2., 2.) * 0.32;
        let overlaps =
            side.abs() < 0.62 || lateral_future.abs() < 0.60 || side * lateral_future < 0.;
        if active {
            if ahead.abs() < 1.65 && side.abs() < 1.65 && !overlaps {
                alongside = true;
            }
            tight |= ahead.abs() < 0.85 && side.abs() < 0.53;
            for (j, &lane) in lanes.iter().enumerate() {
                if ahead < -1.25 && ahead - dv * 0.65 < -1.25 {
                    continue;
                }
                if ahead > 4.5 {
                    continue;
                }
                let target = lane - offset;
                // Check destination and the swept path past the doors of nearby cars.
                if (side - target).abs() < 0.70
                    || (lateral_future - target).abs() < 0.68
                    || (ahead.abs() < 1.25 && side.abs() > 0.22 && side * (side - target) <= 0.)
                {
                    passing_room[j] = false;
                }
            }
        }
        // Keep the flank protected until the rear quarter is clear.
        let overlap = if race {
            (-1.55..1.25).contains(&ahead)
        } else {
            ahead.abs() < 1.25
        };
        if advanced && overlap && side.abs() > 0.25 && side.abs() < 1.12 {
            flank[usize::from(side > 0.)] = true;
            let approach = (dot(me.v, right) - dot(car.v, right)) * side.signum();
            let predicted = side.abs() - approach.clamp(-1., 1.) * 0.24;
            let space = if race { 1.02 - 0.11 * skill } else { 0.93 };
            separation = separation.max((space - predicted).clamp(0., 0.55));
        }
        for (j, &lane) in lanes.iter().enumerate() {
            let x = offset + side;
            if advanced && ahead < -1.3 && ahead - dv * 0.55 < -1.3 {
                continue;
            }
            if (x - lane).abs() < 0.72
                || (x + dot(car.v, right) * 0.25 - lane).abs() < 0.72
                || (ahead.abs() < 1.2 && (x - offset) * (x - lane) <= 0.)
            {
                clear[j] = false
            }
        }
        if ahead > 0.2
            && ahead < gap
            && (if active {
                overlaps
            } else {
                side.abs() < if advanced { 0.72 } else { 0.62 }
            })
        {
            gap = ahead;
            closing = dv;
            lateral = offset + side;
        }
    }
    let mut next = Plan::default();
    if race {
        next.action.bend = bend;
        let buffer = 1.16 + (1. - skill) * 0.20 + if bend { 0.16 } else { 0. };
        let projected = gap - closing.max(0.) * (0.62 - 0.12 * skill);
        if closing > 0.1 && gap < 5.9 {
            next.action.brake = ((buffer - projected) * 0.65).clamp(0., 0.8) as f64;
        }
        next.action.push = (launch || grade > 0.025)
            && (!bend || (launch && speed < 2.))
            && length >= needed
            && road[i][3] > speed + 1.0
            && (!flank[0] && !flank[1] || separation < 0.18)
            && projected > buffer + 0.12
            && next.action.brake == 0.;
        if launch {
            next.action.deck_start = !tight && gap > 1.4 && speed < 6.
                && dot(me.v,right).abs()<0.65 && deck_start(road,i,me.p,fwd);
            next.action.offset=offset;
            return next;
        }
    }
    if active && tight {
        next.action.push = false;
    }
    if active && offset.abs() < 1.24 && dot(me.v, right).abs() < 1.5 {
        let slow = speed < 3.6;
        let blocked = gap < 3.6 && closing > -0.25;
        let waiting = prev.waiting.unwrap_or(t);
        let delay = 0.46 - 0.30 * skill;
        let stalled = speed < 0.6;
        if slow && blocked {
            next.waiting = Some(waiting);
            next.action.push = false;
            // Do not turn a braking approach into a bump. At rest allow a small
            // steering-led crawl only if there is space in front of the bumper.
            if gap < 0.76 && stalled {
                next.action.brake = next.action.brake.max(0.35);
                return next;
            }
            // Give the steering a chance to work at walking speed only.
            let creep = stalled && closing <= 0.6 && !bend && gap >= 0.86;
            if t - waiting < delay
                || gap < 0.76
                || tight
                || (next.action.brake > 0. && !creep)
                || (bend && speed > 1.8)
                || road[i][3] < speed + 0.45
            {
                return next;
            }
            let retry = stalled && prev.side != 0. && t >= prev.until;
            let first = if retry {
                -prev.side
            } else if prev.side != 0. {
                prev.side
            } else if lateral > 0. {
                -1.
            } else {
                1.
            };
            for side in [first, -first] {
                let j = usize::from(side > 0.);
                if (lanes[j] - offset) * side < 0.20
                    || !passing_room[j]
                    || reserved.iter().any(|&(p, s)| {
                        s == side
                            && (p[2] - me.p[2]).abs() < 0.45
                            && super::pace::dist(p, me.p) < 3.
                    })
                {
                    continue;
                }
                next.side = side;
                next.until = if side == prev.side && !retry {
                    prev.until
                } else {
                    t + 1.35 - 0.45 * skill
                };
                let max = 0.29 + 0.09 * skill;
                next.action.steer =
                    ((lanes[j] - offset) * 0.43 - dot(me.v, right) * 0.08).clamp(-max, max) as f64;
                if creep {
                    next.action.brake = 0.;
                }
                next.action.drive = if gap < 1.4 {
                    0.19
                } else {
                    0.36 + 0.16 * skill as f64
                };
                next.action.release = stalled && !bend;
                return next;
            }
            return next;
        }
        // Once clear, accelerate alongside instead of matching the other car.
        if alongside
            && !tight
            && (gap == horizon || gap > (2.1 + speed.max(0.) * 0.55))
            && next.action.brake == 0.
            && road[i][3] > speed + 1.6
            && (!bend || gentle || stalled)
        {
            next.waiting = Some(waiting);
            if !stalled || t - waiting >= delay {
                next.action.parallel = true;
                next.action.drive = if bend {
                    0.34
                } else {
                    0.68 + 0.30 * skill as f64
                };
                next.action.release = stalled && !bend;
            }
        }
    }
    if !race && gap < 5.9 && closing > 0.1 {
        next.action.brake = ((1.12 + closing * 0.52 - gap) * 0.55).clamp(0., 0.72) as f64;
    }
    if advanced && flank.iter().any(|b| *b) {
        // No lane changes between cars. Only oppose convergence while there is room.
        next.action.parallel = true;
        if flank[0] != flank[1] && road[i][3] > speed + 0.5 && next.action.brake == 0. {
            let away = if flank[0] { 1. } else { -1. };
            let edge = if race && bend { 0.80 } else { 1.03 };
            let room = (edge - offset * away).clamp(0., 0.3) / 0.3;
            let scale = if race && bend { 0.72 } else { 1.35 };
            next.action.steer = (away * room * separation * steer_max * scale) as f64;
        }
        return next;
    }

    if next.action.drive > 0. || !straight || next.action.brake > 0. || gap < 1.15 {
        return next;
    }
    let continuing = t < prev.until && prev.side != 0.;
    if !continuing && !(gap < reach && closing > closing_min) {
        return next;
    }
    let preferred = if continuing {
        prev.side
    } else if lateral > 0. {
        -1.
    } else {
        1.
    };
    for side in [preferred, -preferred] {
        if continuing && side != prev.side {
            break;
        }
        let j = usize::from(side > 0.);
        if !clear[j]
            || reserved.iter().any(|&(p, s)| {
                s == side && (p[2] - me.p[2]).abs() < 0.45 && super::pace::dist(p, me.p) < 3.0
            })
        {
            continue;
        }
        next.side = side;
        next.until = if continuing {
            prev.until
        } else {
            t + if advanced {
                (reach / speed + 0.5).clamp(0.95, 1.65)
            } else {
                0.85
            }
        };
        let target = lanes[j];
        next.action.steer = ((target - offset) * 0.13 - dot(me.v, right) * 0.055)
            .clamp(-steer_max, steer_max) as f64
            * if race && bend { 0.72 } else { 1. };
        break;
    }
    next
}
impl Traffic {
    pub fn update(
        &mut self,
        road: &[[f32; 4]],
        t: f32,
        dt: f32,
        samples: &[(usize, Pos, Pos)],
        human: usize,
        wheels:&[(usize,[f32;8])],
    ) {
        if t < (if mode() >= 3 { 0.04 } else { 2. })
            || t < self.last
            || !(0.04..=0.2).contains(&dt)
            || samples.len() < 2
            || road.len() < 8
        {
            *self = Self::default();
            return;
        }
        let field: Vec<_> = samples
            .iter()
            .filter_map(|&(id, p, prev)| {
                let [x, y] = delta(p, prev);
                (x.hypot(y) < 30. * dt && (p[2] - prev[2]).abs() < 0.5).then_some(Car {
                    id,
                    p,
                    v: [x / dt, y / dt],
                })
            })
            .collect();
        let scene=if mode()==5 && t>=2. && !wheels.is_empty(){
            prediction::Scene::new(road,&field,wheels)
        }else{None};
        let mut reserved = Vec::new();
        let mut next = HashMap::new();
        for &c in &field {
            if c.id == human {
                continue;
            }
            let prev = self.plans.get(&c.id).copied().unwrap_or_default();
            let p=scene.as_ref().and_then(|s|s.route(c.id,prev,t,&reserved,super::IN_GAME_AI_TIER.load(std::sync::atomic::Ordering::Relaxed)))
                .unwrap_or_else(||plan(c, &field, road, prev, t, &reserved));
            if p.action.predict && self.predictions<120 && (!prev.action.predict || prev.side!=p.side || prev.action.target!=p.action.target) {
                log_debug(&format!("[6D] t={t:.2} ai={:x} target={:x} gap={:.2} lane={:.2} side={} brake={:.2}",c.id,p.action.target,p.action.gap,p.action.lane,p.side,p.action.brake));
                self.predictions+=1;
            }
            if p.side != 0. {
                reserved.push((c.p, p.side))
            }
            if self.logs < 64
                && ((p.side != 0. && prev.side == 0.)
                    || (p.action.brake > 0. && prev.action.brake == 0.))
            {
                log_debug(&format!(
                    "[5X3] t={t:.2} ai={:x} side={} brake={:.2} pos={:.2?}",
                    c.id, p.side, p.action.brake, c.p
                ));
                self.logs += 1;
            }
            next.insert(c.id, p);
        }
        self.plans = next;
        self.last = t;
    }
    pub fn get(&self, id: usize, t: f32) -> Action {
        if !(0.0..0.18).contains(&(t - self.last)) {
            return Action::default();
        }
        self.plans.get(&id).map(|p| p.action).unwrap_or_default()
    }
}
#[test]
fn profiles() {
    for n in 0..4 {
        let a = profile(n);
        let b = profile(n + 1);
        assert!(a.0 > b.0 && a.1 < b.1 && a.2 < b.2);
    }
}
#[test]
fn scenarios() {
    let mut road: Vec<_> = (0..24).map(|i| [i as f32, 0., 0., 20.]).collect();
    let me = Car {
        id: 1,
        p: [5., 0., 0.],
        v: [9., 0.],
    };
    let lead = Car {
        id: 2,
        p: [9., 0., 0.],
        v: [7., 0.],
    };
    let left = Car {
        id: 3,
        p: [5., 0.8, 0.],
        ..me
    };
    let right = Car {
        id: 4,
        p: [5., -0.8, 0.],
        ..me
    };
    let run = |cars: &[Car]| plan(me, cars, &road, Plan::default(), 4., &[]).action;
    assert!(run(&[lead]).steer > 0.);
    assert!(run(&[lead, right]).steer < 0.);
    assert_eq!(run(&[lead, right, left]).steer, 0.);
    assert_eq!(
        run(&[Car {
            p: [9., 0., 2.],
            ..lead
        }])
        .steer,
        0.
    );
    assert!(
        run(&[Car {
            p: [6., 0., 0.],
            ..lead
        }])
        .brake
            > 0.
    );
    assert_eq!(run(&[Car { v: me.v, ..lead }]).steer, 0.);
    road[8][3] = 4.;
    assert_eq!(
        plan(me, &[lead], &road, Plan::default(), 4., &[])
            .action
            .steer,
        0.
    );
}
#[test]
fn human_and_expiry() {
    let road: Vec<_> = (0..24).map(|i| [i as f32, 0., 0., 20.]).collect();
    let mut group = Traffic::default();
    let samples = [
        (1, [5., 0., 0.], [4.1, 0., 0.]),
        (2, [9., 0., 0.], [8.3, 0., 0.]),
    ];
    group.update(&road, 3., 0.1, &samples, 1, &[]);
    assert_eq!(group.get(1, 3.).steer, 0.);
    group.update(&road, 3.1, 0.1, &samples, 2, &[]);
    assert!(group.get(1, 3.1).steer > 0.);
    assert_eq!(group.get(1, 3.4).steer, 0.);
    group.update(&road, 0., 0.1, &samples, 2, &[]);
    assert!(group.plans.is_empty());
}
#[test]
fn parallel_and_approach() {
    let mut road: Vec<_> = (0..24).map(|i| [i as f32, 0., 0., 20.]).collect();
    let me = Car {
        id: 1,
        p: [5., 0., 0.],
        v: [8., 0.],
    };
    let left = Car {
        id: 2,
        p: [5., 0.67, 0.],
        ..me
    };
    let right = Car {
        id: 3,
        p: [5., -0.67, 0.],
        ..me
    };
    let lead = Car {
        id: 4,
        p: [10., 0., 0.],
        v: [6., 0.],
    };
    for tier in 0..5 {
        let run = |cars: &[Car]| {
            decide(
                me,
                cars,
                &road,
                Plan::default(),
                5.,
                &[],
                tier,
                true,
                false,
                false,
                false,
            )
            .action
        };
        assert!(run(&[lead]).steer > 0.);
        assert!(run(&[left]).steer > 0.);
        assert!(run(&[right]).steer < 0.);
        assert_eq!(run(&[left, right]).steer, 0.);
        assert_eq!(
            run(&[Car {
                p: [5., 0.67, 2.],
                ..left
            }])
            .steer,
            0.
        );
        assert_eq!(
            run(&[Car {
                p: [5., 1., 0.],
                ..left
            }])
            .steer,
            0.
        );
        assert!(
            run(&[Car {
                v: [8., -1.],
                p: [5., 1., 0.],
                ..left
            }])
            .steer
                > 0.
        );
        assert!(
            run(&[Car {
                p: [6., 0., 0.],
                ..lead
            }])
            .brake
                > 0.
        );
        assert_eq!(
            decide(
                Car {
                    p: [5., -1.1, 0.],
                    ..me
                },
                &[Car {
                    p: [5., -0.45, 0.],
                    ..left
                }],
                &road,
                Plan::default(),
                5.,
                &[],
                tier,
                true,
                false,
                false,
                false
            )
            .action
            .steer,
            0.
        );
    }
    road[7][3] = 4.;
    assert_eq!(
        decide(
            me,
            &[lead],
            &road,
            Plan::default(),
            5.,
            &[],
            4,
            true,
            false,
            false,
            false
        )
        .side,
        0.
    );
}
#[test]
fn oval_opportunities() {
    for tag in ["100", "104"] {
        let Ok(buf) = std::fs::read(format!("../../BSR_Diagnostics/5X2/Game/Jobs/zz0003-{tag}-0.brake")) else {
            continue;
        };
        let road = super::pace::parse(&buf).unwrap();
        let mut counts = [0; 7];
        let mut hills = 0;
        for (i, &[x, y, z, _]) in road.iter().enumerate() {
            let a = road[(i + road.len() - 1) % road.len()];
            let b = road[(i + 1) % road.len()];
            let [u, v] = unit([b[0] - a[0], b[1] - a[1]]).unwrap();
            let me = Car {
                id: 1,
                p: [x, y, z],
                v: [8. * u, 8. * v],
            };
            let lead = Car {
                id: 2,
                p: [x + 4. * u, y + 4. * v, z],
                v: [6. * u, 6. * v],
            };
            if decide(
                me,
                &[],
                &road,
                Plan::default(),
                5.,
                &[],
                4,
                true,
                true,
                false,
                false,
            )
            .action
            .push
            {
                hills += 1;
            }
            for j in 0..7 {
                if decide(
                    me,
                    &[lead],
                    &road,
                    Plan::default(),
                    5.,
                    &[],
                    if j < 2 { 1 } else { j as i32 - 2 },
                    j >= 1,
                    j >= 2,
                    false,
                    false,
                )
                .side
                    != 0.
                {
                    counts[j] += 1
                }
            }
        }
        assert!(hills > 0);
        println!("OVAL {tag} hills={hills} {:?} of {}", counts, road.len());
        assert!(counts[2..].iter().all(|n| *n > 0));
        assert!(counts[1] >= counts[0] && counts[1] > 0);
    }
}

#[test]
fn racing_profiles() {
    let mut road: Vec<_> = (0..24).map(|i| [i as f32, 0., 0., 20.]).collect();
    let me = Car {
        id: 1,
        p: [5., 0., 0.],
        v: [8., 0.],
    };
    let lead = Car {
        id: 2,
        p: [9., 0., 0.],
        v: [6., 0.],
    };
    let flank = Car {
        p: [5., 0.65, 0.],
        ..lead
    };
    for tier in 0..5 {
        let run = |r: &[[f32; 4]], cars: &[Car], t| {
            decide(
                me,
                cars,
                r,
                Plan::default(),
                t,
                &[],
                tier,
                true,
                true,
                false,
                false,
            )
            .action
        };
        assert!(run(&road, &[], 0.2).push);
        assert!(run(&road, &[lead], 4.).steer > 0.);
        let blocked = run(
            &road,
            &[Car {
                p: [6., 0., 0.],
                ..lead
            }],
            0.5,
        );
        assert!(!blocked.push && blocked.brake > 0.);
        road[6][2] = 0.1;
        assert!(run(&road, &[], 4.).push);
        road[7][3] = 4.;
        assert!(!run(&road, &[], 4.).push);
        assert_eq!(run(&road, &[lead], 4.).steer, 0.);
        let beside = run(&road, &[flank], 4.);
        assert!(beside.parallel && beside.bend && beside.steer > 0.);
        road[6][2] = 0.;
        road[7][3] = 20.;
        road[9][1] = 0.32;
        let arc = run(&road, &[lead], 4.);
        assert!(arc.bend);
        if tier >= 3 {
            assert!(arc.steer > 0.);
        } else if tier == 0 {
            assert_eq!(arc.steer, 0.);
        }
        road[9][1] = 0.;
    }
}

#[test]
fn bypass_and_retry() {
    let road: Vec<_> = (0..24).map(|i| [i as f32, 0., 0., 20.]).collect();
    let me = Car {
        id: 1,
        p: [5., 0., 0.],
        v: [0.; 2],
    };
    let front = Car {
        id: 2,
        p: [6., 0., 0.],
        ..me
    };
    let left = Car {
        id: 3,
        p: [5., 0.8, 0.],
        ..me
    };
    let right = Car {
        id: 4,
        p: [5., -0.8, 0.],
        ..me
    };
    for tier in 0..5 {
        let run = |field: &[Car], prev, t| {
            decide(
                me,
                field,
                &road,
                prev,
                t,
                &[],
                tier,
                true,
                true,
                true,
                false,
            )
        };
        let wait = run(&[front], Plan::default(), 3.);
        assert_eq!(wait.action.drive, 0.);
        let early = run(&[front], wait, 3.25);
        assert_eq!(early.action.drive > 0., tier >= 3);
        let pass = run(&[front], wait, 3.6);
        assert!(pass.action.steer > 0. && pass.action.release && pass.action.drive > 0.);
        assert_eq!(run(&[front], pass, 3.8).side, pass.side);
        assert_eq!(run(&[front], pass, 5.1).side, -pass.side);
        assert!(run(&[front, right], wait, 3.6).action.steer < 0.);
        assert_eq!(run(&[front, right, left], wait, 3.6).action.drive, 0.);
        assert_eq!(
            run(
                &[Car {
                    p: [5.55, 0., 0.],
                    ..front
                }],
                wait,
                3.6
            )
            .action
            .drive,
            0.
        );
        assert_eq!(
            run(
                &[Car {
                    p: [6., 0., 2.],
                    ..front
                }],
                wait,
                3.6
            )
            .action
            .drive,
            0.
        );
        let beside = run(&[left], Plan::default(), 3.);
        let go = run(&[left], beside, 3.6);
        assert!(go.action.parallel && go.action.drive > 0. && go.action.release);
        let roll = decide(
            Car { v: [0.3, 0.], ..me },
            &[front],
            &road,
            pass,
            3.8,
            &[],
            tier,
            true,
            true,
            true,
            false,
        );
        assert!(roll.action.drive > 0. && roll.action.brake == 0.);
        let moving = Car { v: [2., 0.], ..me };
        let catch = decide(
            moving,
            &[Car {
                p: [8., 0., 0.],
                ..front
            }],
            &road,
            wait,
            3.6,
            &[],
            tier,
            true,
            true,
            true,
            false,
        );
        assert!(catch.action.drive > 0. && !catch.action.release);
        let closing = decide(
            moving,
            &[front],
            &road,
            wait,
            3.6,
            &[],
            tier,
            true,
            true,
            true,
            false,
        );
        assert!(closing.action.brake > 0. && closing.action.drive == 0.);
    }
}

#[test]
fn separate_bridge_start() {
    let mut r:Vec<_>=(0..8).map(|i|[i as f32,0.,1.1,20.]).collect();
    r.extend([[3.,-1.,0.,20.],[3.,0.,0.,20.],[3.,1.,0.,20.]]);
    let car=Car{id:1,p:[3.,0.,1.15],v:[1.,0.]};
    let plan=|t|decide(car,&[car],&r,Plan::default(),t,&[],3,true,true,false,true);
    assert!(plan(0.3).action.deck_start);
    assert!(!plan(2.2).action.deck_start);
    assert!(!deck_start(&r,9,[3.,0.,0.],[0.,1.]));
    r[4][1]=0.5;
    assert!(!deck_start(&r,3,car.p,[1.,0.]));
}

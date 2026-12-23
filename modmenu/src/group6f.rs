use super::*;
use std::time::Instant;

#[derive(Default)]
pub(super) struct Group {
    pub armed: bool,
    race: usize,
    drivers: Vec<Driver>,
    window: Option<(Instant, f32)>,
    frames: u32,
    plans: u32,
    nanos: u64,
}
struct Driver {
    id: usize,
    reverse: f32,
    seen: f32,
    flags: u8,
}

impl Group {
    pub fn bind(&mut self, race: usize, human: usize, ids: &[usize]) -> bool {
        *self = Self {
            armed: self.armed,
            ..Default::default()
        };
        if !self.armed
            || race < 65536
            || human < 65536
            || !(1..=31).contains(&ids.len())
            || ids
                .iter()
                .enumerate()
                .any(|(i, &id)| id < 65536 || id == human || ids[..i].contains(&id))
        {
            return false;
        }
        self.race = race;
        self.drivers = ids
            .iter()
            .map(|&id| Driver {
                id,
                reverse: -10.,
                seen: -10.,
                flags: 0,
            })
            .collect();
        true
    }
    pub fn restart(&mut self) {
        for d in &mut self.drivers {
            d.reverse = -10.;
            d.seen = -10.;
            d.flags = 0;
        }
        self.window = None;
        self.frames = 0;
        self.plans = 0;
        self.nanos = 0;
    }
    pub fn active(&self) -> bool {
        self.race != 0 && self.race == CURRENT_RACE_PTR.load(Ordering::Relaxed)
    }
    pub fn slot(&self, id: usize) -> Option<usize> {
        self.drivers.iter().position(|d| d.id == id)
    }
    pub fn update(&mut self, i: usize, t: f32, reverse: bool, reset: bool) -> bool {
        let d = &mut self.drivers[i];
        if reverse {
            d.reverse = t;
        }
        let protected = (0.0..=0.65).contains(&(t - d.reverse));
        d.seen = t;
        d.flags = 1 | ((reverse as u8) << 1) | ((reset as u8) << 2) | ((protected as u8) << 3);
        protected
    }
    pub fn sample(&self, id: usize, t: f32) -> u8 {
        self.slot(id).map_or(0, |i| {
            let d = &self.drivers[i];
            if (0.0..=0.2).contains(&(t - d.seen)) {
                d.flags
            } else {
                0
            }
        })
    }
    pub fn timed(&mut self, start: Instant) {
        self.plans = self.plans.saturating_add(1);
        self.nanos += start.elapsed().as_nanos() as u64;
    }
}
pub(crate) fn recent(id: usize, t: f32) -> bool {
    let Ok(g) = STATE.try_lock() else {
        return false;
    };
    g.as_ref().is_some_and(|s| {
        s.group.active()
            && s.group
                .slot(id)
                .is_some_and(|i| (0.0..=0.65).contains(&(t - s.group.drivers[i].reverse)))
    })
}
pub(crate) fn group_flags(id: usize, t: f32) -> u8 {
    let Ok(g) = STATE.try_lock() else { return 0 };
    g.as_ref()
        .filter(|s| s.group.active())
        .map_or(0, |s| s.group.sample(id, t) | s.group.slot(id).map_or(0,|i|s.queue.moves[i].flags(t)))
}
pub(crate) unsafe fn group_hud() {
    let Ok(mut g) = STATE.try_lock() else { return };
    let Some(s) = g.as_mut().filter(|s| s.group.active()) else {
        return;
    };
    let Some(t) = clock().filter(|&t| t > 0.) else {
        return;
    };
    let a = &mut s.group;
    let now = Instant::now();
    let (start, sim) = *a.window.get_or_insert((now, t));
    a.frames += 1;
    let elapsed = now.duration_since(start).as_secs_f32();
    if elapsed < 5. {
        return;
    }
    let active = a
        .drivers
        .iter()
        .filter(|d| (0.0..=0.2).contains(&(t - d.seen)))
        .count();
    let line=format!("[6F5] t={t:.2} active={active}/{} hud_hz={:.1} sim_s={:.2} wall_s={elapsed:.2} plans={} planner_ms={:.3}",a.drivers.len(),a.frames as f32/elapsed,t-sim,a.plans,a.nanos as f64/1e6);
    a.window = Some((now, t));
    a.frames = 0;
    a.plans = 0;
    a.nanos = 0;
    drop(g);
    log_debug(&line);
}
#[test]
fn roster() {
    let mut group = Group {
        armed: true,
        ..Default::default()
    };
    let ids: Vec<_> = (70000..70032).collect();
    for n in [5, 15, 31] {
        assert!(group.bind(66000, 67000, &ids[..n]));
        assert_eq!(group.slot(67000), None);
        for i in (0..n).rev() {
            let slot = group.slot(ids[i]).unwrap();
            assert_eq!(slot, i);
            assert_eq!(group.update(slot, 5., i == 1, i == 2), i == 1);
        }
        assert_eq!(group.sample(ids[1], 5.), 11);
        assert_eq!(group.sample(ids[2], 5.), 5);
        assert!(group.update(1, 5.6, false, false));
        assert!(!group.update(0, 5.6, false, false));
        assert!(!group.update(1, 5.7, false, false));
        group.restart();
        assert_eq!(group.sample(ids[0], 5.6), 0);
    }
    for bad in [&ids[..], &[67000][..], &[70000, 70000][..], &[][..]] {
        assert!(!group.bind(66000, 67000, bad));
        assert!(group.drivers.is_empty());
    }
}

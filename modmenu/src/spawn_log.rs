//! Passive sampling of grid and discontinuities. No key polling or writes to game state.
use crate::{cp_roster, direction_value, log_debug, safe_read_f32, safe_read_u32};
use std::sync::Mutex;
#[derive(Default)]
struct Trace {
    last: Option<f32>,
    previous: Vec<(usize, [f32; 3])>,
    budget: u32,
    pairs: std::collections::HashMap<(usize, usize), Order>,
    passes: u32,
}
#[derive(Default)]
struct Order {
    leader: usize,
    count: u8,
}
impl Order {
    fn observe(&mut self, front: usize) -> bool {
        if self.leader == 0 || self.leader == front {
            self.leader = front;
            self.count = 0;
            return false;
        }
        self.count += 1;
        if self.count < 3 {
            return false;
        }
        self.leader = front;
        self.count = 0;
        true
    }
}
#[test]
fn exchange() {
    let mut o = Order::default();
    for f in [1, 2, 1, 2, 2] {
        assert!(!o.observe(f))
    }
    assert!(o.observe(2));
    assert!(!o.observe(2));
}
static TRACE: Mutex<Option<Trace>> = Mutex::new(None);
pub fn reset() {
    if let Ok(mut t) = TRACE.lock() {
        *t = None;
    }
}
fn jumped(a: [f32; 3], b: [f32; 3], dt: f32) -> bool {
    a.iter().zip(b).map(|(x, y)| (x - y).powi(2)).sum::<f32>() > (1.5 + 35. * dt).powi(2)
}
pub unsafe fn sample(cp: usize, time: f32) {
    let Ok(mut guard) = TRACE.try_lock() else {
        return;
    };
    let st = guard.get_or_insert_with(Default::default);
    if st.last.is_some_and(|t| time < t - 0.01) {
        *st = Trace::default();
    }
    let dt = time - st.last.unwrap_or(time);
    if st.last.is_some() && dt < 0.08 {
        return;
    }
    st.last = Some(time);

    let mut field = Vec::new();
    let mut positions = Vec::new();
    let mut wheels = Vec::new();
    for (i, (entry, player)) in cp_roster(cp).into_iter().enumerate() {
        if entry < 65536 || player < 65536 {
            continue;
        }
        let Some(car) = safe_read_u32(entry)
            .map(|v| v as usize)
            .filter(|v| *v >= 65536)
        else {
            continue;
        };
        let pos = std::array::from_fn(|j| safe_read_f32(car + 0xe0 + 4 * j).unwrap_or(f32::NAN));
        if !pos.iter().all(|v| v.is_finite()) {
            continue;
        }
        crate::records::sample(player, time, pos);
        let rank = safe_read_u32(entry + 0xA4).unwrap_or(0);
        if time > 3. && dt < 0.25 && (1..=32).contains(&rank) && st.passes < 128 {
            if st
                .previous
                .iter()
                .any(|&(p, last)| p == player && !jumped(last, pos, dt))
            {
                field.push((player, rank, pos, i + 1));
            }
        }
        let kind = if let Some((_, prev)) = st.previous.iter_mut().find(|r| r.0 == player) {
            let old = std::mem::replace(prev, pos);
            if !jumped(old, pos, dt) {
                if crate::traffic::enabled() {
                    positions.push((player, pos, old));
                    if crate::traffic::mode()==5 { wheels.push((player,crate::trace6::wheels(car))); }
                }
                continue;
            }
            "JUMP"
        } else {
            st.previous.push((player, pos));
            "START"
        };
        if st.budget >= 128 {
            continue;
        }
        log_debug(&format!(
            "[5W4] {kind} t={time:.3} dir={} roster={} xyz={pos:.3?}",
            direction_value(),
            i + 1
        ));
        st.budget += 1;
    }
    if crate::traffic::enabled() {
        crate::pace::observe(time, dt, &positions, &wheels);
    }
    let mut pairs = std::collections::HashMap::new();
    for (i, &(a, ra, p, ia)) in field.iter().enumerate() {
        for &(b, rb, q, ib) in &field[..i] {
            let d2 = (p[0] - q[0]).powi(2) + (p[1] - q[1]).powi(2);
            if ra == rb || d2 > 9. || (p[2] - q[2]).abs() > 0.45 {
                continue;
            }
            let key = (a.min(b), a.max(b));
            let mut order = st.pairs.remove(&key).unwrap_or_default();
            let (leader, front, back) = if ra < rb { (a, ia, ib) } else { (b, ib, ia) };
            if order.observe(leader) && st.passes < 128 {
                st.passes += 1;
                log_debug(&format!(
                    "[5X1] PASS? t={time:.3} front={front} back={back} ai_or_player={leader:x} since_steer={:.3} gap={:.2} xyz={p:.2?}",
                    crate::pace::since_steer(leader,time),d2.sqrt()
                ));
            }
            pairs.insert(key, order);
        }
    }
    st.pairs = pairs;
}
#[test]
fn movement() {
    assert!(!jumped([0.; 3], [2., 0., 0.], 0.1));
    assert!(jumped([0.; 3], [10., 0., 0.], 0.1));
}

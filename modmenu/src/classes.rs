//! CLASS race mode: cars of several classes share the track, but only the player's class is classified.
//!
//! * `prepare` (runs right before the engine selects the opponents): picks the other classes at random from the
//!   same group as the player's class (STD `0..4`, HOP `5..9`, specials `10..12`), splits the field equally between
//!   the classes and switches the driver pool records on/off (flag `rec+0`) so the engine's OPEN RACE selection
//!   (forced for this call) finds exactly the wanted drivers of exactly the wanted classes.
//! * `on_grid` (cars exist): remembers the class of every car.
//! * `after_update_positions` (every frame, after `CheckpointMgr::UpdatePositions`): writes a classification into
//!   `[CpEntry + 0xA4]` with the player's class first (HUD position, RACE RESULTS and PODIUM all read that field).
//! * HUD: list of the classes under the minimap, other classes in their own colour on the minimap.
//!
//! Class numbering (TD-23): the `rec+0x20` class of a driver is the number in `Data\Cars\class_*.bin` minus 1.

use super::hudlist::{draw_list, ListRow};
use super::*;

pub(crate) const MODE_CLASS: i32 = 5;

pub(crate) fn active() -> bool {
    IN_GAME_RACE_MOD.load(Ordering::Relaxed) == MODE_CLASS
}

const NCLASS: i32 = 13;
const CLASS_NAMES: [&str; 13] = [
    "JUNIOR STD",
    "SKILLED STD",
    "TRAINED STD",
    "EXPERT STD",
    "PRO STD",
    "JUNIOR HOP",
    "SKILLED HOP",
    "TRAINED HOP",
    "EXPERT HOP",
    "PRO HOP",
    "MONSTER",
    "MICRO",
    "FORMULA",
];
/// Minimap colours of the other classes (the player's class keeps the stock colours).
const COL_OTHER: [u32; 2] = [0xFFE8_A030, 0xFF40_D0E0];
const COL_OWN: u32 = 0xFF1E_F54C;

fn class_name(c: i32) -> &'static str {
    if (0..NCLASS).contains(&c) {
        CLASS_NAMES[c as usize]
    } else {
        "CLASS ?"
    }
}

/// STD = 0, HOP = 1, specials (Monster, Micro, Formula) = 2.
fn group_of(c: i32) -> i32 {
    if c <= 4 {
        0
    } else if c <= 9 {
        1
    } else {
        2
    }
}

#[derive(Clone)]
struct Plan {
    own: i32,
    others: Vec<i32>,
    /// AI cars per class: `[own, others...]`.
    quota: Vec<usize>,
}

#[derive(Default)]
struct State {
    pending: Option<Plan>,
    race: usize,
    plan: Option<Plan>,
    class_of: HashMap<usize, i32>,
    my_rank: usize,
    my_total: usize,
    /// Cars per class on the track: `(class, count)`, own class first.
    counts: Vec<(i32, usize)>,
}

static STATE: OnceLock<Mutex<State>> = OnceLock::new();

fn lock() -> &'static Mutex<State> {
    STATE.get_or_init(|| Mutex::new(State::default()))
}

fn rng_next(seed: &mut u32) -> u32 {
    *seed ^= *seed << 13;
    *seed ^= *seed >> 17;
    *seed ^= *seed << 5;
    *seed
}

/// Positions (0-based) of `need` records spread evenly over a list of `len` records sorted by rating.
fn spread(len: usize, need: usize) -> Vec<usize> {
    if need >= len {
        return (0..len).collect();
    }
    (0..need)
        .map(|j| (((j as f32 + 0.5) * len as f32 / need as f32) as usize).min(len - 1))
        .collect()
}

/// Rating of a record for the AI skill slot used by the engine (`rec + 0xB4 + 4 * skill`).
unsafe fn rating(rec: usize, skill: usize) -> f32 {
    *((rec + 0xB4 + 4 * skill) as *const f32)
}

/// Picks the classes and the field split, then enables only the wanted drivers in the pool and forces the engine's
/// multi-class (OPEN RACE) selection for this one call. Returns the setup values to restore afterwards, or `None`
/// when the mode cannot be applied (the normal selection then runs and the race is not classified by class).
pub(crate) unsafe fn prepare(app: usize) -> Option<SetupRestore> {
    if let Ok(mut st) = lock().lock() {
        st.pending = None;
    }
    let si = read_setup(app)?;
    let own = map_player_class(app, si.player_cls)?;
    if !(0..NCLASS).contains(&own) {
        log_debug(&format!("[Class] unknown player class {}, mode skipped", own));
        return None;
    }
    let k_want: usize = if IN_GAME_CLASS_COUNT.load(Ordering::Relaxed) == 0 { 2 } else { 3 };
    // Candidates: the same group; the engine only accepts class 10 when it is the player's own class.
    let mut cands: Vec<i32> = (0..NCLASS).filter(|&c| c != own && group_of(c) == group_of(own)).collect();
    if own >= 10 {
        cands.retain(|&c| c != 10);
    }
    let total = si.n_opp as usize + 1;
    let k = k_want.min(1 + cands.len()).min(total);
    if k < 2 {
        log_debug(&format!("[Class] only {} car(s) or no second class available, mode skipped", total));
        return None;
    }
    let mut seed = GetTickCount() | 1;
    let mut others: Vec<i32> = Vec::with_capacity(k - 1);
    while others.len() < k - 1 && !cands.is_empty() {
        let j = rng_next(&mut seed) as usize % cands.len();
        others.push(cands.remove(j));
    }
    // Equal split of the whole field (player included); the remainder goes to the player's class first.
    let base = total / k;
    let rem = total % k;
    let mut quota: Vec<usize> = Vec::with_capacity(k);
    for i in 0..k {
        let share = base + usize::from(i < rem);
        quota.push(if i == 0 { share - 1 } else { share });
    }

    let mut pool = pool_open(app)?;
    let mut classes: Vec<i32> = vec![own];
    classes.extend(others.iter().copied());
    let skill = (si.skill as usize).min(7);
    for (i, &c) in classes.iter().enumerate() {
        let need = quota[i];
        let mut en = pool.enabled_of(c);
        if en.len() < need {
            let added = pool.add_copies(app, c, need - en.len());
            if added > 0 {
                en = pool.enabled_of(c);
            }
        }
        en.sort_by(|&a, &b| {
            rating(pool.rec(a), skill)
                .partial_cmp(&rating(pool.rec(b), skill))
                .unwrap_or(std::cmp::Ordering::Equal)
        });
        let keep: Vec<usize> = spread(en.len(), need).into_iter().map(|p| en[p]).collect();
        for &idx in &en {
            if !keep.contains(&idx) {
                *(pool.rec(idx) as *mut u8) = 0;
            }
        }
    }
    for i in 0..pool.count {
        let rec = pool.rec(i);
        if !classes.contains(&*((rec + 0x20) as *const i32)) {
            *(rec as *mut u8) = 0;
        }
    }
    let wanted: usize = quota.iter().sum();
    let enabled: usize = classes.iter().map(|&c| pool.enabled_of(c).len()).sum();
    log_debug(&format!(
        "[Class] plan: own {} ({}), others {:?}, AI per class {:?} (field {} cars), drivers enabled {} of {} wanted",
        own,
        class_name(own),
        others,
        quota,
        total,
        enabled,
        wanted
    ));

    if let Ok(mut st) = lock().lock() {
        st.pending = Some(Plan { own, others, quota });
    }
    let restore = SetupRestore { setup: si.setup, race_type: si.race_type, n_opp: si.n_opp };
    *((si.setup + 0x114) as *mut u32) = 1; // multi-class selection for this call only
    Some(restore)
}

/// All cars exist: remembers the class of each one (`[Player + 0x24]`, the human gets the player's class).
pub(crate) unsafe fn on_grid(race: usize, ai: &[usize], player: usize) {
    if !active() {
        return;
    }
    let Ok(mut st) = lock().lock() else { return };
    st.race = race;
    st.class_of.clear();
    st.plan = st.pending.take();
    let Some(plan) = st.plan.clone() else { return };
    st.class_of.insert(player, plan.own);
    for &p in ai {
        let c = safe_read_u32(p + 0x24).map(|v| v as i32).unwrap_or(-1);
        st.class_of.insert(p, c);
    }
    let mut counts: Vec<(i32, usize)> = Vec::new();
    let mut classes: Vec<i32> = vec![plan.own];
    classes.extend(plan.others.iter().copied());
    for &c in &classes {
        counts.push((c, st.class_of.values().filter(|&&x| x == c).count()));
    }
    let stray = st.class_of.values().filter(|c| !classes.contains(c)).count();
    // Planned AI cars per class (own class first) next to the cars that really exist (the player counts for the own class).
    let planned: Vec<usize> = plan.quota.iter().enumerate().map(|(i, &q)| q + usize::from(i == 0)).collect();
    log_debug(&format!(
        "[Class] grid: cars per class {:?}, planned {:?}{} (human raw class field 0x{:X})",
        counts.iter().map(|&(c, n)| format!("{}={}", class_name(c), n)).collect::<Vec<_>>(),
        planned,
        if stray > 0 { format!(", {} car(s) of unexpected classes", stray) } else { String::new() },
        safe_read_u32(player + 0x24).unwrap_or(0xFFFF_FFFF)
    ));
    st.counts = counts;
}

/// Class classification: the player's class first, then the other classes; inside a class the stock order stays.
pub(crate) unsafe fn after_update_positions(cp_mgr: usize) {
    let Ok(mut guard) = lock().lock() else { return };
    let st: &mut State = &mut guard;
    let Some(plan) = st.plan.clone() else { return };
    if st.race == 0 {
        return;
    }
    let p1 = PLAYER1_OBJ.load(Ordering::Relaxed);
    let mut rows: Vec<(usize, usize, usize, u32)> = Vec::with_capacity(32); // (class rank, stock pos, entry, player)
    for (entry, pl) in cp_roster(cp_mgr) {
        if entry == 0 {
            continue;
        }
        let stock = safe_read_u32(entry + 0xA4).unwrap_or(99) as usize;
        let class = if pl == p1 { Some(plan.own) } else { st.class_of.get(&pl).copied() };
        let rank = match class {
            Some(c) if c == plan.own => 0,
            Some(c) => 1 + plan.others.iter().position(|&o| o == c).unwrap_or(plan.others.len()),
            None => 99,
        };
        rows.push((rank, stock, entry, pl as u32));
    }
    rows.sort_by_key(|r| (r.0, r.1));
    for (i, r) in rows.iter().enumerate() {
        *((r.2 + 0xA4) as *mut u32) = (i + 1) as u32;
    }
    st.my_total = rows.iter().filter(|r| r.0 == 0).count();
    st.my_rank = rows.iter().position(|r| r.3 as usize == p1).map(|i| i + 1).unwrap_or(0);
}

/// Per minimap arrow (same order as `[CheckpointMgr+0x14]`): `Some(colour)` for cars of the other classes.
pub(crate) unsafe fn arrow_colors(cp_mgr: usize) -> Vec<Option<u32>> {
    let Ok(st) = lock().try_lock() else { return Vec::new() };
    let Some(plan) = st.plan.as_ref() else { return Vec::new() };
    let p1 = PLAYER1_OBJ.load(Ordering::Relaxed);
    cp_roster(cp_mgr)
        .into_iter()
        .map(|(entry, pl)| {
            if entry == 0 || pl == p1 {
                return None;
            }
            match st.class_of.get(&pl) {
                Some(&c) if c != plan.own => {
                    let i = plan.others.iter().position(|&o| o == c).unwrap_or(0);
                    Some(COL_OTHER[i % COL_OTHER.len()])
                }
                _ => None,
            }
        })
        .collect()
}

pub(crate) unsafe fn draw_panel(renderer: usize) {
    if !active() {
        return;
    }
    let (title, rows) = {
        let Ok(st) = lock().try_lock() else { return };
        let Some(plan) = st.plan.as_ref() else { return };
        if st.race == 0 || st.race != CURRENT_RACE_PTR.load(Ordering::Relaxed) {
            return;
        }
        let mut rows: Vec<ListRow> = Vec::with_capacity(plan.others.len() + 1);
        for (i, &(c, n)) in st.counts.iter().enumerate() {
            let own = i == 0;
            rows.push(ListRow {
                swatch: if own { COL_OWN } else { COL_OTHER[(i - 1) % COL_OTHER.len()] },
                left: if own { format!("{} (YOU)", class_name(c)) } else { class_name(c).to_string() },
                right: format!("{} cars", n),
                me: own,
            });
        }
        (format!("CLASS RACE  P{}/{}", st.my_rank, st.my_total), rows)
    };
    draw_list(renderer, &title, &rows);
}

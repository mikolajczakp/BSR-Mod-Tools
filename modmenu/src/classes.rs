//! CLASS race mode: cars of several classes share the track, but only the player's class is classified.
//!
//! * `prepare` (runs right before the engine selects the opponents): picks the other classes at random from ALL
//!   classes, splits the field equally between the classes and switches the driver pool records on/off (flag
//!   `rec+0`) so the engine's OPEN RACE selection (forced for this call) finds exactly the wanted drivers of exactly
//!   the wanted classes. The engine only accepts the special classes 10..12 when the player's class is >= 10, so for
//!   the duration of the selection the player's class field is set to 10 (it is restored in `on_flush_begin`, before
//!   any car is created).
//! * `on_grid` (cars exist): remembers the class of every car.
//! * `order_grid`: the grid is sorted by class quality (best class in front, the weakest class at the back); the
//!   player stands inside the block of his own class, at the place START POS asks for.
//! * `after_update_positions` (every frame, after `CheckpointMgr::UpdatePositions`): writes a classification into
//!   `[CpEntry + 0xA4]` with the player's class first (HUD position, RACE RESULTS and PODIUM all read that field).
//! * HUD: list of the classes under the minimap; cars of the other classes get no minimap arrow.
//!
//! Class numbering (TD-23): the `rec+0x20` class of a driver is the number in `Data\Cars\class_*.bin` minus 1.

use super::hudlist::{draw_list, ListRow};
use super::*;

pub(crate) const MODE_CLASS: i32 = 5;

pub(crate) fn active() -> bool {
    IN_GAME_RACE_MOD.load(Ordering::Relaxed) == MODE_CLASS
}

pub(crate) const NCLASS: i32 = 13;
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
/// Classes from the weakest to the strongest car: engine power = max torque x max RPM taken from the
/// `bamms_<class>_mid.bin` files (`EXPERIMENTS\class_power_rank.py`, 2026-12-08).
const STRENGTH_ORDER: [i32; 13] = [0, 1, 2, 3, 5, 4, 6, 7, 10, 8, 9, 11, 12];

fn class_name(c: i32) -> &'static str {
    if (0..NCLASS).contains(&c) {
        CLASS_NAMES[c as usize]
    } else {
        "CLASS ?"
    }
}

/// 0 = weakest class ... 12 = strongest.
fn strength(c: i32) -> usize {
    STRENGTH_ORDER.iter().position(|&x| x == c).unwrap_or(0)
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
    /// Cars per class on the track, best class first.
    counts: Vec<(i32, usize)>,
    /// The player's own class field was replaced for the selection: (player object, original value).
    restore_cls: Option<(usize, u32)>,
}

static STATE: OnceLock<Mutex<State>> = OnceLock::new();

/// Lock state of this module's `STATE` for the hang watchdog (`diag.rs`).
pub(crate) fn lock_status() -> &'static str {
    crate::diag::mutex_status(&STATE)
}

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


// Apply a balanced, temporary eligibility mask for standard Open Race.
// Preserve native driver records, ratings, skins and player physics.
fn quotas(available:&[usize],n:usize,custom:bool)->Option<Vec<usize>> {
    let mut q=vec![0;available.len()];
    let mut left=n;
    if custom && n>0 {
        q[3]=n.div_ceil(6).min(5).min(available[3]);
        left-=q[3];
    }
    while left>0{
        let old=left;
        for (i,&count) in available.iter().enumerate(){
            if left>0 && q[i]<count && (!custom || i!=3 || n==1){
                q[i]+=1;left-=1;
            }
        }
        if old==left{return None}
    }
    Some(q)
}
#[test]
fn open_field(){
    for n in 1..=31{
        for custom in [false,true]{
            let q=quotas(&[24;13],n,custom).unwrap();
            assert_eq!(q.iter().sum::<usize>(),n);
            if n==1 && custom{assert_eq!(q[3],1)}
            if n==30{assert!(q.iter().all(|&x|x>0));if custom{assert_eq!(q[3],5)}}
        }
    }
    assert!(quotas(&[0;13],30,true).is_none());
}
pub(crate) unsafe fn open_field_mask(app:usize)->Option<(SetupRestore,Vec<(usize,u8)>)>{
    let si=read_setup(app)?;
    if si.race_type==0 || !(1..=31).contains(&si.n_opp){return None}
    let race=safe_read_u32(0x004E9804).unwrap_or(0) as usize;
    let custom=bandit::grid_pending(race);
    if si.n_opp==1 && !custom{return None}
    let pool=pool_open(app)?;
    let special=map_player_class(app,10)==Some(10);
    let mut lists:Vec<_>=(0..if special{13}else{10}).map(|c|pool.enabled_of(c)).collect();
    let counts=lists.iter().map(Vec::len).collect::<Vec<_>>();
    let q=quotas(&counts,si.n_opp as usize,custom)?;
    let mut saved=Vec::new();
    let mut keep=vec![false;pool.count];
    let skill=si.skill.min(7) as usize;
    for (list,&take) in lists.iter_mut().zip(&q){
        list.sort_by(|&a,&b|rating(pool.rec(a),skill).total_cmp(&rating(pool.rec(b),skill)));
        for j in spread(list.len(),take){keep[list[j]]=true;}
    }
    let mut restore=SetupRestore{setup:si.setup,n_opp:si.n_opp,race_type:si.race_type,player_cls:None};
    if special {
        let mut st=lock().lock().ok()?;
        st.restore_cls=Some((si.setup,si.player_cls));
        restore.player_cls=Some(si.player_cls);
        *((si.setup+0x24) as *mut u32)=10;
    }
    for (i,&ok) in keep.iter().enumerate(){
        let rec=pool.rec(i);
        let flag=*(rec as *const u8);
        saved.push((rec,flag));
        if !ok{*(rec as *mut u8)=0;}
    }
    log_debug(&format!("[8D1a] Open custom={custom} counts={counts:?} quota={q:?}"));
    Some((restore,saved))
}

/// Picks the classes and the field split, then enables only the wanted drivers in the pool and forces the engine's
/// multi-class (OPEN RACE) selection for this one call. Returns the setup values to restore afterwards, or `None`
/// when the mode cannot be applied (the normal selection then runs and the race is not classified by class).
pub(crate) unsafe fn prepare(app: usize) -> Option<SetupRestore> {
    if let Ok(mut st) = lock().lock() {
        st.pending = None;
        st.restore_cls = None;
    }
    let si = read_setup(app)?;
    let own = map_player_class(app, si.player_cls)?;
    if !(0..NCLASS).contains(&own) {
        log_debug(&format!("[Class] unknown player class {}, mode skipped", own));
        return None;
    }
    // The engine accepts the special classes 10..12 only when the player's class is >= 10. Presenting class 10 as the
    // player's class for the selection allows all 13 classes, provided class 10 maps to itself.
    let can_override = map_player_class(app, 10) == Some(10);
    let mut cands: Vec<i32> = (0..NCLASS).filter(|&c| c != own).collect();
    if !can_override && si.player_cls < 10 {
        cands.retain(|&c| c < 10);
    }
    let k_want = IN_GAME_CLASS_COUNT.load(Ordering::Relaxed).clamp(0, CLASS_COUNT_OPTIONS as i32 - 1) as usize + 2;
    let total = si.n_opp as usize + 1;
    let k = k_want.min(1 + cands.len()).min(total / 2);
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
        "[Class] plan: own {} ({}), others {:?} of {} requested classes, AI per class {:?} (field {} cars), drivers enabled {} of {} wanted, class override {}",
        own,
        class_name(own),
        others,
        k_want,
        quota,
        total,
        enabled,
        wanted,
        if can_override { "on" } else { "off" }
    ));

    let mut restore = SetupRestore { setup: si.setup, race_type: si.race_type, n_opp: si.n_opp, player_cls: None };
    if let Ok(mut st) = lock().lock() {
        st.pending = Some(Plan { own, others, quota });
        if can_override {
            st.restore_cls = Some((si.setup, si.player_cls));
            restore.player_cls = Some(si.player_cls);
        }
    }
    *((si.setup + 0x114) as *mut u32) = 1; // multi-class selection for this call only
    if can_override {
        *((si.setup + 0x24) as *mut u32) = 10;
    }
    Some(restore)
}

/// Called at the very start of the grid assembly (inside the selection call, before any car is created): gives the
/// player's own class field back.
pub(crate) unsafe fn on_flush_begin() {
    let Ok(mut st) = lock().lock() else { return };
    if let Some((setup, orig)) = st.restore_cls.take() {
        if IsBadReadPtr((setup + 0x24) as *const c_void, 4) == 0 {
            *((setup + 0x24) as *mut u32) = orig;
        }
    }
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
    counts.sort_by_key(|&(c, _)| std::cmp::Reverse(strength(c)));
    st.counts = counts;
}

/// Sorts the AI entries of the grid queue by class quality (best class first, the weakest at the back) and returns
/// `(start, len)` of the block of the player's own class (`start` = number of AI cars of better classes). The
/// player is inserted into that block. `None` when the mode is not applied to this race.
pub(crate) unsafe fn order_grid(ai: &mut Vec<(usize, usize, usize)>) -> Option<(usize, usize)> {
    if !active() {
        return None;
    }
    let st = lock().lock().ok()?;
    let own = st.plan.as_ref()?.own;
    let class_strength = |e: &(usize, usize, usize)| st.class_of.get(&e.1).map(|&c| strength(c)).unwrap_or(0);
    ai.sort_by_key(|e| std::cmp::Reverse(class_strength(e)));
    let own_strength = strength(own);
    let start = ai.iter().filter(|e| class_strength(e) > own_strength).count();
    let len = ai.iter().filter(|e| st.class_of.get(&e.1) == Some(&own)).count();
    Some((start, len))
}

/// Class classification: the player's class first, then the other classes (strongest first); inside a class the
/// stock order stays.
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
            Some(c) => 1 + (NCLASS as usize - 1 - strength(c)),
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

/// Per minimap arrow (same order as `[CheckpointMgr+0x14]`): `Some(0)` hides the arrow (cars of the other classes).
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
                Some(&c) if c != plan.own => Some(0),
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
        let mut rows: Vec<ListRow> = Vec::with_capacity(st.counts.len());
        for &(c, n) in st.counts.iter() {
            let own = c == plan.own;
            rows.push(ListRow {
                swatch: 0,
                left: if own { format!("{} (YOU)", class_name(c)) } else { class_name(c).to_string() },
                right: format!("{} cars", n),
                me: own,
            });
        }
        (format!("CLASS RACE  P{}/{}", st.my_rank, st.my_total), rows)
    };
    draw_list(renderer, &title, &rows);
}

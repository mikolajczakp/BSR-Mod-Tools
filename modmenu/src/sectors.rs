//! SECTORS race mode (`RACE MOD` = 3), modelled on the "Sector Shootout" of NFS ProStreet.
//!
//! The track is split into 4 sectors along its checkpoint gates. Gate `idx 0` is the start/finish line and the
//! other three boundaries are the gates closest to 1/4, 2/4 and 3/4 of the track length (measured between gate
//! centres, see TD-19 and TD-21).
//!
//! Scoring: every sector starts with a pool of `POOL` points that falls linearly while the car is inside the sector
//! and reaches 0 at `ZF` times the reference time of that sector (the first completed time, until then a default
//! derived from the sector length). What is left when the car leaves the sector is its score for that sector. Only
//! the best score of every car per sector counts (best over the whole race); the sector's owner is the car with the
//! best score; the sum of a car's sector scores is its total. A sector counts only when the car drove all of its
//! gates one after another (no skipped or reversed gate).
//!
//! The module
//!   * collects gate crossings from `GameApp::TriggerEvent` (`on_event`, fed by `hook_cp_event`),
//!   * keeps per-car sector times and the classification (`after_update_positions`, runs right after
//!     `CheckpointMgr::UpdatePositions` and writes the classification into `[CpEntry + 0xA4]` so HUD position,
//!     RACE RESULTS and PODIUM all use it),
//!   * (re)initialises the state for a new race or a restart (`tick`; the race length is the stock RACE LENGTH),
//!   * draws the HUD (`draw_panel`): bar with the four sector scores and a moving arrow, points at stake, owner of
//!     the current sector and the standings.

use super::*;

pub(crate) const MODE_SECTORS: i32 = 3;

const NSEC: usize = 4;
/// A sector shorter than this cannot be real (teleport, restart): ignored.
const MIN_SECTOR_SEC: f32 = 0.5;
/// Per-race budget of `[Sector]` log lines.
const MAX_LOG_LINES: usize = 500;
/// Points available at the moment a car enters a sector.
const POOL: f32 = 1000.0;
/// The pool reaches 0 at `ZF` times the reference time of the sector.
const ZF: f32 = 2.0;
/// World units per second used to guess the reference time of a sector nobody has completed yet.
const DEFAULT_SPEED: f32 = 6.0;
/// Reference time when the gate geometry is unreadable and nobody has completed the sector yet.
const FALLBACK_REF_SEC: f32 = 12.0;

enum Ev {
    Cross { player: usize, name: String, idx: u32, t: f32, at: Option<String> },
    Skip { player: usize, idx: u32, t: f32 },
}

struct CarSec {
    name: String,
    /// Gate crossed last (any gate), -1 before the first crossing.
    last_idx: i32,
    last_idx_t: f32,
    /// Sector being timed (its start boundary was crossed and no gate was skipped since), -1 when none.
    sec_k: i32,
    sec_t0: f32,
    best: [f32; NSEC],
    /// Last measured time from gate `i` to gate `i + 1` (0 = unknown), used to place the progress arrow.
    seg_dur: Vec<f32>,
}

impl CarSec {
    fn new(name: String, gates: usize) -> Self {
        CarSec {
            name,
            last_idx: -1,
            last_idx_t: 0.0,
            sec_k: -1,
            sec_t0: 0.0,
            best: [f32::INFINITY; NSEC],
            seg_dur: vec![0.0; gates],
        }
    }
    fn nsec(&self) -> u32 {
        self.best.iter().filter(|t| t.is_finite()).count() as u32
    }
    fn tsum(&self) -> f32 {
        self.best.iter().filter(|t| t.is_finite()).sum()
    }
}

#[derive(Clone)]
struct Standing {
    player: usize,
    /// Sum of the car's best sector scores.
    total: f32,
    nsec: u32,
    /// Sum of the car's best sector times.
    tsum: f32,
}

#[derive(Default)]
struct SectorState {
    race: usize,
    ready: bool,
    bounds: [u32; NSEC],
    gates: usize,
    /// Cumulative path length at the start of every gate (`gates + 1` entries, the last one is the whole lap).
    cum: Vec<f32>,
    gate_centers: Vec<(f32, f32)>,
    /// Reference time of every sector (first completed time), 0 = not calibrated yet.
    ref_time: [f32; NSEC],
    last_elapsed: f32,
    cars: HashMap<usize, CarSec>,
    pending: Vec<Ev>,
    /// Per sector: (player, best time) sorted fastest first.
    sec_rank: [Vec<(usize, f32)>; NSEC],
    /// Classification, best first.
    standings: Vec<Standing>,
    log_budget: usize,
}

static STATE: OnceLock<Mutex<SectorState>> = OnceLock::new();

/// Lock state of this module's `STATE` for the hang watchdog (`diag.rs`).
pub(crate) fn lock_status() -> &'static str {
    crate::diag::mutex_status(&STATE)
}

fn lock() -> &'static Mutex<SectorState> {
    STATE.get_or_init(|| Mutex::new(SectorState::default()))
}

pub(crate) fn active() -> bool {
    IN_GAME_RACE_MOD.load(Ordering::Relaxed) == MODE_SECTORS
}

fn short_name(name: &str) -> String {
    name.chars().take(9).collect()
}

/// Both candidate world positions of a car for the log: body node `+0x58..` and physics copy `Car+0xE0..` (TD-21 open point).
unsafe fn car_pos_text(player: usize) -> Option<String> {
    let car = safe_read_u32(player + 0x34)? as usize;
    if car < 0x10000 {
        return None;
    }
    let node = safe_read_u32(car + 0x1C)? as usize;
    if node < 0x10000 {
        return None;
    }
    Some(format!(
        "node=({:.1},{:.1},{:.1}) car=({:.1},{:.1},{:.1})",
        safe_read_f32(node + 0x58)?,
        safe_read_f32(node + 0x5C)?,
        safe_read_f32(node + 0x60)?,
        safe_read_f32(car + 0xE0)?,
        safe_read_f32(car + 0xE4)?,
        safe_read_f32(car + 0xE8)?
    ))
}

/// The two 2D end points of the regular gates `0..ncp-1` (the last checkpoint is the bonus gate, never crossed in
/// normal driving). Each gate holds them at `+0x04/+0x08` and `+0x0C/+0x10` (see `CheckpointMgr::TestGate` 0x44FCA0).
unsafe fn read_gate_ends(cp_mgr: usize, ncp: usize) -> Vec<[f32; 4]> {
    let mut out = Vec::new();
    if ncp < 2 {
        return out;
    }
    let Some(arr) = safe_read_u32(cp_mgr + 0x20).map(|v| v as usize) else { return out };
    if arr < 0x10000 {
        return out;
    }
    for i in 0..(ncp - 1) {
        let Some(g) = safe_read_u32(arr + i * 4).map(|v| v as usize) else { return Vec::new() };
        if g < 0x10000 {
            return Vec::new();
        }
        let (Some(ax), Some(az), Some(bx), Some(bz)) = (
            safe_read_f32(g + 0x04),
            safe_read_f32(g + 0x08),
            safe_read_f32(g + 0x0C),
            safe_read_f32(g + 0x10),
        ) else {
            return Vec::new();
        };
        if ![ax, az, bx, bz].iter().all(|v| v.is_finite()) {
            return Vec::new();
        }
        out.push([ax, az, bx, bz]);
    }
    out
}

/// Chooses the four boundary gates and the cumulative path length. Returns `None` when the track has fewer than
/// `NSEC` regular gates. Without usable geometry the gates are treated as equally spaced.
fn split_bounds(centers: &[(f32, f32)], gates: usize) -> Option<([u32; NSEC], Vec<f32>, bool)> {
    if gates < NSEC {
        return None;
    }
    let mut cum = vec![0.0f32; gates + 1];
    let have_geo = centers.len() == gates;
    if have_geo {
        for i in 0..gates {
            let (x0, z0) = centers[i];
            let (x1, z1) = centers[(i + 1) % gates];
            cum[i + 1] = cum[i] + ((x1 - x0).powi(2) + (z1 - z0).powi(2)).sqrt();
        }
    }
    let total = cum[gates];
    if !have_geo || !(total > 1.0) {
        for (i, c) in cum.iter_mut().enumerate() {
            *c = i as f32;
        }
        let mut b = [0u32; NSEC];
        for (k, slot) in b.iter_mut().enumerate() {
            *slot = (k * gates / NSEC) as u32;
        }
        return Some((b, cum, false));
    }
    let mut b = [0u32; NSEC];
    let mut prev = 0usize;
    for k in 1..NSEC {
        let target = total * k as f32 / NSEC as f32;
        let hi = gates - (NSEC - k); // keep room for the remaining boundaries
        let mut best_i = prev + 1;
        let mut best_d = f32::MAX;
        for (i, &c) in cum.iter().enumerate().take(hi + 1).skip(prev + 1) {
            let d = (c - target).abs();
            if d < best_d {
                best_d = d;
                best_i = i;
            }
        }
        b[k] = best_i as u32;
        prev = best_i;
    }
    Some((b, cum, true))
}

impl SectorState {
    fn sector_len(&self, s: usize) -> f32 {
        let end = if s + 1 < NSEC { self.bounds[s + 1] as usize } else { self.gates };
        (self.cum[end] - self.cum[self.bounds[s] as usize]).max(0.001)
    }

    /// Reference time of a sector: the first completed time, otherwise a guess from its length.
    fn ref_sec(&self, s: usize) -> f32 {
        if self.ref_time[s] > 0.0 {
            self.ref_time[s]
        } else if self.gate_centers.len() == self.gates {
            (self.sector_len(s) / DEFAULT_SPEED).max(2.0)
        } else {
            FALLBACK_REF_SEC
        }
    }

    /// Points left after `t` seconds in sector `s`.
    fn score(&self, s: usize, t: f32) -> f32 {
        if !t.is_finite() {
            return 0.0;
        }
        (POOL * (1.0 - t / (ZF * self.ref_sec(s)))).max(0.0)
    }

    fn player_score(&self, car: &CarSec, s: usize) -> Option<f32> {
        if car.best[s].is_finite() {
            Some(self.score(s, car.best[s]))
        } else {
            None
        }
    }

    /// Applies queued gate crossings in time order. Returns log lines.
    fn flush_pending(&mut self) -> Vec<String> {
        let mut out = Vec::new();
        let gates = self.gates as i32;
        let pend = std::mem::take(&mut self.pending);
        for ev in pend {
            // The bonus checkpoint (idx >= gates) is not part of the lap and must not break the chain.
            let ev_idx = match &ev {
                Ev::Skip { idx, .. } | Ev::Cross { idx, .. } => *idx as usize,
            };
            if ev_idx >= self.gates {
                continue;
            }
            match ev {
                Ev::Skip { player, idx, t } => {
                    let name = String::new();
                    let c = self.cars.entry(player).or_insert_with(|| CarSec::new(name, gates as usize));
                    c.sec_k = -1;
                    c.last_idx = idx as i32;
                    c.last_idx_t = t;
                }
                Ev::Cross { player, name, idx, t, at } => {
                    let log_name = name.clone();
                    let idx_i = idx as i32;
                    let boundary = self.bounds.iter().position(|&b| b == idx);
                    let mut completed: Option<(usize, f32)> = None;
                    {
                        let c = self.cars.entry(player).or_insert_with(|| CarSec::new(name, gates as usize));
                        let in_order = c.last_idx < 0 || idx_i == (c.last_idx + 1) % gates;
                        if in_order && c.last_idx >= 0 {
                            let d = t - c.last_idx_t;
                            if d > 0.0 {
                                if let Some(slot) = c.seg_dur.get_mut(c.last_idx as usize) {
                                    *slot = d;
                                }
                            }
                        }
                        if !in_order {
                            c.sec_k = -1;
                        }
                        if let Some(k) = boundary {
                            let prev_k = (k + NSEC - 1) % NSEC;
                            if in_order && c.sec_k == prev_k as i32 {
                                let dt = t - c.sec_t0;
                                if dt.is_finite() && dt >= MIN_SECTOR_SEC {
                                    if dt < c.best[prev_k] {
                                        c.best[prev_k] = dt;
                                    }
                                    completed = Some((prev_k, dt));
                                }
                            }
                            c.sec_k = k as i32;
                            c.sec_t0 = t;
                        }
                        c.last_idx = idx_i;
                        c.last_idx_t = t;
                    }
                    if let Some((s, dt)) = completed {
                        let first = self.ref_time[s] <= 0.0;
                        if first {
                            self.ref_time[s] = dt;
                        }
                        if self.log_budget > 0 {
                            self.log_budget -= 1;
                            let best = self.cars.get(&player).map(|c| c.best[s]).unwrap_or(dt);
                            out.push(format!(
                                "[Sector] car={} S{} time={:.3} score={:.0} best={:.3}{}{}",
                                log_name,
                                s + 1,
                                dt,
                                self.score(s, dt),
                                best,
                                if dt <= best { " NEW_BEST" } else { "" },
                                if first { " (reference time set)" } else { "" }
                            ));
                        }
                    }
                    if let (Some(txt), true) = (at, self.log_budget > 0) {
                        if let Some(&(gx, gz)) = self.gate_centers.get(idx as usize) {
                            self.log_budget -= 1;
                            out.push(format!(
                                "[Sector] cross car={} idx={} t={:.3} {} gate_centre=({:.1},{:.1})",
                                log_name, idx, t, txt, gx, gz
                            ));
                        }
                    }
                }
            }
        }
        out
    }

    /// Ranks every sector and the whole field. `roster` = (player, CpEntry, stock position).
    fn recompute(&mut self, roster: &[(usize, usize, u32)]) {
        let mut totals: HashMap<usize, f32> = HashMap::new();
        for s in 0..NSEC {
            let mut v: Vec<(usize, f32)> = roster
                .iter()
                .filter_map(|&(pl, _, _)| self.cars.get(&pl).map(|c| (pl, c.best[s])))
                .filter(|&(_, t)| t.is_finite())
                .collect();
            v.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal));
            for &(pl, t) in &v {
                *totals.entry(pl).or_insert(0.0) += self.score(s, t);
            }
            self.sec_rank[s] = v;
        }
        let mut list: Vec<(Standing, u32)> = roster
            .iter()
            .map(|&(pl, _, stock)| {
                let c = self.cars.get(&pl);
                (
                    Standing {
                        player: pl,
                        total: totals.get(&pl).copied().unwrap_or(0.0),
                        nsec: c.map(|c| c.nsec()).unwrap_or(0),
                        tsum: c.map(|c| c.tsum()).unwrap_or(0.0),
                    },
                    stock,
                )
            })
            .collect();
        list.sort_by(|a, b| {
            b.0.total
                .partial_cmp(&a.0.total)
                .unwrap_or(std::cmp::Ordering::Equal)
                .then(b.0.nsec.cmp(&a.0.nsec))
                .then(a.0.tsum.partial_cmp(&b.0.tsum).unwrap_or(std::cmp::Ordering::Equal))
                .then(a.1.cmp(&b.1))
        });
        self.standings = list.into_iter().map(|(s, _)| s).collect();
    }
}

/// `GameApp::TriggerEvent` hook feed: type 1 = gate `idx` crossed, type 2 = the car skipped a gate (the type 1 event
/// of the same crossing was already reported and must not count).
pub(crate) unsafe fn on_event(ev: u32, player: usize, idx: u32, t: f32) {
    if !active() {
        return;
    }
    let Ok(mut st) = lock().lock() else { return };
    if st.race == 0 || !st.ready {
        return;
    }
    match ev {
        1 => {
            let at = if st.bounds.contains(&idx) && st.log_budget > 0 { car_pos_text(player) } else { None };
            let name = read_player_name(player);
            st.pending.push(Ev::Cross { player, name, idx, t, at });
        }
        2 => {
            let pos = st
                .pending
                .iter()
                .rposition(|e| matches!(e, Ev::Cross { player: p, idx: i, .. } if *p == player && *i == idx));
            if let Some(pos) = pos {
                st.pending.remove(pos);
            }
            st.pending.push(Ev::Skip { player, idx, t });
        }
        _ => {}
    }
}

/// Once per frame (HUD draw): (re)initialises the state for a new race or a restart.
pub(crate) unsafe fn tick(race: usize) {
    if !active() || race < 0x10000 || CURRENT_RACE_PTR.load(Ordering::Relaxed) != race {
        return;
    }
    let Some(cp_mgr) = safe_read_u32(race + 0x6FC).map(|v| v as usize) else { return };
    if cp_mgr < 0x10000 {
        return;
    }
    let Some(elapsed) = safe_read_f32(cp_mgr + 0x04) else { return };
    if !elapsed.is_finite() {
        return;
    }

    // The race length is the stock RACE LENGTH setting: `Race+0x910` is left alone. (`Race+0x90C` must not be
    // touched either: the engine keeps the previous remaining time there and fires "N MINUTES LEFT" when it
    // sees the 180/120/60 s thresholds crossed, so rewriting it every frame repeated the message forever.)
    let mins = safe_read_u32(race + 0x910).unwrap_or(0);
    let mut lines: Vec<String> = Vec::new();
    {
        let Ok(mut st) = lock().lock() else { return };
        if st.race != race || elapsed + 1.0 < st.last_elapsed {
            let new_race = st.race != race;
            st.race = race;
            st.cars.clear();
            st.pending.clear();
            st.standings.clear();
            for r in st.sec_rank.iter_mut() {
                r.clear();
            }
            st.ref_time = [0.0; NSEC];
            st.log_budget = MAX_LOG_LINES;
            let ncp = safe_read_u32(cp_mgr + 0x1C).unwrap_or(0) as usize;
            let gates = ncp.saturating_sub(1);
            let ends = read_gate_ends(cp_mgr, ncp);
            let centers: Vec<(f32, f32)> =
                ends.iter().map(|e| ((e[0] + e[2]) * 0.5, (e[1] + e[3]) * 0.5)).collect();
            match split_bounds(&centers, gates) {
                Some((b, cum, geo)) => {
                    st.bounds = b;
                    st.gates = gates;
                    st.cum = cum;
                    st.ready = true;
                    lines.push(format!(
                        "[Sector] init race=0x{:08X} ncp={} gates={} bounds={:?} geometry={} minutes={} restart={}",
                        race, ncp, gates, b, geo, mins, !new_race
                    ));
                }
                None => {
                    st.ready = false;
                    lines.push(format!(
                        "[Sector] init race=0x{:08X} ncp={} gates={}: too few gates for {} sectors, mode inactive",
                        race, ncp, gates, NSEC
                    ));
                }
            }
            if new_race {
                for (i, e) in ends.iter().enumerate() {
                    lines.push(format!(
                        "[Sector] gate {} A=({:.1},{:.1}) B=({:.1},{:.1}) cum={:.1}",
                        i,
                        e[0],
                        e[1],
                        e[2],
                        e[3],
                        st.cum.get(i).copied().unwrap_or(0.0)
                    ));
                }
                // Minimap red dots of gates 1..ncp-2 for the S/M/L minimap (needed to draw the boundaries there).
                for (s, name) in ["S", "M", "L"].iter().enumerate() {
                    let base = race + 0x994 + s * 0x100;
                    if ncp >= 2 && ncp <= 32 && IsBadReadPtr(base as *const c_void, ncp * 8) == 0 {
                        let mut txt = String::new();
                        for i in 0..(ncp - 1) {
                            let x = *((base + i * 8) as *const i32);
                            let y = *((base + i * 8 + 4) as *const i32);
                            txt.push_str(&format!(" {}:({},{})", i, x, y));
                        }
                        lines.push(format!("[Sector] minimap dots {}:{}", name, txt));
                    }
                }
            }
            st.gate_centers = centers;
        }
        st.last_elapsed = elapsed;
    }
    for l in lines {
        log_debug(&l);
    }
}

/// Runs right after `CheckpointMgr::UpdatePositions`: applies queued gate crossings, ranks the field and writes the
/// sector classification over the stock positions (`[CpEntry + 0xA4]`); finished cars get their summed best sector
/// time as result time (`[CpEntry + 0x0C]`).
pub(crate) unsafe fn after_update_positions(cp_mgr: usize) {
    if cp_mgr < 0x10000 || !active() {
        return;
    }
    let Ok(mut guard) = lock().lock() else { return };
    let st: &mut SectorState = &mut guard;
    if st.race == 0 || !st.ready {
        return;
    }
    let Some(count) = safe_read_u32(cp_mgr + 0x0C) else { return };
    let Some(arr) = safe_read_u32(cp_mgr + 0x14).map(|v| v as usize) else { return };
    if arr < 0x10000 {
        return;
    }
    let count = (count as usize).min(32);

    let mut roster: Vec<(usize, usize, u32)> = Vec::with_capacity(count);
    for i in 0..count {
        let Some(entry) = safe_read_u32(arr + i * 4).map(|v| v as usize) else { continue };
        if entry < 0x10000 || IsBadReadPtr(entry as *const c_void, 0xB0) != 0 {
            continue;
        }
        let Some(car) = safe_read_u32(entry).map(|v| v as usize) else { continue };
        if car < 0x10000 {
            continue;
        }
        let Some(pl) = safe_read_u32(car + 0x0C).map(|v| v as usize) else { continue };
        if pl < 0x10000 {
            continue;
        }
        let stock = safe_read_u32(entry + 0xA4).unwrap_or(99);
        roster.push((pl, entry, stock));
    }
    let gates = st.gates;
    for &(pl, _, _) in &roster {
        let named = st.cars.get(&pl).map(|c| !c.name.is_empty()).unwrap_or(false);
        if !named {
            let name = read_player_name(pl);
            match st.cars.get_mut(&pl) {
                Some(c) => c.name = name,
                None => {
                    st.cars.insert(pl, CarSec::new(name, gates));
                }
            }
        }
    }

    let mut lines = st.flush_pending();
    st.recompute(&roster);

    for (i, s) in st.standings.iter().enumerate() {
        if let Some(&(_, entry, _)) = roster.iter().find(|r| r.0 == s.player) {
            *((entry + 0xA4) as *mut u32) = (i + 1) as u32;
            if *((entry + 0xA8) as *const u8) != 0 && s.nsec > 0 {
                *((entry + 0x0C) as *mut f32) = s.tsum;
            }
        }
    }

    if !lines.is_empty() && st.log_budget > 0 {
        st.log_budget -= 1;
        let top: Vec<String> = st
            .standings
            .iter()
            .take(8)
            .enumerate()
            .map(|(i, s)| {
                let name = st.cars.get(&s.player).map(|c| c.name.as_str()).unwrap_or("?");
                format!("{}.{} {:.0}p/{}s", i + 1, short_name(name), s.total, s.nsec)
            })
            .collect();
        lines.push(format!("[Sector] standings: {}", top.join(" | ")));
    }
    drop(guard);
    for l in lines {
        log_debug(&l);
    }
}

// --- HUD -------------------------------------------------------------------------------------------------------

const COL_BOX: u32 = 0xC022_2630;
const COL_OWN: u32 = 0xE02E_9E2E;
const COL_LOST: u32 = 0xE0A8_2828;
const COL_CUR: u32 = 0xFFFF_D619;

/// `GameApp` font slots (see the loader at 0x436D93): white `font_laptimes75white`, green `font_laptimes75green`,
/// red `font_menu_hilite` (fallback). Every font has one colour baked into its texture.
pub(crate) const APP_FONT_WHITE: usize = 0x50360;
pub(crate) const APP_FONT_GREEN: usize = 0x50368;
const APP_FONT_RED: usize = 0x5037C;
/// White `font_menu_normal` (the big menu font), used for the falling points.
const APP_FONT_MENU: usize = 0x50374;

/// Width of the falling-points bar (virtual units); its height follows the big font.
const STAKE_BAR_W: f32 = 320.0;
/// Standings list: gap below the minimap's bottom edge, and the distance from the top of the screen used when the
/// minimap position is unknown.
pub(crate) const LIST_GAP: f32 = 34.0;
pub(crate) const LIST_TOP: f32 = 300.0;

#[derive(Default)]
struct Panel {
    scores: [Option<f32>; NSEC],
    /// Place of the player in every sector by best time (0 = no time yet).
    places: [usize; NSEC],
    cur_k: usize,
    progress: f32,
    stake: Option<f32>,
    owner_name: String,
    owner_score: Option<f32>,
    rows: Vec<(usize, String, f32, bool)>,
    my_pos: usize,
    n: usize,
    /// Share of the pool still at stake (0..1), drives the colour of the number and the shrinking bar.
    stake_frac: f32,
    /// Sector end markers for the minimap: (number of the sector that ends there, gate index).
    markers: Vec<(usize, usize)>,
}

// --- Minimap geometry ------------------------------------------------------------------------------------------
// `Minimap::DrawMap` (0x41B340, called at 0x458C55) draws the red checkpoint dots at
// `Race+0x994 + size*0x100 + gate*8` (int x, int y) plus the minimap origin it receives as arguments. The hook in
// lib.rs reports size and origin here every frame the minimap is drawn.

static MM_SIZE: AtomicUsize = AtomicUsize::new(0);
static MM_ORIGIN_X: AtomicI32 = AtomicI32::new(0);
static MM_ORIGIN_Y: AtomicI32 = AtomicI32::new(0);
static MM_STAMP: AtomicUsize = AtomicUsize::new(0);
static MM_LOGGED: AtomicI32 = AtomicI32::new(0);

pub(crate) fn note_minimap(size: usize, x: i32, y: i32) {
    MM_SIZE.store(size, Ordering::Relaxed);
    MM_ORIGIN_X.store(x, Ordering::Relaxed);
    MM_ORIGIN_Y.store(y, Ordering::Relaxed);
    MM_STAMP.store(unsafe { GetTickCount() } as usize, Ordering::Relaxed);
}

/// Bottom edge (virtual 2D units, y up) of the minimap, or `None` when it was not drawn recently. `DrawMap` receives
/// the bottom-left corner of the minimap as its origin (log 2026-12-07: size L, origin y = 859 on a 1080 high screen).
pub(crate) fn minimap_bottom() -> Option<i32> {
    let age = unsafe { GetTickCount() }.wrapping_sub(MM_STAMP.load(Ordering::Relaxed) as u32);
    if age > 500 {
        return None;
    }
    Some(MM_ORIGIN_Y.load(Ordering::Relaxed))
}

/// Position (virtual 2D units, y up) of the minimap dot of `gate`, or `None` when the minimap was not drawn recently.
unsafe fn minimap_dot(race: usize, gate: usize) -> Option<(i32, i32)> {
    let age = GetTickCount().wrapping_sub(MM_STAMP.load(Ordering::Relaxed) as u32);
    let size = MM_SIZE.load(Ordering::Relaxed);
    if age > 500 || size > 2 || gate >= 32 {
        return None;
    }
    let addr = race + 0x994 + size * 0x100 + gate * 8;
    if IsBadReadPtr(addr as *const c_void, 8) != 0 {
        return None;
    }
    let x = *(addr as *const i32);
    let y = *((addr + 4) as *const i32);
    if x == 0 && y == 0 {
        return None;
    }
    let vx = x + MM_ORIGIN_X.load(Ordering::Relaxed);
    // MIRROR: the map is drawn mirrored; the dot (a sprite whose centre is dot + 3) moves to the mirrored place.
    let vx = if mirror::map_flipped() { (mirror::map_flip_x(vx as f32 + 3.0) - 3.0).round() as i32 } else { vx };
    Some((vx, y + MM_ORIGIN_Y.load(Ordering::Relaxed)))
}

fn build_panel(st: &SectorState, p1: usize, now: f32) -> Option<Panel> {
    let me = st.cars.get(&p1)?;
    let mut pn = Panel { n: st.standings.len(), ..Default::default() };
    for s in 0..NSEC {
        pn.scores[s] = st.player_score(me, s);
        pn.places[s] = st.sec_rank[s].iter().position(|&(pl, _)| pl == p1).map(|r| r + 1).unwrap_or(0);
    }
    if let Some(i) = st.standings.iter().position(|s| s.player == p1) {
        pn.my_pos = i + 1;
    }

    // Position of the arrow: gates give exact steps, the time since the last gate interpolates inside the segment.
    if me.last_idx >= 0 && (me.last_idx as usize) < st.gates {
        let li = me.last_idx as usize;
        let k = st.bounds.iter().rposition(|&b| b as usize <= li).unwrap_or(0);
        let slen = st.sector_len(k);
        let seg_len = (st.cum[li + 1] - st.cum[li]).max(0.001);
        let seg_expected = if me.seg_dur[li] > 0.0 {
            me.seg_dur[li]
        } else {
            (st.ref_sec(k) * seg_len / slen).max(0.5)
        };
        let frac = ((now - me.last_idx_t) / seg_expected).clamp(0.0, 0.95);
        pn.cur_k = k;
        pn.progress = ((st.cum[li] - st.cum[st.bounds[k] as usize] + frac * seg_len) / slen).clamp(0.0, 0.999);
    }
    if me.sec_k >= 0 {
        pn.stake = Some(st.score(me.sec_k as usize, now - me.sec_t0));
    }
    pn.stake_frac = pn.stake.map(|v| (v / POOL).clamp(0.0, 1.0)).unwrap_or(0.0);
    // Sector ends on the minimap: the end of sector `k` is boundary gate `bounds[k]` (k = 1..NSEC-1); gate 0 (the
    // finish line) has no minimap dot (its table entry is empty).
    for k in 1..NSEC {
        let b = st.bounds[k] as usize;
        if b >= 1 && b < st.gates {
            pn.markers.push((k, b));
        }
    }
    if let Some(&(opl, ot)) = st.sec_rank[pn.cur_k].first() {
        pn.owner_name = st.cars.get(&opl).map(|c| short_name(&c.name)).unwrap_or_default();
        pn.owner_score = Some(st.score(pn.cur_k, ot));
    }

    // Standings: the first rows plus the player's row.
    let max_rows = 6;
    for (i, s) in st.standings.iter().enumerate() {
        let is_me = s.player == p1;
        if i < max_rows || is_me {
            let name = st.cars.get(&s.player).map(|c| short_name(&c.name)).unwrap_or_default();
            pn.rows.push((i + 1, name, s.total, is_me));
        }
    }
    Some(pn)
}

#[derive(Clone, Copy)]
pub(crate) struct Quad {
    pub(crate) x0: f32,
    pub(crate) y0: f32,
    pub(crate) x1: f32,
    pub(crate) y1: f32,
    pub(crate) argb: u32,
}

/// Draws coloured triangles (screen pixels, y down) with alpha blending and restores the D3D7 state afterwards.
pub(crate) unsafe fn draw_tris(renderer: usize, verts: &[D3dTlVertex]) {
    draw_layer(renderer,verts,false);
}

pub(crate) unsafe fn draw_layer(renderer:usize,verts:&[D3dTlVertex],depth:bool) -> Option<i32> {
    if verts.is_empty() || renderer < 0x10000 {
        return None;
    }
    let dev = safe_read_u32(renderer + 0xF0)? as usize;
    if dev < 0x10000 {
        return None;
    }
    let vt = safe_read_u32(dev)? as usize;
    if vt < 0x10000 {
        return None;
    }
    let set_rs: D3dSetRenderStateFn = std::mem::transmute(*((vt + 0x50) as *const usize));
    let get_rs: D3dGetRenderStateFn = std::mem::transmute(*((vt + 0x54) as *const usize));
    let draw_prim: D3dDrawPrimitiveFn = std::mem::transmute(*((vt + 0x64) as *const usize));
    let set_tex: D3dSetTextureFn = std::mem::transmute(*((vt + 0x8C) as *const usize));
    let set_tss: D3dSetTssFn = std::mem::transmute(*((vt + 0x94) as *const usize));
    let get_tss: D3dGetTssFn = std::mem::transmute(*((vt + 0x90) as *const usize));

    const RS_LIST: [(u32, u32); 9] = [
        (7, 0),   // ZENABLE = FALSE
        (14, 0),  // ZWRITEENABLE = FALSE
        (15, 0),  // ALPHATESTENABLE = FALSE
        (19, 5),  // SRCBLEND = SRCALPHA
        (20, 6),  // DESTBLEND = INVSRCALPHA
        (22, 1),  // CULLMODE = NONE
        (27, 1),  // ALPHABLENDENABLE = TRUE
        (28, 0),  // FOGENABLE = FALSE
        (137, 0), // LIGHTING = FALSE
    ];
    const TSS_LIST: [(u32, u32); 4] = [
        (1, 3), // COLOROP = SELECTARG2
        (3, 0), // COLORARG2 = DIFFUSE
        (4, 3), // ALPHAOP = SELECTARG2
        (6, 0), // ALPHAARG2 = DIFFUSE
    ];
    let mut saved_rs = [0u32; 9];
    for (i, &(st, v)) in RS_LIST.iter().enumerate() {
        get_rs(dev, st, &mut saved_rs[i]);
        set_rs(dev, st, if st==7 && depth {1} else {v});
    }
    let mut saved_tss = [0u32; 4];
    for (i, &(st, v)) in TSS_LIST.iter().enumerate() {
        get_tss(dev, 0, st, &mut saved_tss[i]);
        set_tss(dev, 0, st, v);
    }
    let cached_tex = safe_read_u32(renderer + 0x25C).unwrap_or(0) as usize;
    set_tex(dev, 0, 0);
    // D3DPT_TRIANGLELIST = 4, D3DFVF_XYZRHW | D3DFVF_DIFFUSE = 0x44
    let hr=draw_prim(dev, 4, 0x44, verts.as_ptr() as *const c_void, verts.len() as u32, 0);
    set_tex(dev, 0, cached_tex);
    for (i, &(st, _)) in TSS_LIST.iter().enumerate() {
        set_tss(dev, 0, st, saved_tss[i]);
    }
    for (i, &(st, _)) in RS_LIST.iter().enumerate() {
        set_rs(dev, st, saved_rs[i]);
    }
    Some(hr)
}

pub(crate) fn push_quad(v: &mut Vec<D3dTlVertex>, q: Quad) {
    let p = |x: f32, y: f32| D3dTlVertex { x, y, z: 0.0, rhw: 1.0, color: q.argb };
    v.push(p(q.x0, q.y0));
    v.push(p(q.x1, q.y0));
    v.push(p(q.x1, q.y1));
    v.push(p(q.x0, q.y0));
    v.push(p(q.x1, q.y1));
    v.push(p(q.x0, q.y1));
}

const VA_FONT_LAYOUT: usize = 0x0047_9F60;
/// `Font::Layout(this, &mut text_ptr, &mut x, &mut y) -> glyph count` (`ret 0xC`): the routine `Font::DrawText` uses to
/// place glyphs. It fills the global arrays x `0x516E84`, y `0x516DBC`, width `0x516B64`, height `0x516F4C`.
type FontLayoutFn = unsafe extern "fastcall" fn(usize, usize, *mut *const u8, *mut i32, *mut i32) -> i32;

/// Width and height in virtual units of `s` drawn with `font`, measured with the engine's own glyph layout. The text is
/// drawn from its bottom-left corner upwards (y of `Font::DrawText` is the bottom of the glyph cells).
pub(crate) unsafe fn text_extent(font: usize, s: &str) -> (i32, i32) {
    let Ok(c) = CString::new(s) else { return (0, 0) };
    let bytes = c.as_bytes_with_nul();
    let mut p: *const u8 = bytes.as_ptr();
    let (mut x, mut y) = (0i32, 0i32);
    let layout: FontLayoutFn = std::mem::transmute(VA_FONT_LAYOUT);
    let n = layout(font, 0, &mut p, &mut x, &mut y);
    if n <= 0 || n > 0x32 {
        return (0, 0);
    }
    let xs = 0x0051_6E84usize as *const i32;
    let ws = 0x0051_6B64usize as *const i32;
    let hs = 0x0051_6F4Cusize as *const i32;
    let (mut min_x, mut max_x, mut max_h) = (i32::MAX, i32::MIN, 0i32);
    for i in 0..n as usize {
        let gx = *xs.add(i);
        min_x = min_x.min(gx);
        max_x = max_x.max(gx + *ws.add(i));
        max_h = max_h.max(*hs.add(i));
    }
    ((max_x - min_x).max(0), max_h)
}

/// A valid font pointer from `GameApp`, falling back to the red menu font.
pub(crate) unsafe fn app_font(app: usize, slot: usize) -> usize {
    for off in [slot, APP_FONT_RED] {
        if let Some(f) = safe_read_u32(app + off).map(|v| v as usize) {
            if f >= 0x10000 {
                return f;
            }
        }
    }
    0
}

/// HUD in the style of ProStreet's Sector Shootout. Top centre: four boxes with the player's sector scores (green =
/// he owns the sector, red = somebody else does), his place in each sector as a digit with a dot in the top-left
/// corner, an arrow that follows his position, the best result of the current sector and the falling points as a wide
/// bar with the number in its middle. Left, under the minimap: the standings on a dark backing (own row green).
/// Yellow rings with `S1`..`S3` mark the sector ends on the minimap.
///
/// All vertical positions come from the real glyph height of the fonts (`text_extent`): the engine draws text from the
/// bottom of the glyph cell upwards, so a text is centred in a box with `y = box_bottom + (box_h - glyph_h) / 2`.
pub(crate) unsafe fn draw_panel(renderer: usize) {
    if !active() || renderer < 0x10000 {
        return;
    }
    let Some(race) = safe_read_u32(0x004E_9804).map(|v| v as usize) else { return };
    let Some(app) = safe_read_u32(0x004E_827C).map(|v| v as usize) else { return };
    if app < 0x10000 || race < 0x10000 {
        return;
    }
    let white = app_font(app, APP_FONT_WHITE);
    let green = app_font(app, APP_FONT_GREEN);
    let big_white = app_font(app, APP_FONT_MENU);
    if white == 0 || green == 0 || big_white == 0 {
        return;
    }
    let p1 = PLAYER1_OBJ.load(Ordering::Relaxed);
    let Some(cp_mgr) = safe_read_u32(race + 0x6FC).map(|v| v as usize) else { return };
    if cp_mgr < 0x10000 {
        return;
    }
    let Some(now) = safe_read_f32(cp_mgr + 0x04) else { return };

    let pn = {
        let Ok(st) = lock().try_lock() else { return };
        if st.race == 0 || st.race != race || !st.ready || p1 == 0 {
            return;
        }
        match build_panel(&st, p1, now) {
            Some(p) => p,
            None => return,
        }
    };

    let rw = *((renderer + 0x0C) as *const i32) as f32;
    let rh = *((renderer + 0x10) as *const i32) as f32;
    let s = current_ui_scale();
    let vw = rw / s;
    let vh = rh / s;

    // Real glyph heights (virtual units) of the two fonts; sane fallbacks if the measurement fails.
    let h_small = {
        let h = text_extent(white, "0").1 as f32;
        if h >= 6.0 && h <= 64.0 { h } else { 16.0 }
    };
    let h_big = {
        let h = text_extent(big_white, "0").1 as f32;
        if h >= 6.0 && h <= 96.0 { h } else { 28.0 }
    };
    if MM_LOGGED.load(Ordering::Relaxed) < 2 {
        let (w574, _) = text_extent(white, "574");
        let (w659, _) = text_extent(big_white, "659");
        log_debug(&format!(
            "[Sector] font metrics: small h={} width(\"574\")={}, big h={} width(\"659\")={}, ui scale={:.2}",
            h_small, w574, h_big, w659, s
        ));
        MM_LOGGED.fetch_add(2, Ordering::Relaxed);
    }

    // Layout in virtual units (y grows upwards, like the game's 2D layer), measured from the top of the screen.
    let box_w = 100.0f32;
    let box_h = h_small + 12.0;
    let gap = 3.0f32;
    let bar_w = NSEC as f32 * box_w + (NSEC as f32 - 1.0) * gap;
    let left = ((vw - bar_w) * 0.5).floor();
    let top = vh - 4.0;
    let bottom = top - box_h;
    let mid = left + bar_w * 0.5;

    // Pixel conversion (the D3D layer works top-down in real pixels).
    let px = |x: f32| x * s;
    let py = |y: f32| rh - y * s;
    let mut verts: Vec<D3dTlVertex> = Vec::with_capacity(128);
    for k in 0..NSEC {
        let x0 = left + k as f32 * (box_w + gap);
        let colour = match (pn.scores[k], pn.places[k]) {
            (Some(_), 1) => COL_OWN,
            (Some(_), _) => COL_LOST,
            _ => COL_BOX,
        };
        push_quad(&mut verts, Quad { x0: px(x0), y0: py(top), x1: px(x0 + box_w), y1: py(bottom), argb: colour });
        if k == pn.cur_k {
            // Yellow underline marks the sector the player is driving.
            push_quad(&mut verts, Quad { x0: px(x0), y0: py(bottom + 2.0), x1: px(x0 + box_w), y1: py(bottom), argb: COL_CUR });
        }
    }
    // Arrow under the bar, following the player's progress.
    let ax = left + pn.cur_k as f32 * (box_w + gap) + pn.progress * box_w;
    let ay_apex = bottom - 2.0;
    let tri = |x: f32, y: f32| D3dTlVertex { x: px(x), y: py(y), z: 0.0, rhw: 1.0, color: COL_CUR };
    verts.push(tri(ax, ay_apex));
    verts.push(tri(ax + 6.0, ay_apex - 10.0));
    verts.push(tri(ax - 6.0, ay_apex - 10.0));

    // Best result of the current sector sits right under the arrow, the falling-points bar under it.
    let best_y = bottom - 16.0 - h_small;
    let sb_h = (h_big + 8.0).max(26.0);
    let sb_top = best_y - 6.0;
    let sb_bot = sb_top - sb_h;
    let sb_x0 = mid - STAKE_BAR_W * 0.5;
    push_quad(&mut verts, Quad { x0: px(sb_x0 - 1.0), y0: py(sb_top + 1.0), x1: px(sb_x0 + STAKE_BAR_W + 1.0), y1: py(sb_bot - 1.0), argb: 0xD010_1018 });
    let fill = STAKE_BAR_W * pn.stake_frac;
    if fill >= 1.0 {
        let colour = if pn.stake_frac > 0.6 {
            0xFF30_C040
        } else if pn.stake_frac > 0.3 {
            0xFFE8_B020
        } else {
            0xFFE0_2828
        };
        push_quad(&mut verts, Quad { x0: px(sb_x0), y0: py(sb_top), x1: px(sb_x0 + fill), y1: py(sb_bot), argb: colour });
    }

    // Sector ends on the minimap: a yellow ring around the checkpoint dot (centre = dot + 3, like the car arrows).
    let mut marker_px: Vec<(usize, i32, i32)> = Vec::with_capacity(NSEC);
    for &(k, gate) in &pn.markers {
        if let Some((mx, my)) = minimap_dot(race, gate) {
            marker_px.push((k, mx, my));
        }
    }
    for &(_, mx, my) in &marker_px {
        let cx = (mx as f32 + 3.0) * s;
        let cy = rh - (my as f32 + 3.0) * s;
        let r = 9.0 * s;
        let t = 2.0 * s;
        push_quad(&mut verts, Quad { x0: cx - r - 1.0, y0: cy - r - 1.0, x1: cx + r + 1.0, y1: cy + r + 1.0, argb: 0x6000_0000 });
        push_quad(&mut verts, Quad { x0: cx - r, y0: cy - r, x1: cx + r, y1: cy - r + t, argb: COL_CUR });
        push_quad(&mut verts, Quad { x0: cx - r, y0: cy + r - t, x1: cx + r, y1: cy + r, argb: COL_CUR });
        push_quad(&mut verts, Quad { x0: cx - r, y0: cy - r, x1: cx - r + t, y1: cy + r, argb: COL_CUR });
        push_quad(&mut verts, Quad { x0: cx + r - t, y0: cy - r, x1: cx + r, y1: cy + r, argb: COL_CUR });
    }

    // Standings (left): the backing starts LIST_GAP under the minimap's bottom edge (the origin passed to
    // `Minimap::DrawMap`), the text rows are placed inside it from the real glyph height.
    let list_x = 12.0f32;
    let list_w = 190.0f32;
    let pad = 6.0f32;
    let row_h = h_small + 3.0;
    let list_top = match minimap_bottom() {
        Some(oy) if (oy as f32) > vh * 0.3 && (oy as f32) <= vh => oy as f32 - LIST_GAP,
        _ => vh - LIST_TOP,
    };
    let n_lines = 1 + pn.rows.len();
    let list_bottom = list_top - pad * 2.0 - n_lines as f32 * row_h + 3.0;
    push_quad(&mut verts, Quad {
        x0: px(list_x - pad),
        y0: py(list_top),
        x1: px(list_x + list_w + pad),
        y1: py(list_bottom),
        argb: 0xA010_1018,
    });
    draw_tris(renderer, &verts);

    let draw_txt: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    let text = |font: usize, x: f32, y: f32, msg: &str| {
        if let Ok(c) = CString::new(msg) {
            draw_txt(font, 0, renderer, x.round() as i32, y.round() as i32, c.as_ptr());
        }
    };
    let centred_x = |font: usize, cx: f32, y: f32, msg: &str| {
        let w = text_extent(font, msg).0 as f32;
        text(font, cx - w * 0.5, y, msg)
    };

    // Boxes: score centred in both directions, place (digit + dot) in the top-left corner.
    for k in 0..NSEC {
        let x0 = left + k as f32 * (box_w + gap);
        let score = match pn.scores[k] {
            Some(v) => format!("{:.0}", v),
            None => "---".to_string(),
        };
        centred_x(white, x0 + box_w * 0.5, bottom + (box_h - h_small) * 0.5, &score);
        if pn.places[k] > 0 {
            text(white, x0 + 5.0, top - h_small - 1.0, &format!("{}.", pn.places[k]));
        }
    }
    // Best result of the current sector, then the falling points centred in their bar.
    if let (Some(os), false) = (pn.owner_score, pn.owner_name.is_empty()) {
        centred_x(white, mid, best_y, &format!("S{} BEST  {}  {:.0}", pn.cur_k + 1, pn.owner_name, os));
    }
    let stake = match pn.stake {
        Some(v) => format!("{:.0}", v),
        None => "---".to_string(),
    };
    centred_x(big_white, mid, sb_bot + (sb_h - h_big) * 0.5, &stake);
    // Names of the sector ends next to the minimap markers, centred on the ring.
    for &(k, mx, my) in &marker_px {
        text(white, mx as f32 + 14.0, my as f32 + 3.0 - h_small * 0.5, &format!("S{}", k));
    }

    // Standings text: name on the left, points right-aligned; the player's row is green.
    let mut y = list_top - pad - h_small;
    text(white, list_x, y, &format!("SECTOR POINTS  P{}/{}", pn.my_pos, pn.n));
    y -= row_h;
    for (pos, name, total, me) in &pn.rows {
        let font = if *me { green } else { white };
        text(font, list_x, y, &format!("{} {}", pos, name));
        let pts = format!("{:.0}", total);
        text(font, list_x + list_w - text_extent(font, &pts).0 as f32, y, &pts);
        y -= row_h;
    }
}

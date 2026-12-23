//! TEAMS race mode: the field is split into equal teams that score together.
//!
//! * The number of teams comes from the TEAMS spinner (it replaces the RACE TYPE row while this mode is selected).
//!   Teams are equal: the number of opponents is trimmed so that `cars = teams * size`, every team has at least 2
//!   cars and the race has at least 4. All cars are of the player's class (CUP-like selection, the driver pool is
//!   topped up when needed).
//! * Every car belongs to one team (round robin over the creation order, so each team gets a mix of the selection's
//!   skill range). The team letter is put in front of the driver's name (`A DAGGER`), so it shows in RACE RESULTS.
//! * Points: the car in place `p` of `N` cars gets `N - p + 1` points (1st = N, last = 1); the score of a team is the
//!   sum of its cars. The standings are computed every frame from the stock positions.
//! * HUD: team list under the minimap (own team green), arrows on the minimap in the team colour (the player's team
//!   uses the player's colour).
//! * Results: when the engine shows RACE RESULTS (hook on its single call) the classification is regrouped: the best
//!   team first (cars of a team keep their relative order), so RACE RESULTS and PODIUM show the winning team on top.

use super::hudlist::{draw_list, ListRow};
use super::*;

pub(crate) const MODE_TEAMS: i32 = 4;

pub(crate) fn active() -> bool {
    IN_GAME_RACE_MOD.load(Ordering::Relaxed) == MODE_TEAMS
}

/// Team counts offered by the TEAMS spinner (index stored in `IN_GAME_TEAM_COUNT`).
pub(crate) const TEAM_COUNTS: [usize; 7] = [2, 3, 4, 5, 6, 7, 8];
/// Team colours (ARGB): team 0 is the player's team and uses the player's green.
const TEAM_COLORS: [u32; 8] = [
    0xFF1E_F54C, // A: player's team (green)
    0xFFFA_2838, // B: red
    0xFF38_9EFF, // C: blue
    0xFFFF_D619, // D: gold
    0xFFE0_40FF, // E: magenta
    0xFF30_E0E0, // F: cyan
    0xFFFF_9A2E, // G: orange
    0xFFF4_F7FF, // H: white
];
const TEAM_LETTERS: [char; 8] = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H'];

#[derive(Clone, Copy, Default)]
struct Row {
    team: usize,
    points: u32,
    cars: usize,
    best: u32,
}

#[derive(Default)]
struct State {
    pending: Option<(usize, usize)>,
    race: usize,
    plan: Option<(usize, usize)>,
    team_of: HashMap<usize, usize>,
    /// Live standings, best team first.
    rows: Vec<Row>,
    my_rank: usize,
    /// Player -> (original name, name with the team tag we wrote): keeps the tag from being added twice when the
    /// same Player object is assigned again.
    tagged: HashMap<usize, (String, String)>,
    /// Team names taken from the skin names (index = team number, 0 = the player's team).
    team_names: Vec<String>,
    /// RACE RESULTS are showing: the regrouped order is re-applied every frame (the engine recomputes positions).
    locked: bool,
    final_order: Vec<(usize, u32)>,
    last_elapsed: f32,
}

static STATE: OnceLock<Mutex<State>> = OnceLock::new();

/// Lock state of this module's `STATE` for the hang watchdog (`diag.rs`).
pub(crate) fn lock_status() -> &'static str {
    crate::diag::mutex_status(&STATE)
}

fn lock() -> &'static Mutex<State> {
    STATE.get_or_init(|| Mutex::new(State::default()))
}

/// Number of teams of the current race, if the mode is applied to it.
fn teams_of(s: &State) -> Option<usize> {
    s.plan.map(|(teams, _)| teams)
}

/// Trims the field to equal teams, tops the player's class up in the pool and forces the CUP selection (all cars of
/// the player's class). Returns the setup values to restore afterwards, or `None` when the mode cannot be applied.
pub(crate) unsafe fn prepare(app: usize) -> Option<SetupRestore> {
    if let Ok(mut st) = lock().lock() {
        st.pending = None;
    }
    let si = read_setup(app)?;
    let own = map_player_class(app, si.player_cls)?;
    let total_user = si.n_opp as usize + 1;
    let want = TEAM_COUNTS[(IN_GAME_TEAM_COUNT.load(Ordering::Relaxed).max(0) as usize).min(TEAM_COUNTS.len() - 1)];
    let teams = want.min(total_user / 2);
    if teams < 2 || total_user < 4 {
        log_debug(&format!("[Teams] {} cars cannot form 2+ teams of 2+, mode skipped", total_user));
        return None;
    }
    let size = total_user / teams;
    let total = size * teams;
    let n_opp = total - 1;
    let mut pool = pool_open(app)?;
    let have = pool.enabled_of(own).len();
    let mut added = 0;
    if have < n_opp {
        added = pool.add_copies(app, own, n_opp - have);
    }
    log_debug(&format!(
        "[Teams] plan: {} teams x {} cars = {} cars ({} opponents, {} requested), class {} drivers {} + {} copies",
        teams, size, total, n_opp, si.n_opp, own, have, added
    ));
    if let Ok(mut st) = lock().lock() {
        st.pending = Some((teams, size));
    }
    let restore = SetupRestore { setup: si.setup, race_type: si.race_type, n_opp: si.n_opp, player_cls: None };
    *((si.setup + 0x110) as *mut u32) = n_opp as u32;
    *((si.setup + 0x114) as *mut u32) = 0; // CUP selection: the player's class only
    Some(restore)
}

unsafe fn rename_player(player: usize, name: &str) {
    if player < 0x10000 || IsBadReadPtr((player + 0x11) as *const c_void, 16) != 0 {
        return;
    }
    let bytes = name.as_bytes();
    let n = bytes.len().min(CAR_NAME_MAX);
    let p = (player + 0x11) as *mut u8;
    for i in 0..16usize {
        *p.add(i) = if i < n { bytes[i] } else { 0 };
    }
}

unsafe fn raw_name(player: usize) -> String {
    if player < 0x10000 || IsBadReadPtr((player + 0x11) as *const c_void, 16) != 0 {
        return String::new();
    }
    let bytes = std::slice::from_raw_parts((player + 0x11) as *const u8, 16);
    let len = bytes.iter().position(|&b| b == 0).unwrap_or(16);
    String::from_utf8_lossy(&bytes[..len]).trim().to_string()
}

/// Language ids 210..221 hold the names of the 12 standard team skins (`team1`..`team12`: Solar, Killroy, ...).
const SKIN_TEXT_BASE: u32 = 210;
const STD_SKINS: u32 = 12;
/// `Lang::GetText(this = [GameApp+0x50344], id) -> const char*` (thiscall, `ret 4`).
const VA_LANG_GET: usize = 0x0046_6790;
type LangGetFn = unsafe extern "fastcall" fn(usize, usize, u32) -> *const c_char;

/// Name of a team skin as the game shows it in the TEAM row (e.g. skin 5 = `NUKEM`).
unsafe fn skin_name(app: usize, skin: u32) -> String {
    if skin < STD_SKINS {
        if let Some(lang) = safe_read_u32(app + 0x50344).map(|v| v as usize) {
            if lang >= 0x10000 {
                let get: LangGetFn = std::mem::transmute(VA_LANG_GET);
                let p = get(lang, 0, SKIN_TEXT_BASE + skin) as usize;
                if p >= 0x10000 {
                    let mut bytes: Vec<u8> = Vec::with_capacity(24);
                    for j in 0..24usize {
                        if IsBadReadPtr((p + j) as *const c_void, 1) != 0 {
                            break;
                        }
                        let b = *((p + j) as *const u8);
                        if b == 0 {
                            break;
                        }
                        bytes.push(b);
                    }
                    let s = String::from_utf8_lossy(&bytes).trim().to_ascii_uppercase();
                    if !s.is_empty() {
                        return s;
                    }
                }
            }
        }
    }
    format!("SKIN {}", skin + 1)
}

/// Three-letter tag put in front of the driver names: the first letters of the team name.
pub(crate) fn paint_index(race:usize,player:usize)->Option<usize>{
    if !active(){return None}
    let s=lock().lock().ok()?;
    if s.race!=race{return None}
    s.team_of.get(&player).copied().filter(|&t|t<TEAM_COLORS.len())
}
fn team_tag(name: &str, team: usize) -> String {
    let t: String = name.chars().filter(|c| c.is_ascii_alphanumeric()).take(3).collect();
    if t.is_empty() {
        TEAM_LETTERS[team.min(7)].to_string()
    } else {
        t
    }
}

/// All cars exist (before they are added to the race): assigns the teams, gives every team its own skin (the player's
/// team keeps the skin chosen in the TEAM row) and puts the team tag in front of the names.
pub(crate) unsafe fn on_grid(race: usize, ai: &[usize], player: usize) {
    if !active() {
        return;
    }
    let Ok(mut st) = lock().lock() else { return };
    st.race = race;
    st.team_of.clear();
    st.rows.clear();
    st.locked = false;
    st.final_order.clear();
    st.last_elapsed = 0.0;
    st.team_names.clear();
    st.plan = st.pending.take();
    let Some((teams, size)) = st.plan else { return };
    let app = safe_read_u32(0x004E_827C).map(|v| v as usize).unwrap_or(0);
    let mut room: Vec<usize> = vec![size; teams];
    room[0] = size - 1; // the player takes one place in team A
    st.team_of.insert(player, 0);
    let mut cursor = 0usize;
    for &p in ai {
        let mut t = cursor % teams;
        let mut guard = 0;
        while room[t] == 0 && guard < teams {
            cursor += 1;
            t = cursor % teams;
            guard += 1;
        }
        cursor += 1;
        if room[t] > 0 {
            room[t] -= 1;
        }
        st.team_of.insert(p, t);
    }

    // Skins: team 0 = the skin the player chose (`[Player+0x28]`), every other team gets its own standard skin.
    let human_skin = safe_read_u32(player + 0x28).unwrap_or(0);
    let mut skins: Vec<u32> = vec![human_skin];
    for s in 0..STD_SKINS {
        if skins.len() >= teams {
            break;
        }
        if s != human_skin {
            skins.push(s);
        }
    }
    let names: Vec<String> = skins.iter().map(|&s| skin_name(app, s)).collect();
    let tags: Vec<String> = names.iter().enumerate().map(|(t, n)| team_tag(n, t)).collect();

    let mut members: Vec<usize> = vec![0; teams];
    let assigned: Vec<(usize, usize)> = st.team_of.iter().map(|(&p, &t)| (p, t)).collect();
    for (p, t) in assigned {
        members[t] += 1;
        let current = raw_name(p);
        // A name we tagged earlier is replaced by its original, so the tag is never added twice.
        let base = match st.tagged.get(&p) {
            Some((orig, tag)) if *tag == current => orig.clone(),
            _ => current,
        };
        let tagged = format!("{} {}", tags[t.min(tags.len() - 1)], base);
        rename_player(p, &tagged);
        let written = raw_name(p);
        st.tagged.insert(p, (base, written));
        if p != player && IsBadReadPtr((p + 0x28) as *const c_void, 8) == 0 {
            let skin = skins[t.min(skins.len() - 1)];
            *((p + 0x28) as *mut u32) = skin;
            *((p + 0x2C) as *mut u32) = skin;
        }
    }
    log_debug(&format!(
        "[Teams] grid: {} teams, cars per team {:?}; teams {}",
        teams,
        members,
        names
            .iter()
            .zip(skins.iter())
            .map(|(n, s)| format!("{}(skin {})", n, s))
            .collect::<Vec<_>>()
            .join(" ")
    ));
    st.team_names = names;
}

fn points_for(pos: u32, total: usize) -> u32 {
    (total as u32 + 1).saturating_sub(pos.max(1))
}

/// Standings from the stock positions: (rows best team first, entry -> (team, position)).
unsafe fn compute(st: &State, cp_mgr: usize) -> (Vec<Row>, Vec<(usize, usize, u32)>) {
    let Some(n_teams) = teams_of(st) else { return (Vec::new(), Vec::new()) };
    let roster = cp_roster(cp_mgr);
    let total = roster.iter().filter(|r| r.0 != 0).count();
    let mut rows: Vec<Row> = (0..n_teams).map(|t| Row { team: t, best: 999, ..Default::default() }).collect();
    let mut cars: Vec<(usize, usize, u32)> = Vec::with_capacity(total); // (entry, team, stock position)
    for (entry, pl) in roster {
        if entry == 0 {
            continue;
        }
        let pos = safe_read_u32(entry + 0xA4).unwrap_or(99);
        let t = st.team_of.get(&pl).copied().unwrap_or(n_teams);
        if t < n_teams {
            let r = &mut rows[t];
            r.points += points_for(pos, total);
            r.cars += 1;
            r.best = r.best.min(pos);
        }
        cars.push((entry, t, pos));
    }
    rows.sort_by(|a, b| b.points.cmp(&a.points).then(a.best.cmp(&b.best)));
    (rows, cars)
}

unsafe fn regroup(rows: &[Row], cars: &[(usize, usize, u32)]) -> Vec<(usize, u32)> {
    let rank_of = |t: usize| rows.iter().position(|r| r.team == t).unwrap_or(99);
    let mut order: Vec<(usize, usize, u32)> = cars.iter().map(|&(e, t, p)| (e, rank_of(t), p)).collect();
    order.sort_by_key(|o| (o.1, o.2));
    order.iter().enumerate().map(|(i, o)| (o.0, (i + 1) as u32)).collect()
}

unsafe fn apply_order(order: &[(usize, u32)]) {
    for &(entry, pos) in order {
        if entry >= 0x10000 && IsBadReadPtr(entry as *const c_void, 0xB0) == 0 {
            *((entry + 0xA4) as *mut u32) = pos;
        }
    }
}

/// Every frame after `CheckpointMgr::UpdatePositions`: live team standings (positions stay as the engine computed
/// them) or, once RACE RESULTS are showing, the regrouped classification.
pub(crate) unsafe fn after_update_positions(cp_mgr: usize) {
    let Ok(mut guard) = lock().lock() else { return };
    let st: &mut State = &mut guard;
    if st.plan.is_none() || st.race == 0 {
        return;
    }
    let elapsed = safe_read_f32(cp_mgr + 0x04).unwrap_or(0.0);
    if elapsed.is_finite() && elapsed + 1.0 < st.last_elapsed {
        st.locked = false; // restart
        st.final_order.clear();
    }
    if elapsed.is_finite() {
        st.last_elapsed = elapsed;
    }
    if st.locked {
        apply_order(&st.final_order);
        return;
    }
    let (rows, _) = compute(st, cp_mgr);
    st.my_rank = rows.iter().position(|r| r.team == 0).map(|i| i + 1).unwrap_or(0);
    st.rows = rows;
}

/// RACE RESULTS are about to be built: regroup the classification (best team first) and keep it.
pub(crate) unsafe fn on_show_results() {
    let race = CURRENT_RACE_PTR.load(Ordering::Relaxed);
    let Ok(mut guard) = lock().lock() else { return };
    let st: &mut State = &mut guard;
    if st.plan.is_none() || st.race == 0 || st.race != race || race < 0x10000 {
        return;
    }
    let Some(cp_mgr) = safe_read_u32(race + 0x6FC).map(|v| v as usize) else { return };
    let (rows, cars) = compute(st, cp_mgr);
    if cars.is_empty() {
        return;
    }
    let order = regroup(&rows, &cars);
    apply_order(&order);
    let summary: Vec<String> = rows
        .iter()
        .map(|r| {
            format!(
                "{}={}p",
                st.team_names.get(r.team).cloned().unwrap_or_else(|| TEAM_LETTERS[r.team.min(7)].to_string()),
                r.points
            )
        })
        .collect();
    log_debug(&format!("[Teams] final: {} (results regrouped, {} cars)", summary.join(" "), order.len()));
    st.final_order = order;
    st.locked = true;
    st.rows = rows;
}

/// Podium: make sure the regrouped order is in place (the engine may have recomputed positions since).
pub(crate) unsafe fn on_podium() {
    if let Ok(st) = lock().lock() {
        if st.locked {
            apply_order(&st.final_order);
        }
    }
}

/// Per minimap arrow (same order as `[CheckpointMgr+0x14]`): the team colour; the player's own arrow keeps its colour.
pub(crate) unsafe fn arrow_colors(cp_mgr: usize) -> Vec<Option<u32>> {
    let Ok(st) = lock().try_lock() else { return Vec::new() };
    if st.plan.is_none() {
        return Vec::new();
    }
    let p1 = PLAYER1_OBJ.load(Ordering::Relaxed);
    cp_roster(cp_mgr)
        .into_iter()
        .map(|(entry, pl)| {
            if entry == 0 || pl == p1 {
                return None;
            }
            st.team_of.get(&pl).map(|&t| TEAM_COLORS[t.min(7)])
        })
        .collect()
}

pub(crate) unsafe fn draw_panel(renderer: usize) {
    if !active() {
        return;
    }
    let (title, rows) = {
        let Ok(st) = lock().try_lock() else { return };
        if st.plan.is_none() || st.race == 0 || st.race != CURRENT_RACE_PTR.load(Ordering::Relaxed) || st.rows.is_empty() {
            return;
        }
        let rows: Vec<ListRow> = st
            .rows
            .iter()
            .map(|r| ListRow {
                swatch: TEAM_COLORS[r.team.min(7)],
                left: format!(
                    "{}  ({})",
                    st.team_names.get(r.team).cloned().unwrap_or_else(|| format!("TEAM {}", TEAM_LETTERS[r.team.min(7)])),
                    r.cars
                ),
                right: format!("{}", r.points),
                me: r.team == 0,
            })
            .collect();
        (format!("TEAM POINTS  P{}/{}", st.my_rank, st.rows.len()), rows)
    };
    draw_list(renderer, &title, &rows);
}

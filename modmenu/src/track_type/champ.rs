//! 10A.2. Opt-in Quick Race seasons. No native championship/profile writes.
use super::*;
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    sync::Mutex,
};
const POINTS: [u32; 12] = [25, 18, 15, 12, 10, 8, 6, 4, 2, 1, 0, 0];
const SPRINT: [(&str, u32); 4] = [
    ("real80", 400),
    ("de_sluis", 400),
    ("evmc", 400),
    ("zwolle", 400),
];
const WORLD: [(&str, u32); 8] = [
    ("real80", 0),
    ("de_sluis", 2),
    ("baanbreker", 100),
    ("evmc", 110),
    ("mach", 204),
    ("velodrome", 212),
    ("kzs", 400),
    ("zwolle", 400),
];
fn rounds(c: usize) -> &'static [(&'static str, u32)] {
    if c == 1 {
        &SPRINT
    } else {
        &WORLD
    }
}
fn title(c: usize) -> &'static str {
    if c == 1 {
        "SPRINT CUP"
    } else {
        "WORLD CHAMPIONSHIP"
    }
}
#[derive(Clone, Default, PartialEq, Debug)]
struct Season {
    qual: Option<Times>,
    settings: String,
    names: Vec<String>,
    results: Vec<[usize; 12]>,
}
fn unique<T: PartialEq>(v: &[T]) -> bool {
    v.iter().enumerate().all(|(i, x)| !v[..i].contains(x))
}
impl Season {
    fn scores(&self) -> [u32; 12] {
        let mut s = [0; 12];
        for row in &self.results {
            for (place, &car) in row.iter().enumerate() {
                s[car] += POINTS[place];
            }
        }
        s
    }
    fn encode(&self, c: usize) -> String {
        let mut out = format!(
            "BSR10A2v1 {c} {}\n{}\n",
            self.settings,
            self.names.join(" ")
        );
        for (n, row) in self.results.iter().enumerate() {
            let (k, t) = rounds(c)[n];
            out += &format!("{k} {t} {}\n", row.map(|i| i.to_string()).join(" "));
        }
        if let Some(times) = self.qual {
            out += &format!(
                "Q {} {}\n",
                self.results.len(),
                times.map(|ms| ms.to_string()).join(" ")
            );
        }
        out + &format!("END {}\n", self.results.len())
    }
    fn parse(c: usize, s: &str) -> Option<Self> {
        let mut lines = s.lines();
        let settings = lines
            .next()?
            .strip_prefix(&format!("BSR10A2v1 {c} "))?
            .to_string();
        let names: Vec<String> = lines.next()?.split_whitespace().map(String::from).collect();
        if settings.split('|').count() != 3
            || names.len() != 12
            || !unique(&names)
            || names.iter().any(|n| {
                n.len() > 32 || n.len() % 2 != 0 || !n.bytes().all(|b| b.is_ascii_hexdigit())
            })
        {
            return None;
        }
        let mut a = Self {
            settings,
            names,
            qual: None,
            results: vec![],
        };
        for line in lines {
            if line.starts_with("END ") {
                return (a.encode(c) == s).then_some(a);
            }
            if line.starts_with("Q ") {
                if c != 2 || a.results.len() >= WORLD.len() || a.qual.is_some() {
                    return None;
                }
                let times: Times = line
                    .split_whitespace()
                    .skip(2)
                    .map(str::parse)
                    .collect::<Result<Vec<_>, _>>()
                    .ok()?
                    .try_into()
                    .ok()?;
                if times.iter().all(|&x| x == 0)
                    || times
                        .iter()
                        .any(|&x| x != 0 && !(3000..=3600000).contains(&x))
                {
                    return None;
                }
                a.qual = Some(times);
                continue;
            }
            if a.qual.is_some() {
                return None;
            }
            let row: [usize; 12] = line
                .split_whitespace()
                .skip(2)
                .map(str::parse)
                .collect::<Result<Vec<_>, _>>()
                .ok()?
                .try_into()
                .ok()?;
            if a.results.len() >= rounds(c).len() || !unique(&row) || row.iter().any(|&v| v >= 12) {
                return None;
            }
            a.results.push(row);
        }
        None
    }
}
fn load(path: &Path, c: usize) -> Option<Season> {
    match fs::read_to_string(path) {
        Ok(s) => Season::parse(c, &s),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Some(Season::default()),
        _ => None,
    }
}
fn write(path: &Path, txt: &str) -> std::io::Result<()> {
    fs::create_dir_all(path.parent().unwrap())?;
    let tmp = path.with_extension("tmp");
    let mut f = fs::File::create(&tmp)?;
    f.write_all(txt.as_bytes())?;
    f.sync_all()?;
    drop(f);
    fs::rename(tmp, path)
}
fn commit(path: &Path, c: usize, old: &Season, next: &Season) -> bool {
    let s = next.encode(c);
    Season::parse(c, &s).as_ref() == Some(next)
        && load(path, c).as_ref() == Some(old)
        && write(path, &s).is_ok()
}
fn order(a: &Season) -> [usize; 12] {
    let pts = a.scores();
    let mut ids: [usize; 12] = std::array::from_fn(|i| i);
    ids.sort_by_key(|&i| {
        std::cmp::Reverse((
            pts[i],
            std::array::from_fn::<_, 12, _>(|j| a.results.iter().filter(|r| r[j] == i).count()),
        ))
    });
    ids
}
fn table(a: &Season) -> String {
    let pts = a.scores();
    let ids = order(a);
    let mut s = String::from("DRIVER\tPOINTS\tFINISHES\n");
    for i in ids {
        let n = &a.names[i];
        let b: Vec<_> = (0..n.len())
            .step_by(2)
            .filter_map(|j| u8::from_str_radix(&n[j..j + 2], 16).ok())
            .collect();
        s += &format!(
            "{}\t{}\t{}\n",
            String::from_utf8_lossy(&b),
            pts[i],
            a.results
                .iter()
                .map(|r| (r.iter().position(|&x| x == i).unwrap() + 1).to_string())
                .collect::<Vec<_>>()
                .join(" ")
        );
    }
    s
}
unsafe fn name(ptr: usize) -> Option<String> {
    if ptr < 65536 || IsBadReadPtr(ptr as *const _, 16) != 0 {
        return None;
    }
    let bytes = std::slice::from_raw_parts(ptr as *const u8, 16);
    let n = bytes.iter().position(|&b| b == 0).unwrap_or(16);
    (n > 0).then(|| bytes[..n].iter().map(|b| format!("{b:02x}")).collect())
}
unsafe fn profile() -> Option<String> {
    // Single-Player can open before the track catalogue has been prepared.
    #[cfg(test)]
    let app = crate::track_type::tests::APP.load(Ordering::Relaxed);
    #[cfg(not(test))]
    let app = safe_read_u32(VA_APP_GLOBAL)? as usize;
    if app < 65536 {
        return None;
    }
    let setup = safe_read_u32(app + 0x2f394)? as usize;
    if setup < 65536 {
        return None;
    }
    name(setup + 0x11)
}
type Times = [u32; 12];
fn grid_order(times: Times) -> [usize; 12] {
    let mut ids = std::array::from_fn(|i| i);
    ids.sort_by_key(|&i| (times[i] == 0, times[i], i));
    ids
}
fn lap_label(ms: u32) -> String {
    if ms == 0 {
        "--".into()
    } else {
        format!("{}.{:03}", ms / 1000, ms % 1000)
    }
}
fn minutes(c: usize, q: bool) -> u32 {
    if c == 2 && !q {
        4
    } else {
        2
    }
}
#[derive(Default)]
struct Timing {
    last: f32,
    starts: [Option<(u32, f32)>; 12],
    best: Times,
}
impl Timing {
    fn pass(&mut self, car: usize, lap: u32, t: f32) {
        if !t.is_finite() || t < 0. || car >= 12 {
            return;
        }
        if t + 0.1 < self.last {
            *self = Self::default();
        }
        self.last = t;
        if self.starts[car].is_some_and(|(n, _)| n == lap) {
            return;
        }
        let prev = self.starts[car].replace((lap, t));
        if let Some((n, start)) = prev {
            let dt = t - start;
            if lap == n.saturating_add(1) && n > 0 && dt > 3. && dt < 3600. {
                let ms = (dt * 1000.).round() as u32;
                if self.best[car] == 0 || ms < self.best[car] {
                    self.best[car] = ms
                }
            }
        }
    }
}
static QUAL_RACE: AtomicUsize = AtomicUsize::new(0);
pub(crate) fn pass(race: usize, player: usize, lap: u32, t: f32) {
    if race == 0 || QUAL_RACE.load(Ordering::Relaxed) != race {
        return;
    }
    let Ok(mut lock) = STATE.lock() else { return };
    let Some(r) = lock.as_mut().and_then(|s| s.run.as_mut()) else {
        return;
    };
    if r.race == race && r.qualifying {
        if let Some(i) = r.players.iter().position(|&p| p == player) {
            r.timing.pass(i, lap, t)
        }
    }
}
fn permutation(saved: &[String], actual: &[String], times: Times) -> Option<[usize; 12]> {
    if actual.len() != 12 || !unique(actual) || saved.len() != 12 || !unique(saved) {
        return None;
    }
    let mut map = [0; 12];
    for (slot, id) in grid_order(times).into_iter().enumerate() {
        map[slot] = actual.iter().position(|n| n == &saved[id])?
    }
    Some(map)
}
// Reorder complete (race, driver, model) triples before the native AddCar loop.
pub(crate) unsafe fn arrange(entries: &mut [(usize, usize, usize)], human: usize) -> Option<usize> {
    let mut lock = STATE.lock().ok()?;
    let st = lock.as_mut()?;
    let r = st.run.as_ref()?;
    if r.c != 2 || !r.selected {
        return None;
    }
    let times = r.next.qual?;
    let result = (|| {
        let names = entries
            .iter()
            .map(|e| name(e.1 + 0x11))
            .collect::<Option<Vec<_>>>()?;
        let map = permutation(&r.next.names, &names, times)?;
        let ordered = map.map(|i| entries[i]);
        let target = ordered.iter().position(|e| e.1 == human)?;
        if target != grid_order(times).iter().position(|&id| id == 0)? {
            return None;
        }
        entries.copy_from_slice(&ordered);
        log_debug(&format!(
            "[10A4] grid={:?} player=P{}",
            grid_order(times),
            target + 1
        ));
        Some(target)
    })();
    if result.is_none() {
        st.run = None;
        st.notice = "GRID MISMATCH".into();
        log_debug("[10A4] rejected grid")
    }
    result
}
fn phase(c: usize, a: &Season, skip: bool) -> bool {
    c == 2 && a.results.len() < WORLD.len() && a.qual.is_none() && !skip
}
struct Run {
    qualifying: bool,
    timing: Timing,
    c: usize,
    path: PathBuf,
    old: Season,
    next: Season,
    selected: bool,
    race: usize,
    players: Vec<usize>,
    timed: bool,
}
#[derive(Default)]
struct State {
    skip: bool,
    previous: Option<Season>,
    c: usize,
    who: String,
    path: PathBuf,
    data: Option<Season>,
    run: Option<Run>,
    notice: String,
}
static STATE: Mutex<Option<State>> = Mutex::new(None);
static TIMER: AtomicBool = AtomicBool::new(false);
fn settings(list: &[Item]) -> String {
    ["CLASS", "TEAM", "AI SKILL"]
        .map(|k| {
            list.iter()
                .find(|r| r.title == k)
                .map_or("", |r| r.value.as_str())
        })
        .join("|")
}
const BASE: [(&str, &str); 7] = [
    ("CARS", "OFFICIAL"),
    ("RACE MODE", "STANDARD"),
    ("RACE TYPE", "CUP RACE"),
    ("OPPONENTS", "11"),
    ("GHOST MODE", "OFF"),
    ("TRACK TYPE", "OFFICIAL"),
    ("DIRECTION", "NORMAL"),
];
unsafe fn check(menu: usize, p: &Pair, list: &[Item], c: usize, a: &Season) -> Result<(), String> {
    let &(key, tag) = rounds(c).get(a.results.len()).ok_or("FINISHED")?;
    for (k, v) in BASE {
        if !list
            .iter()
            .any(|r| r.title == k && r.value.eq_ignore_ascii_case(v))
        {
            return Err(format!("{k}  {v}"));
        }
    }
    let cfg = settings(list);
    if cfg.split('|').any(str::is_empty) {
        return Err("CHECK CAR / AI".into());
    }
    if !a.settings.is_empty() {
        for ((k, x), y) in ["CLASS", "TEAM", "AI"]
            .iter()
            .zip(a.settings.split('|'))
            .zip(cfg.split('|'))
        {
            if x != y {
                return Err(format!("{k}  {x}"));
            }
        }
    }
    let s = selection(menu, p, 0).ok_or("CHECK TRACK")?;
    if s.oem != Some(key) {
        return Err(format!(
            "TRACK  {}",
            key.to_ascii_uppercase().replace('_', " ")
        ));
    }
    if s.tag != tag {
        return Err(if tag == 400 {
            "ORIGINAL / SUNNY".into()
        } else {
            climate::caption(&format!("{tag:03}")).unwrap_or_default()
        });
    }
    if s.class >= 7001 {
        return Err("CHECK CAR / DIR".into());
    }
    Ok(())
}
// The native Single-Player builder 42F9D6 creates 3 actions, a spacer and Back.
// Use its cursor and its original navigation callbacks for the championship chooser.
#[derive(Clone, Copy, PartialEq, Debug)]
enum View {
    Options,
    Confirm,
    Standings,
    StartingGrid,
}
struct Page {
    c: usize,
    who: String,
    path: PathBuf,
    save: Option<Season>,
    view: View,
}
static PAGE: Mutex<Option<Page>> = Mutex::new(None);
fn resume(a: &Season, c: usize) -> bool {
    a.names.len() == 12 && a.results.len() < rounds(c).len()
}
fn archive(path: &Path, c: usize, old: &Season) -> std::io::Result<()> {
    let root = path.parent().unwrap().join("Archive");
    fs::create_dir_all(&root)?;
    let key = path.file_stem().unwrap().to_string_lossy();
    for i in 1..=99999 {
        let target = root.join(format!("{key}-{i:05}.season"));
        let mut f = match fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&target)
        {
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
            a => a?,
        };
        f.write_all(old.encode(c).as_bytes())?;
        f.sync_all()?;
        drop(f);
        if load(&target, c).as_ref() != Some(old) {
            return Err(std::io::ErrorKind::InvalidData.into());
        }
        write(&target.with_extension("txt"), &table(old))?;
        return Ok(());
    }
    Err(std::io::ErrorKind::AlreadyExists.into())
}
fn fresh_grid(path: &Path, c: usize, old: &Season, next: &Season) -> bool {
    if load(path, c).as_ref() != Some(old) {
        return false;
    }
    if !old.names.is_empty() && archive(path, c, old).is_err() {
        return false;
    }
    if !commit(path, c, old, next) {
        return false;
    }
    if write(&path.with_extension("txt"), &table(next)).is_err() {
        log_debug("[10A3a] table export failed")
    }
    true
}
fn standings(a: &Season) -> Vec<(usize, String, u32)> {
    let ids = order(a);
    let pts = a.scores();
    ids.into_iter()
        .map(|i| {
            let n = &a.names[i];
            let label = (0..n.len())
                .step_by(2)
                .filter_map(|j| u8::from_str_radix(&n[j..j + 2], 16).ok())
                .map(|b| {
                    if b.is_ascii_graphic() || b == 32 {
                        b as char
                    } else {
                        '?'
                    }
                })
                .collect();
            (i, label, pts[i])
        })
        .collect()
}
unsafe fn cursor(menu: usize, i: usize) {
    *((menu + 0x70) as *mut u32) = i as u32;
}
unsafe fn options(menu: usize, c: usize) {
    let who = profile().unwrap_or_default();
    let path = PathBuf::from("Championships").join(format!("{who}-{c}.season"));
    let save = if who.is_empty() { None } else { load(&path, c) };
    let idx = if save.as_ref().is_some_and(|a| resume(a, c)) {
        0
    } else {
        1
    };
    if let Ok(mut page) = PAGE.lock() {
        *page = Some(Page {
            c,
            who,
            path,
            save,
            view: View::Options,
        });
        cursor(menu, idx);
        HUB.store(menu, Ordering::Relaxed);
    }
}
unsafe fn page_choice(
    menu: usize,
    i: usize,
    quick: usize,
    slot: &mut Option<Page>,
) -> Option<usize> {
    let page = slot.as_mut()?;
    let c = page.c;
    if page.view == View::Standings && page.save.as_ref().is_some_and(|s| s.qual.is_some()) {
        page.view = View::StartingGrid;
        cursor(menu, 0);
        return None;
    }
    if matches!(page.view, View::Standings | View::StartingGrid) {
        page.view = View::Options;
        cursor(menu, 2);
        return None;
    }
    let confirmed = page.view == View::Confirm;
    if confirmed && i == 2 {
        page.view = View::Standings;
        cursor(menu, 0);
        return None;
    }
    if confirmed && i != 1 {
        page.view = View::Options;
        cursor(menu, 1);
        return None;
    }
    if i == 3 {
        *slot = None;
        cursor(menu, c);
        return None;
    }
    let a = page.save.as_ref()?;
    if profile().as_ref() != Some(&page.who) || load(&page.path, c).as_ref() != Some(a) {
        return None;
    }
    match i {
        2 => {
            if !a.names.is_empty() {
                page.view = View::Standings;
                cursor(menu, 0)
            }
            return None;
        }
        1 if !confirmed && !a.names.is_empty() => {
            page.view = View::Confirm;
            cursor(menu, 0);
            return None;
        }
        0 if !resume(a, c) => return None,
        _ => {}
    }
    enter(c);
    let mut state = STATE.lock().ok()?;
    let st = state.as_mut()?;
    st.who = page.who.clone();
    st.path = page.path.clone();
    if i == 1 {
        st.data = Some(Season::default());
        if !a.names.is_empty() {
            st.previous = Some(a.clone())
        }
    } else {
        st.data = Some(a.clone())
    }
    log_debug(&format!(
        "[10A3a] cup={c} new={} round={} points={}",
        i == 1,
        st.data.as_ref()?.results.len() + 1,
        st.data.as_ref()?.scores()[0]
    ));
    *slot = None;
    HUB.store(0, Ordering::Relaxed);
    cursor(menu, 0);
    Some(quick)
}
static HUB: AtomicUsize = AtomicUsize::new(0);
static APPLY: AtomicUsize = AtomicUsize::new(0);
fn enter(c: usize) {
    TIMER.store(false, Ordering::Relaxed);
    APPLY.store(if c == 0 { 0 } else { 91 }, Ordering::Relaxed);
    if let Ok(mut state) = STATE.lock() {
        *state = Some(State {
            c,
            ..Default::default()
        });
    }
}
unsafe fn single(menu: usize) -> Option<[usize; 4]> {
    if safe_read_u32(menu + 0x18) != Some(5) {
        return None;
    }
    let rows = [row(menu, 0)?, row(menu, 1)?, row(menu, 2)?, row(menu, 4)?];
    for (r, id) in rows.into_iter().zip([15, 11, 9, 0x8001]) {
        if safe_read_u32(r + 8)? != id {
            return None;
        }
    }
    Some(rows)
}
#[derive(Debug, PartialEq)]
enum Action {
    Show,
    Close,
    Open(usize, usize),
}
fn action(open: bool, i: usize) -> Action {
    match (open, i) {
        (false, 0) => Action::Show,
        (true, 3) => Action::Close,
        (true, 1 | 2) => Action::Open(1, i),
        _ => Action::Open(i, 0),
    }
}
pub(in crate::track_type) unsafe fn route_item(menu: usize, item: usize) -> Option<usize> {
    let Some(rows) = single(menu) else {
        return Some(item);
    };
    let i = rows.iter().position(|&r| r == item)?;
    let open = HUB.swap(0, Ordering::Relaxed) == menu;
    if open {
        let mut page = PAGE.lock().ok()?;
        if page.is_some() {
            HUB.store(menu, Ordering::Relaxed);
            return page_choice(menu, i, rows[1], &mut page);
        }
    }
    match action(open, i) {
        Action::Show => {
            *PAGE.lock().ok()? = None;
            enter(0);
            HUB.store(menu, Ordering::Relaxed);
            log_debug("[10A3] Championship");
            None
        }
        Action::Close => {
            enter(0);
            *((menu + 0x70) as *mut u32) = 0;
            None
        }
        Action::Open(dest, c) => {
            if c != 0 {
                options(menu, c);
                return None;
            }
            enter(c);
            if open {
                *((menu + 0x70) as *mut u32) = 0;
            }
            log_debug(&format!("[10A3] Single Player action={dest} season={c}"));
            Some(rows[dest])
        }
    }
}
pub(in crate::track_type) unsafe fn chooser(
    manager: usize,
    window: usize,
    r: usize,
    menu: usize,
) -> Option<()> {
    let owner = HUB.load(Ordering::Relaxed);
    if owner == 0 {
        return None;
    }
    if owner != menu {
        HUB.store(0, Ordering::Relaxed);
        return None;
    }
    single(menu)?;
    let index = safe_read_u32(menu + 0x70)? as usize;
    let s = current_ui_scale().max(1.);
    let vw = safe_read_u32(r + 12)? as f32 / s;
    let vh = safe_read_u32(r + 16)? as f32 / s;
    let font = safe_read_u32(manager + 0x200)? as usize;
    let red = safe_read_u32(manager + 0x204)? as usize;
    if font.min(red) < 65536 || window < 65536 || vw < 320. || vh < 250. {
        HUB.store(0, Ordering::Relaxed);
        return None;
    }
    let guard = PAGE.lock().ok()?;
    let page = guard.as_ref();
    let board = page.is_some_and(|p| matches!(p.view, View::Standings | View::StartingGrid));
    let lines = if board { 17.4 } else { 9. };
    let w = (vw - 24.).min(if board { 500. } else { 410. });
    let x = (vw - w) * 0.5;
    let h = (text_extent(font, "0").1 as f32 + 10.)
        .clamp(24., 36.)
        .min((vh - 34.) / lines);
    let y = (vh - lines * h - 16.) * 0.5;
    let mut v = Vec::new();
    for (dy, hh) in if board {
        [
            (0., 1.6 * h),
            (1.6 * h + 8., 13.7 * h),
            (15.3 * h + 16., 2.1 * h),
        ]
    } else {
        [
            (0., 1.6 * h),
            (1.6 * h + 8., 5.1 * h),
            (6.7 * h + 16., 2.3 * h),
        ]
    } {
        classic_frame(&mut v, s, x, y + dy, w, hh);
    }
    let move_window: unsafe extern "fastcall" fn(usize, usize, i32, i32) =
        std::mem::transmute(0x464ef0usize);
    move_window(window, 0, -20000, -20000);
    draw_tris(r, &v);
    let text: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    let print = |f: usize, dy: f32, msg: &str| {
        let msg = fit(msg.into(), (w as i32) - 26, |t| text_extent(f, t).0);
        let (tw, th) = text_extent(f, &msg);
        if let Ok(c) = CString::new(msg) {
            text(
                f,
                0,
                r,
                ((vw - tw as f32) * 0.5).round() as i32,
                (vh - y - dy - th as f32 * 0.5).round() as i32,
                c.as_ptr(),
            )
        }
    };
    if let Some(pg) = page {
        let c = pg.c;
        let save = pg.save.as_ref();
        let exists = save.is_some_and(|a| !a.names.is_empty());
        let continuing = save.is_some_and(|a| resume(a, c));
        if board {
            let a = save?;
            let grid = pg.view == View::StartingGrid;
            print(
                font,
                0.8 * h,
                &format!(
                    "{}   {}/{}",
                    if grid { "STARTING GRID" } else { title(c) },
                    a.results.len() + grid as usize,
                    rounds(c).len()
                ),
            );
            let col = |face: usize, dx: f32, dy: f32, msg: &str, right: bool| {
                let (tw, th) = text_extent(face, msg);
                if let Ok(t) = CString::new(msg) {
                    text(
                        face,
                        0,
                        r,
                        (x + dx - if right { tw as f32 } else { 0. }).round() as i32,
                        (vh - y - dy - th as f32 * 0.5).round() as i32,
                        t.as_ptr(),
                    );
                }
            };
            let line = |face: usize, dy: f32, rank: &str, driver: &str, score: &str| {
                col(face, w * 0.13, dy, rank, true);
                col(
                    face,
                    w * 0.18,
                    dy,
                    &fit(driver.into(), (w * 0.50) as i32, |st| {
                        text_extent(face, st).0
                    }),
                    false,
                );
                col(face, w * 0.93, dy, score, true);
            };
            line(
                font,
                2.4 * h + 8.,
                "POS",
                "DRIVER",
                if grid { "BEST" } else { "PTS" },
            );
            let mut rows = standings(a);
            if grid {
                let order = grid_order(a.qual?);
                rows.sort_by_key(|r| order.iter().position(|&i| i == r.0));
            }
            for (j, (i, n, pts)) in rows.into_iter().enumerate() {
                let value = if grid {
                    lap_label(a.qual?[i])
                } else {
                    pts.to_string()
                };
                line(
                    if i == 0 { red } else { font },
                    (3.5 + j as f32) * h + 8.,
                    &(j + 1).to_string(),
                    &n,
                    &value,
                );
            }
            print(
                font,
                16.45 * h + 16.,
                if !grid && a.qual.is_some() {
                    "ENTER   /   STARTING GRID"
                } else {
                    "ENTER   /   BACK"
                },
            );
            return Some(());
        }
        print(font, 0.8 * h, title(c));
        let confirm = pg.view == View::Confirm;
        let labels = if confirm {
            ["CANCEL", "START NEW SEASON", "STANDINGS", "BACK"]
        } else {
            ["CONTINUE", "NEW SEASON", "STANDINGS", "BACK"]
        };
        let grey = safe_read_u32(manager + 0x208)
            .filter(|x| *x >= 65536)
            .unwrap_or(font as u32) as usize;
        for (j, (i, dy)) in [(0, 2.4), (1, 3.4), (2, 4.4), (4, 5.9)]
            .into_iter()
            .enumerate()
        {
            let disabled = !confirm
                && match j {
                    0 => !continuing,
                    1 => save.is_none(),
                    2 => !exists,
                    _ => false,
                };
            let label = labels[j];
            print(
                if index == i {
                    red
                } else if disabled {
                    grey
                } else {
                    font
                },
                dy * h + 8.,
                label,
            );
        }
        let (upper, lower) = if confirm {
            ("START OVER?".into(), "OLD SAVE WILL BE ARCHIVED".into())
        } else if let Some(a) = save {
            let n = a.results.len();
            let count = rounds(c).len();
            if index == 4 {
                ("BACK TO CHAMPIONSHIP".into(), String::new())
            } else if index == 1 {
                (
                    format!("{count} TRACKS   /   12 CARS"),
                    if c == 2 {
                        "QUALIFY 2 MIN / RACE 4 MIN".into()
                    } else {
                        "2 MINS / ROUND 1".into()
                    },
                )
            } else if !exists {
                ("NO SAVED SEASON".into(), "SELECT NEW SEASON".into())
            } else {
                (
                    if n == count {
                        "SEASON COMPLETE".to_string()
                    } else {
                        format!(
                            "ROUND {}/{}   {}",
                            n + 1,
                            count,
                            rounds(c)[n].0.replace('_', " ").to_uppercase()
                        )
                    },
                    if c == 2 && n < count {
                        format!(
                            "{} PTS  /  {}",
                            a.scores()[0],
                            if a.qual.is_some() {
                                "RACE"
                            } else {
                                "QUALIFYING"
                            }
                        )
                    } else {
                        format!("{} POINTS   /   {} RACES", a.scores()[0], n)
                    },
                )
            }
        } else {
            ("SAVE UNAVAILABLE".into(), "BACK TO CHAMPIONSHIP".into())
        };
        print(font, 7.4 * h + 16., &upper);
        print(font, 8.3 * h + 16., &lower);
        return Some(());
    }
    print(font, 0.8 * h, "CHAMPIONSHIP");
    for (i, t, dy) in [
        (0, "ORIGINAL", 2.4),
        (1, "SPRINT CUP", 3.4),
        (2, "WORLD CHAMPIONSHIP", 4.4),
        (4, "BACK", 5.9),
    ] {
        print(if i == index { red } else { font }, dy * h + 8., t);
    }
    let (a, b) = match index {
        1 => ("4 TRACKS   /   12 CARS", "2 MINS   /   SUNNY"),
        2 => ("8 TRACKS   /   12 CARS", "QUALIFY 2 MIN / RACE 4 MIN"),
        4 => ("BACK TO SINGLE-PLAYER", ""),
        _ => ("ORIGINAL BSR CHAMPIONSHIP", "CAREER AND UNLOCKS"),
    };
    print(font, 7.4 * h + 16., a);
    print(font, 8.3 * h + 16., b);
    Some(())
}
#[test]
fn championship_routes() {
    assert_eq!(action(false, 0), Action::Show);
    assert_eq!(action(false, 1), Action::Open(1, 0));
    assert_eq!(action(false, 2), Action::Open(2, 0));
    assert_eq!(action(false, 3), Action::Open(3, 0));
    assert_eq!(action(true, 0), Action::Open(0, 0));
    assert_eq!(action(true, 1), Action::Open(1, 1));
    assert_eq!(action(true, 2), Action::Open(1, 2));
    assert_eq!(action(true, 3), Action::Close);
}

// Apply one calendar change per frame through the existing keyboard callbacks.
pub(super) unsafe fn preset(menu: usize, p: &Pair, list: &[Item]) {
    let remaining = APPLY.load(Ordering::Relaxed);
    if remaining == 0 || !crate::freecam::game_has_focus() || WAITING.load(Ordering::Relaxed) != 0 {
        return;
    }
    APPLY.store(0, Ordering::Relaxed);
    let Some((c, a)) = STATE.lock().ok().and_then(|l| {
        let s = l.as_ref()?;
        if s.c == 0 || profile().as_ref() != Some(&s.who) {
            return None;
        }
        Some((s.c, s.data.clone()?))
    }) else {
        return;
    };
    let Some(&(track, tag)) = rounds(c).get(a.results.len()) else {
        return;
    };
    if check(menu, p, list, c, &a).is_ok() {
        log_debug(&format!(
            "[10A3a] ready cup={c} track={track} climate={tag} settings={}",
            settings(list)
        ));
        return;
    }
    let mut wish = BASE.to_vec();
    if !a.settings.is_empty() {
        wish.splice(
            2..2,
            ["CLASS", "TEAM", "AI SKILL"]
                .into_iter()
                .zip(a.settings.split('|')),
        );
    }
    wish.push(("TRACK", track));
    let caption = if tag == 400 {
        "ORIGINAL / ORIGINAL / SUNNY".to_string()
    } else {
        climate::caption(&format!("{tag:03}")).unwrap_or_default()
    };
    wish.extend(
        ["SEASON", "TIME OF DAY", "WEATHER"]
            .into_iter()
            .zip(caption.split('/').map(str::trim)),
    );
    for (field, val) in wish {
        if matches!(field, "SEASON" | "TIME OF DAY" | "WEATHER") {
            if climate::oem::record(menu, p, false) == Some((track, tag)) {
                continue;
            }
            if tag == 400 && field == "TIME OF DAY" {
                continue;
            }
        }

        let Some(item) = list.iter().find(|r| r.title == field) else {
            if remaining > 1 {
                APPLY.store(remaining - 1, Ordering::Relaxed);
            } else {
                log_debug(&format!("[10A3a] missing {field}"))
            }
            return;
        };
        if field == "TRACK" {
            if selection(menu, p, 0).and_then(|s| s.oem) == Some(track) {
                continue;
            }
        } else if item.value.eq_ignore_ascii_case(val) {
            continue;
        }
        if item.locked {
            if remaining > 1 {
                APPLY.store(remaining - 1, Ordering::Relaxed);
            } else {
                log_debug(&format!("[10A3a] locked {field} target={val}"))
            }
            return;
        }
        let Some(old) = safe_read_u32(menu + 0x70) else {
            return;
        };
        if row(menu, item.index).is_none() {
            return;
        }
        *((menu + 0x70) as *mut u32) = item.index as u32;
        if remaining == 1 || remaining % 15 == 0 {
            log_debug(&format!(
                "[10A3a] apply {field} {} -> {val} left={remaining}",
                item.value
            ));
        }
        SETTING.store(true, Ordering::Relaxed);
        crate::track_type::right(menu, 0);
        SETTING.store(false, Ordering::Relaxed);
        *((menu + 0x70) as *mut u32) = old;
        APPLY.store(remaining - 1, Ordering::Relaxed);
        return;
    }
}
static SETTING: AtomicBool = AtomicBool::new(false);
fn fixed(field: &str, saved: bool) -> bool {
    matches!(
        field,
        "CARS"
            | "TRACK TYPE"
            | "TRACK"
            | "DIRECTION"
            | "RACE MODE"
            | "RACE LENGTH"
            | "RACE TYPE"
            | "OPPONENTS"
            | "GHOST MODE"
            | "SEASON"
            | "TIME OF DAY"
            | "WEATHER"
    ) || (saved && matches!(field, "CLASS" | "TEAM" | "AI SKILL"))
}
pub(in crate::track_type) unsafe fn locked(menu: usize, i: usize) -> bool {
    if SETTING.load(Ordering::Relaxed) || !fixed_length(menu) {
        return false;
    }
    let Some(p) = current_pair(menu) else {
        return false;
    };
    if p.mode != 1 {
        return false;
    }
    let Some(list) = items(menu, &p) else {
        return false;
    };
    let Ok(mut lock) = STATE.lock() else {
        return false;
    };
    let Some(st) = lock.as_mut() else {
        return false;
    };
    let Some(a) = st.data.as_ref() else {
        return false;
    };
    if check(menu, &p, &list, st.c, a).is_err() {
        return false;
    }
    if st.c == 2 && list.iter().any(|r| r.index == i && r.title == "START POS") {
        if a.qual.is_none() {
            st.skip = !st.skip;
        }
        return true;
    }
    list.iter()
        .any(|r| r.index == i && fixed(&r.title, !a.names.is_empty()))
}
fn fixed_length(menu: usize) -> bool {
    menu == RL_MENU.load(Ordering::Relaxed)
        && STATE
            .lock()
            .ok()
            .is_some_and(|s| s.as_ref().is_some_and(|v| v.c != 0))
}
pub(super) unsafe fn header(menu: usize, p: &Pair, list: &mut [Item]) -> (String, String) {
    let normal = ("QUICK RACE".into(), "TAB  /  SHIFT + TAB".into());
    let Ok(mut lock) = STATE.lock() else {
        return normal;
    };
    let st = lock.get_or_insert_with(State::default);
    let c = st.c;
    if c == 0 {
        return normal;
    }
    let Some(who) = profile() else {
        return ("CUP".into(), "NO PROFILE".into());
    };
    if st.who != who {
        st.previous = None;
        st.path = PathBuf::from("Championships").join(format!("{who}-{c}.season"));
        st.data = load(&st.path, c);
        st.who = who;
    }
    let Some(a) = &st.data else {
        return ("CUP".into(), "SAVE ERROR".into());
    };
    let n = rounds(c).len();
    let i = a.results.len();
    let q = phase(c, a, st.skip);
    if c == 2 {
        if let Some(row) = list.iter_mut().find(|r| r.title == "START POS") {
            if let Some(times) = a.qual {
                let place = grid_order(times).iter().position(|&i| i == 0).unwrap() + 1;
                row.value = format!("P{place} / {}", lap_label(times[0]));
                row.locked = true
            } else {
                row.title = "QUALIFYING".into();
                row.value = if q { "ON" } else { "SKIP" }.into();
            }
        }
    }
    if let Some(row) = list.iter_mut().find(|r| r.title == "RACE LENGTH") {
        row.value = format!("{} MINS", minutes(c, q));
        row.locked = true;
    }
    let ready = check(menu, p, list, c, a);
    if ready.is_ok() {
        for it in list.iter_mut() {
            it.locked |= fixed(&it.title, !a.names.is_empty());
        }
    }
    let msg = if !st.notice.is_empty() {
        st.notice.clone()
    } else {
        ready.err().unwrap_or_else(|| {
            if q {
                "QUALIFYING  /  GO!".into()
            } else if c == 2 {
                "RACE  /  GO!".into()
            } else {
                "READY   /   GO!".into()
            }
        })
    };
    (
        format!(
            "{}  {}/{}   {} PTS",
            title(c),
            (i + 1).min(n),
            n,
            a.scores()[0]
        ),
        msg,
    )
}
pub(in crate::track_type) unsafe fn arm(menu: usize, p: &Pair) -> bool {
    TIMER.store(false, Ordering::Relaxed);
    let Ok(mut lock) = STATE.lock() else {
        return false;
    };
    let Some(st) = lock.as_mut() else { return true };
    st.run = None;
    if p.mode != 1 || st.c == 0 {
        return true;
    }
    let Some(a) = st.data.clone() else {
        return false;
    };
    let Some(list) = items(menu, p) else {
        return false;
    };
    if profile().as_ref() != Some(&st.who) {
        return false;
    }
    if let Err(why) = check(menu, p, &list, st.c, &a) {
        log_debug(&format!("[10A3a] GO blocked {why}"));
        if a.results.len() < rounds(st.c).len() {
            APPLY.store(91, Ordering::Relaxed);
        }
        return false;
    }
    APPLY.store(0, Ordering::Relaxed);
    let mut next = a.clone();
    next.settings = settings(&list);
    st.notice.clear();
    st.run = Some(Run {
        qualifying: phase(st.c, &a, st.skip),
        timing: Timing::default(),
        c: st.c,
        path: st.path.clone(),
        old: st.previous.clone().unwrap_or(a),
        next,
        selected: false,
        race: 0,
        players: vec![],
        timed: false,
    });
    log_debug(&format!(
        "[10A2] GO cup={} round={}",
        st.c,
        st.data.as_ref().unwrap().results.len() + 1
    ));
    true
}

// The native selector clears eligibility on its own. Restore only our exclusions.
pub(crate) unsafe fn mask(app: usize, mode: i32) -> Vec<(usize, u8)> {
    let mut flags = Vec::new();
    let Ok(mut lock) = STATE.lock() else {
        return flags;
    };
    let Some(st) = lock.as_mut() else {
        return flags;
    };
    let Some(run) = st.run.as_mut() else {
        return flags;
    };
    let ok = (|| -> Option<()> {
        let si = read_setup(app)?;
        if safe_read_u32(app + 0x10) != Some(3)
            || mode != 0
            || si.n_opp != 11
            || si.race_type != 0
            || name(si.setup + 0x11)? != st.who
        {
            return None;
        }
        if !run.next.names.is_empty() {
            let cls = map_player_class(app, si.player_cls)?;
            let count = safe_read_u32(app + POOL_COUNT_OFF)? as usize;
            if count > POOL_CAPACITY {
                return None;
            }
            let pool = PoolRef {
                base: app + POOL_BASE_OFF,
                count,
            };
            if IsBadReadPtr(pool.base as *const _, count * POOL_REC_SIZE) != 0 {
                return None;
            }
            let mut found = Vec::new();
            for i in pool.enabled_of(cls) {
                let ptr = pool.rec(i);
                let n = name(ptr + 8)?;
                if run.next.names[1..].contains(&n) {
                    found.push(n)
                } else {
                    flags.push((ptr, *(ptr as *const u8)))
                }
            }
            if found.len() != 11 || !unique(&found) {
                return None;
            }
            for &(p, _) in &flags {
                *(p as *mut u8) = 0;
            }
        }
        run.selected = true;
        Some(())
    })();
    if ok.is_none() {
        log_debug("[10A2] setup or roster mismatch");
        st.notice = "CHECK ROSTER".into();
        st.run = None;
        flags.clear()
    }
    flags
}
pub(crate) unsafe fn grid(race: usize, player: usize, ai: &[usize]) {
    TIMER.store(false, Ordering::Relaxed);
    let Ok(mut lock) = STATE.lock() else { return };
    let Some(st) = lock.as_mut() else { return };
    let Some(r) = st.run.as_mut() else { return };
    let ok = (|| -> Option<()> {
        if !r.selected || ai.len() != 11 || race < 65536 {
            return None;
        }
        let mut players = vec![player];
        players.extend_from_slice(ai);
        let names = players
            .iter()
            .map(|p| name(*p + 0x11))
            .collect::<Option<Vec<_>>>()?;
        if !unique(&names) || names[0] != st.who {
            return None;
        }
        if r.next.names.is_empty() {
            r.next.names = names.clone();
            if !fresh_grid(&r.path, r.c, &r.old, &r.next) {
                return None;
            }
            r.old = r.next.clone();
            st.previous = None;
            st.data = Some(r.old.clone());
        }
        r.players = r
            .next
            .names
            .iter()
            .map(|n| Some(players[names.iter().position(|v| v == n)?]))
            .collect::<Option<_>>()?;
        r.timing = Timing::default();
        QUAL_RACE.store(if r.qualifying { race } else { 0 }, Ordering::Relaxed);
        r.race = race;
        r.timed = false;
        TIMER.store(true, Ordering::Relaxed);
        log_debug(&format!(
            "[10A2] grid verified 12 cars round={}",
            r.next.results.len() + 1
        ));
        Some(())
    })();
    if ok.is_none() {
        st.run = None;
        st.notice = "GRID ERROR".into();
        log_debug("[10A2] invalid grid or save")
    }
}
pub(crate) unsafe fn clock(cp: usize) {
    if !TIMER.load(Ordering::Relaxed) {
        return;
    }
    let Ok(mut lock) = STATE.lock() else { return };
    let Some(r) = lock.as_mut().and_then(|s| s.run.as_mut()) else {
        return;
    };
    if r.race == 0
        || cp < 65536
        || safe_read_u32(r.race + 0x6fc) != Some(cp as u32)
        || CURRENT_RACE_PTR.load(Ordering::Relaxed) != r.race
    {
        return;
    }
    let Some(m) = safe_read_u32(r.race + 0x910) else {
        return;
    };
    let Some(s) = safe_read_u32(r.race + 0x90c).map(f32::from_bits) else {
        return;
    };
    if !(1..=20).contains(&m) || (s - m as f32 * 60.).abs() > 0.1 || !s.is_finite() {
        return;
    }
    let mins = minutes(r.c, r.qualifying);
    if r.c == 2 {
        log_debug(&format!(
            "[10A4] qualifying={} minutes={mins}",
            r.qualifying
        ));
    }
    *((r.race + 0x910) as *mut u32) = mins;
    *((r.race + 0x90c) as *mut f32) = (mins * 60) as f32;
    r.timed = true;
    TIMER.store(false, Ordering::Relaxed);
    log_debug(&format!("[10A2] timer {m} -> {mins} min"))
}
fn classify(players: &[usize], pairs: &[(usize, usize)]) -> Option<[usize; 12]> {
    if pairs.len() != 12 || players.len() != 12 {
        return None;
    }
    let mut row = [12; 12];
    for &(p, rank) in pairs {
        let slot = row.get_mut(rank.checked_sub(1)?)?;
        if *slot != 12 {
            return None;
        }
        *slot = players.iter().position(|&x| x == p)?;
    }
    unique(&row).then_some(row)
}
pub(crate) unsafe fn finish() {
    let Ok(mut lock) = STATE.lock() else { return };
    let Some(st) = lock.as_mut() else { return };
    let Some(mut r) = st.run.take() else { return };
    TIMER.store(false, Ordering::Relaxed);
    let ok = (|| -> Option<()> {
        if !r.timed
            || r.race != CURRENT_RACE_PTR.load(Ordering::Relaxed)
            || safe_read_u32(r.race + 0x910) != Some(minutes(r.c, r.qualifying))
        {
            return None;
        }
        let cp = safe_read_u32(r.race + 0x6fc)? as usize;
        let mut ranks = Vec::new();
        let mut laps = 0;
        for (e, p) in cp_roster(cp) {
            if e < 65536 || p < 65536 {
                return None;
            }
            laps = laps.max(safe_read_u32(e + 0x14)?);
            ranks.push((p, safe_read_u32(e + 0xa4)? as usize));
        }
        if laps == 0
            || !safe_read_f32(cp + 4).is_some_and(|t| {
                t.is_finite() && t + 0.1 >= (60 * minutes(r.c, r.qualifying)) as f32
            })
        {
            return None;
        }
        QUAL_RACE.store(0, Ordering::Relaxed);
        if r.qualifying {
            let times = r.timing.best;
            if times.iter().all(|&x| x == 0) {
                log_debug("[10A4] no complete laps");
                return None;
            }
            let order = grid_order(times);
            let mut classified = Vec::new();
            for (e, p) in cp_roster(cp) {
                let id = r.players.iter().position(|&x| x == p)?;
                let rank = order.iter().position(|&x| x == id)? + 1;
                classified.push((e, rank, id))
            }
            if classified.len() != 12
                || !unique(&classified.iter().map(|x| x.2).collect::<Vec<_>>())
            {
                return None;
            }
            r.next.qual = Some(times);
            if !commit(&r.path, r.c, &r.old, &r.next) {
                return None;
            }
            // Match the native results positions to the qualifying order, as in Sectors.
            for (e, rank, id) in classified {
                *((e + 0xa4) as *mut u32) = rank as u32;
                if times[id] != 0 && *((e + 0xa8) as *const u8) != 0 {
                    *((e + 0xc) as *mut f32) = times[id] as f32 / 1000.;
                }
            }
            log_debug(&format!(
                "[10A4] qualifying saved round={} ms={times:?} grid={order:?}",
                r.next.results.len() + 1
            ));
            st.data = Some(r.next);
            st.skip = false;
            APPLY.store(91, Ordering::Relaxed);
            return Some(());
        }
        let row = classify(&r.players, &ranks)?;
        r.next.qual = None;
        r.next.results.push(row);
        if !commit(&r.path, r.c, &r.old, &r.next) {
            return None;
        }
        if write(&r.path.with_extension("txt"), &table(&r.next)).is_err() {
            log_debug("[10A2] table export failed")
        }
        log_debug(&format!(
            "[10A2] saved {} round={} points={:?}",
            title(r.c),
            r.next.results.len(),
            r.next.scores()
        ));
        st.skip = false;
        st.data = Some(r.next);
        APPLY.store(91, Ordering::Relaxed);
        Some(())
    })();
    if ok.is_none() {
        st.notice = "NOT SCORED".into();
        log_debug("[10A2] rejected results")
    }
}
#[test]
fn seasons() {
    for c in 1..=2 {
        let cal = rounds(c);
        assert_eq!(cal.len(), 4 * c);
        assert!(unique(&cal.iter().map(|r| r.0).collect::<Vec<_>>()));
        for &(k, t) in cal {
            assert!(climate::oem::KEYS.contains(&k));
            assert!(t == 400 || climate::caption(&format!("{t:03}")).is_some())
        }
        let dir = std::env::temp_dir().join(format!("bsr10-{}-{c}", std::process::id()));
        let path = dir.join("test.season");
        let mut s = Season {
            settings: "Expert STD|Flash|EASY".into(),
            names: (0..12).map(|i| format!("{:02x}", 65 + i)).collect(),
            qual: None,
            results: vec![],
        };
        assert!(commit(&path, c, &Season::default(), &s));
        for i in 0..cal.len() {
            let old = load(&path, c).unwrap();
            assert_eq!(s, old);
            s.results.push(std::array::from_fn(|j| (j + i) % 12));
            assert!(commit(&path, c, &old, &s));
            assert!(!commit(&path, c, &old, &s));
            fs::write(path.with_extension("tmp"), "partial").unwrap();
            assert_eq!(load(&path, c), Some(s.clone()));
            assert_eq!(s.scores().iter().sum::<u32>(), 101 * (1 + i as u32));
        }
        assert!(Season::parse(c, &s.encode(c).replace("END", "BAD")).is_none());
        assert!(table(&s).contains(&format!("A\t{}\t1 ", s.scores()[0])));
        fs::remove_file(path.with_extension("tmp")).unwrap();
        fs::remove_file(path).unwrap();
        fs::remove_dir(dir).unwrap();
    }
}
#[test]
fn ranks() {
    let p: Vec<_> = (10..22).collect();
    let mut a: Vec<_> = p
        .iter()
        .rev()
        .enumerate()
        .map(|(i, &x)| (x, i + 1))
        .collect();
    assert_eq!(classify(&p, &a).unwrap()[0], 11);
    a.reverse();
    assert_eq!(classify(&p, &a).unwrap()[11], 0);
    a[0].1 = 1;
    assert!(classify(&p, &a).is_none());
    assert!(classify(&p, &a[1..]).is_none());
}
#[test]
fn same_rivals_after_reload() {
    unsafe {
        let mut appbuf = vec![0u32; 0x51000 / 4];
        let app = appbuf.as_mut_ptr() as usize;
        let mut driver = [0u32; 90];
        let pl = driver.as_mut_ptr() as usize;
        appbuf[0x10 / 4] = 3;
        appbuf[0x2f394 / 4] = pl as u32;
        driver[0x110 / 4] = 11;
        *((pl + 0x11) as *mut u8) = 65;
        let mut s = Season {
            settings: "A|B|C".into(),
            names: (0..12).map(|i| format!("{:02x}", 65 + i)).collect(),
            qual: None,
            results: vec![],
        };
        s.results.push(std::array::from_fn(|i| i));
        let path = std::env::temp_dir()
            .join(format!("10a2-grid-{}", std::process::id()))
            .join("grid.season");
        assert!(commit(&path, 1, &Season::default(), &s));
        *STATE.lock().unwrap() = Some(State {
            who: "41".into(),
            c: 1,
            data: Some(s.clone()),
            run: Some(Run {
                c: 1,
                path: path.clone(),
                old: s.clone(),
                next: s,
                selected: false,
                race: 0,
                players: vec![],
                qualifying: false,
                timing: Timing::default(),
                timed: false,
            }),
            ..Default::default()
        });
        appbuf[POOL_COUNT_OFF / 4] = 15;
        for i in 0..15 {
            let ptr = app + POOL_BASE_OFF + i * POOL_REC_SIZE;
            *(ptr as *mut u8) = 1;
            *((ptr + 8) as *mut u8) = 80 - i as u8;
        }
        assert_eq!(mask(app, 0).len(), 4);
        let mut cars = [[0u32; 32]; 11];
        let ai: Vec<_> = cars
            .iter_mut()
            .enumerate()
            .map(|(i, b)| {
                let p = b.as_mut_ptr() as usize;
                *((p + 0x11) as *mut u8) = 76 - i as u8;
                p
            })
            .collect();
        let mut racebuf = vec![0u32; 0xa00 / 4];
        let race = racebuf.as_mut_ptr() as usize;
        let mut mgr = [0u32; 16];
        let cp = mgr.as_mut_ptr() as usize;
        racebuf[0x6fc / 4] = cp as u32;
        racebuf[0x910 / 4] = 5;
        racebuf[0x90c / 4] = 300f32.to_bits();
        let prev = CURRENT_RACE_PTR.swap(race, Ordering::Relaxed);
        grid(race, pl, &ai);
        clock(cp);
        assert_eq!(racebuf[0x910 / 4], 2);
        let mut e = [[0u32; 48]; 12];
        let mut car = [[0u32; 4]; 12];
        let mut arr = [0u32; 12];
        for (i, p) in ai.iter().chain([pl].iter()).enumerate() {
            car[i][3] = *p as u32;
            e[i][0] = car[i].as_ptr() as u32;
            e[i][0x14 / 4] = 3;
            e[i][0xa4 / 4] = i as u32 + 1;
            arr[i] = e[i].as_ptr() as u32;
        }
        mgr[3] = 12;
        mgr[5] = arr.as_ptr() as u32;
        mgr[1] = 130f32.to_bits();
        finish();
        finish();
        let res = load(&path, 1).unwrap();
        assert_eq!(res.results.len(), 2);
        assert_eq!(res.results[1], std::array::from_fn(|i| 11 - i));
        let wc = path.with_file_name("wc.season");
        assert!(commit(&wc, 2, &Season::default(), &res));
        let arm_test = |a: Season, q: bool| {
            *STATE.lock().unwrap() = Some(State {
                who: "41".into(),
                c: 2,
                data: Some(a.clone()),
                run: Some(Run {
                    c: 2,
                    path: wc.clone(),
                    old: a.clone(),
                    next: a,
                    selected: true,
                    race: 0,
                    players: vec![],
                    timed: false,
                    qualifying: q,
                    timing: Timing::default(),
                }),
                ..Default::default()
            });
        };
        arm_test(res.clone(), true);
        grid(race, pl, &ai);
        clock(cp);
        for p in ai.iter().chain([pl].iter()) {
            pass(race, *p, 1, 1.);
        }
        for (i, p) in ai.iter().chain([pl].iter()).enumerate() {
            pass(race, *p, 2, 25. + i as f32);
        }
        pass(race, pl, 3, 56.);
        finish();
        finish();
        let wcdata = load(&wc, 2).unwrap();
        assert_eq!(wcdata.scores(), res.scores());
        assert_eq!(wcdata.qual.unwrap()[0], 20000);
        assert!(wcdata.qual.unwrap().iter().all(|&ms| ms > 0));
        assert_eq!(wcdata.results, res.results);
        arm_test(wcdata, false);
        let mut entries: Vec<_> = ai
            .iter()
            .chain([pl].iter())
            .map(|&p| (race, p, 1))
            .collect();
        assert_eq!(arrange(&mut entries, pl), Some(0));
        assert_eq!(entries[0].1, pl);
        assert_eq!(entries[1].1, ai[0]);
        grid(race, pl, &ai);
        clock(cp);
        assert_eq!(racebuf[0x910 / 4], 4);
        mgr[1] = 246f32.to_bits();
        finish();
        finish();
        let done = load(&wc, 2).unwrap();
        assert!(done.qual.is_none());
        assert_eq!(done.results.len(), 3);
        assert!(phase(2, &done, false));
        fs::remove_file(wc.with_extension("txt")).unwrap();
        fs::remove_file(wc).unwrap();
        *STATE.lock().unwrap() = None;
        CURRENT_RACE_PTR.store(prev, Ordering::Relaxed);
        fs::remove_file(path.with_extension("txt")).unwrap();
        fs::remove_file(&path).unwrap();
        fs::remove_dir(path.parent().unwrap()).unwrap();
    }
}
#[test]
fn season_replacement_and_standings() {
    let root = std::env::temp_dir().join(format!("10a3a-{}", std::process::id()));
    let path = root.join("p-1.season");
    let mut old = Season {
        settings: "Expert STD|Flash|EASY".into(),
        names: (65..77).map(|i| format!("{i:02x}")).collect(),
        qual: None,
        results: vec![],
    };
    assert!(!resume(&Season::default(), 1));
    assert!(resume(&old, 1));
    let new = old.clone();
    old.results.push(std::array::from_fn(|i| 11 - i));
    old.results.push(std::array::from_fn(|i| {
        if i == 0 {
            10
        } else if i == 10 {
            0
        } else {
            i
        }
    }));
    assert_eq!(standings(&old)[0], (10, "K".into(), 43));
    assert!(commit(&path, 1, &Season::default(), &old));
    assert!(!fresh_grid(&path, 1, &new, &new));
    assert_eq!(load(&path, 1), Some(old.clone()));
    assert!(fresh_grid(&path, 1, &old, &new));
    let saved = root.join("Archive/p-1-00001.season");
    assert_eq!(load(&saved, 1), Some(old.clone()));
    assert_eq!(load(&path, 1), Some(new));
    old.results.extend(old.results.clone());
    assert!(!resume(&old, 1));
    for f in [path, saved] {
        fs::remove_file(f.with_extension("txt")).unwrap();
        fs::remove_file(f).unwrap()
    }
    fs::remove_dir(root.join("Archive")).unwrap();
    fs::remove_dir(root).unwrap()
}
#[test]
fn calendar_locks() {
    for f in ["CLASS", "TEAM", "AI SKILL"] {
        assert!(!fixed(f, false));
        assert!(fixed(f, true))
    }
    for (f, _) in BASE {
        assert!(fixed(f, false))
    }
    assert!(!fixed("START POS", true));
    assert!(fixed("TRACK", false));
}

#[test]
fn saved_menu() {
    unsafe {
        let mut app = vec![0u32; 0x30000 / 4];
        let mut driver = [0u32; 32];
        let ptr = driver.as_mut_ptr() as usize;
        *((ptr + 0x11) as *mut u8) = 65;
        app[0x2f394 / 4] = ptr as u32;
        let global = &crate::track_type::tests::APP;
        let prev = global.swap(app.as_ptr() as usize, Ordering::Relaxed);
        let mut m = [0u32; 32];
        let menu = m.as_mut_ptr() as usize;
        let path = std::env::temp_dir()
            .join(format!("10a3a-nav-{}", std::process::id()))
            .join("test.season");
        let a = Season {
            settings: "Expert STD|Flash|EASY".into(),
            names: (65..77).map(|i| format!("{i:02x}")).collect(),
            qual: None,
            results: vec![std::array::from_fn(|i| i)],
        };
        assert!(commit(&path, 1, &Season::default(), &a));
        let page = || {
            Some(Page {
                c: 1,
                who: "41".into(),
                path: path.clone(),
                save: Some(a.clone()),
                view: View::Options,
            })
        };
        let mut slot = page();
        for (i, view) in [
            (2, View::Standings),
            (0, View::Options),
            (1, View::Confirm),
            (0, View::Options),
        ] {
            assert_eq!(page_choice(menu, i, 42, &mut slot), None);
            assert_eq!(slot.as_ref().unwrap().view, view)
        }
        assert_eq!(page_choice(menu, 0, 42, &mut slot), Some(42));
        assert_eq!(
            STATE.lock().unwrap().as_ref().unwrap().data.as_ref(),
            Some(&a)
        );
        slot = page();
        assert_eq!(page_choice(menu, 1, 42, &mut slot), None);
        assert_eq!(page_choice(menu, 1, 42, &mut slot), Some(42));
        assert_eq!(load(&path, 1), Some(a.clone()));
        assert_eq!(
            STATE.lock().unwrap().as_ref().unwrap().previous.as_ref(),
            Some(&a)
        );
        enter(0);
        global.store(prev, Ordering::Relaxed);
        fs::remove_file(&path).unwrap();
        fs::remove_dir(path.parent().unwrap()).unwrap();
    }
}

#[test]
fn quali_laps() {
    let mut t = Timing::default();
    t.pass(0, 1, 5.);
    assert_eq!(t.best[0], 0);
    t.pass(0, 2, 25.);
    t.pass(0, 3, 50.);
    assert_eq!(t.best[0], 20000);
    t.pass(0, 5, 55.);
    assert_eq!(t.best[0], 20000);
    t.pass(0, 1, 2.);
    assert_eq!(t.best[0], 0);
    t.pass(0, 2, 20.);
    t.pass(0, 3, 21.);
    assert_eq!(t.best[0], 18000);
    t.best[2] = 18000;
    t.best[5] = 17000;
    assert_eq!(&grid_order(t.best)[..4], &[5, 0, 2, 1]);
    assert_eq!(lap_label(18003), "18.003");
}
#[test]
fn quali_compatible() {
    let mut a = Season {
        settings: "A|B|C".into(),
        names: (65..77).map(|i| format!("{i:02x}")).collect(),
        ..Default::default()
    };
    let old = a.encode(2);
    assert!(phase(2, &Season::parse(2, &old).unwrap(), false));
    assert!(!phase(1, &a, false));
    assert!(!phase(2, &a, true));
    a.qual = Some([15000; 12]);
    let q = a.encode(2);
    assert!(Season::parse(2, &q.replace("Q 0", "Q 1")).is_none());
    assert!(Season::parse(1, &a.encode(1)).is_none());
    assert!(!phase(2, &Season::parse(2, &q).unwrap(), false));
    assert!(permutation(&a.names, &a.names[..11], [0; 12]).is_none());
}

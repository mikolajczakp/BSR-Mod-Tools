//! 5U.1: keep weather indices native, virtualize only the on-screen labels.
use super::*;
#[path = "oem.rs"]
pub(crate) mod oem;
use std::fs;
use std::sync::Mutex;
const SEASON: u32 = 0x7f02;
const TIME: u32 = 0x7f03;
const SEASONS: [&str; 4] = ["SPRING\0", "SUMMER\0", "AUTUMN\0", "WINTER\0"];
const TIMES: [&str; 2] = ["DAY\0", "EVENING\0"];
const WEATHER: [(&str, &str); 15] = [
    ("SUNNY\0", "sunny"),
    ("LIGHT CLOUDS\0", "sunny"),
    ("CLOUDY\0", "cloudy"),
    ("FOG\0", "cloudy"),
    ("WET\0", "wet"),
    ("RAIN\0", "rain"),
    ("STORM\0", "rain"),
    ("FROST SUN\0", "sunny"),
    ("OVERCAST\0", "cloudy"),
    ("SNOW FOG\0", "cloudy"),
    ("WET SNOW\0", "wet"),
    ("LIGHT SNOW\0", "cloudy"),
    ("MODERATE SNOW\0", "cloudy"),
    ("HEAVY SNOW\0", "cloudy"),
    ("WET + SNOW\0", "wet"),
];
#[derive(Clone, Copy, Debug, PartialEq)]
struct Choice([usize; 4]); // season, time, warm and winter preferences
impl Choice {
    fn parse(s: &str) -> Option<Self> {
        let a: [usize; 4] = s
            .split_whitespace()
            .map(str::parse)
            .collect::<Result<Vec<_>, _>>()
            .ok()?
            .try_into()
            .ok()?;
        (a[0] < 4 && a[1] < 2 && a[2] < 7 && a[3] < 8).then_some(Self(a))
    }
    fn encode(self) -> String {
        let [a, b, c, d] = self.0;
        format!("{a} {b} {c} {d}\n")
    }
    fn cycle(&mut self, id: u32, right: bool) {
        let i = match id {
            SEASON => 0,
            TIME => 1,
            _ => {
                if self.0[0] == 3 {
                    3
                } else {
                    2
                }
            }
        };
        self.0[i] = step(self.0[i], [4, 2, 7, 8][i], right);
    }
    fn forecast(self) -> usize {
        if self.0[0] == 3 {
            7 + self.0[3]
        } else {
            self.0[2]
        }
    }
    fn slot(self) -> &'static str {
        let slot = WEATHER[self.forecast()].1;
        if slot == "sunny" && self.0[1] == 1 {
            "sunset"
        } else {
            slot
        }
    }
}
struct Pref {
    path: String,
    value: Choice,
}
fn prefs() -> &'static Mutex<Vec<Pref>> {
    static DATA: OnceLock<Mutex<Vec<Pref>>> = OnceLock::new();
    DATA.get_or_init(|| {
        Mutex::new(
            fs::read_to_string("climate.tsv")
                .unwrap_or_default()
                .lines()
                .map(|line| {
                    let (uid, values) = line.split_once('\t')?;
                    if uid.len() != 64 || !uid.bytes().all(|b| b.is_ascii_hexdigit()) {
                        return None;
                    }
                    let path = format!("Conditions/{uid}.u2");
                    let value = fs::read_to_string(&path)
                        .ok()
                        .and_then(|s| Choice::parse(&s))
                        .or_else(|| {
                            fs::read_to_string(format!("Conditions/{uid}.txt"))
                                .ok()
                                .and_then(|s| Choice::parse(&s))
                        })
                        .or_else(|| Choice::parse(values))?;
                    Some(Pref { path, value })
                })
                .collect::<Option<Vec<_>>>()
                .unwrap_or_default(),
        )
    })
}
fn choice(pos: usize, edit: Option<(u32, bool)>) -> Option<Choice> {
    let mut data = prefs().lock().ok()?;
    let entry = data.get_mut(pos)?;
    if let Some((id, right)) = edit {
        entry.value.cycle(id, right);
        if let Err(e) = fs::write(&entry.path, entry.value.encode()) {
            log_debug(&format!("[5U1] save failed {e}"));
        }
    }
    Some(entry.value)
}
struct Labels {
    seasons: [usize; 4],
    times: [usize; 2],
    stock: [usize; 1],
    weather: [[usize; 6]; 15],
}
fn labels() -> &'static Labels {
    static TABLE: OnceLock<Labels> = OnceLock::new();
    TABLE.get_or_init(|| Labels {
        seasons: SEASONS.map(|s| s.as_ptr() as usize),
        times: TIMES.map(|s| s.as_ptr() as usize),
        stock: [b"ORIGINAL\0".as_ptr() as usize],
        weather: WEATHER.map(|(s, _)| [s.as_ptr() as usize; 6]),
    })
}
pub(crate) unsafe fn insert(menu: usize) {
    if !MENUS.iter().any(|m| m.load(Ordering::Relaxed) == menu) {
        return;
    }
    let t = labels();
    for (id, title, help) in [
        (
            SEASON,
            &b"SEASON\0"[..],
            &b"Select a season. Original keeps the standard weather menu.\0"[..],
        ),
        (
            TIME,
            &b"TIME OF DAY\0"[..],
            &b"Choose daytime or evening lighting for a selected season.\0"[..],
        ),
    ] {
        add_spinner_row(menu, id, title, help, t.stock.as_ptr().cast(), 1, 0);
    }
}
unsafe fn find(menu: usize, id: u32) -> Option<(usize, usize)> {
    let r = (0..safe_read_u32(menu + 0x18)?.min(20) as usize)
        .find_map(|i| row(menu, i).filter(|r| safe_read_u32(*r) == Some(id)))?;
    Some((r, spinner(r)?))
}
unsafe fn bind(menu: usize, (r, v): (usize, usize), opts: &[usize], idx: usize, refresh: bool) {
    *((v + 0x30) as *mut usize) = opts.as_ptr() as usize;
    *((v + 0x2c) as *mut usize) = opts.len();
    *((v + 0x28) as *mut usize) = idx;
    if refresh {
        #[cfg(not(test))]
        let update: MenuRefreshItemFn = std::mem::transmute(VA_MENU_REFRESH_ITEM);
        #[cfg(not(test))]
        update(menu, 0, r);
        #[cfg(test)]
        let _ = (menu, r);
    }
}
pub(super) fn variant(pos: usize) -> Option<u32> {
    let c = choice(pos, None)?;
    let [s, t, w, z] = c.0;
    Some((100 * s + 10 * t + if s == 3 { z } else { w }) as u32)
}
fn weather_id(p: &Pair) -> u32 {
    [27, 9][p.mode]
}
unsafe fn position(p: &Pair) -> Option<(usize, usize)> {
    if p.index < CUSTOM {
        return None;
    }
    let a = app_ready()?.0;
    Some((a, resident(a, p.index)?.0))
}
unsafe fn native(a: usize, index: u32, slot: &str) -> Option<usize> {
    let base = a + 0x5d8 + 40 * index as usize;
    (0..5).find(|i| {
        let Some(addr) = safe_read_u32(base + 4 * i) else {
            return false;
        };
        let ptr = addr as *const u8;
        addr >= 0x10000
            && IsBadReadPtr(ptr.cast(), slot.len() + 1) == 0
            && *ptr.add(slot.len()) == 0
            && std::slice::from_raw_parts(ptr, slot.len()).eq_ignore_ascii_case(slot.as_bytes())
    })
}
// Only Zwolle can expose a disabled native single-weather row.
static DISABLED: Mutex<[Option<(usize, u8)>; 2]> = Mutex::new([None; 2]);
pub(super) unsafe fn restore(menu: usize, p: &Pair) {
    if let (Some((a, _)), Some((r, v))) = (app_ready(), find(menu, weather_id(p))) {
        if let Ok(mut saved) = DISABLED.lock() {
            if let Some((row, flag)) = saved[p.mode].take() {
                if row == r {
                    *((r + 0x1a) as *mut u8) = flag;
                }
            }
        }
        let at = (v + 0x30) as *mut usize;
        if labels().weather.iter().any(|l| l.as_ptr() as usize == *at) {
            *at = a + 0x2b8 + 40 * p.index as usize;
        }
    }
}
#[cfg(test)]
pub(super) fn fixture() {
    let path = std::env::temp_dir().join(format!("bsr5u1-test-{}.txt", std::process::id()));
    *prefs().lock().unwrap() = vec![Pref {
        path: path.to_str().unwrap().into(),
        value: Choice([2, 0, 0, 5]),
    }];
}
unsafe fn notify(menu: usize, r: usize, v: usize, idx: usize) -> bool {
    *((v + 0x28) as *mut usize) = idx;
    {
        if let Some((cb, ctx)) = safe_read_u32(menu + 0x6c).and_then(|m| {
            Some((
                safe_read_u32(m as usize + 0x1d0)?,
                safe_read_u32(m as usize + 0x1d4)?,
            ))
        }) {
            if cb != 0 {
                let notify: unsafe extern "C" fn(usize, usize, u32, usize) =
                    std::mem::transmute(cb);
                notify(menu, r, 3, ctx as usize);
                return true;
            }
        }
    }
    false
}
pub(super) unsafe fn sync(menu: usize, p: &Pair, reason: &str) {
    if reason == "open" || reason == "GO" {
        oem::clear();
    }
    let refresh = reason != "open";
    let (Some(season), Some(time)) = (find(menu, SEASON), find(menu, TIME)) else {
        return;
    };
    let t = labels();
    let stock = oem::active(p);
    let Some((a, pos, c)) =
        stock.or_else(|| position(p).and_then(|(a, pos)| Some((a, pos, choice(pos, None)?))))
    else {
        if oem::supported(p) {
            bind(menu, season, oem::seasons(), 0, refresh);
        } else {
            bind(menu, season, &t.stock, 0, refresh);
        }
        bind(menu, time, &t.stock, 0, refresh);
        return;
    };
    if stock.is_some() {
        bind(menu, season, oem::seasons(), c.0[0] + 1, refresh);
    } else {
        bind(menu, season, &t.seasons, c.0[0], refresh);
    }
    bind(menu, time, &t.times, c.0[1], refresh);
    let Some((r, v)) = find(menu, weather_id(p)) else {
        log_debug("[5U1] missing weather row");
        return;
    };
    restore(menu, p);
    let single = stock.is_some() && oem::single(pos);
    let slot = if stock.is_some() {
        oem::transport(pos, c.slot())
    } else {
        c.slot()
    };
    let count = safe_read_u32(v + 0x2c).unwrap_or(0) as usize;
    let Some(idx) = native(a, p.index, slot).filter(|idx| *idx < count) else {
        log_debug("[5U1] missing weather key");
        return;
    };
    if !(count == 6 || (single && matches!(count, 1 | 2)))
        || safe_read_u32(v + 0x30) != Some((a + 0x2b8 + 40 * p.index as usize) as u32)
    {
        log_debug("[5U1] unexpected weather table");
        return;
    }
    if refresh && !notify(menu, r, v, idx) {
        return;
    }
    if single {
        if let Ok(mut saved) = DISABLED.lock() {
            let flag = (r + 0x1a) as *mut u8;
            saved[p.mode] = Some((r, *flag));
            *flag = 0;
        }
    }
    bind(
        menu,
        (r, v),
        &t.weather[c.forecast()][..count],
        idx,
        refresh,
    );
    if stock.is_some() {
        log_debug(&format!(
            "[5Z2] {reason} mode={} track={} {:?} slot={} idx={idx} setup={:?}",
            p.mode,
            p.index,
            c,
            c.slot(),
            safe_read_u32(a + 0x2d968)
        ));
        if reason == "GO" && safe_read_u32(v + 0x28) == Some(idx as u32) {
            oem::start(pos, c);
        }
        return;
    }
    log_debug(&format!(
        "[5U1] {reason} mode={} key=zz{:04x} name={} season={} time={} weather={} -> {} idx={} setup={:?}",
        ["Practice", "Quick Race"][p.mode],
        pos + 1,
        library().unwrap()[pos].name.to_string_lossy(),
        SEASONS[c.0[0]].trim_end_matches('\0'),
        TIMES[c.0[1]].trim_end_matches('\0'),
        WEATHER[c.forecast()].0.trim_end_matches('\0'),
        c.slot(),
        idx,
        safe_read_u32(a + 0x2d968)
    ));
}
pub(super) unsafe fn change(menu: usize, r: usize, right: bool) -> bool {
    let Some(id @ (SEASON | TIME | 9 | 27)) = safe_read_u32(r) else {
        return false;
    };
    let Some(p) = current_pair(menu) else {
        return false;
    };
    let custom = id == SEASON || id == TIME;
    if !custom
        && (id != weather_id(&p)
            || !spinner(r).is_some_and(|v| {
                labels()
                    .weather
                    .iter()
                    .any(|l| l.as_ptr() as usize == *((v + 0x30) as *const usize))
            }))
    {
        return false;
    }
    if *((r + 0x1a) as *const u8) == 0 {
        if oem::edit(menu, &p, id, right) {
            sync(menu, &p, "edit");
        } else if let Some((_, pos)) = position(&p) {
            choice(pos, Some((id, right)));
            sync(menu, &p, "edit");
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn round_trip() {
        for s in 0..4 {
            for d in 0..2 {
                for w in 0..7 {
                    for z in 0..8 {
                        let c = Choice([s, d, w, z]);
                        assert_eq!(Choice::parse(&c.encode()), Some(c));
                        assert_eq!(c.forecast(), if s == 3 { 7 + z } else { w });
                        assert!(["sunny", "sunset", "wet", "rain", "cloudy"].contains(&c.slot()));
                        for id in [SEASON, TIME, 9, 27] {
                            let mut next = c;
                            next.cycle(id, false);
                            assert_ne!(c, next);
                            next.cycle(id, true);
                            assert_eq!(c, next);
                        }
                    }
                }
            }
        }
        for bad in ["", "4 1 1 1", "1 2 0 0", "3 0 7 0", "3 0 0 8", "1 0 1 1 0"] {
            assert!(Choice::parse(bad).is_none())
        }
    }
    #[test]
    fn native_order() {
        let mut app = [0usize; 512];
        let a = app.as_mut_ptr() as usize;
        for (i, k) in ["wet\0", "SUNSET\0", "cloudy\0", "sunny\0", "rain\0"]
            .iter()
            .enumerate()
        {
            app[(0x5d8 + 40 * 9) / 4 + i] = k.as_ptr() as usize
        }
        unsafe {
            assert_eq!(native(a, 9, "wet"), Some(0));
            assert_eq!(native(a, 9, "sunset"), Some(1));
            assert_eq!(native(a, 9, "sunny"), Some(3));
            assert_eq!(native(a, 9, "snow"), None);
        }
    }
}

pub(super) fn caption(tag: &str) -> Option<String> {
    let [a, b, c]: [u8; 3] = tag.as_bytes().try_into().ok()?;
    let season = (a.checked_sub(b'0')?) as usize;
    let time = (b.checked_sub(b'0')?) as usize;
    let idx = (c.checked_sub(b'0')?) as usize;
    if idx >= if season == 3 { 8 } else { 7 } {
        return None;
    }
    let weather = WEATHER.get(idx + if season == 3 { 7 } else { 0 })?.0;
    Some(
        [*SEASONS.get(season)?, *TIMES.get(time)?, weather]
            .map(|s| s.trim_end_matches('\0'))
            .join("  /  "),
    )
}
#[test]
fn captions() {
    assert_eq!(
        caption("307").as_deref(),
        Some("WINTER  /  DAY  /  WET + SNOW")
    );
    assert!(caption("107").is_none());
    assert!(caption("9").is_none());
}

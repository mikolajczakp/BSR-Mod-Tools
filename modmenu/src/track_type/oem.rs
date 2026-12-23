//! Isolated 5Z.2. Keys, not native slot numbers, identify supported OEM tracks.
use super::*;
pub(crate) const KEYS: [&str; 8] = [
    "real80",
    "de_sluis",
    "baanbreker",
    "evmc",
    "mach",
    "velodrome",
    "kzs",
    "zwolle",
];
fn expanded() -> bool {
    static ON: OnceLock<bool> = OnceLock::new();
    cfg!(test) || *ON.get_or_init(|| matches!(fs::read("Jobs/5z4.enabled").as_deref(), Ok(b"1")))
}
pub(super) fn transport(i: usize, slot: &'static str) -> &'static str {
    if KEYS[i] == "zwolle" {
        "sunny"
    } else {
        slot
    }
}
pub(super) fn single(i: usize) -> bool {
    KEYS[i] == "zwolle"
}

#[derive(Clone, Copy)]
struct State {
    season: usize,
    c: Choice,
    original: usize,
}
const INITIAL: State = State {
    season: 0,
    c: Choice([0, 0, 0, 5]),
    original: 0,
};
static STATES: Mutex<[[State; KEYS.len()]; 2]> = Mutex::new([[INITIAL; KEYS.len()]; 2]);
#[derive(Clone)]
struct Run {
    key: &'static str,
    slot: &'static str,
    native_slot: &'static str,
    profile: String,
    path: String,
    snow: u8,
    season: usize,
}
static RUN: Mutex<Option<Run>> = Mutex::new(None);
fn enabled() -> bool {
    #[cfg(test)]
    {
        return true;
    }
    #[cfg(not(test))]
    {
        static ON: OnceLock<bool> = OnceLock::new();
        crate::track_type::ready() && *ON.get_or_init(|| matches!(fs::read("Jobs/5z2.enabled").as_deref(), Ok(b"1")))
    }
}
unsafe fn key(p: &Pair) -> Option<(usize, usize)> {
    if p.index >= CUSTOM || !enabled() {
        return None;
    }
    let a = app_ready()?.0;
    let count = safe_read_u32(a + 0x268 + 4 * p.index as usize)?;
    let ptr = safe_read_u32(a + 0x1c8 + 4 * p.index as usize)? as *const u8;
    if (ptr as usize) < 65536 {
        return None;
    }
    KEYS.iter()
        .position(|k| {
            IsBadReadPtr(ptr.cast(), k.len() + 1) == 0
                && *ptr.add(k.len()) == 0
                && std::slice::from_raw_parts(ptr, k.len()).eq_ignore_ascii_case(k.as_bytes())
        })
        .filter(|&i| (i < 2 || expanded()) && (count == 6 || (single(i) && matches!(count, 1 | 2))))
        .map(|i| (a, i))
}
fn get(p: &Pair) -> Option<(usize, usize, State)> {
    let (a, i) = unsafe { key(p) }?;
    Some((a, i, STATES.lock().ok()?[p.mode][i]))
}
pub(super) fn active(p: &Pair) -> Option<(usize, usize, Choice)> {
    let (a, i, s) = get(p)?;
    (s.season != 0).then_some((a, i, s.c))
}
pub(super) unsafe fn edit(menu: usize, p: &Pair, id: u32, right: bool) -> bool {
    let Some((a, i, mut st)) = get(p) else {
        return false;
    };
    if id == SEASON {
        let Some((r, v)) = find(menu, weather_id(p)) else {
            return false;
        };
        if st.season == 0 {
            st.original = (safe_read_u32(v + 0x28).unwrap_or(0) as usize).min(5);
        }
        st.season = step(st.season, 5, right);
        if st.season == 0 {
            log_debug(&format!("[5Z2] ORIGINAL {} idx={}", KEYS[i], st.original));
            restore(menu, p);
            if safe_read_u32(v + 0x30) == Some((a + 0x2b8 + 40 * p.index as usize) as u32) {
                notify(menu, r, v, st.original);
            }
        } else {
            st.c.0[0] = st.season - 1;
        }
    } else if st.season != 0 {
        st.c.cycle(id, right);
    } else {
        return false;
    }
    if let Ok(mut states) = STATES.lock() {
        states[p.mode][i] = st;
    }
    true
}
pub(super) fn seasons() -> &'static [usize; 5] {
    static TABLE: OnceLock<[usize; 5]> = OnceLock::new();
    TABLE.get_or_init(|| {
        let t = labels();
        [
            t.stock[0],
            t.seasons[0],
            t.seasons[1],
            t.seasons[2],
            t.seasons[3],
        ]
    })
}
pub(super) fn supported(p: &Pair) -> bool {
    get(p).is_some()
}
fn resolve(folder: &std::path::Path, i: usize, c: Choice) -> Option<Run> {
    let key = KEYS[i];
    let [s, t, w, z] = c.0;
    let tag = format!("{s}{t}{}", if s == 3 { z } else { w });
    let text = fs::read_to_string(folder.join("profiles.tsv")).ok()?;
    let mut row = text
        .lines()
        .find(|l| l.starts_with(&tag))?
        .split_whitespace();
    if row.next()? != tag || row.next()? != c.slot() {
        return None;
    }
    let idx = row.next()?.parse::<u8>().ok()?;
    let snow = row.next()?.parse::<u8>().ok()?;
    let profile = row.next()?.to_owned();
    let path = folder.join(format!("{key}_{idx}.bin"));
    if snow > 3 || idx >= 47 || path.metadata().ok()?.len() != 1344 {
        return None;
    }
    Some(Run {
        key,
        slot: c.slot(),
        native_slot: transport(i, c.slot()),
        profile,
        path: path.to_str()?.into(),
        snow,
        season: s,
    })
}
pub(crate) fn clear() {
    if let Ok(mut run) = RUN.lock() {
        *run = None;
    }
}
type Materials = std::collections::HashMap<String, CString>;
static TABLE_5Z3: OnceLock<Option<Materials>> = OnceLock::new();
fn materials(folder: &std::path::Path) -> Option<Materials> {
    let mut map = Materials::new();
    for row in fs::read_to_string(folder.join("materials.tsv"))
        .ok()?
        .lines()
    {
        let (route, id) = row.rsplit_once('\t')?;
        if id.len() != 64 || !id.bytes().all(|x| x.is_ascii_hexdigit()) {
            return None;
        }
        let path = folder.join(format!("{id}.fsp"));
        if map
            .insert(route.to_owned(), CString::new(path.to_str()?).ok()?)
            .is_some()
        {
            return None;
        }
    }
    Some(map)
}
fn lookup<'a>(map: &'a Materials, r: &Run, low: &str) -> Option<&'a CString> {
    let mut parts = low.rsplit(['/', '\\']);
    let file = parts.next()?;
    if parts.next()? != r.key {
        return None;
    }
    let quality = parts.next()?;
    if !matches!(quality, "maps_high" | "maps_low") {
        return None;
    }
    map.get(&format!("{}\t{quality}/{}/{file}", r.season, r.key))
}
pub(crate) fn texture(low: &str) -> Option<&'static CString> {
    let map = TABLE_5Z3.get()?.as_ref()?;
    let run = RUN.lock().ok()?;
    let r = run.as_ref()?;
    let dest = lookup(map, r, low)?;
    let season = r.season;
    drop(run);
    log_debug(&format!("[5Z3] season={season} {low}"));
    Some(dest)
}
pub(super) fn start(i: usize, c: Choice) {
    let r = resolve(std::path::Path::new("Jobs/OEM5Z2"), i, c);
    if let Some(ref r) = r {
        if TABLE_5Z3
            .get_or_init(|| {
                if fs::read("Jobs/5z3.enabled").as_deref().ok() != Some(b"1") {
                    return None;
                }
                let m = materials(std::path::Path::new("Jobs/OEM5Z3"));
                if m.is_none() {
                    log_debug("[5Z3] missing manifest, native materials");
                }
                m
            })
            .is_some()
        {
            log_debug(&format!("[5Z3] GO {} season={}", r.key, r.season));
        }
        log_debug(&format!(
            "[5Z2] GO {} {:?} {} profile={} snow={}",
            r.key, c, r.slot, r.profile, r.snow
        ));
    } else {
        log_debug("[5Z2] missing profile, native fallback");
    }
    if let Ok(mut run) = RUN.lock() {
        *run = r;
    }
}
impl Run {
    fn matches(&self, path: &str) -> bool {
        path.rsplit(['/', '\\'])
            .next()
            .is_some_and(|name| name == format!("{}_weather_{}.bin", self.key, self.native_slot))
    }
}
pub(crate) fn asset(low: &str) -> Option<CString> {
    let r = RUN.lock().ok()?.clone()?;
    if !r.matches(low) {
        log_debug(&format!(
            "[5Z2] native read {low}, expected {} {}",
            r.key, r.slot
        ));
        return None;
    }
    log_debug(&format!("[5Z2] file {low} -> {} ({})", r.path, r.profile));
    CString::new(r.path).ok()
}
fn grip_for(season: usize, slot: &str) -> Option<[u8; 5]> {
    let wet = matches!(slot, "wet" | "rain");
    match (season, wet) {
        // Relative to dry 5U.3b so OEM Materials.bin is not double-penalized.
        (3, true) => Some([69, 87, 87, 90, 55]),
        (3, false) => Some([80, 88, 88, 92, 55]),
        (_, true) => Some([78, 90, 83, 93, 85]),
        _ => None,
    }
}
pub(crate) fn grip(original: &str) -> Option<[u8; 5]> {
    let r = RUN.lock().ok()?.clone()?;
    let stem = std::path::Path::new(original).file_stem()?.to_str()?;
    if !stem.eq_ignore_ascii_case(&format!("{}_meta", r.key)) {
        return None;
    }
    grip_for(r.season, r.slot)
}
pub(crate) fn climate(original: &str) -> Option<u8> {
    let r = RUN.lock().ok()?.clone()?;
    let stem = std::path::Path::new(original).file_stem()?.to_str()?;
    if !stem.eq_ignore_ascii_case(&format!("{}_meta", r.key)) {
        return None;
    }
    Some(
        8 | r.snow
            | if matches!(r.slot, "rain" | "wet") {
                4
            } else {
                0
            },
    )
}

pub(in crate::track_type) fn selected(p: &Pair) -> bool {
    active(p).is_some()
}

#[test]
fn grip_for_5z4() {
    for s in 0..3 {
        assert_eq!(grip_for(s, "sunny"), None);
        assert_eq!(grip_for(s, "cloudy"), None);
        assert_eq!(grip_for(s, "wet"), Some([78, 90, 83, 93, 85]));
        assert_eq!(grip_for(s, "rain"), Some([78, 90, 83, 93, 85]));
    }
    assert_eq!(grip_for(3, "sunny"), Some([80, 88, 88, 92, 55]));
    assert_eq!(grip_for(3, "cloudy"), Some([80, 88, 88, 92, 55]));
    assert_eq!(grip_for(3, "wet"), Some([69, 87, 87, 90, 55]));
    assert_eq!(grip_for(3, "rain"), Some([69, 87, 87, 90, 55]));
    clear();
    assert_eq!(grip(r".\Data\Tracks\real80_meta.fso"), None);
}

#[test]
fn profiles_5z2() {
    let Ok(root) = std::env::var("BSR_5Y_READONLY") else {
        return;
    };
    let folder = std::path::Path::new(&root).join("Jobs/OEM5Z2");
    let mut n = 0;
    for i in 0..KEYS.len() {
        for s in 0..4 {
            for t in 0..2 {
                for w in 0..(if s == 3 { 8 } else { 7 }) {
                    let c = Choice([s, t, w.min(6), w]);
                    let r = resolve(&folder, i, c).unwrap();
                    assert!(r.matches(&format!(
                        "data/tracks/{}_weather_{}.bin",
                        KEYS[i],
                        transport(i, c.slot())
                    )));
                    assert!(!r.matches(&format!(
                        "data/tracks/{}_weather_{}.bin",
                        KEYS[(i + 1) % KEYS.len()],
                        transport(i, c.slot())
                    )));
                    assert!(!r.matches("data/tracks/zz0003_weather_sunny.bin"));
                    assert_eq!(
                        r.snow,
                        if s == 3 {
                            [0, 0, 0, 1, 1, 2, 3, 2][w]
                        } else {
                            0
                        }
                    );
                    n += 1;
                }
            }
        }
    }
    assert_eq!(n, 464);
    println!("5Z2 verified {n} track variants");
}

#[test]
fn routes_5z3() {
    let Ok(root) = std::env::var("BSR_5Y_READONLY") else {
        return;
    };
    let jobs = std::path::Path::new(&root).join("Jobs");
    let map = materials(&jobs.join("OEM5Z3")).unwrap();
    for (idx, key) in KEYS.iter().enumerate() {
        for s in 0..4 {
            let r = resolve(&jobs.join("OEM5Z2"), idx, Choice([s, 0, 0, 0])).unwrap();
            assert_eq!(r.season, s);
            for quality in ["maps_high", "maps_low"] {
                let prefix = format!("{s}\t{quality}/{key}/");
                let file = map.keys().find_map(|k| k.strip_prefix(&prefix)).unwrap();
                let path = format!(r".\data\{quality}\{key}\{file}");
                let target = lookup(&map, &r, &path).unwrap();
                assert!(std::path::Path::new(target.to_str().unwrap()).is_file());
                assert_eq!(lookup(&map, &r, &path.replace('\\', "/")), Some(target));
                for other in [KEYS[(idx + 1) % KEYS.len()], "zz0003", "unknown"] {
                    assert!(lookup(&map, &r, &path.replace(key, other)).is_none());
                }
            }
        }
    }
    clear();
    assert!(RUN.lock().unwrap().is_none());
}

// OEM records follow the named circuit, independent of catalogue order.
pub(in crate::track_type) unsafe fn record(menu:usize,p:&Pair,starting:bool)->Option<(&'static str,u32)> {
    let (a,i,st)=get(p)?;
    let name=KEYS[i];
    if st.season!=0 {
        let [season,day,winterless,winter]=st.c.0;
        if starting {
            let run=RUN.lock().ok()?;
            let active=run.as_ref()?;
            if active.key!=name || active.season!=season || active.slot!=st.c.slot(){return None;}
        }
        let weather=if season==3 {winter} else {winterless};
        return Some((name,(season*100+day*10+weather) as u32));
    }
    let (_,v)=find(menu,weather_id(p))?;
    let slot=safe_read_u32(v+0x28)? as usize;
    let count=safe_read_u32(v+0x2c)? as usize;
    if slot>=count || count>6 {return None;}
    if single(i) {return Some((name,400));}
    if slot==5 {return Some((name,405));}
    let code=["sunny","sunset","cloudy","wet","rain"].iter()
        .position(|s|native(a,p.index,s)==Some(slot))?;
    Some((name,400+code as u32))
}

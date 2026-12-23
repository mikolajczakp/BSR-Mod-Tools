//! 5W.3 custom personal bests, one local library shared by both modes.
#[path="browser.rs"]
pub(crate) mod browser;
use crate::{direction_value, log_debug};
use std::{
    fs,
    io::{self, Write},
    path::{Path, PathBuf},
    sync::{Mutex, OnceLock},
};
#[derive(Default)]
struct Lap {
    start: Option<f32>,
    next: u32,
    last: f32,
}
impl Lap {
    fn feed(&mut self, ev: u32, i: u32, t: f32, n: u32) -> Option<u32> {
        if t < self.last || !(3..=128).contains(&n) {
            self.start = None;
        }
        self.last = t;
        match (ev, i) {
            // CP0 emits a gate event followed by a lap event at the same clock.
            (1, 0) => {}
            (1, j) if j == self.next && j < n.saturating_sub(1) => self.next += 1,
            (0, 0) => {
                let prev = self.start.replace(t);
                let complete = self.next == n.saturating_sub(1);
                self.next = 1;
                let seconds = t - prev?;
                if complete && seconds > 3. && seconds < 3600. {
                    return Some((seconds * 1000.).round() as u32);
                }
            }
            _ => self.start = None,
        }
        None
    }
}
fn read(path: &Path) -> io::Result<Option<u32>> {
    match fs::read_to_string(path) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
        Ok(s) => s
            .trim()
            .parse::<u32>()
            .ok()
            .filter(|v| (3000..=3600000).contains(v))
            .map(Some)
            .ok_or_else(|| io::Error::from(io::ErrorKind::InvalidData)),
    }
}
fn save(path: &Path, ms: u32) -> io::Result<()> {
    let tmp = path.with_extension("tmp");
    let mut f = fs::File::create(&tmp)?;
    writeln!(f, "{ms}")?;
    f.sync_all()?;
    drop(f);
    fs::rename(tmp, path)
}
#[test]
fn gates() {
    let mut l = Lap::default();
    for (ev, i, t) in [
        (0, 0, 1.),
        (1, 1, 7.),
        (2, 2, 8.),
        (0, 0, 10.),
        (1, 2, 13.),
        (0, 0, 20.),
        (1, 1, 25.),
        (1, 2, 30.),
        (1, 0, 40.),
    ] {
        assert_eq!(l.feed(ev, i, t, 4), None);
    }
    assert_eq!(l.feed(0, 0, 40., 4), Some(20000));
    l.feed(1, 1, 42., 4);
    l.feed(1, 2, 45., 4);
    assert_eq!(l.feed(0, 0, 1., 4), None);
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Selection {
    pub oem: Option<&'static str>,
    pub pos: usize,
    pub class: u32,
    pub dir: i32,
    pub tag: u32,
    pub practice: bool,
}
impl Selection {
    fn group(self) -> &'static str {
        match (self.tag / 100, self.tag % 10) {
            (4,0..=2) => "dry",
            (4,3..=4) => "wet",
            (4,5) => "random",
            (3, 3 | 7) => "slush",
            (3, _) => "snow",
            (0..=2, 4..=6) => "wet",
            _ => "dry",
        }
    }
    fn path(self, uid: &str) -> Option<PathBuf> {
        if uid.len() != 64
            || !uid.bytes().all(|c| c.is_ascii_hexdigit())
            || !(0..4).contains(&self.dir)
            || self.tag > 317
            || self.tag % 100 >= 20
            || self.tag % 10 > if self.tag >= 300 { 7 } else { 6 }
        {
            return None;
        }
        Some(PathBuf::from(format!(
            "Records/{uid}-c{}-d{}-{}.ms",
            self.class,
            self.dir,
            self.group()
        )))
    }
    fn valid_tag(self) -> bool {
        (self.oem.is_some() && (400..=405).contains(&self.tag)) ||
        (self.tag<=317 && self.tag%100<20 && self.tag%10<=if self.tag>=300 {7}else{6})
    }
    fn file(self) -> Option<PathBuf> {
        if let Some(key)=self.oem {
            if !crate::track_type::climate::oem::KEYS.contains(&key) || !self.valid_tag() || !(0..4).contains(&self.dir) {return None;}
            let mode=if self.tag>=400 {"original"}else{"season"};
            return Some(PathBuf::from(format!("Records/oem-{key}-c{}-d{}-{mode}-{}.ms",self.class,self.dir,self.group())));
        }
        static IDS: OnceLock<Vec<String>> = OnceLock::new();
        let ids = IDS.get_or_init(|| {
            fs::read_to_string("climate.tsv")
                .unwrap_or_default()
                .lines()
                .map(|l| l.split_once('\t').map_or("", |r| r.0).to_owned())
                .collect()
        });
        self.path(ids.get(self.pos)?)
    }
}
static CARD: Mutex<Option<(Selection, String)>> = Mutex::new(None);
pub fn card(sel: Selection) -> String {
    let Ok(mut cache) = CARD.lock() else {
        return "BEST  N/A".into();
    };
    if let Some((old, text)) = cache.as_ref() {
        if *old == sel {
            return text.clone();
        }
    }
    let text = match sel.file().and_then(|p| read(&p).ok()) {
        Some(Some(t)) => format!("BEST  {}:{:02}.{:03}", t / 60000, t / 1000 % 60, t % 1000),
        Some(None) => "BEST  --".into(),
        None => "BEST  N/A".into(),
    };
    *cache = Some((sel, text.clone()));
    text
}
#[derive(Default, Copy, Clone)]
struct Session {
    last: Option<u32>,
    best: Option<u32>,
    delta: Option<i32>,
    split: bool,
}
pub fn session() -> Option<(Option<(f32, bool)>, Option<f32>, Option<f32>)> {
    let s = RUN.lock().ok()?.as_ref()?.session;
    let sec = |v: u32| v as f32 / 1000.;
    Some((
        s.delta.map(|v| (v as f32 / 1000., !s.split)),
        s.last.map(sec),
        s.best.map(sec),
    ))
}
struct Run {
    tape: crate::replay::Tape,
    sel: Selection,
    path: PathBuf,
    best: Option<u32>,
    lap: Lap,
    grid: Option<(usize, usize)>,
    session: Session,
    current: Vec<u32>,
    reference: Vec<u32>,
}
static NEXT: Mutex<Option<Selection>> = Mutex::new(None);
static RUN: Mutex<Option<Run>> = Mutex::new(None);
pub fn arm(sel: Option<Selection>) {
    browser::close();
    if let Ok(mut next) = NEXT.lock() {
        *next = sel;
    }
}
fn open_run(sel: Selection, meta: &str) -> Option<Run> {
    if sel.dir!=direction_value(){return None;}
    let source=Path::new(meta);
    let key=if let Some(key)=sel.oem {
        if !source.file_name()?.to_str()?.eq_ignore_ascii_case(&format!("{key}_meta.fso"))
            || !source.parent()?.file_name()?.to_str()?.eq_ignore_ascii_case("tracks"){return None;}
        key
    }else{
        let key=source.parent()?.file_name()?.to_str()?;
        if key!=format!("zz{:04x}",sel.pos+1) || fs::read(format!("Jobs/{key}.ready")).ok()? != format!("{:03}",sel.tag).as_bytes(){return None;}
        key
    };
    let path = sel.file()?;
    let best = read(&path).ok()?;
    log_debug(&format!(
        "[5W3] LOAD {key} {sel:?} {path:?} best_ms={best:?}"
    ));
    let reference = fs::read_to_string(path.with_extension("splits"))
        .ok()
        .filter(|s| s.len() < 1500)
        .and_then(|s| {
            s.split_whitespace()
                .map(|n| n.parse::<u32>().ok())
                .collect::<Option<Vec<_>>>()
        })
        .filter(|v| !v.is_empty() && v.last().copied() == best && v.windows(2).all(|p| p[0] < p[1]))
        .unwrap_or_default();
    Some(Run {
        tape: crate::replay::Tape::load(&path, best),
        sel,
        path,
        best,
        lap: Lap::default(),
        grid: None,
        session: Session::default(),
        current: Vec::new(),
        reference,
    })
}
pub fn load(meta: Option<&str>) {
    let sel = NEXT.lock().ok().and_then(|mut n| n.take());
    if let (Some(s),Some(m))=(sel,meta) {
        if let Some(key)=s.oem {
            if !s.practice && s.dir==direction_value() && s.valid_tag() {
                crate::pace::load_oem(key,m,s.dir,s.tag);
            }
        }
    }
    if let Ok(mut active) = RUN.lock() {
        *active = sel.zip(meta).and_then(|(s, m)| open_run(s, m));
        crate::trace6::track(meta,active.as_ref().map(|r| r.sel));
        if sel.is_some() && active.is_none() {
            log_debug("[5W3] No matching selection, records disabled");
        }
    }
}
pub fn grid(race: usize, player: usize) {
    if let Ok(mut active) = RUN.lock() {
        if let Some(s) = active.as_mut() {
            s.grid = Some((race, player));
            s.lap = Lap::default();
        }
    }
}
impl Run {
    fn accept(&mut self, ms: u32) -> io::Result<bool> {
        self.session.last = Some(ms);
        self.session.best = Some(self.session.best.unwrap_or(ms).min(ms));
        self.session.split = false;
        self.session.delta = self.best.map(|old| ms as i32 - old as i32);
        if self.best.is_some_and(|b| b <= ms) {
            return Ok(false);
        }
        save(&self.path, ms)?;
        self.best = Some(ms);
        self.reference = self.current.clone();
        let data = self
            .reference
            .iter()
            .copied()
            .chain([ms])
            .map(|v| v.to_string())
            .collect::<Vec<_>>()
            .join(" ");
        if let Err(e) = fs::write(self.path.with_extension("splits"), data) {
            log_debug(&format!("[5W3] split save failed {e}"))
        }
        if let Ok(mut c) = CARD.lock() {
            *c = None;
        }
        Ok(true)
    }
}
unsafe fn position(player: usize) -> Option<[f32; 3]> {
    if cfg!(test) {
        return None;
    }
    crate::diagrec::car_pos(player).map(|(x, y, z)| [x, y, z])
}
pub fn clock(t: f32) {
    let Ok(mut lock) = RUN.try_lock() else { return };
    let Some(s) = lock.as_mut() else { return };
    if let Some(start) = s.lap.start {
        if t < start {
            s.lap = Lap::default();
            s.current.clear();
        } else {
            s.tape.clock = t - start;
        }
    }
}
pub fn sample(player: usize, t: f32, pos: [f32; 3]) {
    let Ok(mut lock) = RUN.try_lock() else { return };
    let Some(s) = lock.as_mut() else { return };
    if let Some(start) = s.lap.start {
        s.tape.sample(player, t - start, pos);
    }
}
pub fn ghost() -> Option<([f32; 3], [f32; 2])> {
    let lock = RUN.try_lock().ok()?;
    let s = lock.as_ref()?;
    s.lap.start?;
    if !s.sel.practice || !browser::ghost_enabled() {
        return None;
    }
    s.tape.pose()
}
pub unsafe fn checkpoint(race: usize, cp: usize, player: usize, ev: u32, i: u32, t: f32) {
    let Ok(mut active) = RUN.lock() else { return };
    let Some(s) = active.as_mut() else { return };
    if s.sel.practice {
        if crate::safe_read_u32(cp + 12) != Some(1)
            || crate::cp_roster(cp).first().map(|p| p.1) != Some(player)
        {
            return;
        }
    } else if s.grid != Some((race, player)) {
        return;
    }
    if ev == 1 && i > 0 && i == s.lap.next && t >= s.lap.last {
        if let Some(start) = s.lap.start {
            let at = ((t - start) * 1000.).round() as u32;
            s.current.push(at);
            s.session.split = true;
            s.session.delta = s
                .reference
                .get(i as usize - 1)
                .map(|v| at as i32 - *v as i32);
        }
    }
    let elapsed = t - s.lap.start.unwrap_or(t);
    if let Some(ms) = s
        .lap
        .feed(ev, i, t, crate::safe_read_u32(cp + 28).unwrap_or(0))
    {
        let result = s.accept(ms);
        let pb = matches!(result, Ok(true));
        if let Err(e) = crate::replay::history(&s.path, s.sel, ms, pb) {
            log_debug(&format!("[5X1] history failed {e}"))
        }
        if pb {
            let end = s.tape.clock;
            match s.tape.finish(&s.path, ms, elapsed, position(player)) {
                Ok(()) => log_debug(&format!("[5X1] ghost saved ms={ms}")),
                Err(e) => log_debug(&format!("[5X1] ghost skipped at {end} {e}")),
            }
        }
        match result {
            Ok(true) => log_debug(&format!("[5W3] SAVE {:?} ms={ms}", s.path)),
            Ok(false) => {}
            Err(e) => log_debug(&format!("[5W3] save failed {e}")),
        }
    }
    if ev == 0 && i == 0 {
        s.tape.begin(player, position(player));
    }
    if ev == 0 || s.lap.start.is_none() {
        s.current.clear();
    }
    if s.lap.start.is_none() {
        s.session.delta = None;
    }
}

#[test]
fn variants() {
    let s = Selection {
        oem: None,
        pos: 0,
        tag: 0,
        class: 0,
        dir: 0,
        practice: false,
    };
    let uid = "a".repeat(64);
    let path = s.path(&uid).unwrap();
    assert_eq!(
        path,
        Selection {
            pos: 14,
            practice: true,
            ..s
        }
        .path(&uid)
        .unwrap()
    );
    assert_ne!(path, s.path(&"b".repeat(64)).unwrap());
    let mut paths = std::collections::HashSet::new();
    for dir in 0..4 {
        for class in 0..13 {
            for tag in 0..=317 {
                if let Some(p) = (Selection {
                    dir,
                    class,
                    tag,
                    ..s
                })
                .path(&uid)
                {
                    paths.insert(p);
                }
            }
        }
    }
    assert_eq!(paths.len(), 4 * 13 * 4);
    assert!(s.path("../").is_none());
    for (tag, group) in [
        (0, "dry"),
        (111, "dry"),
        (213, "dry"),
        (4, "wet"),
        (216, "wet"),
        (300, "snow"),
        (315, "snow"),
        (303, "slush"),
        (317, "slush"),
    ] {
        assert_eq!(Selection { tag, ..s }.group(), group);
    }
}
#[test]
fn disk() {
    let root = std::env::current_dir().unwrap().join(format!(
        "pb-{}",
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&root).unwrap();
    let sel = Selection {
        oem: None,
        pos: 0,
        tag: 0,
        class: 0,
        dir: 0,
        practice: false,
    };
    let path = root.join("best.ms");
    let mut s = Run {
        tape: Default::default(),
        sel,
        path: path.clone(),
        best: None,
        lap: Lap::default(),
        grid: None,
        session: Session::default(),
        current: Vec::new(),
        reference: Vec::new(),
    };
    for (time, changed) in [(40200, true), (40700, false), (40200, false), (39950, true)] {
        assert_eq!(s.accept(time).unwrap(), changed);
    }
    drop(s);
    assert_eq!(read(&path).unwrap(), Some(39950));
    assert_eq!(read(&root.join("other.ms")).unwrap(), None);
}

#[test]
fn race_to_card() {
    let old = std::env::current_dir().unwrap();
    let dir = old.join(format!(
        "sim-{}",
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&dir).unwrap();
    fs::create_dir(dir.join("Records")).unwrap();
    fs::create_dir(dir.join("Jobs")).unwrap();
    fs::copy(old.join("../../BSR_Diagnostics/5X2/Game/climate.tsv"), dir.join("climate.tsv")).unwrap();
    std::env::set_current_dir(&dir).unwrap();
    let player = 0x100000;
    let car = [0usize, 0, 0, player];
    let mut entry = [0usize; 44];
    entry[0] = car.as_ptr() as usize;
    let entries = [entry.as_ptr() as usize];
    let cp = [0usize, 0, 0, 1, 0, entries.as_ptr() as usize, 0, 4];
    for (pos,oem) in (0..4).map(|pos|(pos,None)).chain(crate::track_type::climate::oem::KEYS.iter().copied().map(Some).enumerate()) {
        let (tag,meta)=if let Some(key)=oem {
            (if pos%2==0 {403} else {317},format!("Data/Tracks/{key}_meta.fso"))
        }else{
            let key=format!("zz{:04x}",pos+1);
            let tag=[0,106,210,317][pos];
            fs::write(format!("Jobs/{key}.ready"),format!("{tag:03}")).unwrap();
            (tag,format!("Data/Tracks/{key}/{key}_meta.fso"))
        };
        for practice in [true, false] {
            let sel = Selection {
                oem,
                pos,
                tag,
                practice,
                dir: direction_value(),
                class: 0,
            };
            if oem.is_some(){assert!(open_run(sel,"Data/Tracks/wrong_meta.fso").is_none());}
            arm(Some(sel));
            load(Some(&meta));
            if !practice {
                grid(111, player)
            }
            let before = card(sel);
            assert_eq!(
                before,
                if practice {
                    "BEST  --"
                } else {
                    "BEST  0:40.000"
                }
            );
            for who in [player + 1, player] {
                let end = if who != player {
                    20.
                } else if practice {
                    41.
                } else {
                    40.
                };
                for (e, i, t) in [
                    (0, 0, 1.),
                    (1, 1, 5.),
                    (1, 2, 10.),
                    (1, 0, end),
                    (0, 0, end),
                ] {
                    unsafe {
                        checkpoint(111, cp.as_ptr() as usize, who, e, i, t);
                    }
                }
                if who == player && !practice {
                    assert_eq!(session().unwrap().0, Some((-1., true)));
                }
                if who != player {
                    assert_eq!(card(sel), before);
                }
            }
            assert_eq!(
                card(sel),
                if practice {
                    "BEST  0:40.000"
                } else {
                    "BEST  0:39.000"
                }
            );
            assert_eq!(card(Selection { class: 1, ..sel }), "BEST  --");
            load(None);
            assert!(RUN.lock().unwrap().is_none());
        }
    }
    std::env::set_current_dir(old).unwrap();
}

#[test]
fn official_identities() {
    let mut seen=std::collections::HashSet::new();
    for &key in &crate::track_type::climate::oem::KEYS {
        for class in 0..13 {
            for dir in 0..4 {
                for tag in [0,4,300,303,400,403,405] {
                    let s=Selection{oem:Some(key),pos:0,class,dir,tag,practice:true};
                    assert!(seen.insert(s.file().unwrap()));
                    assert_eq!(s.file(),Selection{pos:99,practice:false,..s}.file());
                    assert!(Selection{oem:Some("../other"),..s}.file().is_none());
                }
            }
        }
    }
    assert_eq!(seen.len(),2912);
}

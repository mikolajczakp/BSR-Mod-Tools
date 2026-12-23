//! Read-only browser on the custom card. No writes to records or menu memory.
use super::{read, Selection};
use std::{
    fs::File,
    io::{BufRead, BufReader},
    path::Path,
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
};
static GHOST: AtomicBool = AtomicBool::new(true);
pub fn ghost_enabled() -> bool {
    GHOST.load(Ordering::Relaxed)
}
static PANEL: Mutex<Option<Panel>> = Mutex::new(None);
pub fn close() {
    if let Ok(mut p) = PANEL.lock() {
        *p = None;
    }
}
const GROUPS: [(&str, u32); 4] = [("DRY", 0), ("WET", 4), ("SNOW", 300), ("SLUSH", 303)];
fn groups(sel: Selection) -> &'static [(&'static str,u32)] {
    if sel.tag>=400 {&[("DRY",400),("WET",403),("RANDOM",405)]}else{&GROUPS}
}
fn time(ms: u32) -> String {
    format!("{}:{:02}.{:03}", ms / 60000, ms / 1000 % 60, ms % 1000)
}
struct Lap {
    tag: u32,
    practice: bool,
    ms: u32,
    pb: bool,
}
fn parse(s: &str, sel: Selection) -> Option<Lap> {
    let mut f = s.split(',');
    f.next()?.parse::<u64>().ok()?;
    let practice = match f.next()? {
        "practice" => true,
        "quick_race" => false,
        _ => return None,
    };
    let code = f.next()?;
    let tag = code.parse::<u32>().ok()?;
    let ms = f.next()?.parse().ok()?;
    let pb = f.next()?.parse().ok()?;
    if f.next().is_some()
        || code.len() != 3
        || !(Selection {tag,..sel}).valid_tag()
        || (tag>=400)!=(sel.tag>=400)
        || (Selection { tag, ..sel }).group() != sel.group()
        || !(3000..=3600000).contains(&ms)
    {
        return None;
    }
    Some(Lap {
        tag,
        practice,
        ms,
        pb,
    })
}
#[derive(Default)]
struct Data {
    best: [Option<u32>; 4],
    ghost: bool,
    laps: Vec<Lap>,
    error: bool,
}
impl Data {
    fn load(
        sel: Selection,
        path: &Path,
        resolve: impl Fn(Selection) -> Option<std::path::PathBuf>,
    ) -> Self {
        let mut d = Self::default();
        let mut best = None;
        for (i, &(_, tag)) in groups(sel).iter().enumerate() {
            let key = Selection { tag, ..sel };
            let Some(file) = resolve(key) else {
                d.error = true;
                continue;
            };
            match read(&file) {
                Ok(v) => d.best[i] = v,
                Err(_) => d.error = true,
            }
            if key.group() == sel.group() {
                best = d.best[i];
            }
        }
        d.ghost = best.is_some() && crate::replay::Tape::load(path, best).available();
        match File::open(path.with_extension("csv")) {
            Ok(file) => {
                for row in BufReader::new(file).lines() {
                    let Ok(s) = row else {
                        d.error = true;
                        break;
                    };
                    if s.starts_with("unix_ms,") {
                        continue;
                    }
                    if let Some(l) = parse(&s, sel) {
                        d.laps.push(l)
                    } else {
                        d.error = true;
                    }
                }
            }
            Err(e) => {
                if e.kind() != std::io::ErrorKind::NotFound {
                    d.error = true
                }
            }
        }
        d.laps.reverse();
        d
    }
}
#[derive(Default)]
struct Panel {
    sel: Option<Selection>,
    data: Data,
    history: bool,
    exact: bool,
    page: usize,
    visible: Vec<usize>,
    best: Option<u32>,
}
impl Panel {
    fn filter(&mut self, tag: u32) {
        self.page = 0;
        self.visible.clear();
        self.best = None;
        for (i, l) in self.data.laps.iter().enumerate() {
            if !self.exact || l.tag == tag {
                self.visible.push(i);
                self.best = Some(self.best.unwrap_or(l.ms).min(l.ms));
            }
        }
    }
    fn rows(&mut self, sel: Selection, count: usize, keys: u8) -> Vec<(bool, String)> {
        let group = sel.group().to_ascii_uppercase();
        let dir = ["NORMAL", "REV", "MIRROR", "MIR REV"][sel.dir as usize];
        let prefix=if sel.tag>=400 {"ORI "}else{""};
        let mut v = vec![(false, format!("{prefix}{} / {}", dir, group))];
        if !self.history {
            for (i, &(name, _)) in groups(sel).iter().enumerate() {
                v.push((
                    name == group,
                    format!(
                        "{}  {}",
                        name,
                        self.data.best[i].map(time).unwrap_or_else(|| "--".into())
                    ),
                ));
            }
            if sel.practice {
                if self.data.ghost && keys & 8 != 0 {
                    GHOST.fetch_xor(true, Ordering::Relaxed);
                }
                let status = if !self.data.ghost {
                    "GHOST  --"
                } else if ghost_enabled() {
                    "G  GHOST  BEST"
                } else {
                    "G  GHOST  OFF"
                };
                v.push((false, status.into()));
            }
            v.push((false, format!("H  HISTORY  {}", self.data.laps.len())));
            if self.data.error {
                v.push((true, "READ ERROR".into()));
            }
            v.push((false, "R  MAP".into()));
        } else {
            if keys & 4 != 0 {
                self.exact = !self.exact;
                self.filter(sel.tag);
            }
            let size = (count.saturating_sub(6) / 2).max(1);
            let pages = self.visible.len().div_ceil(size).max(1);
            if keys & 16 != 0 {
                self.page = self.page.saturating_sub(1);
            }
            if keys & 32 != 0 {
                self.page += 1;
            }
            self.page = self.page.min(pages - 1);
            v.push((
                false,
                if self.exact {
                    "F  EXACT".into()
                } else {
                    "F  GROUP".into()
                },
            ));
            v.push((
                true,
                format!(
                    "FAST  {}",
                    self.best.map(time).unwrap_or_else(|| "--".into())
                ),
            ));
            v.push((
                false,
                format!("LAPS  {}   {}/{}", self.visible.len(), self.page + 1, pages),
            ));
            if self.visible.is_empty() {
                v.push((false, "NO LAPS".into()));
            }
            for &i in self.visible.iter().skip(self.page * size).take(size) {
                let l = &self.data.laps[i];
                v.push((false, conditions(l.tag)));
                v.push((
                    l.pb,
                    format!("{}  {}", if l.practice { "PR" } else { "QR" }, time(l.ms)),
                ));
            }
            v.push((false, "PGUP / PGDN".into()));
            v.push((false, if sel.oem.is_some() {"H BEST  R CLOSE".into()}else{"H  BEST   R  MAP".into()}));
        }
        v
    }
}
// R / H / F / G / Page Up / Page Down. Sample only while drawing a custom menu.
pub unsafe fn view(sel: Selection, count: usize) -> Option<(bool, Vec<(bool, String)>)> {
    static PREV: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0);
    let mut down = 0;
    if crate::freecam::game_has_focus() {
        for (i, key) in [0x52, 0x48, 0x46, 0x47, 0x21, 0x22].iter().enumerate() {
            if crate::GetAsyncKeyState(*key) < 0 {
                down |= 1 << i;
            }
        }
    }
    let keys = down & !PREV.swap(down, Ordering::Relaxed);
    let mut state = PANEL.try_lock().ok()?;
    if keys & 1 != 0 {
        if state.is_some() {
            *state = None;
            return None;
        }
        *state = Some(Panel::default());
    }
    let panel = state.as_mut()?;
    if panel.sel != Some(sel) {
        let path = sel.file()?;
        panel.data = Data::load(sel, &path, Selection::file);
        panel.sel = Some(sel);
        panel.filter(sel.tag);
        crate::log_debug(&format!(
            "[5Y] OPEN {sel:?} laps={} ghost={} error={}",
            panel.data.laps.len(),
            panel.data.ghost,
            panel.data.error
        ));
    }
    if keys & 2 != 0 {
        panel.history = !panel.history;
    }
    let rows = panel.rows(sel, count, keys);
    if keys != 0 {
        crate::log_debug(&format!(
            "[5Y] history={} exact={} page={} ghost_enabled={}",
            panel.history,
            panel.exact,
            panel.page + 1,
            ghost_enabled()
        ));
    }
    Some((panel.history, rows))
}

fn conditions(tag: u32) -> String {
    if tag>=400 {
        return format!("ORIG {}",["SUN","SUNSET","CLOUD","WET","RAIN","RANDOM"][(tag-400) as usize]);
    }
    let season = ["SPR", "SUM", "AUT", "WIN"][(tag / 100) as usize];
    let hour = if tag % 100 >= 10 { "E" } else { "D" };
    let weather = if tag >= 300 {
        [
            "SUN", "CLOUD", "FOG", "WET SNOW", "LIGHT", "MOD SNOW", "HEAVY", "WET+SNOW",
        ][(tag % 10) as usize]
    } else {
        ["SUNNY", "L CLOUD", "CLOUD", "FOG", "WET", "RAIN", "STORM"][(tag % 10) as usize]
    };
    format!("{season} {hour} {weather}")
}
#[cfg(test)]
mod tests {
    use super::*;
    fn sample() -> Selection {
        Selection {
            oem: None,
            pos: 2,
            class: 0,
            tag: 0,
            dir: 0,
            practice: true,
        }
    }
    #[test]
    fn official_restart() {
        let root=std::env::temp_dir().join(format!("oem-pb-{}",std::process::id()));
        std::fs::create_dir(&root).unwrap();
        std::fs::create_dir(root.join("Records")).unwrap();
        let sel=Selection{oem:Some("real80"),tag:403,..sample()};
        let resolve=|s:Selection|s.file().map(|p|root.join(p));
        let path=resolve(sel).unwrap();
        super::super::save(&path,4000).unwrap();
        crate::replay::history(&path,sel,4000,true).unwrap();
        let mut tape=crate::replay::Tape::default();
        tape.begin(1,Some([0.;3]));
        for i in 1..40 {
            let t=i as f32/10.;
            tape.sample(1,t,[t,0.,0.]);
        }
        tape.finish(&path,4000,4.,Some([4.,0.,0.])).unwrap();
        let d=Data::load(sel,&path,resolve);
        assert!(d.ghost && !d.error && d.best[1]==Some(4000) && d.laps.len()==1);
        for other in [Selection{dir:1,..sel},Selection{tag:4,..sel},Selection{oem:Some("kzs"),..sel}] {
            let d=Data::load(other,&resolve(other).unwrap(),resolve);
            assert!(!d.ghost && !d.error && d.best[1].is_none() && d.laps.is_empty());
        }
        for ext in ["ms","ghost","csv"] {std::fs::remove_file(path.with_extension(ext)).unwrap();}
        std::fs::remove_dir(root.join("Records")).unwrap();
        std::fs::remove_dir(root).unwrap();
    }
    #[test]
    fn filters() {
        let s = sample();
        let mut p = Panel::default();
        for bad in [
            "1,practice,004,4000,true",
            "1,practice,000,2,true",
            "bad",
            "2,practice,009,5000,false",
        ] {
            assert!(parse(bad, s).is_none());
        }
        for row in [
            "1,practice,000,4500,true",
            "2,quick_race,100,4100,true",
            "3,practice,000,5000,false",
        ] {
            p.data.laps.push(parse(row, s).unwrap());
        }
        p.filter(0);
        p.history = true;
        assert_eq!(p.best, Some(4100));
        let rows = p.rows(s, 9, 32);
        assert!(rows.iter().any(|(_, v)| v == "QR  0:04.100"));
        let rows = p.rows(s, 9, 4);
        assert_eq!((p.page, p.best, p.visible.len()), (0, Some(4500), 2));
        assert!(rows.len() <= 9);
        assert_eq!(conditions(317), "WIN E WET+SNOW");
        assert_eq!(time(60005), "1:00.005");
    }
    #[test]
    fn lab_readonly() {
        let Ok(root) = std::env::var("BSR_5Y_READONLY") else {
            return;
        };
        let root = Path::new(&root);
        let list = std::fs::read_to_string(root.join("climate.tsv")).unwrap();
        let mut totals = [0; 3];
        for (pos, line) in list.lines().enumerate() {
            let uid = line.split_once('\t').unwrap().0;
            let resolve = |s: Selection| s.path(uid).map(|p| root.join(p));
            for (_, tag) in GROUPS {
                let s = Selection {
                    pos,
                    tag,
                    ..sample()
                };
                let d = Data::load(s, &resolve(s).unwrap(), resolve);
                assert!(!d.error);
                totals[0] += d.laps.len();
                totals[1] += usize::from(d.ghost);
                if tag == 0 {
                    totals[2] += d.best.iter().flatten().count();
                }
            }
        }
        println!("5Y laps/ghosts/PB {totals:?}");
        assert!(totals[0] > 0 && totals[2] > 0);
    }
}

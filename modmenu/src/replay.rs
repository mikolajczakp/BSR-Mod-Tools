use crate::records::Selection;
use std::{
    fs,
    io::{self, Write},
    path::Path,
    time::{SystemTime, UNIX_EPOCH},
};
type Point = [f32; 4];
#[derive(Default)]
pub struct Tape {
    best: Vec<Point>,
    lap: Vec<Point>,
    player: usize,
    pub clock: f32,
    broken: bool,
}
fn continuous(a: Point, b: Point) -> bool {
    let dt = b[0] - a[0];
    dt > 0.
        && dt < 0.6
        && (1..4).map(|i| (a[i] - b[i]).powi(2)).sum::<f32>() < (0.8 + 35. * dt).powi(2)
}
impl Tape {
    pub(crate) fn available(&self)->bool { !self.best.is_empty() }
    pub fn load(path: &Path, best: Option<u32>) -> Self {
        let mut tape = Self::default();
        let file = path.with_extension("ghost");
        if fs::metadata(&file).map_or(true, |m| m.len() > 1000000) {
            return tape;
        }
        let Ok(raw) = fs::read(file) else { return tape };
        if raw.len() < 40 || (raw.len() - 8) % 16 != 0 || &raw[..4] != b"BSG1" {
            return tape;
        }
        let ms = u32::from_le_bytes(raw[4..8].try_into().unwrap());
        if Some(ms) != best {
            return tape;
        }
        let v: Vec<Point> = raw[8..]
            .chunks_exact(16)
            .map(|s| {
                std::array::from_fn(|i| f32::from_le_bytes(s[4 * i..4 * i + 4].try_into().unwrap()))
            })
            .collect();
        if v[0][0] == 0.
            && (v.last().unwrap()[0] * 1000.).round() as u32 == ms
            && v.iter().flatten().all(|n| n.is_finite())
            && v.windows(2).all(|p| continuous(p[0], p[1]))
        {
            tape.best = v;
        }
        tape
    }
    pub fn begin(&mut self, player: usize, pos: Option<[f32; 3]>) {
        self.player = player;
        self.lap.clear();
        self.broken = pos.is_none();
        self.clock = 0.;
        if let Some(p) = pos {
            self.sample(player, 0., p);
        }
    }
    pub fn sample(&mut self, player: usize, t: f32, [x, y, z]: [f32; 3]) {
        if self.player != player || self.broken {
            return;
        }
        let p = [t, x, y, z];
        if let Some(&last) = self.lap.last() {
            if t == last[0] {
                return;
            }
            if !continuous(last, p) {
                self.broken = true;
                return;
            }
        }
        self.clock = t;
        self.lap.push(p);
    }
    pub fn finish(
        &mut self,
        path: &Path,
        ms: u32,
        end: f32,
        pos: Option<[f32; 3]>,
    ) -> io::Result<()> {
        self.best.clear();
        if let Some(p) = pos {
            self.sample(self.player, end, p);
        }
        if self.broken || self.lap.len() < 3 || self.lap.last().map(|p| p[0]) != Some(end) {
            return Err(io::Error::other("missing or discontinuous trajectory"));
        }
        let mut data = b"BSG1".to_vec();
        data.extend(ms.to_le_bytes());
        for v in self.lap.iter().flatten() {
            data.extend(v.to_le_bytes());
        }
        let tmp = path.with_extension("ghost.tmp");
        fs::write(&tmp, data)?;
        fs::rename(tmp, path.with_extension("ghost"))?;
        self.best = std::mem::take(&mut self.lap);
        Ok(())
    }
    pub fn pose(&self) -> Option<([f32; 3], [f32; 2])> {
        if self.broken {
            return None;
        }
        let i = self.best.partition_point(|p| p[0] <= self.clock);
        let b = self.best.get(i)?;
        let a = self.best.get(i.checked_sub(1)?)?;
        let f = (self.clock - a[0]) / (b[0] - a[0]);
        let pos = std::array::from_fn(|j| a[j + 1] + f * (b[j + 1] - a[j + 1]));
        let (x, y) = (b[1] - a[1], b[2] - a[2]);
        let d = x.hypot(y);
        if d < 0.001 {
            return None;
        }
        Some((pos, [x / d, y / d]))
    }
}
pub fn history(path: &Path, sel: Selection, ms: u32, pb: bool) -> io::Result<()> {
    let mut file = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path.with_extension("csv"))?;
    if file.metadata()?.len() == 0 {
        writeln!(file, "unix_ms,mode,conditions,lap_ms,new_best")?;
    }
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis();
    let mode = if sel.practice {
        "practice"
    } else {
        "quick_race"
    };
    writeln!(file, "{now},{mode},{:03},{ms},{pb}", sel.tag)
}
#[test]
fn restart() {
    let path = std::env::temp_dir().join(format!("test5x-{}.ms", std::process::id()));
    let mut s = Tape::default();
    s.begin(1, Some([0.; 3]));
    for i in 1..40 {
        let t = i as f32 / 10.;
        s.sample(2, t, [999.; 3]);
        s.sample(1, t, [t, 0., 0.]);
    }
    s.finish(&path, 4000, 4., Some([4., 0., 0.])).unwrap();
    let mut r = Tape::load(&path, Some(4000));
    r.clock = 1.25;
    assert_eq!(r.pose().unwrap().0, [1.25, 0., 0.]);
    assert!(Tape::load(&path, Some(3900)).best.is_empty());
    r.begin(1, Some([0.; 3]));
    r.sample(1, 0.1, [90.; 3]);
    assert!(r.finish(&path, 3900, 3.9, None).is_err());
    fs::remove_file(path.with_extension("ghost")).unwrap();
}

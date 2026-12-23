//! Optional World V2 per-track player tyre multipliers. No global material changes.
use std::{collections::HashMap, io::Read, path::Path, sync::Mutex};

const LIMIT: usize = 250_000;
const LABEL: [&str; 5] = ["asphalt", "gravel", "grass", "sand", "outside"];
static TRACK: Mutex<Option<Track>> = Mutex::new(None);
static WHEEL_CFG: Mutex<(u32, u32, super::surface_hud::Weather)> =
    Mutex::new((100, 70, super::surface_hud::Weather::Dry));
use std::sync::atomic::{AtomicBool, Ordering};
static GAME_WET_LIGHTMAP: AtomicBool = AtomicBool::new(false);
static GAME_RAIN_SHADOW: AtomicBool = AtomicBool::new(false);
// Zero delegates to the original game. Bit 3 marks an explicit starter preset.
static CLIMATE: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0);

fn climate_code(bytes: &[u8]) -> u8 {
    match bytes {
        [level @ b'0'..=b'3', b' ', wet @ b'0'..=b'1'] => 8 | (level-b'0') | ((wet-b'0')<<2),
        _ => 0,
    }
}

pub(crate) fn snowfall() -> u8 {
    CLIMATE.load(Ordering::Relaxed) & 3
}

#[test]
fn climate_variants() {
    assert_eq!(climate_code(b"3 0"),11);
    assert_eq!(climate_code(b"0 1"),12);
    assert_eq!(climate_code(b"0 0"),8);
    assert_eq!(climate_code(b"4 0"),0);
    assert_eq!(climate_code(b""),0);
    assert_eq!(effective_weather(super::surface_hud::Weather::Snow),super::surface_hud::Weather::Snow);
}

pub(crate) fn wet_track() -> bool {
    let c = CLIMATE.load(Ordering::Relaxed);
    if c & 8 != 0 { return c & 4 != 0; }
    GAME_WET_LIGHTMAP.load(Ordering::Relaxed)
        || GAME_RAIN_SHADOW.load(Ordering::Relaxed)
}
static ENABLED: AtomicBool = AtomicBool::new(false);
static STOCK: AtomicBool = AtomicBool::new(false);
static STOCK_GRIP: AtomicBool = AtomicBool::new(false);
static FX_ONLY: AtomicBool = AtomicBool::new(false);
pub fn grip_enabled() -> bool {
    enabled()
        && !FX_ONLY.load(Ordering::Acquire)
        && (!STOCK.load(Ordering::Acquire) || STOCK_GRIP.load(Ordering::Acquire))
}
pub fn enabled() -> bool {
    ENABLED.load(Ordering::Acquire)
}

#[derive(Clone, Copy)]
pub struct Sample {
    pub tick: u32,
    pub pos: [f32; 3],
    pub pct: u8,
    pub kind: Option<usize>,
    pub dust: u8,
    pub solo: bool,
}

struct Paint {
    w: usize,
    h: usize,
    origin: [f32; 2],
    step: f32,
    verge: Vec<u8>,
    pixels: Vec<u8>,
}
impl Paint {
    fn parse(bytes: &[u8], faces: usize) -> Option<Self> {
        if bytes.len() < 32 || &bytes[..8] != b"BSRDUST1" {
            return None;
        }
        let word = |i: usize| u32::from_le_bytes(bytes[i..i + 4].try_into().unwrap());
        let (w, h) = (word(8) as usize, word(12) as usize);
        let step = f32::from_bits(word(24));
        let origin = [f32::from_bits(word(16)), f32::from_bits(word(20))];
        if word(28) as usize != faces
            || !(1..=2048).contains(&w)
            || !(1..=2048).contains(&h)
            || bytes.len() != 32 + faces + w * h
            || !step.is_finite()
            || step <= 0.
            || !origin.iter().all(|v| v.is_finite())
        {
            return None;
        }
        Some(Self {
            w,
            h,
            step,
            origin,
            verge: bytes[32..32 + faces].to_vec(),
            pixels: bytes[32 + faces..].to_vec(),
        })
    }
    fn at(&self, i: usize, x: f32, y: f32) -> u8 {
        let u = ((x - self.origin[0]) / self.step).floor() as i32;
        let v = ((y - self.origin[1]) / self.step).floor() as i32;
        if u < 0 || v < 0 || u as usize >= self.w || v as usize >= self.h {
            return 0;
        }
        (self.pixels[v as usize * self.w + u as usize] >> if self.verge[i] == 1 { 2 } else { 0 })
            & 3
    }
}

struct Face {
    p: [f32; 9],
    kind: usize,
}

struct Track {
    faces: Vec<Face>,
    cells: HashMap<(i32, i32), Vec<usize>>,
    grip: [u8; 5],
    last: Option<usize>,
    lab: bool,
    sample: Option<u32>,
    paint: Option<Paint>,
    display: Option<Sample>,
    missing: Option<u32>,
}

fn cell(x: f32) -> i32 {
    (x / 4.).floor() as i32
}

impl Track {
    fn parse(bytes: &[u8], lab: bool) -> Option<Self> {
        if bytes.len() < 20 || &bytes[..8] != b"BSRGRIP1" {
            return None;
        }
        let grip: [u8; 5] = bytes[8..13].try_into().ok()?;
        let n = u32::from_le_bytes(bytes[16..20].try_into().ok()?) as usize;
        if !(1..=LIMIT).contains(&n)
            || bytes.len() != 20 + 37 * n
            || grip.iter().any(|g| !(25..=125).contains(g))
        {
            return None;
        }
        let rows = bytes[20..].chunks_exact(37).map(|row| {
            let kind = row[36] as usize;
            let mut p = [0f32; 9];
            for (dst, src) in p.iter_mut().zip(row.chunks_exact(4)) {
                *dst = f32::from_le_bytes(src.try_into().ok()?);
            }
            Some(Face { p, kind })
        });
        Self::index(rows, grip, lab)
    }

    fn index(rows: impl ExactSizeIterator<Item = Option<Face>>, grip: [u8; 5], lab: bool) -> Option<Self> {
        let n = rows.len();
        let mut track = Self {
            faces: Vec::with_capacity(n),
            cells: HashMap::new(),
            grip,
            last: None,
            lab,
            sample: None,
            paint: None,
            display: None,
            missing: None,
        };
        let mut budget = 2_000_000;
        for (i, face) in rows.enumerate() {
            let Face { p, kind } = face?;
            if kind >= 5 || p.iter().any(|v| !v.is_finite() || v.abs() > 100_000.) {
                return None;
            }
            let range = |j: usize| {
                cell(p[j].min(p[j + 3]).min(p[j + 6]))..=cell(p[j].max(p[j + 3]).max(p[j + 6]))
            };
            for x in range(0) {
                for y in range(1) {
                    if budget == 0 {
                        return None;
                    }
                    budget -= 1;
                    track.cells.entry((x, y)).or_default().push(i);
                }
            }
            track.faces.push(Face { p, kind });
        }
        Some(track)
    }

    #[cfg(test)]
    fn surface(&self, x: f32, y: f32, z: f32) -> Option<usize> {
        self.hit(x, y, z).map(|i| self.faces[i].kind)
    }
    fn hit(&self, x: f32, y: f32, z: f32) -> Option<usize> {
        self.height_hit(x,y,z).map(|h|h.0)
    }
    fn height_hit(&self,x:f32,y:f32,z:f32)->Option<(usize,f32)> {
        let mut nearest = 1.5;
        let mut hit = None;
        for &idx in self.cells.get(&(cell(x), cell(y)))? {
            let p = &self.faces[idx].p;
            let (ax, ay) = (p[3] - p[0], p[4] - p[1]);
            let (bx, by) = (p[6] - p[0], p[7] - p[1]);
            let det = ax * by - ay * bx;
            if det.abs() < 1e-10 {
                continue;
            }
            let (dx, dy) = (x - p[0], y - p[1]);
            let a = (dx * by - dy * bx) / det;
            let b = (ax * dy - ay * dx) / det;
            if a < -0.00001 || b < -0.00001 || a + b > 1.00001 {
                continue;
            }
            let h=p[2]+a*(p[5]-p[2])+b*(p[8]-p[2]);
            let dz=(z-h).abs();
            if dz < nearest {
                nearest = dz;
                hit = Some((idx,h));
            }
        }
        hit
    }
}

#[path = "stock_surface.rs"]
mod stock_surface;

pub(crate) fn load(original: &str, meta: Option<&str>) {
    super::roads::reset();
    let climate = meta.and_then(|m| {
        let mut buf = [0; 4];
        let file = std::fs::File::open(Path::new(m).parent()?.join("world_climate.txt")).ok()?;
        let n = file.take(4).read(&mut buf).ok()?;
        Some(climate_code(&buf[..n]))
    }).unwrap_or(0);
    let climate=if meta.is_none(){super::track_type::climate::oem::climate(original).unwrap_or(climate)}else{climate};
    CLIMATE.store(climate, Ordering::Relaxed);
    if climate!=0 {
        super::log_debug(&format!("[Climate5S] snow={} wet={}",snowfall(),wet_track()));
    }
    let mut fx_only=false;
    let mut intensity = 100;
    let mut ai_intensity = 70;
    let mut weather = super::surface_hud::Weather::Dry;
    let next = meta.and_then(|m| {
        let dir = Path::new(m).parent()?;
        let mut path = dir.join("world_grip.bin");
        if !path.is_file() {
            path=dir.join("world_fx.bin");
            fx_only=true;
        }
        if !path.is_file() {
            return None;
        }
        let mut buf = Vec::new();
        let name = dir.file_name()?.to_str()?;
        let lab = name.eq_ignore_ascii_case("Grip_5Q") || name.eq_ignore_ascii_case("Grip_100");
        let read = std::fs::File::open(path)
            .and_then(|f| f.take((21 + LIMIT * 37) as u64).read_to_end(&mut buf));
        let mut result = read.ok().and_then(|_| Track::parse(&buf, lab));
        if let Some(t) = result.as_mut() {
            let mut ai=String::new();
            if let Ok(f)=std::fs::File::open(dir.join("world_ai_dust_pct.txt")){
                if f.take(16).read_to_string(&mut ai).is_ok() && ai.len()<16{
                    ai_intensity=ai.trim().parse::<u32>().ok().filter(|n|*n<=200).unwrap_or(70);
                }
            }
            let mut text = String::new();
            if let Ok(f) = std::fs::File::open(dir.join("world_dust_pct.txt")) {
                if f.take(16).read_to_string(&mut text).is_ok() && text.len() < 16 {
                    intensity = text
                        .trim()
                        .parse::<u32>()
                        .ok()
                        .filter(|n| *n <= 200)
                        .unwrap_or(100);
                }
            }
            if let Ok(f) = std::fs::File::open(dir.join("world_wheels.txt")) {
                let mut mode = String::new();
                if f.take(16).read_to_string(&mut mode).is_ok() && mode.len() < 16 {
                    weather = super::surface_hud::Weather::parse(mode.trim());
                }
            }
            super::log_debug(&format!(
                "[Dust5Q] loaded track={name} intensity={intensity} ai={ai_intensity} wheels={weather:?} enabled={}",
                super::surface_hud::DUST.load(Ordering::Relaxed)
            ));
            let mut data = Vec::new();
            if let Ok(f) = std::fs::File::open(dir.join("world_dust.bin")) {
                if f.take(4500000).read_to_end(&mut data).is_ok() {
                    t.paint = Paint::parse(&data, t.faces.len());
                }
            }
        }
        if let Some(t) = &result {
            super::log_debug(&format!(
                "[Grip5Q] loaded track={name} faces={} grip={:?} lab={}",
                t.faces.len(),
                t.grip,
                lab
            ));
        } else {
            super::log_debug("[Grip5Q] invalid map, neutral multiplier");
        }
        result
    });
    let oem_grip = if meta.is_none() {
        super::track_type::climate::oem::grip(original)
    } else {
        None
    };
    let next = if meta.is_none() {
        stock_surface::load(Path::new(original), oem_grip.unwrap_or([100; 5]))
    } else {
        next
    };
    let roads = next.iter().filter(|_| meta.is_some()).flat_map(|track| {
        track.faces.iter().filter(|face| face.kind <= 3).map(|face| face.p)
    });
    super::surface_hud::puddles::prepare(roads,meta);
    if let Ok(mut active) = TRACK.lock() {
        *active = next;
        let is_stock = meta.is_none() && active.is_some();
        FX_ONLY.store(fx_only && active.is_some(), Ordering::Release);
        STOCK.store(is_stock, Ordering::Release);
        STOCK_GRIP.store(is_stock && oem_grip.is_some(), Ordering::Release);
        ENABLED.store(active.is_some(), Ordering::Release);
    }
    if let Ok(mut cfg) = WHEEL_CFG.lock() {
        *cfg = (intensity, ai_intensity, weather);
    }
    apply_effective_weather();
}

fn effective_weather(base: super::surface_hud::Weather) -> super::surface_hud::Weather {
    use super::surface_hud::Weather;
    if base==Weather::Snow { return base; }
    if wet_track() && (matches!(base, Weather::Dry | Weather::Spring | Weather::Autumn)
        || super::surface_hud::puddles::native_lab()) {
        Weather::Wet
    } else {
        base
    }
}

fn apply_effective_weather() {
    let (intensity, ai_intensity, base) = match WHEEL_CFG.lock() {
        Ok(cfg) => *cfg,
        Err(_) => return,
    };
    let effective = effective_weather(base);
    super::surface_hud::puddles::set_wet(effective == super::surface_hud::Weather::Wet);
    if effective != base && enabled() {
        super::log_debug(&format!(
            "[Dust5Q] game wet/rain weather active: wheels={base:?} -> {effective:?}"
        ));
    }
    super::surface_hud::reset(intensity, effective);
    let equal = super::surface_hud::puddles::native_lab() && (effective == super::surface_hud::Weather::Wet
        || (effective == super::surface_hud::Weather::Snow && wet_track()));
    super::surface_hud::opponents::configure(if equal { intensity } else { ai_intensity }, effective);
}

pub(crate) fn set_game_wet_lightmap(wet: bool) {
    GAME_WET_LIGHTMAP.store(wet, Ordering::Relaxed);
    if enabled() {
        apply_effective_weather();
    }
}

pub(crate) fn set_game_rain(rain: bool) {
    GAME_RAIN_SHADOW.store(rain, Ordering::Relaxed);
    if enabled() {
        apply_effective_weather();
    }
}

pub unsafe fn display(now: u32) -> Option<Sample> {
    if STOCK.load(Ordering::Acquire) || FX_ONLY.load(Ordering::Acquire) {
        let solo = super::diagrec::solo_player();
        let driver = solo.unwrap_or_else(||super::PLAYER1_OBJ.load(Ordering::Relaxed));
        if solo.is_none() && super::safe_read_u32(0x004E_9804)? as usize != super::CURRENT_RACE_PTR.load(Ordering::Relaxed) {
            return None;
        }
        let (x, y, z) = super::diagrec::car_pos(driver)?;
        let mut active = TRACK.try_lock().ok()?;
        let track = active.as_mut()?;
        let s = at(track, [x, y, z], now, solo.is_some());
        if track.last != s.kind && track.sample.map_or(true, |prev| now.wrapping_sub(prev) >= 400) {
            track.last = s.kind;
            track.sample = Some(now);
            let label = match s.kind {
                Some(0) => "road",
                Some(1) => "gravel",
                Some(2) => "grass",
                Some(3) => "sand",
                Some(4) => "other",
                _ => "unknown",
            };
            drop(active);
            let source=if FX_ONLY.load(Ordering::Relaxed) {"WorldFX"} else {"StockFX"};
            super::log_debug(&format!("[{source}] surface={label} x={x:.2} y={y:.2} z={z:.2}"));
        }
        return Some(s);
    }
    TRACK.lock().ok()?.as_ref()?.display
}

pub unsafe fn sample(solo: Option<usize>, matched: bool) -> Option<Sample> {
    let position = match solo {
        Some(player) => super::diagrec::car_pos(player),
        None if matched => super::diagrec::player_pos(),
        _ => None,
    };
    let tick = unsafe { super::GetTickCount() };
    let mut active = TRACK.lock().ok()?;
    let t = active.as_mut()?;
    let Some((x, y, z)) = position else {
        t.display = None;
        if t.missing
            .map_or(true, |prev| tick.wrapping_sub(prev) > 3000)
        {
            t.missing = Some(tick);
            drop(active);
            super::log_debug(&format!(
                "[Grip5Q] waiting player solo={} matched={matched}",
                solo.is_some()
            ));
        }
        return None;
    };
    Some(at(t, [x, y, z], tick, solo.is_some()))
}

#[cfg(test)]
pub(crate) fn replay_lane(meta:&Path)->impl Fn([f32;3])->bool {
    let t=stock_surface::load(meta,[100;5]).unwrap();
    move |[x,y,z]| t.surface(x,y,z)==Some(0)
}

pub(crate) fn lane_clear([x,y,z]:[f32;3])->bool {
    let Ok(active)=TRACK.try_lock() else {return false};
    let Some(t)=active.as_ref() else {return false};
    t.hit(x,y,z).is_some_and(|i| {
        let kind=t.faces[i].kind;
        kind==0 || (!STOCK.load(Ordering::Relaxed) && kind<4)
    })
}

// Physics already includes weather. A gap in the collision mesh uses this
// world's asphalt grip, so crossing a seam cannot briefly enable dry pace.
// Shared geometry only, no HUD/cache state changes.
pub(crate) fn bandit_heights(points:[[f64;3];4])->[Option<f64>;4] {
    let Ok(lock)=TRACK.try_lock() else{return [None;4]};
    let Some(track)=lock.as_ref() else{return [None;4]};
    points.map(|[x,y,z]|track.height_hit(x as f32,y as f32,z as f32).map(|(_,h)|h as f64))
}

#[cfg(test)]
pub(crate) fn test_probe(bytes:&[u8])->impl Fn([[f64;3];4])->[Option<f64>;4]{
    let t=Track::parse(bytes,false).unwrap();
    move |points|points.map(|[x,y,z]|t.height_hit(x as f32,y as f32,z as f32).map(|(_,h)|h as f64))
}

pub fn planning_grip([x,y,z]: [f32;3]) -> Option<f32> {
    let active = TRACK.try_lock().ok()?;
    let t = active.as_ref()?;
    let kind = t.hit(x,y,z).map_or(0, |i| t.faces[i].kind);
    Some(t.grip[kind] as f32 / 100.)
}

pub fn opponent(pos: [f32; 3], tick: u32) -> Option<Sample> {
    let active = TRACK.try_lock().ok()?;
    Some(at(active.as_ref()?, pos, tick, false))
}

fn at(t: &Track, [x, y, z]: [f32; 3], tick: u32, solo: bool) -> Sample {
    let face = t.hit(x, y, z);
    let kind = face.map(|i| t.faces[i].kind);
    let dust = match (kind, face, &t.paint) {
        (Some(1), _, _) => 3,
        (Some(3), _, _) => 1,
        (Some(4), Some(i), Some(p)) => p.at(i, x, y),
        (Some(4), _, None) if STOCK.load(Ordering::Relaxed) => 3,
        _ => 0,
    };
    Sample {
        tick,
        pos: [x, y, z],
        pct: kind.map_or(100, |i| t.grip[i]),
        kind,
        dust,
        solo,
    }
}

pub fn applied(s: Sample, front: f64, rear: f64, ok: bool) {
    let Ok(mut active) = TRACK.lock() else { return };
    let Some(t) = active.as_mut() else { return };
    let Sample {
        tick,
        kind,
        pct,
        pos: [x, y, z],
        solo,
        dust,
    } = s;
    t.display = if ok { Some(s) } else { None };
    let changed = t.last != kind;
    t.last = kind;
    let dt = tick.wrapping_sub(t.sample.unwrap_or(tick));
    if changed || t.sample.is_none() || (t.lab && dt >= 200) {
        t.sample = Some(tick);
        let label = kind.map_or("none", |i| LABEL[i]);
        drop(active);
        super::log_debug(&format!(
            "[Grip5Q] t={tick} surface={label} pct={pct} x={x:.3} y={y:.3} z={z:.3} solo={solo} front={front:.3} rear={rear:.3} verified={ok} dust={dust}"
        ));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    #[ignore = "requires staged or installed Oval_01"]
    fn surface_oval_fx_only() {
        let dir = std::env::var_os("BSR_OVAL_TEST").map(std::path::PathBuf::from)
            .unwrap_or_else(|| "../../CustomTracks/Oval_01".into());
        assert!(!dir.join("world_grip.bin").exists());
        let faces = std::fs::read(dir.join("world_fx.bin")).unwrap();
        let t = Track::parse(&faces, false).unwrap();
        assert_eq!(t.grip, [100;5]);
        for kind in [0,1,4] {
            assert!(t.faces.iter().filter(|f| f.kind==kind).any(|f| {
                let center=|i:usize| (f.p[i]+f.p[i+3]+f.p[i+6])/3.;
                t.surface(center(0),center(1),center(2)+0.05)==Some(kind)
            }));
        }
    }
    #[test]
    fn paint_layers() {
        let mut b = b"BSRDUST1".to_vec();
        for n in [2u32, 1, 0, 0, 1f32.to_bits(), 2] {
            b.extend(n.to_le_bytes());
        }
        b.extend([0, 1, 9, 0]);
        let p = Paint::parse(&b, 2).unwrap();
        assert_eq!(p.at(0, 0.2, 0.5), 1);
        assert_eq!(p.at(1, 0.2, 0.5), 2);
        assert_eq!(p.at(0, -0.1, 0.5), 0);
        assert!(Paint::parse(&b, 1).is_none());
    }

    #[test]
    #[ignore = "requires GRIP_5Q and 32-bit pointers"]
    fn practice_player_map() {
        let mut t = Track::parse(
            &std::fs::read("../../CustomTracks/Grip_5Q/world_grip.bin").unwrap(),
            true,
        )
        .unwrap();
        let mask = std::fs::read("../../CustomTracks/Grip_5Q/world_dust.bin").unwrap();
        t.paint = Paint::parse(&mask, t.faces.len());
        assert!(t.paint.is_some());
        *TRACK.lock().unwrap() = Some(t);
        let mut race = vec![0u32; 0x1804 / 4];
        let mut player = [0u32; 16];
        let mut car = [0f32; 64];
        player[0x34 / 4] = car.as_mut_ptr() as u32;
        race[0x1800 / 4] = player.as_mut_ptr() as u32;
        let addr = race.as_ptr() as usize;
        for count in [0, 2, 8] {
            race[0x930 / 4] = count;
            assert!(unsafe { crate::diagrec::solo_in_race(addr) }.is_none());
        }
        race[0x930 / 4] = 1;
        for (x, y, pct, dust) in [
            (0., -38., 100, 0),
            (38., 0., 82, 3),
            (0., 38., 66, 0),
            (-38., 0., 72, 1),
            (0., -41.5, 100, 2),
            (0., -34.5, 100, 2),
        ] {
            car[0xE0 / 4..=0xE8 / 4].copy_from_slice(&[x, y, 0.1]);
            let p = unsafe { crate::diagrec::solo_in_race(addr) }.unwrap();
            let s = unsafe { sample(Some(p), false) }.unwrap();
            assert_eq!((s.pct, s.dust), (pct, dust));
        }
        crate::surface_hud::opponents::check_race_on_loaded_map();
        *TRACK.lock().unwrap() = None;
    }
    #[test]
    #[ignore = "requires installed lab circuits"]
    fn installed_tracks() {
        for (name, expected) in [("Grip_5Q", [100, 82, 66, 72, 100]), ("Grip_100", [100; 5])] {
            let file = format!("../../CustomTracks/{name}/world_grip.bin");
            let t = Track::parse(&std::fs::read(file).unwrap(), true).unwrap();
            assert_eq!(t.grip, expected);
            for (k, (x, y)) in [(0., -38.), (38., 0.), (0., 38.), (-38., 0.), (0., -41.)]
                .into_iter()
                .enumerate()
            {
                assert_eq!(t.surface(x, y, 0.1), Some(k));
            }
        }
    }
    #[test]
    #[ignore = "requires Oval_01 grip mesh and telemetry"]
    fn oval_wheel_heights(){
        let bytes=std::fs::read(std::env::var("BSR_OVAL_MESH").unwrap()).unwrap();
        let track=Track::parse(&bytes,false).unwrap();
        let csv=std::fs::read_to_string(std::env::var("BSR_OVAL_INPUT").unwrap()).unwrap();
        let mut last=None;
        let (mut n,mut hits,mut elevated)=(0,0,0);
        for row in csv.lines().skip(1){
            let mut fields=row.split(',').skip(3).map(|v|v.parse::<f32>().unwrap());
            let (x,y,z)=(fields.next().unwrap(),fields.next().unwrap(),fields.next().unwrap());
            let Some((a,b))=last.replace((x,y)) else {continue};
            let len=(x-a).hypot(y-b);
            if !(0.05..1.).contains(&len){continue}
            let (c,s)=((x-a)/len,(y-b)/len);
            for f in [-0.254,0.254]{
                for l in [-0.155,0.155]{
                    n+=1;
                    if let Some((_,h))=track.height_hit(x+f*c-l*s,y+f*s+l*c,z){
                        if (h-z).abs()<0.35 {hits+=1;if h>0.6{elevated+=1;}}
                    }
                }
            }
        }
        eprintln!("Oval wheel probes {hits}/{n}, elevated {elevated}");
        assert!(n>1000 && hits*10>9*n && elevated>0);
    }
    #[test]
    fn bridge_and_bad_inputs() {
        let mut buf = b"BSRGRIP1".to_vec();
        buf.extend([100, 82, 66, 72, 100, 0, 0, 0, 2, 0, 0, 0]);
        for (kind, h) in [(0, 0f32), (2, 1.)] {
            for x in [-1., -1., h, 5., -1., h, -1., 5., h] {
                buf.extend(x.to_le_bytes());
            }
            buf.push(kind);
        }
        let m = Track::parse(&buf, false).unwrap();
        assert_eq!(m.surface(-0.2, 0., 0.1), Some(0));
        assert_eq!(m.surface(0., 0., 1.1), Some(2));
        assert_eq!(m.height_hit(0.,0.,1.1),Some((1,1.)));
        assert_eq!(m.height_hit(0.,0.,0.1),Some((0,0.)));
        assert_eq!(m.surface(4., 4., 0.), None);
        assert!(Track::parse(&buf[..buf.len() - 1], false).is_none());
        buf[8] = 0;
        assert!(Track::parse(&buf, false).is_none());
    }
}

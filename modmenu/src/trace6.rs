//! Read-only 6A. One frame shared by all cars, indexed by the CP simulation clock.
use super::*;
use std::fs::File;
const MAX: usize = 96 * 1024 * 1024;
static ON: AtomicBool = AtomicBool::new(false);
static STATE: Mutex<Option<Trace>> = Mutex::new(None);
static BYTES: AtomicUsize = AtomicUsize::new(0);
static SEQ: AtomicUsize = AtomicUsize::new(0);
#[derive(Clone, Copy)]
struct Control {
    model: u8,
    raw: [f32; 3],
    applied: [f32; 3],
}
#[derive(Default)]
struct Trace {
    label: String,
    mode: &'static str,
    file: Option<File>,
    clock: Option<f32>,
    bucket: u32,
    cp: usize,
    controls: HashMap<usize, Control>,
    slots: HashMap<usize, u8>,
    gates: HashMap<usize, u8>,
    buf: Vec<u8>,
}
pub fn track(meta: Option<&str>, sel: Option<records::Selection>) {
    static ENABLE: OnceLock<bool> = OnceLock::new();
    if !*ENABLE.get_or_init(|| {
        std::fs::read("Jobs/trace6.enabled").as_deref().ok() == Some(b"1")
            && std::fs::read("e4.lab").as_deref().ok() == Some(b"5S4E4")
    }) || BYTES.load(Ordering::Relaxed) >= MAX
    {
        return;
    }
    let key = meta
        .unwrap_or("")
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    let Some(key) = key.strip_suffix("_meta.fso") else {
        return;
    };
    if key.len() > 40 || !key.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_') {
        return;
    }
    pace::arm(sel,key);
    let mut label = format!("track={key}");
    match std::fs::read("Jobs/6f.mode").ok().as_deref(){
        Some(b"group")=>label.push_str(" requested=group"),
        Some(b"oem"|b"queue") if sel.is_some_and(|s|s.oem==Some(key) && !s.practice)=>label.push_str(" requested=group bridge=1 handoff=2 skill=1 oem=1"),
        Some(b"all"|b"oem"|b"queue") if track_type::valid_key(key)=>label.push_str(" requested=group bridge=1 handoff=2 skill=1 library=1"),
        Some(b"skill")=>label.push_str(" requested=group bridge=1 handoff=2 skill=1"),
        Some(b"handoff")=>label.push_str(" requested=group bridge=1 handoff=1"),
        Some(b"bridge")=>label.push_str(" requested=group bridge=1"),
        _=>()
    }
    if label.contains("requested=group") && matches!(std::fs::read("Jobs/6f.mode").as_deref(), Ok(b"queue")) {label.push_str(" queue=1");}
    let mut mode = "unknown";
    if let Some(s) = sel {
        mode = if s.practice { "practice" } else { "quick" };
        label.push_str(&format!(
            " class={} tag={} direction={}",
            s.class, s.tag, s.dir
        ));
        if s.oem.is_none() {
            for file in ["climate.tsv", "library.tsv"] {
                if let Some(row) = std::fs::read_to_string(file)
                    .ok()
                    .and_then(|v| v.lines().nth(s.pos).map(str::to_owned))
                {
                    let item = if file == "library.tsv" {
                        row.split('\t').nth(1)
                    } else {
                        row.split('\t').next()
                    };
                    if let Some(word) = item {
                        let value: String = word
                            .chars()
                            .filter(|c| c.is_ascii_alphanumeric() || *c == '_')
                            .take(64)
                            .collect();
                        label.push_str(&format!(
                            " {}={value}",
                            if file == "library.tsv" {
                                "project"
                            } else {
                                "uid"
                            }
                        ));
                    }
                }
            }
        }
    }
    if let Ok(mut state) = STATE.lock() {
        *state = Some(Trace {
            label,
            mode,
            ..Default::default()
        });
        ON.store(true, Ordering::Release);
    }
}
pub unsafe fn inputs(model: usize, data: usize) -> Option<[f32; 3]> {
    if !ON.load(Ordering::Acquire) || data < 65536 {
        return None;
    }
    let at = data.checked_add(match model {
        1 => 0x3968,
        2 => 0x51c8,
        _ => return None,
    })?;
    if IsBadReadPtr(at as *const c_void, 24) != 0 {
        return None;
    }
    Some(std::array::from_fn(|i| {
        ptr::read_unaligned((at as *const f64).add(i)) as f32
    }))
}
pub unsafe fn solver(model: usize, data: usize, raw: [f32; 3]) {
    let phys = ptr::read_volatile(VA_CUR_CAR_PHYSICS as *const u32) as usize;
    if phys < 65536 {
        return;
    }
    // inputs() checked this same model block immediately before the assist.
    let at = data + if model == 1 { 0x3968 } else { 0x51c8 };
    let applied = std::array::from_fn(|i| ptr::read_unaligned((at as *const f64).add(i)) as f32);
    if let Ok(mut lock) = STATE.try_lock() {
        if let Some(s) = lock.as_mut() {
            if s.controls.len() < 64 || s.controls.contains_key(&phys) {
                s.controls.insert(
                    phys,
                    Control {
                        model: model as u8,
                        raw,
                        applied,
                    },
                );
            }
        }
    }
}
pub fn gate(player: usize, ev: u32, index: u32) {
    if !ON.load(Ordering::Relaxed) || ev > 1 || index >= 255 {
        return;
    }
    if let Ok(mut lock) = STATE.try_lock() {
        if let Some(s) = lock.as_mut() {
            if s.gates.len() < 64 {
                s.gates
                    .insert(player, if ev == 0 { 0 } else { index as u8 });
            }
        }
    }
}
impl Trace {
    fn due(&mut self, cp: usize, t: f32) -> bool {
        if !t.is_finite() || !(0.0..86400.).contains(&t) {
            return false;
        }
        let b = (t * 50. + 0.0001).floor() as u32;
        if let Some(last) = self.clock {
            if self.cp != cp || t + 0.01 < last {
                self.file = None;
                self.slots.clear();
                self.controls.clear();
                self.gates.clear();
            } else if b <= self.bucket {
                return false;
            }
        }
        self.cp = cp;
        self.clock = Some(t);
        self.bucket = b;
        true
    }
    fn write(&mut self) -> std::io::Result<()> {
        if self.buf.is_empty() {
            return Ok(());
        }
        if self.file.is_none() {
            std::fs::create_dir_all("Telemetry6A")?;
            let stamp = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_millis();
            let path = format!(
                "Telemetry6A/{stamp}-{}-{}.bsr6",
                std::process::id(),
                SEQ.fetch_add(1, Ordering::Relaxed)
            );
            let mut f = OpenOptions::new()
                .create_new(true)
                .write(true)
                .open(&path)?;
            let tier = IN_GAME_AI_TIER.load(Ordering::Relaxed).clamp(0, 4) as usize;
            let header = format!(
                "BSR6v1 {} mode={} tier={} torque={} traffic={} hz=50",
                self.label,
                self.mode,
                tier,
                ai_phys_mul(tier).0,
                traffic::mode()
            );
            writeln!(f, "{header}")?;
            log_debug(&format!("[6A] {path} {header}"));
            self.file = Some(f);
        }
        self.file.as_mut().unwrap().write_all(&self.buf)
    }
}
// Wheel centres are read in world space. Compute the body axis offline,
// without assuming the engine's wheel order or using the velocity as heading.
pub(crate) unsafe fn wheels(car: usize) -> [f32; 8] {
    let mut out = [f32::NAN; 8];
    for i in 0..4 {
        let Some(n) = safe_read_u32(car + 0x20 + i * 4)
            .map(|p| p as usize)
            .filter(|p| (65536..0x7fff_ff00).contains(p))
        else {
            continue;
        };
        for j in 0..2 {
            out[2 * i + j] = safe_read_f32(n + 0x58 + 4 * j).unwrap_or(f32::NAN);
        }
    }
    out
}
pub unsafe fn frame(cp: usize) {
    if !ON.load(Ordering::Acquire) || cp < 65536 {
        return;
    }
    let Some(t) = safe_read_f32(cp + 4) else {
        return;
    };
    let Ok(mut lock) = STATE.try_lock() else {
        return;
    };
    let Some(s) = lock.as_mut() else { return };
    if !s.due(cp, t) {
        return;
    }
    s.buf.clear();
    let tick = GetTickCount();
    let p1 = PLAYER1_OBJ.load(Ordering::Relaxed);
    for (entry, player) in cp_roster(cp).into_iter().take(32) {
        if entry < 65536 || player < 65536 {
            continue;
        }
        let Some(car) = safe_read_u32(entry)
            .map(|p| p as usize)
            .filter(|p| (65536..0x7fff_fe00).contains(p))
        else {
            continue;
        };
        let pos: [f32; 3] =
            std::array::from_fn(|j| safe_read_f32(car + 0xe0 + j * 4).unwrap_or(f32::NAN));
        if !pos.iter().all(|x| x.is_finite()) {
            continue;
        }
        let next = s.slots.len();
        if next >= 64 && !s.slots.contains_key(&player) {
            continue;
        }
        let slot = *s.slots.entry(player).or_insert(next as u8);
        let phys = safe_read_u32(car + 0xc8).unwrap_or(0) as usize;
        let c = s.controls.get(&phys).copied().unwrap_or(Control {
            model: 0,
            raw: [f32::NAN; 3],
            applied: [f32::NAN; 3],
        });
        let surf = surface::opponent(pos, tick);
        let (kind, pct) = surf
            .and_then(|a| Some((a.kind? as u8, a.pct)))
            .unwrap_or((255, 255));
        let rank = safe_read_u32(entry + 0xa4).unwrap_or(0).min(255) as u8;
        let lap = safe_read_u32(entry + 0x14).unwrap_or(u32::MAX);
        let human = if (s.mode == "practice" && safe_read_u32(cp + 12) == Some(1))
            || (p1 == player && s.mode != "unknown")
        {
            1
        } else if s.mode == "quick" && p1 != 0 {
            0
        } else {
            255
        };
        s.buf.extend(t.to_le_bytes());
        s.buf.extend([
            slot,
            human,
            c.model,
            rank,
            kind,
            pct,
            *s.gates.get(&player).unwrap_or(&255),
            pace::group_flags(player,t),
        ]);
        s.buf.extend(lap.to_le_bytes());
        for v in pos
            .into_iter()
            .chain(c.raw)
            .chain(c.applied)
            .chain(wheels(car))
        {
            s.buf.extend(v.to_le_bytes());
        }
    }
    s.controls.clear();
    if BYTES.fetch_add(s.buf.len(), Ordering::Relaxed) + s.buf.len() > MAX {
        BYTES.store(MAX, Ordering::Relaxed);
        ON.store(false, Ordering::Release);
        log_debug("[6A] session limit");
        return;
    }
    if let Err(e) = s.write() {
        ON.store(false, Ordering::Release);
        log_debug(&format!("[6A] write error {e}"))
    }
}
#[test]
fn cadence() {
    let mut s = Trace::default();
    for hz in [60, 120, 300, 1000] {
        let n = (0..hz).filter(|i| s.due(1, *i as f32 / hz as f32)).count();
        assert_eq!(n, 50);
    }
    assert!(!s.due(1, f32::NAN));
    assert!(s.due(2, 0.));
    assert!(!s.due(2, 0.));
}

#[test]
fn roster_binary() {
    let path = std::env::temp_dir().join(format!("test6a-{}.bin", std::process::id()));
    let file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&path)
        .unwrap();
    let mut trace = Trace {
        file: Some(file),
        mode: "quick",
        ..Trace::default()
    };
    let mut cars = [[0u32; 64]; 32];
    let mut entries = [[0u32; 44]; 32];
    let mut roster = [0usize; 32];
    for i in 0..32 {
        cars[i][3] = 0x100000 + i as u32;
        cars[i][0xc8 / 4] = 0x200000 + i as u32;
        cars[i][0xe0 / 4] = (i as f32).to_bits();
        entries[i][0] = cars[i].as_ptr() as u32;
        roster[i] = entries[i].as_ptr() as usize;
        trace.controls.insert(
            0x200000 + i,
            Control {
                model: 1,
                raw: [0.8, 0., 0.],
                applied: [0.1, 1., 0.],
            },
        );
    }
    let cp = [
        0usize,
        1f32.to_bits() as usize,
        0,
        32,
        0,
        roster.as_ptr() as usize,
        0,
        4,
    ];
    *STATE.lock().unwrap() = Some(trace);
    ON.store(true, Ordering::Release);
    gate(0x100001, 1, 7);
    unsafe {
        frame(cp.as_ptr() as usize);
        frame(cp.as_ptr() as usize);
    }
    ON.store(false, Ordering::Release);
    *STATE.lock().unwrap() = None;
    let b = std::fs::read(&path).unwrap();
    std::fs::remove_file(path).unwrap();
    assert_eq!(b.len(), 84 * 32);
    for (i, row) in b.chunks_exact(84).enumerate() {
        assert_eq!(row[4], i as u8);
        assert_eq!(row[6], 1);
        assert_eq!(row[10], if i == 1 { 7 } else { 255 });
        assert_eq!(row[16..20], (i as f32).to_le_bytes());
        assert_eq!(row[28..32], 0.8f32.to_le_bytes());
        assert_eq!(row[40..44], 0.1f32.to_le_bytes());
    }
}

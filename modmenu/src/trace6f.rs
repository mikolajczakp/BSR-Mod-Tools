//! 6F.1. Opt-in MID observer. Never writes to model or player memory.
use super::*;
use std::io::Write;
static TARGET: AtomicUsize = AtomicUsize::new(0);
static NATIVE: AtomicBool = AtomicBool::new(false);
static MISSED: AtomicUsize = AtomicUsize::new(0);
static LOG: Mutex<Option<Stream>> = Mutex::new(None);
const LIMIT: usize = 32 * 1024 * 1024;
static TOTAL: AtomicUsize = AtomicUsize::new(0);
static SERIAL: AtomicUsize = AtomicUsize::new(0);
const ROW: usize = 140;
pub fn native(id: usize) -> bool {
    id != 0 && TARGET.load(Ordering::Acquire) == id && NATIVE.load(Ordering::Relaxed)
}
static TEMPO: AtomicBool = AtomicBool::new(false);
pub fn tempo() -> bool { TEMPO.load(Ordering::Relaxed) }
static SMART: AtomicBool = AtomicBool::new(false);
pub fn smart() -> bool { SMART.load(Ordering::Relaxed) }
static HYBRID: AtomicBool = AtomicBool::new(false);
static REVERSE: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
pub fn hybrid(id: usize) -> bool {
    id != 0 && TARGET.load(Ordering::Acquire)==id && HYBRID.load(Ordering::Relaxed)
}
pub fn reversing_at(t:f32) {
    REVERSE.store(t.to_bits(),Ordering::Release);
}
pub fn recent_reverse(id:usize,t:f32)->bool {
    hybrid(id) && (0.0..=0.65).contains(&(t-f32::from_bits(REVERSE.load(Ordering::Acquire))))
}
pub fn close() {
    TARGET.store(0, Ordering::Release);
    if let Ok(mut guard) = LOG.lock() {
        if let Some(mut s) = guard.take() {
            let _ = s.flush();
            log_debug(&format!(
                "[6F1] end calls={} rows={} missed={}",
                s.calls,
                s.rows,
                MISSED.load(Ordering::Relaxed)
            ));
        }
    }
}
pub fn bind(id: usize, mode: &str) {
    close();
    if id < 65536 {
        return;
    }
    NATIVE.store(mode=="native", Ordering::Relaxed);
    TEMPO.store(mode=="tempo", Ordering::Relaxed);
    SMART.store(matches!(mode,"smart"|"tempo"), Ordering::Relaxed);
    HYBRID.store(matches!(mode,"hybrid"|"smart"|"tempo"), Ordering::Relaxed);
    REVERSE.store((-10f32).to_bits(), Ordering::Relaxed);
    TARGET.store(id, Ordering::Release);
    if TOTAL.load(Ordering::Relaxed) >= LIMIT {return;}
    let file = frame_file(mode);
    match file {
        Ok(file) => {
            if let Ok(mut g) = LOG.lock() {
                *g = Some(Stream {
                    file: Some(file),
                    ..Default::default()
                });
                MISSED.store(0, Ordering::Relaxed);
            }
        }
        Err(e) => log_debug(&format!("[6F1] disabled file error {e}")),
    }
}
fn frame_file(mode: &str) -> std::io::Result<std::fs::File> {
    std::fs::create_dir_all("Telemetry6A")?;
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis();
    let path = format!(
        "Telemetry6A/{stamp}-{}-{}.bsr6f",
        std::process::id(),
        SERIAL.fetch_add(1, Ordering::Relaxed)
    );
    let mut f = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&path)?;
    let tier = IN_GAME_AI_TIER.load(Ordering::Relaxed);
    writeln!(f,"BSR6F1 mode={mode} project=Oval_01 tier={tier} tag=100 class=3 direction=0 bytes={ROW} hz=100")?;
    log_debug(&format!("[6F1] {mode} {path}"));
    Ok(f)
}
#[derive(Default)]
struct Stream {
    file: Option<std::fs::File>,
    buf: Vec<u8>,
    calls: u32,
    rows: u32,
    prev: Option<(u32, [u32; 8])>,
    failed: bool,
}
impl Stream {
    fn flush(&mut self) -> std::io::Result<()> {
        if let Some(f) = &mut self.file {
            f.write_all(&self.buf)?;
            self.buf.clear();
        }
        Ok(())
    }
    fn push(
        &mut self,
        t: f32,
        flags: [u32; 6],
        mut values: [f32; 26],
        motion: impl FnOnce() -> [f32; 7],
    ) {
        self.calls = self.calls.saturating_add(1);
        let key = (
            (t * 100.).floor() as u32,
            [
                flags[0],
                flags[1],
                flags[2],
                flags[3],
                flags[4],
                flags[5],
                values[4].to_bits(),
                values[10].to_bits(),
            ],
        );
        if self.prev == Some(key) || self.failed {
            return;
        }
        self.prev = Some(key);
        if TOTAL.fetch_add(ROW, Ordering::Relaxed) >= LIMIT {
            self.failed = true;
            let _ = self.flush();
            log_debug("[6F1] capture limit");
            return;
        }
        values[19..].copy_from_slice(&motion());
        self.rows += 1;
        self.buf.extend(t.to_le_bytes());
        for u in [self.calls, MISSED.load(Ordering::Relaxed) as u32]
            .into_iter()
            .chain(flags)
        {
            self.buf.extend(u.to_le_bytes());
        }
        for x in values {
            self.buf.extend(x.to_le_bytes());
        }
        if self.rows == 1 || self.buf.len() >= ROW * 10 {
            if let Err(e) = self.flush() {
                self.failed = true;
                log_debug(&format!("[6F1] write error {e}"))
            }
        }
    }
}
pub struct Snapshot {
    id: usize,
    car: usize,
    t: f32,
    raw: [f32; 6],
}
unsafe fn inputs(data: usize) -> [f32; 6] {
    std::array::from_fn(|i| ptr::read_unaligned((data + 0x3968 + 8 * i) as *const f64) as f32)
}
pub unsafe fn before(model: usize, data: usize) -> Option<Snapshot> {
    let id = TARGET.load(Ordering::Acquire);
    if id == 0 || model != 1 {
        return None;
    }
    let read = || {
        let t = pace::clock()?;
        let car = safe_read_u32(id + 0x34)? as usize;
        if !(65536..0x7fff_f000).contains(&car) || id == PLAYER1_OBJ.load(Ordering::Relaxed) {
            return None;
        }
        let phys = safe_read_u32(car + 0xc8)? as usize;
        if phys < 65536
            || phys == PLAYER1_PHYS.load(Ordering::Relaxed)
            || safe_read_u32(VA_CUR_CAR_PHYSICS)? as usize != phys
            || data < 65536
            || data.checked_add(0x3998).is_none()
            || IsBadReadPtr(data as *const c_void, 0x3998) != 0
        {
            return None;
        }
        Some(Snapshot {
            id,
            car,
            t,
            raw: inputs(data),
        })
    };
    let result = read();
    if result.is_none() {
        MISSED.fetch_add(1, Ordering::Relaxed);
    }
    result
}
impl Snapshot {
    pub unsafe fn finish(self, data: usize, applied: [f32; 6], changed: bool, driver: bool) {
        if TARGET.load(Ordering::Acquire) != self.id {
            return;
        }
        let Ok(mut g) = LOG.try_lock() else {
            MISSED.fetch_add(1, Ordering::Relaxed);
            return;
        };
        let Some(s) = g.as_mut() else { return };
        if s.failed {
            return;
        }
        let field = |off: usize| safe_read_u32(self.id + off).unwrap_or(u32::MAX);
        let flags = [
            field(0x5930),
            field(0x5934),
            field(0x593c),
            field(0x58) & 255,
            safe_read_u32(self.car + 0x15c).unwrap_or(u32::MAX),
            changed as u32 | ((driver as u32) << 1),
        ];
        let mid = |off: usize| ptr::read_unaligned((data + off) as *const f64) as f32;
        let mut v = [f32::NAN; 26];
        v[..6].copy_from_slice(&self.raw);
        v[6..12].copy_from_slice(&applied);
        v[12..19].copy_from_slice(&[
            mid(0x88),
            mid(0x22f0),
            mid(0x22f8),
            mid(0x1a18),
            mid(0x2300),
            f32::from_bits(field(0x5938)),
            f32::from_bits(field(0x594c)),
        ]);
        s.push(self.t, flags, v, || {
            let mut m = [f32::NAN; 7];
            if let Some((x, y, z)) = diagrec::car_pos(self.id) {
                m[..3].copy_from_slice(&[x, y, z]);
            }
            let w = trace6::wheels(self.car);
            m[3] = (w[0] + w[2] - w[4] - w[6]) * 0.5;
            m[4] = (w[1] + w[3] - w[5] - w[7]) * 0.5;
            let human = PLAYER1_OBJ.load(Ordering::Relaxed);
            if human >= 65536 {
                if let Some((x, y, _)) = diagrec::car_pos(human) {
                    m[5] = x;
                    m[6] = y;
                }
            }
            m
        });
    }
    pub unsafe fn applied(&self, data: usize) -> [f32; 6] {
        inputs(data)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn six_inputs_and_binary() {
        let mut buf = vec![0f64; 0x3998 / 8];
        let index = 0x3968 / 8;
        buf[index..index + 6].copy_from_slice(&[-0.4, 1., 0., 0.25, -1., 0.5]);
        let raw = unsafe { inputs(buf.as_ptr() as usize) };
        assert_eq!(raw, [-0.4, 1., 0., 0.25, -1., 0.5]);
        let mut stream = Stream::default();
        let mut v = [0.; 26];
        v[..6].copy_from_slice(&raw);
        v[6..12].copy_from_slice(&raw);
        let mut flags = [0; 6];
        stream.push(1., flags, v, || [1.; 7]);
        stream.push(1.001, flags, v, || panic!());
        flags[1] = 1;
        stream.push(1.002, flags, v, || [2.; 7]);
        v[4] = 0.;
        stream.push(1.003, flags, v, || [3.; 7]);
        stream.push(1.02, flags, v, || [4.; 7]);
        assert_eq!(stream.calls, 5);
        assert_eq!(stream.rows, 4);
        assert_eq!(stream.buf.len(), 4 * ROW);
        assert_eq!(&stream.buf[36 + 16..36 + 20], &(-1f32).to_le_bytes());
        assert_eq!(&stream.buf[ROW - 4..ROW], &1f32.to_le_bytes());
    }
}

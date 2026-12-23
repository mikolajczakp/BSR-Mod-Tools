//! Defer the original menu activation to the owning thread's message loop.
//! No activation from the renderer, worker thread, or by emulating input.
use super::*;
use std::cell::Cell;

#[link(name = "user32")]
extern "system" {
    fn SetTimer(
        hwnd: usize,
        id: usize,
        ms: u32,
        callback: unsafe extern "system" fn(usize, u32, usize, u32),
    ) -> usize;
    fn KillTimer(hwnd: usize, id: usize) -> i32;
}
#[derive(Copy, Clone)]
struct Ticket {
    timer: usize,
    menu: usize,
    manager: usize,
    item: usize,
    n: u32,
    tag: u32,
}
thread_local! {static TICKET:Cell<Option<Ticket>>=const{Cell::new(None)};}

// Label pointers are retained by the native menu for the life of the process.
fn labels() -> &'static [[usize; 2]; 100] {
    static DATA: OnceLock<[[usize; 2]; 100]> = OnceLock::new();
    DATA.get_or_init(|| {
        std::array::from_fn(|pct| {
            let phase = match pct {
                0..=9 => "QUEUED",
                10..=74 => "WORLD",
                75..=84 => "PACK",
                85..=94 => "CHECK",
                _ => "APPLY",
            };
            let title = Box::leak(format!("{pct}% {phase}\0").into_boxed_str());
            [b"OFFICIAL\0".as_ptr() as usize, title.as_ptr() as usize]
        })
    })
}
#[derive(Default)]
struct Meter {
    request: (u32, u32, u32),
    step: usize,
    start: u32,
}
impl Meter {
    fn update(&mut self, request: (u32, u32, u32), step: usize, now: u32) -> usize {
        if self.request != request || step > self.step {
            *self = Self {
                request,
                step,
                start: now,
            };
        }
        // Estimate within a confirmed phase only. Missing stage files cannot rewind it.
        let (base, span, ms) = [
            (0, 9, 500),
            (10, 64, 6000),
            (75, 9, 1600),
            (85, 9, 600),
            (95, 4, 500),
        ][self.step];
        let elapsed = now.wrapping_sub(self.start).min(ms);
        (base + elapsed * span / ms) as usize
    }
}
thread_local! {static METER:Cell<Meter>=Cell::new(Meter::default());}
#[test]
fn meter_progress() {
    let mut m = Meter::default();
    let key = (3, 307, 4);
    let t = u32::MAX - 1000;
    let seq: Vec<_> = (0..=70)
        .map(|i| m.update(key, if i == 25 { 0 } else { 1 }, t.wrapping_add(i * 100)))
        .collect();
    assert_eq!(seq[0], 10);
    assert_eq!(seq[70], 74);
    assert!(seq.windows(2).all(|p| p[1] >= p[0] && p[1] - p[0] <= 2));
    assert_eq!(m.update(key, 4, 6200), 95);
    assert_eq!(m.update(key, 4, 8200), 99);
    assert_eq!(m.update((3, 307, 9), 0, 8300), 0);
    for row in labels() {
        assert!(known_label(row.as_ptr() as usize));
    }
}
pub(super) fn percentage(addr:usize)->Option<usize>{labels().iter().position(|row|row.as_ptr() as usize==addr)}
pub(super) fn known_label(addr: usize) -> bool {
    [options(), busy(), retry()].contains(&addr)
        || labels().iter().any(|a| a.as_ptr() as usize == addr)
}
fn stage(raw: &[u8], tag: u32) -> usize {
    if raw.len() == 4
        && raw[..3] == *format!("{tag:03}").as_bytes()
        && (b'1'..=b'5').contains(&raw[3])
    {
        (raw[3] - b'1') as usize
    } else {
        0
    }
}
pub(super) fn progress(n: u32) -> usize {
    if WAITING.load(Ordering::Relaxed) != n {
        return busy();
    }
    let tag = WANTED_VARIANT.load(Ordering::Relaxed);
    let raw = std::fs::read(format!("Jobs/zz{n:04x}.stage")).unwrap_or_default();
    let request = (n, tag, SENT_AT.load(Ordering::Relaxed));
    let pct = METER.with(|cell| {
        let mut m = cell.take();
        let value = m.update(request, stage(&raw, tag), unsafe { GetTickCount() });
        cell.set(m);
        value
    });
    labels()[pct].as_ptr() as usize
}
pub(super) unsafe fn cancel() {
    if let Some(t) = TICKET.with(|c| c.take()) {
        KillTimer(0, t.timer);
        log_debug("[5U2b] auto cancelled");
    }
}
pub(super) unsafe fn arm(menu: usize, item: usize, n: u32, tag: u32) {
    let Some(manager) = safe_read_u32(menu + 0x6c) else {
        return;
    };
    let timer = SetTimer(0, 0, 100, resume);
    if timer == 0 {
        log_debug("[5U2b] timer unavailable, manual GO");
        return;
    }
    TICKET.with(|c| {
        c.set(Some(Ticket {
            timer,
            menu,
            manager: manager as usize,
            item,
            n,
            tag,
        }))
    });
    log_debug(&format!("[5U2b] armed zz{n:04x} variant={tag:03}"));
}
#[cfg(test)]
pub(super) unsafe fn check_ticket(menu: usize, manager: usize, item: usize) {
    let t = Ticket {
        timer: 0,
        menu,
        manager,
        item,
        n: 1,
        tag: 200,
    };
    assert!(active(t).is_some());
    assert!(active(Ticket { tag: 305, ..t }).is_none());
    assert!(active(Ticket { n: 2, ..t }).is_none());
    assert!(active(Ticket { item: 0, ..t }).is_none());
    *((manager + 0x198) as *mut usize) = usize::MAX;
    assert!(active(t).is_none());
}
unsafe fn active(t: Ticket) -> Option<()> {
    let m = t.manager;
    let i = safe_read_u32(m + 0x198)? as usize;
    if i >= 100
        || safe_read_u32(m + 8 + 4 * i)? as usize != t.menu
        || safe_read_u32(t.menu + 0x6c)? as usize != m
    {
        return None;
    }
    let p = current_pair(t.menu)?;
    if p.index < CUSTOM || !(0..20).any(|i| row(t.menu, i) == Some(t.item)) {
        return None;
    }
    if safe_read_u32(t.item)? != [24, 5][p.mode] || *((t.item + 0x1a) as *const u8) != 0 {
        return None;
    }
    let pos = resident(app_ready()?.0, p.index)?.0;
    (pos as u32 + 1 == t.n && climate::variant(pos)? == t.tag).then_some(())
}
unsafe extern "system" fn resume(_: usize, _: u32, id: usize, _: u32) {
    let Some(t) = TICKET.with(|c| c.get()).filter(|t| t.timer == id) else {
        return;
    };
    if active(t).is_none() {
        cancel();
        return;
    }
    let waiting = pending();
    if FAILED.load(Ordering::Relaxed) == t.n || TIMED_OUT.load(Ordering::Relaxed) != 0 {
        cancel();
        return;
    }
    if waiting != 0 {
        return;
    }
    TICKET.with(|c| c.set(None));
    KillTimer(0, id);
    let key = format!("zz{:04x}", t.n);
    if !matches_variant(&key, t.tag)
        || !std::path::Path::new(&format!("Data/Tracks/{key}_meta.fso")).is_file()
    {
        FAILED.store(t.n, Ordering::Relaxed);
        log_debug("[5U2b] auto stopped, package incomplete");
        return;
    }
    log_debug(&format!("[5U2b] auto GO {key} variant={:03}", t.tag));
    go(t.menu, 0, t.item);
}
#[test]
fn label_bounds() {
    for i in 0..5 {
        let raw = format!("307{}", i + 1);
        assert_eq!(stage(raw.as_bytes(), 307), i);
        assert_eq!(stage(raw.as_bytes(), 305), 0);
        assert!(known_label(labels()[i].as_ptr() as usize));
    }
    for bad in ["", "307", "3070", "3076", "30720"] {
        assert_eq!(stage(bad.as_bytes(), 307), 0)
    }
}

//! E3 virtual catalogue with two rotating native custom slots.
use super::*;
pub(super) mod climate;
mod launch;
pub(super) mod card;
use std::sync::atomic::AtomicU32;

const CATEGORY: u32 = 0x7f01;
const CUSTOM: u32 = 8;
const QR: u32 = 4;
const TT: u32 = 0x17;
const PREV: usize = 0x417b90;
const NEXT: usize = 0x417d50;
static LAST_CUSTOM: [AtomicU32; 2] = [AtomicU32::new(0), AtomicU32::new(0)];
static LAST: [AtomicU32; 2] = [AtomicU32::new(0), AtomicU32::new(0)];
static MENUS: [AtomicUsize; 2] = [AtomicUsize::new(0), AtomicUsize::new(0)];
static OPTIONS: OnceLock<[usize; 2]> = OnceLock::new();

fn options() -> usize {
    OPTIONS
        .get_or_init(|| {
            [
                b"OFFICIAL\0".as_ptr() as usize,
                b"CUSTOM\0".as_ptr() as usize,
            ]
        })
        .as_ptr() as usize
}

// Keys are six bytes like the engine-owned strings. Only the name pointer
// is borrowed from the process-lifetime catalogue, never the freed key.
struct Entry {
    key: [u8; 6],
    name: CString,
}
fn parse(text: &str) -> Option<Vec<Entry>> {
    let mut list = Vec::new();
    for line in text.lines() {
        let (key, name) = line.split_once('\t')?;
        if key != format!("zz{:04x}", list.len() + 1)
            || key.len() != 6
            || name.is_empty()
            || name.len() > 15
            || !name.bytes().all(|c| (32..127).contains(&c))
        {
            return None;
        }
        list.push(Entry {
            key: key.as_bytes().try_into().ok()?,
            name: CString::new(name).ok()?,
        });
    }
    (!list.is_empty()).then_some(list)
}
fn runtime_ready(game: &std::path::Path) -> bool {
    let jobs = game.join("Jobs");
    std::fs::read(game.join("e4.lab")).as_deref().ok() == Some(b"5S4E4")
        && jobs.join("5z2.enabled").is_file()
        && std::fs::read(jobs.join("5z2.enabled")).as_deref().ok() == Some(b"1")
        && jobs.join("OEM5Z2").is_dir()
        && jobs.join("request").is_file()
        && game.join("../BSR_MapCache").is_dir()
        && ["library.tsv", "climate.tsv", "cards.tsv"].iter().all(|p| game.join(p).is_file())
}

pub(super) fn ready() -> bool {
    static READY: OnceLock<bool> = OnceLock::new();
    cfg!(test) || *READY.get_or_init(|| runtime_ready(std::path::Path::new(".")))
}

#[test]
fn runtime_requires_lab_and_assets() {
    let base = std::env::temp_dir().join(format!("bsr-ready-{}",std::process::id()));
    std::fs::create_dir(&base).unwrap();
    let game = base.join("Game");
    assert!(!runtime_ready(&game));
    for dir in ["Game","Game/Jobs","Game/Jobs/OEM5Z2","BSR_MapCache"] {
        std::fs::create_dir(base.join(dir)).unwrap();
    }
    let inputs = [("e4.lab","5S4E4"),("library.tsv","a"),("climate.tsv","a"),
        ("cards.tsv","a"),("Jobs/request",""),("Jobs/5z2.enabled","1")];
    for (p,value) in inputs { std::fs::write(game.join(p),value).unwrap(); }
    assert!(runtime_ready(&game));
    for (p,value) in inputs {
        std::fs::remove_file(game.join(p)).unwrap();
        assert!(!runtime_ready(&game));
        std::fs::write(game.join(p),value).unwrap();
    }
    for dir in ["Game/Jobs/OEM5Z2","BSR_MapCache"] {
        std::fs::remove_dir(base.join(dir)).unwrap();
        assert!(!runtime_ready(&game));
        std::fs::create_dir(base.join(dir)).unwrap();
    }
    std::fs::write(game.join("Jobs/5z2.enabled"),"0").unwrap();
    assert!(!runtime_ready(&game));
    for (p,_) in inputs { std::fs::remove_file(game.join(p)).unwrap(); }
    for dir in ["Game/Jobs/OEM5Z2","Game/Jobs","Game","BSR_MapCache",""] {
        std::fs::remove_dir(base.join(dir)).unwrap();
    }
}

fn library() -> Option<&'static [Entry]> {
    if !ready() { return None; }
    static DATA: OnceLock<Option<Vec<Entry>>> = OnceLock::new();
    DATA.get_or_init(|| {
        #[cfg(test)]
        let text = (1..=100)
            .map(|i| format!("zz{i:04x}\tMap{i}\n"))
            .collect::<String>();
        #[cfg(not(test))]
        let text = std::fs::read_to_string("library.tsv").ok()?;
        parse(&text)
    })
    .as_deref()
}
fn ordinal(key: &str) -> Option<usize> {
    if key.len() != 6 || !key.starts_with("zz") {
        return None;
    }
    let n = usize::from_str_radix(&key[2..], 16).ok()?.checked_sub(1)?;
    (library()?.get(n)?.key == key.as_bytes()).then_some(n)
}
pub(super) fn valid_key(key: &str) -> bool {
    ordinal(key).is_some()
}
pub(super) fn preview_path(path: &str) -> Option<String> {
    let file = path.rsplit(['/', '\\']).next()?;
    if file.len() != 20 {
        return None;
    }
    let low = file.to_ascii_lowercase();
    let key = low.strip_prefix("menutrack_")?.strip_suffix(".fso")?;
    if ordinal(key)? < 2 {
        return None;
    }
    Some(format!(
        "{}vpreview_{key}.fso",
        &path[..path.len() - file.len()]
    ))
}
unsafe fn resident(a: usize, slot: u32) -> Option<(usize, usize)> {
    let key = safe_read_u32(a + 0x1c8 + 4 * slot as usize)? as usize;
    if key < 0x10000 || IsBadReadPtr(key as *const c_void, 7) != 0 {
        return None;
    }
    let bytes = std::slice::from_raw_parts(key as *const u8, 7);
    if bytes[6] != 0 {
        return None;
    }
    Some((ordinal(std::str::from_utf8(&bytes[..6]).ok()?)?, key))
}
fn step(pos: usize, count: usize, right: bool) -> usize {
    if right {
        (pos + 1) % count
    } else {
        (pos + count - 1) % count
    }
}
unsafe fn activate(a: usize, current: u32, total: u32, pos: usize) -> Option<(u32, usize)> {
    let target = library()?.get(pos)?;
    for s in CUSTOM..total {
        if resident(a, s)?.0 == pos {
            return Some((s, 0));
        }
    }
    // Never evict the scene currently being shown. Keep its ownership
    // with BSR until the TRACK callback has selected the replacement.
    let displayed = safe_read_u32(a + 0x2d960)?;
    let s = (CUSTOM..total).find(|&v| v != current && v != displayed)?;
    let (_, ptr) = resident(a, s)?;
    let scene = a + 0x218 + s as usize * 4;
    let old = safe_read_u32(scene)? as usize;
    #[cfg(not(test))]
    {
        let k = std::str::from_utf8(&target.key).ok()?;
        let root = std::path::Path::new("Data/Tracks");
        let preview = if pos < 2 { "menutrack" } else { "vpreview" };
        if !root.join(format!("{preview}_{k}.fso")).is_file() {
            return None;
        }
        if old != 0
            && (!site_calls(0x43b74c, 0x461630) || IsBadReadPtr(old as *const c_void, 16) != 0)
        {
            return None;
        }
    }
    std::ptr::copy_nonoverlapping(target.key.as_ptr(), ptr as *mut u8, 6);
    *((a + 0x178 + s as usize * 4) as *mut usize) = target.name.as_ptr() as usize;
    *(scene as *mut usize) = 0;
    Some((s, old))
}
fn choose(
    current: u32,
    last: u32,
    category: bool,
    right: bool,
    total: u32,
    custom: u32,
) -> Option<u32> {
    if !(9..=20).contains(&total) || current >= total {
        return None;
    }
    let official = current < CUSTOM;
    if category {
        return Some(if official {
            if (CUSTOM..total).contains(&custom) {
                custom
            } else {
                CUSTOM
            }
        } else if last < CUSTOM {
            last
        } else {
            0
        });
    }
    let (start, len) = if official {
        (0, CUSTOM)
    } else {
        (CUSTOM, total - CUSTOM)
    };
    Some(start + (current - start + if right { 1 } else { len - 1 }) % len)
}
unsafe fn app_ready() -> Option<(usize, u32)> {
    #[cfg(test)]
    let a = tests::APP.load(Ordering::Relaxed);
    #[cfg(not(test))]
    let a = safe_read_u32(VA_APP_GLOBAL)? as usize;
    if a < 0x10000 {
        return None;
    }
    let total = safe_read_u32(a + 0x160)?;
    if total != CUSTOM + library()?.len().min(2) as u32 {
        return None;
    }
    for i in CUSTOM..total {
        resident(a, i)?;
        if safe_read_u32(a + 0x268 + i as usize * 4)? != 6 {
            return None;
        }
    }
    Some((a, total))
}

unsafe extern "fastcall" fn before_track(
    menu: usize,
    _: usize,
    id: u32,
    title: *const c_char,
    flags: u32,
    kind: u32,
    help: *const c_char,
) -> u8 {
    let orig: MenuAddItemFn = std::mem::transmute(VA_MENU_ADD_ITEM);
    if matches!(id, QR | TT)
        && kind == 3
        && app_ready().is_some()
        && safe_read_u32(menu + 0x18).is_some_and(|n| n < 9)
    {
        let v = add_spinner_row(
            menu,
            CATEGORY,
            b"TRACK TYPE\0",
            b"Press GO once. The race starts when ready. Changing settings or leaving this menu cancels auto-start.\0",
            options() as *const *const c_char,
            2,
            0,
        );
        if v != 0 {
            MENUS[(id == QR) as usize].store(menu, Ordering::Relaxed);
            log_debug(&format!("[5S4E4] added TRACK TYPE track_id={id}"));
        }
    }
    orig(menu, 0, id, title, flags, kind, help)
}

unsafe fn row(menu: usize, i: usize) -> Option<usize> {
    if i >= 20 || i >= safe_read_u32(menu + 0x18)? as usize {
        return None;
    }
    let r = safe_read_u32(menu + 0x1c + i * 4)? as usize;
    (r >= 0x10000 && IsBadReadPtr(r as *const c_void, 0x1c) == 0).then_some(r)
}

unsafe fn spinner(r: usize) -> Option<usize> {
    let v = safe_read_u32(r + 0x10)? as usize;
    if v < 0x10000 || IsBadReadPtr(v as *const c_void, 0x38) != 0 || safe_read_u32(v) != Some(3) {
        return None;
    }
    Some(v)
}

struct Pair {
    total: u32,
    mode: usize,
    category: usize,
    track: usize,
    cv: usize,
    tv: usize,
    index: u32,
}
unsafe fn pair(menu: usize, i: usize) -> Option<Pair> {
    let mode = MENUS
        .iter()
        .position(|m| m.load(Ordering::Relaxed) == menu)?;
    let category = row(menu, i)?;
    if safe_read_u32(category) != Some(CATEGORY) {
        return None;
    }
    let track = row(menu, i + 1)?;
    if safe_read_u32(track) != Some([TT, QR][mode]) {
        return None;
    }
    let cv = spinner(category)?;
    let tv = spinner(track)?;
    let (a, total) = app_ready()?;
    if !launch::known_label(safe_read_u32(cv + 0x30)? as usize)
        || safe_read_u32(cv + 0x2c)? != 2
        || safe_read_u32(tv + 0x30)? as usize != a + 0x178
        || safe_read_u32(tv + 0x2c)? != total
    {
        return None;
    }
    let index = safe_read_u32(tv + 0x28)?;
    (index < total).then_some(Pair {
        total,
        mode,
        category,
        track,
        cv,
        tv,
        index,
    })
}

// The engine has already run the setup callbacks for every row when layout starts.
pub(super) unsafe fn layout(menu: usize, i: usize) {
    if let Some(p) = pair(menu, i) {
        crate::bandit::forget_restart();
        climate::sync(menu, &p, "open");
        *((p.cv + 0x28) as *mut u32) = (p.index >= CUSTOM) as u32;
        if p.index < CUSTOM {
            LAST[p.mode].store(p.index, Ordering::Relaxed);
        } else {
            if let Some((pos, _)) = app_ready().and_then(|(a, _)| resident(a, p.index)) {
                LAST_CUSTOM[p.mode].store(pos as u32, Ordering::Relaxed);
            }
        }
        crate::mirror::clear_frame();
        #[cfg(not(test))]
        log_debug(&format!(
            "[5S4E4] open mode={} index={}",
            ["Practice", "Quick Race"][p.mode],
            p.index
        ));
    }
}

unsafe fn handle(menu: usize, right: bool) -> Option<()> {
    launch::cancel();
    if !MENUS.iter().any(|m| m.load(Ordering::Relaxed) == menu) {
        return None;
    }
    let i = safe_read_u32(menu + 0x70)? as usize;
    let selected = row(menu, i)?;
    if card::champ::locked(menu,i){return Some(())}
    if card::garage::change(menu,selected,right) || climate::change(menu, selected, right) {
        return Some(());
    }
    let category = match safe_read_u32(selected)? {
        CATEGORY => true,
        QR | TT => false,
        _ => return None,
    };
    let p = pair(menu, if category { i } else { i.checked_sub(1)? })?;
    if *((selected + 0x1a) as *const u8) != 0 {
        return Some(());
    }
    let manager = safe_read_u32(menu + 0x6c)? as usize;
    let callback = safe_read_u32(manager + 0x1d0)? as usize;
    let context = safe_read_u32(manager + 0x1d4)? as usize;
    if callback == 0 {
        return Some(());
    }
    if p.index < CUSTOM {
        LAST[p.mode].store(p.index, Ordering::Relaxed);
    } else {
        if let Some((pos, _)) = app_ready().and_then(|(a, _)| resident(a, p.index)) {
            LAST_CUSTOM[p.mode].store(pos as u32, Ordering::Relaxed);
        }
    }
    let (a, _) = app_ready()?;
    let (next, old) = if (p.index < CUSTOM) == category {
        let n = library()?.len();
        let pos = if category {
            LAST_CUSTOM[p.mode].load(Ordering::Relaxed) as usize % n
        } else {
            card::jump(resident(a, p.index)?.0,n,right,!cfg!(test) && GetAsyncKeyState(0x10)<0)
        };
        let Some(pair) = activate(a, p.index, p.total, pos) else {
            #[cfg(not(test))]
            log_debug("[5S4E4] activation refused");
            return Some(());
        };
        LAST_CUSTOM[p.mode].store(pos as u32, Ordering::Relaxed);
        pair
    } else {
        (
            choose(
                p.index,
                LAST[p.mode].load(Ordering::Relaxed),
                category,
                right,
                p.total,
                CUSTOM,
            )?,
            0,
        )
    };
    if next == p.index {
        return Some(());
    }
    climate::restore(menu, &p);
    *((p.tv + 0x28) as *mut u32) = next;
    *((p.cv + 0x28) as *mut u32) = (next >= CUSTOM) as u32;
    // Same menu change event as stock left/right. The native TRACK handler
    // selects the preview and rebinds the correct weather row (9 or 27).
    let notify: unsafe extern "C" fn(usize, usize, u32, usize) = std::mem::transmute(callback);
    notify(menu, p.track, if right { 3 } else { 2 }, context);
    #[cfg(not(test))]
    {
        if old != 0
            && safe_read_u32(a + 0x2d960) == Some(next)
            && safe_read_u32(a + 0x218 + next as usize * 4).unwrap_or(0) != 0
        {
            let release: unsafe extern "C" fn(usize) = std::mem::transmute(0x461630usize);
            release(old);
        }
        if next >= CUSTOM {
            if let Some((pos, _)) = resident(a, next) {
                log_debug(&format!(
                    "[5S4E4] virtual={} key=zz{:04x} slot={} preview={:?}",
                    pos + 1,
                    pos + 1,
                    next,
                    safe_read_u32(a + 0x218 + next as usize * 4)
                ));
            }
        }
    }
    #[cfg(test)]
    let _ = old;
    #[cfg(test)]
    let refresh: MenuRefreshItemFn = tests::refresh;
    #[cfg(not(test))]
    let refresh: MenuRefreshItemFn = std::mem::transmute(VA_MENU_REFRESH_ITEM);
    refresh(menu, 0, p.track);
    refresh(menu, 0, p.category);
    if let Some(now) = current_pair(menu) {
        climate::sync(menu, &now, "track");
    }
    #[cfg(not(test))]
    let (a, _) = app_ready()?;
    #[cfg(not(test))]
    log_debug(&format!(
        "[5S4E4] mode={} category={} from={} to={} native={:?} weather_count={:?}",
        ["Practice", "Quick Race"][p.mode],
        if next >= CUSTOM { "Custom" } else { "Official" },
        p.index,
        next,
        safe_read_u32(a + 0x2d960),
        safe_read_u32(a + 0x268 + 4 * next as usize)
    ));
    Some(())
}

unsafe extern "fastcall" fn left(menu: usize, edx: usize) {
    if handle(menu, false).is_none() {
        let orig: unsafe extern "fastcall" fn(usize, usize) = std::mem::transmute(PREV);
        orig(menu, edx);
    }
}
unsafe extern "fastcall" fn right(menu: usize, edx: usize) {
    if handle(menu, true).is_none() {
        let orig: unsafe extern "fastcall" fn(usize, usize) = std::mem::transmute(NEXT);
        orig(menu, edx);
    }
}

// Event 4 is dispatched by 4185C0 for both keyboard and mouse.
// The launcher accepts just one six-byte catalogue key at a time.
const ACTIVATE: usize = 0x4185c0;
static WAITING: AtomicU32 = AtomicU32::new(0);
static WANTED_VARIANT: AtomicU32 = AtomicU32::new(0);
static SENT_AT: AtomicU32 = AtomicU32::new(0);
static TIMED_OUT: AtomicU32 = AtomicU32::new(0);
fn overdue(ms: u32, unclaimed: bool) -> bool {
    ms >= 90000 || (unclaimed && ms >= 8000)
}
fn matches_variant(k: &str, tag: u32) -> bool {
    std::fs::read(format!("Jobs/{k}.ready")).ok().as_deref() == Some(format!("{tag:03}").as_bytes())
}
static LAST_CHECK: AtomicU32 = AtomicU32::new(0);
static FAILED: AtomicU32 = AtomicU32::new(0);
static BUSY: OnceLock<[usize; 2]> = OnceLock::new();
static RETRY: OnceLock<[usize; 2]> = OnceLock::new();

fn pending() -> u32 {
    let n = WAITING.load(Ordering::Relaxed);
    if n == 0 {
        return 0;
    }
    let path = format!("Jobs/zz{n:04x}");
    if matches_variant(
        &format!("zz{n:04x}"),
        WANTED_VARIANT.load(Ordering::Relaxed),
    ) {
        WAITING.store(0, Ordering::Relaxed);
        log_debug(&format!("[5S4E4] ready zz{n:04x}"));
        return 0;
    }
    if std::path::Path::new(&(path + ".error")).is_file() {
        FAILED.store(n, Ordering::Relaxed);
        WAITING.store(0, Ordering::Relaxed);
        log_debug(&format!("[5S4E4] build failed zz{n:04x}"));
        return 0;
    }
    let ms = unsafe { GetTickCount() }.wrapping_sub(SENT_AT.load(Ordering::Relaxed));
    if overdue(
        ms,
        std::fs::metadata("Jobs/request").map_or(true, |m| m.len() != 0),
    ) && TIMED_OUT.swap(n, Ordering::Relaxed) == 0
    {
        log_debug(&format!(
            "[5U2] worker timeout zz{n:04x} after {ms}ms; restart starter"
        ));
    }
    n
}
unsafe fn current_pair(menu: usize) -> Option<Pair> {
    if !MENUS.iter().any(|m| m.load(Ordering::Relaxed) == menu) {
        return None;
    }
    (0..safe_read_u32(menu + 0x18)?.min(20) as usize).find_map(|i| pair(menu, i))
}
unsafe fn status(menu: usize, p: &Pair) {
    let target = if p.index >= CUSTOM {
        app_ready()
            .and_then(|(a, _)| resident(a, p.index))
            .map(|(i, _)| i as u32 + 1)
            .unwrap_or(0)
    } else {
        0
    };
    let label = if target == 0 {
        options()
    } else if pending() != 0 {
        // A late worker can still publish files. Keep GO gated until it finishes.
        if TIMED_OUT.load(Ordering::Relaxed) != 0 {
            retry()
        } else {
            launch::progress(target)
        }
    } else if FAILED.load(Ordering::Relaxed) == target {
        retry()
    } else {
        options()
    };
    let at = (p.cv + 0x30) as *mut usize;
    if *at != label {
        *at = label;
        let refresh: MenuRefreshItemFn = std::mem::transmute(VA_MENU_REFRESH_ITEM);
        refresh(menu, 0, p.category);
    }
    // Same highlight font as native refresh 0x417F00, value only.
    // Refresh restores the regular font when the label returns to options.
    if label!=options() && label!=retry() {
        let manager=safe_read_u32(menu+0x6c).unwrap_or(0) as usize;
        let widget=safe_read_u32(p.cv+4).unwrap_or(0) as usize;
        if manager>=65536 && widget>=65536 {
            if let (Some(regular),Some(accent),Some(current))=(safe_read_u32(manager+0x200),safe_read_u32(manager+0x204),safe_read_u32(widget+0x44)){
                if current==regular && accent>=65536 { *((widget+0x44) as *mut u32)=accent; }
            }
        }
    }
}
fn busy() -> usize {
    BUSY.get_or_init(|| {
        [
            b"OFFICIAL\0".as_ptr() as usize,
            b"0% WAITING\0".as_ptr() as usize,
        ]
    })
    .as_ptr() as usize
}
fn retry() -> usize {
    RETRY
        .get_or_init(|| {
            [
                b"OFFICIAL\0".as_ptr() as usize,
                b"BUILD ERROR\0".as_ptr() as usize,
            ]
        })
        .as_ptr() as usize
}

pub(super) unsafe fn tick(menu: usize) {
    if !MENUS.iter().any(|m| m.load(Ordering::Relaxed) == menu) {
        return;
    }
    let now = GetTickCount();
    let interval=if WAITING.load(Ordering::Relaxed)!=0 {100} else {200};
    if now.wrapping_sub(LAST_CHECK.load(Ordering::Relaxed)) < interval {
        return;
    }
    LAST_CHECK.store(now, Ordering::Relaxed);
    if let Some(p) = current_pair(menu) {
        status(menu, &p)
    }
}
fn can_start(n: u32, tag: u32) -> bool {
    if pending() != 0 {
        return false;
    }
    let k = format!("zz{n:04x}");
    if matches_variant(&k, tag)
        && std::path::Path::new(&format!("Data/Tracks/{k}_meta.fso")).is_file()
    {
        if let Ok(f) = std::fs::OpenOptions::new()
            .write(true)
            .open(format!("Jobs/{k}.ready"))
        {
            let _ = f.set_modified(std::time::SystemTime::now());
        }
        log_debug(&format!("[5U2] GO {k} variant={tag:03}"));
        return true;
    }
    let error = format!("Jobs/{k}.error");
    if std::path::Path::new(&error).exists() && std::fs::remove_file(error).is_err() {
        return false;
    }
    // The launcher owns the mailbox. Replacing it can change the Windows owner/ACL.
    let written = std::fs::OpenOptions::new()
        .write(true)
        .truncate(true)
        .open("Jobs/request")
        .and_then(|mut f| std::io::Write::write_all(&mut f, format!("{k} {tag:03}").as_bytes()));
    if written.is_ok() {
        SENT_AT.store(unsafe { GetTickCount() }, Ordering::Relaxed);
        TIMED_OUT.store(0, Ordering::Relaxed);
        WANTED_VARIANT.store(tag, Ordering::Relaxed);
        WAITING.store(n, Ordering::Relaxed);
        FAILED.store(0, Ordering::Relaxed);
        log_debug(&format!("[5U2] request {k} variant={tag:03}"));
    } else {
        FAILED.store(n, Ordering::Relaxed);
        log_debug(&format!("[5U2] request unavailable {:?}", written.err()));
    }
    false
}
// Both class rows reference the same class list (431A17 and 431C26).
unsafe fn selection(menu:usize,p:&Pair,pos:usize)->Option<crate::records::Selection>{
    record_selection(menu,p,pos,false)
}
unsafe fn record_selection(menu:usize,p:&Pair,pos:usize,starting:bool)->Option<crate::records::Selection>{
    let class_id=[21,2][p.mode];
    let row_ptr=(0..20).filter_map(|i|row(menu,i)).find(|&r|safe_read_u32(r)==Some(class_id))?;
    let v=spinner(row_ptr)?;
    let class=safe_read_u32(v+0x28)?;
    if class>=safe_read_u32(v+0x2c)? { return None }
    let (oem,tag)=if p.index<CUSTOM {
        let (key,tag)=climate::oem::record(menu,p,starting)?;
        (Some(key),tag)
    }else{(None,climate::variant(pos)?)};
    let class=card::garage::driving(menu).map_or(class,|i|7001+i as u32);
    Some(crate::records::Selection{oem,pos,class,dir:direction_value(),tag,practice:p.mode==0})
}
unsafe extern "fastcall" fn go(menu: usize, edx: usize, item: usize) {
    let Some(item)=card::champ::route_item(menu,item) else{return};
    launch::cancel();
    let id = safe_read_u32(item);
    if matches!(id, Some(5) | Some(24)) && MENUS.iter().any(|m| m.load(Ordering::Relaxed) == menu) {
        if !current_pair(menu).is_some_and(|p|card::champ::arm(menu,&p)){return;}
        climate::oem::clear();
        crate::bandit::arm(0,None);
        crate::records::arm(None);
        let Some(p) = current_pair(menu) else {
            log_debug("[5S4E4] invalid menu");
            return;
        };
        if p.index >= CUSTOM {
            let Some((a, _)) = app_ready() else { return };
            let Some((pos, _)) = resident(a, p.index) else {
                return;
            };
            let Some(tag) = climate::variant(pos) else {
                log_debug("[5U2] no climate settings");
                return;
            };
            let n = pos as u32 + 1;
            if !can_start(n, tag) {
                if WAITING.load(Ordering::Relaxed) == n
                    && WANTED_VARIANT.load(Ordering::Relaxed) == tag
                    && TIMED_OUT.load(Ordering::Relaxed) == 0
                {
                    launch::arm(menu, item, n, tag);
                }
                status(menu, &p);
                return;
            }
            climate::sync(menu, &p, "GO");
            crate::records::arm(selection(menu,&p,pos));
        }else{
            if climate::oem::selected(&p){climate::sync(menu,&p,"GO");}
            crate::records::arm(record_selection(menu,&p,p.index as usize,true));
        }
        crate::bandit::arm(p.mode,card::garage::driving(menu));
    }
    let orig: unsafe extern "fastcall" fn(usize, usize, usize) = std::mem::transmute(ACTIVATE);
    orig(menu, edx, item)
}

unsafe extern "fastcall" fn practice_weather(menu:usize,_:usize,id:u32,label:*const c_char,flags:u32,kind:u32,help:*const c_char)->u8 {
    if id==0x1b && kind==3 {climate::insert(menu);}
    let add:MenuAddItemFn=std::mem::transmute(VA_MENU_ADD_ITEM);
    add(menu,0,id,label,flags,kind,help)
}
pub(super) unsafe fn install() {
    if site_calls(0x4179b2,0x419860){patch_rel32(0x4179b2,0xe8,card::paint as *const () as usize);}
    let sites = [
        (0x431a02,VA_MENU_ADD_ITEM,card::garage::before_class as *const () as usize),
        (0x431c11,VA_MENU_ADD_ITEM,card::garage::before_class as *const () as usize),
        (0x431b50,VA_MENU_ADD_ITEM,practice_weather as *const () as usize),
        (0x4195e4, ACTIVATE, go as *const () as usize),
        (0x41967c, ACTIVATE, go as *const () as usize),
        (0x419650, PREV, left as *const () as usize),
        (0x419660, NEXT, right as *const () as usize),
        (
            0x431aa3,
            VA_MENU_ADD_ITEM,
            before_track as *const () as usize,
        ),
        (
            0x431cac,
            VA_MENU_ADD_ITEM,
            before_track as *const () as usize,
        ),
    ];
    if !site_calls(0x419023, 0x4181c0) || !sites.iter().all(|&(at, old, _)| site_calls(at, old)) {
        return;
    }
    for (at, _, new) in sites {
        patch_rel32(at, 0xe8, new);
        if !site_calls(at, new) {
            return;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn gate_protocol() {
        // Run this fixture only in a dedicated, disposable test directory.
        let Some(root) = std::env::var_os("BSR_E4_FIXTURE") else {
            return;
        };
        let root = std::path::PathBuf::from(root);
        assert!(root.is_absolute() && !root.exists());
        std::fs::create_dir(&root).unwrap();
        let old = std::env::current_dir().unwrap();
        std::env::set_current_dir(&root).unwrap();
        std::fs::create_dir("Jobs").unwrap();
        std::fs::create_dir_all("Data/Tracks").unwrap();
        std::fs::write("Jobs/request", b"").unwrap();
        assert!(!overdue(7999, true));
        assert!(overdue(8000, true));
        assert!(!overdue(8000, false));
        assert!(overdue(90000, false));
        let mailbox = std::fs::File::open("Jobs/request").unwrap();
        std::fs::write("Jobs/zz0003.ready", b"000").unwrap();
        assert!(!can_start(3, 305));
        assert_eq!(mailbox.metadata().unwrap().len(), 10);
        assert_eq!(std::fs::read("Jobs/request").unwrap(), b"zz0003 305");
        assert!(!can_start(4, 100));
        assert_eq!(std::fs::read("Jobs/request").unwrap(), b"zz0003 305");
        std::fs::write("Jobs/zz0003.ready", b"305").unwrap();
        assert!(!can_start(3, 305));
        std::fs::write("Data/Tracks/zz0003_meta.fso", b"test").unwrap();
        assert!(can_start(3, 305));
        assert!(!can_start(3, 000));
        assert!(!can_start(3, 305));
        std::fs::write("Jobs/zz0003.ready", b"000").unwrap();
        assert!(can_start(3, 000));
        assert!(!can_start(2, 110));
        std::fs::write("Jobs/zz0002.error", b"ERROR").unwrap();
        assert_eq!(pending(), 0);
        assert_eq!(FAILED.load(Ordering::Relaxed), 2);
        std::env::set_current_dir(old).unwrap();
    }
    pub(super) static APP: AtomicUsize = AtomicUsize::new(0);
    static REFRESH: AtomicU32 = AtomicU32::new(0);
    pub(super) unsafe extern "fastcall" fn refresh(_: usize, _: usize, _: usize) {
        REFRESH.fetch_add(1, Ordering::Relaxed);
    }
    unsafe extern "C" fn change(_: usize, row: usize, event: u32, context: usize) {
        let out = context as *mut u32;
        *out = *(row as *const u32);
        *out.add(1) = event;
        let tv = *((row + 0x10) as *const usize);
        *out.add(2) = *((tv + 0x28) as *const u32);
    }
    #[test]
    fn tt_and_qr_rows() {
        let mut app = vec![0usize; 0x2d968 / 4 + 1];
        app[0x160 / 4] = 10;
        let mut keys = [*b"zz0001\0", *b"zz0002\0"];
        APP.store(app.as_mut_ptr() as usize, Ordering::Relaxed);
        for (mode, id) in [TT, QR].into_iter().enumerate() {
            for (i, key) in keys.iter_mut().enumerate() {
                *key = if i == 0 { *b"zz0001\0" } else { *b"zz0002\0" };
                app[0x1c8 / 4 + 8 + i] = key.as_mut_ptr() as usize;
                app[0x268 / 4 + 8 + i] = 6;
            }
            let mut observed = [0u32; 3];
            let mut manager = [0usize; 120];
            manager[0x1d0 / 4] = change as *const () as usize;
            manager[0x1d4 / 4] = observed.as_mut_ptr() as usize;
            let mut menu = [0usize; 32];
            let m = menu.as_mut_ptr() as usize;
            MENUS[1 - mode].store(0, Ordering::Relaxed);
            MENUS[mode].store(m, Ordering::Relaxed);
            menu[0x6c / 4] = manager.as_mut_ptr() as usize;
            menu[6] = 4;
            let mut rows = [[0usize; 8]; 6];
            let mut values = [[0usize; 16]; 6];
            for i in 0..4 {
                rows[i][0] = [CATEGORY, id, 200, if mode == 0 { 27 } else { 9 }][i] as usize;
                menu[7 + i] = rows[i].as_mut_ptr() as usize;
                rows[i][4] = values[i].as_mut_ptr() as usize;
                values[i][0] = 3;
            }
            values[0][11] = 2;
            values[0][12] = options();
            values[1][11] = 10;
            values[1][12] = app.as_ptr() as usize + 0x178;
            values[1][10] = 7;
            unsafe {
                layout(m, 0);
                for (cursor, right, event, slot) in [
                    (0, true, 3, 8),
                    (1, false, 2, 9),
                    (0, false, 2, 7),
                    (0, true, 3, 9),
                    (1, true, 3, 8),
                    (0, false, 2, 7),
                    (1, true, 3, 0),
                    (1, false, 2, 7),
                ] {
                    menu[28] = cursor;
                    handle(m, right).unwrap();
                    assert_eq!(observed, [id, event, slot]);
                    assert_eq!(values[0][10], (slot >= 8) as usize);
                    if slot == 9 {
                        assert_eq!(resident(app.as_ptr() as usize, 9).unwrap().0, 99);
                    }
                    app[0x2d960 / 4] = slot as usize;
                }
                assert_eq!(REFRESH.swap(0, Ordering::Relaxed), 16);
                menu[28] = 0;
                handle(m, true).unwrap();
                menu[28] = 1;
                let mut pos = 0;
                let base = app.as_ptr() as usize;
                for right in [true, false] {
                    for _ in 0..100 {
                        let before = values[1][10];
                        app[0x2d960 / 4] = before;
                        let previous = app[0x218 / 4 + before];
                        handle(m, right).unwrap();
                        pos = step(pos, 100, right);
                        let after = values[1][10];
                        assert_ne!(before, after);
                        assert_eq!(app[0x218 / 4 + before], previous);
                        assert_eq!(resident(base, after as u32).unwrap().0, pos);
                        assert_eq!(observed[2], after as u32);
                        if pos > 0 {
                            assert_eq!(
                                app[0x178 / 4 + after],
                                library().unwrap()[pos].name.as_ptr() as usize
                            );
                        }
                        app[0x218 / 4 + after] = pos + 1;
                    }
                    assert_eq!(pos, 0);
                }
                assert_eq!(REFRESH.swap(0, Ordering::Relaxed), 402);
                for i in 2..4 {
                    menu[28] = i;
                    assert!(handle(m, true).is_none());
                }
                menu[28] = 0;
                values[1][11] = 8;
                std::hint::black_box((&menu, &values));
                assert!(handle(m, true).is_none());
                assert_eq!(REFRESH.swap(0, Ordering::Relaxed), 0);
                values[1][11] = 10;
                values[1][10] = 8;
                keys[0] = *b"zz0001\0";
                app[0x1c8 / 4 + 8] = keys[0].as_mut_ptr() as usize;
                for (i, key) in ["wet\0", "cloudy\0", "sunset\0", "sunny\0", "rain\0"]
                    .iter()
                    .enumerate()
                {
                    app[(0x5d8 + 40 * 8) / 4 + i] = key.as_ptr() as usize;
                }
                for i in 4..6 {
                    rows[i][0] = 0x7f02 + i - 4;
                    rows[i][4] = values[i].as_mut_ptr() as usize;
                    values[i][0] = 3;
                    menu[7 + i] = rows[i].as_mut_ptr() as usize;
                }
                menu[6] = 6;
                values[3][11] = 6;
                values[3][12] = base + 0x2b8 + 40 * 8;
                climate::fixture();
                layout(m, 0);
                manager[0x198 / 4] = 1;
                manager[3] = m;
                rows[2][0] = [24, 5][mode];
                launch::check_ticket(m, manager.as_mut_ptr() as usize, menu[9]);
                rows[2][0] = 200;
                assert_eq!(values[3][10], 3);
                for (cursor, slot) in [(5, 2), (4, 1), (3, 1), (3, 0), (4, 2)] {
                    menu[28] = cursor;
                    handle(m, true).unwrap();
                    assert_eq!(observed, [if mode == 0 { 27 } else { 9 }, 3, slot]);
                    assert_eq!(values[3][11], 6);
                }
                climate::restore(m, &current_pair(m).unwrap());
                assert_eq!(values[3][12], base + 0x2b8 + 40 * 8);
                for (idx,key) in [(0,&b"real80\0"[..]),(2,&b"de_sluis\0"[..]),(1,b"baanbreker\0"),(3,b"evmc\0"),(4,b"mach\0"),(5,b"velodrome\0"),(6,b"KZS\0"),(7,b"Zwolle\0")] {
                    app[0x1c8/4+idx]=key.as_ptr() as usize;
                    let count=if idx==7 {2} else {6};
                    app[0x268/4+idx]=count;
                    values[3][11]=count;
                    for (n,k) in ["wet\0","cloudy\0","sunset\0","sunny\0","rain\0"].iter().enumerate(){
                        app[(0x5d8+40*idx)/4+n]=k.as_ptr() as usize;
                    }
                    values[1][10]=idx;
                    values[3][12]=base+0x2b8+40*idx;
                    if idx==7 {
                        app[(0x5d8+40*idx)/4]=b"sunny\0".as_ptr() as usize;
                        *((rows[3].as_mut_ptr() as usize+0x1a) as *mut u8)=1;
                    }
                    values[3][10]=count-1;
                    layout(m,0);
                    assert_eq!(values[4][11],5);
                    assert_eq!(climate::oem::record(m,&current_pair(m).unwrap(),false).map(|p|p.1),Some(if idx==7 {400}else{405}));
                    assert_eq!(values[4][10],0);
                    menu[28]=3;
                    assert!(handle(m,true).is_none());
                    menu[28]=4;
                    handle(m,false).unwrap();
                    assert_eq!(values[4][10],4);
                    assert_eq!(values[3][10],if idx==7 {0}else{1});
                    menu[28]=3;
                    handle(m,false).unwrap();
                    handle(m,false).unwrap();
                    assert_eq!(values[3][10],0);
                    menu[28]=5;
                    handle(m,true).unwrap();
                    assert_eq!(values[5][10],1);
                    menu[28]=4;
                    handle(m,true).unwrap();
                    assert_eq!(values[3][10],count-1);
                    assert_eq!(values[3][11],count);
                    if idx==7 {
                        assert_eq!(*((rows[3].as_ptr() as usize+0x1a) as *const u8),1);
                        *((rows[3].as_mut_ptr() as usize+0x1a) as *mut u8)=0;
                    }
                    assert_eq!(values[3][12],base+0x2b8+40*idx);
                    assert_eq!(values[5][11],1);
                }

                app[0x1c8/4+7]=0;
                values[1][10] = 7;
                layout(m, 0);
                assert_eq!(values[4][11], 1);
                menu[28] = 3;
                assert!(handle(m, true).is_none());
                std::hint::black_box((&menu, &values));
            }
        }
    }
    #[test]
    fn both_categories() {
        assert_eq!(
            preview_path("Data/Tracks/menutrack_zz0003.fso").unwrap(),
            "Data/Tracks/vpreview_zz0003.fso"
        );
        assert!(preview_path("menutrack_real80.fso").is_none());
        assert!(preview_path("menutrack_zz0002.fso").is_none());
        assert!(parse("zz0002\tA").is_none());
        for count in [1, 2, 4, 50, 100, 1000] {
            for i in 0..count {
                assert_eq!(step(step(i, count, true), count, false), i);
            }
        }
    }
}

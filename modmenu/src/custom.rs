//! Custom tracks: plays a track made with the track editor (`CustomTracks\<name>\`) in place of the donor track REAL80.
//!
//! The editor writes a track as the files of its donor track (`real80`) into `CustomTracks\<name>\`: the `Data\Tracks` files with flat names
//! (`real80_low.fso`, `real80_meta.fso`, ...), the `Data\Maps_high` / `Maps_low` files as `Maps_high\real80\...`. The choice is the line
//! `custom=<name>` of `bsr_mod.ini` (empty: the normal REAL80). While a valid name is set, every file of REAL80 that the game opens is read from
//! the custom folder instead, where the folder holds that file. Nothing in `Data` is replaced, the other seven tracks are not touched.
//!
//! The choice is made in OPTIONS -> DISPLAY (row CUSTOM TRACK: OFF and the folders of `CustomTracks`) or by the editor, which writes the ini; the
//! ini is re-read at most once a second, so the editor can switch the track while the game is running. A row in the menu of the Single Race and the
//! Time Trial crashed the game (an item id of 210 ended up as the class of the player in the race setup), so the row is only in the options.

use std::ffi::{c_char, CString};
use std::path::Path;
use std::ptr;
use std::sync::atomic::{AtomicBool, AtomicI32, AtomicU32, AtomicUsize, Ordering};
use std::sync::Mutex;

const DONOR: &str = "real80";
const MAX_TRACKS: usize = 8;
const ROW_ID: u32 = 206;

/// `custom=` of `bsr_mod.ini`.
static WANTED: Mutex<String> = Mutex::new(String::new());
/// `WANTED` when it names a folder that holds the donor's meta file, otherwise empty.
static ACTIVE: Mutex<String> = Mutex::new(String::new());
static GROUND3D: AtomicBool = AtomicBool::new(false);
static LAST_CHECK: AtomicU32 = AtomicU32::new(0);

/// The folders of `CustomTracks` that hold a track (sorted, at most MAX_TRACKS), read once.
static NAMES: Mutex<Vec<String>> = Mutex::new(Vec::new());
static SCANNED: AtomicBool = AtomicBool::new(false);
/// The row in OPTIONS -> DISPLAY and the value it showed when it was last seen.
static ITEM: AtomicUsize = AtomicUsize::new(0);
static ITEM_LAST: AtomicI32 = AtomicI32::new(0);
static mut OPTS: [*const c_char; MAX_TRACKS + 1] = [ptr::null(); MAX_TRACKS + 1];

static LBL: &[u8] = b"CUSTOM TRACK\0";
static HLP: &[u8] = b"Your own track from the track editor replaces the track REAL80 (pick REAL80 in Quick Race).\0";
static OPT_OFF: &[u8] = b"OFF\0";

fn is_plain(name: &str) -> bool {
    !name.is_empty() && name.len() <= 24 && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

/// Sets the chosen track (the name from `bsr_mod.ini` or from the menu row); an empty name or a folder without a track switches back to REAL80.
pub fn set_wanted(name: &str) {
    if let Ok(mut w) = WANTED.lock() {
        *w = name.to_string();
    }
    let valid = is_plain(name) && Path::new(&format!("CustomTracks\\{}\\{}_meta.fso", name, DONOR)).exists();
    if let Ok(mut a) = ACTIVE.lock() {
        *a = if valid { name.to_string() } else { String::new() };
    }
}

/// Re-reads `custom=` from `bsr_mod.ini` (at most once a second unless `force`).
fn refresh(force: bool) {
    // SAFETY: plain Win32 call without arguments.
    let now = unsafe { super::GetTickCount() };
    let last = LAST_CHECK.load(Ordering::Relaxed);
    if !force && last != 0 && now.wrapping_sub(last) < 1000 {
        return;
    }
    LAST_CHECK.store(now, Ordering::Relaxed);
    let mut name = String::new();
    if let Ok(txt) = std::fs::read_to_string("bsr_mod.ini") {
        for line in txt.lines() {
            if let Some((k, v)) = line.trim().split_once('=') {
                if k.trim().eq_ignore_ascii_case("custom") {
                    name = v.trim().to_string();
                }
            }
        }
    }
    set_wanted(&name);
}

fn active_name() -> Option<String> {
    refresh(false);
    let a = ACTIVE.lock().ok()?;
    if a.is_empty() {
        None
    } else {
        Some(a.clone())
    }
}

/// The `custom=` line of `bsr_mod.ini` (the mod rewrites the whole file now and then, so the line has to survive).
pub fn ini_line() -> String {
    format!("custom={}\n", WANTED.lock().map(|w| w.clone()).unwrap_or_default())
}

/// The file to open instead of `path` while a custom track is set: for a file of the donor track REAL80 the file of the same relative name
/// in `CustomTracks\<name>\`, when that exists. `None` for every other file.
pub fn map_path(path: &str) -> Option<String> {
    // SAFETY: only reads the row of the options menu after checking it (see `sync_items`).
    if unsafe { sync_items() } {
        super::save_mod_ini();                                   // the player picked a track in the options: remember it before the ini is read again
    }
    let name = active_name()?;
    let norm = path.replace('/', "\\");
    let low = norm.to_ascii_lowercase();
    let di = low.find("data\\")?;
    let prefix = &norm[..di];
    let rel = &norm[di + 5..];
    let rel_low = &low[di + 5..];
    let in_custom: &str = if let Some(file) = rel_low.strip_prefix("tracks\\") {
        let donor_file = file.starts_with(DONOR) && matches!(file.as_bytes().get(DONOR.len()), Some(b'_') | Some(b'.'));
        if !donor_file {
            return None;
        }
        &rel["tracks\\".len()..]
    } else if rel_low.starts_with("maps_high\\real80\\") || rel_low.starts_with("maps_low\\real80\\") {
        rel
    } else {
        return None;
    };
    let custom = format!("{}CustomTracks\\{}\\{}", prefix, name, in_custom);
    // Early 5S.3 packages assigned the same category to all five menu slots.
    // Fall back to the original tables for those cached builds.
    if rel_low.starts_with("tracks\\real80_weather_") {
        let dir = Path::new(&custom).parent()?;
        if dir.join("world_climate.txt").is_file() && !dir.join("world_climate_v2.txt").is_file() {
            return None;
        }
    }
    if Path::new(&custom).exists() {
        Some(custom)
    } else {
        None
    }
}

/// Update the height-aware ground query when a track's meta file is opened.
pub fn on_track_load(mapped: Option<&str>) {
    refresh(true);
    let bridges = mapped.and_then(|m| Path::new(m).parent())
        .is_some_and(|dir| dir.join("bamms_ground3d.txt").is_file());
    GROUND3D.store(bridges, Ordering::Relaxed);
}

pub fn ground3d() -> bool {
    GROUND3D.load(Ordering::Relaxed)
}

/// Reads `CustomTracks` once and builds the option list of the menu row (OFF and the names, as upper case text that lives as long as the game).
fn scan() {
    if SCANNED.swap(true, Ordering::SeqCst) {
        return;
    }
    let mut names: Vec<String> = Vec::new();
    if let Ok(rd) = std::fs::read_dir("CustomTracks") {
        for e in rd.flatten() {
            let p = e.path();
            if let Some(n) = p.file_name().and_then(|n| n.to_str()) {
                if p.is_dir() && is_plain(n) && p.join(format!("{}_meta.fso", DONOR)).exists() {
                    names.push(n.to_string());
                }
            }
        }
    }
    names.sort_by_key(|n| n.to_ascii_lowercase());
    names.truncate(MAX_TRACKS);
    let mut arr: [*const c_char; MAX_TRACKS + 1] = [ptr::null(); MAX_TRACKS + 1];
    arr[0] = OPT_OFF.as_ptr() as *const c_char;
    for (i, n) in names.iter().enumerate() {
        arr[i + 1] = CString::new(n.to_ascii_uppercase()).unwrap_or_default().into_raw() as *const c_char;
    }
    // SAFETY: written once (guarded by SCANNED) before any row that points to it exists.
    unsafe {
        OPTS = arr;
    }
    if let Ok(mut g) = NAMES.lock() {
        *g = names;
    }
}

/// The row value of the track that is set: 0 = OFF, n = the n-th folder.
fn current_index() -> i32 {
    let want = WANTED.lock().map(|w| w.clone()).unwrap_or_default();
    NAMES.lock().ok().and_then(|g| g.iter().position(|n| n.eq_ignore_ascii_case(&want))).map_or(0, |i| i as i32 + 1)
}

/// Adds the CUSTOM TRACK row to OPTIONS -> DISPLAY (only when there is at least one custom track).
pub unsafe fn add_row(menu: usize) {
    super::ensure_ini_loaded();
    scan();
    let n = NAMES.lock().map(|g| g.len()).unwrap_or(0);
    if n == 0 {
        return;
    }
    let idx = current_index();
    let item = super::add_spinner_row(menu, ROW_ID, LBL, HLP, ptr::addr_of!(OPTS) as *const *const c_char, n as i32 + 1, idx);
    ITEM.store(item, Ordering::Relaxed);
    ITEM_LAST.store(idx, Ordering::Relaxed);
    super::log_debug(&format!("[BSR Mod] Injected OPTIONS -> DISPLAY row CUSTOM TRACK: {} track(s), selected {}", n, idx));
}

/// Keeps the row and the setting in step: a value the player changed in the row is taken over (true: `bsr_mod.ini` has to be saved), a change made
/// by the editor (the ini) is written into the row. The row is only trusted while it still looks like the one this mod created.
pub unsafe fn sync_items() -> bool {
    let p = ITEM.load(Ordering::Relaxed);
    if p == 0 {
        return false;
    }
    let n = NAMES.lock().map(|g| g.len() as i32).unwrap_or(0);
    let opts = ptr::addr_of!(OPTS) as usize;
    let Some(v)=super::diag::spinner_value(p,opts,n+1) else {
        ITEM.store(0, Ordering::Relaxed);                         // the menu is gone
        return false;
    };
    if v != ITEM_LAST.load(Ordering::Relaxed) && (0..=n).contains(&v) {
        ITEM_LAST.store(v, Ordering::Relaxed);                    // the player changed the row
        let name = if v == 0 { String::new() } else { NAMES.lock().ok().and_then(|g| g.get(v as usize - 1).cloned()).unwrap_or_default() };
        set_wanted(&name);
        return true;
    }
    let cur = current_index();
    if v != cur {
        *((p + 0x28) as *mut i32) = cur;                          // the editor changed the ini
        ITEM_LAST.store(cur, Ordering::Relaxed);
    }
    false
}

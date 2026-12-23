//! Custom garage. No writes to the native class list or shared mesh.
pub(crate) mod ai;
pub(crate) mod drive;
pub(crate) mod observer;
mod sim;
use super::*;
use std::cell::Cell;
use std::sync::atomic::{AtomicUsize, Ordering::Relaxed};
// Expert experiments use the game's own input/engine model and the same
// editable settings as INSERT. Keep stock settings in a separate mutex.
static EXPERT: OnceLock<(&'static str, Mutex<ModConfig>)> = OnceLock::new();
fn preset(flag: &[u8]) -> Option<(&'static str, ModConfig)> {
    let (name, torque_mul, rpm_mul, gravity, front_grip, rear_grip, steer_mul, brake_mul) =
        match flag {
            b"A" => ("8B4A", 3.0, 1.20, 19., 2.30, 2.30, 0.60, 3.0),
            b"B" => ("8B4B", 2.4, 0.95, 16., 2.10, 2.25, 0.80, 2.2),
            b"C" => ("8B4C", 2.6, 1.12, 18., 2.25, 2.35, 0.80, 2.5),
            _ => return None,
        };
    Some((
        name,
        ModConfig {
            selected: 0,
            drive_mode: 3,
            torque_mul,
            rpm_mul,
            gravity,
            front_grip,
            rear_grip,
            steer_mul,
            brake_mul,
        },
    ))
}
pub fn expert() -> bool {
    EXPERT.get().is_some()
}
pub fn variant() -> &'static str {
    EXPERT.get().map_or("8B3a", |e| e.0)
}
pub(super) fn menu_config() -> Option<&'static Mutex<ModConfig>> {
    if PHYS.load(Relaxed) == 0 {
        return None;
    }
    let e = EXPERT.get()?;
    static TUNES: OnceLock<[Mutex<ModConfig>; 5]> = OnceLock::new();
    let i = current();
    if i == 0 {
        Some(&e.1)
    } else {
        Some(&TUNES.get_or_init(|| std::array::from_fn(|k| Mutex::new(tune(k + 1))))[i - 1])
    }
}
pub(super) unsafe fn player_config(phys: usize) -> Option<&'static Mutex<ModConfig>> {
    let config = menu_config()?;
    let driver = DRIVER.load(Relaxed);
    (driver >= 65536
        && phys != 0
        && phys == PHYS.load(Relaxed)
        && resolve_player_phys(driver) == phys)
        .then_some(config)
}
static PROFILE: OnceLock<[f64; 6]> = OnceLock::new();
static SEEN: AtomicUsize = AtomicUsize::new(0);
static NEXT: AtomicUsize = AtomicUsize::new(0);
static DRIVER: AtomicUsize = AtomicUsize::new(0);
static PHYS: AtomicUsize = AtomicUsize::new(0);
const NAMES: [&str; 6] = [
    "RC BANDIT",
    "BUMBLEBEE",
    "CHAPMAN",
    "TRITON",
    "VOLKEN TURBO",
    "BIG VOLT",
];
const CAPS: [f64; 6] = [45., 42., 41., 43., 41., 41.];
static SELECTED: AtomicUsize = AtomicUsize::new(0);
static MODEL: [AtomicUsize; 54] = [const { AtomicUsize::new(0) }; 54];
thread_local! {static SLOT:Cell<usize>=const{Cell::new(0)};}
pub(crate) fn model_id(name: &str) -> Option<usize> {
    NAMES.iter().position(|&n| n == name)
}
fn current() -> usize {
    SELECTED.load(Relaxed).saturating_sub(1)
}
fn tune(id: usize) -> ModConfig {
    let mut c = preset(b"B").unwrap().1;
    if id == 0 {
        return c;
    }
    let (torque, rpm, front, rear, steer, brake) = match id {
        1 => (2.60, 1.00, 1.23, 1.49, 0.93, 2.2),
        2 => (2.22, 0.88, 1.95, 1.99, 0.80, 2.1),
        3 => (0.87, 0.72, 1.27, 1.30, 0.70, 1.05),
        4 => (2.28, 1.18, 1.49, 1.46, 0.84, 2.2),
        _ => (3.05, 0.78, 1.60, 1.59, 0.89, 2.3),
    };
    c.torque_mul = torque;
    c.rpm_mul = rpm;
    c.front_grip = front;
    c.rear_grip = rear;
    c.steer_mul = steer;
    c.brake_mul = brake;
    if id == 3 {
        c.gravity = 12.5;
        c.drive_mode = 2;
    }
    if id == 4 {
        c.drive_mode = 4
    }
    c
}
fn stem(slot: usize) -> String {
    if slot == 0 {
        "8c_bandit".into()
    } else {
        format!("d8x{}{}", slot / 9, slot % 9)
    }
}
// Pause -> New Race rebuilds the same Race without another menu GO.
// Remember only its identity, never retain a driver, physics block or mesh here.
static QUICK_RACE: AtomicUsize = AtomicUsize::new(0);
pub fn forget_restart() {
    QUICK_RACE.store(0, Relaxed);
}
fn restarting(saved: usize, race: usize, mode: usize, next: usize, selected: usize) -> bool {
    mode == 1 && next == 0 && selected > 0 && saved != 0 && saved == race
}
pub fn grid_pending(race: usize) -> bool {
    let next = NEXT.load(Relaxed);
    let selected = SELECTED.load(Relaxed);
    expert()
        && selected != 0
        && (next == 2 || restarting(QUICK_RACE.load(Relaxed), race, 1, next, selected))
}
#[test]
fn pause_new_race_scope() {
    let r = 0x13aca318;
    for id in 1..=6 {
        assert!(restarting(r, r, 1, 0, id));
        assert!(!restarting(r, r + 16, 1, 0, id));
        assert!(!restarting(r, r, 0, 0, id));
        assert!(!restarting(r, r, 1, 2, id));
        assert!(!restarting(0, r, 1, 0, id));
    }
    assert!(!restarting(r, r, 1, 0, 0));
}
pub fn mixed_grid(custom: bool, teams: bool, class: bool, open: bool) -> bool {
    custom && !teams && (class || open)
}
fn guest_model(player: usize, n: usize) -> usize {
    (player + 1 + (n - 1) % (NAMES.len() - 1)) % NAMES.len()
}
#[test]
fn mixed_custom_rivals() {
    for class in [true, false] {
        assert!(mixed_grid(true, false, class, !class));
        assert!(!mixed_grid(false, false, class, !class));
        assert!(!mixed_grid(true, true, class, !class));
    }
    assert!(!mixed_grid(true, false, false, false));
    for player in 0..6 {
        for start in 1..=5 {
            let ids: std::collections::HashSet<_> =
                (start..start + 5).map(|n| guest_model(player, n)).collect();
            assert_eq!(ids.len(), 5);
            assert!(!ids.contains(&player));
        }
    }
}
pub unsafe fn rival(r: usize, p: usize, m: usize, guest: Option<usize>) -> u8 {
    let orig: RaceAddCarFn = std::mem::transmute(VA_RACE_ADD_CAR);
    if SELECTED.load(Relaxed) == 0 || !expert() {
        return orig(r, 0, p, m);
    }
    let slot = if let Some(n) = guest {
        // Keep native class selection. Rotate guest models only on compatible donors.
        guest_model(current(), n) * 9
    } else if let Some(t) = teams::paint_index(r, p) {
        current() * 9 + t + 1
    } else if !teams::active() {
        current() * 9 + 1 + (safe_read_u32(p + 0x28).unwrap_or(0) as usize % 8)
    } else {
        return orig(r, 0, p, m);
    };
    SLOT.with(|s| s.set(slot));
    BUILD.with(|s| s.set(1));
    let out = orig(r, 0, p, m);
    if BUILD.with(|s| s.replace(0)) == 2 {
        ai::bind(r, p, slot / 9);
    }
    out
}
#[test]
fn garage_profiles() {
    let mut keys = std::collections::HashSet::new();
    for (id, name) in NAMES.iter().enumerate() {
        assert_eq!(model_id(name), Some(id));
        assert_eq!(tune(id).drive_mode, [3, 3, 3, 2, 4, 3][id]);
        assert_eq!(road_limit(CAPS[id] / 3.6 * 45. / CAPS[id]), 0.);
        for t in 0..9 {
            assert!(keys.insert(stem(id * 9 + t)));
        }
    }
    assert_eq!(model_id("OTHER"), None);
    assert_eq!(tune(0).torque_mul, 2.4);
}

static DONOR: AtomicUsize = AtomicUsize::new(0);
static LOGGED: AtomicUsize = AtomicUsize::new(0);
thread_local! {static BUILD:Cell<u8>=const{Cell::new(0)};}
pub fn enabled() -> bool {
    PROFILE.get().is_some()
}
pub fn arm(mode: usize, pick: Option<usize>) {
    forget_restart();
    ai::reset();
    let pick = pick.filter(|&i| i < NAMES.len() && enabled());
    let bandit = pick.is_some();
    SELECTED.store(pick.map_or(0, |i| i + 1), Relaxed);
    if bandit {
        log_debug(&format!(
            "[8D1] GO {} cap={}",
            NAMES[current()],
            CAPS[current()]
        ));
    }
    observer::bind(0);
    SPEED.with(|s| *s.borrow_mut() = Speed::default());
    NEXT.store(if bandit && enabled() { mode + 1 } else { 0 }, Relaxed);
    DRIVER.store(0, Relaxed);
    PHYS.store(0, Relaxed);
    LOGGED.store(0, Relaxed);
    if bandit {
        log_debug(&format!("[7C] GO mode={mode}"));
    }
}
unsafe extern "fastcall" fn practice(r: usize, _: usize, p: usize, m: usize) -> u8 {
    add(r, p, m, 0)
}
pub unsafe fn add(r: usize, p: usize, m: usize, mode: usize) -> u8 {
    let orig: RaceAddCarFn = std::mem::transmute(VA_RACE_ADD_CAR);
    let next = NEXT.swap(0, Relaxed);
    let retry = restarting(
        QUICK_RACE.swap(0, Relaxed),
        r,
        mode,
        next,
        SELECTED.load(Relaxed),
    );
    let active = next == mode + 1 || retry;
    if retry {
        LOGGED.store(0, Relaxed);
        log_debug(&format!(
            "[8D2b] New Race race={r:x} car={}",
            NAMES[current()]
        ));
    }
    DRIVER.store(0, Relaxed);
    PHYS.store(0, Relaxed);
    if !active {
        return orig(r, 0, p, m);
    }
    let paint = if mode == 1 && expert() {
        teams::paint_index(r, p).map_or(0, |t| t + 1)
    } else {
        0
    };
    SLOT.with(|s| s.set(current() * 9 + paint));
    BUILD.with(|f| f.set(1));
    SPEED.with(|s| *s.borrow_mut() = Speed::default());
    let result = orig(r, 0, p, m);
    let bound = BUILD.with(|f| f.replace(0)) == 2;
    if bound && MODEL[SLOT.with(Cell::get)].load(Relaxed) != 0 {
        if mode == 1 && result != 0 {
            QUICK_RACE.store(r, Relaxed);
        }
        let phys = resolve_player_phys(p);
        if phys >= 65536 {
            DRIVER.store(p, Relaxed);
            PHYS.store(phys, Relaxed);
            if mode == 0 && result != 0 {
                observer::bind(phys);
            }
        }
    }
    log_debug(&format!(
        "[7C] add player={p:x} phys={:x} mode={mode} result={result}",
        PHYS.load(Relaxed)
    ));
    result
}
// 4258A0 recenters the four render meshes and returns their centers
// in the scratch class. The stock constructor otherwise copies Expert centers.
static HUBS: [Mutex<Option<[[f32; 3]; 4]>>; 54] = [const { Mutex::new(None) }; 54];
unsafe extern "fastcall" fn copy_hub<const I: usize>(dst: usize, _: usize, src: usize) -> usize {
    let copy: unsafe extern "fastcall" fn(usize, usize, usize) -> usize =
        std::mem::transmute(0x45b090usize);
    if BUILD.with(Cell::get) == 2 {
        let slot = SLOT.with(Cell::get);
        if matches!(slot / 9, 1 | 3 | 5) {
            if let Some(h) = *HUBS[slot].lock().unwrap_or_else(|e| e.into_inner()) {
                return copy(dst, 0, h[I].as_ptr() as usize);
            }
        }
    }
    copy(dst, 0, src)
}
fn valid_hubs(h: &[[f32; 3]; 4]) -> bool {
    h.iter().all(|[x, y, z]| {
        (0.10..0.30).contains(&x.abs()) && (-0.1..0.65).contains(y) && (0.04..0.14).contains(z)
    }) && (h[0][1] - h[2][1] - 0.508).abs() < 0.01
}
#[test]
fn render_hubs() {
    let mut h = [
        [-0.195, 0.508, 0.105],
        [0.195, 0.508, 0.105],
        [-0.195, 0., 0.105],
        [0.195, 0., 0.105],
    ];
    assert!(valid_hubs(&h));
    h[2][2] = f32::NAN;
    assert!(!valid_hubs(&h));
}
unsafe extern "fastcall" fn visual(app: usize, _: usize, class: usize) -> usize {
    let load: unsafe extern "fastcall" fn(usize, usize, usize) -> usize =
        std::mem::transmute(0x4258a0usize);
    let base = load(app, 0, class);
    if BUILD.with(|f| f.get()) != 1 || base == 0 {
        return base;
    }
    let Some(name) = safe_read_u32(class + 8) else {
        return base;
    };
    if name < 65536
        || IsBadReadPtr(name as *const c_void, 11) != 0
        || !std::slice::from_raw_parts(name as *const u8, 11).eq_ignore_ascii_case(if expert() {
            b"expert_std\0"
        } else {
            b"junior_std\0"
        })
    {
        log_debug("[7C] unexpected base class");
        return base;
    }
    let slot = SLOT.with(Cell::get);
    let donor = DONOR.load(Relaxed);
    if donor != 0 && donor != base {
        return base;
    }
    let mut asset = MODEL[slot].load(Relaxed);
    if asset == 0 {
        // 4258a0 reads name at +8, builds the template and its pivot/collision cache at +630..+96c.
        // Retain original class data for all stock physics and collision lookups.
        let mut scratch = [0usize; 1024];
        static IDS: OnceLock<[std::ffi::CString; 54]> = OnceLock::new();
        let ids =
            IDS.get_or_init(|| std::array::from_fn(|i| std::ffi::CString::new(stem(i)).unwrap()));
        scratch[2] = ids[slot].as_ptr() as usize;
        BUILD.with(|f| f.set(3));
        asset = load(app, 0, scratch.as_mut_ptr() as usize);
        BUILD.with(|f| f.set(1));
        if asset == 0 || asset == base {
            return base;
        }
        let h = std::array::from_fn(|j| {
            std::array::from_fn(|k| f32::from_bits(scratch[0x634 / 4 + j * 3 + k] as u32))
        });
        *HUBS[slot].lock().unwrap_or_else(|e| e.into_inner()) = valid_hubs(&h).then_some(h);
        log_debug(&format!(
            "[8D1b] slot={slot} hubs={h:?} valid={}",
            valid_hubs(&h)
        ));
        DONOR.store(base, Relaxed);
        MODEL[slot].store(asset, Relaxed);
    }
    if DONOR.load(Relaxed) != base {
        return base;
    }
    BUILD.with(|f| f.set(2));
    SEEN.store(1, Relaxed);
    log_debug(&format!(
        "[8D1] slot={slot} model={asset:x} native={base:x}"
    ));
    asset
}
// The D3D renderer unconditionally dereferences texture+0x44 before checking
// for null. Compact all three parallel arrays before the final native flush.
// Retain the first copy of a live texture and release each cache name once.
fn compact(
    entries: &mut [(usize, usize, usize)],
    valid: impl Fn(usize) -> bool,
) -> (usize, Vec<usize>) {
    let mut objects = std::collections::HashSet::new();
    let mut names = std::collections::HashSet::new();
    let mut removed = Vec::new();
    let mut n = 0;
    for i in 0..entries.len() {
        let (obj, name, group) = entries[i];
        if obj != 0 && objects.insert(obj) && valid(obj) {
            entries[n] = (obj, name, group);
            names.insert(name);
            n += 1;
        } else {
            removed.push(name);
        }
    }
    removed.retain(|&name| name != 0 && names.insert(name));
    entries[n..].fill((0, 0, 0));
    (n, removed)
}
#[test]
fn texture_retirement() {
    let mut a = [
        (1, 11, 7),
        (2, 12, 8),
        (3, 13, 9),
        (3, 13, 9),
        (0, 12, 8),
        (4, 14, 10),
    ];
    assert_eq!(compact(&mut a, |x| x != 2), (3, vec![12]));
    assert_eq!(
        a,
        [
            (1, 11, 7),
            (3, 13, 9),
            (4, 14, 10),
            (0, 0, 0),
            (0, 0, 0),
            (0, 0, 0)
        ]
    );
    assert_eq!(compact(&mut a[..3], |_| true), (3, vec![]));
}
unsafe extern "fastcall" fn audit_cleanup(manager: usize, _: usize, tag: usize) {
    let original: unsafe extern "fastcall" fn(usize, usize, usize) =
        std::mem::transmute(0x45dfc0usize);
    if SEEN.load(Relaxed) != 0
        && tag == usize::MAX
        && manager % 4 == 0
        && (65536..0x7fff0000).contains(&manager)
    {
        let renderer = safe_read_u32(manager + 0x1014).unwrap_or(0) as usize;
        let count = safe_read_u32(manager + 0x1018).unwrap_or(0) as usize;
        if renderer % 4 == 0
            && safe_read_u32(renderer) == Some(0x4cefa0)
            && count <= 2048
            && IsBadReadPtr(manager as *const c_void, 0x701c) == 0
        {
            let at = |i: usize, k: usize| (manager + 0x101c + i * 4 + k * 0x2000) as *mut usize;
            let mut list: Vec<_> = (0..count)
                .map(|i| (*at(i, 0), *at(i, 1), *at(i, 2)))
                .collect();
            let (n, orphan) = compact(&mut list, |obj| {
                if obj % 4 != 0 || obj < 65536 || IsBadReadPtr(obj as *const c_void, 0x5c) != 0 {
                    return false;
                }
                let vt = *(obj as *const usize);
                // Only reject broken dispatch. Leave other callable tables intact.
                vt % 4 == 0
                    && vt
                        .checked_add(4)
                        .and_then(|a| safe_read_u32(a))
                        .is_some_and(|d| (0x401000..0x4ccfdc).contains(&d))
            });
            if n < count {
                for (i, (o, name, group)) in list.into_iter().enumerate() {
                    *at(i, 0) = o;
                    *at(i, 1) = name;
                    *at(i, 2) = group;
                }
                *((manager + 0x1018) as *mut usize) = n;
                let free_name: unsafe extern "C" fn(usize) = std::mem::transmute(0x45cf40usize);
                for name in orphan {
                    free_name(name);
                }
            }
            log_debug(&format!(
                "[8B3a] cleanup count={count} retained={n} skipped={}",
                count - n
            ));
        } else {
            log_debug("[8B3a] cleanup unknown layout, native only");
        }
    }
    original(manager, 0, tag);
    if SEEN.load(Relaxed) != 0 {
        log_debug("[8B3a] cleanup returned");
    }
}
unsafe extern "C" fn release(asset: usize) {
    let drop_model: unsafe extern "C" fn(usize) = std::mem::transmute(0x461630usize);
    if DONOR.compare_exchange(asset, 0, Relaxed, Relaxed).is_ok() {
        ai::reset();
        observer::bind(0);
        PHYS.store(0, Relaxed);
        DRIVER.store(0, Relaxed);
        let mut freed = Vec::new();
        for entry in &MODEL {
            let model = entry.swap(0, Relaxed);
            if model != 0 && !freed.contains(&model) {
                freed.push(model);
                drop_model(model);
            }
        }
    }
    drop_model(asset);
}
fn profile(raw: &[u8]) -> Option<[f64; 6]> {
    if raw.len() != 48 {
        return None;
    }
    let v: [f64; 6] =
        std::array::from_fn(|i| f64::from_le_bytes(raw[i * 8..i * 8 + 8].try_into().unwrap()));
    v.iter()
        .zip([14.302976075, 11., 0.5, 1.5, 1.45, 0.5])
        .all(|(a, b)| (a - b).abs() < 0.00001)
        .then_some(v)
}
// Only the extra template (3) and its player's clone (2) keep embedded FSO materials.
// The stock donor is loaded with state 1 and must still release its team materials.
unsafe extern "fastcall" fn clear_material(node: usize, _: usize, material: usize) {
    if BUILD.with(|s| s.get()) == 3 && material == 0 {
        return;
    }
    set_material(node, material)
}
unsafe fn set_material(node: usize, material: usize) {
    let original: unsafe extern "fastcall" fn(usize, usize, usize) =
        std::mem::transmute(0x460650usize);
    original(node, 0, material)
}
// Player clone retains its FSO body instead of a private team skin.
// Pair the precise node and material with its one teardown, even across GO.
static EMBEDDED: Mutex<Vec<(usize, usize)>> = Mutex::new(Vec::new());
fn consume_body(slot: &mut Vec<(usize, usize)>, node: usize, material: usize) -> bool {
    let Some(i) = slot.iter().position(|p| p.0 == node) else {
        return false;
    };
    slot.swap_remove(i).1 == material
}
// 4035B8: EDX still holds the body node. Return the native texture in
// EAX or zero to take the existing no-private-skin branch at 4035BF.
unsafe extern "fastcall" fn private_skin(_: usize, node: usize) -> usize {
    let material = *((node + 0x24) as *const usize);
    let embedded = consume_body(
        &mut EMBEDDED.lock().unwrap_or_else(|e| e.into_inner()),
        node,
        material,
    );
    if embedded {
        log_debug(&format!(
            "[8B4C] shared body retained node={node:x} material={material:x}"
        ));
        return 0;
    }
    let table = *((material + 0x0c) as *const usize);
    let layer = *(table as *const usize);
    *((layer + 0x58) as *const usize)
}
#[test]
fn skin_ownership() {
    let mut slot;
    for node in [100, 200, 100] {
        slot = vec![(node, 300), (999, 300)];
        assert!(!consume_body(&mut slot, 400, 300));
        assert!(consume_body(&mut slot, node, 300));
        assert!(!consume_body(&mut slot, node, 300));
    }
    slot = vec![(100, 300)];
    assert!(!consume_body(&mut slot, 100, 500));
    assert!(slot.is_empty());
}
unsafe extern "fastcall" fn team_body(node: usize, _: usize, material: usize) {
    if BUILD.with(|s| s.get()) == 2 && safe_read_u32(node + 0x24).unwrap_or(0) >= 65536 {
        let mut slots = EMBEDDED.lock().unwrap_or_else(|e| e.into_inner());
        slots.retain(|p| p.0 != node);
        slots.push((node, *((node + 0x24) as *const usize)));
        log_debug("[7Ca] retained custom body material");
        return;
    }
    set_material(node, material)
}
unsafe extern "fastcall" fn team_wheels(app: usize, _: usize, root: usize, material: usize) {
    if BUILD.with(|s| s.get()) == 2 {
        log_debug("[7Ca] retained custom wheel materials");
        return;
    }
    let original: unsafe extern "fastcall" fn(usize, usize, usize, usize) =
        std::mem::transmute(0x447500usize);
    original(app, 0, root, material)
}
// Car initialization: only a custom clone is in BUILD=2. The donor
// template, other cars, tire slip and spray retain the stock calls.
fn electric() -> bool {
    BUILD.with(|b| b.get() == 2) && SLOT.with(Cell::get) / 9 != 3
}
unsafe extern "fastcall" fn motor(manager: usize, _: usize, name: usize, load: usize) -> usize {
    let get: unsafe extern "fastcall" fn(usize, usize, usize, usize) -> usize =
        std::mem::transmute(0x465350usize);
    if electric() {
        // Native sound manager resolves a WAV when the FSW is absent.
        let sample = get(manager, 0, b"B8moto.wav\0".as_ptr() as usize, load);
        if sample != 0 {
            log_debug("[8D1] Custom motor B8moto.wav loaded");
            return sample;
        }
        log_debug("[8C] motor unavailable, stock fallback");
    }
    get(manager, 0, name, load)
}
// 402970: cdecl with two pointers, a 12-byte vector by value,
// effect parameters, output slot and flags. Caller pops 32 bytes.
unsafe extern "C" fn exhaust(
    kind: usize,
    parent: usize,
    x: usize,
    y: usize,
    z: usize,
    params: usize,
    out: *mut usize,
    flags: usize,
) -> usize {
    if electric() {
        // Same empty emitter slot as the native disabled branch at 40297A.
        out.write(0);
        log_debug("[8D1] Custom engine smoke disabled");
        return 0;
    }
    let create: unsafe extern "C" fn(
        usize,
        usize,
        usize,
        usize,
        usize,
        usize,
        *mut usize,
        usize,
    ) -> usize = std::mem::transmute(0x401bb0usize);
    create(kind, parent, x, y, z, params, out, flags)
}
#[test]
fn electric_scope() {
    for phase in [0, 1, 3, 2, 0] {
        BUILD.with(|b| b.set(phase));
        assert_eq!(electric(), phase == 2);
        if phase == 2 {
            let mut slot = 123;
            unsafe {
                exhaust(0, 0, 0, 0, 0, 0, &mut slot, 0);
            }
            assert_eq!(slot, 0);
        }
    }
}
pub unsafe fn install() {
    let Ok(flag) = std::fs::read("Jobs/7c.enabled") else {
        return;
    };
    if flag != b"1" && preset(&flag).is_none()
        || std::fs::read("e4.lab").ok().as_deref() != Some(b"5S4E4")
    {
        return;
    }
    let Some(params) = std::fs::read("Garage7B/drive7c.bin")
        .ok()
        .and_then(|b| profile(&b))
    else {
        return;
    };
    if !std::path::Path::new("Data/Cars/car_8c_bandit.fso").is_file() {
        return;
    }
    let sites = [
        (0x402ac2, 0x465350, motor as *const () as usize),
        (0x402970, 0x401bb0, exhaust as *const () as usize),
        (0x425d1e, 0x460650, clear_material as *const () as usize),
        (0x425d34, 0x460650, clear_material as *const () as usize),
        (0x425d4a, 0x460650, clear_material as *const () as usize),
        (0x425d60, 0x460650, clear_material as *const () as usize),
        (0x425d76, 0x460650, clear_material as *const () as usize),
        (0x402393, 0x460650, team_body as *const () as usize),
        (0x4023aa, 0x447500, team_wheels as *const () as usize),
        (0x43a666, VA_RACE_ADD_CAR, practice as *const () as usize),
        (0x402234, 0x45b090, copy_hub::<0> as *const () as usize),
        (0x402246, 0x45b090, copy_hub::<1> as *const () as usize),
        (0x402258, 0x45b090, copy_hub::<2> as *const () as usize),
        (0x40226a, 0x45b090, copy_hub::<3> as *const () as usize),
        (0x402216, 0x4258a0, visual as *const () as usize),
        (0x4948db, 0x45dfc0, audit_cleanup as *const () as usize),
        (0x4359bd, 0x461630, release as *const () as usize),
    ];
    if !sites.iter().all(|&(at, old, _)| site_calls(at, old)) {
        return;
    }
    const SKIN: usize = 0x4035b8;
    let check: &[u8] = &[
        0x8b, 0x56, 0x18, 0x5f, 0x8b, 0x42, 0x24, 0x8b, 0x40, 0x0c, 0x8b, 0x08, 0x8b, 0x41, 0x58,
        0x3b, 0xc3, 0x74, 0x12,
    ];
    if std::slice::from_raw_parts((SKIN - 10) as *const u8, check.len()) != check {
        return;
    }
    let hook = private_skin as *const () as usize;
    patch_rel32(SKIN, 0xe8, hook);
    if !site_calls(SKIN, hook) {
        return;
    }
    for (at, _, new) in sites {
        patch_rel32(at, 0xe8, new);
        if !site_calls(at, new) {
            return;
        }
    }
    if let Some((name, c)) = preset(&flag) {
        let _ = EXPERT.set((name, Mutex::new(c)));
        log_debug(&format!("[{name}] Expert STD selected"));
    }
    let _ = PROFILE.set(params);
    log_debug("[7C] installed");
}
#[derive(Default)]
struct Speed {
    last: Option<(f32, f32, f32)>,
    v: f64,
    reported: Option<f32>,
    rows: u32,
    motion: drive::Motion,
    delivery: Delivery,
    gain: Option<(f32, f64)>,
    wheel: Option<(f32, f64)>,
}
// Limit the native Junior chassis, independently of the shadow reference.
#[derive(Default)]
struct Delivery {
    last: Option<f32>,
    torque: f64,
}
impl Delivery {
    fn limit(&mut self, t: f32, turn: f64, requested: f64) -> f64 {
        self.at_speed(t, turn, requested, 0.)
    }
    fn at_speed(&mut self, t: f32, turn: f64, requested: f64, v: f64) -> f64 {
        let dt = t - self.last.unwrap_or(t);
        if self.last.is_none() || !(0.0..0.25).contains(&dt) {
            self.torque = 0.35;
        }
        self.last = Some(t);
        let lock = turn.abs().min(1.);
        let corner = lock * ((v - 5.) / 4.).clamp(0., 1.);
        let cap = (1.05 - 0.50 * lock * lock).min(1.05 - 0.78 * corner * corner) + reserve(v, turn);
        self.torque = requested.min(cap).min(self.torque + 4. * dt.max(0.) as f64);
        self.torque
    }
}
// Extra power only on fast straights. Keep the low-speed launch unchanged.
fn reserve(v: f64, turn: f64) -> f64 {
    0.26 * ((v - 8.) / 2.).clamp(0., 1.) * (1. - turn.abs() / 0.38).clamp(0., 1.)
}
fn steering(v: f64) -> f64 {
    // Keep low-speed lock, reduce lateral demand smoothly at speed.
    0.42 / (1. + 0.0105 * (v - 2.).max(0.).powi(2)).min(2.18)
}
impl Speed {
    fn wheel_command(&mut self, t: f32, u: f64) -> f64 {
        let u = if u.is_finite() { u.clamp(-1., 1.) } else { 0. };
        // More authority on partial lock, smooth abrupt reversals.
        let goal = u * (1. + 0.26 * (1. - u.abs()));
        let val = match self.wheel {
            Some((last, prev)) if (0.0..0.25).contains(&(t - last)) => {
                let tau = if goal * prev < 0. || goal.abs() < prev.abs() {
                    0.026
                } else {
                    0.046
                };
                prev + (goal - prev) * (-(-f64::from(t - last) / tau).exp_m1())
            }
            _ => goal,
        };
        self.wheel = Some((t, val));
        val
    }
    fn smooth_gain(&mut self, t: f32, v: f64) -> f64 {
        let target = steering(v);
        let value = match self.gain {
            Some((last, prev)) if (0.0..0.25).contains(&(t - last)) => {
                target + (prev - target) * (-f64::from(t - last) / 0.055).exp()
            }
            _ => target,
        };
        self.gain = Some((t, value));
        value
    }
    fn sample(&mut self, t: f32, x: f32, y: f32) -> f64 {
        if let Some((old, a, b)) = self.last {
            let dt = t - old;
            if (0.0..0.04).contains(&dt) {
                return self.v;
            }
            let v = (x - a).hypot(y - b) / dt;
            self.v = if (0.04..0.25).contains(&dt) && (0.0..45.).contains(&v) {
                0.55 * self.v + 0.45 * v as f64
            } else {
                self.motion = drive::Motion::default();
                self.delivery = Delivery::default();
                self.gain = None;
                self.wheel = None;
                0.
            };
        }
        self.last = Some((t, x, y));
        self.v
    }
}
thread_local! {static SPEED:std::cell::RefCell<Speed>=Default::default();}
// Fade propulsion, never overwrite velocity or engage the brakes.
fn road_limit(v: f64) -> f64 {
    let x = ((45. - 3.6 * v) / 3.).clamp(0., 1.);
    x * x * (3. - 2. * x)
}
fn taper(v: f64, limit: f64) -> f64 {
    ((limit - v) / (limit * 0.14)).clamp(0., 1.)
}
pub unsafe fn apply(
    phys: usize,
    data: *mut f64,
    fg: f64,
    rg: f64,
    base_brake: f64,
) -> Option<drive::Command> {
    if phys == 0 || PHYS.load(Relaxed) != phys {
        return None;
    }
    let p = DRIVER.load(Relaxed);
    if p < 65536 || resolve_player_phys(p) != phys {
        return None;
    }
    let Some(&[limit, _, _, _, _, front]) = PROFILE.get() else {
        return None;
    };
    let race = safe_read_u32(0x4e9804).unwrap_or(0) as usize;
    let time = safe_read_u32(race + 0x6fc)
        .filter(|a| *a >= 65536)
        .and_then(|a| safe_read_f32(a as usize + 4))
        .filter(|v| v.is_finite());
    if expert() {
        // No Junior substitutions for pedals, gear, steering, torque, brakes or grip.
        // Fade positive drive above 42 km/h without forcing the vehicle velocity.
        if let (Some(t), Some((x, y, _))) = (time, diagrec::car_pos(p)) {
            SPEED.with(|s|{
                let mut state=s.borrow_mut();
                let speed=state.sample(t,x,y);
                let scale=road_limit(speed*45./CAPS[current()]);
                for i in [IDX_ENG_TC_MX,IDX_ENG_TC_RT]{*data.add(i)*=scale;}
                if state.reported.is_none_or(|old| t<old || t-old>=1.){
                    state.reported=Some(t);
                    log_debug(&format!("[{}] native Expert t={t:.2} speed={:.2} kmh scale={scale:.3} torque={:.3} rpm={:.1} gravity={:.1} grip={fg:.2}/{rg:.2} steer={:.3} brake={:.3}",variant(),speed*3.6,*data.add(IDX_ENG_TC_MX),*data.add(IDX_ENG_RP_MX),*data.add(IDX_CGRAV_Z),*data.add(IDX_STEER_RAT),*data.add(IDX_BRAKE_MAX)));
                }
            });
        }
        return None;
    }
    let mut drive = None;
    let mut torque = (*data.add(IDX_ENG_TC_MX)).min(1.05);
    let mut steer = steering(0.);
    if let (Some(t), Some((x, y, _))) = (time, diagrec::car_pos(p)) {
        SPEED.with(|s|{
            let mut state=s.borrow_mut();
            let v=state.sample(t,x,y);
            let controls=data.add(0x51c8/8);
            let read=|i:usize|ptr::read_unaligned(controls.add(i));
            let (u0,u1,u2,gear)=(read(0),read(1),read(2),read(4));
            drive=state.motion.step(t,v,[u1,u2,gear]);
            let wheel=state.wheel_command(t,u0);
            steer=state.smooth_gain(t,v);
            if let Some(cmd)=drive.as_mut() {
                cmd.wheel=Some(wheel);
                let extra=if cmd.gear>0. && cmd.brake<=0.01 {reserve(v,wheel)*cmd.gas}else{0.};
                let request=(cmd.torque.min(1.05)+extra)*road_limit(v);
                torque=state.delivery.at_speed(t,wheel,request,v);
                cmd.torque=torque;
                *data.add(IDX_BRAKE_MAX)=base_brake;
            }else{ torque=state.delivery.limit(t,u0,torque*taper(v,limit)*road_limit(v)); }
            if state.rows<3600 && state.reported.map_or(true,|old|t<old||t-old>=0.05){
                state.reported=Some(t);state.rows+=1;
                let (g,b,d,a)=drive.map_or((u1,u2,gear,0.),|c|(c.gas,c.brake,c.gear,c.target));
                log_debug(&format!("[7D2] t={t:.3} xy={x:.3},{y:.3} ms={v:.3} raw={u0:.3},{u1:.3},{u2:.3},{gear:.1} out={g:.3},{b:.3},{d:.1} target_a={a:.3} torque={torque:.4} ratio={steer:.5} wheel={wheel:.4} grip={fg:.3},{rg:.3} active={}",drive.is_some()));
            }
        });
    }
    // BODY.Gravity is explicitly obsolete in RC Bandit parameters.txt.
    let gravity = *data.add(IDX_CGRAV_Z);

    for (idx, v) in [
        (IDX_ENG_PW_FR, front),
        (IDX_ENG_PW_RR, 1. - front),
        (IDX_STEER_RAT, steer),
        // Keep donor friction with the surface and weather multipliers from lib.rs.
        (IDX_ENG_TC_MX, torque),
        (IDX_ENG_TC_RT, torque),
    ] {
        *data.add(idx) = v;
    }
    if LOGGED.swap(1, Relaxed) == 0 {
        log_debug(&format!("[8B3a] physics {phys:x} AWD front={front} g={gravity} steer={steer} donor friction clock={}",time.is_some()));
    }
    drive
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn expert_variants() {
        let (_, a) = preset(b"A").unwrap();
        let (_, b) = preset(b"B").unwrap();
        assert_eq!((a.drive_mode, b.drive_mode), (3, 3));
        assert_eq!(
            (a.gravity, a.torque_mul, a.front_grip, a.steer_mul),
            (19., 3., 2.3, 0.6)
        );
        assert!(
            b.steer_mul > a.steer_mul && b.torque_mul < a.torque_mul && b.rear_grip > b.front_grip
        );
        let (key, c) = preset(b"C").unwrap();
        assert_eq!(
            (
                key,
                c.drive_mode,
                c.torque_mul,
                c.rpm_mul,
                c.gravity,
                c.front_grip,
                c.rear_grip,
                c.steer_mul,
                c.brake_mul
            ),
            ("8B4C", 3, 2.6, 1.12, 18., 2.25, 2.35, b.steer_mul, 2.5)
        );
        assert!(preset(b"1").is_none() && preset(b"").is_none());
    }
    #[test]
    fn wheel_response() {
        let mut s = Speed::default();
        s.wheel_command(0., 0.);
        let x = s.wheel_command(0.01, 1.);
        assert!(x > 0. && x < 0.25);
        assert_eq!(s.wheel_command(0.01, -1.), x);
        assert!(s.wheel_command(0.2, 0.5) > 0.54);
        assert!(s.wheel_command(0.3, -1.) < -0.9);
        assert_eq!(s.wheel_command(0., 0.), 0.);
    }
    #[test]
    fn fast_corner() {
        let mut d = Delivery::default();
        for i in 0..100 {
            d.at_speed(i as f32 / 100., 0., 1.31, 11.);
        }
        assert!((d.torque - 1.31).abs() < 1e-6);
        assert!(d.at_speed(1., 1., 1.31, 11.) < 0.28);
        assert!(d.at_speed(1.01, 0., 1.31, 11.) < 0.32);
        assert_eq!(reserve(7., 0.), 0.);
        assert_eq!(reserve(10., 0.4), 0.);
        assert!(steering(9.) > 0.27);
    }
    #[test]
    fn road_speed() {
        assert_eq!(road_limit(40. / 3.6), 1.);
        assert!((road_limit(43.5 / 3.6) - 0.5).abs() < 1e-10);
        assert_eq!(road_limit(12.5), 0.);
        assert_eq!(road_limit(14.), 0.);
    }
    #[test]
    fn chassis_limits() {
        for fps in [60, 200, 300, 1000] {
            let mut d = Delivery::default();
            for i in 0..=fps {
                let t = i as f32 / fps as f32;
                let val = d.limit(t, 0., 2.8);
                assert!((val - (0.35 + 4. * t as f64).min(1.05)).abs() < 1e-5);
                assert_eq!(d.limit(t, 0., 2.8), val);
            }
            assert!((d.limit(1., -1., 2.8) - 0.55).abs() < 1e-6);
            assert_eq!(d.limit(0., 0., 2.8), 0.35);
            assert_eq!(d.limit(0.1, 1., 0.), 0.);
        }
        assert!(steering(8.) < steering(4.) && steering(4.) < steering(0.));
        assert!(steering(20.) >= 0.14);
    }
    #[test]
    fn corrected_mesh() {
        if let Some(dir) = std::env::var_os("BSR_GARAGE_FIXTURE") {
            let path = std::path::Path::new(&dir).join("Garage7B/bandit8c.mesh");
            let raw = std::fs::read(path).unwrap();
            assert_eq!(&raw[..4], b"BSG1");
            assert_eq!(u32::from_le_bytes(raw[8..12].try_into().unwrap()), 3 * 5680);
            assert_eq!(raw.len(), 12 + 32 * 3 * 5680 + 256 * 256 * 4);
        }
    }
    #[test]
    fn gain_time() {
        for n in [10, 30, 100] {
            let mut s = Speed::default();
            let start = s.smooth_gain(0., 0.);
            for i in 1..=n {
                let t = 0.1 * i as f32 / n as f32;
                let g = s.smooth_gain(t, 8.);
                assert_eq!(g, s.smooth_gain(t, 8.));
            }
            assert!(
                (s.smooth_gain(0.1, 8.)
                    - steering(8.)
                    - (start - steering(8.)) * (-0.1f64 / 0.055).exp())
                .abs()
                    < 1e-6
            );
            assert_eq!(s.smooth_gain(0., 0.), start);
        }
    }
    #[test]
    fn calibration() {
        let mut s = Speed::default();
        for i in 0..100 {
            s.sample(i as f32 * 0.05, i as f32 * 0.7, 0.);
        }
        assert!((s.v - 14.).abs() < 0.01);
        assert_eq!(s.sample(0., 0., 0.), 0.);
        assert_eq!(taper(10., 14.3), 1.);
        assert_eq!(taper(15., 14.3), 0.);
        assert!(profile(&[0; 48]).is_none());
        if let Some(root) = std::env::var_os("BSR_GARAGE_FIXTURE") {
            assert!(profile(
                &std::fs::read(std::path::Path::new(&root).join("Garage7B/drive7c.bin")).unwrap()
            )
            .is_some())
        }
    }
}

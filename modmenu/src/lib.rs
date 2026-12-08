//! BSR Mod Suite Runtime v1.0 (32-bit Rust proxy for bamms.dll)
//!
//! Classic trainer-style Numpad navigation (never interferes with Arrow steering!):
//!   Insert       - Open / Close Mod Menu HUD
//!   Numpad 8 / 2 - Move Up / Down
//!   Numpad 4 / 6 - Decrease / Increase selected value
//!   Numpad 5     - Activate preset / reset selected item
//!
//! Supports separate Front & Rear tire grip + Steering boost for real RWD drifting!

use std::collections::{HashMap, HashSet};
use std::ffi::{c_char, c_int, c_void, CStr, CString};
use std::fs::OpenOptions;
use std::io::Write;
use std::ptr;
use std::sync::atomic::{AtomicBool, AtomicI32, AtomicUsize, Ordering};
use std::sync::{Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant};

mod classes;
mod hudlist;
mod sectors;
mod teams;

// --- Minimal Win32 FFI ---
type HModule = *mut c_void;
type HInstance = *mut c_void;
type HWnd = *mut c_void;
type HDc = *mut c_void;
type HBrush = *mut c_void;
type HFont = *mut c_void;
type HGdiObj = *mut c_void;
type FarProc = *const c_void;
type LResult = isize;
type WParam = usize;
type LParam = isize;

#[repr(C)]
#[derive(Clone, Copy)]
struct Rect {
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
}

#[repr(C)]
struct PaintStruct {
    hdc: HDc,
    f_erase: i32,
    rc_paint: Rect,
    f_restore: i32,
    f_inc_update: i32,
    rgb_reserved: [u8; 32],
}

#[repr(C)]
struct Point {
    x: i32,
    y: i32,
}

#[repr(C)]
struct Msg {
    hwnd: HWnd,
    message: u32,
    w_param: WParam,
    l_param: LParam,
    time: u32,
    pt: Point,
}

type WndProc = unsafe extern "system" fn(HWnd, u32, WParam, LParam) -> LResult;
type TopLevelExceptionFilter = unsafe extern "system" fn(*const ExceptionPointers) -> i32;

#[repr(C)]
struct ExceptionRecord {
    exception_code: u32,
    exception_flags: u32,
    exception_record: *mut ExceptionRecord,
    exception_address: *mut c_void,
    number_parameters: u32,
    exception_information: [usize; 15],
}

#[repr(C)]
struct ExceptionPointers {
    exception_record: *const ExceptionRecord,
    context_record: *const u8,
}

#[repr(C)]
struct WndClassA {
    style: u32,
    lpfn_wnd_proc: WndProc,
    cb_cls_extra: c_int,
    cb_wnd_extra: c_int,
    h_instance: HInstance,
    h_icon: *mut c_void,
    h_cursor: *mut c_void,
    hbr_background: HBrush,
    lpsz_menu_name: *const c_char,
    lpsz_class_name: *const c_char,
}

#[link(name = "kernel32")]
extern "system" {
    fn LoadLibraryA(lp_lib_file_name: *const c_char) -> HModule;
    fn GetProcAddress(h_module: HModule, lp_proc_name: *const c_char) -> FarProc;
    fn GetModuleHandleA(lp_module_name: *const c_char) -> HInstance;
    fn Beep(dw_freq: u32, dw_duration: u32) -> i32;
    fn IsBadReadPtr(lp: *const c_void, ucb: usize) -> i32;
    fn SetUnhandledExceptionFilter(filter: Option<TopLevelExceptionFilter>) -> *mut c_void;
    fn AddVectoredExceptionHandler(first: u32, handler: Option<TopLevelExceptionFilter>) -> *mut c_void;
    fn VirtualProtect(addr: *mut c_void, size: usize, new_prot: u32, old_prot: *mut u32) -> i32;
    fn GetFileAttributesA(lp_file_name: *const c_char) -> u32;
    fn GetTickCount() -> u32;
}

#[link(name = "user32")]
extern "system" {
    fn GetAsyncKeyState(v_key: c_int) -> i16;
    fn RegisterClassA(lp_wnd_class: *const WndClassA) -> u16;
    fn CreateWindowExA(
        dw_ex_style: u32,
        lp_class_name: *const c_char,
        lp_window_name: *const c_char,
        dw_style: u32,
        x: c_int,
        y: c_int,
        n_width: c_int,
        n_height: c_int,
        h_wnd_parent: HWnd,
        h_menu: *mut c_void,
        h_instance: HInstance,
        lp_param: *mut c_void,
    ) -> HWnd;
    fn DefWindowProcA(hwnd: HWnd, msg: u32, w: WParam, l: LParam) -> LResult;
    fn SetLayeredWindowAttributes(hwnd: HWnd, cr_key: u32, b_alpha: u8, dw_flags: u32) -> i32;
    fn ShowWindow(hwnd: HWnd, n_cmd_show: c_int) -> i32;
    fn SetWindowPos(
        hwnd: HWnd,
        hwnd_insert_after: HWnd,
        x: c_int,
        y: c_int,
        cx: c_int,
        cy: c_int,
        u_flags: u32,
    ) -> i32;
    fn InvalidateRect(hwnd: HWnd, lp_rect: *const Rect, b_erase: i32) -> i32;
    fn PeekMessageA(lp_msg: *mut Msg, hwnd: HWnd, min: u32, max: u32, remove: u32) -> i32;
    fn TranslateMessage(lp_msg: *const Msg) -> i32;
    fn DispatchMessageA(lp_msg: *const Msg) -> LResult;
    fn BeginPaint(hwnd: HWnd, lp_paint: *mut PaintStruct) -> HDc;
    fn EndPaint(hwnd: HWnd, lp_paint: *const PaintStruct) -> i32;
    fn FillRect(hdc: HDc, lprc: *const Rect, hbr: HBrush) -> c_int;
    fn DrawTextA(hdc: HDc, lpch_text: *const c_char, cch_text: c_int, lprc: *mut Rect, format: u32) -> c_int;
}

#[link(name = "gdi32")]
extern "system" {
    fn CreateSolidBrush(color: u32) -> HBrush;
    fn CreateFontA(
        c_height: c_int,
        c_width: c_int,
        c_escapement: c_int,
        c_orientation: c_int,
        c_weight: c_int,
        b_italic: u32,
        b_underline: u32,
        b_strike_out: u32,
        i_char_set: u32,
        i_out_precision: u32,
        i_clip_precision: u32,
        i_quality: u32,
        i_pitch_and_family: u32,
        psz_face_name: *const c_char,
    ) -> HFont;
    fn SelectObject(hdc: HDc, h: HGdiObj) -> HGdiObj;
    fn DeleteObject(ho: HGdiObj) -> i32;
    fn SetBkMode(hdc: HDc, mode: c_int) -> c_int;
    fn SetTextColor(hdc: HDc, color: u32) -> u32;
}

const WS_POPUP: u32 = 0x8000_0000;
const WS_EX_TOPMOST: u32 = 0x0000_0008;
const WS_EX_TRANSPARENT: u32 = 0x0000_0020;
const WS_EX_TOOLWINDOW: u32 = 0x0000_0080;
const WS_EX_LAYERED: u32 = 0x0008_0000;
const WS_EX_NOACTIVATE: u32 = 0x0800_0000;
const LWA_ALPHA: u32 = 0x02;
const SW_HIDE: c_int = 0;
const SW_SHOWNOACTIVATE: c_int = 4;
const SWP_NOMOVE: u32 = 0x0002;
const SWP_NOACTIVATE: u32 = 0x0010;
const HWND_TOPMOST: HWnd = (-1isize) as HWnd;
const WM_PAINT: u32 = 0x000F;
const PM_REMOVE: u32 = 0x0001;
const TRANSPARENT: c_int = 1;
const DT_LEFT: u32 = 0x0000;
const DT_RIGHT: u32 = 0x0002;
const DT_NOPREFIX: u32 = 0x0800;

const VK_INSERT: c_int = 0x2D;
const VK_NUMPAD2: c_int = 0x62;
const VK_NUMPAD4: c_int = 0x64;
const VK_NUMPAD5: c_int = 0x65;
const VK_NUMPAD6: c_int = 0x66;
const VK_NUMPAD8: c_int = 0x68;

const fn rgb(r: u32, g: u32, b: u32) -> u32 {
    r | (g << 8) | (b << 16)
}

// 0-based f64 indices inside Model 2 (`bamms_*_high.bin`, 2743 doubles)
const IDX_CGRAV_Z: usize = 0x0238 / 8;
const IDX_STEER_RAT: usize = 0x0888 / 8;
const IDX_AST_MAX: usize = 0x0890 / 8;
const IDX_MUL900: usize = 0x10C8 / 8;
const IDX_MUH900: usize = 0x10D0 / 8;
const IDX_MUL950: usize = 0x11E8 / 8;
const IDX_MUH950: usize = 0x11F0 / 8;
const IDX_ENG_TC_MX: usize = 0x1820 / 8;
const IDX_ENG_RP_MX: usize = 0x1828 / 8;
const IDX_ENG_PW_RR: usize = 0x18C8 / 8;
const IDX_ENG_PW_FR: usize = 0x18E0 / 8;
const IDX_ENG_RP_RT: usize = 0x1CA8 / 8;
const IDX_ENG_TC_RT: usize = 0x1CB0 / 8;
const IDX_BRAKE_MAX: usize = 0x1DF8 / 8;
const IDX_MURD_2100: usize = 0x2478 / 8;
const IDX_MURD_2200: usize = 0x27E8 / 8;
const IDX_MURD_2300: usize = 0x2B58 / 8;
const IDX_MURD_2400: usize = 0x2EC8 / 8;
const IDX_MUN_2100: usize = 0x39F0 / 8;
const IDX_MUN_2200: usize = 0x3AC0 / 8;
const IDX_MUN_2300: usize = 0x3B90 / 8;
const IDX_MUN_2400: usize = 0x3C60 / 8;

// --- Original bamms_orig.dll function pointers ---
type Fn0 = unsafe extern "C" fn() -> c_int;
type Fn1 = unsafe extern "C" fn(usize) -> c_int;
type Fn2 = unsafe extern "C" fn(usize, usize) -> c_int;
type Fn4 = unsafe extern "C" fn(usize, usize, usize, usize) -> c_int;
type Fn5 = unsafe extern "C" fn(usize, usize, usize, usize, usize) -> c_int;
type Fn7 = unsafe extern "C" fn(usize, usize, usize, usize, usize, usize, usize) -> c_int;

struct OrigFns {
    set_earth_data: Fn1,
    get_num_models: Fn0,
    get_model_size: Fn1,
    init_model: Fn4,
    init_data: Fn4,
    call_model: Fn7,
    get_var_index: Fn2,
    dump: Fn5,
    get_num_states: Fn1,
    get_num_inertia: Fn1,
}

static ORIG: OnceLock<OrigFns> = OnceLock::new();
static THREAD_STARTED: AtomicBool = AtomicBool::new(false);
static MENU_OPEN: AtomicBool = AtomicBool::new(false);
static LAST_RACE_SIG: AtomicUsize = AtomicUsize::new(0);

// --- Native In-Game Options (Display + Quick Race) & Gameplay Mods ---
const PAGE_EXECUTE_READWRITE: u32 = 0x40;
const PAGE_READWRITE: u32 = 0x04;
const INVALID_FILE_ATTRIBUTES: u32 = 0xFFFF_FFFF;

const VA_IAT_CREATE_FILE_A: usize = 0x004C_D120;
const VA_MENU_ADD_ITEM: usize = 0x0041_8900;
const VA_MENU_GET_ITEM: usize = 0x0041_9710;
const VA_MENU_CALC_POS: usize = 0x0041_78C0;
const VA_CALL_MENU_POS_1: usize = 0x0041_92D9;
const VA_CALL_MENU_POS_2: usize = 0x0041_9879;
const VA_DISP_SPACER_CALL: usize = 0x0043_1693; // OPTIONS -> DISPLAY menu!
const VA_SR_AFTER_TRACK: usize = 0x0043_1D01;
const VA_SR_AFTER_OPP: usize = 0x0043_1E02;
const VA_TT_AFTER_TRACK: usize = 0x0043_1AF8;
const VA_RACE_ADD_CAR: usize = 0x0045_38C0;
const VA_CP_UPDATE_POS: usize = 0x0044_FF30;
const VA_CALL_CP_UPDATE_POS: usize = 0x0045_3ED8;
const VA_COLL_REMOVE_BODY: usize = 0x0048_2AAE;
// CollisionWorld::AddBody (thiscall, `ret 4`, returns bool in AL, no duplicate check, hard cap 0x28 bodies).
// Its only native caller is Race::AddPlayer (0x453C2F), so the engine never re-adds a removed body on Restart!
const VA_COLL_ADD_BODY: usize = 0x0048_2A73;
const VA_CAR_SYNC_VISUALS: usize = 0x0040_46E0;
const VA_CAR_RESET_TO_TRANSFORM: usize = 0x0040_4710;
const VA_CAR_SHOW: usize = 0x0040_4A60;
const VA_CAR_HIDE: usize = 0x0040_4A90;
const VA_CAR_STOP_AUDIO: usize = 0x0040_4CD0;
const VA_SETUP_PODIUM: usize = 0x0045_7210;
const VA_CALL_SETUP_PODIUM: usize = 0x0044_0CFC;
const VA_PLAYER_SET_FINISHED: usize = 0x0042_3B30;
const VA_APP_SHOW_RACE_RESULTS: usize = 0x0043_E950;
const VA_APP_TRIGGER_EVENT: usize = 0x0044_0290;
// The three `call GameApp::TriggerEvent` sites inside CheckpointMgr::UpdatePositions (0x44FF30): gate passed (type 1),
// gate skipped (type 2) and a third event (type 0). See TECHNICAL_DISCOVERIES.md TD-19.
const VA_CALLS_CP_EVENT: [usize; 3] = [0x0045_001B, 0x0045_003E, 0x0045_00E9];
const VA_CUR_CAR_PHYSICS: usize = 0x0051_6178;
const VA_HUD_DRAW: usize = 0x0045_8980;
const VA_CALL_HUD_DRAW: usize = 0x0043_D776;
const VA_QR_ADD_AI_1: usize = 0x0043_9F5F;
const VA_QR_ADD_AI_2: usize = 0x0043_9FB4;
const VA_QR_ADD_PLAYER: usize = 0x0043_9FD3;
// Quick Race opponent selection (thiscall, ret 8): the single `call 0x439B20` site and the function itself.
const VA_CALL_SELECT_OPP: usize = 0x0043_A6E0;
// The only `call GameApp::ShowRaceResults (0x43E950)` of `Race::Update` (TD-23).
const VA_CALL_SHOW_RESULTS: usize = 0x0045_3D77;
const VA_SELECT_OPP: usize = 0x0043_9B20;
// Driver pool in GameApp: count at +0x2F41C, records (0x104 B) from +0x2F420. The next GameApp field starts at
// +0x4EFF0 = record 500, so the array holds at most 500 records (the stock file fills 312).
const POOL_COUNT_OFF: usize = 0x2F41C;
const POOL_BASE_OFF: usize = 0x2F420;
const POOL_REC_SIZE: usize = 0x104;
const POOL_CAPACITY: usize = 500;
const POOL_COPY_ID_BASE: u32 = 1000; // `rec+4` of a runtime copy (stock ids are 1..312)
const CAR_NAME_MAX: usize = 15;     // AI car name buffer: car+0x11 .. car+0x20 (15 chars + NUL)
const POOL_NAME_FIELD: usize = 20;  // driver name: rec+0x08 .. rec+0x1B (rec+0x1C holds a separate number)
const VA_HUD_ANCHOR_5: usize = 0x0045_7870;
const VA_HUD_ANCHOR_4: usize = 0x0045_7940;
const VA_FONT_DRAW_TEXT: usize = 0x0047_A0C0;
const VA_FONT_DRAW_SPRITES: usize = 0x0047_AB80;
const VA_CALL_MINIMAP_SPRITES: usize = 0x0041_B8DA;
/// `Minimap::DrawMap(this, dt, renderer, origin_x, origin_y, player)` (`ret 0x14`), called once per frame from the HUD at 0x458C55.
const VA_MINIMAP_DRAW_MAP: usize = 0x0041_B340;
const VA_CALL_MINIMAP_DRAW_MAP: usize = 0x0045_8C55;
const VA_CALL_COUNTDOWN_TEXT: usize = 0x0045_A1CB;
const VA_COLL_CAR_CAR: usize = 0x0048_4214;
const VA_CALL_COLL_CAR_CAR: usize = 0x0048_3156;
const VA_CALLS_HUD_ANCHOR_5: [usize; 11] = [
    0x0045_90D9, 0x0045_91D8, 0x0045_93C6, 0x0045_9444, 0x0045_94B7,
    0x0045_9534, 0x0045_96E7, 0x0045_9C9A, 0x0045_9D9A, 0x0045_A253, 0x0045_A2DB,
];
const VA_CALLS_HUD_ANCHOR_4: [usize; 13] = [
    0x0045_8C2D, 0x0045_8CA8, 0x0045_8D03, 0x0045_8D4E, 0x0045_8D9F,
    0x0045_8DF0, 0x0045_8E43, 0x0045_8E87, 0x0045_8ECB, 0x0045_8F15,
    0x0045_8F5F, 0x0045_9797, 0x0045_9925,
];
const VA_D3D_VTABLE: usize = 0x004C_EEF0;
const MM_BSS_PUB_CNT: usize = 0x0052_6D3C;
const MM_BSS_ITEMS: usize = 0x0052_6D48;

const UI_SCALES: [f32; 5] = [1.00, 1.25, 1.50, 1.75, 2.00];
const AI_TIER_DIRS: [&str; 5] = ["easy", "normal", "hard", "expert", "nightmare"];

static HOOKS_INSTALLED: AtomicBool = AtomicBool::new(false);
static INI_LOADED: AtomicBool = AtomicBool::new(false);
static ORIG_CREATE_FILE_A: AtomicUsize = AtomicUsize::new(0);
static ORIG_D3D_44: AtomicUsize = AtomicUsize::new(0);
static ORIG_D3D_4C: AtomicUsize = AtomicUsize::new(0);
static ORIG_D3D_50: AtomicUsize = AtomicUsize::new(0);

// Quick Race / Time Trial settings
static IN_GAME_REVERSE: AtomicI32 = AtomicI32::new(0);       // 0=NORMAL, 1=REVERSE
static IN_GAME_AI_TIER: AtomicI32 = AtomicI32::new(1);       // 0=EASY, 1=OEM, 2=HARD, 3=EXPERT, 4=NIGHTMARE
static IN_GAME_START_POS: AtomicI32 = AtomicI32::new(0);     // 0=BACK(OEM), 1=MIDDLE, 2=FRONT(POLE), 3=RANDOM
static IN_GAME_RACE_MOD: AtomicI32 = AtomicI32::new(0);      // 0=STANDARD, 2=ELIMINATOR, 3=SECTORS, 4=TEAMS, 5=CLASS (1 = legacy GHOST, now a separate toggle)
static IN_GAME_CLASS_COUNT: AtomicI32 = AtomicI32::new(1);   // CLASS: 0 = 2 classes ... 11 = 13 classes (player's class included)
static IN_GAME_TEAM_COUNT: AtomicI32 = AtomicI32::new(1);    // TEAMS: index into teams::TEAM_COUNTS (0 = 2 teams .. 6 = 8 teams)
static IN_GAME_GHOST: AtomicI32 = AtomicI32::new(0);         // 0=OFF, 1=ON: no car-to-car collisions, works with every RACE MOD
static IN_GAME_ELIM_TIME: AtomicI32 = AtomicI32::new(1);     // ELIMINATOR: index into ELIM_SECONDS (time between eliminations), shown in the RACE LENGTH row

/// ELIM TIME choices in seconds. The first elimination comes `ELIM_FIRST_EXTRA` seconds after the first interval so the pack can spread out.
const ELIM_SECONDS: [f32; 6] = [10.0, 15.0, 20.0, 25.0, 30.0, 45.0];
const ELIM_FIRST_EXTRA: f32 = 5.0;

fn elim_interval() -> f32 {
    ELIM_SECONDS[IN_GAME_ELIM_TIME.load(Ordering::Relaxed).clamp(0, ELIM_SECONDS.len() as i32 - 1) as usize]
}

fn elim_first() -> f32 {
    elim_interval() + ELIM_FIRST_EXTRA
}

/// RACE MOD spinner index -> `IN_GAME_RACE_MOD` value. Eliminator keeps the value 2 so existing checks and old ini files stay valid.
const RACE_MOD_VALUES: [i32; 5] = [0, 2, sectors::MODE_SECTORS, classes::MODE_CLASS, teams::MODE_TEAMS];

fn race_mod_spinner_index(mode: i32) -> i32 {
    RACE_MOD_VALUES.iter().position(|&m| m == mode).unwrap_or(0) as i32
}

// Lab overrides for A/B pace experiments (bsr_mod.ini keys `ai_torque_pct_<0..4>` / `ai_grip_pct_<0..4>`,
// percent of baseline; 0 = use the built-in table in `ai_phys_mul`).
static AI_TORQUE_PCT: [AtomicI32; 5] = [
    AtomicI32::new(0),
    AtomicI32::new(0),
    AtomicI32::new(0),
    AtomicI32::new(0),
    AtomicI32::new(0),
];
static AI_GRIP_PCT: [AtomicI32; 5] = [
    AtomicI32::new(0),
    AtomicI32::new(0),
    AtomicI32::new(0),
    AtomicI32::new(0),
    AtomicI32::new(0),
];

// Lab override: bsr_mod.ini `ai_preset_src_<slot>=<0..4>` makes menu slot `<slot>` load the class_AI preset of tier
// `<0..4>` (-1 = default: the slot's own preset). Lets one game session test physics multipliers on a fixed preset.
static AI_PRESET_SRC: [AtomicI32; 5] = [
    AtomicI32::new(-1),
    AtomicI32::new(-1),
    AtomicI32::new(-1),
    AtomicI32::new(-1),
    AtomicI32::new(-1),
];

/// Index (0..4) of the preset directory used for a menu slot, honouring `ai_preset_src_<slot>`.
fn ai_preset_index(slot: usize) -> usize {
    let s = slot.min(4);
    let src = AI_PRESET_SRC[s].load(Ordering::Relaxed);
    if (0..=4).contains(&src) { src as usize } else { s }
}

/// (torque_mul, grip_mul) applied to AI cars for a difficulty tier (0=EASY .. 4=NIGHTMARE).
/// Built-in table: Easy 0.78/0.88, OEM 1.00/1.00, Hard 1.06/1.05, Expert 1.13/1.10, Nightmare 1.22/1.18.
/// Ini overrides (percent, > 0) win over the table.
fn ai_phys_mul(tier: usize) -> (f64, f64) {
    let t = tier.min(4);
    let (mut torque, mut grip) = [(0.78, 0.88), (1.00, 1.00), (1.06, 1.05), (1.13, 1.10), (1.22, 1.18)][t];
    let tp = AI_TORQUE_PCT[t].load(Ordering::Relaxed);
    let gp = AI_GRIP_PCT[t].load(Ordering::Relaxed);
    if tp > 0 {
        torque = tp as f64 / 100.0;
    }
    if gp > 0 {
        grip = gp as f64 / 100.0;
    }
    (torque, grip)
}

// Options -> Display settings
static IN_GAME_UI_SCALE_IDX: AtomicI32 = AtomicI32::new(2);  // 0=100%, 1=125%, 2=150%, 3=175%, 4=200%
static IN_GAME_UI_FILTER: AtomicI32 = AtomicI32::new(0);     // 0=SHARP(POINT), 1=SMOOTH(LINEAR)

// Menu Item* pointers
static SR_ITEM_REVERSE: AtomicUsize = AtomicUsize::new(0);
static TT_ITEM_REVERSE: AtomicUsize = AtomicUsize::new(0);
static SR_ITEM_AI: AtomicUsize = AtomicUsize::new(0);
static SR_ITEM_START_POS: AtomicUsize = AtomicUsize::new(0);
static SR_ITEM_RACE_MOD: AtomicUsize = AtomicUsize::new(0);
static SR_ITEM_GHOST: AtomicUsize = AtomicUsize::new(0);
static DISP_ITEM_SCALE: AtomicUsize = AtomicUsize::new(0);
static DISP_ITEM_FILTER: AtomicUsize = AtomicUsize::new(0);

static LAST_DOTS_FLIPPED_RACE: AtomicUsize = AtomicUsize::new(0);
static PLAYER1_OBJ: AtomicUsize = AtomicUsize::new(0);
static PLAYER1_PHYS: AtomicUsize = AtomicUsize::new(0);
static PLAYER1_MODEL_DATA: AtomicUsize = AtomicUsize::new(0);
static CURRENT_RACE_PTR: AtomicUsize = AtomicUsize::new(0);
static SPAWN_QUEUE: OnceLock<Mutex<Vec<(usize, usize, usize)>>> = OnceLock::new();

// Eliminator state (Last Man Standing — race-clock synced, pauses with ESC!)
struct EliminatorState {
    race: usize,
    next_elim_sec: f32,
    banner_until_sec: f32,
    last_elapsed_sec: f32,
    go_logged: bool,
    // Ordered list of eliminated (cp_entry, car, locked_pos)
    eliminated_entries: Vec<(usize, usize, u32)>,
    eliminated_entry_set: HashSet<usize>,
    // Frozen final standings for RACE RESULTS + 3D PODIUM: (cp_entry, pos, finish_time, laps)
    final_standings: Vec<(usize, u32, f32, u32)>,
    eliminated_models: HashSet<usize>,
    player_out: bool,
    player_won: bool,
    finish_triggered: bool,
    podium_active: bool,
    total_cars: usize,
    active_cars: usize,
    last_banner: String,
}
impl Default for EliminatorState {
    fn default() -> Self {
        Self {
            race: 0,
            next_elim_sec: 20.0,
            banner_until_sec: 0.0,
            last_elapsed_sec: 0.0,
            go_logged: false,
            eliminated_entries: Vec::new(),
            eliminated_entry_set: HashSet::new(),
            final_standings: Vec::new(),
            eliminated_models: HashSet::new(),
            player_out: false,
            player_won: false,
            finish_triggered: false,
            podium_active: false,
            total_cars: 0,
            active_cars: 0,
            last_banner: String::new(),
        }
    }
}
static ELIM_STATE: OnceLock<Mutex<EliminatorState>> = OnceLock::new();

// Lap-time telemetry for EVERY car in every race mode (lines "[Lap] ..." in bsr_debug.log).
// Used to measure real AI pace per difficulty tier against the human player (BSR_AI_WORKSPACE\REPORTS\AI_DIFFICULTY_ANALYSIS.md).
struct LapTelemetry {
    race: usize,
    last_elapsed: f32,
    // cp_entry -> (last lap counter [entry+0x14], race clock at that moment, lap events seen, best full lap in seconds)
    cars: HashMap<usize, (u32, f32, u32, f32)>,
}
static LAP_TELEM: OnceLock<Mutex<LapTelemetry>> = OnceLock::new();
// model_data pointers of AI cars whose physics multipliers were already logged ("[AI Phys]" lines).
static AI_PHYS_LOGGED: OnceLock<Mutex<HashSet<usize>>> = OnceLock::new();
// (model_id, model_data) pairs already logged by `log_call_model_once` ("[CallModel]" lines, max 64 per race).
static CALLMODEL_SEEN: OnceLock<Mutex<HashSet<(usize, usize)>>> = OnceLock::new();

// AI cars use the simplified "mid" physics model (model_id = 1, `bamms_<class>_mid.bin`, 1963 doubles); the player uses
// the "high" model (model_id = 2).  In every mid file the engine pair (max torque, max RPM) sits at fixed indices
// 726/727 (verified on all 104 track x class files, EXPERIMENTS\mid_pair_scan.py).
const MID_IDX_TORQUE: usize = 726;
const MID_IDX_RPM: usize = 727;
// model_data pointer -> (baseline torque, last value written by us). Not cleared: a block that was re-initialised from
// the file shows a value different from `written`, which triggers a fresh baseline (so the multiplier never compounds).
static MID_TORQUE_STATE: OnceLock<Mutex<HashMap<usize, (f64, f64)>>> = OnceLock::new();

// Static null-terminated C strings for native in-game menu spinners
static LBL_DIRECTION: &[u8] = b"DIRECTION\0";
static HLP_DIRECTION: &[u8] = b"Drive track forward or in reverse.\0";
static OPT_DIR_0: &[u8] = b"NORMAL\0";
static OPT_DIR_1: &[u8] = b"REVERSE\0";
static mut OPTS_DIRECTION: [*const c_char; 2] = [ptr::null(); 2];

static LBL_AI_SKILL: &[u8] = b"AI SKILL\0";
static HLP_AI_SKILL: &[u8] = b"AI pace & real physics boost (Easy..Nightmare).\0";
static OPT_AI_0: &[u8] = b"EASY\0";
static OPT_AI_1: &[u8] = b"NORMAL (OEM)\0";
static OPT_AI_2: &[u8] = b"HARD\0";
static OPT_AI_3: &[u8] = b"EXPERT\0";
static OPT_AI_4: &[u8] = b"NIGHTMARE\0";
static mut OPTS_AI_SKILL: [*const c_char; 5] = [ptr::null(); 5];

static LBL_START_POS: &[u8] = b"START POS\0";
static HLP_START_POS: &[u8] = b"Choose your starting grid position.\0";
static OPT_SP_0: &[u8] = b"BACK (OEM)\0";
static OPT_SP_1: &[u8] = b"MIDDLE\0";
static OPT_SP_2: &[u8] = b"FRONT (POLE)\0";
static OPT_SP_3: &[u8] = b"RANDOM\0";
static mut OPTS_START_POS: [*const c_char; 4] = [ptr::null(); 4];

static LBL_RACE_MOD: &[u8] = b"RACE MODE\0";
static HLP_RACE_MOD: &[u8] = b"Standard, Eliminator, Sectors, Class (you are ranked in your class) or Teams (team points).\0";
static OPT_RM_0: &[u8] = b"STANDARD\0";
static OPT_RM_1: &[u8] = b"ELIMINATOR\0";
static OPT_RM_2: &[u8] = b"SECTORS\0";
static OPT_RM_3: &[u8] = b"CLASS\0";
static OPT_RM_4: &[u8] = b"TEAMS\0";
static mut OPTS_RACE_MOD: [*const c_char; 5] = [ptr::null(); 5];

// RACE TYPE (row id 7) is turned into these rows while CLASS or TEAMS is selected (the mode ignores CUP/OPEN).
static LBL_CLASS_COUNT: &[u8] = b"CLASSES\0";
static HLP_CLASS_COUNT: &[u8] = b"Classes on the track, yours included (2+ cars each). Only your class is ranked. OPPONENTS follow this setting.\0";
static OPT_CC_0: &[u8] = b"2 CLASSES\0";
static OPT_CC_1: &[u8] = b"3 CLASSES\0";
static OPT_CC_2: &[u8] = b"4 CLASSES\0";
static OPT_CC_3: &[u8] = b"5 CLASSES\0";
static OPT_CC_4: &[u8] = b"6 CLASSES\0";
static OPT_CC_5: &[u8] = b"7 CLASSES\0";
static OPT_CC_6: &[u8] = b"8 CLASSES\0";
static OPT_CC_7: &[u8] = b"9 CLASSES\0";
static OPT_CC_8: &[u8] = b"10 CLASSES\0";
static OPT_CC_9: &[u8] = b"11 CLASSES\0";
static OPT_CC_10: &[u8] = b"12 CLASSES\0";
static OPT_CC_11: &[u8] = b"13 CLASSES\0";
const CLASS_COUNT_OPTIONS: usize = 12;
static mut OPTS_CLASS_COUNT: [*const c_char; CLASS_COUNT_OPTIONS] = [ptr::null(); CLASS_COUNT_OPTIONS];

static LBL_TEAM_COUNT: &[u8] = b"TEAMS\0";
static HLP_TEAM_COUNT: &[u8] = b"Number of equal teams (2+ cars each). Teams use the skin names. 1st place = number of cars in points, last = 1.\0";
static OPT_TC_0: &[u8] = b"2 TEAMS\0";
static OPT_TC_1: &[u8] = b"3 TEAMS\0";
static OPT_TC_2: &[u8] = b"4 TEAMS\0";
static OPT_TC_3: &[u8] = b"5 TEAMS\0";
static OPT_TC_4: &[u8] = b"6 TEAMS\0";
static OPT_TC_5: &[u8] = b"7 TEAMS\0";
static OPT_TC_6: &[u8] = b"8 TEAMS\0";
static mut OPTS_TEAM_COUNT: [*const c_char; 7] = [ptr::null(); 7];


static LBL_GHOST: &[u8] = b"GHOST MODE\0";
static HLP_GHOST: &[u8] = b"Cars pass through each other (works with every race mode).\0";
static OPT_GH_0: &[u8] = b"OFF\0";
static OPT_GH_1: &[u8] = b"ON (NO COLL)\0";
static mut OPTS_GHOST: [*const c_char; 2] = [ptr::null(); 2];

static LBL_ELIM_TIME: &[u8] = b"ELIM TIME\0";
static HLP_ELIM_TIME: &[u8] = b"Seconds between eliminations (the first one comes 5 s later).\0";
static OPT_ET_0: &[u8] = b"10 SEC\0";
static OPT_ET_1: &[u8] = b"15 SEC\0";
static OPT_ET_2: &[u8] = b"20 SEC\0";
static OPT_ET_3: &[u8] = b"25 SEC\0";
static OPT_ET_4: &[u8] = b"30 SEC\0";
static OPT_ET_5: &[u8] = b"45 SEC\0";
static mut OPTS_ELIM_TIME: [*const c_char; 6] = [ptr::null(); 6];

static LBL_UI_SCALE: &[u8] = b"UI SCALE\0";
static HLP_UI_SCALE: &[u8] = b"Scale HUD and menus for HD displays.\0";
static OPT_SC_0: &[u8] = b"100%\0";
static OPT_SC_1: &[u8] = b"125%\0";
static OPT_SC_2: &[u8] = b"150%\0";
static OPT_SC_3: &[u8] = b"175%\0";
static OPT_SC_4: &[u8] = b"200%\0";
static mut OPTS_UI_SCALE: [*const c_char; 5] = [ptr::null(); 5];

static LBL_UI_FILTER: &[u8] = b"UI FILTER\0";
static HLP_UI_FILTER: &[u8] = b"Sharp (pixel-crisp) or Smooth (linear) 2D scaling.\0";
static OPT_UF_0: &[u8] = b"SHARP\0";
static OPT_UF_1: &[u8] = b"SMOOTH\0";
static mut OPTS_UI_FILTER: [*const c_char; 2] = [ptr::null(); 2];

fn current_ui_scale() -> f32 {
    let idx = IN_GAME_UI_SCALE_IDX.load(Ordering::Relaxed).clamp(0, 4) as usize;
    UI_SCALES[idx]
}

fn ensure_ini_loaded() {
    if INI_LOADED.swap(true, Ordering::SeqCst) {
        return;
    }
    if let Ok(txt) = std::fs::read_to_string("bsr_mod.ini") {
        for line in txt.lines() {
            if let Some((k, v)) = line.trim().split_once('=') {
                let key = k.trim().to_ascii_lowercase();
                if let Ok(val) = v.trim().parse::<i32>() {
                    match key.as_str() {
                        "reverse" => IN_GAME_REVERSE.store(val.clamp(0, 1), Ordering::Relaxed),
                        "ai_difficulty" => IN_GAME_AI_TIER.store(val.clamp(0, 4), Ordering::Relaxed),
                        "start_pos" => IN_GAME_START_POS.store(val.clamp(0, 3), Ordering::Relaxed),
                        "race_mod" => match val {
                            // Legacy value 1 was GHOST: migrate it to the separate toggle.
                            1 => {
                                IN_GAME_RACE_MOD.store(0, Ordering::Relaxed);
                                IN_GAME_GHOST.store(1, Ordering::Relaxed);
                            }
                            2 => IN_GAME_RACE_MOD.store(2, Ordering::Relaxed),
                            sectors::MODE_SECTORS => IN_GAME_RACE_MOD.store(sectors::MODE_SECTORS, Ordering::Relaxed),
                            classes::MODE_CLASS => IN_GAME_RACE_MOD.store(classes::MODE_CLASS, Ordering::Relaxed),
                            teams::MODE_TEAMS => IN_GAME_RACE_MOD.store(teams::MODE_TEAMS, Ordering::Relaxed),
                            _ => IN_GAME_RACE_MOD.store(0, Ordering::Relaxed),
                        },
                                "class_count" => IN_GAME_CLASS_COUNT.store(val.clamp(0, CLASS_COUNT_OPTIONS as i32 - 1), Ordering::Relaxed),
                        "team_count" => IN_GAME_TEAM_COUNT.store(val.clamp(0, teams::TEAM_COUNTS.len() as i32 - 1), Ordering::Relaxed),
                        "ghost" => IN_GAME_GHOST.store(val.clamp(0, 1), Ordering::Relaxed),
                        "elim_time" => IN_GAME_ELIM_TIME.store(val.clamp(0, ELIM_SECONDS.len() as i32 - 1), Ordering::Relaxed),
                        "ui_scale" => IN_GAME_UI_SCALE_IDX.store(val.clamp(0, 4), Ordering::Relaxed),
                        "ui_filter" => IN_GAME_UI_FILTER.store(val.clamp(0, 1), Ordering::Relaxed),
                        _ => {
                            if let Some(i) = key.strip_prefix("ai_torque_pct_").and_then(|s| s.parse::<usize>().ok()) {
                                if i < 5 {
                                    AI_TORQUE_PCT[i].store(val.clamp(0, 400), Ordering::Relaxed);
                                }
                            } else if let Some(i) = key.strip_prefix("ai_grip_pct_").and_then(|s| s.parse::<usize>().ok()) {
                                if i < 5 {
                                    AI_GRIP_PCT[i].store(val.clamp(0, 400), Ordering::Relaxed);
                                }
                            } else if let Some(i) = key.strip_prefix("ai_preset_src_").and_then(|s| s.parse::<usize>().ok()) {
                                if i < 5 {
                                    AI_PRESET_SRC[i].store(val.clamp(-1, 4), Ordering::Relaxed);
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

fn save_mod_ini() {
    let rev = IN_GAME_REVERSE.load(Ordering::Relaxed).clamp(0, 1);
    let ai = IN_GAME_AI_TIER.load(Ordering::Relaxed).clamp(0, 4);
    let sp = IN_GAME_START_POS.load(Ordering::Relaxed).clamp(0, 3);
    let rm = match IN_GAME_RACE_MOD.load(Ordering::Relaxed) {
        2 => 2,
        sectors::MODE_SECTORS => sectors::MODE_SECTORS,
        classes::MODE_CLASS => classes::MODE_CLASS,
        teams::MODE_TEAMS => teams::MODE_TEAMS,
        _ => 0,
    };
    let cc = IN_GAME_CLASS_COUNT.load(Ordering::Relaxed).clamp(0, CLASS_COUNT_OPTIONS as i32 - 1);
    let tc = IN_GAME_TEAM_COUNT.load(Ordering::Relaxed).clamp(0, teams::TEAM_COUNTS.len() as i32 - 1);
    let gh = IN_GAME_GHOST.load(Ordering::Relaxed).clamp(0, 1);
    let et = IN_GAME_ELIM_TIME.load(Ordering::Relaxed).clamp(0, ELIM_SECONDS.len() as i32 - 1);
    let sc = IN_GAME_UI_SCALE_IDX.load(Ordering::Relaxed).clamp(0, 4);
    let uf = IN_GAME_UI_FILTER.load(Ordering::Relaxed).clamp(0, 1);
    let mut body = format!(
        "reverse={}\nai_difficulty={}\nstart_pos={}\nrace_mod={}\nghost={}\nelim_time={}\nclass_count={}\nteam_count={}\nui_scale={}\nui_filter={}\n",
        rev, ai, sp, rm, gh, et, cc, tc, sc, uf
    );
    // Keep lab overrides when the menu rewrites the ini (otherwise they would be lost on the first spinner change).
    for i in 0..5 {
        let tp = AI_TORQUE_PCT[i].load(Ordering::Relaxed);
        if tp > 0 {
            body.push_str(&format!("ai_torque_pct_{}={}\n", i, tp));
        }
        let gp = AI_GRIP_PCT[i].load(Ordering::Relaxed);
        if gp > 0 {
            body.push_str(&format!("ai_grip_pct_{}={}\n", i, gp));
        }
        let ps = AI_PRESET_SRC[i].load(Ordering::Relaxed);
        if (0..=4).contains(&ps) {
            body.push_str(&format!("ai_preset_src_{}={}\n", i, ps));
        }
    }
    let _ = std::fs::write("bsr_mod.ini", body);
}

unsafe fn sync_menu_spinner_values() {
    let mut changed = false;

    let sr_rev = SR_ITEM_REVERSE.load(Ordering::Relaxed);
    let tt_rev = TT_ITEM_REVERSE.load(Ordering::Relaxed);
    let cur_rev = IN_GAME_REVERSE.load(Ordering::Relaxed);
    let mut next_rev = cur_rev;
    if sr_rev != 0 && IsBadReadPtr((sr_rev + 0x28) as *const c_void, 4) == 0 {
        let v = *((sr_rev + 0x28) as *const i32);
        if v != cur_rev && (0..=1).contains(&v) {
            next_rev = v;
        }
    }
    if tt_rev != 0 && next_rev == cur_rev && IsBadReadPtr((tt_rev + 0x28) as *const c_void, 4) == 0 {
        let v = *((tt_rev + 0x28) as *const i32);
        if v != cur_rev && (0..=1).contains(&v) {
            next_rev = v;
        }
    }
    if next_rev != cur_rev {
        IN_GAME_REVERSE.store(next_rev, Ordering::Relaxed);
        if sr_rev != 0 && IsBadReadPtr((sr_rev + 0x28) as *const c_void, 4) == 0 {
            *((sr_rev + 0x28) as *mut i32) = next_rev;
        }
        if tt_rev != 0 && IsBadReadPtr((tt_rev + 0x28) as *const c_void, 4) == 0 {
            *((tt_rev + 0x28) as *mut i32) = next_rev;
        }
        changed = true;
    }

    let mut sync_one = |item_atom: &AtomicUsize, val_atom: &AtomicI32, max_v: i32| {
        let ptr = item_atom.load(Ordering::Relaxed);
        if ptr != 0 && IsBadReadPtr((ptr + 0x28) as *const c_void, 4) == 0 {
            let v = *((ptr + 0x28) as *const i32);
            let cur = val_atom.load(Ordering::Relaxed);
            if v != cur && (0..=max_v).contains(&v) {
                val_atom.store(v, Ordering::Relaxed);
                changed = true;
            }
        }
    };
    sync_one(&SR_ITEM_AI, &IN_GAME_AI_TIER, 4);
    sync_one(&SR_ITEM_START_POS, &IN_GAME_START_POS, 3);
    sync_one(&SR_ITEM_GHOST, &IN_GAME_GHOST, 1);
    sync_one(&DISP_ITEM_SCALE, &IN_GAME_UI_SCALE_IDX, 4);
    sync_one(&DISP_ITEM_FILTER, &IN_GAME_UI_FILTER, 1);

    // RACE MOD: the spinner stores an INDEX, which RACE_MOD_VALUES maps to the mode value.
    let rm_item = SR_ITEM_RACE_MOD.load(Ordering::Relaxed);
    if rm_item != 0 && IsBadReadPtr((rm_item + 0x28) as *const c_void, 4) == 0 {
        let idx = *((rm_item + 0x28) as *const i32);
        if idx >= 0 {
            if let Some(&mode) = RACE_MOD_VALUES.get(idx as usize) {
                if mode != IN_GAME_RACE_MOD.load(Ordering::Relaxed) {
                    IN_GAME_RACE_MOD.store(mode, Ordering::Relaxed);
                    changed = true;
                }
            }
        }
    }

    if changed {
        save_mod_ini();
    }
}

// --- Mode dependent menu rows -------------------------------------------------------------------------------------
// RACE LENGTH is meaningless in ELIMINATOR (the race lasts until one car is left), so while that mode is selected the
// stock RACE LENGTH row (id 1) is turned into ELIM TIME: label, help text, option list and value are swapped in place
// (no layout change needed) and swapped back when another mode is chosen. The engine copies the row value into
// `[setup+0x10C]` (race length index, see 0x428330) whenever the spinner changes, so that field is kept at the stock
// choice while the row shows ELIM TIME.

const VA_MENU_REFRESH_ITEM: usize = 0x0041_7F00;
type MenuRefreshItemFn = unsafe extern "fastcall" fn(usize, usize, usize);

static RL_MENU: AtomicUsize = AtomicUsize::new(0);
static RL_ROW: AtomicUsize = AtomicUsize::new(0);
static RL_VAL: AtomicUsize = AtomicUsize::new(0);
static RL_ORIG_LABEL: AtomicUsize = AtomicUsize::new(0);
static RL_ORIG_HELP: AtomicUsize = AtomicUsize::new(0);
static RL_ORIG_OPTS: AtomicUsize = AtomicUsize::new(0);
static RL_ORIG_COUNT: AtomicI32 = AtomicI32::new(0);
static RL_STOCK_IDX: AtomicI32 = AtomicI32::new(0);
static RL_APPLIED: AtomicBool = AtomicBool::new(false);

/// Remembers the RACE LENGTH row right after the engine added it (the value fields are filled in by the engine later).
unsafe fn capture_race_length_row(menu: usize) {
    let count = safe_read_u32(menu + 0x18).unwrap_or(0) as usize;
    if count == 0 || count > 20 {
        return;
    }
    let Some(row) = safe_read_u32(menu + 0x1C + (count - 1) * 4).map(|v| v as usize) else { return };
    if row < 0x10000 || safe_read_u32(row) != Some(1) {
        return;
    }
    let get_fn: MenuGetItemFn = std::mem::transmute(VA_MENU_GET_ITEM);
    let val = get_fn(menu, 0, (count - 1) as u32, 0);
    if val < 0x10000 || IsBadReadPtr(val as *const c_void, 0x38) != 0 {
        return;
    }
    RL_MENU.store(menu, Ordering::Relaxed);
    RL_ROW.store(row, Ordering::Relaxed);
    RL_VAL.store(val, Ordering::Relaxed);
    RL_ORIG_COUNT.store(0, Ordering::Relaxed);
    RL_APPLIED.store(false, Ordering::Relaxed);
    // A freshly built menu also has a fresh RACE TYPE row (even if the allocator reused its address).
    RT_ROW.store(0, Ordering::Relaxed);
    RT_ORIG_COUNT.store(0, Ordering::Relaxed);
    RT_APPLIED.store(0, Ordering::Relaxed);
}

/// Writes the stock race length choice back to the player's setup (the engine overwrites it when the row value changes).
unsafe fn restore_setup_race_length(idx: i32) {
    let Some(app) = safe_read_u32(0x004E_827C).map(|v| v as usize) else { return };
    if app < 0x10000 {
        return;
    }
    let Some(setup) = safe_read_u32(app + 0x2F394).map(|v| v as usize) else { return };
    if setup >= 0x10000 && IsBadReadPtr((setup + 0x10C) as *const c_void, 4) == 0 {
        *((setup + 0x10C) as *mut i32) = idx;
    }
}

// RACE TYPE (row id 7, written to `[setup+0x114]` by the engine) means nothing in CLASS and TEAMS (they choose the
// field themselves), so it is turned into the CLASSES / TEAMS spinner the same way RACE LENGTH becomes ELIM TIME.
static RT_ROW: AtomicUsize = AtomicUsize::new(0);
static RT_ORIG_LABEL: AtomicUsize = AtomicUsize::new(0);
static RT_ORIG_HELP: AtomicUsize = AtomicUsize::new(0);
static RT_ORIG_OPTS: AtomicUsize = AtomicUsize::new(0);
static RT_ORIG_COUNT: AtomicI32 = AtomicI32::new(0);
static RT_STOCK_IDX: AtomicI32 = AtomicI32::new(0);
/// 0 = stock RACE TYPE, 1 = CLASSES, 2 = TEAMS.
static RT_APPLIED: AtomicI32 = AtomicI32::new(0);

unsafe fn restore_setup_race_type(idx: i32) {
    let Some(app) = safe_read_u32(0x004E_827C).map(|v| v as usize) else { return };
    if app < 0x10000 {
        return;
    }
    let Some(setup) = safe_read_u32(app + 0x2F394).map(|v| v as usize) else { return };
    if setup >= 0x10000 && IsBadReadPtr((setup + 0x114) as *const c_void, 4) == 0 {
        *((setup + 0x114) as *mut i32) = idx;
    }
}

unsafe fn update_type_row(menu: usize) {
    let n_items = (safe_read_u32(menu + 0x18).unwrap_or(0) as usize).min(20);
    let mut found: Option<(usize, usize)> = None;
    for i in 0..n_items {
        if let Some(r) = safe_read_u32(menu + 0x1C + i * 4).map(|v| v as usize) {
            if r >= 0x10000 && IsBadReadPtr(r as *const c_void, 0x20) == 0 && safe_read_u32(r) == Some(7) {
                found = Some((i, r));
                break;
            }
        }
    }
    let Some((index, row)) = found else {
        RT_ROW.store(0, Ordering::Relaxed);
        return;
    };
    if RT_ROW.load(Ordering::Relaxed) != row {
        // The menu was rebuilt: forget what was captured from the previous row.
        RT_ROW.store(row, Ordering::Relaxed);
        RT_ORIG_COUNT.store(0, Ordering::Relaxed);
        RT_APPLIED.store(0, Ordering::Relaxed);
    }
    let get_fn: MenuGetItemFn = std::mem::transmute(VA_MENU_GET_ITEM);
    let val = get_fn(menu, 0, index as u32, 0);
    if val < 0x10000 || IsBadReadPtr(val as *const c_void, 0x38) != 0 {
        return;
    }
    if RT_ORIG_COUNT.load(Ordering::Relaxed) == 0 {
        let cnt = *((val + 0x2C) as *const i32);
        let opts = *((val + 0x30) as *const usize);
        if cnt <= 0 || opts < 0x10000 {
            return;
        }
        RT_ORIG_COUNT.store(cnt, Ordering::Relaxed);
        RT_ORIG_OPTS.store(opts, Ordering::Relaxed);
        RT_ORIG_LABEL.store(*((row + 4) as *const usize), Ordering::Relaxed);
        RT_ORIG_HELP.store(*((row + 0x14) as *const usize), Ordering::Relaxed);
        RT_STOCK_IDX.store(*((val + 0x28) as *const i32), Ordering::Relaxed);
    }
    let mode = IN_GAME_RACE_MOD.load(Ordering::Relaxed);
    let want = if mode == classes::MODE_CLASS {
        1
    } else if mode == teams::MODE_TEAMS {
        2
    } else {
        0
    };
    let applied = RT_APPLIED.load(Ordering::Relaxed);
    let refresh: MenuRefreshItemFn = std::mem::transmute(VA_MENU_REFRESH_ITEM);
    if want != 0 && applied != want {
        init_static_option_tables();
        if applied == 0 {
            RT_STOCK_IDX.store(*((val + 0x28) as *const i32), Ordering::Relaxed);
        }
        let (lbl, hlp, cnt, opts, idx) = if want == 1 {
            (
                LBL_CLASS_COUNT.as_ptr() as usize,
                HLP_CLASS_COUNT.as_ptr() as usize,
                CLASS_COUNT_OPTIONS as i32,
                ptr::addr_of!(OPTS_CLASS_COUNT) as usize,
                IN_GAME_CLASS_COUNT.load(Ordering::Relaxed).clamp(0, CLASS_COUNT_OPTIONS as i32 - 1),
            )
        } else {
            (
                LBL_TEAM_COUNT.as_ptr() as usize,
                HLP_TEAM_COUNT.as_ptr() as usize,
                teams::TEAM_COUNTS.len() as i32,
                ptr::addr_of!(OPTS_TEAM_COUNT) as usize,
                IN_GAME_TEAM_COUNT.load(Ordering::Relaxed).clamp(0, teams::TEAM_COUNTS.len() as i32 - 1),
            )
        };
        *((row + 4) as *mut usize) = lbl;
        *((row + 0x14) as *mut usize) = hlp;
        *((val + 0x2C) as *mut i32) = cnt;
        *((val + 0x30) as *mut usize) = opts;
        *((val + 0x28) as *mut i32) = idx;
        RT_APPLIED.store(want, Ordering::Relaxed);
        refresh(menu, 0, row);
    } else if want == 0 && applied != 0 {
        let stock = RT_STOCK_IDX.load(Ordering::Relaxed);
        *((row + 4) as *mut usize) = RT_ORIG_LABEL.load(Ordering::Relaxed);
        *((row + 0x14) as *mut usize) = RT_ORIG_HELP.load(Ordering::Relaxed);
        *((val + 0x2C) as *mut i32) = RT_ORIG_COUNT.load(Ordering::Relaxed);
        *((val + 0x30) as *mut usize) = RT_ORIG_OPTS.load(Ordering::Relaxed);
        *((val + 0x28) as *mut i32) = stock;
        restore_setup_race_type(stock);
        RT_APPLIED.store(0, Ordering::Relaxed);
        refresh(menu, 0, row);
    } else if applied != 0 {
        // The engine copies the spinner index into `[setup+0x114]` when it changes: read the choice, then put the
        // stock race type back (the modes do not use it).
        let idx = *((val + 0x28) as *const i32);
        if applied == 1 {
            if (0..CLASS_COUNT_OPTIONS as i32).contains(&idx) && idx != IN_GAME_CLASS_COUNT.load(Ordering::Relaxed) {
                IN_GAME_CLASS_COUNT.store(idx, Ordering::Relaxed);
                save_mod_ini();
            }
        } else if (0..teams::TEAM_COUNTS.len() as i32).contains(&idx) && idx != IN_GAME_TEAM_COUNT.load(Ordering::Relaxed) {
            IN_GAME_TEAM_COUNT.store(idx, Ordering::Relaxed);
            save_mod_ini();
        }
        restore_setup_race_type(RT_STOCK_IDX.load(Ordering::Relaxed));
    }
}

// OPPONENTS (row id 8) is a numeric spinner: value struct `+0x18` current value, `+0x1C` minimum, `+0x20` maximum,
// `+0x24` wrap flag; the engine always steps by 1 (TD-24, handler 0x417C16). CLASS and TEAMS need the field to be a
// whole number of cars per class / team, so while they are selected the value is snapped to the allowed series after
// every key press (min, min+step, ...) and set to its minimum whenever the CLASSES / TEAMS spinner changes.
static OPP_KEY: AtomicI32 = AtomicI32::new(-1);
static OPP_PREV: AtomicI32 = AtomicI32::new(0);
const VA_MENU_LAYOUT_ITEM: usize = 0x0041_82F0;
type MenuLayoutItemFn = unsafe extern "fastcall" fn(usize, usize, usize, usize);

/// (minimum, step) of the OPPONENTS series for the active mode: at least 2 cars per class (CLASS) or per team (TEAMS)
/// and the player counts as one car, e.g. 3 classes: 5, 11, 17 ...; 3 teams: 5, 8, 11 ...
fn opp_series() -> Option<(i32, i32)> {
    let mode = IN_GAME_RACE_MOD.load(Ordering::Relaxed);
    if mode == classes::MODE_CLASS {
        let k = IN_GAME_CLASS_COUNT.load(Ordering::Relaxed).clamp(0, CLASS_COUNT_OPTIONS as i32 - 1) + 2;
        Some((2 * k - 1, 2 * k))
    } else if mode == teams::MODE_TEAMS {
        let i = IN_GAME_TEAM_COUNT.load(Ordering::Relaxed).clamp(0, teams::TEAM_COUNTS.len() as i32 - 1) as usize;
        let t = teams::TEAM_COUNTS[i] as i32;
        Some((2 * t - 1, t))
    } else {
        None
    }
}

unsafe fn update_opp_row(menu: usize) {
    let n_items = (safe_read_u32(menu + 0x18).unwrap_or(0) as usize).min(20);
    let mut found: Option<(usize, usize)> = None;
    for i in 0..n_items {
        if let Some(r) = safe_read_u32(menu + 0x1C + i * 4).map(|v| v as usize) {
            if r >= 0x10000 && IsBadReadPtr(r as *const c_void, 0x20) == 0 && safe_read_u32(r) == Some(8) {
                found = Some((i, r));
                break;
            }
        }
    }
    let Some((index, row)) = found else { return };
    let get_fn: MenuGetItemFn = std::mem::transmute(VA_MENU_GET_ITEM);
    let val = get_fn(menu, 0, index as u32, 0);
    if val < 0x10000 || IsBadReadPtr(val as *const c_void, 0x38) != 0 {
        return;
    }
    let cur = *((val + 0x18) as *const i32);
    let min_field = *((val + 0x1C) as *const i32);
    let max = *((val + 0x20) as *const i32);
    if !(1..=100).contains(&max) || !(0..=100).contains(&min_field) {
        return; // not the numeric spinner we expect
    }
    let Some((mn0, st0)) = opp_series() else {
        // Stock behaviour: give back the minimum and forget the series.
        if OPP_KEY.swap(-1, Ordering::Relaxed) != -1 && min_field != 1 {
            *((val + 0x1C) as *mut i32) = 1;
        }
        return;
    };
    let (mn, st) = if mn0 > max { (max, 1) } else { (mn0, st0) };
    let top = mn + ((max - mn) / st) * st;
    let key = IN_GAME_RACE_MOD.load(Ordering::Relaxed) * 100
        + if IN_GAME_RACE_MOD.load(Ordering::Relaxed) == classes::MODE_CLASS {
            IN_GAME_CLASS_COUNT.load(Ordering::Relaxed)
        } else {
            IN_GAME_TEAM_COUNT.load(Ordering::Relaxed)
        };
    let mut v = cur;
    if OPP_KEY.swap(key, Ordering::Relaxed) != key {
        v = mn; // mode or class/team count changed: start from the minimum
    } else {
        let prev = OPP_PREV.load(Ordering::Relaxed);
        if v > prev {
            v = if prev == mn && v == max && max != mn + 1 {
                top // the engine wrapped from the minimum to the maximum (left key)
            } else if prev + st <= top {
                prev + st
            } else {
                mn
            };
        } else if v < prev {
            v = if prev == top && v == min_field.max(mn) {
                mn // the engine wrapped from the maximum to the minimum (right key)
            } else if prev - st >= mn {
                prev - st
            } else {
                top
            };
        }
    }
    OPP_PREV.store(v, Ordering::Relaxed);
    if min_field != mn {
        *((val + 0x1C) as *mut i32) = mn;
    }
    // The engine copies the row value into `[setup+0x110]` when it changes; keep that field in step with the snapped value.
    if let Some(app) = safe_read_u32(0x004E_827C).map(|a| a as usize) {
        if let Some(setup) = safe_read_u32(app + 0x2F394).map(|s| s as usize) {
            if setup >= 0x10000 && IsBadReadPtr((setup + 0x110) as *const c_void, 4) == 0 {
                *((setup + 0x110) as *mut i32) = v;
            }
        }
    }
    if v != cur {
        *((val + 0x18) as *mut i32) = v;
        // The row text is the number printed into `val+8` (a 16 byte buffer), then laid out again.
        let txt = format!("{}\0", v);
        for (j, b) in txt.bytes().enumerate().take(15) {
            *((val + 8 + j) as *mut u8) = b;
        }
        let layout_a = safe_read_u32(val + 4).unwrap_or(0) as usize;
        let layout_b = safe_read_u32(menu + 0x70).unwrap_or(0) as usize;
        if layout_a >= 0x10000 {
            let layout: MenuLayoutItemFn = std::mem::transmute(VA_MENU_LAYOUT_ITEM);
            layout(menu, 0, layout_a, layout_b);
        }
        let refresh: MenuRefreshItemFn = std::mem::transmute(VA_MENU_REFRESH_ITEM);
        refresh(menu, 0, row);
    }
}

/// Called every time the menu positions a window: swaps the RACE LENGTH row to match the selected RACE MOD.
unsafe fn update_mode_rows(menu: usize) {
    if menu == 0 || menu != RL_MENU.load(Ordering::Relaxed) {
        return;
    }
    update_type_row(menu);
    update_opp_row(menu);
    let row = RL_ROW.load(Ordering::Relaxed);
    let val = RL_VAL.load(Ordering::Relaxed);
    if row < 0x10000 || val < 0x10000 {
        return;
    }
    // The menu object may have been destroyed and rebuilt: the row must still be one of its items.
    let n_items = (safe_read_u32(menu + 0x18).unwrap_or(0) as usize).min(20);
    let still_there = (0..n_items).any(|i| safe_read_u32(menu + 0x1C + i * 4).map(|v| v as usize) == Some(row));
    if !still_there
        || IsBadReadPtr(row as *const c_void, 0x20) != 0
        || IsBadReadPtr(val as *const c_void, 0x38) != 0
        || safe_read_u32(row) != Some(1)
    {
        RL_MENU.store(0, Ordering::Relaxed);
        return;
    }
    if RL_ORIG_COUNT.load(Ordering::Relaxed) == 0 {
        // First poll after the menu was built: the engine has filled in the stock option list by now.
        let cnt = *((val + 0x2C) as *const i32);
        let opts = *((val + 0x30) as *const usize);
        if cnt <= 0 || opts < 0x10000 {
            return;
        }
        RL_ORIG_COUNT.store(cnt, Ordering::Relaxed);
        RL_ORIG_OPTS.store(opts, Ordering::Relaxed);
        RL_ORIG_LABEL.store(*((row + 4) as *const usize), Ordering::Relaxed);
        RL_ORIG_HELP.store(*((row + 0x14) as *const usize), Ordering::Relaxed);
        RL_STOCK_IDX.store(*((val + 0x28) as *const i32), Ordering::Relaxed);
    }
    let want_elim = IN_GAME_RACE_MOD.load(Ordering::Relaxed) == 2;
    let applied = RL_APPLIED.load(Ordering::Relaxed);
    let refresh: MenuRefreshItemFn = std::mem::transmute(VA_MENU_REFRESH_ITEM);
    if want_elim && !applied {
        init_static_option_tables();
        RL_STOCK_IDX.store(*((val + 0x28) as *const i32), Ordering::Relaxed);
        *((row + 4) as *mut usize) = LBL_ELIM_TIME.as_ptr() as usize;
        *((row + 0x14) as *mut usize) = HLP_ELIM_TIME.as_ptr() as usize;
        *((val + 0x2C) as *mut i32) = ELIM_SECONDS.len() as i32;
        *((val + 0x30) as *mut usize) = ptr::addr_of!(OPTS_ELIM_TIME) as usize;
        *((val + 0x28) as *mut i32) = IN_GAME_ELIM_TIME.load(Ordering::Relaxed).clamp(0, ELIM_SECONDS.len() as i32 - 1);
        RL_APPLIED.store(true, Ordering::Relaxed);
        refresh(menu, 0, row);
    } else if !want_elim && applied {
        let stock = RL_STOCK_IDX.load(Ordering::Relaxed);
        *((row + 4) as *mut usize) = RL_ORIG_LABEL.load(Ordering::Relaxed);
        *((row + 0x14) as *mut usize) = RL_ORIG_HELP.load(Ordering::Relaxed);
        *((val + 0x2C) as *mut i32) = RL_ORIG_COUNT.load(Ordering::Relaxed);
        *((val + 0x30) as *mut usize) = RL_ORIG_OPTS.load(Ordering::Relaxed);
        *((val + 0x28) as *mut i32) = stock;
        restore_setup_race_length(stock);
        RL_APPLIED.store(false, Ordering::Relaxed);
        refresh(menu, 0, row);
    } else if applied {
        let idx = *((val + 0x28) as *const i32);
        if (0..ELIM_SECONDS.len() as i32).contains(&idx) && idx != IN_GAME_ELIM_TIME.load(Ordering::Relaxed) {
            IN_GAME_ELIM_TIME.store(idx, Ordering::Relaxed);
            save_mod_ini();
        }
        restore_setup_race_length(RL_STOCK_IDX.load(Ordering::Relaxed));
    }
}

unsafe fn sync_race_minimap_dots(race: usize, want_rev: bool) {
    if !want_rev || race < 0x10000 {
        return;
    }
    if LAST_DOTS_FLIPPED_RACE.load(Ordering::Relaxed) == race {
        return;
    }
    let Some(cp_mgr) = safe_read_u32(race + 0x6FC) else { return };
    if cp_mgr < 0x10000 {
        return;
    }
    let Some(num_cp_u32) = safe_read_u32(cp_mgr as usize + 0x1C) else { return };
    let num_cp = num_cp_u32 as usize;
    if !(3..=32).contains(&num_cp) {
        return;
    }
    // Reverse red minimap checkpoint dots[1..=num_cp-2] for all 3 minimap sizes (S @ +0x994, M @ +0xA94, L @ +0xB94).
    // NOTE: num_cp includes the trailing bonus checkpoint (e.g. checkpoint10P), so valid nonzero dots are 1..=num_cp-2!
    if num_cp < 4 {
        return;
    }
    let n_dots = num_cp - 2;
    for s in 0..3usize {
        let base = race + 0x994 + s * 0x100;
        if IsBadReadPtr(base as *const c_void, num_cp * 8) != 0 {
            continue;
        }
        let ptr = base as *mut u64;
        for i in 0..(n_dots / 2) {
            let a = 1 + i;
            let b = n_dots - i;
            let va = *ptr.add(a);
            let vb = *ptr.add(b);
            *ptr.add(a) = vb;
            *ptr.add(b) = va;
        }
    }
    LAST_DOTS_FLIPPED_RACE.store(race, Ordering::Relaxed);
    log_debug(&format!(
        "[BSR Mod] Reversed {} minimap red dots (1..={}) for Race=0x{:08X} (num_cp={})",
        n_dots, n_dots, race, num_cp
    ));
}

type CreateFileAFn = unsafe extern "system" fn(
    *const c_char, u32, u32, *mut c_void, u32, u32, *mut c_void
) -> *mut c_void;

unsafe extern "system" fn hook_create_file_a(
    lp_file_name: *const c_char,
    access: u32,
    share: u32,
    sec: *mut c_void,
    disp: u32,
    flags: u32,
    tmpl: *mut c_void,
) -> *mut c_void {
    let orig_fn: CreateFileAFn = std::mem::transmute(ORIG_CREATE_FILE_A.load(Ordering::Relaxed));
    if !lp_file_name.is_null() {
        if let Ok(path_str) = CStr::from_ptr(lp_file_name).to_str() {
            let low = path_str.to_ascii_lowercase();
            // 1. Track meta file (*_meta.fso) -> redirect to *_meta_rev.fso if REVERSE enabled
            if low.ends_with("_meta.fso") && !low.ends_with("_meta_rev.fso") {
                ensure_ini_loaded();
                sync_menu_spinner_values();
                // Always reset flipped-dots guard on every fresh track load (heap allocator may reuse Race* address!)
                LAST_DOTS_FLIPPED_RACE.store(0, Ordering::Relaxed);
                let want_rev = IN_GAME_REVERSE.load(Ordering::Relaxed) != 0;
                if want_rev {
                    let rev_path = format!("{}_meta_rev.fso", &path_str[..path_str.len() - 9]);
                    if let Ok(c_rev) = CString::new(rev_path.as_str()) {
                        if GetFileAttributesA(c_rev.as_ptr()) != INVALID_FILE_ATTRIBUTES {
                            log_debug(&format!("[BSR Mod] Reverse Track ON -> {}", rev_path));
                            return orig_fn(c_rev.as_ptr(), access, share, sec, disp, flags, tmpl);
                        }
                    }
                }
            }
            // 2. AI difficulty file (class_AI_<track>.bin) -> redirect to Data\AI_Presets\<tier>\class_AI_<track>.bin
            else if low.contains("class_ai_") && low.ends_with(".bin") && !low.contains("ai_presets") {
                ensure_ini_loaded();
                sync_menu_spinner_values();
                let slot_idx = IN_GAME_AI_TIER.load(Ordering::Relaxed).clamp(0, 4) as usize;
                let tier_dir = AI_TIER_DIRS[ai_preset_index(slot_idx)];
                if let Some(fname) = path_str.rsplit(['\\', '/']).next() {
                    let ai_path = format!("Data\\AI_Presets\\{}\\{}", tier_dir, fname);
                    if let Ok(c_ai) = CString::new(ai_path.as_str()) {
                        if GetFileAttributesA(c_ai.as_ptr()) != INVALID_FILE_ATTRIBUTES {
                            log_debug(&format!("[BSR Mod] AI Preset ({}) -> {}", tier_dir, ai_path));
                            return orig_fn(c_ai.as_ptr(), access, share, sec, disp, flags, tmpl);
                        }
                    }
                }
            }
        }
    }
    orig_fn(lp_file_name, access, share, sec, disp, flags, tmpl)
}

type MenuAddItemFn = unsafe extern "fastcall" fn(usize, usize, u32, *const c_char, u32, u32, *const c_char) -> u8;
type MenuGetItemFn = unsafe extern "fastcall" fn(usize, usize, u32, u32) -> usize;

unsafe fn add_spinner_row(
    menu: usize,
    id: u32,
    label: &'static [u8],
    help: &'static [u8],
    opts: *const *const c_char,
    opt_count: i32,
    initial_val: i32,
) -> usize {
    let add_fn: MenuAddItemFn = std::mem::transmute(VA_MENU_ADD_ITEM);
    let get_fn: MenuGetItemFn = std::mem::transmute(VA_MENU_GET_ITEM);
    let before = *((menu + 0x18) as *const u32);
    add_fn(
        menu,
        0,
        id,
        label.as_ptr() as *const c_char,
        0x0007_0000,
        3, // list spinner
        help.as_ptr() as *const c_char,
    );
    let count = *((menu + 0x18) as *const u32);
    if count == 0 || count <= before {
        // Menu::AddItem refuses new rows once the menu is full (engine limit of 20 items): never touch an existing row.
        log_debug(&format!("[BSR Mod] Menu full: could not add spinner id={} (items before={} after={})", id, before, count));
        return 0;
    }
    let item = get_fn(menu, 0, count - 1, 0);
    if item != 0 {
        *((item + 0x28) as *mut i32) = initial_val.clamp(0, opt_count - 1);
        *((item + 0x2C) as *mut i32) = opt_count;
        *((item + 0x34) as *mut u8) = 1; // wrap around
        *((item + 0x30) as *mut usize) = opts as usize;
    }
    item
}

unsafe fn init_static_option_tables() {
    OPTS_DIRECTION = [OPT_DIR_0.as_ptr() as *const c_char, OPT_DIR_1.as_ptr() as *const c_char];
    OPTS_AI_SKILL = [
        OPT_AI_0.as_ptr() as *const c_char,
        OPT_AI_1.as_ptr() as *const c_char,
        OPT_AI_2.as_ptr() as *const c_char,
        OPT_AI_3.as_ptr() as *const c_char,
        OPT_AI_4.as_ptr() as *const c_char,
    ];
    OPTS_START_POS = [
        OPT_SP_0.as_ptr() as *const c_char,
        OPT_SP_1.as_ptr() as *const c_char,
        OPT_SP_2.as_ptr() as *const c_char,
        OPT_SP_3.as_ptr() as *const c_char,
    ];
    OPTS_RACE_MOD = [
        OPT_RM_0.as_ptr() as *const c_char,
        OPT_RM_1.as_ptr() as *const c_char,
        OPT_RM_2.as_ptr() as *const c_char,
        OPT_RM_3.as_ptr() as *const c_char,
        OPT_RM_4.as_ptr() as *const c_char,
    ];
    OPTS_CLASS_COUNT = [
        OPT_CC_0.as_ptr() as *const c_char,
        OPT_CC_1.as_ptr() as *const c_char,
        OPT_CC_2.as_ptr() as *const c_char,
        OPT_CC_3.as_ptr() as *const c_char,
        OPT_CC_4.as_ptr() as *const c_char,
        OPT_CC_5.as_ptr() as *const c_char,
        OPT_CC_6.as_ptr() as *const c_char,
        OPT_CC_7.as_ptr() as *const c_char,
        OPT_CC_8.as_ptr() as *const c_char,
        OPT_CC_9.as_ptr() as *const c_char,
        OPT_CC_10.as_ptr() as *const c_char,
        OPT_CC_11.as_ptr() as *const c_char,
    ];
    OPTS_TEAM_COUNT = [
        OPT_TC_0.as_ptr() as *const c_char,
        OPT_TC_1.as_ptr() as *const c_char,
        OPT_TC_2.as_ptr() as *const c_char,
        OPT_TC_3.as_ptr() as *const c_char,
        OPT_TC_4.as_ptr() as *const c_char,
        OPT_TC_5.as_ptr() as *const c_char,
        OPT_TC_6.as_ptr() as *const c_char,
    ];
    OPTS_GHOST = [OPT_GH_0.as_ptr() as *const c_char, OPT_GH_1.as_ptr() as *const c_char];
    OPTS_ELIM_TIME = [
        OPT_ET_0.as_ptr() as *const c_char,
        OPT_ET_1.as_ptr() as *const c_char,
        OPT_ET_2.as_ptr() as *const c_char,
        OPT_ET_3.as_ptr() as *const c_char,
        OPT_ET_4.as_ptr() as *const c_char,
        OPT_ET_5.as_ptr() as *const c_char,
    ];
    OPTS_UI_SCALE = [
        OPT_SC_0.as_ptr() as *const c_char,
        OPT_SC_1.as_ptr() as *const c_char,
        OPT_SC_2.as_ptr() as *const c_char,
        OPT_SC_3.as_ptr() as *const c_char,
        OPT_SC_4.as_ptr() as *const c_char,
    ];
    OPTS_UI_FILTER = [
        OPT_UF_0.as_ptr() as *const c_char,
        OPT_UF_1.as_ptr() as *const c_char,
    ];
}

// OPTIONS -> DISPLAY: inject UI SCALE & UI FILTER (Sharp/Smooth)
unsafe extern "fastcall" fn hook_disp_spacer(
    menu: usize,
    _edx: usize,
    id: u32,
    label: *const c_char,
    flags: u32,
    item_type: u32,
    help: *const c_char,
) -> u8 {
    ensure_ini_loaded();
    init_static_option_tables();
    let sc = IN_GAME_UI_SCALE_IDX.load(Ordering::Relaxed);
    let uf = IN_GAME_UI_FILTER.load(Ordering::Relaxed);

    let it_sc = add_spinner_row(menu, 202, LBL_UI_SCALE, HLP_UI_SCALE, ptr::addr_of!(OPTS_UI_SCALE) as *const *const c_char, 5, sc);
    let it_uf = add_spinner_row(menu, 204, LBL_UI_FILTER, HLP_UI_FILTER, ptr::addr_of!(OPTS_UI_FILTER) as *const *const c_char, 2, uf);
    DISP_ITEM_SCALE.store(it_sc, Ordering::Relaxed);
    DISP_ITEM_FILTER.store(it_uf, Ordering::Relaxed);
    log_debug("[BSR Mod] Injected OPTIONS -> DISPLAY items: UI SCALE, UI FILTER");

    let add_fn: MenuAddItemFn = std::mem::transmute(VA_MENU_ADD_ITEM);
    add_fn(menu, 0, id, label, flags, item_type, help)
}

// Single Race: insert DIRECTION right below TRACK (before RACE LENGTH)
unsafe extern "fastcall" fn hook_sr_after_track(
    menu: usize,
    _edx: usize,
    id: u32,
    label: *const c_char,
    flags: u32,
    item_type: u32,
    help: *const c_char,
) -> u8 {
    ensure_ini_loaded();
    init_static_option_tables();
    let rev = IN_GAME_REVERSE.load(Ordering::Relaxed);
    let it_rev = add_spinner_row(menu, 200, LBL_DIRECTION, HLP_DIRECTION, ptr::addr_of!(OPTS_DIRECTION) as *const *const c_char, 2, rev);
    SR_ITEM_REVERSE.store(it_rev, Ordering::Relaxed);

    // RACE MODE sits right under DIRECTION (above RACE LENGTH, which it may replace with ELIM TIME).
    let rm = race_mod_spinner_index(IN_GAME_RACE_MOD.load(Ordering::Relaxed));
    let it_rm = add_spinner_row(menu, 206, LBL_RACE_MOD, HLP_RACE_MOD, ptr::addr_of!(OPTS_RACE_MOD) as *const *const c_char, RACE_MOD_VALUES.len() as i32, rm);
    SR_ITEM_RACE_MOD.store(it_rm, Ordering::Relaxed);

    // The call being replaced adds the stock RACE LENGTH row (id 1): remember it so ELIMINATOR can turn it into ELIM TIME.
    let add_fn: MenuAddItemFn = std::mem::transmute(VA_MENU_ADD_ITEM);
    let ret = add_fn(menu, 0, id, label, flags, item_type, help);
    if id == 1 {
        capture_race_length_row(menu);
    }
    ret
}

// Single Race: insert AI SKILL + START POS + GHOST MODE right below OPPONENTS (before WEATHER); RACE MODE goes under DIRECTION
unsafe extern "fastcall" fn hook_sr_after_opp(
    menu: usize,
    _edx: usize,
    id: u32,
    label: *const c_char,
    flags: u32,
    item_type: u32,
    help: *const c_char,
) -> u8 {
    ensure_ini_loaded();
    init_static_option_tables();
    let ai = IN_GAME_AI_TIER.load(Ordering::Relaxed);
    let sp = IN_GAME_START_POS.load(Ordering::Relaxed);
    let gh = IN_GAME_GHOST.load(Ordering::Relaxed);
    let it_ai = add_spinner_row(menu, 201, LBL_AI_SKILL, HLP_AI_SKILL, ptr::addr_of!(OPTS_AI_SKILL) as *const *const c_char, 5, ai);
    let it_sp = add_spinner_row(menu, 203, LBL_START_POS, HLP_START_POS, ptr::addr_of!(OPTS_START_POS) as *const *const c_char, 4, sp);
    let it_gh = add_spinner_row(menu, 207, LBL_GHOST, HLP_GHOST, ptr::addr_of!(OPTS_GHOST) as *const *const c_char, 2, gh);
    SR_ITEM_AI.store(it_ai, Ordering::Relaxed);
    SR_ITEM_START_POS.store(it_sp, Ordering::Relaxed);
    SR_ITEM_GHOST.store(it_gh, Ordering::Relaxed);
    log_debug(&format!(
        "[BSR Mod] Injected QUICK RACE items: AI SKILL, START POS, GHOST MODE (ghost row {}); race mode row {} (under DIRECTION)",
        if it_gh != 0 { "ok" } else { "MISSING" },
        if SR_ITEM_RACE_MOD.load(Ordering::Relaxed) != 0 { "ok" } else { "MISSING" }
    ));

    let add_fn: MenuAddItemFn = std::mem::transmute(VA_MENU_ADD_ITEM);
    add_fn(menu, 0, id, label, flags, item_type, help)
}

// Time Trial: insert DIRECTION right below TRACK
unsafe extern "fastcall" fn hook_tt_after_track(
    menu: usize,
    _edx: usize,
    id: u32,
    label: *const c_char,
    flags: u32,
    item_type: u32,
    help: *const c_char,
) -> u8 {
    ensure_ini_loaded();
    init_static_option_tables();
    let rev = IN_GAME_REVERSE.load(Ordering::Relaxed);
    let it_rev = add_spinner_row(menu, 200, LBL_DIRECTION, HLP_DIRECTION, ptr::addr_of!(OPTS_DIRECTION) as *const *const c_char, 2, rev);
    TT_ITEM_REVERSE.store(it_rev, Ordering::Relaxed);

    let add_fn: MenuAddItemFn = std::mem::transmute(VA_MENU_ADD_ITEM);
    add_fn(menu, 0, id, label, flags, item_type, help)
}

// --- Starting Grid Position Selector (BACK / MIDDLE / FRONT / RANDOM, auto-clamped to actual car count!) ---

type RaceAddCarFn = unsafe extern "fastcall" fn(usize, usize, usize, usize) -> u8;

unsafe extern "fastcall" fn hook_qr_queue_ai(
    race: usize,
    _edx: usize,
    player: usize,
    mode: usize,
) -> u8 {
    let q_lock = SPAWN_QUEUE.get_or_init(|| Mutex::new(Vec::with_capacity(32)));
    if let Ok(mut q) = q_lock.lock() {
        // Clear any leftover entries from a previous race object
        if q.first().map(|e| e.0 != race).unwrap_or(false) {
            q.clear();
        }
        q.push((race, player, mode));
    }
    1
}

// --- Driver pool helpers (full grid in CUP RACE, CLASS and TEAMS modes) ---
//
// The opponent selection (0x439B20) skips pool records whose flag (`rec+0`) is 0, and in CUP RACE it only accepts
// drivers of the player's class. Every `class_AI_*.bin` holds 24 drivers per class (one of them disabled in class 2),
// so a 30-opponent CUP race ended with at most 24 of them. The helpers below work on the in-memory pool only: they
// append copies of existing drivers (unique name "<name> 2", id >= POOL_COPY_ID_BASE so the copies are recognised and
// dropped before the next race, the game reloads the pool from the .bin at every race start) and let the CLASS and
// TEAMS modes switch records on/off through the flag.

pub(crate) struct PoolRef {
    pub(crate) base: usize,
    pub(crate) count: usize,
}

/// Validates the driver pool of `GameApp` and drops runtime copies left over from the previous race.
pub(crate) unsafe fn pool_open(app: usize) -> Option<PoolRef> {
    let base = app + POOL_BASE_OFF;
    if IsBadReadPtr(base as *const c_void, POOL_CAPACITY * POOL_REC_SIZE) != 0 {
        return None;
    }
    let mut count = safe_read_u32(app + POOL_COUNT_OFF)? as usize;
    if count > POOL_CAPACITY {
        return None;
    }
    while count > 0 && *((base + (count - 1) * POOL_REC_SIZE + 4) as *const u32) >= POOL_COPY_ID_BASE {
        count -= 1;
    }
    *((app + POOL_COUNT_OFF) as *mut u32) = count as u32;
    Some(PoolRef { base, count })
}

impl PoolRef {
    pub(crate) fn rec(&self, i: usize) -> usize {
        self.base + i * POOL_REC_SIZE
    }

    /// Indices of the enabled records (flag != 0) of AI class `cls`.
    pub(crate) unsafe fn enabled_of(&self, cls: i32) -> Vec<usize> {
        let mut v = Vec::new();
        for i in 0..self.count {
            let rec = self.rec(i);
            if *(rec as *const u8) != 0 && *((rec + 0x20) as *const i32) == cls {
                v.push(i);
            }
        }
        v
    }

    /// Appends `add` copies of the enabled drivers of class `cls` (round robin, capped by the pool capacity).
    /// Returns how many copies were added.
    pub(crate) unsafe fn add_copies(&mut self, app: usize, cls: i32, add: usize) -> usize {
        let src = self.enabled_of(cls);
        let have = src.len();
        if have == 0 || add == 0 {
            return 0;
        }
        let add = add.min(POOL_CAPACITY - self.count);
        for k in 0..add {
            let s = self.rec(src[k % have]);
            let d_index = self.count + k;
            let d = self.rec(d_index);
            std::ptr::copy_nonoverlapping(s as *const u8, d as *mut u8, POOL_REC_SIZE);
            *((d + 4) as *mut u32) = POOL_COPY_ID_BASE + d_index as u32;
            // Unique name: "<name> <n>" with n = 2, 3, ... (the n-th appearance of that driver), at most 15 chars.
            let name_ptr = (s + 8) as *const u8;
            let mut name: Vec<u8> = Vec::with_capacity(POOL_NAME_FIELD);
            for j in 0..POOL_NAME_FIELD {
                let b = *name_ptr.add(j);
                if b == 0 {
                    break;
                }
                name.push(b);
            }
            let suffix = format!(" {}", k / have + 2);
            let keep = CAR_NAME_MAX.saturating_sub(suffix.len()).min(name.len());
            name.truncate(keep);
            name.extend_from_slice(suffix.as_bytes());
            let out = (d + 8) as *mut u8;
            for j in 0..POOL_NAME_FIELD {
                *out.add(j) = if j < name.len() { name[j] } else { 0 };
            }
        }
        self.count += add;
        *((app + POOL_COUNT_OFF) as *mut u32) = self.count as u32;
        add
    }
}

/// AI class id of the human player's class, mapped like the engine does at 0x439B20 (classes >= 10 go through
/// `[[GameApp + class*4 + 0x20] + 0x96C]`).
pub(crate) unsafe fn map_player_class(app: usize, player_cls: u32) -> Option<i32> {
    if player_cls < 10 {
        return Some(player_cls as i32);
    }
    let cobj = safe_read_u32(app + player_cls as usize * 4 + 0x20)?;
    let mapped = safe_read_u32(cobj as usize + 0x96C)?;
    Some(mapped as i32)
}

/// Fields of the race setup (`[GameApp+0x2F394]`) that the opponent selection reads.
pub(crate) struct SetupInfo {
    pub(crate) setup: usize,
    pub(crate) n_opp: u32,
    pub(crate) race_type: u32,
    pub(crate) player_cls: u32,
    pub(crate) skill: u32,
}

pub(crate) unsafe fn read_setup(app: usize) -> Option<SetupInfo> {
    let setup = safe_read_u32(app + 0x2F394)? as usize;
    Some(SetupInfo {
        setup,
        n_opp: safe_read_u32(setup + 0x110)?,
        race_type: safe_read_u32(setup + 0x114)?,
        player_cls: safe_read_u32(setup + 0x24)?,
        skill: safe_read_u32(setup + 0x108)?,
    })
}

/// Values a mode temporarily overrides in the setup while the opponents are selected.
pub(crate) struct SetupRestore {
    pub(crate) setup: usize,
    pub(crate) race_type: u32,
    pub(crate) n_opp: u32,
    /// The player's class field when a mode replaced it for the selection (CLASS, see `classes::prepare`).
    pub(crate) player_cls: Option<u32>,
}

impl SetupRestore {
    pub(crate) unsafe fn apply(&self) {
        if IsBadReadPtr((self.setup + 0x110) as *const c_void, 8) == 0 {
            *((self.setup + 0x110) as *mut u32) = self.n_opp;
            *((self.setup + 0x114) as *mut u32) = self.race_type;
        }
        if let Some(c) = self.player_cls {
            if IsBadReadPtr((self.setup + 0x24) as *const c_void, 4) == 0 {
                *((self.setup + 0x24) as *mut u32) = c;
            }
        }
    }
}

/// (CpEntry, Player) pairs in the order of `[CheckpointMgr+0x14]` (the order the minimap arrows are drawn in).
/// Invalid slots give `(0, 0)` so the indices stay aligned.
pub(crate) unsafe fn cp_roster(cp_mgr: usize) -> Vec<(usize, usize)> {
    let mut v = Vec::new();
    if cp_mgr < 0x10000 {
        return v;
    }
    let count = (safe_read_u32(cp_mgr + 0x0C).unwrap_or(0) as usize).min(36);
    let Some(arr) = safe_read_u32(cp_mgr + 0x14).map(|a| a as usize) else { return v };
    if arr < 0x10000 {
        return v;
    }
    for i in 0..count {
        let mut item = (0usize, 0usize);
        if let Some(entry) = safe_read_u32(arr + i * 4).map(|e| e as usize) {
            if entry >= 0x10000 && IsBadReadPtr(entry as *const c_void, 0xB0) == 0 {
                if let Some(car) = safe_read_u32(entry).map(|c| c as usize) {
                    if car >= 0x10000 {
                        if let Some(pl) = safe_read_u32(car + 0x0C).map(|p| p as usize) {
                            if pl >= 0x10000 {
                                item = (entry, pl);
                            }
                        }
                    }
                }
            }
        }
        v.push(item);
    }
    v
}

/// STANDARD / ELIMINATOR / SECTORS: in CUP RACE top the player's class up to the number of opponents.
unsafe fn top_up_driver_pool(app: usize) {
    let Some(si) = read_setup(app) else { return };
    let Some(mut pool) = pool_open(app) else { return };
    let need = si.n_opp as usize;
    if si.race_type != 0 {
        // OPEN RACE: classes 0..9 with up to 30 drivers per class already cover 30 opponents.
        log_debug(&format!(
            "[BSR Mod] Driver pool: OPEN RACE, opponents={}, pool={} records (no top-up needed)",
            need, pool.count
        ));
        return;
    }
    let Some(cls) = map_player_class(app, si.player_cls) else { return };
    let have = pool.enabled_of(cls).len();
    if have == 0 || have >= need {
        log_debug(&format!(
            "[BSR Mod] Driver pool: CUP RACE class {}, opponents={}, class drivers={}, pool={} records (no top-up)",
            cls, need, have, pool.count
        ));
        return;
    }
    let before = pool.count;
    let added = pool.add_copies(app, cls, need - have);
    log_debug(&format!(
        "[BSR Mod] Driver pool: CUP RACE class {}, opponents={}, class drivers={} -> added {} copies, pool {} -> {} records{}",
        cls,
        need,
        have,
        added,
        before,
        pool.count,
        if added < need - have { " (pool capacity reached)" } else { "" }
    ));
}

type SelectOppFn = unsafe extern "fastcall" fn(usize, usize, usize, usize);

unsafe extern "fastcall" fn hook_select_opponents(app: usize, _edx: usize, a1: usize, a2: usize) {
    let mode = IN_GAME_RACE_MOD.load(Ordering::Relaxed);
    let mut restore: Option<SetupRestore> = None;
    if mode == classes::MODE_CLASS {
        restore = classes::prepare(app);
    } else if mode == teams::MODE_TEAMS {
        restore = teams::prepare(app);
    }
    if restore.is_none() {
        top_up_driver_pool(app);
    }
    let orig: SelectOppFn = std::mem::transmute(VA_SELECT_OPP);
    orig(app, 0, a1, a2);
    if let Some(r) = restore {
        r.apply();
    }
}

/// Hook on the single `GameApp::ShowRaceResults` call of `Race::Update` (0x453D77): TEAMS regroups the classification
/// just before the results table is built.
unsafe extern "fastcall" fn hook_show_results(app: usize, _edx: usize) {
    if teams::active() {
        teams::on_show_results();
    }
    let orig: AppShowResultsFn = std::mem::transmute(VA_APP_SHOW_RACE_RESULTS);
    orig(app, 0);
}

unsafe fn resolve_player_phys(player_obj: usize) -> usize {
    if player_obj < 0x10000 {
        return 0;
    }
    // [Player + 0x34] -> Car*, [Car + 0xC8] -> CarPhysics* (matches [0x00516178] during bamms_CallModel!)
    for car_off in [0x34usize, 0x00usize] {
        if let Some(car) = safe_read_u32(player_obj + car_off) {
            if car >= 0x10000 {
                if let Some(phys) = safe_read_u32(car as usize + 0xC8) {
                    if phys >= 0x10000 {
                        return phys as usize;
                    }
                }
            }
        }
    }
    0
}

type CpUpdatePosFn = unsafe extern "fastcall" fn(usize, usize, f32);
type CollRemoveBodyFn = unsafe extern "fastcall" fn(usize, usize, usize);
type CollAddBodyFn = unsafe extern "fastcall" fn(usize, usize, usize) -> u8;
type CarSetPhysEnabledFn = unsafe extern "fastcall" fn(usize, usize, u32);
type CarSyncVisualsFn = unsafe extern "fastcall" fn(usize, usize, f32);
type CarVoidFn = unsafe extern "fastcall" fn(usize, usize);
type CarPhysSetTransformFn = unsafe extern "fastcall" fn(usize, usize, *const [f32; 3], *const [f32; 9]);
type PlayerSetFinishedFn = unsafe extern "fastcall" fn(usize, usize);
type AppShowResultsFn = unsafe extern "fastcall" fn(usize, usize);
type AppTriggerEventFn = unsafe extern "fastcall" fn(usize, usize, u32, usize, u32);
type HudDrawFn = unsafe extern "fastcall" fn(usize, usize, usize, usize);

fn play_beep_async(freq: u32, dur: u32) {
    thread::spawn(move || unsafe {
        Beep(freq, dur);
    });
}

/// Park & freeze an eliminated AI car far underground so its 3D body, wheels, shadow & minimap icon all vanish!
unsafe fn park_car_underground(car: usize) {
    if car < 0x10000 {
        return;
    }
    let phys = safe_read_u32(car + 0xC8).unwrap_or(0) as usize;
    if phys >= 0x10000 {
        if let Some(vt) = safe_read_u32(phys) {
            if vt >= 0x10000 {
                // 1. Set CarPhysics target transform (+0x39C/+0x3A8) far off-map
                let set_xf: CarPhysSetTransformFn = std::mem::transmute(*((vt as usize + 0x68) as *const usize));
                let park_pos: [f32; 3] = [-5000.0, -200.0, -5000.0];
                let id_rot: [f32; 9] = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0];
                set_xf(phys, 0, &park_pos, &id_rot);
            }
        }
    }
    // 2. Call native Car::ResetToTransform (0x00404710 — exact function used by Podium @ 0x45735D!):
    //    Re-initializes internal bamms state (vtable+0x60) to (-5000,-200,-5000) with zero velocity,
    //    updates [Car+0xE0..0xE8] (minimap GetPos), and syncs all 6 3D nodes (+0x1C, +0x20..+0x2C, +0x40)
    //    at their real world-position offset (+0x58..+0x60)!
    let reset_xf: CarSetPhysEnabledFn = std::mem::transmute(VA_CAR_RESET_TO_TRANSFORM);
    reset_xf(car, 0, 0);

    let hide_car: CarVoidFn = std::mem::transmute(VA_CAR_HIDE);
    hide_car(car, 0);
}

/// Keep an eliminated AI car frozen underground (prevents gravity free-fall & keeps 3D mesh + minimap hidden)
unsafe fn enforce_hidden_car_visuals(car: usize) {
    park_car_underground(car);
}

/// Hide an eliminated AI car off-track without destroying its 3D model / Car object,
/// so it vanishes from track, collisions, audio & minimap while staying intact for RACE RESULTS & 3D PODIUM!
unsafe fn hide_eliminated_car(race: usize, car: usize) {
    if car < 0x10000 {
        return;
    }
    let phys = safe_read_u32(car + 0xC8).unwrap_or(0) as usize;
    // 1. Remove from CollisionWorld so live cars can never hit it
    if phys >= 0x10000 && race >= 0x10000 {
        if let Some(cw) = safe_read_u32(race + 0x664) {
            if cw >= 0x10000 {
                let rem_body: CollRemoveBodyFn = std::mem::transmute(VA_COLL_REMOVE_BODY);
                rem_body(cw as usize, 0, phys);
            }
        }
    }
    // 2. Teleport & re-init bamms + all 6 3D mesh nodes underground, and stop engine audio!
    park_car_underground(car);
    let stop_audio: CarVoidFn = std::mem::transmute(VA_CAR_STOP_AUDIO);
    stop_audio(car, 0);
}

/// True if `phys` is already registered in CollisionWorld's body array
/// (`[cw + 8]` = body count, `[cw + 0xC + i*4]` = `CarPhysics*` — see CollisionWorld::AddBody @ 0x482A73).
unsafe fn coll_world_has_body(cw: usize, phys: usize) -> bool {
    let Some(count) = safe_read_u32(cw + 0x08) else { return false };
    for i in 0..(count as usize).min(0x28) {
        if safe_read_u32(cw + 0x0C + i * 4) == Some(phys as u32) {
            return true;
        }
    }
    false
}

/// Undo `hide_eliminated_car` after a mid-race Restart: the engine repositions every car on the grid itself,
/// but it never calls CollisionWorld::AddBody again (only Race::AddPlayer does), so without this the car stays
/// frozen on the grid, because CollisionWorld::Step (0x482B68) integrates only bodies listed in its array.
unsafe fn restore_eliminated_car(race: usize, car: usize) {
    if car < 0x10000 {
        return;
    }
    let phys = safe_read_u32(car + 0xC8).unwrap_or(0) as usize;
    if phys >= 0x10000 && race >= 0x10000 {
        if let Some(cw_u32) = safe_read_u32(race + 0x664) {
            let cw = cw_u32 as usize;
            if cw >= 0x10000 && !coll_world_has_body(cw, phys) {
                let add_body: CollAddBodyFn = std::mem::transmute(VA_COLL_ADD_BODY);
                let ok = add_body(cw, 0, phys);
                log_debug(&format!(
                    "[Eliminator] Restart: re-added car 0x{:08X} phys=0x{:08X} to CollisionWorld (ok={})",
                    car, phys, ok
                ));
            }
        }
    }
    let show_car: CarVoidFn = std::mem::transmute(VA_CAR_SHOW);
    show_car(car, 0);
}

/// Hook on Race::SetupPodium (0x00440CFC -> 0x00457210):
/// Restores 3D visibility of all hidden eliminated cars right before Podium places Top 3 on steps 1, 2, 3!
unsafe extern "fastcall" fn hook_setup_podium(race: usize, _edx: usize) {
    if teams::active() {
        teams::on_podium();
    }
    let mut to_show: Vec<usize> = Vec::new();
    if IN_GAME_RACE_MOD.load(Ordering::Relaxed) == 2 {
        let mut standings: Vec<(usize, u32, f32, u32)> = Vec::new();
        if let Some(lock) = ELIM_STATE.get() {
            if let Ok(mut st) = lock.lock() {
                st.podium_active = true;
                for &(_, car, _) in &st.eliminated_entries {
                    to_show.push(car);
                }
                standings = st.final_standings.clone();
            }
        }
        let show_car: CarVoidFn = std::mem::transmute(VA_CAR_SHOW);
        for &car in &to_show {
            if car >= 0x10000 {
                show_car(car, 0);
            }
        }
        if !standings.is_empty() {
            apply_final_standings(&standings);
        }
    }
    let orig: CarVoidFn = std::mem::transmute(VA_SETUP_PODIUM);
    orig(race, 0);
    // Immediately sync 3D body+wheels of restored podium cars from their new podium transforms!
    if !to_show.is_empty() {
        let sync_vis: CarSyncVisualsFn = std::mem::transmute(VA_CAR_SYNC_VISUALS);
        for car in to_show {
            if car >= 0x10000 {
                sync_vis(car, 0, 0.0);
            }
        }
    }
}

unsafe fn apply_final_standings(standings: &[(usize, u32, f32, u32)]) {
    for &(entry, pos, finish_time, laps) in standings {
        if entry >= 0x10000 && IsBadReadPtr(entry as *const c_void, 0xB0) == 0 {
            *((entry + 0x0C) as *mut f32) = finish_time;
            *((entry + 0x14) as *mut u32) = laps;
            *((entry + 0xA4) as *mut u32) = pos;
            *((entry + 0xA8) as *mut u8) = 1; // finished = true (required by PopulateRaceResults @ 0x43EBAD!)
        }
    }
}

/// Hook on CheckpointMgr::UpdatePositions (0x00453ED8 -> 0x0044FF30):
/// Keeps eliminated cars locked at bottom positions (active+1..total) during the race,
/// and locks exact final standings once Eliminator finishes so neither RACE RESULTS nor PODIUM ever reshuffles!
unsafe extern "fastcall" fn hook_cp_update_pos(cp_mgr: usize, _edx: usize, dt: f32) {
    let orig: CpUpdatePosFn = std::mem::transmute(VA_CP_UPDATE_POS);
    orig(cp_mgr, 0, dt);

    if sectors::active() {
        sectors::after_update_positions(cp_mgr);
        return;
    }
    if classes::active() {
        classes::after_update_positions(cp_mgr);
        return;
    }
    if teams::active() {
        teams::after_update_positions(cp_mgr);
        return;
    }
    if IN_GAME_RACE_MOD.load(Ordering::Relaxed) != 2 || cp_mgr < 0x10000 {
        return;
    }
    let Some(lock) = ELIM_STATE.get() else { return };
    let Ok(st) = lock.lock() else { return };
    if st.race == 0 {
        return;
    }

    if !st.final_standings.is_empty() {
        apply_final_standings(&st.final_standings);
        return;
    }

    if st.eliminated_entries.is_empty() {
        return;
    }

    let cp_count = safe_read_u32(cp_mgr + 0x0C).unwrap_or(0).min(32) as usize;
    let Some(arr_u32) = safe_read_u32(cp_mgr + 0x14) else { return };
    if arr_u32 < 0x10000 || cp_count == 0 {
        return;
    }
    let mut alive: Vec<(usize, u32)> = Vec::with_capacity(cp_count);
    for i in 0..cp_count {
        if let Some(e_u32) = safe_read_u32(arr_u32 as usize + i * 4) {
            let e = e_u32 as usize;
            if e >= 0x10000 && !st.eliminated_entry_set.contains(&e) {
                let p = safe_read_u32(e + 0xA4).unwrap_or(99);
                alive.push((e, p));
            }
        }
    }
    alive.sort_by_key(|&(_, p)| p);
    for (idx, &(e, _)) in alive.iter().enumerate() {
        *((e + 0xA4) as *mut u32) = (idx + 1) as u32;
    }
    for &(e, _, locked_pos) in &st.eliminated_entries {
        if e >= 0x10000 && IsBadReadPtr(e as *const c_void, 0xB0) == 0 {
            *((e + 0xA4) as *mut u32) = locked_pos;
        }
    }
}

unsafe fn finish_eliminator_race_now(race: usize, p1_obj: usize, standings: &[(usize, u32, f32, u32)], player_won: bool) {
    if race < 0x10000 {
        return;
    }
    *((race + 0x910) as *mut u32) = 0;
    *((race + 0x90C) as *mut f32) = 0.0;

    // 1. Lock exact standings (pos 1..N, finished=1, times, laps) BEFORE ShowRaceResults & Podium!
    apply_final_standings(standings);

    // 2. Switch remaining cars to post-finish autopilot (0x4560C9)
    let set_fin: PlayerSetFinishedFn = std::mem::transmute(VA_PLAYER_SET_FINISHED);
    let num_cars = safe_read_u32(race + 0x930).unwrap_or(0).min(32) as usize;
    for i in 0..num_cars {
        if let Some(pl) = safe_read_u32(race + 0x1800 + i * 4) {
            if pl >= 0x10000 {
                set_fin(pl as usize, 0);
            }
        }
    }

    // 3. Transition Race into native RACE_STATE_FINISHED (6) and fire GameApp finish events
    *((race + 0x914) as *mut u32) = num_cars as u32;
    *((race + 0xCB5) as *mut u8) = 1;
    *((race + 0xCB6) as *mut u8) = 1;
    *((race + 0xCB7) as *mut u8) = 1;
    *((race + 0x904) as *mut u32) = 6;
    *((race + 0x908) as *mut u32) = 0;

    if let Some(app) = safe_read_u32(0x004E_827C) {
        if app >= 0x10000 {
            let trig: AppTriggerEventFn = std::mem::transmute(VA_APP_TRIGGER_EVENT);
            if player_won && p1_obj >= 0x10000 {
                trig(app as usize, 0, 12, p1_obj, 1); // Winner fanfare
            }
            trig(app as usize, 0, 9, 0, 0); // All cars finished event
            // Re-apply standings right before PopulateRaceResults just in case
            apply_final_standings(standings);
            let show_results: AppShowResultsFn = std::mem::transmute(VA_APP_SHOW_RACE_RESULTS);
            show_results(app as usize, 0);
        }
    }
}

unsafe fn read_player_name(player: usize) -> String {
    if player < 0x10000 || IsBadReadPtr((player + 0x11) as *const c_void, 24) != 0 {
        return "AI".to_string();
    }
    let bytes = std::slice::from_raw_parts((player + 0x11) as *const u8, 24);
    let len = bytes.iter().position(|&b| b == 0).unwrap_or(24);
    let s = std::str::from_utf8(&bytes[..len]).unwrap_or("AI").trim();
    if s.is_empty() { "AI".to_string() } else { s.to_ascii_uppercase() }
}

unsafe fn reset_eliminator(race: usize, total_cars: usize) {
    // Remove stock race duration cap in Eliminator mode so race lasts until Last Man Standing!
    if IN_GAME_RACE_MOD.load(Ordering::Relaxed) == 2 && race >= 0x10000 {
        *((race + 0x910) as *mut u32) = 999;
        *((race + 0x90C) as *mut f32) = 59940.0;
    }
    let lock = ELIM_STATE.get_or_init(|| Mutex::new(EliminatorState::default()));
    if let Ok(mut st) = lock.lock() {
        *st = EliminatorState {
            race,
            // First elimination one interval + 5 s after GO! (gives the pack time to spread), then every ELIM TIME seconds.
            next_elim_sec: elim_first(),
            banner_until_sec: 0.0,
            last_elapsed_sec: 0.0,
            go_logged: false,
            eliminated_entries: Vec::new(),
            eliminated_entry_set: HashSet::new(),
            final_standings: Vec::new(),
            eliminated_models: HashSet::new(),
            player_out: false,
            player_won: false,
            finish_triggered: false,
            podium_active: false,
            total_cars,
            active_cars: total_cars,
            last_banner: String::new(),
        };
    }
}

unsafe fn tick_eliminator_frame(race: usize) {
    if IN_GAME_RACE_MOD.load(Ordering::Relaxed) != 2 || race < 0x10000 {
        return;
    }

    let Some(cp_mgr_u32) = safe_read_u32(race + 0x6FC) else { return };
    if cp_mgr_u32 < 0x10000 {
        return;
    }
    let cp_mgr = cp_mgr_u32 as usize;
    let Some(elapsed) = safe_read_f32(cp_mgr + 0x04) else { return };
    if !elapsed.is_finite() {
        return;
    }
    let Some(cp_count_u32) = safe_read_u32(cp_mgr + 0x0C) else { return };
    let Some(entries_arr_u32) = safe_read_u32(cp_mgr + 0x14) else { return };
    let cp_count = (cp_count_u32 as usize).min(32);
    if entries_arr_u32 < 0x10000 || cp_count == 0 {
        return;
    }
    let p1_obj = PLAYER1_OBJ.load(Ordering::Relaxed);
    let p1_md = PLAYER1_MODEL_DATA.load(Ordering::Relaxed);

    let mut car_to_hide: usize = 0;
    let mut hidden_cars_now: Vec<usize> = Vec::new();
    let mut cars_to_restore: Vec<usize> = Vec::new();
    let mut trigger_finish_now = false;
    let mut won_flag = false;
    let mut race_done = false;
    let mut standings_snapshot: Vec<(usize, u32, f32, u32)> = Vec::new();
    {
        let lock = ELIM_STATE.get_or_init(|| Mutex::new(EliminatorState::default()));
        let Ok(mut st) = lock.lock() else { return };
        if st.race != race {
            return;
        }
        // Detect mid-race Restart (elapsed clock jumped back to 0)
        if elapsed + 1.0 < st.last_elapsed_sec {
            for &(_, car, _) in &st.eliminated_entries {
                cars_to_restore.push(car);
            }
            st.next_elim_sec = elim_first();
            st.banner_until_sec = 0.0;
            st.player_out = false;
            st.player_won = false;
            st.finish_triggered = false;
            st.podium_active = false;
            st.eliminated_entries.clear();
            st.eliminated_entry_set.clear();
            st.final_standings.clear();
            st.eliminated_models.clear();
            st.last_banner.clear();
            st.total_cars = cp_count;
            st.active_cars = cp_count;
            st.go_logged = false;
        }
        st.last_elapsed_sec = elapsed;
        let alive_now = cp_count.saturating_sub(st.eliminated_entries.len());
        st.active_cars = alive_now;
        if !st.podium_active {
            for &(_, car, _) in &st.eliminated_entries {
                hidden_cars_now.push(car);
            }
        }

        if elapsed >= 0.5 && !st.go_logged {
            st.go_logged = true;
            log_debug(&format!(
                "[Eliminator] Race GO! elapsed={:.2}s cars={} first_elim={:.1}s",
                elapsed, cp_count, st.next_elim_sec
            ));
        }

        if st.player_won || st.player_out {
            race_done = true;
        } else if elapsed >= 0.5 && elapsed >= st.next_elim_sec {
            // Collect all currently ALIVE entries sorted by live race position [entry + 0xA4]
            let mut alive_list: Vec<(usize, usize, usize, u32, u32)> = Vec::with_capacity(cp_count);
            for i in 0..cp_count {
                let Some(entry_u32) = safe_read_u32(entries_arr_u32 as usize + i * 4) else { continue };
                let entry = entry_u32 as usize;
                if entry < 0x10000 || st.eliminated_entry_set.contains(&entry) {
                    continue;
                }
                let Some(car_u32) = safe_read_u32(entry) else { continue };
                let car = car_u32 as usize;
                if car < 0x10000 {
                    continue;
                }
                let Some(pl_u32) = safe_read_u32(car + 0x0C) else { continue };
                let pl = pl_u32 as usize;
                if pl < 0x10000 {
                    continue;
                }
                let pos = safe_read_u32(entry + 0xA4).unwrap_or(99);
                let laps = safe_read_u32(entry + 0x14).unwrap_or(1);
                alive_list.push((entry, car, pl, pos, laps));
            }
            alive_list.sort_by_key(|&(_, _, _, pos, _)| pos);

            let build_final_standings = |alive_sorted: &[(usize, usize, usize, u32, u32)],
                                         elim_hist: &[(usize, usize, u32)],
                                         now_sec: f32|
             -> Vec<(usize, u32, f32, u32)> {
                let leader_laps = alive_sorted.first().map(|x| x.4).unwrap_or(1).max(1);
                let mut out = Vec::with_capacity(alive_sorted.len() + elim_hist.len());
                // 1. Live cars in exact order at finish moment (pos 1..alive_sorted.len())
                for (idx, &(entry, _, _, _, _)) in alive_sorted.iter().enumerate() {
                    let pos = (idx + 1) as u32;
                    let t = now_sec + (idx as f32) * 0.6;
                    out.push((entry, pos, t, leader_laps));
                }
                // 2. Previously eliminated cars in reverse elimination order (most recently out first!)
                for &(entry, _, locked_pos) in elim_hist.iter().rev() {
                    let rank_idx = locked_pos.saturating_sub(1) as f32;
                    let t = now_sec + rank_idx * 1.25;
                    out.push((entry, locked_pos, t, leader_laps));
                }
                out
            };

            if alive_list.len() <= 1 {
                st.player_won = true;
                st.last_banner = "ELIMINATOR WINNER!".to_string();
                st.banner_until_sec = elapsed + 120.0;
                race_done = true;
                if !st.finish_triggered {
                    st.final_standings = build_final_standings(&alive_list, &st.eliminated_entries, elapsed);
                    standings_snapshot = st.final_standings.clone();
                    st.finish_triggered = true;
                    trigger_finish_now = true;
                    won_flag = true;
                }
                play_beep_async(1046, 160);
            } else {
                // Worst live car is the LAST element in alive_list!
                let (worst_entry, worst_car, worst_player, _, _) = *alive_list.last().unwrap();
                let worst_phys = resolve_player_phys(worst_player);
                let p1_phys = PLAYER1_PHYS.load(Ordering::Relaxed);
                let is_p1 = (p1_obj != 0 && worst_player == p1_obj) || (p1_phys != 0 && worst_phys == p1_phys);
                let elim_pos = alive_list.len() as u32;
                let remaining = alive_list.len().saturating_sub(1);

                if is_p1 {
                    // Player1 lost at position `elim_pos`! Build exact full standings with leaders at 1..elim_pos-1, Player1 at elim_pos!
                    st.player_out = true;
                    if p1_md != 0 {
                        st.eliminated_models.insert(p1_md);
                    }
                    st.last_banner = format!("ELIMINATED! FINISHED P{}", elim_pos);
                    st.banner_until_sec = elapsed + 120.0;
                    race_done = true;
                    if !st.finish_triggered {
                        st.final_standings = build_final_standings(&alive_list, &st.eliminated_entries, elapsed);
                        standings_snapshot = st.final_standings.clone();
                        st.finish_triggered = true;
                        trigger_finish_now = true;
                        won_flag = false;
                    }
                    play_beep_async(260, 220);
                } else {
                    let driver = read_player_name(worst_player);
                    st.eliminated_entries.push((worst_entry, worst_car, elim_pos));
                    st.eliminated_entry_set.insert(worst_entry);
                    car_to_hide = worst_car;
                    alive_list.pop();
                    st.active_cars = remaining;

                    if remaining <= 1 {
                        st.player_won = true;
                        st.last_banner = "ELIMINATOR WINNER!".to_string();
                        st.banner_until_sec = elapsed + 120.0;
                        race_done = true;
                        if !st.finish_triggered {
                            st.final_standings = build_final_standings(&alive_list, &st.eliminated_entries, elapsed);
                            standings_snapshot = st.final_standings.clone();
                            st.finish_triggered = true;
                            trigger_finish_now = true;
                            won_flag = true;
                        }
                        play_beep_async(1046, 160);
                    } else {
                        st.last_banner = format!("OUT: {} (P{})!  {} LEFT", driver, elim_pos, remaining);
                        st.banner_until_sec = elapsed + 3.5;
                        st.next_elim_sec = elapsed + elim_interval();
                        play_beep_async(520, 50);
                    }
                }
            }
        }
    }

    // Put previously eliminated cars back into the simulation if user restarted the race mid-session:
    // re-add their physics body to CollisionWorld (without it CollisionWorld::Step never integrates the car!)
    // and make the 3D model visible again.
    for c in cars_to_restore {
        restore_eliminated_car(race, c);
    }

    // Keep all previously eliminated AI cars invisible & off-minimap until Podium!
    for c in hidden_cars_now {
        enforce_hidden_car_visuals(c);
    }

    // Hide newly eliminated AI car off-track (no collisions, no sound, invisible 3D, off minimap; restored at Podium!)
    if car_to_hide != 0 {
        hide_eliminated_car(race, car_to_hide);
    }

    if trigger_finish_now {
        finish_eliminator_race_now(race, p1_obj, &standings_snapshot, won_flag);
    } else if !race_done {
        *((race + 0x910) as *mut u32) = 999;
        *((race + 0x90C) as *mut f32) = 59940.0;
    }
}

/// Logs one "[Lap]" line whenever a car's lap counter ([CpEntry + 0x14]) changes, using the race clock
/// ([CheckpointMgr + 0x04], pauses with ESC). Must run BEFORE hook_hud_draw temporarily rewrites that clock.
/// The first event of every car is flagged `first=1`: it is the time from GO to the first line crossing, not a full lap.
unsafe fn tick_lap_telemetry(race: usize) {
    if race < 0x10000 {
        return;
    }
    let Some(cp_mgr) = safe_read_u32(race + 0x6FC).map(|v| v as usize) else { return };
    if cp_mgr < 0x10000 {
        return;
    }
    let Some(elapsed) = safe_read_f32(cp_mgr + 0x04) else { return };
    let Some(count_u32) = safe_read_u32(cp_mgr + 0x0C) else { return };
    let Some(arr) = safe_read_u32(cp_mgr + 0x14).map(|v| v as usize) else { return };
    let count = (count_u32 as usize).min(32);
    if !elapsed.is_finite() || arr < 0x10000 || count == 0 {
        return;
    }
    let p1_obj = PLAYER1_OBJ.load(Ordering::Relaxed);
    let tier = IN_GAME_AI_TIER.load(Ordering::Relaxed);

    let lock = LAP_TELEM.get_or_init(|| {
        Mutex::new(LapTelemetry { race: 0, last_elapsed: 0.0, cars: HashMap::new() })
    });
    let Ok(mut st) = lock.lock() else { return };
    let mut lines: Vec<String> = Vec::new();
    if st.race != race || elapsed + 1.0 < st.last_elapsed {
        st.race = race;
        st.cars.clear();
        let slot = tier.clamp(0, 4) as usize;
        let (tq, gr) = ai_phys_mul(slot);
        CPEV_LOGGED.store(0, Ordering::Relaxed);
        lines.push(format!(
            "[Lap] --- session race=0x{:08X} tier={} dir={} mod={} cars={} tq={:.2} gr={:.2} preset={} ghost={} ncp={} ---",
            race,
            tier,
            IN_GAME_REVERSE.load(Ordering::Relaxed),
            IN_GAME_RACE_MOD.load(Ordering::Relaxed),
            count,
            tq,
            gr,
            ai_preset_index(slot),
            IN_GAME_GHOST.load(Ordering::Relaxed),
            safe_read_u32(cp_mgr + 0x1C).unwrap_or(0)
        ));
    }
    st.last_elapsed = elapsed;

    for i in 0..count {
        let Some(entry) = safe_read_u32(arr + i * 4).map(|v| v as usize) else { continue };
        if entry < 0x10000 {
            continue;
        }
        let Some(laps) = safe_read_u32(entry + 0x14) else { continue };
        if let Some(rec) = st.cars.get_mut(&entry) {
            if rec.0 != laps {
                let lap_time = elapsed - rec.1;
                let prev_laps = rec.0;
                rec.0 = laps;
                rec.1 = elapsed;
                rec.2 += 1;
                let first = rec.2 == 1;
                if !first && lap_time > 0.0 && lap_time < rec.3 {
                    rec.3 = lap_time;
                }
                let best = if rec.3 < f32::MAX { rec.3 } else { -1.0 };
                let car = safe_read_u32(entry).unwrap_or(0) as usize;
                let pl = if car >= 0x10000 { safe_read_u32(car + 0x0C).unwrap_or(0) as usize } else { 0 };
                let is_player = p1_obj != 0 && pl == p1_obj;
                lines.push(format!(
                    "[Lap] car={} player={} laps={}->{} lap_time={:.3} best={:.3} clock={:.3} first={} tier={}",
                    read_player_name(pl),
                    is_player as u8,
                    prev_laps,
                    laps,
                    lap_time,
                    best,
                    elapsed,
                    first as u8,
                    tier
                ));
            }
        } else {
            st.cars.insert(entry, (laps, elapsed, 0, f32::MAX));
        }
    }
    drop(st);
    for l in lines {
        log_debug(&l);
    }
}

static CPEV_LOGGED: AtomicUsize = AtomicUsize::new(0);

/// `GameApp::TriggerEvent(type, player, value)` (0x440290, `ret 0xC`) as called from CheckpointMgr::UpdatePositions when a car
/// crosses gate `value` (type 1), skips a gate (type 2) or at the third call site (type 0).  Logs every event together with
/// the race clock (`[CpEvent]` lines, capped per race) and forwards it unchanged.  Evidence for sector timing (TD-19).
unsafe extern "fastcall" fn hook_cp_event(app: usize, _edx: usize, ev: u32, player: usize, val: u32) {
    let mut t = -1.0f32;
    if let Some(race) = safe_read_u32(0x004E_9804) {
        if race >= 0x10000 {
            if let Some(cp) = safe_read_u32(race as usize + 0x6FC) {
                if cp >= 0x10000 {
                    t = safe_read_f32(cp as usize + 0x04).unwrap_or(-1.0);
                }
            }
        }
    }
    if sectors::active() && t >= 0.0 {
        sectors::on_event(ev, player, val, t);
    }
    if CPEV_LOGGED.fetch_add(1, Ordering::Relaxed) < 4000 {
        let p1 = PLAYER1_OBJ.load(Ordering::Relaxed);
        log_debug(&format!(
            "[CpEvent] t={:.3} type={} player={} p1={} idx={}",
            t,
            ev,
            read_player_name(player),
            (p1 != 0 && player == p1) as u8,
            val
        ));
    }
    let orig: AppTriggerEventFn = std::mem::transmute(VA_APP_TRIGGER_EVENT);
    orig(app, 0, ev, player, val);
}

/// True when `site` holds `E8 rel32` whose target is exactly `target` (so we only patch the call we expect).
unsafe fn site_calls(site: usize, target: usize) -> bool {
    if IsBadReadPtr(site as *const c_void, 5) != 0 || *(site as *const u8) != 0xE8 {
        return false;
    }
    let rel = *((site + 1) as *const i32);
    (site as isize + 5 + rel as isize) as usize == target
}

unsafe extern "fastcall" fn hook_hud_draw(hud: usize, _edx: usize, a1: usize, a2: usize) {
    if let Some(race_u32) = safe_read_u32(0x004E_9804) {
        if race_u32 >= 0x10000 {
            tick_lap_telemetry(race_u32 as usize);
        }
    }
    if sectors::active() {
        if let Some(race_u32) = safe_read_u32(0x004E_9804) {
            if race_u32 >= 0x10000 {
                sectors::tick(race_u32 as usize);
            }
        }
    }
    let is_elim = IN_GAME_RACE_MOD.load(Ordering::Relaxed) == 2;
    let mut race: usize = 0;
    let mut cp_mgr: usize = 0;
    if is_elim {
        if let Some(race_u32) = safe_read_u32(0x004E_9804) {
            if race_u32 >= 0x10000 {
                race = race_u32 as usize;
                tick_eliminator_frame(race);
                if let Some(cm) = safe_read_u32(race + 0x6FC) {
                    if cm >= 0x10000 {
                        cp_mgr = cm as usize;
                    }
                }
            }
        }
    }
    let orig: HudDrawFn = std::mem::transmute(VA_HUD_DRAW);
    // Repurpose the native top-right "time remaining" HUD tile to display the Eliminator countdown!
    if is_elim && race != 0 && cp_mgr != 0 {
        let rem_sec = if let Some(lock) = ELIM_STATE.get() {
            if let Ok(st) = lock.lock() {
                if st.player_won || st.player_out {
                    0.0
                } else if st.last_elapsed_sec < 0.5 {
                    st.next_elim_sec.clamp(0.0, 59.0)
                } else {
                    (st.next_elim_sec - st.last_elapsed_sec).clamp(0.0, 59.0)
                }
            } else {
                0.0
            }
        } else {
            0.0
        };
        let orig_mins = *((race + 0x910) as *const u32);
        let orig_el = *((cp_mgr + 0x04) as *const f32);
        *((race + 0x910) as *mut u32) = 1;
        *((cp_mgr + 0x04) as *mut f32) = (60.0 - rem_sec).max(0.0);
        orig(hud, 0, a1, a2);
        *((race + 0x910) as *mut u32) = orig_mins;
        *((cp_mgr + 0x04) as *mut f32) = orig_el;
    } else {
        orig(hud, 0, a1, a2);
    }
}

unsafe extern "fastcall" fn hook_qr_flush_player(
    race: usize,
    _edx: usize,
    player: usize,
    mode: usize,
) -> u8 {
    ensure_ini_loaded();
    sync_menu_spinner_values();
    // CLASS: the selection may have swapped the player's class field; give it back before any car is created.
    classes::on_flush_begin();

    let mut entries: Vec<(usize, usize, usize)> = Vec::new();
    let q_lock = SPAWN_QUEUE.get_or_init(|| Mutex::new(Vec::with_capacity(32)));
    if let Ok(mut q) = q_lock.lock() {
        entries.extend(q.drain(..).filter(|e| e.0 == race));
    }

    // CLASS / TEAMS: the AI players exist but are not in the race yet (class lookup, team assignment, name tags).
    let ai_players: Vec<usize> = entries.iter().map(|e| e.1).collect();
    classes::on_grid(race, &ai_players, player);
    teams::on_grid(race, &ai_players, player);

    // CLASS: grid sorted by class quality (best class in front, the weakest at the back); `class_block` = (index of the
    // first slot of the player's class block, number of AI cars in it), START POS then works inside that block.
    let class_block = classes::order_grid(&mut entries);

    let total = entries.len() + 1;
    let sp_mode = IN_GAME_START_POS.load(Ordering::Relaxed).clamp(0, 3);
    let target = match class_block {
        Some((start, len)) => match sp_mode {
            1 => start + len / 2,                                    // MIDDLE of the own class
            2 => start,                                              // FRONT of the own class
            3 => start + (GetTickCount() as usize) % (len + 1),      // RANDOM inside the own class
            _ => start + len,                                        // BACK of the own class
        },
        None => match sp_mode {
            1 => (total - 1) / 2,                        // MIDDLE (exact center of actual field!)
            2 => 0,                                      // FRONT (Pole Position P1!)
            3 => (GetTickCount() as usize) % total,      // RANDOM (always within 0..total-1!)
            _ => total - 1,                              // BACK (OEM last slot)
        },
    };
    let target = target.min(entries.len());
    entries.insert(target, (race, player, mode));

    let label = ["BACK", "MIDDLE", "FRONT", "RANDOM"][sp_mode as usize];
    let rmod_lbl = match IN_GAME_RACE_MOD.load(Ordering::Relaxed) {
        2 => "ELIMINATOR",
        sectors::MODE_SECTORS => "SECTORS",
        classes::MODE_CLASS => "CLASS",
        teams::MODE_TEAMS => "TEAMS",
        _ => "STANDARD",
    };
    let ghost_lbl = if IN_GAME_GHOST.load(Ordering::Relaxed) != 0 { " + GHOST" } else { "" };
    log_debug(&format!(
        "[BSR Mod] QuickRace Grid: total={} cars, Player1 placed at P{} ({}), Mode={}{}",
        total,
        target + 1,
        label,
        rmod_lbl,
        ghost_lbl
    ));

    let add_car: RaceAddCarFn = std::mem::transmute(VA_RACE_ADD_CAR);
    let mut last_ret = 1u8;
    for (r, p, m) in entries {
        last_ret = add_car(r, 0, p, m);
    }

    CURRENT_RACE_PTR.store(race, Ordering::Relaxed);
    PLAYER1_OBJ.store(player, Ordering::Relaxed);
    let p1_phys = resolve_player_phys(player);
    PLAYER1_PHYS.store(p1_phys, Ordering::Relaxed);
    PLAYER1_MODEL_DATA.store(0, Ordering::Relaxed);
    log_debug(&format!("[BSR Mod] Player1=0x{:08X} -> CarPhysics=0x{:08X}", player, p1_phys));

    reset_eliminator(race, total);
    let want_rev = IN_GAME_REVERSE.load(Ordering::Relaxed) != 0;
    sync_race_minimap_dots(race, want_rev);
    last_ret
}

// --- Ghost Mode (disable car-to-car collision response while keeping track walls!) ---
type ResolveCarCollFn = unsafe extern "fastcall" fn(usize, usize, usize, usize, i32);

unsafe extern "fastcall" fn hook_resolve_car_collision(
    this: usize,
    _edx: usize,
    body: usize,
    overlaps: usize,
    count: i32,
) {
    if IN_GAME_GHOST.load(Ordering::Relaxed) != 0 {
        return; // GHOST MODE (any race mode): pass straight through other cars!
    }
    let orig: ResolveCarCollFn = std::mem::transmute(VA_COLL_CAR_CAR);
    orig(this, 0, body, overlaps, count);
}

// --- Native GPU UI / HUD Scaling Hooks (virtual 2D canvas + hardware D3D scaling) ---

type HudAnchor5Fn = unsafe extern "fastcall" fn(usize, usize, usize, i32, i32, *mut i32, *mut i32);
type HudAnchor4Fn = unsafe extern "fastcall" fn(usize, usize, usize, usize, *mut i32, *mut i32);

unsafe fn with_scaled_hud_viewport<F: FnOnce()>(hud: usize, s: f32, f: F) {
    let mut vp: usize = 0;
    let mut sv = [0i32; 4];
    if s > 1.01 {
        if let Some(p) = safe_read_u32(hud + 0x04) {
            if p >= 0x10000 {
                vp = p as usize;
                for i in 0..4 {
                    sv[i] = *((vp + 0x14 + i * 4) as *const i32);
                    *((vp + 0x14 + i * 4) as *mut i32) = ((sv[i] as f32) / s).round() as i32;
                }
            }
        }
    }
    f();
    if vp != 0 {
        for i in 0..4 {
            *((vp + 0x14 + i * 4) as *mut i32) = sv[i];
        }
    }
}

unsafe extern "fastcall" fn hook_hud_anchor_5(
    this: usize,
    _edx: usize,
    rect: usize,
    w: i32,
    h: i32,
    out_x: *mut i32,
    out_y: *mut i32,
) {
    let orig: HudAnchor5Fn = std::mem::transmute(VA_HUD_ANCHOR_5);
    let s = current_ui_scale();
    with_scaled_hud_viewport(this, s, || orig(this, 0, rect, w, h, out_x, out_y));
}

unsafe extern "fastcall" fn hook_hud_anchor_4(
    this: usize,
    _edx: usize,
    rect: usize,
    sprite: usize,
    out_x: *mut i32,
    out_y: *mut i32,
) {
    let orig: HudAnchor4Fn = std::mem::transmute(VA_HUD_ANCHOR_4);
    let s = current_ui_scale();
    with_scaled_hud_viewport(this, s, || orig(this, 0, rect, sprite, out_x, out_y));
    if s > 1.01 && !out_y.is_null() && *out_y >= 0 && *out_y < 6 {
        *out_y += 6;
    }
}

type FontDrawTextFn = unsafe extern "fastcall" fn(usize, usize, usize, i32, i32, *const c_char);

unsafe extern "fastcall" fn hook_draw_countdown_text(
    font: usize,
    _edx: usize,
    renderer: usize,
    x: i32,
    y: i32,
    text: *const c_char,
) {
    let orig: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    let s = current_ui_scale();
    if s > 1.01 {
        // 0x45A177..0x45A1C9 computes (x, y) from unscaled viewport; convert back to virtual 2D canvas!
        let corr = (24.0 * (1.0 - 1.0 / s)).round() as i32;
        let vx = ((x as f32) / s).round() as i32 - corr;
        let vy = ((y as f32) / s).round() as i32 - corr;
        orig(font, 0, renderer, vx, vy, text);
    } else {
        orig(font, 0, renderer, x, y, text);
    }
}

type MenuCalcPosFn = unsafe extern "fastcall" fn(usize, usize, *mut i32, *mut i32);

unsafe extern "fastcall" fn hook_menu_calc_pos(
    this: usize,
    _edx: usize,
    out_x: *mut i32,
    out_y: *mut i32,
) {
    sync_menu_spinner_values();
    update_mode_rows(this);
    let orig_fn: MenuCalcPosFn = std::mem::transmute(VA_MENU_CALC_POS);
    let s = current_ui_scale();
    if s <= 1.01 {
        orig_fn(this, 0, out_x, out_y);
        return;
    }
    // Temporarily expose virtual (w/s, h/s) in Renderer+0x0C/+0x10 so Menu centers cleanly!
    let mut renderer: usize = 0;
    let mut saved_w: i32 = 0;
    let mut saved_h: i32 = 0;
    if let Some(a) = safe_read_u32(this + 0x6C) {
        if let Some(b) = safe_read_u32(a as usize + 0x1CC) {
            if let Some(c) = safe_read_u32(b as usize + 0x12C) {
                if let Some(r) = safe_read_u32(c as usize + 0x90) {
                    if r >= 0x10000 {
                        renderer = r as usize;
                        saved_w = *((renderer + 0x0C) as *const i32);
                        saved_h = *((renderer + 0x10) as *const i32);
                        *((renderer + 0x0C) as *mut i32) = ((saved_w as f32) / s).round() as i32;
                        *((renderer + 0x10) as *mut i32) = ((saved_h as f32) / s).round() as i32;
                    }
                }
            }
        }
    }
    orig_fn(this, 0, out_x, out_y);
    if renderer != 0 {
        *((renderer + 0x0C) as *mut i32) = saved_w;
        *((renderer + 0x10) as *mut i32) = saved_h;
    }
}

type D3dDraw44Fn = unsafe extern "fastcall" fn(usize, usize, usize, i32, *const i32, *const i32);
type D3dDraw4CFn = unsafe extern "fastcall" fn(
    usize, usize, usize, i32, *const i32, *const i32, *const i32, *const i32, *const i32, *const i32
);
type D3dDraw50Fn = unsafe extern "fastcall" fn(
    usize, usize, usize, i32, *const i32, *const i32, *const i32, *const i32, *const i32, *const i32, *const i32, *const i32
);

#[inline]
fn scale_span(pos: i32, len: i32, s: f32) -> (i32, i32) {
    let p0 = ((pos as f32) * s).round() as i32;
    if len >= 0 {
        let p1 = (((pos + len) as f32) * s).round() as i32;
        (p0, (p1 - p0).max(1))
    } else {
        let p1 = (((pos - len) as f32) * s).round() as i32;
        (p0, -((p1 - p0).max(1)))
    }
}

unsafe fn with_ui_2d_filter<F: FnOnce()>(renderer: usize, f: F) {
    // When UI FILTER == SHARP (0) and UI SCALE > 100%, switch D3D7 MAG/MIN filter to POINT (1) for crisp pixels!
    if IN_GAME_UI_FILTER.load(Ordering::Relaxed) != 0 || current_ui_scale() <= 1.01 || renderer < 0x10000 {
        f();
        return;
    }
    let Some(dev_u32) = safe_read_u32(renderer + 0xF0) else { f(); return };
    if dev_u32 < 0x10000 {
        f();
        return;
    }
    let dev = dev_u32 as usize;
    let Some(vt_u32) = safe_read_u32(dev) else { f(); return };
    if vt_u32 < 0x10000 {
        f();
        return;
    }
    let vt = vt_u32 as usize;
    let get_tss: D3dGetTssFn = std::mem::transmute(*((vt + 0x90) as *const usize));
    let set_tss: D3dSetTssFn = std::mem::transmute(*((vt + 0x94) as *const usize));
    let mut old_mag: u32 = 2;
    let mut old_min: u32 = 2;
    get_tss(dev, 0, 16, &mut old_mag); // D3DTSS_MAGFILTER
    get_tss(dev, 0, 17, &mut old_min); // D3DTSS_MINFILTER
    set_tss(dev, 0, 16, 1); // D3DTFG_POINT
    set_tss(dev, 0, 17, 1); // D3DTFN_POINT
    f();
    set_tss(dev, 0, 16, old_mag);
    set_tss(dev, 0, 17, old_min);
}

unsafe extern "fastcall" fn hook_d3d_draw_44(
    this: usize,
    _edx: usize,
    tex: usize,
    count: i32,
    xs: *const i32,
    ys: *const i32,
) {
    let orig44: D3dDraw44Fn = std::mem::transmute(ORIG_D3D_44.load(Ordering::Relaxed));
    let s = current_ui_scale();
    if s <= 1.01 || count <= 0 || tex == 0 || xs.is_null() || ys.is_null() {
        orig44(this, 0, tex, count, xs, ys);
        return;
    }
    let surf = *((tex + 0x04) as *const usize);
    if surf == 0 {
        orig44(this, 0, tex, count, xs, ys);
        return;
    }
    let tw = *((surf + 0x2C) as *const i32);
    let th = *((surf + 0x30) as *const i32);
    let rw = *((this + 0x0C) as *const i32);
    let rh = *((this + 0x10) as *const i32);
    if tw <= 0 || th <= 0 || (tw >= rw - 8 && th >= rh - 8) {
        orig44(this, 0, tex, count, xs, ys);
        return;
    }
    let n = count as usize;
    let mut nxs = Vec::with_capacity(n);
    let mut nys = Vec::with_capacity(n);
    let mut zxs = Vec::with_capacity(n);
    let mut sws = Vec::with_capacity(n);
    let mut shs = Vec::with_capacity(n);
    let mut dws = Vec::with_capacity(n);
    let mut dhs = Vec::with_capacity(n);
    for i in 0..n {
        let x = *xs.add(i);
        let y = *ys.add(i);
        let (sx0, dw) = scale_span(x, tw, s);
        let (sy0, dh) = scale_span(y, th, s);
        nxs.push(sx0);
        nys.push(sy0);
        zxs.push(0i32);
        sws.push(tw);
        shs.push(th);
        dws.push(dw);
        dhs.push(dh);
    }
    let orig50: D3dDraw50Fn = std::mem::transmute(ORIG_D3D_50.load(Ordering::Relaxed));
    with_ui_2d_filter(this, || {
        orig50(
            this, 0, tex, count,
            nxs.as_ptr(), nys.as_ptr(),
            zxs.as_ptr(), zxs.as_ptr(),
            sws.as_ptr(), shs.as_ptr(),
            dws.as_ptr(), dhs.as_ptr(),
        );
    });
}

unsafe extern "fastcall" fn hook_d3d_draw_4c(
    this: usize,
    _edx: usize,
    tex: usize,
    count: i32,
    xs: *const i32,
    ys: *const i32,
    src_x: *const i32,
    src_y: *const i32,
    src_w: *const i32,
    src_h: *const i32,
) {
    let orig4c: D3dDraw4CFn = std::mem::transmute(ORIG_D3D_4C.load(Ordering::Relaxed));
    let s = current_ui_scale();
    if s <= 1.01 || count <= 0 || xs.is_null() || ys.is_null() || src_w.is_null() || src_h.is_null() {
        orig4c(this, 0, tex, count, xs, ys, src_x, src_y, src_w, src_h);
        return;
    }
    let n = count as usize;
    let mut nxs = Vec::with_capacity(n);
    let mut nys = Vec::with_capacity(n);
    let mut u2s = Vec::with_capacity(n);
    let mut v2s = Vec::with_capacity(n);
    let mut dws = Vec::with_capacity(n);
    let mut dhs = Vec::with_capacity(n);
    for i in 0..n {
        let sx = *src_x.add(i);
        let sy = *src_y.add(i);
        let sw = *src_w.add(i);
        let sh = *src_h.add(i);
        let (sx0, dw) = scale_span(*xs.add(i), sw, s);
        let (sy0, dh) = scale_span(*ys.add(i), sh, s);
        nxs.push(sx0);
        nys.push(sy0);
        // CRITICAL: D3D vtable +0x50 (flag=1) expects (u2, v2) = (src_x + |src_w|, src_y + |src_h|), NOT (src_w, src_h)!
        u2s.push(sx + sw.abs());
        v2s.push(sy + sh.abs());
        dws.push(dw);
        dhs.push(dh);
    }
    let orig50: D3dDraw50Fn = std::mem::transmute(ORIG_D3D_50.load(Ordering::Relaxed));
    with_ui_2d_filter(this, || {
        orig50(
            this, 0, tex, count,
            nxs.as_ptr(), nys.as_ptr(),
            src_x, src_y, u2s.as_ptr(), v2s.as_ptr(),
            dws.as_ptr(), dhs.as_ptr(),
        );
    });
}

unsafe extern "fastcall" fn hook_d3d_draw_50(
    this: usize,
    _edx: usize,
    tex: usize,
    count: i32,
    xs: *const i32,
    ys: *const i32,
    src_x: *const i32,
    src_y: *const i32,
    src_w: *const i32,
    src_h: *const i32,
    dst_w: *const i32,
    dst_h: *const i32,
) {
    let orig50: D3dDraw50Fn = std::mem::transmute(ORIG_D3D_50.load(Ordering::Relaxed));
    let s = current_ui_scale();
    if s <= 1.01 || count <= 0 || xs.is_null() || ys.is_null() || dst_w.is_null() || dst_h.is_null() {
        orig50(this, 0, tex, count, xs, ys, src_x, src_y, src_w, src_h, dst_w, dst_h);
        return;
    }
    let rw = *((this + 0x0C) as *const i32);
    let rh = *((this + 0x10) as *const i32);
    // Keep fullscreen splash / loading backgrounds untouched!
    if count == 1 && (*dst_w).abs() >= rw - 8 && (*dst_h).abs() >= rh - 8 {
        orig50(this, 0, tex, count, xs, ys, src_x, src_y, src_w, src_h, dst_w, dst_h);
        return;
    }
    let n = count as usize;
    let mut nxs = Vec::with_capacity(n);
    let mut nys = Vec::with_capacity(n);
    let mut dws = Vec::with_capacity(n);
    let mut dhs = Vec::with_capacity(n);
    for i in 0..n {
        let (sx0, dw) = scale_span(*xs.add(i), *dst_w.add(i), s);
        let (sy0, dh) = scale_span(*ys.add(i), *dst_h.add(i), s);
        nxs.push(sx0);
        nys.push(sy0);
        dws.push(dw);
        dhs.push(dh);
    }
    with_ui_2d_filter(this, || {
        orig50(
            this, 0, tex, count,
            nxs.as_ptr(), nys.as_ptr(),
            src_x, src_y, src_w, src_h,
            dws.as_ptr(), dhs.as_ptr(),
        );
    });
}

// --- Native Direct3D 7 Smooth Vector HD Minimap Arrows (works in BOTH Fullscreen & Windowed!) ---

#[repr(C)]
#[derive(Clone, Copy)]
struct D3dTlVertex {
    x: f32,
    y: f32,
    z: f32,
    rhw: f32,
    color: u32,
}

type FontDrawSpritesFn = unsafe extern "fastcall" fn(usize, usize, usize, *const u8, i32, *const i32, *const i32);
type D3dSetRenderStateFn = unsafe extern "system" fn(usize, u32, u32) -> i32;
type D3dGetRenderStateFn = unsafe extern "system" fn(usize, u32, *mut u32) -> i32;
type D3dDrawPrimitiveFn = unsafe extern "system" fn(usize, u32, u32, *const c_void, u32, u32) -> i32;
type D3dSetTextureFn = unsafe extern "system" fn(usize, u32, usize) -> i32;
type D3dSetTssFn = unsafe extern "system" fn(usize, u32, u32, u32) -> i32;
type D3dGetTssFn = unsafe extern "system" fn(usize, u32, u32, *mut u32) -> i32;

static D3D_ARROWS_LOGGED: AtomicBool = AtomicBool::new(false);

fn role_argb_and_radius(role: u32) -> (u32, f32, u8) {
    match role {
        0x34 => (0xFF1E_F54C, 9.8, 4), // Player: Bright Green (always drawn on top!)
        0x52 => (0xFFFA_2838, 9.2, 3), // Leader #1: Bright Red
        0x48 => (0xFFFF_D619, 8.8, 2), // Car ahead: Bright Gold
        0x3E => (0xFF38_9EFF, 8.8, 1), // Car behind: Vibrant Blue
        _    => (0xFFF4_F7FF, 7.6, 0), // Other AI: Crisp White
    }
}

fn push_chevron_tris(
    verts: &mut Vec<D3dTlVertex>,
    cx: f32,
    cy: f32,
    cos_a: f32,
    sin_a: f32,
    r: f32,
    color: u32,
) {
    let xf = |lx: f32, ly: f32| -> D3dTlVertex {
        D3dTlVertex {
            x: cx + (lx * cos_a - ly * sin_a) * r,
            y: cy + (lx * sin_a + ly * cos_a) * r,
            z: 0.0,
            rhw: 1.0,
            color,
        }
    };
    // Outer dark outline chevron
    let otip = xf(1.05, 0.0);
    let ol = xf(-0.84, 0.80);
    let or = xf(-0.84, -0.80);
    let onotch = xf(-0.42, 0.0);
    let outline = 0xFF0A_0C12;
    let ot = |mut v: D3dTlVertex| { v.color = outline; v };
    verts.push(ot(otip)); verts.push(ot(ol)); verts.push(ot(onotch));
    verts.push(ot(otip)); verts.push(ot(onotch)); verts.push(ot(or));

    // Inner bright colored chevron
    let itip = xf(0.75, 0.0);
    let il = xf(-0.62, 0.54);
    let ir = xf(-0.62, -0.54);
    let inotch = xf(-0.24, 0.0);
    verts.push(itip); verts.push(il); verts.push(inotch);
    verts.push(itip); verts.push(inotch); verts.push(ir);
}

/// Arrow colours chosen by the active race mode (empty = stock colours).
unsafe fn minimap_color_overrides() -> Vec<Option<u32>> {
    let class_mode = classes::active();
    if !class_mode && !teams::active() {
        return Vec::new();
    }
    let race = CURRENT_RACE_PTR.load(Ordering::Relaxed);
    if race < 0x10000 {
        return Vec::new();
    }
    let Some(cp_mgr) = safe_read_u32(race + 0x6FC).map(|v| v as usize) else { return Vec::new() };
    if class_mode {
        classes::arrow_colors(cp_mgr)
    } else {
        teams::arrow_colors(cp_mgr)
    }
}

unsafe fn draw_d3d_minimap_arrows(renderer: usize) {
    if renderer < 0x10000 {
        return;
    }
    let Some(dev_u32) = safe_read_u32(renderer + 0xF0) else { return };
    if dev_u32 < 0x10000 {
        return;
    }
    let dev = dev_u32 as usize;
    let Some(vt_u32) = safe_read_u32(dev) else { return };
    if vt_u32 < 0x10000 {
        return;
    }
    let vt = vt_u32 as usize;

    let count = safe_read_u32(MM_BSS_PUB_CNT).unwrap_or(0).min(36) as usize;
    if count == 0 {
        return;
    }

    let screen_w = *((renderer + 0x0C) as *const i32) as f32;
    let screen_h = *((renderer + 0x10) as *const i32) as f32;
    let ui_s = current_ui_scale();
    // CLASS / TEAMS: colour per arrow, same order as the CpEntry array the engine drew the arrows from.
    let overrides = minimap_color_overrides();
    let mut cars: [(f32, f32, f32, u32, u8, Option<u32>); 36] = [(0.0, 0.0, 0.0, 0, 0, None); 36];
    let mut n_cars = 0usize;
    for i in 0..count {
        let base = MM_BSS_ITEMS + i * 16;
        if let (Some(sx), Some(sy), Some(ang), Some(role)) = (
            safe_read_f32(base),
            safe_read_f32(base + 4),
            safe_read_f32(base + 8),
            safe_read_u32(base + 12),
        ) {
            let cx = sx * ui_s;
            let cy = screen_h - (sy + 3.0) * ui_s;
            // Filter out cars parked off-track (e.g. eliminated AI at -5000,-200,-5000)
            if sx.is_finite() && sy.is_finite()
                && cx >= -8.0 && cx <= screen_w + 8.0
                && cy >= -8.0 && cy <= screen_h + 8.0
            {
                let (_, _, prio) = role_argb_and_radius(role);
                let ovr = overrides.get(i).copied().flatten();
                if ovr == Some(0) {
                    continue; // CLASS: cars of the other classes get no arrow
                }
                cars[n_cars] = (sx, sy, if ang.is_finite() { ang } else { 0.0 }, role, prio, ovr);
                n_cars += 1;
            }
        }
    }
    if n_cars == 0 {
        return;
    }
    cars[..n_cars].sort_by_key(|c| c.4);

    let mut verts: Vec<D3dTlVertex> = Vec::with_capacity(n_cars * 12);
    for &(sx, sy, ang, role, _, ovr) in &cars[..n_cars] {
        let (stock_argb, base_r, _) = role_argb_and_radius(role);
        let argb = ovr.unwrap_or(stock_argb);
        let cx = sx * ui_s;
        let cy = screen_h - (sy + 3.0) * ui_s;
        let win_ang = -ang;
        let r = base_r * ui_s.powf(0.75);
        push_chevron_tris(&mut verts, cx, cy, win_ang.cos(), win_ang.sin(), r, argb);
    }

    let set_rs: D3dSetRenderStateFn = std::mem::transmute(*((vt + 0x50) as *const usize));
    let get_rs: D3dGetRenderStateFn = std::mem::transmute(*((vt + 0x54) as *const usize));
    let draw_prim: D3dDrawPrimitiveFn = std::mem::transmute(*((vt + 0x64) as *const usize));
    let set_tex: D3dSetTextureFn = std::mem::transmute(*((vt + 0x8C) as *const usize));
    let set_tss: D3dSetTssFn = std::mem::transmute(*((vt + 0x94) as *const usize));
    let get_tss: D3dGetTssFn = std::mem::transmute(*((vt + 0x90) as *const usize));

    // Save D3D7 states that we temporarily override
    const RS_LIST: [(u32, u32); 7] = [
        (7, 0),    // ZENABLE = FALSE
        (14, 0),   // ZWRITEENABLE = FALSE
        (15, 0),   // ALPHATESTENABLE = FALSE
        (22, 1),   // CULLMODE = D3DCULL_NONE
        (27, 0),   // ALPHABLENDENABLE = FALSE
        (28, 0),   // FOGENABLE = FALSE
        (137, 0),  // LIGHTING = FALSE
    ];
    let mut saved_rs = [0u32; 7];
    for (idx, &(st, new_v)) in RS_LIST.iter().enumerate() {
        get_rs(dev, st, &mut saved_rs[idx]);
        set_rs(dev, st, new_v);
    }
    let mut saved_cop: u32 = 0;
    let mut saved_ca2: u32 = 0;
    let mut saved_aop: u32 = 0;
    get_tss(dev, 0, 1, &mut saved_cop); // D3DTSS_COLOROP
    get_tss(dev, 0, 3, &mut saved_ca2); // D3DTSS_COLORARG2
    get_tss(dev, 0, 4, &mut saved_aop); // D3DTSS_ALPHAOP
    set_tss(dev, 0, 1, 3); // D3DTOP_SELECTARG2
    set_tss(dev, 0, 3, 0); // D3DTA_DIFFUSE
    set_tss(dev, 0, 4, 1); // D3DTOP_DISABLE
    let cached_tex = safe_read_u32(renderer + 0x25C).unwrap_or(0) as usize;
    set_tex(dev, 0, 0);

    // D3DPT_TRIANGLELIST = 4, D3DFVF_XYZRHW | D3DFVF_DIFFUSE = 0x04 | 0x40 = 0x44
    let hr = draw_prim(dev, 4, 0x44, verts.as_ptr() as *const c_void, verts.len() as u32, 0);

    // Restore exact D3D7 state so Renderer's internal cache remains 100% consistent
    set_tex(dev, 0, cached_tex);
    set_tss(dev, 0, 1, saved_cop);
    set_tss(dev, 0, 3, saved_ca2);
    set_tss(dev, 0, 4, saved_aop);
    for (idx, &(st, _)) in RS_LIST.iter().enumerate() {
        set_rs(dev, st, saved_rs[idx]);
    }

    if !D3D_ARROWS_LOGGED.swap(true, Ordering::Relaxed) {
        let c0 = cars[0];
        log_debug(&format!(
            "[MinimapD3D] Rendered {} native D3D7 vector arrows! screen_h={:.0} scale={:.2} car0=({:.1},{:.1}) hr=0x{:08X}",
            n_cars, screen_h, ui_s, c0.0 * ui_s, screen_h - (c0.1 + 3.0) * ui_s, hr as u32
        ));
    }
}

unsafe fn draw_race_mod_hud_banner(renderer: usize) {
    let rmod = IN_GAME_RACE_MOD.load(Ordering::Relaxed);
    let ghost_on = IN_GAME_GHOST.load(Ordering::Relaxed) != 0;
    if (rmod != 2 && !ghost_on) || renderer < 0x10000 {
        return;
    }
    let Some(app_u32) = safe_read_u32(0x004E_827C) else { return };
    if app_u32 < 0x10000 {
        return;
    }
    let Some(font_u32) = safe_read_u32(app_u32 as usize + 0x5037C) else { return };
    if font_u32 < 0x10000 {
        return;
    }
    let msg: String = if rmod != 2 {
        "GHOST MODE (NO CAR COLLISIONS)".to_string()
    } else {
        let lock = ELIM_STATE.get_or_init(|| Mutex::new(EliminatorState::default()));
        let Ok(st) = lock.lock() else { return };
        if st.race == 0 {
            return;
        }
        let elapsed = st.last_elapsed_sec;
        if st.player_out || st.player_won || (elapsed < st.banner_until_sec && !st.last_banner.is_empty()) {
            st.last_banner.clone()
        } else if elapsed < 0.5 {
            format!(
                "ELIMINATOR{}: GET READY!  ({} CARS)",
                if ghost_on { " + GHOST" } else { "" },
                st.active_cars
            )
        } else {
            // Countdown is now shown cleanly in the native top-right HUD timer tile!
            return;
        }
    };
    let Ok(cmsg) = CString::new(msg.as_str()) else { return };
    let rw = *((renderer + 0x0C) as *const i32) as f32;
    let rh = *((renderer + 0x10) as *const i32) as f32;
    let s = current_ui_scale();
    let vw = (rw / s).round() as i32;
    let vh = (rh / s).round() as i32;
    let est_w = (msg.len() as i32) * 8;
    let x = ((vw - est_w) / 2).max(16);
    let y = (vh - 28).max(20);
    let draw_txt: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    draw_txt(font_u32 as usize, 0, renderer, x, y, cmsg.as_ptr());
}

unsafe extern "fastcall" fn hook_minimap_draw_sprites(
    font: usize,
    _edx: usize,
    renderer: usize,
    chars: *const u8,
    count: i32,
    xs: *const i32,
    ys: *const i32,
) {
    if count > 0 {
        let orig: FontDrawSpritesFn = std::mem::transmute(VA_FONT_DRAW_SPRITES);
        orig(font, 0, renderer, chars, count, xs, ys);
    } else {
        // Arrows telemetry cave emitted 0 font sprites and published car positions/angles in BSS!
        draw_d3d_minimap_arrows(renderer);
        // Drawn once per frame (this branch), after the dots batch, so the ring markers land on top of the dots.
        sectors::draw_panel(renderer);
        classes::draw_panel(renderer);
        teams::draw_panel(renderer);
    }
    draw_race_mod_hud_banner(renderer);
}

type MinimapDrawMapFn = unsafe extern "fastcall" fn(usize, usize, f32, usize, i32, i32, usize);

/// Reports the minimap size (`[this+0]`: 0 = S, 1 = M, 2 = L) and its screen origin to the SECTORS markers, then draws normally.
unsafe extern "fastcall" fn hook_minimap_draw_map(
    this: usize,
    _edx: usize,
    dt: f32,
    renderer: usize,
    origin_x: i32,
    origin_y: i32,
    player: usize,
) {
    if let Some(size) = safe_read_u32(this) {
        sectors::note_minimap(size as usize, origin_x, origin_y);
    }
    let orig: MinimapDrawMapFn = std::mem::transmute(VA_MINIMAP_DRAW_MAP);
    orig(this, 0, dt, renderer, origin_x, origin_y, player);
}

unsafe fn patch_rel32(site: usize, opcode: u8, target: usize) {
    let mut old: u32 = 0;
    if VirtualProtect(site as *mut c_void, 5, PAGE_EXECUTE_READWRITE, &mut old) != 0 {
        let p = site as *mut u8;
        *p = opcode;
        let rel = (target as isize).wrapping_sub((site + 5) as isize) as i32;
        *((site + 1) as *mut i32) = rel;
        VirtualProtect(site as *mut c_void, 5, old, &mut old);
    }
}

unsafe fn patch_ptr(slot: usize, new_val: usize) -> usize {
    let mut old: u32 = 0;
    let mut prev = 0usize;
    if VirtualProtect(slot as *mut c_void, 4, PAGE_READWRITE, &mut old) != 0 {
        prev = *(slot as *const usize);
        *(slot as *mut usize) = new_val;
        VirtualProtect(slot as *mut c_void, 4, old, &mut old);
    }
    prev
}

unsafe extern "system" fn bsr_veh_filter(ep: *const ExceptionPointers) -> i32 {
    if !ep.is_null() {
        let er = (*ep).exception_record;
        if !er.is_null() {
            let code = (*er).exception_code;
            // Log fatal hardware crashes only (ignore C++ / debugger exceptions)
            if matches!(code, 0xC000_0005 | 0xC000_0094 | 0xC000_0090 | 0xC000_008E | 0xC000_001D | 0xC000_00FD) {
                bsr_crash_filter(ep);
            }
        }
    }
    0 // EXCEPTION_CONTINUE_SEARCH
}

unsafe fn install_early_hooks() {
    if HOOKS_INSTALLED.swap(true, Ordering::SeqCst) {
        return;
    }
    // Verify we are inside Big Scale Racing.exe (check expected opcodes before patching!)
    if *(VA_DISP_SPACER_CALL as *const u8) != 0xE8 || *(VA_HUD_ANCHOR_4 as *const u8) != 0x83 {
        return;
    }
    // 1. IAT CreateFileA hook (Reverse track + AI presets redirector)
    let orig_cf = patch_ptr(VA_IAT_CREATE_FILE_A, hook_create_file_a as *const () as usize);
    ORIG_CREATE_FILE_A.store(orig_cf, Ordering::Relaxed);

    // 2. Native menu injection hooks (OPTIONS->DISPLAY + QUICK RACE + TIME TRIAL)
    patch_rel32(VA_DISP_SPACER_CALL, 0xE8, hook_disp_spacer as *const () as usize);
    patch_rel32(VA_SR_AFTER_TRACK, 0xE8, hook_sr_after_track as *const () as usize);
    patch_rel32(VA_SR_AFTER_OPP, 0xE8, hook_sr_after_opp as *const () as usize);
    patch_rel32(VA_TT_AFTER_TRACK, 0xE8, hook_tt_after_track as *const () as usize);

    // 2b. Quick Race Starting Grid Position, Ghost Mode & Eliminator hooks
    patch_rel32(VA_QR_ADD_AI_1, 0xE8, hook_qr_queue_ai as *const () as usize);
    patch_rel32(VA_QR_ADD_AI_2, 0xE8, hook_qr_queue_ai as *const () as usize);
    patch_rel32(VA_QR_ADD_PLAYER, 0xE8, hook_qr_flush_player as *const () as usize);
    if site_calls(VA_CALL_SELECT_OPP, VA_SELECT_OPP) {
        patch_rel32(VA_CALL_SELECT_OPP, 0xE8, hook_select_opponents as *const () as usize);
    }
    if site_calls(VA_CALL_SHOW_RESULTS, VA_APP_SHOW_RACE_RESULTS) {
        patch_rel32(VA_CALL_SHOW_RESULTS, 0xE8, hook_show_results as *const () as usize);
    }
    patch_rel32(VA_CALL_COLL_CAR_CAR, 0xE8, hook_resolve_car_collision as *const () as usize);
    patch_rel32(VA_CALL_CP_UPDATE_POS, 0xE8, hook_cp_update_pos as *const () as usize);
    patch_rel32(VA_CALL_SETUP_PODIUM, 0xE8, hook_setup_podium as *const () as usize);
    patch_rel32(VA_CALL_HUD_DRAW, 0xE8, hook_hud_draw as *const () as usize);
    // Checkpoint events (sector timing groundwork): patch each site only if it really is `call 0x440290`.
    for &site in &VA_CALLS_CP_EVENT {
        if site_calls(site, VA_APP_TRIGGER_EVENT) {
            patch_rel32(site, 0xE8, hook_cp_event as *const () as usize);
        }
    }

    // 3. UI / HUD scaling and D3D7 arrows hooks
    for &site in &VA_CALLS_HUD_ANCHOR_5 {
        patch_rel32(site, 0xE8, hook_hud_anchor_5 as *const () as usize);
    }
    for &site in &VA_CALLS_HUD_ANCHOR_4 {
        patch_rel32(site, 0xE8, hook_hud_anchor_4 as *const () as usize);
    }
    patch_rel32(VA_CALL_COUNTDOWN_TEXT, 0xE8, hook_draw_countdown_text as *const () as usize);
    patch_rel32(VA_CALL_MINIMAP_SPRITES, 0xE8, hook_minimap_draw_sprites as *const () as usize);
    if site_calls(VA_CALL_MINIMAP_DRAW_MAP, VA_MINIMAP_DRAW_MAP) {
        patch_rel32(VA_CALL_MINIMAP_DRAW_MAP, 0xE8, hook_minimap_draw_map as *const () as usize);
    }
    patch_rel32(VA_CALL_MENU_POS_1, 0xE8, hook_menu_calc_pos as *const () as usize);
    patch_rel32(VA_CALL_MENU_POS_2, 0xE8, hook_menu_calc_pos as *const () as usize);

    let o44 = patch_ptr(VA_D3D_VTABLE + 0x44, hook_d3d_draw_44 as *const () as usize);
    let o4c = patch_ptr(VA_D3D_VTABLE + 0x4C, hook_d3d_draw_4c as *const () as usize);
    let o50 = patch_ptr(VA_D3D_VTABLE + 0x50, hook_d3d_draw_50 as *const () as usize);
    ORIG_D3D_44.store(o44, Ordering::Relaxed);
    ORIG_D3D_4C.store(o4c, Ordering::Relaxed);
    ORIG_D3D_50.store(o50, Ordering::Relaxed);

    // 4. Vectored Exception Handler so every crash is captured in bsr_debug.log
    AddVectoredExceptionHandler(1, Some(bsr_veh_filter));
}

#[no_mangle]
pub unsafe extern "system" fn DllMain(_hinst: *mut c_void, reason: u32, _reserved: *mut c_void) -> i32 {
    if reason == 1 {
        // DLL_PROCESS_ATTACH: install lightweight memory hooks before WinMain / InitMenus!
        install_early_hooks();
    }
    1
}

const MENU_ITEMS: usize = 10;

#[derive(Clone, Copy)]
struct ModConfig {
    selected: usize,
    torque_mul: f64,      // 0: 0.5 .. 5.0
    rpm_mul: f64,         // 1: 0.5 .. 3.0
    gravity: f64,         // 2: 0.0 = Stock, else 1.0 .. 25.0
    drive_mode: usize,    // 3: 0=Stock, 1=RWD, 2=30/70, 3=4x4, 4=FWD
    front_grip: f64,      // 4: 0.15 .. 2.50
    rear_grip: f64,       // 5: 0.15 .. 2.50
    steer_mul: f64,       // 6: 0.5 .. 2.5
    brake_mul: f64,       // 7: 0.5 .. 4.0
    // 8: Preset Drift
    // 9: Reset All Stock
}

impl Default for ModConfig {
    fn default() -> Self {
        Self {
            selected: 0,
            torque_mul: 1.0,
            rpm_mul: 1.0,
            gravity: 0.0,
            drive_mode: 0,
            front_grip: 1.0,
            rear_grip: 1.0,
            steer_mul: 1.0,
            brake_mul: 1.0,
        }
    }
}

static CONFIG: OnceLock<Mutex<ModConfig>> = OnceLock::new();

fn cfg_lock() -> &'static Mutex<ModConfig> {
    CONFIG.get_or_init(|| Mutex::new(ModConfig::default()))
}

struct ToastState {
    text: String,
    until: Option<Instant>,
}
static TOAST: OnceLock<Mutex<ToastState>> = OnceLock::new();

fn toast_lock() -> &'static Mutex<ToastState> {
    TOAST.get_or_init(|| {
        Mutex::new(ToastState {
            text: String::new(),
            until: None,
        })
    })
}

fn show_toast(msg: &str) {
    if let Ok(mut t) = toast_lock().lock() {
        t.text = msg.to_string();
        t.until = Some(Instant::now() + Duration::from_millis(2400));
    }
}

#[derive(Clone, Copy)]
struct CarBaseline {
    tc_mx: f64,
    rp_mx: f64,
    grav_z: f64,
    pw_fr: f64,
    pw_rr: f64,
    brake_max: f64,
    steer_rat: f64,
    ast_max: f64,
    mul900: f64,
    muh900: f64,
    mul950: f64,
    muh950: f64,
    mun2100: f64,
    mun2300: f64,
}

static BASELINES: OnceLock<Mutex<HashMap<usize, CarBaseline>>> = OnceLock::new();

fn log_msg(msg: &str) {
    if let Ok(mut f) = OpenOptions::new()
        .create(true)
        .append(true)
        .open("bsr_modmenu.log")
    {
        let _ = writeln!(f, "[BSR ModMenu] {}", msg);
    }
}

fn log_debug(msg: &str) {
    if let Ok(mut f) = OpenOptions::new()
        .create(true)
        .append(true)
        .open("bsr_debug.log")
    {
        let _ = writeln!(f, "{}", msg);
    }
}

unsafe fn safe_read_u32(addr: usize) -> Option<u32> {
    if addr < 0x10000 || IsBadReadPtr(addr as *const c_void, 4) != 0 {
        None
    } else {
        Some(*(addr as *const u32))
    }
}

unsafe fn safe_read_f32(addr: usize) -> Option<f32> {
    if addr < 0x10000 || IsBadReadPtr(addr as *const c_void, 4) != 0 {
        None
    } else {
        Some(*(addr as *const f32))
    }
}

unsafe extern "system" fn bsr_crash_filter(ep: *const ExceptionPointers) -> i32 {
    if !ep.is_null() && IsBadReadPtr(ep as *const c_void, std::mem::size_of::<ExceptionPointers>()) == 0 {
        let er = (*ep).exception_record;
        let ctx = (*ep).context_record;
        if !er.is_null() && IsBadReadPtr(er as *const c_void, std::mem::size_of::<ExceptionRecord>()) == 0 {
            log_debug("==========================================================");
            log_debug(&format!(
                "[CRASH DETECTED] Code=0x{:08X}  Address=0x{:08X} (offset +0x{:06X})",
                (*er).exception_code,
                (*er).exception_address as usize,
                ((*er).exception_address as usize).wrapping_sub(0x00400000)
            ));
        }
        if !ctx.is_null() && IsBadReadPtr(ctx as *const c_void, 0xCC) == 0 {
            let r = |off: usize| *(ctx.add(off) as *const u32);
            log_debug(&format!(
                "  EIP=0x{:08X} ESP=0x{:08X} EBP=0x{:08X} EAX=0x{:08X}",
                r(0xB8), r(0xC4), r(0xB4), r(0xB0)
            ));
            log_debug(&format!(
                "  EBX=0x{:08X} ECX=0x{:08X} EDX=0x{:08X} ESI=0x{:08X} EDI=0x{:08X}",
                r(0xA4), r(0xAC), r(0xA8), r(0xA0), r(0x9C)
            ));
            let esp = r(0xC4) as usize;
            if IsBadReadPtr(esp as *const c_void, 32) == 0 {
                let st = std::slice::from_raw_parts(esp as *const u32, 8);
                log_debug(&format!(
                    "  Stack[0..8]: {:08X} {:08X} {:08X} {:08X} {:08X} {:08X} {:08X} {:08X}",
                    st[0], st[1], st[2], st[3], st[4], st[5], st[6], st[7]
                ));
            }
        }
        log_debug("==========================================================");
    }
    0 // EXCEPTION_CONTINUE_SEARCH
}

unsafe fn maybe_log_race_diagnostics() {
    let Some(app) = safe_read_u32(0x004E827C) else { return };
    let Some(session) = safe_read_u32(app as usize + 0x2DDD4) else { return };
    let Some(race) = safe_read_u32(session as usize + 0x114) else { return };
    if race == 0 {
        return;
    }
    let r = race as usize;
    let Some(num_gridpos) = safe_read_u32(r + 0x920) else { return };
    let Some(num_pitpos) = safe_read_u32(r + 0x924) else { return };
    let Some(num_cars) = safe_read_u32(r + 0x930) else { return };
    if num_cars == 0 {
        return;
    }

    let sig = r ^ ((num_cars as usize) << 16) ^ ((num_gridpos as usize) << 24);
    if LAST_RACE_SIG.swap(sig, Ordering::Relaxed) == sig {
        return;
    }
    // If this race was NOT started via Quick Race (e.g. Time Trial / Championship), clear QR-specific pointers
    if CURRENT_RACE_PTR.load(Ordering::Relaxed) != r {
        PLAYER1_OBJ.store(0, Ordering::Relaxed);
        PLAYER1_PHYS.store(0, Ordering::Relaxed);
        PLAYER1_MODEL_DATA.store(0, Ordering::Relaxed);
        if let Some(lock) = ELIM_STATE.get() {
            if let Ok(mut st) = lock.lock() {
                *st = EliminatorState::default();
            }
        }
    }
    // Also ensure minimap red dots are reversed in Time Trial / non-QuickRace modes!
    if IN_GAME_REVERSE.load(Ordering::Relaxed) != 0 {
        sync_race_minimap_dots(r, true);
    }

    let coll_bodies = safe_read_u32(r + 0x664)
        .and_then(|cw| safe_read_u32(cw as usize + 0x08))
        .unwrap_or(0);

    log_debug("----------------------------------------------------------");
    log_debug(&format!(
        "[RACE START] Race=0x{:08X} | cars={} | gridpos={} | pitpos={} | coll_bodies={}",
        r, num_cars, num_gridpos, num_pitpos, coll_bodies
    ));
    if num_cars > num_gridpos {
        log_debug(&format!(
            "  [UWAGA!] Liczba aut ({}) > liczba pol gridpos ({})! Auta {}..{} spadna poza tor (x=idx*5, y=0)!",
            num_cars, num_gridpos, num_gridpos + 1, num_cars
        ));
    } else {
        log_debug("  [OK] Wszystkie auta maja przypisane prawidlowe pola startowe na torze.");
    }

    let show_n = num_gridpos.min(32) as usize;
    for i in 0..show_n {
        let base = r + 0xEBC + i * 12;
        if let (Some(x), Some(y), Some(z)) = (safe_read_f32(base), safe_read_f32(base + 4), safe_read_f32(base + 8)) {
            if i < 4 || i + 2 >= show_n || i == 23 || i == 24 {
                log_debug(&format!("  gridpos[{:02}] = ({:7.2}, {:7.2}, {:6.2})", i + 1, x, y, z));
            }
        }
    }
}

fn drive_label(m: usize) -> &'static str {
    ["Stock", "RWD (0/100)", "Sport (30/70)", "4x4 (50/50)", "FWD (100/0)"][m.min(4)]
}

fn clamp_round(v: f64, min: f64, max: f64) -> f64 {
    let c = v.max(min).min(max);
    (c * 100.0).round() / 100.0
}

unsafe extern "system" fn overlay_wnd_proc(
    hwnd: HWnd,
    msg: u32,
    w: WParam,
    l: LParam,
) -> LResult {
    if msg == WM_PAINT {
        let mut ps: PaintStruct = std::mem::zeroed();
        let hdc = BeginPaint(hwnd, &mut ps);
        let menu_open = MENU_OPEN.load(Ordering::Relaxed);

        let bg_brush = CreateSolidBrush(rgb(20, 23, 32));
        let border_brush = CreateSolidBrush(rgb(59, 158, 255));
        let sel_brush = CreateSolidBrush(rgb(42, 74, 118));

        let full_rc = ps.rc_paint;
        FillRect(hdc, &full_rc, border_brush);
        let inner_rc = Rect {
            left: full_rc.left + 2,
            top: full_rc.top + 2,
            right: full_rc.right - 2,
            bottom: full_rc.bottom - 2,
        };
        FillRect(hdc, &inner_rc, bg_brush);

        SetBkMode(hdc, TRANSPARENT);
        let title_font = CreateFontA(
            18, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 5, 0,
            b"Segoe UI\0".as_ptr() as *const c_char,
        );
        let body_font = CreateFontA(
            16, 0, 0, 0, 500, 0, 0, 0, 0, 0, 0, 5, 0,
            b"Segoe UI\0".as_ptr() as *const c_char,
        );
        let small_font = CreateFontA(
            13, 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 5, 0,
            b"Segoe UI\0".as_ptr() as *const c_char,
        );

        if menu_open {
            let c = *cfg_lock().lock().unwrap();
            let old_f = SelectObject(hdc, title_font);
            SetTextColor(hdc, rgb(95, 195, 255));
            let title = b"BSR LIVE MOD MENU  [Insert]\0";
            let mut trc = Rect { left: 12, top: 8, right: 350, bottom: 30 };
            DrawTextA(hdc, title.as_ptr() as *const c_char, -1, &mut trc, DT_LEFT | DT_NOPREFIX);

            let rows: [(String, String, bool); MENU_ITEMS] = [
                ("Moc silnika (Moment)".into(), format!("< {:.2}x >", c.torque_mul), (c.torque_mul - 1.0).abs() > 0.01),
                ("Maks. obroty (RPM)".into(), format!("< {:.2}x >", c.rpm_mul), (c.rpm_mul - 1.0).abs() > 0.01),
                ("Grawitacja".into(), if c.gravity <= 0.01 { "< Stock >".into() } else { format!("< {:.1} m/s2 >", c.gravity) }, c.gravity > 0.01),
                ("Naped".into(), format!("< {} >", drive_label(c.drive_mode)), c.drive_mode != 0),
                ("Przyczepnosc PRZOD".into(), format!("< {:.2}x >", c.front_grip), (c.front_grip - 1.0).abs() > 0.01),
                ("Przyczepnosc TYL".into(), format!("< {:.2}x >", c.rear_grip), (c.rear_grip - 1.0).abs() > 0.01),
                ("Skret / Kat skretu".into(), format!("< {:.2}x >", c.steer_mul), (c.steer_mul - 1.0).abs() > 0.01),
                ("Sila hamulcow".into(), format!("< {:.2}x >", c.brake_mul), (c.brake_mul - 1.0).abs() > 0.01),
                ("Preset: DRIFT (RWD)".into(), "[Num 5]".into(), false),
                ("Reset wszystkiego".into(), "[Num 5]".into(), false),
            ];

            SelectObject(hdc, body_font);
            for (idx, (label, val, modified)) in rows.iter().enumerate() {
                let y = 36 + (idx as i32) * 23;
                if idx == c.selected {
                    let hrc = Rect { left: 6, top: y - 1, right: 354, bottom: y + 21 };
                    FillRect(hdc, &hrc, sel_brush);
                }
                SetTextColor(
                    hdc,
                    if idx == c.selected {
                        rgb(255, 255, 255)
                    } else if *modified {
                        rgb(120, 240, 160)
                    } else {
                        rgb(215, 220, 232)
                    },
                );
                let mut l_c = label.as_bytes().to_vec();
                l_c.push(0);
                let mut lrc = Rect { left: 14, top: y, right: 215, bottom: y + 20 };
                DrawTextA(hdc, l_c.as_ptr() as *const c_char, -1, &mut lrc, DT_LEFT | DT_NOPREFIX);

                SetTextColor(
                    hdc,
                    if *modified { rgb(120, 240, 160) } else { rgb(150, 205, 255) },
                );
                let mut v_c = val.as_bytes().to_vec();
                v_c.push(0);
                let mut vrc = Rect { left: 215, top: y, right: 348, bottom: y + 20 };
                DrawTextA(hdc, v_c.as_ptr() as *const c_char, -1, &mut vrc, DT_RIGHT | DT_NOPREFIX);
            }

            SelectObject(hdc, small_font);
            SetTextColor(hdc, rgb(150, 160, 180));
            let help = b"Num 8/2: Wybor  |  Num 4/6: Zmiana  |  Num 5: Akcja/Reset\0";
            let mut hrc = Rect { left: 12, top: 272, right: 352, bottom: 292 };
            DrawTextA(hdc, help.as_ptr() as *const c_char, -1, &mut hrc, DT_LEFT | DT_NOPREFIX);

            SelectObject(hdc, old_f);
        } else {
            let old_f = SelectObject(hdc, title_font);
            SetTextColor(hdc, rgb(120, 240, 160));
            let msg_text = toast_lock()
                .lock()
                .map(|t| t.text.clone())
                .unwrap_or_default();
            let mut cstr = msg_text.into_bytes();
            cstr.push(0);
            let mut trc = Rect { left: 14, top: 10, right: 350, bottom: 38 };
            DrawTextA(hdc, cstr.as_ptr() as *const c_char, -1, &mut trc, DT_LEFT | DT_NOPREFIX);
            SelectObject(hdc, old_f);
        }

        DeleteObject(title_font);
        DeleteObject(body_font);
        DeleteObject(small_font);
        DeleteObject(bg_brush);
        DeleteObject(border_brush);
        DeleteObject(sel_brush);
        EndPaint(hwnd, &ps);
        return 0;
    }
    DefWindowProcA(hwnd, msg, w, l)
}

unsafe fn resolve(h: HModule, name: &[u8]) -> FarProc {
    let p = GetProcAddress(h, name.as_ptr() as *const c_char);
    if p.is_null() {
        log_msg(&format!("ERROR: Missing export {:?}", std::str::from_utf8(name)));
    }
    p
}

fn orig() -> &'static OrigFns {
    ORIG.get_or_init(|| unsafe {
        let h = LoadLibraryA(b"bamms_orig.dll\0".as_ptr() as *const c_char);
        if h.is_null() {
            log_msg("FATAL: Could not load bamms_orig.dll!");
            panic!("bamms_orig.dll not found");
        }
        log_msg("Loaded bamms_orig.dll! Press Insert to open Numpad Mod Menu.");
        SetUnhandledExceptionFilter(Some(bsr_crash_filter));
        log_debug("=== BSR Mod Suite Runtime v1.0 initialized ===");
        install_early_hooks();
        ensure_ini_loaded();
        start_overlay_thread();
        // HD minimap arrows now render natively inside Direct3D 7 (works in Fullscreen AND Windowed!)
        OrigFns {
            set_earth_data: std::mem::transmute(resolve(h, b"bamms_SetEarthDataFunction\0")),
            get_num_models: std::mem::transmute(resolve(h, b"bamms_GetNumberOfModelDefinitions\0")),
            get_model_size: std::mem::transmute(resolve(h, b"bamms_GetModelDefinitionSize\0")),
            init_model: std::mem::transmute(resolve(h, b"bamms_InitializeModel\0")),
            init_data: std::mem::transmute(resolve(h, b"bamms_InitializeData\0")),
            call_model: std::mem::transmute(resolve(h, b"bamms_CallModel\0")),
            get_var_index: std::mem::transmute(resolve(h, b"bamms_GetVarIndex\0")),
            dump: std::mem::transmute(resolve(h, b"bamms_Dump\0")),
            get_num_states: std::mem::transmute(resolve(h, b"bamms_GetNumberOfStates\0")),
            get_num_inertia: std::mem::transmute(resolve(h, b"bamms_GetNumberOfInertiaStates\0")),
        }
    })
}

fn adjust_selected(c: &mut ModConfig, dir: f64) {
    match c.selected {
        0 => c.torque_mul = clamp_round(c.torque_mul + dir * 0.1, 0.5, 5.0),
        1 => c.rpm_mul = clamp_round(c.rpm_mul + dir * 0.1, 0.5, 3.0),
        2 => {
            if c.gravity <= 0.01 {
                c.gravity = if dir > 0.0 { 10.5 } else { 9.0 };
            } else {
                let next = clamp_round(c.gravity + dir * 0.5, 1.0, 25.0);
                c.gravity = if (next - 9.8).abs() < 0.3 { 0.0 } else { next };
            }
        }
        3 => {
            if dir > 0.0 {
                c.drive_mode = (c.drive_mode + 1) % 5;
            } else {
                c.drive_mode = (c.drive_mode + 4) % 5;
            }
        }
        4 => c.front_grip = clamp_round(c.front_grip + dir * 0.05, 0.15, 2.50),
        5 => c.rear_grip = clamp_round(c.rear_grip + dir * 0.05, 0.15, 2.50),
        6 => c.steer_mul = clamp_round(c.steer_mul + dir * 0.1, 0.5, 2.5),
        7 => c.brake_mul = clamp_round(c.brake_mul + dir * 0.25, 0.5, 4.0),
        _ => {}
    }
}

fn activate_selected(c: &mut ModConfig) {
    match c.selected {
        0 => c.torque_mul = 1.0,
        1 => c.rpm_mul = 1.0,
        2 => c.gravity = 0.0,
        3 => c.drive_mode = 0,
        4 => c.front_grip = 1.0,
        5 => c.rear_grip = 1.0,
        6 => c.steer_mul = 1.0,
        7 => c.brake_mul = 1.0,
        8 => {
            // Drift preset: RWD, high front bite, loose rear, deep steering, extra torque
            c.torque_mul = 1.8;
            c.rpm_mul = 1.4;
            c.drive_mode = 1; // RWD
            c.front_grip = 1.25;
            c.rear_grip = 0.55;
            c.steer_mul = 1.6;
            c.brake_mul = 1.5;
            log_msg("Activated DRIFT preset");
        }
        9 => {
            let sel = c.selected;
            *c = ModConfig::default();
            c.selected = sel;
            log_msg("Reset all live mods to Stock");
        }
        _ => {}
    }
}

fn start_overlay_thread() {
    if THREAD_STARTED.swap(true, Ordering::SeqCst) {
        return;
    }
    thread::spawn(|| unsafe {
        let hinst = GetModuleHandleA(ptr::null());
        let cls_name = b"BSRModMenuNumpad\0";
        let wc = WndClassA {
            style: 0,
            lpfn_wnd_proc: overlay_wnd_proc,
            cb_cls_extra: 0,
            cb_wnd_extra: 0,
            h_instance: hinst,
            h_icon: ptr::null_mut(),
            h_cursor: ptr::null_mut(),
            hbr_background: ptr::null_mut(),
            lpsz_menu_name: ptr::null(),
            lpsz_class_name: cls_name.as_ptr() as *const c_char,
        };
        RegisterClassA(&wc);

        let hwnd = CreateWindowExA(
            WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
            cls_name.as_ptr() as *const c_char,
            b"BSR Mod Menu\0".as_ptr() as *const c_char,
            WS_POPUP,
            400,
            18,
            360,
            298,
            ptr::null_mut(),
            ptr::null_mut(),
            hinst,
            ptr::null_mut(),
        );
        if !hwnd.is_null() {
            SetLayeredWindowAttributes(hwnd, 0, 230, LWA_ALPHA);
        }

        show_toast("BSR Mod Suite v1.0 gotowe! [Insert]");

        let keys = [VK_INSERT, VK_NUMPAD8, VK_NUMPAD2, VK_NUMPAD4, VK_NUMPAD6, VK_NUMPAD5];
        let mut prev = [false; 6];
        let mut visible = false;
        let mut last_menu_open = false;

        loop {
            let mut msg: Msg = std::mem::zeroed();
            while PeekMessageA(&mut msg, ptr::null_mut(), 0, 0, PM_REMOVE) != 0 {
                TranslateMessage(&msg);
                DispatchMessageA(&msg);
            }

            let mut dirty = false;
            let is_open = MENU_OPEN.load(Ordering::Relaxed);

            for (i, &vk) in keys.iter().enumerate() {
                let down = (GetAsyncKeyState(vk) as u16 & 0x8000) != 0;
                if down && !prev[i] {
                    if vk == VK_INSERT {
                        let next = !is_open;
                        MENU_OPEN.store(next, Ordering::Relaxed);
                        Beep(if next { 880 } else { 520 }, 45);
                        dirty = true;
                    } else if is_open {
                        let mut c = cfg_lock().lock().unwrap();
                        match vk {
                            VK_NUMPAD8 => {
                                c.selected = (c.selected + MENU_ITEMS - 1) % MENU_ITEMS;
                                Beep(620, 25);
                            }
                            VK_NUMPAD2 => {
                                c.selected = (c.selected + 1) % MENU_ITEMS;
                                Beep(560, 25);
                            }
                            VK_NUMPAD4 => {
                                adjust_selected(&mut c, -1.0);
                                Beep(480, 25);
                            }
                            VK_NUMPAD6 => {
                                adjust_selected(&mut c, 1.0);
                                Beep(720, 25);
                            }
                            VK_NUMPAD5 => {
                                activate_selected(&mut c);
                                Beep(900, 50);
                            }
                            _ => {}
                        }
                        dirty = true;
                    }
                }
                prev[i] = down;
            }

            if !hwnd.is_null() {
                let menu_open = MENU_OPEN.load(Ordering::Relaxed);
                let toast_active = toast_lock()
                    .lock()
                    .ok()
                    .and_then(|t| t.until)
                    .map(|u| Instant::now() < u)
                    .unwrap_or(false);
                let should_show = menu_open || toast_active;

                if should_show {
                    let h = if menu_open { 298 } else { 42 };
                    if !visible || menu_open != last_menu_open {
                        SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 360, h, SWP_NOMOVE | SWP_NOACTIVATE);
                        ShowWindow(hwnd, SW_SHOWNOACTIVATE);
                        visible = true;
                        last_menu_open = menu_open;
                        dirty = true;
                    }
                    if dirty {
                        InvalidateRect(hwnd, ptr::null(), 1);
                    }
                } else if visible {
                    ShowWindow(hwnd, SW_HIDE);
                    visible = false;
                }
            }

            sync_menu_spinner_values();
            thread::sleep(Duration::from_millis(30));
        }
    });
}

unsafe fn apply_live_mods(model_data_ptr: usize) {
    if model_data_ptr < 0x10000 {
        return;
    }
    let data = model_data_ptr as *mut f64;
    let map_lock = BASELINES.get_or_init(|| Mutex::new(HashMap::new()));
    let base = {
        let mut map = map_lock.lock().unwrap();
        if let Some(&b) = map.get(&model_data_ptr) {
            b
        } else {
            let gz = *data.add(IDX_CGRAV_Z);
            if !(gz > 0.1 && gz < 100.0) {
                return;
            }
            let b = CarBaseline {
                tc_mx: *data.add(IDX_ENG_TC_MX),
                rp_mx: *data.add(IDX_ENG_RP_MX),
                grav_z: gz,
                pw_fr: *data.add(IDX_ENG_PW_FR),
                pw_rr: *data.add(IDX_ENG_PW_RR),
                brake_max: *data.add(IDX_BRAKE_MAX),
                steer_rat: *data.add(IDX_STEER_RAT),
                ast_max: *data.add(IDX_AST_MAX),
                mul900: *data.add(IDX_MUL900),
                muh900: *data.add(IDX_MUH900),
                mul950: *data.add(IDX_MUL950),
                muh950: *data.add(IDX_MUH950),
                mun2100: *data.add(IDX_MUN_2100),
                mun2300: *data.add(IDX_MUN_2300),
            };
            map.insert(model_data_ptr, b);
            b
        }
    };

    // 2. Match exact CarPhysics* via engine's active physics pointer [0x00516178] vs Player1's [Car+0xC8]!
    let cur_phys = safe_read_u32(VA_CUR_CAR_PHYSICS).unwrap_or(0) as usize;
    let mut p1_phys = PLAYER1_PHYS.load(Ordering::Relaxed);
    if p1_phys == 0 {
        let p1_obj = PLAYER1_OBJ.load(Ordering::Relaxed);
        if p1_obj >= 0x10000 {
            let resolved = resolve_player_phys(p1_obj);
            if resolved != 0 {
                PLAYER1_PHYS.store(resolved, Ordering::Relaxed);
                p1_phys = resolved;
            }
        }
    }
    let is_player = if p1_phys != 0 && cur_phys != 0 {
        if cur_phys == p1_phys {
            if PLAYER1_MODEL_DATA.swap(model_data_ptr, Ordering::Relaxed) != model_data_ptr {
                log_debug(&format!(
                    "[BSR Mod] Matched Player1 phys=0x{:08X} -> model_data=0x{:08X}",
                    cur_phys, model_data_ptr
                ));
            }
            true
        } else {
            false
        }
    } else {
        let p1_md = PLAYER1_MODEL_DATA.load(Ordering::Relaxed);
        (p1_md == 0) || (model_data_ptr == p1_md)
    };

    // 1. Eliminator mode: if Player1 was eliminated, cut Player1's engine & apply drag!
    if is_player && IN_GAME_RACE_MOD.load(Ordering::Relaxed) == 2 {
        if let Some(lock) = ELIM_STATE.get() {
            if let Ok(st) = lock.lock() {
                if st.player_out || st.eliminated_models.contains(&model_data_ptr) {
                    *data.add(IDX_ENG_TC_MX) = 0.0;
                    *data.add(IDX_ENG_TC_RT) = 0.0;
                    *data.add(IDX_ENG_RP_MX) = 100.0;
                    *data.add(IDX_ENG_RP_RT) = 100.0;
                    *data.add(IDX_BRAKE_MAX) = base.brake_max * 3.0;
                    return;
                }
            }
        }
    }
    if !is_player {
        // 3. Real physical AI Skill boost (distinguishes AI cars from Player1!)
        let tier = IN_GAME_AI_TIER.load(Ordering::Relaxed).clamp(0, 4) as usize;
        let (ai_torque, ai_grip) = ai_phys_mul(tier);

        // One diagnostic line per AI physics block and race (the set is cleared in bamms_InitializeData):
        // proves the multipliers are written into the model data, by reading the values back after the write.
        let first_seen = AI_PHYS_LOGGED
            .get_or_init(|| Mutex::new(HashSet::new()))
            .lock()
            .map(|mut s| s.insert(model_data_ptr))
            .unwrap_or(false);

        let tc = base.tc_mx * ai_torque;
        *data.add(IDX_ENG_TC_MX) = tc;
        *data.add(IDX_ENG_TC_RT) = tc;
        *data.add(IDX_ENG_RP_MX) = base.rp_mx;
        *data.add(IDX_ENG_RP_RT) = base.rp_mx;
        *data.add(IDX_CGRAV_Z) = base.grav_z;
        *data.add(IDX_ENG_PW_FR) = base.pw_fr;
        *data.add(IDX_ENG_PW_RR) = base.pw_rr;
        *data.add(IDX_BRAKE_MAX) = base.brake_max;
        *data.add(IDX_STEER_RAT) = base.steer_rat;
        *data.add(IDX_AST_MAX) = base.ast_max;

        *data.add(IDX_MUL900) = base.mul900 * ai_grip;
        *data.add(IDX_MUH900) = base.muh900 * ai_grip;
        *data.add(IDX_MUN_2100) = base.mun2100 * ai_grip;
        *data.add(IDX_MUN_2200) = base.mun2100 * ai_grip;
        *data.add(IDX_MURD_2100) = ai_grip;
        *data.add(IDX_MURD_2200) = ai_grip;

        *data.add(IDX_MUL950) = base.mul950 * ai_grip;
        *data.add(IDX_MUH950) = base.muh950 * ai_grip;
        *data.add(IDX_MUN_2300) = base.mun2300 * ai_grip;
        *data.add(IDX_MUN_2400) = base.mun2300 * ai_grip;
        *data.add(IDX_MURD_2300) = ai_grip;
        *data.add(IDX_MURD_2400) = ai_grip;
        if first_seen {
            log_debug(&format!(
                "[AI Phys] model=0x{:08X} slot={} base torque={:.3} grip={:.3} | applied x{:.2}/x{:.2} | readback torque={:.3} grip={:.3}",
                model_data_ptr,
                tier,
                base.tc_mx,
                base.mul900,
                ai_torque,
                ai_grip,
                *data.add(IDX_ENG_TC_MX),
                *data.add(IDX_MUL900)
            ));
        }
        return;
    }

    // 4. Player1 Live Mod Menu (Insert) settings
    let c = *cfg_lock().lock().unwrap();

    let tc = base.tc_mx * c.torque_mul;
    let rp = base.rp_mx * c.rpm_mul;
    *data.add(IDX_ENG_TC_MX) = tc;
    *data.add(IDX_ENG_TC_RT) = tc;
    *data.add(IDX_ENG_RP_MX) = rp;
    *data.add(IDX_ENG_RP_RT) = rp;

    *data.add(IDX_CGRAV_Z) = if c.gravity > 0.01 { c.gravity } else { base.grav_z };

    let (fr, rr) = match c.drive_mode {
        1 => (0.0, 1.0),
        2 => (0.3, 0.7),
        3 => (0.5, 0.5),
        4 => (1.0, 0.0),
        _ => (base.pw_fr, base.pw_rr),
    };
    *data.add(IDX_ENG_PW_FR) = fr;
    *data.add(IDX_ENG_PW_RR) = rr;

    *data.add(IDX_BRAKE_MAX) = base.brake_max * c.brake_mul;
    *data.add(IDX_STEER_RAT) = base.steer_rat * c.steer_mul;
    *data.add(IDX_AST_MAX) = base.ast_max * c.steer_mul;

    // Separate Front (900 / wheels 2100,2200) and Rear (950 / wheels 2300,2400) grip!
    let fg = c.front_grip;
    let rg = c.rear_grip;
    *data.add(IDX_MUL900) = base.mul900 * fg;
    *data.add(IDX_MUH900) = base.muh900 * fg;
    *data.add(IDX_MUN_2100) = base.mun2100 * fg;
    *data.add(IDX_MUN_2200) = base.mun2100 * fg;
    *data.add(IDX_MURD_2100) = fg;
    *data.add(IDX_MURD_2200) = fg;

    *data.add(IDX_MUL950) = base.mul950 * rg;
    *data.add(IDX_MUH950) = base.muh950 * rg;
    *data.add(IDX_MUN_2300) = base.mun2300 * rg;
    *data.add(IDX_MUN_2400) = base.mun2300 * rg;
    *data.add(IDX_MURD_2300) = rg;
    *data.add(IDX_MURD_2400) = rg;
}

// --- Exported C Functions (@1 .. @10) ---

#[no_mangle]
pub unsafe extern "C" fn bamms_SetEarthDataFunction(a1: usize) -> c_int {
    (orig().set_earth_data)(a1)
}

#[no_mangle]
pub unsafe extern "C" fn bamms_GetNumberOfModelDefinitions() -> c_int {
    (orig().get_num_models)()
}

#[no_mangle]
pub unsafe extern "C" fn bamms_GetModelDefinitionSize(a1: usize) -> c_int {
    (orig().get_model_size)(a1)
}

#[no_mangle]
pub unsafe extern "C" fn bamms_InitializeModel(a1: usize, a2: usize, a3: usize, a4: usize) -> c_int {
    (orig().init_model)(a1, a2, a3, a4)
}

#[no_mangle]
pub unsafe extern "C" fn bamms_InitializeData(a1: usize, a2: usize, a3: usize, a4: usize) -> c_int {
    if let Some(m) = BASELINES.get() {
        if let Ok(mut guard) = m.lock() {
            guard.clear();
        }
    }
    if let Some(m) = AI_PHYS_LOGGED.get() {
        if let Ok(mut guard) = m.lock() {
            guard.clear();
        }
    }
    if let Some(m) = CALLMODEL_SEEN.get() {
        if let Ok(mut guard) = m.lock() {
            guard.clear();
        }
    }
    (orig().init_data)(a1, a2, a3, a4)
}

/// Scale the engine torque of an AI car's MID physics block by the multiplier of the current `AI SKILL` slot
/// (`ai_phys_mul(slot).0`, overridable with `ai_torque_pct_<slot>` in bsr_mod.ini).  Sanity-checks the block first
/// (torque 0.05..3.0 and RPM 3000..30000 at the known indices) so a different layout is never touched.
unsafe fn apply_ai_mid_mods(model_data: usize) {
    if model_data < 0x10000 || IsBadReadPtr(model_data as *const c_void, (MID_IDX_RPM + 1) * 8) != 0 {
        return;
    }
    let data = model_data as *mut f64;
    let cur = *data.add(MID_IDX_TORQUE);
    let rpm = *data.add(MID_IDX_RPM);
    let slot = IN_GAME_AI_TIER.load(Ordering::Relaxed).clamp(0, 4) as usize;
    let (torque_mul, _) = ai_phys_mul(slot);

    let state = MID_TORQUE_STATE.get_or_init(|| Mutex::new(HashMap::new()));
    let Ok(mut map) = state.lock() else { return };
    let base = match map.get(&model_data) {
        Some(&(b, written)) if cur == written => b,
        _ => {
            if !(cur > 0.05 && cur < 3.0 && rpm > 3000.0 && rpm < 30000.0) {
                return;
            }
            log_debug(&format!(
                "[AI Mid] data=0x{:08X} slot={} baseline torque={:.4} rpm={:.0} -> x{:.2} = {:.4}",
                model_data, slot, cur, rpm, torque_mul, cur * torque_mul
            ));
            cur
        }
    };
    let new_val = base * torque_mul;
    *data.add(MID_IDX_TORQUE) = new_val;
    map.insert(model_data, (base, new_val));
}

/// Diagnostic: one "[CallModel]" line per distinct (model_id, model_data) pair and race. Shows which physics models the
/// engine really runs for AI cars (the AI branch of `apply_live_mods` seems to never see them) and what sits at the
/// "gravity" index of that block (a real high model has ~9.8 there).
unsafe fn log_call_model_once(model_id: usize, model_data: usize) {
    if model_data < 0x10000 {
        return;
    }
    let first = CALLMODEL_SEEN
        .get_or_init(|| Mutex::new(HashSet::new()))
        .lock()
        .map(|mut s| s.len() < 64 && s.insert((model_id, model_data)))
        .unwrap_or(false);
    if !first {
        return;
    }
    let gz = if IsBadReadPtr(model_data as *const c_void, (IDX_CGRAV_Z + 1) * 8) == 0 {
        *(model_data as *const f64).add(IDX_CGRAV_Z)
    } else {
        f64::NAN
    };
    log_debug(&format!(
        "[CallModel] id={} data=0x{:08X} cur_phys=0x{:08X} p1_phys=0x{:08X} value@idx{}={:.4}",
        model_id,
        model_data,
        safe_read_u32(VA_CUR_CAR_PHYSICS).unwrap_or(0),
        PLAYER1_PHYS.load(Ordering::Relaxed),
        IDX_CGRAV_Z,
        gz
    ));
}

#[no_mangle]
pub unsafe extern "C" fn bamms_CallModel(
    model_id: usize,
    a2: usize,
    a3: usize,
    a4: usize,
    a5: usize,
    model_data: usize,
    a7: usize,
) -> c_int {
    log_call_model_once(model_id, model_data);
    if model_id == 2 {
        maybe_log_race_diagnostics();
        apply_live_mods(model_data);
    } else if model_id == 1 {
        apply_ai_mid_mods(model_data);
    }
    (orig().call_model)(model_id, a2, a3, a4, a5, model_data, a7)
}

#[no_mangle]
pub unsafe extern "C" fn bamms_GetVarIndex(a1: usize, a2: usize) -> c_int {
    (orig().get_var_index)(a1, a2)
}

#[no_mangle]
pub unsafe extern "C" fn bamms_Dump(a1: usize, a2: usize, a3: usize, a4: usize, a5: usize) -> c_int {
    (orig().dump)(a1, a2, a3, a4, a5)
}

#[no_mangle]
pub unsafe extern "C" fn bamms_GetNumberOfStates(a1: usize) -> c_int {
    (orig().get_num_states)(a1)
}

#[no_mangle]
pub unsafe extern "C" fn bamms_GetNumberOfInertiaStates(a1: usize) -> c_int {
    (orig().get_num_inertia)(a1)
}

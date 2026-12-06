//! BSR Live Mod Menu v0.4 (32-bit Rust proxy for bamms.dll)
//!
//! Classic trainer-style Numpad navigation (never interferes with Arrow steering!):
//!   Insert       - Open / Close Mod Menu HUD
//!   Numpad 8 / 2 - Move Up / Down
//!   Numpad 4 / 6 - Decrease / Increase selected value
//!   Numpad 5     - Activate preset / reset selected item
//!
//! Supports separate Front & Rear tire grip + Steering boost for real RWD drifting!

use std::collections::HashMap;
use std::ffi::{c_char, c_int, c_void, CStr, CString};
use std::fs::OpenOptions;
use std::io::Write;
use std::ptr;
use std::sync::atomic::{AtomicBool, AtomicI32, AtomicUsize, Ordering};
use std::sync::{Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant};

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
#[derive(Clone, Copy)]
struct Size {
    cx: i32,
    cy: i32,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct BlendFunction {
    blend_op: u8,
    blend_flags: u8,
    source_constant_alpha: u8,
    alpha_format: u8,
}

#[repr(C)]
struct BitmapInfoHeader {
    bi_size: u32,
    bi_width: i32,
    bi_height: i32,
    bi_planes: u16,
    bi_bit_count: u16,
    bi_compression: u32,
    bi_size_image: u32,
    bi_x_pels_per_meter: i32,
    bi_y_pels_per_meter: i32,
    bi_clr_used: u32,
    bi_clr_important: u32,
}

#[repr(C)]
struct BitmapInfo {
    bmi_header: BitmapInfoHeader,
    bmi_colors: [u32; 1],
}

type EnumWindowsProc = unsafe extern "system" fn(HWnd, LParam) -> i32;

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
    fn GetCurrentProcessId() -> u32;
    fn GetTickCount() -> u32;
    fn GetLastError() -> u32;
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
    fn UpdateLayeredWindow(
        hwnd: HWnd,
        hdc_dst: HDc,
        ppt_dst: *const Point,
        psize: *const Size,
        hdc_src: HDc,
        ppt_src: *const Point,
        cr_key: u32,
        pblend: *const BlendFunction,
        dw_flags: u32,
    ) -> i32;
    fn GetDC(hwnd: HWnd) -> HDc;
    fn ReleaseDC(hwnd: HWnd, hdc: HDc) -> c_int;
    fn EnumWindows(lp_enum_func: EnumWindowsProc, l_param: LParam) -> i32;
    fn GetWindowThreadProcessId(hwnd: HWnd, lpdw_process_id: *mut u32) -> u32;
    fn GetForegroundWindow() -> HWnd;
    fn IsWindowVisible(hwnd: HWnd) -> i32;
    fn IsIconic(hwnd: HWnd) -> i32;
    fn GetClientRect(hwnd: HWnd, lp_rect: *mut Rect) -> i32;
    fn ClientToScreen(hwnd: HWnd, lp_point: *mut Point) -> i32;
    fn GetClassNameA(hwnd: HWnd, lp_class_name: *mut c_char, n_max_count: c_int) -> c_int;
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
    fn CreateCompatibleDC(hdc: HDc) -> HDc;
    fn DeleteDC(hdc: HDc) -> i32;
    fn CreateDIBSection(
        hdc: HDc,
        pbmi: *const BitmapInfo,
        usage: u32,
        ppv_bits: *mut *mut c_void,
        h_section: *mut c_void,
        offset: u32,
    ) -> HGdiObj;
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
const SWP_NOSIZE: u32 = 0x0001;
const SWP_NOMOVE: u32 = 0x0002;
const SWP_NOACTIVATE: u32 = 0x0010;
const SWP_SHOWWINDOW: u32 = 0x0040;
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
static ARROW_THREAD_STARTED: AtomicBool = AtomicBool::new(false);
static MENU_OPEN: AtomicBool = AtomicBool::new(false);
static LAST_RACE_SIG: AtomicUsize = AtomicUsize::new(0);

// --- Native In-Game Menu Options (Reverse Track, AI Difficulty, UI Scale) + Hooks ---
const PAGE_EXECUTE_READWRITE: u32 = 0x40;
const PAGE_READWRITE: u32 = 0x04;
const INVALID_FILE_ATTRIBUTES: u32 = 0xFFFF_FFFF;

const VA_IAT_CREATE_FILE_A: usize = 0x004C_D120;
const VA_MENU_ADD_ITEM: usize = 0x0041_8900;
const VA_MENU_GET_ITEM: usize = 0x0041_9710;
const VA_MENU_CALC_POS: usize = 0x0041_78C0;
const VA_CALL_MENU_POS_1: usize = 0x0041_92D9;
const VA_CALL_MENU_POS_2: usize = 0x0041_9879;
const VA_SR_AFTER_TRACK: usize = 0x0043_1D01;
const VA_SR_AFTER_OPP: usize = 0x0043_1E02;
const VA_SR_SPACER_CALL: usize = 0x0043_1E2C;
const VA_TT_AFTER_TRACK: usize = 0x0043_1AF8;
const VA_RACE_ADD_CAR: usize = 0x0045_38C0;
const VA_QR_ADD_AI_1: usize = 0x0043_9F5F;
const VA_QR_ADD_AI_2: usize = 0x0043_9FB4;
const VA_QR_ADD_PLAYER: usize = 0x0043_9FD3;
const VA_HUD_ANCHOR_5: usize = 0x0045_7870;
const VA_HUD_ANCHOR_4: usize = 0x0045_7940;
const VA_FONT_DRAW_TEXT: usize = 0x0047_A0C0;
const VA_FONT_DRAW_SPRITES: usize = 0x0047_AB80;
const VA_CALL_MINIMAP_SPRITES: usize = 0x0041_B8DA;
const VA_CALL_COUNTDOWN_TEXT: usize = 0x0045_A1CB;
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

const UI_SCALES: [f32; 5] = [1.00, 1.25, 1.50, 1.75, 2.00];
const AI_TIER_DIRS: [&str; 5] = ["easy", "normal", "hard", "expert", "nightmare"];

static HOOKS_INSTALLED: AtomicBool = AtomicBool::new(false);
static INI_LOADED: AtomicBool = AtomicBool::new(false);
static ORIG_CREATE_FILE_A: AtomicUsize = AtomicUsize::new(0);
static ORIG_D3D_44: AtomicUsize = AtomicUsize::new(0);
static ORIG_D3D_4C: AtomicUsize = AtomicUsize::new(0);
static ORIG_D3D_50: AtomicUsize = AtomicUsize::new(0);

static IN_GAME_REVERSE: AtomicI32 = AtomicI32::new(0);       // 0=NORMAL, 1=REVERSE
static IN_GAME_AI_TIER: AtomicI32 = AtomicI32::new(1);       // 0=EASY, 1=OEM, 2=HARD, 3=EXPERT, 4=NIGHTMARE
static IN_GAME_START_POS: AtomicI32 = AtomicI32::new(0);     // 0=BACK(OEM), 1=MIDDLE, 2=FRONT(POLE), 3=RANDOM
static IN_GAME_UI_SCALE_IDX: AtomicI32 = AtomicI32::new(2);  // 0=100%, 1=125%, 2=150%, 3=175%, 4=200%

static SR_ITEM_REVERSE: AtomicUsize = AtomicUsize::new(0);
static TT_ITEM_REVERSE: AtomicUsize = AtomicUsize::new(0);
static SR_ITEM_AI: AtomicUsize = AtomicUsize::new(0);
static SR_ITEM_START_POS: AtomicUsize = AtomicUsize::new(0);
static SR_ITEM_SCALE: AtomicUsize = AtomicUsize::new(0);
static LAST_DOTS_FLIPPED_RACE: AtomicUsize = AtomicUsize::new(0);
static SPAWN_QUEUE: OnceLock<Mutex<Vec<(usize, usize, usize)>>> = OnceLock::new();

// Static null-terminated C strings for native in-game menu spinners
static LBL_DIRECTION: &[u8] = b"DIRECTION\0";
static HLP_DIRECTION: &[u8] = b"Drive track forward or in reverse.\0";
static OPT_DIR_0: &[u8] = b"NORMAL\0";
static OPT_DIR_1: &[u8] = b"REVERSE\0";
static mut OPTS_DIRECTION: [*const c_char; 2] = [ptr::null(); 2];

static LBL_AI_SKILL: &[u8] = b"AI SKILL\0";
static HLP_AI_SKILL: &[u8] = b"Select AI opponent difficulty level.\0";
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

static LBL_UI_SCALE: &[u8] = b"UI SCALE\0";
static HLP_UI_SCALE: &[u8] = b"Scale HUD and menus for HD displays.\0";
static OPT_SC_0: &[u8] = b"100%\0";
static OPT_SC_1: &[u8] = b"125%\0";
static OPT_SC_2: &[u8] = b"150%\0";
static OPT_SC_3: &[u8] = b"175%\0";
static OPT_SC_4: &[u8] = b"200%\0";
static mut OPTS_UI_SCALE: [*const c_char; 5] = [ptr::null(); 5];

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
                        "ui_scale" => IN_GAME_UI_SCALE_IDX.store(val.clamp(0, 4), Ordering::Relaxed),
                        _ => {}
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
    let sc = IN_GAME_UI_SCALE_IDX.load(Ordering::Relaxed).clamp(0, 4);
    let body = format!("reverse={}\nai_difficulty={}\nstart_pos={}\nui_scale={}\n", rev, ai, sp, sc);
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

    let sr_ai = SR_ITEM_AI.load(Ordering::Relaxed);
    if sr_ai != 0 && IsBadReadPtr((sr_ai + 0x28) as *const c_void, 4) == 0 {
        let v = *((sr_ai + 0x28) as *const i32);
        let cur = IN_GAME_AI_TIER.load(Ordering::Relaxed);
        if v != cur && (0..=4).contains(&v) {
            IN_GAME_AI_TIER.store(v, Ordering::Relaxed);
            changed = true;
        }
    }

    let sr_sp = SR_ITEM_START_POS.load(Ordering::Relaxed);
    if sr_sp != 0 && IsBadReadPtr((sr_sp + 0x28) as *const c_void, 4) == 0 {
        let v = *((sr_sp + 0x28) as *const i32);
        let cur = IN_GAME_START_POS.load(Ordering::Relaxed);
        if v != cur && (0..=3).contains(&v) {
            IN_GAME_START_POS.store(v, Ordering::Relaxed);
            changed = true;
        }
    }

    let sr_sc = SR_ITEM_SCALE.load(Ordering::Relaxed);
    if sr_sc != 0 && IsBadReadPtr((sr_sc + 0x28) as *const c_void, 4) == 0 {
        let v = *((sr_sc + 0x28) as *const i32);
        let cur = IN_GAME_UI_SCALE_IDX.load(Ordering::Relaxed);
        if v != cur && (0..=4).contains(&v) {
            IN_GAME_UI_SCALE_IDX.store(v, Ordering::Relaxed);
            changed = true;
        }
    }

    if changed {
        save_mod_ini();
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
                let tier_idx = IN_GAME_AI_TIER.load(Ordering::Relaxed).clamp(0, 4) as usize;
                let tier_dir = AI_TIER_DIRS[tier_idx];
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
    if count == 0 {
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
    OPTS_UI_SCALE = [
        OPT_SC_0.as_ptr() as *const c_char,
        OPT_SC_1.as_ptr() as *const c_char,
        OPT_SC_2.as_ptr() as *const c_char,
        OPT_SC_3.as_ptr() as *const c_char,
        OPT_SC_4.as_ptr() as *const c_char,
    ];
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

    let add_fn: MenuAddItemFn = std::mem::transmute(VA_MENU_ADD_ITEM);
    add_fn(menu, 0, id, label, flags, item_type, help)
}

// Single Race: insert AI SKILL + START POS right below OPPONENTS (before WEATHER)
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
    let it_ai = add_spinner_row(menu, 201, LBL_AI_SKILL, HLP_AI_SKILL, ptr::addr_of!(OPTS_AI_SKILL) as *const *const c_char, 5, ai);
    let it_sp = add_spinner_row(menu, 203, LBL_START_POS, HLP_START_POS, ptr::addr_of!(OPTS_START_POS) as *const *const c_char, 4, sp);
    SR_ITEM_AI.store(it_ai, Ordering::Relaxed);
    SR_ITEM_START_POS.store(it_sp, Ordering::Relaxed);

    let add_fn: MenuAddItemFn = std::mem::transmute(VA_MENU_ADD_ITEM);
    add_fn(menu, 0, id, label, flags, item_type, help)
}

// Single Race: insert UI SCALE right below WEATHER (before spacer + BACK)
unsafe extern "fastcall" fn hook_sr_spacer(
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
    let it_sc = add_spinner_row(menu, 202, LBL_UI_SCALE, HLP_UI_SCALE, ptr::addr_of!(OPTS_UI_SCALE) as *const *const c_char, 5, sc);
    SR_ITEM_SCALE.store(it_sc, Ordering::Relaxed);
    log_debug(&format!(
        "[BSR Mod] Injected categorized Single Race menu: DIRECTION, AI SKILL, START POS, UI SCALE (0x{:X})",
        it_sc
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

unsafe extern "fastcall" fn hook_qr_flush_player(
    race: usize,
    _edx: usize,
    player: usize,
    mode: usize,
) -> u8 {
    ensure_ini_loaded();
    sync_menu_spinner_values();

    let mut entries: Vec<(usize, usize, usize)> = Vec::new();
    let q_lock = SPAWN_QUEUE.get_or_init(|| Mutex::new(Vec::with_capacity(32)));
    if let Ok(mut q) = q_lock.lock() {
        entries.extend(q.drain(..).filter(|e| e.0 == race));
    }

    let total = entries.len() + 1;
    let sp_mode = IN_GAME_START_POS.load(Ordering::Relaxed).clamp(0, 3);
    let target = match sp_mode {
        1 => (total - 1) / 2,                        // MIDDLE (exact center of actual field!)
        2 => 0,                                      // FRONT (Pole Position P1!)
        3 => (GetTickCount() as usize) % total,      // RANDOM (always within 0..total-1!)
        _ => total - 1,                              // BACK (OEM last slot)
    };
    entries.insert(target, (race, player, mode));

    let label = ["BACK", "MIDDLE", "FRONT", "RANDOM"][sp_mode as usize];
    log_debug(&format!(
        "[BSR Mod] QuickRace Grid: total={} cars, Player1 placed at P{} ({})",
        total,
        target + 1,
        label
    ));

    let add_car: RaceAddCarFn = std::mem::transmute(VA_RACE_ADD_CAR);
    let mut last_ret = 1u8;
    for (r, p, m) in entries {
        last_ret = add_car(r, 0, p, m);
    }

    let want_rev = IN_GAME_REVERSE.load(Ordering::Relaxed) != 0;
    sync_race_minimap_dots(race, want_rev);
    last_ret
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
    orig50(
        this, 0, tex, count,
        nxs.as_ptr(), nys.as_ptr(),
        zxs.as_ptr(), zxs.as_ptr(),
        sws.as_ptr(), shs.as_ptr(),
        dws.as_ptr(), dhs.as_ptr(),
    );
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
    orig50(
        this, 0, tex, count,
        nxs.as_ptr(), nys.as_ptr(),
        src_x, src_y, u2s.as_ptr(), v2s.as_ptr(),
        dws.as_ptr(), dhs.as_ptr(),
    );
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
    orig50(
        this, 0, tex, count,
        nxs.as_ptr(), nys.as_ptr(),
        src_x, src_y, src_w, src_h,
        dws.as_ptr(), dhs.as_ptr(),
    );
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

    let screen_h = *((renderer + 0x10) as *const i32) as f32;
    let ui_s = current_ui_scale();
    let mut cars: [(f32, f32, f32, u32, u8); 36] = [(0.0, 0.0, 0.0, 0, 0); 36];
    let mut n_cars = 0usize;
    for i in 0..count {
        let base = MM_BSS_ITEMS + i * 16;
        if let (Some(sx), Some(sy), Some(ang), Some(role)) = (
            safe_read_f32(base),
            safe_read_f32(base + 4),
            safe_read_f32(base + 8),
            safe_read_u32(base + 12),
        ) {
            if sx.is_finite() && sy.is_finite() {
                let (_, _, prio) = role_argb_and_radius(role);
                cars[n_cars] = (sx, sy, if ang.is_finite() { ang } else { 0.0 }, role, prio);
                n_cars += 1;
            }
        }
    }
    if n_cars == 0 {
        return;
    }
    cars[..n_cars].sort_by_key(|c| c.4);

    let mut verts: Vec<D3dTlVertex> = Vec::with_capacity(n_cars * 12);
    for &(sx, sy, ang, role, _) in &cars[..n_cars] {
        let (argb, base_r, _) = role_argb_and_radius(role);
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
    }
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
    if *(VA_SR_SPACER_CALL as *const u8) != 0xE8 || *(VA_HUD_ANCHOR_4 as *const u8) != 0x83 {
        return;
    }
    // 1. IAT CreateFileA hook (Reverse track + AI presets redirector)
    let orig_cf = patch_ptr(VA_IAT_CREATE_FILE_A, hook_create_file_a as *const () as usize);
    ORIG_CREATE_FILE_A.store(orig_cf, Ordering::Relaxed);

    // 2. Native categorized menu injection hooks (Single Race + Time Trial)
    patch_rel32(VA_SR_AFTER_TRACK, 0xE8, hook_sr_after_track as *const () as usize);
    patch_rel32(VA_SR_AFTER_OPP, 0xE8, hook_sr_after_opp as *const () as usize);
    patch_rel32(VA_SR_SPACER_CALL, 0xE8, hook_sr_spacer as *const () as usize);
    patch_rel32(VA_TT_AFTER_TRACK, 0xE8, hook_tt_after_track as *const () as usize);

    // 2b. Quick Race Starting Grid Position hooks (BACK / MIDDLE / FRONT / RANDOM)
    patch_rel32(VA_QR_ADD_AI_1, 0xE8, hook_qr_queue_ai as *const () as usize);
    patch_rel32(VA_QR_ADD_AI_2, 0xE8, hook_qr_queue_ai as *const () as usize);
    patch_rel32(VA_QR_ADD_PLAYER, 0xE8, hook_qr_flush_player as *const () as usize);

    // 3. UI / HUD scaling hooks (HUD anchors 0x457870/0x457940 + Menu::CalcWindowPos + D3D 2D vtable)
    for &site in &VA_CALLS_HUD_ANCHOR_5 {
        patch_rel32(site, 0xE8, hook_hud_anchor_5 as *const () as usize);
    }
    for &site in &VA_CALLS_HUD_ANCHOR_4 {
        patch_rel32(site, 0xE8, hook_hud_anchor_4 as *const () as usize);
    }
    patch_rel32(VA_CALL_COUNTDOWN_TEXT, 0xE8, hook_draw_countdown_text as *const () as usize);
    patch_rel32(VA_CALL_MINIMAP_SPRITES, 0xE8, hook_minimap_draw_sprites as *const () as usize);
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
        log_debug("=== BSR Diagnostic & Crash Logger v0.9 initialized ===");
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

        show_toast("BSR Live Mod Menu v0.4 gotowe! [Insert]");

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

// --- Smooth 60 FPS Continuous-Angle HD Minimap Arrows Overlay (reads Data\minimap_arrow.tga) ---

const MM_BSS_PUB_CNT: usize = 0x0052_6D3C;
const MM_BSS_SEQ: usize = 0x0052_6D40;
const MM_BSS_ITEMS: usize = 0x0052_6D48;
const MM_OVL_W: i32 = 960;
const MM_OVL_H: i32 = 600;
const ULW_ALPHA: u32 = 0x02;
const AC_SRC_OVER: u8 = 0x00;
const AC_SRC_ALPHA: u8 = 0x01;

struct ArrowSprite {
    w: usize,
    h: usize,
    rgba: Vec<u8>,
}

fn load_arrow_tga() -> ArrowSprite {
    if let Ok(raw) = std::fs::read("Data\\minimap_arrow.tga") {
        if raw.len() >= 18 {
            let id_len = raw[0] as usize;
            let img_type = raw[2];
            let w = u16::from_le_bytes([raw[12], raw[13]]) as usize;
            let h = u16::from_le_bytes([raw[14], raw[15]]) as usize;
            let bpp = raw[16];
            let desc = raw[17];
            let off = 18 + id_len;
            if img_type == 2 && bpp == 32 && w > 0 && h > 0 && w <= 128 && h <= 128 && raw.len() >= off + w * h * 4 {
                let top_down = (desc & 0x20) != 0;
                let mut rgba = vec![0u8; w * h * 4];
                for y in 0..h {
                    let sy = if top_down { y } else { h - 1 - y };
                    for x in 0..w {
                        let s = off + (sy * w + x) * 4;
                        let d = (y * w + x) * 4;
                        rgba[d] = raw[s + 2];     // R
                        rgba[d + 1] = raw[s + 1]; // G
                        rgba[d + 2] = raw[s];     // B
                        rgba[d + 3] = raw[s + 3]; // A
                    }
                }
                log_debug(&format!("[MinimapHD] Loaded Data\\minimap_arrow.tga ({}x{})", w, h));
                return ArrowSprite { w, h, rgba };
            }
        }
    }
    let w = 32usize;
    let h = 32usize;
    let mut rgba = vec![0u8; w * h * 4];
    for y in 0..h {
        for x in 0..w {
            let px = x as f32 - 15.5;
            let py = (y as f32 - 15.5).abs();
            let in_o = px <= 13.0 && px >= -10.5 && py <= (13.0 - px) * 0.48 && (px > -5.5 || py > (-5.5 - px) * 1.4);
            let in_i = px <= 9.5 && px >= -8.0 && py <= (9.5 - px) * 0.44 && (px > -3.5 || py > (-3.5 - px) * 1.4);
            if in_o {
                let v = if in_i { 255u8 } else { 20u8 };
                let d = (y * w + x) * 4;
                rgba[d] = v;
                rgba[d + 1] = v;
                rgba[d + 2] = v;
                rgba[d + 3] = 255;
            }
        }
    }
    ArrowSprite { w, h, rgba }
}

struct EnumState {
    pid: u32,
    found: HWnd,
    best_area: i64,
}

unsafe extern "system" fn enum_game_win_cb(hwnd: HWnd, lparam: LParam) -> i32 {
    let st = &mut *(lparam as *mut EnumState);
    if IsWindowVisible(hwnd) == 0 {
        return 1;
    }
    let mut wpid: u32 = 0;
    GetWindowThreadProcessId(hwnd, &mut wpid);
    if wpid != st.pid {
        return 1;
    }
    let mut cls = [0u8; 64];
    let n = GetClassNameA(hwnd, cls.as_mut_ptr() as *mut c_char, 63) as usize;
    let cname = std::str::from_utf8(&cls[..n]).unwrap_or("");
    if cname == "BSRModMenuNumpad" || cname == "BSRMinimapArrowsHD" {
        return 1;
    }
    let mut rc = Rect { left: 0, top: 0, right: 0, bottom: 0 };
    if GetClientRect(hwnd, &mut rc) != 0 {
        let w = (rc.right - rc.left) as i64;
        let h = (rc.bottom - rc.top) as i64;
        if w >= 320 && h >= 200 && w * h > st.best_area {
            st.best_area = w * h;
            st.found = hwnd;
        }
    }
    1
}

unsafe fn find_game_hwnd(pid: u32) -> HWnd {
    let mut st = EnumState { pid, found: ptr::null_mut(), best_area: 0 };
    EnumWindows(enum_game_win_cb, (&mut st as *mut EnumState) as LParam);
    st.found
}

fn role_tint_and_size(role: u32) -> ((f32, f32, f32), f32, u8) {
    match role {
        0x34 => ((0.12, 0.96, 0.30), 19.0, 4), // Player: Bright Green (always on top!)
        0x52 => ((0.98, 0.16, 0.22), 18.0, 3), // Leader #1: Bright Red
        0x48 => ((1.00, 0.84, 0.10), 17.0, 2), // Ahead of player: Bright Gold
        0x3E => ((0.22, 0.62, 1.00), 17.0, 1), // Behind player: Vibrant Blue
        _    => ((0.95, 0.97, 1.00), 14.5, 0), // Other AI: Crisp White
    }
}

fn blit_rotated_arrow(
    dst: &mut [u32],
    dw: i32,
    dh: i32,
    spr: &ArrowSprite,
    cx: f32,
    cy: f32,
    angle: f32,
    tint: (f32, f32, f32),
    dst_size: f32,
) {
    if !cx.is_finite() || !cy.is_finite() {
        return;
    }
    let ang = if angle.is_finite() { angle } else { 0.0 };
    let half = dst_size * 0.62;
    let x0 = ((cx - half).floor() as i32).max(0);
    let x1 = ((cx + half).ceil() as i32).min(dw - 1);
    let y0 = ((cy - half).floor() as i32).max(0);
    let y1 = ((cy + half).ceil() as i32).min(dh - 1);
    if x0 > x1 || y0 > y1 {
        return;
    }
    let cos_a = ang.cos();
    let sin_a = ang.sin();
    let scale = (spr.w as f32) / dst_size;
    let sw_f = spr.w as f32;
    let sh_f = spr.h as f32;
    let sw = spr.w as i32;
    let sh = spr.h as i32;

    for py in y0..=y1 {
        let ry = (py as f32 + 0.5) - cy;
        for px in x0..=x1 {
            let rx = (px as f32 + 0.5) - cx;
            let ux = (rx * cos_a + ry * sin_a) * scale + sw_f * 0.5 - 0.5;
            let uy = (-rx * sin_a + ry * cos_a) * scale + sh_f * 0.5 - 0.5;
            let ix = ux.floor() as i32;
            let iy = uy.floor() as i32;
            if ix < -1 || iy < -1 || ix >= sw || iy >= sh {
                continue;
            }
            let fx = ux - ix as f32;
            let fy = uy - iy as f32;

            let sample = |sx: i32, sy: i32| -> [f32; 4] {
                if sx < 0 || sy < 0 || sx >= sw || sy >= sh {
                    [0.0; 4]
                } else {
                    let o = ((sy as usize) * spr.w + (sx as usize)) * 4;
                    [
                        spr.rgba[o] as f32,
                        spr.rgba[o + 1] as f32,
                        spr.rgba[o + 2] as f32,
                        spr.rgba[o + 3] as f32,
                    ]
                }
            };
            let c00 = sample(ix, iy);
            let c10 = sample(ix + 1, iy);
            let c01 = sample(ix, iy + 1);
            let c11 = sample(ix + 1, iy + 1);
            let w00 = (1.0 - fx) * (1.0 - fy);
            let w10 = fx * (1.0 - fy);
            let w01 = (1.0 - fx) * fy;
            let w11 = fx * fy;

            let sa = (c00[3] * w00 + c10[3] * w10 + c01[3] * w01 + c11[3] * w11) / 255.0;
            if sa <= 0.01 {
                continue;
            }
            let sr = (c00[0] * w00 + c10[0] * w10 + c01[0] * w01 + c11[0] * w11) * tint.0;
            let sg = (c00[1] * w00 + c10[1] * w10 + c01[1] * w01 + c11[1] * w11) * tint.1;
            let sb = (c00[2] * w00 + c10[2] * w10 + c01[2] * w01 + c11[2] * w11) * tint.2;

            let idx = (py * dw + px) as usize;
            let dp = dst[idx];
            let db = (dp & 0xFF) as f32;
            let dg = ((dp >> 8) & 0xFF) as f32;
            let dr = ((dp >> 16) & 0xFF) as f32;
            let da = ((dp >> 24) & 0xFF) as f32;

            let inv = 1.0 - sa;
            let ob = (sb * sa + db * inv).min(255.0) as u32;
            let og = (sg * sa + dg * inv).min(255.0) as u32;
            let or = (sr * sa + dr * inv).min(255.0) as u32;
            let oa = (sa * 255.0 + da * inv).min(255.0) as u32;
            dst[idx] = (oa << 24) | (or << 16) | (og << 8) | ob;
        }
    }
}

unsafe extern "system" fn arrow_wnd_proc(hwnd: HWnd, msg: u32, w: WParam, l: LParam) -> LResult {
    DefWindowProcA(hwnd, msg, w, l)
}

fn start_minimap_arrow_thread() {
    if ARROW_THREAD_STARTED.swap(true, Ordering::SeqCst) {
        return;
    }
    thread::spawn(|| unsafe {
        let sprite = load_arrow_tga();
        let hinst = GetModuleHandleA(ptr::null());
        let cls_name = b"BSRMinimapArrowsHD\0";
        let wc = WndClassA {
            style: 0,
            lpfn_wnd_proc: arrow_wnd_proc,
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
            b"BSR HD Arrows\0".as_ptr() as *const c_char,
            WS_POPUP,
            0,
            0,
            MM_OVL_W,
            MM_OVL_H,
            ptr::null_mut(),
            ptr::null_mut(),
            hinst,
            ptr::null_mut(),
        );
        if hwnd.is_null() {
            log_debug(&format!("[MinimapHD] ERROR: CreateWindowExA failed, err={}", GetLastError()));
            return;
        }

        let screen_dc = GetDC(ptr::null_mut());
        let mem_dc = CreateCompatibleDC(screen_dc);
        let bmi = BitmapInfo {
            bmi_header: BitmapInfoHeader {
                bi_size: std::mem::size_of::<BitmapInfoHeader>() as u32,
                bi_width: MM_OVL_W,
                bi_height: -MM_OVL_H,
                bi_planes: 1,
                bi_bit_count: 32,
                bi_compression: 0,
                bi_size_image: 0,
                bi_x_pels_per_meter: 0,
                bi_y_pels_per_meter: 0,
                bi_clr_used: 0,
                bi_clr_important: 0,
            },
            bmi_colors: [0],
        };
        let mut bits_ptr: *mut c_void = ptr::null_mut();
        let hbmp = CreateDIBSection(mem_dc, &bmi, 0, &mut bits_ptr, ptr::null_mut(), 0);
        if hbmp.is_null() || bits_ptr.is_null() {
            log_debug(&format!("[MinimapHD] ERROR: CreateDIBSection failed, err={}", GetLastError()));
            DeleteDC(mem_dc);
            ReleaseDC(ptr::null_mut(), screen_dc);
            return;
        }
        let _old_bmp = SelectObject(mem_dc, hbmp);
        ReleaseDC(ptr::null_mut(), screen_dc);
        log_debug(&format!("[MinimapHD] Overlay ready: hwnd=0x{:X} hbmp=0x{:X}", hwnd as usize, hbmp as usize));

        let my_pid = GetCurrentProcessId();
        let mut game_hwnd: HWnd = ptr::null_mut();
        let mut last_seq: u32 = 0;
        let mut last_active: Option<Instant> = None;
        let mut visible = false;
        let mut logged_active = false;
        let mut logged_hidden = false;
        let mut logged_no_seq = false;
        let mut race_seen_at: Option<Instant> = None;
        let mut cars_buf: [(f32, f32, f32, u32, u8); 36] = [(0.0, 0.0, 0.0, 0, 0); 36];

        loop {
            let mut msg: Msg = std::mem::zeroed();
            while PeekMessageA(&mut msg, ptr::null_mut(), 0, 0, PM_REMOVE) != 0 {
                TranslateMessage(&msg);
                DispatchMessageA(&msg);
            }

            let seq = safe_read_u32(MM_BSS_SEQ).unwrap_or(0);
            if seq != last_seq && seq != 0 {
                last_seq = seq;
                last_active = Some(Instant::now());
            } else if seq == 0 && !logged_no_seq && LAST_RACE_SIG.load(Ordering::Relaxed) != 0 {
                let t0 = *race_seen_at.get_or_insert_with(Instant::now);
                if t0.elapsed() > Duration::from_secs(3) {
                    log_debug("[MinimapHD] WARN: Race active >3s but MM_BSS_SEQ=0 (minimap arrows cave not firing?)");
                    logged_no_seq = true;
                }
            }

            let is_racing = last_active
                .map(|t| t.elapsed() < Duration::from_millis(260))
                .unwrap_or(false);
            if is_racing {
                if game_hwnd.is_null() || IsWindowVisible(game_hwnd) == 0 {
                    game_hwnd = find_game_hwnd(my_pid);
                }
                let fg = GetForegroundWindow();
                let mut fg_pid: u32 = 0;
                if !fg.is_null() {
                    GetWindowThreadProcessId(fg, &mut fg_pid);
                }
                let iconic = !game_hwnd.is_null() && IsIconic(game_hwnd) != 0;
                let other_app_fg = fg_pid != 0 && fg_pid != my_pid;
                let show_ok = !iconic && !other_app_fg;
                if show_ok {
                    let count = safe_read_u32(MM_BSS_PUB_CNT).unwrap_or(0).min(36) as usize;
                    let mut n_cars = 0usize;
                    for i in 0..count {
                        let base = MM_BSS_ITEMS + i * 16;
                        if let (Some(sx), Some(sy), Some(ang), Some(role)) = (
                            safe_read_f32(base),
                            safe_read_f32(base + 4),
                            safe_read_f32(base + 8),
                            safe_read_u32(base + 12),
                        ) {
                            let (_tint, _sz, prio) = role_tint_and_size(role);
                            cars_buf[n_cars] = (sx, sy, ang, role, prio);
                            n_cars += 1;
                        }
                    }

                    cars_buf[..n_cars].sort_by_key(|c| c.4);

                    let mut pt_dst = Point { x: 0, y: 0 };
                    let mut rc = Rect { left: 0, top: 0, right: 0, bottom: 0 };
                    if !game_hwnd.is_null() {
                        ClientToScreen(game_hwnd, &mut pt_dst);
                        GetClientRect(game_hwnd, &mut rc);
                    }
                    let client_w = (rc.right - rc.left).max(1);
                    let client_h = (rc.bottom - rc.top).max(1);

                    let ui_s = current_ui_scale();
                    let pixels = std::slice::from_raw_parts_mut(bits_ptr as *mut u32, (MM_OVL_W * MM_OVL_H) as usize);
                    pixels.fill(0);

                    for &(sx, sy, ang, role, _prio) in &cars_buf[..n_cars] {
                        let (tint, sz, _) = role_tint_and_size(role);
                        // 4Space D3D renders into client_h with Y=0 at bottom (+3.0 virtual px centers on road)
                        let win_x = sx * ui_s;
                        let win_y = client_h as f32 - (sy + 3.0) * ui_s;
                        let win_ang = -ang;
                        let scaled_sz = sz * ui_s.powf(0.70);
                        blit_rotated_arrow(pixels, MM_OVL_W, MM_OVL_H, &sprite, win_x, win_y, win_ang, tint, scaled_sz);
                    }

                    let pt_src = Point { x: 0, y: 0 };
                    let sz_win = Size { cx: MM_OVL_W, cy: MM_OVL_H };
                    let blend = BlendFunction {
                        blend_op: AC_SRC_OVER,
                        blend_flags: 0,
                        source_constant_alpha: 255,
                        alpha_format: AC_SRC_ALPHA,
                    };
                    let ulw_ret = UpdateLayeredWindow(
                        hwnd,
                        ptr::null_mut(),
                        &pt_dst,
                        &sz_win,
                        mem_dc,
                        &pt_src,
                        0,
                        &blend,
                        ULW_ALPHA,
                    );
                    if !visible {
                        SetWindowPos(
                            hwnd,
                            HWND_TOPMOST,
                            0,
                            0,
                            0,
                            0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                        );
                        visible = true;
                    }
                    if !logged_active && n_cars > 0 {
                        let c0 = cars_buf[0];
                        let wx0 = c0.0 * ui_s;
                        let wy0 = client_h as f32 - c0.1 * ui_s;
                        let err = if ulw_ret == 0 { GetLastError() } else { 0 };
                        log_debug(&format!(
                            "[MinimapHD] ACTIVE: seq={} cars={} scale={:.2} pt=({},{}) rc=({}x{}) car0_win=({:.1},{:.1},ang={:.2},role=0x{:X}) ulw={} err={}",
                            seq, n_cars, ui_s, pt_dst.x, pt_dst.y,
                            client_w, client_h,
                            wx0, wy0, -c0.2, c0.3, ulw_ret, err
                        ));
                        logged_active = true;
                    }
                } else {
                    if !logged_hidden {
                        log_debug(&format!(
                            "[MinimapHD] HIDDEN: game_hwnd=0x{:X} iconic={} fg_pid={} my_pid={}",
                            game_hwnd as usize, iconic, fg_pid, my_pid
                        ));
                        logged_hidden = true;
                    }
                    if visible {
                        ShowWindow(hwnd, SW_HIDE);
                        visible = false;
                    }
                }
            } else if visible {
                ShowWindow(hwnd, SW_HIDE);
                visible = false;
            }

            thread::sleep(Duration::from_millis(16));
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
    (orig().init_data)(a1, a2, a3, a4)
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
    if model_id == 2 {
        maybe_log_race_diagnostics();
        apply_live_mods(model_data);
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

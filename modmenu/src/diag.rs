//! Hang and silent-exit diagnostics (OQ-10). Everything here only reads; nothing changes the game's behaviour.
//!
//! * **Watchdog.** A thread probes the game window with `WM_NULL` (`SendMessageTimeout`). When the window does not answer
//!   for about five seconds it writes `bsr_watchdog.log`: the registers and the stack (return addresses resolved to
//!   `module+offset`) of the window thread and of the thread that last entered one of our hooks, the state of every global
//!   mutex of the mod (`HELD` means some thread is blocked on it), and the CPU time of every thread. A DLL inside the
//!   process can read the stacks of its own threads even when the game runs elevated, which an external tool cannot.
//! * **Silent exit.** When the process ends (`DLL_PROCESS_DETACH` with a non-null `reserved`) the stack of the exiting
//!   thread is written the same way. The call chain below `ExitProcess` shows who ended the game (for example the Fortran
//!   runtime of `bamms_orig.dll`).
//! * **Breadcrumbs.** `enter(id)` records which of our hooks ran last, on which thread and when.
//!
//! The first phase of a report uses no heap: text is formatted into a fixed stack buffer and written with the file handle
//! that was opened when the watchdog started, so the report still works if the stuck thread owns the heap lock. Module
//! names come from a table captured earlier, so resolving an address takes no loader lock.

use super::*;
pub(crate) mod events;
use std::fmt::{self, Write as FmtWrite};
use std::sync::atomic::AtomicU32;
use std::sync::TryLockError;

#[allow(dead_code)]
mod ffi {
    use std::ffi::c_void;

    /// x86 `CONTEXT` (716 bytes). Offsets: Ebp 0xB4, Eip 0xB8, Esp 0xC4.
    #[repr(C)]
    pub struct Context32 {
        pub flags: u32,
        pub dr: [u32; 6],
        pub float: [u8; 112],
        pub seg: [u32; 4], // gs fs es ds
        pub edi: u32,
        pub esi: u32,
        pub ebx: u32,
        pub edx: u32,
        pub ecx: u32,
        pub eax: u32,
        pub ebp: u32,
        pub eip: u32,
        pub seg_cs: u32,
        pub eflags: u32,
        pub esp: u32,
        pub seg_ss: u32,
        pub ext: [u8; 512],
    }

    #[repr(C)]
    pub struct ThreadEntry32 {
        pub size: u32,
        pub usage: u32,
        pub tid: u32,
        pub owner_pid: u32,
        pub base_pri: i32,
        pub delta_pri: i32,
        pub flags: u32,
    }

    #[repr(C)]
    pub struct ModuleInfo {
        pub base: usize,
        pub size: u32,
        pub entry: usize,
    }

    #[link(name = "kernel32")]
    extern "system" {
        pub fn GetCurrentThreadId() -> u32;
        pub fn GetCurrentProcessId() -> u32;
        pub fn GetCurrentProcess() -> *mut c_void;
        pub fn ReadProcessMemory(process:*mut c_void, addr:*const c_void, out:*mut c_void, size:usize, read:*mut usize)->i32;
        pub fn OpenThread(access: u32, inherit: i32, tid: u32) -> *mut c_void;
        pub fn SuspendThread(h: *mut c_void) -> u32;
        pub fn ResumeThread(h: *mut c_void) -> u32;
        pub fn CloseHandle(h: *mut c_void) -> i32;
        pub fn CreateFileA(name: *const u8, access: u32, share: u32, sec: *const c_void, disp: u32, flags: u32, tmpl: *const c_void) -> *mut c_void;
        pub fn WriteFile(h: *mut c_void, buf: *const u8, n: u32, written: *mut u32, ov: *const c_void) -> i32;
        pub fn GetThreadContext(h: *mut c_void, ctx: *mut Context32) -> i32;
        pub fn GetThreadTimes(h: *mut c_void, c: *mut u64, e: *mut u64, k: *mut u64, u: *mut u64) -> i32;
        pub fn CreateToolhelp32Snapshot(flags: u32, pid: u32) -> *mut c_void;
        pub fn Thread32First(s: *mut c_void, te: *mut ThreadEntry32) -> i32;
        pub fn Thread32Next(s: *mut c_void, te: *mut ThreadEntry32) -> i32;
        pub fn K32EnumProcessModules(p: *mut c_void, out: *mut *mut c_void, cb: u32, needed: *mut u32) -> i32;
        pub fn K32GetModuleInformation(p: *mut c_void, m: *mut c_void, info: *mut ModuleInfo, cb: u32) -> i32;
        pub fn K32GetModuleBaseNameA(p: *mut c_void, m: *mut c_void, name: *mut u8, size: u32) -> u32;
    }

    #[link(name = "user32")]
    extern "system" {
        pub fn EnumWindows(cb: unsafe extern "system" fn(*mut c_void, isize) -> i32, l: isize) -> i32;
        pub fn GetWindowThreadProcessId(h: *mut c_void, pid: *mut u32) -> u32;
        pub fn IsWindowVisible(h: *mut c_void) -> i32;
        pub fn GetWindow(h: *mut c_void, cmd: u32) -> *mut c_void;
        pub fn SendMessageTimeoutW(
            h: *mut c_void,
            msg: u32,
            w: usize,
            l: isize,
            flags: u32,
            timeout: u32,
            res: *mut usize,
        ) -> isize;
    }
}

// --- breadcrumbs ---------------------------------------------------------------------------------------------------

pub(crate) const H_CALL_MODEL: u32 = 1;
pub(crate) const H_CP_UPDATE: u32 = 2;
pub(crate) const H_CP_EVENT: u32 = 3;
pub(crate) const H_HUD_DRAW: u32 = 4;
pub(crate) const H_MINIMAP: u32 = 5;
pub(crate) const H_CAMERA: u32 = 6;

static LAST_ENTER_ID: AtomicU32 = AtomicU32::new(0);
static LAST_ENTER_TICK: AtomicU32 = AtomicU32::new(0);
static LAST_ENTER_TID: AtomicU32 = AtomicU32::new(0);

fn hook_name(id: u32) -> &'static str {
    match id {
        H_CALL_MODEL => "bamms_CallModel",
        H_CP_UPDATE => "hook_cp_update_pos",
        H_CP_EVENT => "hook_cp_event",
        H_HUD_DRAW => "hook_hud_draw",
        H_MINIMAP => "hook_minimap_draw_sprites",
        H_CAMERA => "camera::hook_set_fov",
        _ => "none",
    }
}

/// Records that the calling thread entered one of our hooks. Cheap: three atomic stores.
pub(crate) fn enter(id: u32) {
    LAST_ENTER_ID.store(id, Ordering::Relaxed);
    LAST_ENTER_TICK.store(unsafe { GetTickCount() }.max(1), Ordering::Relaxed);
    LAST_ENTER_TID.store(unsafe { ffi::GetCurrentThreadId() }, Ordering::Relaxed);
}

// --- allocation-free text output -----------------------------------------------------------------------------------

struct StackBuf {
    buf: [u8; 768],
    len: usize,
}

impl StackBuf {
    fn new() -> Self {
        Self { buf: [0; 768], len: 0 }
    }
}

impl fmt::Write for StackBuf {
    fn write_str(&mut self, s: &str) -> fmt::Result {
        let b = s.as_bytes();
        let n = b.len().min(self.buf.len() - self.len);
        self.buf[self.len..self.len + n].copy_from_slice(&b[..n]);
        self.len += n;
        Ok(())
    }
}

/// Append-only handle to sr_watchdog.log, opened with raw Win32 calls so that writing never touches the heap.
struct Out(*mut c_void);

impl Out {
    fn open() -> Option<Out> {
        // FILE_APPEND_DATA, share read+write, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL
        let h = unsafe { ffi::CreateFileA(b"bsr_watchdog.log\0".as_ptr(), 0x4, 3, ptr::null(), 4, 0x80, ptr::null()) };
        if h.is_null() || h as isize == -1 { None } else { Some(Out(h)) }
    }
}

impl Drop for Out {
    fn drop(&mut self) {
        unsafe { ffi::CloseHandle(self.0) };
    }
}

fn emit(o: &Out, args: fmt::Arguments) {
    let mut sb = StackBuf::new();
    let _ = sb.write_fmt(args);
    let mut written = 0u32;
    unsafe { ffi::WriteFile(o.0, sb.buf.as_ptr(), sb.len as u32, &mut written, ptr::null()) };
}

macro_rules! out {
    ($f:expr, $($arg:tt)*) => { emit($f, format_args!($($arg)*)) };
}

// --- module table (captured once, read without locks) --------------------------------------------------------------

#[derive(Clone, Copy)]
struct ModEntry {
    base: usize,
    size: usize,
    name: [u8; 64],
    len: usize,
}

const MAX_MODS: usize = 160;

// Faults may arrive while the watchdog refreshes this snapshot. Never wait for it.
static MODS: Mutex<[ModEntry; MAX_MODS]> = Mutex::new([ModEntry { base: 0, size: 0, name: [0; 64], len: 0 }; MAX_MODS]);
static MOD_COUNT: AtomicUsize = AtomicUsize::new(0);

pub(crate) unsafe fn capture_modules() {
    let proc = ffi::GetCurrentProcess();
    let mut handles = [ptr::null_mut::<c_void>(); MAX_MODS];
    let mut needed = 0u32;
    if ffi::K32EnumProcessModules(proc, handles.as_mut_ptr(), (MAX_MODS * 4) as u32, &mut needed) == 0 {
        return;
    }
    let n = (needed as usize / 4).min(MAX_MODS);
    let Ok(mut table) = MODS.try_lock() else { return };
    for (i, &h) in handles.iter().enumerate().take(n) {
        let mut info = ffi::ModuleInfo { base: 0, size: 0, entry: 0 };
        ffi::K32GetModuleInformation(proc, h, &mut info, 12);
        let mut name = [0u8; 64];
        let len = (ffi::K32GetModuleBaseNameA(proc, h, name.as_mut_ptr(), 64) as usize).min(64);
        table[i] = ModEntry { base: info.base, size: info.size as usize, name, len };
    }
    MOD_COUNT.store(n, Ordering::Release);
}

/// `module+0xOFFSET` for an address, `?` when it lies in no known module.
struct Sym(usize);

impl fmt::Display for Sym {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if let Some((name, offset)) = events::early_module(self.0) {
            return write!(f, "{}+0x{:X}", name, offset);
        }
        let Ok(table) = MODS.try_lock() else { return write!(f, "?") };
        for e in &table[..MOD_COUNT.load(Ordering::Acquire)] {
            if self.0 >= e.base && self.0 < e.base + e.size {
                let name = std::str::from_utf8(&e.name[..e.len]).unwrap_or("?");
                return write!(f, "{}+0x{:X}", name, self.0 - e.base);
            }
        }
        write!(f, "?")
    }
}

fn in_module(addr: usize) -> bool {
    let Ok(table) = MODS.try_lock() else { return false };
    table[..MOD_COUNT.load(Ordering::Acquire)].iter().any(|e| addr >= e.base && addr < e.base + e.size)
}

/// Menu rows may already have been freed by the game during shutdown.
pub(crate) unsafe fn spinner_value(row:usize,opts:usize,count:i32)->Option<i32>{
    if row<0x10000 {return None;}
    let mut fields=[0u32;3];
    let mut read=0;
    if ffi::ReadProcessMemory(ffi::GetCurrentProcess(),row.checked_add(0x28)? as *const c_void,
        fields.as_mut_ptr().cast(),12,&mut read)==0 || read!=12 || fields[1]!=count as u32 || fields[2] as usize!=opts {
        return None;
    }
    Some(fields[0] as i32)
}

/// True when the bytes just before `v` look like a `call` instruction, i.e. `v` is a plausible return address.
unsafe fn looks_like_return(v: usize) -> bool {
    // A module may already have unloaded during shutdown. Avoid probing stale stack candidates with IsBadReadPtr.
    let mut bytes=[0u8;8];
    let mut read=0;
    if v < 0x10008 || ffi::ReadProcessMemory(ffi::GetCurrentProcess(),(v-8) as *const c_void,
        bytes.as_mut_ptr().cast(),8,&mut read)==0 || read!=8 {
        return false;
    }
    let b = |i: usize| bytes[i];
    b(3) == 0xE8 // call rel32
        || (b(2) == 0xFF && b(3) == 0x15) // call [abs32]
        || (b(6) == 0xFF && (0xD0..=0xD7).contains(&b(7))) // call reg
        || b(5) == 0xFF // call [reg+disp8]
        || b(4) == 0xFF // call [reg+disp32] / sib forms
}

const STACK_BYTES: usize = 0x800;

/// Copies up to `STACK_BYTES` from `esp` into `out`; returns the number of bytes that were readable.
unsafe fn read_stack(esp: usize, out: &mut [u8; STACK_BYTES]) -> usize {
    let mut n = 0;
    while n < STACK_BYTES {
        let chunk = 0x100usize.min(STACK_BYTES - n);
        if IsBadReadPtr((esp + n) as *const c_void, chunk) != 0 {
            break;
        }
        ptr::copy_nonoverlapping((esp + n) as *const u8, out.as_mut_ptr().add(n), chunk);
        n += chunk;
    }
    n
}

/// Return-address candidates found on a stack copy. `loose` also lists module addresses that are not preceded by a
/// `call` (marked with a space instead of `*`); the strict mode is enough for a hung window thread, the loose one is
/// used at process exit, where the strict mode found nothing in the first test.
unsafe fn write_frames(f: &Out, stack: &[u8; STACK_BYTES], n: usize, max: usize, loose: bool) {
    let mut shown = 0;
    let mut i = 0;
    while i + 4 <= n && shown < max {
        let v = u32::from_le_bytes([stack[i], stack[i + 1], stack[i + 2], stack[i + 3]]) as usize;
        if in_module(v) {
            let call = looks_like_return(v);
            if call || loose {
                out!(f, "   {}[esp+0x{:03X}] 0x{:08X}  {}\n", if call { '*' } else { ' ' }, i, v, Sym(v));
                shown += 1;
            }
        }
        i += 4;
    }
}

// --- reports -------------------------------------------------------------------------------------------------------

/// Registers and stack of one thread of this process (suspended only while its context and stack are copied).
unsafe fn report_thread(f: &Out, label: &str, tid: u32) {
    // THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT | THREAD_QUERY_INFORMATION
    let h = ffi::OpenThread(0x0002 | 0x0008 | 0x0040, 0, tid);
    if h.is_null() {
        out!(f, "{} tid={}: OpenThread failed\n", label, tid);
        return;
    }
    let mut ctx: ffi::Context32 = std::mem::zeroed();
    ctx.flags = 0x0001_0000 | 0x1 | 0x2 | 0x4; // CONTEXT_i386 | CONTROL | INTEGER | SEGMENTS
    let mut stack = [0u8; STACK_BYTES];
    ffi::SuspendThread(h);
    let got = ffi::GetThreadContext(h, &mut ctx);
    let n = if got != 0 { read_stack(ctx.esp as usize, &mut stack) } else { 0 };
    ffi::ResumeThread(h);
    ffi::CloseHandle(h);
    if got == 0 {
        out!(f, "{} tid={}: GetThreadContext failed\n", label, tid);
        return;
    }
    out!(f, "{} tid={}  EIP=0x{:08X} ({})  ESP=0x{:08X}  EBP=0x{:08X}\n", label, tid, ctx.eip, Sym(ctx.eip as usize), ctx.esp, ctx.ebp);
    out!(
        f,
        "    EAX={:08X} EBX={:08X} ECX={:08X} EDX={:08X} ESI={:08X} EDI={:08X}\n",
        ctx.eax, ctx.ebx, ctx.ecx, ctx.edx, ctx.esi, ctx.edi
    );
    write_frames(f, &stack, n, 28, false);
}

fn mutex_state<T>(cell: &OnceLock<Mutex<T>>) -> &'static str {
    match cell.get() {
        None => "not created",
        Some(m) => match m.try_lock() {
            Ok(_) => "free",
            Err(TryLockError::WouldBlock) => "HELD",
            Err(TryLockError::Poisoned(_)) => "poisoned",
        },
    }
}

pub(crate) fn mutex_status<T>(cell: &OnceLock<Mutex<T>>) -> &'static str {
    mutex_state(cell)
}

unsafe fn write_mutexes(f: &Out) {
    out!(
        f,
        "  mutexes: CONFIG={} BASELINES={} MID_TORQUE={} ELIM={} LAP_TELEM={} SPAWN_QUEUE={} CALLMODEL_SEEN={} AI_PHYS_LOGGED={} classes={} sectors={} teams={}\n",
        mutex_state(&CONFIG),
        mutex_state(&BASELINES),
        mutex_state(&MID_TORQUE_STATE),
        mutex_state(&ELIM_STATE),
        mutex_state(&LAP_TELEM),
        mutex_state(&SPAWN_QUEUE),
        mutex_state(&CALLMODEL_SEEN),
        mutex_state(&AI_PHYS_LOGGED),
        classes::lock_status(),
        sectors::lock_status(),
        teams::lock_status()
    );
}

/// CPU time of every thread of the process, with the change since the previous report.
unsafe fn write_thread_cpu(f: &Out, prev: &mut Vec<(u32, u64)>) {
    let snap = ffi::CreateToolhelp32Snapshot(0x4, 0);
    if snap.is_null() || snap as isize == -1 {
        return;
    }
    let pid = ffi::GetCurrentProcessId();
    let mut te: ffi::ThreadEntry32 = std::mem::zeroed();
    te.size = std::mem::size_of::<ffi::ThreadEntry32>() as u32;
    let mut now: Vec<(u32, u64)> = Vec::new();
    let mut ok = ffi::Thread32First(snap, &mut te);
    while ok != 0 {
        if te.owner_pid == pid {
            let h = ffi::OpenThread(0x0040, 0, te.tid);
            if !h.is_null() {
                let (mut c, mut e, mut k, mut u) = (0u64, 0u64, 0u64, 0u64);
                if ffi::GetThreadTimes(h, &mut c, &mut e, &mut k, &mut u) != 0 {
                    now.push((te.tid, (k + u) / 10_000));
                }
                ffi::CloseHandle(h);
            }
        }
        ok = ffi::Thread32Next(snap, &mut te);
    }
    ffi::CloseHandle(snap);
    out!(f, "  threads: {} (CPU ms total, change since previous report)\n", now.len());
    for &(tid, total) in &now {
        let before = prev.iter().find(|p| p.0 == tid).map(|p| p.1);
        match before {
            Some(b) if total > b => out!(f, "    tid={} total={} +{}\n", tid, total, total - b),
            Some(_) => {}
            None if total >= 50 => out!(f, "    tid={} total={}\n", tid, total),
            None => {}
        }
    }
    *prev = now;
}

unsafe fn report(f: &Out, window_tid: u32, probes: u32, count: u32, prev_cpu: &mut Vec<(u32, u64)>) {
    let now = GetTickCount();
    let id = LAST_ENTER_ID.load(Ordering::Relaxed);
    let age = now.wrapping_sub(LAST_ENTER_TICK.load(Ordering::Relaxed));
    let last_tid = LAST_ENTER_TID.load(Ordering::Relaxed);
    out!(f, "\n=== HANG #{}: window unresponsive for {} probes (tick {}) ===\n", count, probes, now);
    out!(f, "  window thread tid={}  last hook entered: {} ({} ms ago) on tid={}\n", window_tid, hook_name(id), age, last_tid);
    events::incident(format_args!("[WATCHDOG] HANG #{count} hook={} age_ms={age}", hook_name(id)));
    events::dump("HANG");
    write_mutexes(f);
    report_thread(f, "  WINDOW THREAD", window_tid);
    if last_tid != 0 && last_tid != window_tid {
        report_thread(f, "  LAST HOOK THREAD", last_tid);
    }
    // Phase two may allocate; it comes after everything above is on disk.
    write_thread_cpu(f, prev_cpu);
}

// --- watchdog ------------------------------------------------------------------------------------------------------

static WD_STARTED: AtomicBool = AtomicBool::new(false);
static FOUND_HWND: AtomicUsize = AtomicUsize::new(0);

unsafe extern "system" fn enum_cb(h: *mut c_void, _l: isize) -> i32 {
    let mut pid = 0u32;
    ffi::GetWindowThreadProcessId(h, &mut pid);
    // GW_OWNER = 4: only top-level windows without an owner.
    if pid == ffi::GetCurrentProcessId() && ffi::IsWindowVisible(h) != 0 && ffi::GetWindow(h, 4).is_null() {
        FOUND_HWND.store(h as usize, Ordering::Relaxed);
        return 0;
    }
    1
}

/// Visible top-level window of this process (0 when there is none yet).
unsafe fn find_game_window() -> usize {
    FOUND_HWND.store(0, Ordering::Relaxed);
    ffi::EnumWindows(enum_cb, 0);
    FOUND_HWND.load(Ordering::Relaxed)
}

/// Starts the watchdog thread once.
pub(crate) fn start_watchdog() {
    if WD_STARTED.swap(true, Ordering::SeqCst) {
        return;
    }
    thread::spawn(|| unsafe { watchdog_main() });
}

unsafe fn watchdog_main() {
    let Some(f) = Out::open() else { return };
    capture_modules();
    out!(&f, "\n=== watchdog started, pid={} === {}\n", ffi::GetCurrentProcessId(), events::Stamp);
    let mut modules_done = false;
    let mut fails = 0u32;
    let mut reports = 0u32;
    let mut last_report = 0u32;
    let mut prev_cpu: Vec<(u32, u64)> = Vec::new();
    loop {
        thread::sleep(Duration::from_millis(500));
        crate::sqrt_guard::report();
        if !modules_done && LAST_ENTER_TICK.load(Ordering::Relaxed) != 0 {
            // First race frame seen: every module the game uses is loaded by now.
            thread::sleep(Duration::from_millis(2000));
            capture_modules();
            modules_done = true;
            out!(&f, "  modules captured: {}\n", MOD_COUNT.load(Ordering::Relaxed));
        }
        let hwnd = find_game_window();
        if hwnd == 0 {
            continue;
        }
        let mut res = 0usize;
        // SMTO_BLOCK | SMTO_ABORTIFHUNG, 1.5 s per probe
        let ok = ffi::SendMessageTimeoutW(hwnd as *mut c_void, 0, 0, 0, 0x3, 1500, &mut res);
        if ok != 0 {
            if fails >= 3 {
                events::incident(format_args!("[WATCHDOG] RECOVERED probes={fails}"));
                out!(&f, "  window answers again after {} failed probes\n", fails);
            }
            fails = 0;
            reports = 0;
            continue;
        }
        fails += 1;
        let tick = GetTickCount();
        if fails >= 3 && reports < 3 && (reports == 0 || tick.wrapping_sub(last_report) >= 8000) {
            let mut wtid = 0u32;
            let t = ffi::GetWindowThreadProcessId(hwnd as *mut c_void, &mut wtid as *mut u32);
            reports += 1;
            last_report = tick;
            report(&f, t, fails, reports, &mut prev_cpu);
        }
    }
}

// --- silent exit ---------------------------------------------------------------------------------------------------

/// Called from `DllMain(DLL_PROCESS_DETACH)` when the whole process is ending: logs who is calling `ExitProcess`.
pub(crate) unsafe fn on_process_exit() {
    let Some(f) = Out::open() else { return };
    out!(&f, "\n{}\n", events::Stamp);
    let mut esp: usize;
    std::arch::asm!("mov {}, esp", out(reg) esp);
    let id = LAST_ENTER_ID.load(Ordering::Relaxed);
    let age = GetTickCount().wrapping_sub(LAST_ENTER_TICK.load(Ordering::Relaxed));
    out!(
        &f,
        "\n=== PROCESS EXIT on tid={}: last hook {} {} ms ago on tid={} ===\n",
        ffi::GetCurrentThreadId(),
        hook_name(id),
        age,
        LAST_ENTER_TID.load(Ordering::Relaxed)
    );
    let mut stack = [0u8; STACK_BYTES];
    let n = read_stack(esp, &mut stack);
    out!(&f, "  stack bytes read: {}, modules known: {}\n", n, MOD_COUNT.load(Ordering::Acquire));
    write_frames(&f, &stack, n, 40, true);
}

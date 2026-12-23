//! Process-local recorder. Never wait for a slot held by an interrupted thread.
use super::{ffi, StackBuf, Sym};
use crate::{c_void, ptr, ExceptionPointers, IsBadReadPtr};
use std::fmt::{self, Write};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, AtomicUsize, Ordering::*};
use std::sync::Mutex;

const BUILD: &str = concat!(env!("CARGO_PKG_VERSION"), "-diag3a");
const LEVELS: [&str; 4] = ["ERROR", "NORMAL", "DEBUG", "TRACE"];
// Buffer early installation noise until the game reads the INI.
static LEVEL: AtomicUsize = AtomicUsize::new(0);
static START: AtomicU64 = AtomicU64::new(0);
static RACE: AtomicU32 = AtomicU32::new(0);
static NEXT: AtomicU32 = AtomicU32::new(0);
static FILE: AtomicUsize = AtomicUsize::new(0);
static REPORTING: AtomicBool = AtomicBool::new(false);
static DLL: AtomicUsize = AtomicUsize::new(0);
static EXE: AtomicUsize = AtomicUsize::new(0);
const SIZE: usize = 256;
struct Entry {
    seq: u32,
    len: usize,
    bytes: [u8; 384],
}
static HISTORY: [Mutex<Entry>; SIZE] = [const {
    Mutex::new(Entry {
        seq: 0,
        len: 0,
        bytes: [0; 384],
    })
}; SIZE];

#[link(name = "kernel32")]
extern "system" {
    fn GetSystemTime(time: *mut u16);
    fn GetSystemTimeAsFileTime(time: *mut u64);
    fn GetModuleHandleW(name: *const u16) -> *mut c_void;
    fn GetLastError() -> u32;
    fn SetLastError(err: u32);
}

pub(crate) fn level() -> &'static str {
    LEVELS[LEVEL.load(Relaxed)]
}
pub(crate) fn trace() -> bool {
    LEVEL.load(Relaxed) == 3
}
pub(crate) fn configure(value: &str) {
    LEVEL.store(
        LEVELS.iter().position(|v| v.eq_ignore_ascii_case(value)).unwrap_or(1),
        Relaxed,
    );
}

pub(crate) unsafe fn attach(dll: *mut c_void) {
    let mut time = 0;
    GetSystemTimeAsFileTime(&mut time);
    START.store(time, Relaxed);
    DLL.store(dll as usize, Relaxed);
    EXE.store(GetModuleHandleW(ptr::null()) as usize, Relaxed);
}

// For faults before the watchdog's module snapshot, the host and this DLL
// are already mapped. Both have PE32 headers supplied by the Windows loader.
pub(super) fn early_module(addr: usize) -> Option<(&'static str, usize)> {
    for (name, base) in [
        ("Big Scale Racing.exe", EXE.load(Relaxed)),
        ("bamms.dll", DLL.load(Relaxed)),
    ] {
        if base != 0 && addr >= base {
            let pe = unsafe { *((base + 0x3c) as *const u32) } as usize;
            let size = unsafe { *((base + pe + 0x50) as *const u32) } as usize;
            if addr - base < size {
                return Some((name, addr - base));
            }
        }
    }
    None
}

pub(super) struct Stamp;

pub(super) fn incident(args: fmt::Arguments) {
    line(args, 0, true);
}
impl fmt::Display for Stamp {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let mut t = [0u16; 8];
        unsafe { GetSystemTime(t.as_mut_ptr()) };
        write!(
            f,
            "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}.{:03}Z sid={:016X}-{} tid={} race={} build={}",
            t[0],
            t[1],
            t[3],
            t[4],
            t[5],
            t[6],
            t[7],
            START.load(Relaxed),
            unsafe { ffi::GetCurrentProcessId() },
            unsafe { ffi::GetCurrentThreadId() },
            RACE.load(Relaxed),
            BUILD
        )
    }
}

// One append-only handle, one WriteFile per line. No stdio or heap in the fault path.
fn append(bytes: &[u8]) {
    unsafe {
        let mut h = FILE.load(Acquire);
        if h == 0 {
            let new = ffi::CreateFileA(b"bsr_debug.log\0".as_ptr(), 4, 3, ptr::null(), 4, 0x80, ptr::null());
            if new.is_null() || new as isize == -1 {
                return;
            }
            h = match FILE.compare_exchange(0, new as usize, AcqRel, Acquire) {
                Ok(_) => new as usize,
                Err(old) => {
                    ffi::CloseHandle(new);
                    old
                }
            };
        }
        let mut written = 0;
        ffi::WriteFile(
            h as *mut c_void,
            bytes.as_ptr(),
            bytes.len() as u32,
            &mut written,
            ptr::null(),
        );
    }
}

fn line(args: fmt::Arguments, severity: usize, always: bool) {
    let saved = unsafe { GetLastError() };
    let mut buf = StackBuf::new();
    let _ = buf.write_fmt(args);
    buf.len = buf.len.min(590);
    for b in &mut buf.buf[..buf.len] {
        if *b == b'\n' || *b == b'\r' {
            *b = b' ';
        }
    }
    let seq = NEXT.fetch_add(1, Relaxed);
    let mut stamp = StackBuf::new();
    let _ = write!(stamp, " |@ {} seq={} {}", Stamp, seq, LEVELS[severity]);
    {
        if let Ok(mut slot) = HISTORY[seq as usize % SIZE].try_lock() {
            slot.seq = seq;
            let len = buf.len.min(240);
            slot.bytes[..len].copy_from_slice(&buf.buf[..len]);
            let n = stamp.len.min(slot.bytes.len() - len);
            slot.bytes[len..len + n].copy_from_slice(&stamp.buf[..n]);
            slot.len = len + n;
        }
    }
    if always || severity <= LEVEL.load(Relaxed) {
        let n = buf.len + stamp.len.min(buf.buf.len() - buf.len - 1);
        buf.buf[buf.len..n].copy_from_slice(&stamp.buf[..n - buf.len]);
        buf.buf[n] = b'\n';
        buf.len = n + 1;
        append(&buf.buf[..buf.len]);
    }
    unsafe {
        SetLastError(saved);
    }
}

pub(crate) fn start() {
    line(format_args!("[SESSION] START"), 1, true);
}
pub(crate) fn settings() {
    line(format_args!("[SESSION] level={}", level()), 1, true);
}
pub(crate) fn exit() {
    if FILE.load(Relaxed) != 0 {
        line(format_args!("[SESSION] PROCESS_EXIT"), 1, true);
    }
}
pub(crate) fn race() {
    RACE.fetch_add(1, Relaxed);
}

pub(crate) fn log(msg: &str) {
    let msg = msg.trim_end();
    let severity = if msg.starts_with("[WATCHDOG]")
        || msg.contains("ERROR")
        || msg.contains("FATAL")
        || msg.contains("failed")
        || msg.contains("MISSING")
        || msg.contains("[UWAGA")
    {
        0
    } else if msg.starts_with("[AI Mid]") || msg.starts_with("[AI Phys]") || msg.starts_with("[CpEvent]") {
        3
    } else if [
        "[Mirror]",
        "[CallModel]",
        "[FreeCam]",
        "[Sector]",
        "[Camera]",
        "  gridpos",
        "-----",
        "  [OK]",
        "[Lap] car=",
        "[BSR Mod] Injected",
    ]
    .iter()
    .any(|tag| msg.starts_with(tag))
    {
        2
    } else {
        1
    };
    line(format_args!("{}", msg), severity, false);
}

pub(crate) fn checkpoint(t: f32, event: u32, idx: u32) {
    line(format_args!("[CpEvent] t={t:.3} type={event} idx={idx}"), 3, false);
}

pub(crate) fn dump(reason: &str) {
    let saved = unsafe { GetLastError() };
    let end = NEXT.load(Relaxed);
    let mut buf = StackBuf::new();
    let _ = writeln!(buf, "[HISTORY BEGIN] {reason} |@ {} seq={end} ERROR", Stamp);
    append(&buf.buf[..buf.len]);
    for seq in end.saturating_sub(SIZE as u32)..end {
        if let Ok(slot) = HISTORY[seq as usize % SIZE].try_lock() {
            if slot.len == 0 || slot.seq != seq {
                continue;
            }
            let prefix = b"[HISTORY] ";
            buf.buf[..prefix.len()].copy_from_slice(prefix);
            let n = prefix.len() + slot.len;
            buf.buf[prefix.len()..n].copy_from_slice(&slot.bytes[..slot.len]);
            buf.buf[n] = b'\n';
            append(&buf.buf[..n + 1]);
        }
    }
    buf.len = 0;
    let _ = writeln!(buf, "[HISTORY END] {reason} |@ {} seq={end} ERROR", Stamp);
    append(&buf.buf[..buf.len]);
    unsafe {
        SetLastError(saved);
    }
}

pub(crate) unsafe fn exception(ep: *const ExceptionPointers, fatal: bool) {
    if ep.is_null() || REPORTING.swap(true, AcqRel) {
        return;
    }
    let saved = GetLastError();
    if let Some(er) = (*ep).exception_record.as_ref() {
        let code = er.exception_code;
        let addr = er.exception_address as usize;
        let kind = if fatal { "FATAL" } else { "EXCEPTION" };
        let (op, target) = if code == 0xC0000005 && er.number_parameters >= 2 {
            (
                match er.exception_information[0] {
                    0 => "READ",
                    1 => "WRITE",
                    8 => "EXECUTE",
                    _ => "?",
                },
                er.exception_information[1],
            )
        } else {
            ("-", 0)
        };
        line(
            format_args!(
                "[{kind}] Code=0x{code:08X} Address=0x{addr:08X} Module={} Op={op} Target=0x{target:08X}",
                Sym(addr)
            ),
            0,
            true,
        );
        let ctx = (*ep).context_record;
        if !ctx.is_null() && IsBadReadPtr(ctx.cast(), 0xCC) == 0 {
            let r = |off: usize| (ctx.add(off) as *const u32).read_unaligned();
            line(format_args!("  EIP={:08X} ESP={:08X} EBP={:08X} EAX={:08X} EBX={:08X} ECX={:08X} EDX={:08X} ESI={:08X} EDI={:08X}",
                r(0xB8),r(0xC4),r(0xB4),r(0xB0),r(0xA4),r(0xAC),r(0xA8),r(0xA0),r(0x9C)),0,true);
            let esp = r(0xC4) as *const [u32; 8];
            let mut stack=[0u32;32];
            let mut read=0;
            if !esp.is_null() && super::ffi::ReadProcessMemory(super::ffi::GetCurrentProcess(),esp.cast(),stack.as_mut_ptr().cast(),128,&mut read)!=0 && read==128 {
                line(format_args!("  Stack[0..8]: {:08X?}", &stack[..8]), 0, true);
                for (i,&v) in stack.iter().enumerate().filter(|(_,v)|super::in_module(**v as usize)).take(4){
                    line(format_args!("  Stack[{i}] candidate={}",Sym(v as usize)),0,true);
                }
            }
        }
        dump(kind);
    }
    SetLastError(saved);
    REPORTING.store(false, Release);
}

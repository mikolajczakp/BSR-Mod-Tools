//! 5Z.3a, i686 lab only. Protect the two exceptional exits of the
//! original square-root routine. Normal inputs still use native fsqrt.
use super::*;
static COUNT: AtomicUsize = AtomicUsize::new(0);
static LAST: AtomicUsize = AtomicUsize::new(0);
static HIGH: AtomicUsize = AtomicUsize::new(0);
static LOW: AtomicUsize = AtomicUsize::new(0);
static PC: AtomicUsize = AtomicUsize::new(0);

// At both entries ST0 holds the invalid input, esp points to the saved
// control word, then inner return address, double, outer caller.
// No Rust calls with live x87 registers. Diagnostics are sampled separately.
#[unsafe(naked)]
unsafe extern "C" fn invalid() {
    core::arch::naked_asm!(
        "mov eax,[esp+8]", "mov [{lo}],eax",
        "mov eax,[esp+12]", "mov [{hi}],eax",
        "mov eax,[esp+16]", "mov [{pc}],eax",
        "lock inc dword ptr [{count}]",
        "fstp st(0)", "fldz", "fldcw word ptr [esp]", "pop edx", "ret",
        lo=sym LOW, hi=sym HIGH, pc=sym PC, count=sym COUNT
    )
}
static ATAN_NATIVE: AtomicUsize = AtomicUsize::new(0);
static ANGLES: AtomicUsize = AtomicUsize::new(0);
static LAST_ANGLE: AtomicUsize = AtomicUsize::new(0);
static ANGLE_PC: AtomicUsize = AtomicUsize::new(0);

// Only the two-register atan2 thunk. FXAM ignores sign in the masked
// class bits. Keep both operands in place for all defined finite inputs.
#[unsafe(naked)]
unsafe extern "C" fn angle() {
    core::arch::naked_asm!(
        "push eax", "push ecx",
        "fxam", "fnstsw ax", "and eax,0x4500", "mov ecx,eax",
        "fxch st(1)", "fxam", "fnstsw ax", "fxch st(1)", "and eax,0x4500",
        // C0 marks NaN/Inf. Two zeros have only C3 set.
        "or eax,ecx", "test eax,0x100", "jnz 2f", "cmp eax,0x4000", "je 2f",
        "pop ecx", "pop eax", "jmp dword ptr [{native}]",
        "2:", "mov eax,[esp+8]", "mov [{pc}],eax", "lock inc dword ptr [{count}]",
        "fstp st(0)", "fstp st(0)", "fldz", "pop ecx", "pop eax", "ret",
        native=sym ATAN_NATIVE, pc=sym ANGLE_PC, count=sym ANGLES
    )
}
unsafe fn install_angle(base: usize) -> bool {
    let entry = (base + 0x920ca) as *mut u8;
    let name = (base + 0x10df20) as *const u8;
    if IsBadReadPtr(entry.cast(),10)!=0 || IsBadReadPtr(name.cast(),7)!=0
        || *entry != 0xba || ptr::read_unaligned(entry.add(1).cast::<usize>()) != name as usize
        || std::slice::from_raw_parts(name,7) != b"\x05atan2\0"
        || std::slice::from_raw_parts(entry.add(5),5) != [0xe9,0x3c,0x3c,0,0] {
        return false;
    }
    let p=entry.add(6);
    let mut old=0;
    if VirtualProtect(p.cast(),4,PAGE_EXECUTE_READWRITE,&mut old)==0 { return false; }
    ATAN_NATIVE.store(base+0x95d10,Ordering::Release);
    ptr::write_unaligned(p.cast::<usize>(),(angle as *const () as usize).wrapping_sub(p.add(4) as usize));
    let mut tmp=0;
    let ok=VirtualProtect(p.cast(),4,old,&mut tmp)!=0;
    FlushInstructionCache(-1isize as *mut c_void,p.cast(),4)!=0 && ok
}
pub fn report() {
    let n=ANGLES.load(Ordering::Acquire);
    if n!=0 && LAST_ANGLE.swap(n,Ordering::Relaxed)!=n {
        log_debug(&format!("[Zwolle] atan2 total={n} caller={:08x}",ANGLE_PC.load(Ordering::Relaxed)));
    }
    let n = COUNT.load(Ordering::Acquire);
    if n != 0 && LAST.swap(n, Ordering::Relaxed) != n {
        log_debug(&format!(
            "[5Z3a] sqrt total={n} last_bits={:08x}{:08x} outer={:08x}",
            HIGH.load(Ordering::Relaxed),
            LOW.load(Ordering::Relaxed),
            PC.load(Ordering::Relaxed)
        ));
    }
}
#[link(name = "kernel32")]
extern "system" {
    fn FlushInstructionCache(process: *mut c_void, p: *const c_void, n: usize) -> i32;
}
unsafe fn install(base: usize) -> bool {
    let p = (base + 0x91d62) as *mut u8;
    let expected: &[u8] = &[
        0xe8, 0x25, 0x3b, 0, 0, 0xeb, 0x22, 0xa9, 0xff, 0xff, 0x0f, 0, 0x75, 0xf2, 0x83, 0x7c,
        0x24, 8, 0, 0x75, 0xeb, 0x25, 0, 0, 0, 0x80, 0x74, 0xb0, 0xdd, 0xd8, 0xd9, 0xee, 0x5a,
        0xc3, // 0x91d84..85 vary with PE relocation, outside both writes.
    ];
    let len = expected.len();
    if IsBadReadPtr(p.cast(), len) != 0 || std::slice::from_raw_parts(p, len) != expected {
        return false;
    }
    let mut old = 0;
    if VirtualProtect(p.cast(), len, PAGE_EXECUTE_READWRITE, &mut old) == 0 {
        return false;
    }
    for site in [p, p.add(0x1c)] {
        let delta = (invalid as *const () as usize).wrapping_sub(site.add(5) as usize);
        ptr::write_unaligned(site.add(1).cast::<u32>(), delta as u32);
        *site = 0xe9;
    }
    let mut tmp = 0;
    let ok = VirtualProtect(p.cast(), len, old, &mut tmp) != 0;
    FlushInstructionCache(-1isize as *mut c_void, p.cast(), len) != 0 && ok
}
pub unsafe fn init(base: usize) {
    if matches!(std::fs::read("Jobs/5z3a.enabled").as_deref(), Ok(b"1")) {
        let ok = install(base);
        log_debug(&format!("[Zwolle] atan2 guard={}",install_angle(base)));
        log_debug(&format!("[5Z3a] sqrt guard={ok} base={base:08x}"));
    }
}

#[test]
fn sqrt_5z3a() {
    let Ok(root) = std::env::var("BSR_5Y_READONLY") else {
        return;
    };
    #[link(name = "kernel32")]
    extern "system" {
        fn LoadLibraryExW(name: *const u16, file: usize, flags: u32) -> usize;
        fn FreeLibrary(h: usize) -> i32;
    }
    let file: Vec<u16> = format!("{root}\\bamms_orig.dll\0").encode_utf16().collect();
    unsafe {
        // Map privately with DONT_RESOLVE_DLL_REFERENCES, no DLL startup or game.
        let h = LoadLibraryExW(file.as_ptr(), 0, 1);
        assert_ne!(h, 0);
        assert!(install(h), "{}", std::io::Error::last_os_error());
        assert!(!install(h));
        let initial = COUNT.load(Ordering::Relaxed);
        for (x, want) in [
            (9f64, 3f64),
            (-1., 0.),
            (f64::NAN, 0.),
            (f64::from_bits(0x7ff0000000000001), 0.),
            (f64::NEG_INFINITY, 0.),
            (0., 0.),
            (0.25, 0.5),
        ] {
            let mut out = 0f64;
            let mut saved = 0u16;
            let mut after = 0u16;
            let cw = 0x037fu16;
            let args = [
                &x as *const _ as usize,
                &mut out as *mut _ as usize,
                &mut saved as *mut _ as usize,
                &mut after as *mut _ as usize,
                &cw as *const _ as usize,
                h + 0x91cf0,
            ];
            core::arch::asm!(
                "mov eax,[edi+8]","fnstcw [eax]","mov eax,[edi+16]","fldcw [eax]",
                "mov eax,[edi]","fld qword ptr [eax]","call dword ptr [edi+20]",
                "mov eax,[edi+4]","fstp qword ptr [eax]","mov eax,[edi+12]","fnstcw [eax]",
                "mov eax,[edi+8]","fldcw [eax]",
                in("edi") args.as_ptr(),clobber_abi("C")
            );
            assert_eq!(out, want);
            assert_eq!(after, cw);
        }
        assert_eq!(COUNT.load(Ordering::Relaxed) - initial, 4);
        assert!(install_angle(h));
        assert!(!install_angle(h));
        let before=ANGLES.load(Ordering::Relaxed);
        for (x,y,want) in [(0f64,0f64,0f64),(-0.,0.,0.),(f64::NAN,1.,0.),
            (1.,f64::NAN,0.),(f64::INFINITY,1.,0.),(1.,0.,0.),
            (0.,1.,std::f64::consts::FRAC_PI_2),(-1.,1.,3.*std::f64::consts::FRAC_PI_4),
            (1.,-1.,-std::f64::consts::FRAC_PI_4)] {
            let mut out=0f64;
            let mut sentinel=0f64;
            let args=[&x as *const _ as usize,&y as *const _ as usize,h+0x920ca,
                &mut out as *mut _ as usize,&mut sentinel as *mut _ as usize];
            core::arch::asm!(
                "fld1","mov eax,[edi+4]","fld qword ptr [eax]",
                "mov eax,[edi]","fld qword ptr [eax]","call dword ptr [edi+8]",
                "mov eax,[edi+12]","fstp qword ptr [eax]",
                "mov eax,[edi+16]","fstp qword ptr [eax]",
                in("edi") args.as_ptr(),clobber_abi("C")
            );
            assert_eq!(sentinel,1.);
            assert!((out-want).abs()<1e-6,"{x} {y} {out} {want}");
        }
        assert_eq!(ANGLES.load(Ordering::Relaxed)-before,5);
        FreeLibrary(h);
    }
}

pub fn counts() -> (usize,usize) {
    (COUNT.load(Ordering::Relaxed), ANGLES.load(Ordering::Relaxed))
}

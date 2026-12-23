//! Keep the stock rotating menu group and its lifetime. Only its last child
//! belongs to us. The game still owns and updates its normal skin and wheels.
use super::*;
const GROUP: u32 = 0x4cd748;
#[derive(Default)]
struct Attached {
    root: usize,
    child: usize,
    id: usize,
    visible: Vec<u8>,
}
static STATE: Mutex<Option<Attached>> = Mutex::new(None);
unsafe fn children(root: usize) -> Option<usize> {
    if root < 65536 || safe_read_u32(root)? != GROUP {
        return None;
    }
    let n = safe_read_u32(root + 0x20)? as usize;
    (1..=64).contains(&n).then_some(n)
}
unsafe fn at(root: usize, i: usize) -> usize {
    *((root + 0x24 + i * 4) as *const usize)
}
unsafe fn drop_tree(p: usize) {
    let release: unsafe extern "C" fn(usize) = std::mem::transmute(0x461630usize);
    release(p);
}
unsafe fn load(app: usize, id: usize) -> Option<usize> {
    let name = std::ffi::CString::new(format!("p8d{id}")).ok()?;
    if !std::path::Path::new(&format!("Data/Cars/menucar_p8d{id}.fso")).is_file() {
        return None;
    }
    let mut scratch = [0usize; 1024];
    scratch[2] = name.as_ptr() as usize;
    let get: unsafe extern "fastcall" fn(usize, usize, usize) -> usize =
        std::mem::transmute(0x4255c0usize);
    let obj = get(app, 0, scratch.as_mut_ptr() as usize);
    if obj == 0 {
        return None;
    }
    if children(obj).is_none() || scratch[0x62c / 4] != obj {
        drop_tree(obj);
        return None;
    }
    let find: unsafe extern "fastcall" fn(usize, usize, *const u8) -> usize =
        std::mem::transmute(0x461fa0usize);
    // 4256F9 and 425711 transfer the first two materials into the class.
    // Return those references and share the rim with the other three wheels.
    for (j, key) in [
        b"m_body\0".as_slice(),
        b"m_whl_lf\0",
        b"m_whl_rf\0",
        b"m_whl_lr\0",
        b"m_whl_rr\0",
    ]
    .iter()
    .enumerate()
    {
        let node = find(obj, 0, key.as_ptr());
        let mat = scratch[0x664 / 4 + usize::from(j != 0)];
        if node < 65536 || mat < 65536 {
            drop_tree(obj);
            return None;
        }
        if j < 2 {
            *((node + 0x24) as *mut usize) = mat;
        } else {
            let set: unsafe extern "fastcall" fn(usize, usize, usize) =
                std::mem::transmute(0x460650usize);
            set(node, 0, mat);
        }
    }
    for i in 1..=12 {
        let key = format!("m_coll_sphere_{i:02}\0");
        let node = find(obj, 0, key.as_ptr());
        if node >= 65536 {
            *((node + 16) as *mut u8) = 0;
        }
    }
    Some(obj)
}
pub(super) unsafe fn show(id: Option<usize>) -> bool {
    let Some(app) = safe_read_u32(VA_APP_GLOBAL).map(|p| p as usize) else {
        return false;
    };
    let root = safe_read_u32(app + 0x2d6e0).unwrap_or(0) as usize;
    let Ok(mut state) = STATE.try_lock() else {
        return false;
    };
    let Some(mut n) = children(root) else {
        *state = None;
        return false;
    };
    if let Some(old) = state.take() {
        // On leaving the menu 461910 already freed the entire subtree.
        if old.root == root
            && n == old.visible.len() + 1
            && at(root, n - 1) == old.child
            && safe_read_u32(old.child + 12) == Some(root as u32)
        {
            if Some(old.id) == id {
                *state = Some(old);
                return true;
            }
            drop_tree(old.child);
            n -= 1;
            for (i, v) in old.visible.into_iter().enumerate() {
                *((at(root, i) + 16) as *mut u8) = v;
            }
        }
    }
    let Some(id) = id else { return false };
    let mut visible = Vec::new();
    for i in 0..n {
        let p = at(root, i);
        if p < 65536 || safe_read_u32(p + 12) != Some(root as u32) {
            return false;
        }
        visible.push(*((p + 16) as *const u8));
    }
    let Some(child) = load(app, id) else {
        return false;
    };
    let add: unsafe extern "fastcall" fn(usize, usize, usize) -> u8 =
        std::mem::transmute(0x461760usize);
    if add(root, 0, child) == 0 {
        drop_tree(child);
        return false;
    }
    for i in 0..n {
        *((at(root, i) + 16) as *mut u8) = 0;
    }
    *state = Some(Attached {
        root,
        child,
        id,
        visible,
    });
    log_debug(&format!(
        "[8D1a] native menucar id={id} root={root:x} child={child:x}"
    ));
    true
}

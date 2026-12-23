//! Custom garage. Native Expert STD is selected only for the driving profile.
use super::*;
use std::fs;

use std::sync::Mutex;
const W: usize = 432;
const H: usize = 261;
type Vertex = [f32; 8];
struct Model {
    vertices: Vec<Vertex>,
    texture: Vec<u8>,
    w: usize,
    h: usize,
}

impl Model {
    fn parse(raw: &[u8]) -> Option<Self> {
        if raw.get(..4)? != b"BSG1" || raw.len() < 12 {
            return None;
        }
        let w = u16::from_le_bytes([raw[4], raw[5]]) as usize;
        let h = u16::from_le_bytes([raw[6], raw[7]]) as usize;
        let count = u32::from_le_bytes(raw[8..12].try_into().ok()?) as usize;
        if !(1..=1024).contains(&w)
            || !(1..=1024).contains(&h)
            || !(3..=30000).contains(&count)
            || count % 3 != 0
            || raw.len() != 12 + count * 32 + 4 * w * h
        {
            return None;
        }
        let mut vertices = Vec::with_capacity(count);
        for row in raw[12..12 + count * 32].chunks_exact(32) {
            let v: Vertex = std::array::from_fn(|i| {
                f32::from_le_bytes(row[4 * i..4 * i + 4].try_into().unwrap())
            });
            if !v.iter().all(|x| x.is_finite() && x.abs() < 100.)
                || v[..3].iter().any(|a| a.abs() > 1.01)
            {
                return None;
            }
            vertices.push(v);
        }
        Some(Self {
            vertices,
            texture: raw[12 + 32 * count..].to_vec(),
            w,
            h,
        })
    }
    fn render(&self, angle: f32) -> Vec<u32> {
        let mut pixels = vec![0; W * H];
        let mut depth = vec![-2.; W * H];
        let (sin, cos) = angle.sin_cos();
        let mut verts = self.vertices.clone();
        let mut extent=0.01f32;
        for v in &mut verts {
            let d = cos * v[0] + sin * v[1];
            let (x, y, z) = (
                sin * v[0] - cos * v[1],
                0.36 * d - 0.933 * v[2],
                0.933 * d + 0.36 * v[2],
            );
            let radius=(v[0]*v[0]+v[1]*v[1]).sqrt();
            extent=extent.max(radius/201.).max((0.36*radius+0.933*v[2].abs())/121.5);
            v[..3].copy_from_slice(&[x, y, z]);
        }
        let zoom=extent.recip();
        for v in &mut verts {
            v[0] = 216. + zoom * v[0];
            v[1] = 129. + zoom * v[1];
        }
        for tri in verts.chunks_exact(3) {
            let (a, b, c) = (tri[0], tri[1], tri[2]);
            let (dx, dy, ex, ey) = (b[0] - a[0], b[1] - a[1], c[0] - a[0], c[1] - a[1]);
            let det = dx * ey - dy * ex;
            if det.abs() < 0.0001 {
                continue;
            }
            let span = |i: usize, n: usize| {
                (a[i].min(b[i]).min(c[i]) as usize)
                    ..((a[i].max(b[i]).max(c[i]) as usize + 1).min(n))
            };
            for y in span(1, H) {
                for x in span(0, W) {
                    let (u, v) = (x as f32 + 0.5 - a[0], y as f32 + 0.5 - a[1]);
                    let s = (u * ey - v * ex) / det;
                    let t = (v * dx - u * dy) / det;
                    if s < -0.00001 || t < -0.00001 || s + t > 1.00001 {
                        continue;
                    }
                    let at = |i: usize| a[i] + s * (b[i] - a[i]) + t * (c[i] - a[i]);
                    let i = y * W + x;
                    let z = at(2);
                    if z <= depth[i] {
                        continue;
                    }
                    let tex = |k, n: usize| ((at(k) * n as f32) as usize).min(n - 1);
                    let j = 4 * (tex(4, self.h) * self.w + tex(3, self.w));
                    if self.texture[j + 3] < 128 {
                        continue;
                    }
                    let channel = |k: usize| {
                        ((self.texture[j + k] as f32 * at(k + 5)).clamp(0., 255.) as u32) & 0xfc
                    };
                    pixels[i] = 0xff000000 | (channel(0) << 16) | (channel(1) << 8) | channel(2);
                    depth[i] = z;
                }
            }
        }
        pixels
    }
}

fn catalog() -> &'static [(String, String)] {
    static DATA: OnceLock<Vec<(String, String)>> = OnceLock::new();
    DATA.get_or_init(|| {
        if fs::read("Jobs/7b.enabled").as_deref().ok() != Some(b"1")
            || fs::read("e4.lab").as_deref().ok() != Some(b"5S4E4")
        {
            return vec![];
        }
        fs::read_to_string("Garage7B/catalog.txt")
            .unwrap_or_default()
            .lines()
            .filter_map(entry)
            .collect()
    })
}
fn entry(line: &str) -> Option<(String, String)> {
    let (name, key) = line.split_once(' ')?;
    if key.len() != 64
        || !key.bytes().all(|c| c.is_ascii_hexdigit())
        || !(1..=32).contains(&name.len())
        || !name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    {
        return None;
    }
    Some((
        name.replace('_', " ").to_ascii_uppercase(),
        format!("Garage7B/{key}.mesh"),
    ))
}
pub(super) fn available() -> bool {
    !catalog().is_empty()
}

#[derive(Default)]
struct Garage {
    keys: u8,
    index: Option<u32>,
    angle: i32,
    model: Option<Model>,
    draw: Vec<D3dTlVertex>,
    size: [f32; 3],
    dirty: bool,
    tick:u32,
}
static GARAGE: Mutex<Option<Garage>> = Mutex::new(None);
impl Garage {
    fn turn(&mut self, keys: u8) {
        let press = keys & !self.keys;
        self.keys = keys;
        if press == 1 || press == 2 {
            self.angle = (self.angle + if press == 1 { 23 } else { 1 }) % 24;
            self.dirty = true;
        }
    }
    fn rebuild(&mut self, rect: [f32; 3]) {
        self.size = rect;
        self.draw.clear();
        let Some(m) = &self.model else { return };
        let [x, y, w] = rect;
        let s = w / W as f32;
        let pixels = m.render(0.6 + (self.tick%600) as f32 * std::f32::consts::TAU/600. + self.angle as f32 * std::f32::consts::TAU / 24.);
        for (j, row) in pixels.chunks_exact(W).enumerate() {
            let mut start = 0;
            while start < W {
                let argb = row[start];
                let mut end = start + 1;
                while end < W && row[end] == argb {
                    end += 1;
                }
                if argb != 0 {
                    push_quad(
                        &mut self.draw,
                        Quad {
                            x0: (x + s * start as f32).round(),
                            x1: (x + s * end as f32).round(),
                            y0: (y + s * j as f32).round(),
                            y1: (y + s * (j + 1) as f32).round(),
                            argb,
                        },
                    );
                }
                start = end;
            }
        }
    }
}

const CARS: u32 = 0x7f06;
static CHOICE: [AtomicUsize; 2] = [AtomicUsize::new(0), AtomicUsize::new(0)];
struct Names {
    _strings: Vec<CString>,
    table: Vec<usize>,
}
fn names() -> &'static Names {
    static N: OnceLock<Names> = OnceLock::new();
    N.get_or_init(|| {
        let strings: Vec<_> = catalog()
            .iter()
            .map(|(name, _)| CString::new(name.as_str()).unwrap())
            .collect();
        Names {
            table: strings.iter().map(|s| s.as_ptr() as usize).collect(),
            _strings: strings,
        }
    })
}
pub(in crate::track_type) unsafe extern "fastcall" fn before_class(
    menu: usize,
    _: usize,
    id: u32,
    title: *const c_char,
    flags: u32,
    kind: u32,
    help: *const c_char,
) -> u8 {
    let orig: MenuAddItemFn = std::mem::transmute(VA_MENU_ADD_ITEM);
    if matches!(id, 2 | 21)
        && kind == 3
        && safe_read_u32(menu + 0x18) == Some(1)
        && available()
        && app_ready().is_some()
    {
        add_spinner_row(
            menu,
            CARS,
            b"CARS\0",
            if crate::bandit::expert() { b"Choose Custom, then select a car. Class is automatic.\0" } else if crate::bandit::enabled() {
                b"RC Bandit requires Junior STD. Other models are previews.\0"
            } else {
                b"Official or custom preview. GO uses Class and Team.\0"
            },
            options() as *const *const c_char,
            2,
            0,
        );
    }
    orig(menu, 0, id, title, flags, kind, help)
}
static PRIOR: [AtomicUsize;2]=[const { AtomicUsize::new(0) };2];
pub(in crate::track_type) unsafe fn driving(menu:usize)->Option<usize>{
    let (c,_,v,mode)=rows(menu)?;
    if !crate::bandit::enabled() || safe_read_u32(c+0x28)?!=1 ||
       safe_read_u32(v+0x28)?!=if crate::bandit::expert(){3}else{0}{return None}
    let (name,_)=catalog().get(CHOICE[mode].load(Ordering::Relaxed))?;
    crate::bandit::model_id(name).filter(|&i| i==0 || crate::bandit::expert())
}
unsafe fn rows(menu: usize) -> Option<(usize, usize, usize, usize)> {
    let mode = MENUS
        .iter()
        .position(|m| m.load(Ordering::Relaxed) == menu)?;
    let c = row(menu, 1)?;
    let m = row(menu, 2)?;
    if safe_read_u32(c) != Some(CARS) || safe_read_u32(m) != Some([21, 2][mode]) {
        return None;
    }
    Some((spinner(c)?, m, spinner(m)?, mode))
}
// Only substitute the label during painting. Native class selection and its
// options are restored immediately after measuring the custom string.
pub(super) unsafe fn display_model(menu: usize) -> Option<(*mut usize, usize)> {
    let (c, m, v, mode) = rows(menu)?;
    if safe_read_u32(c + 0x28) != Some(1) {
        return None;
    }
    let t = &names().table;
    let i = CHOICE[mode].load(Ordering::Relaxed);
    let name = *t.get(i)?;
    let widget = safe_read_u32(v + 4)? as usize;
    if widget < 65536 {
        return None;
    }
    if safe_read_u32(widget + 0x48)? as usize != name {
        let saved = *((v + 0x28) as *const [usize; 3]);
        *((v + 0x28) as *mut [usize; 3]) = [i, t.len(), t.as_ptr() as usize];
        let update: MenuRefreshItemFn = std::mem::transmute(VA_MENU_REFRESH_ITEM);
        update(menu, 0, m);
        *((v + 0x28) as *mut [usize; 3]) = saved;
    }
    let label = (m + 4) as *mut usize;
    Some((
        label,
        std::ptr::replace(label, b"MODEL\0".as_ptr() as usize),
    ))
}
// Menucar 1 Viewport. The game itself sets +0x0c on entry and clears it on leave.
// Do not retain native pointers between menu visits.
unsafe fn viewport() -> Option<*mut u8> {
    let a = safe_read_u32(VA_APP_GLOBAL)? as usize;
    let v = safe_read_u32(a + 0x2d6b4)? as usize;
    if v < 65536 || IsBadReadPtr(v as *const c_void, 0x24) != 0 {
        return None;
    }
    let flag = (v + 12) as *mut u8;
    (*flag <= 1).then_some(flag)
}
pub(in crate::track_type) unsafe fn change(menu: usize, selected: usize, right: bool) -> bool {
    let Some((c, m, v, mode)) = rows(menu) else {
        return false;
    };
    let enabled = *((c + 0x28) as *const usize) == 1;
    if safe_read_u32(selected) == Some(CARS) {
        let Some(vis) = viewport() else { return true };

        if crate::bandit::enabled() && crate::bandit::expert() {
            let old=*((v+0x28) as *const usize);
            let target=if enabled { PRIOR[mode].load(Ordering::Relaxed) } else {3};
            if target>=safe_read_u32(v+0x2c).unwrap_or(0) as usize {return true}
            if !enabled {PRIOR[mode].store(old,Ordering::Relaxed);}
            if old!=target {
                let Some(manager)=safe_read_u32(menu+0x6c).map(|p|p as usize) else{return true};
                let Some(callback)=safe_read_u32(manager+0x1d0).filter(|&p|p!=0) else{return true};
                let Some(ctx)=safe_read_u32(manager+0x1d4) else{return true};
                *((v+0x28) as *mut usize)=target;
                let notify:unsafe extern "C" fn(usize,usize,u32,usize)=std::mem::transmute(callback as usize);
                notify(menu,m,if target>old{3}else{2},ctx as usize);
                log_debug(&format!("[8D1] class {old}->{target} actual={:?}",safe_read_u32(v+0x28)));
            }
        }
        *((c + 0x28) as *mut usize) = (!enabled) as usize;
        *vis = enabled as u8;
        let update: MenuRefreshItemFn = std::mem::transmute(VA_MENU_REFRESH_ITEM);
        update(menu, 0, selected);
        if enabled {
            update(menu, 0, m);
        }
        log_debug(&format!("[7Bb] custom={} mode={mode}", !enabled));
        return true;
    }
    if selected != m || !enabled {
        return false;
    }
    let n = catalog().len();
    if n > 0 {
        let idx = &CHOICE[mode];
        idx.store(
            step(idx.load(Ordering::Relaxed) % n, n, right),
            Ordering::Relaxed,
        );
    }
    true
}
fn race_mesh(name:&str)->Option<String>{
    let id=crate::bandit::model_id(name)?;
    Some(if id==0 {"Garage7B/bandit8c.mesh".into()}else{format!("Garage7B/race{id}.mesh")})
}
fn bounds(rw: f32, rh: f32, right: f32) -> [f32; 3] {
    let room = (rw - right - 12.).max(0.);
    let w = room.min(rw * 0.35).min(rh * 0.66);
    let x = (rw * 0.75 - w * 0.5).clamp(right.min(rw - w), rw - w);
    [x, rh * 0.21 - w * (H as f32 / W as f32) * 0.5, w]
}
pub(super) unsafe fn custom_selected(menu:usize)->bool{
    rows(menu).is_some_and(|(c,_,_,_)|safe_read_u32(c+0x28)==Some(1))
}
pub(super) unsafe fn preview(menu: usize, r: usize, x: i32, window: usize, view:Option<[f32;4]>) {
    let Some((c, _, _, mode)) = rows(menu) else {
        return;
    };
    if safe_read_u32(c + 0x28) != Some(1) {
        return;
    }
    let Some(vis) = viewport() else { return };
    let i = CHOICE[mode].load(Ordering::Relaxed) as u32;
    let Some((name, file)) = catalog().get(i as usize) else {
        return;
    };

    let rw = safe_read_u32(r + 12).unwrap_or(0) as f32;
    let rh = safe_read_u32(r + 16).unwrap_or(0) as f32;
    if !(320.0..=16384.).contains(&rw) || !(240.0..=16384.).contains(&rh) {
        return;
    }
    let right =
        (x as f32 + safe_read_u32(window + 16).unwrap_or(0) as f32) * current_ui_scale().max(1.);
    let rect = if let Some([x,y,w,h])=view {
        let width=w.min(h*W as f32/H as f32);
        [x+(w-width)*0.5,y+(h-width*H as f32/W as f32)*0.5,width]
    }else{bounds(rw,rh,right)};
    if rect[2] < 48. {
        *vis = 1;
        return;
    }
    let Ok(mut state) = GARAGE.try_lock() else {
        return;
    };
    let g = state.get_or_insert_with(Default::default);
    if g.index != Some(i) {
        g.index = Some(i);
        g.angle = 0;
        g.dirty = true;
        let asset=if crate::bandit::expert(){race_mesh(name)}else{None};
        let file=asset.as_deref().unwrap_or(file.as_str());
        g.model = fs::metadata(file)
            .ok()
            .filter(|m| m.len() <= 5200000)
            .and_then(|_| fs::read(file).ok())
            .and_then(|b| Model::parse(&b));
        log_debug(&format!(
            "[8D1c] preview={name} loaded={} rect={rect:?}",
            g.model.is_some()
        ));
    }
    if g.model.is_none() {
        *vis = 1;
        return;
    }
    *vis = 0;
    let keys = if crate::freecam::game_has_focus() {
        (crate::GetAsyncKeyState(65) < 0) as u8 + 2 * (crate::GetAsyncKeyState(68) < 0) as u8
    } else {
        0
    };
    g.turn(keys);
    let tick=crate::GetTickCount()/25;
    if tick!=g.tick {g.tick=tick;g.dirty=true;}
    if g.dirty || g.size != rect {
        g.rebuild(rect);
        g.dirty = false;
    }
    for batch in g.draw.chunks(60000) {
        draw_tris(r, batch);
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn selection() {
        let mut g = Garage::default();
        g.turn(1);
        g.turn(1);
        assert_eq!(g.angle, 23);
        g.turn(2);
        assert_eq!(g.angle, 0);
        for (rw, rh, r) in [
            (1920., 1080., 1120.),
            (1473., 888., 732.),
            (800., 600., 560.),
            (640., 480., 480.),
        ] {
            let [x, y, w] = bounds(rw, rh, r);
            assert!(x >= r && x + w <= rw && y >= 0. && y + w * 174. / 288. <= rh * 0.5);
        }
        let [x, y, w] = bounds(1920., 1080., 1120.);
        assert_eq!(w, 672.);
        assert!((x + w / 2. - 1456.).abs() < 0.01 && (y + w * 87. / 288. - 226.8).abs() < 0.01);
        assert!(entry("../car 12").is_none());
        assert!(Model::parse(b"BSG1").is_none());
    }
    #[test]
    fn real_models() {
        let Some(dir) = std::env::var_os("BSR_GARAGE_FIXTURE") else {
            return;
        };
        let root = std::path::Path::new(&dir);
        let list = fs::read_to_string(root.join("Garage7B/catalog.txt")).unwrap();
        assert!(list.starts_with("RC_Bandit "));
        for line in list.lines() {
            let (name, file) = entry(line).unwrap();
            let data = fs::read(root.join(race_mesh(&name).unwrap_or(file))).unwrap();
            assert!(Model::parse(&data[1..]).is_none());
            let mut g = Garage {
                model: Model::parse(&data),
                ..Default::default()
            };
            for angle in 0..24 {
                g.angle = angle;
                g.rebuild([0., 0., 288.]);
                assert!(g.model.as_ref().unwrap().render(angle as f32*std::f32::consts::TAU/24.).iter().filter(|&&c|c!=0).count()>1500);
                assert!(!g.draw.is_empty() && g.draw.len() % 6 == 0);
                assert!(g
                    .draw
                    .iter()
                    .all(|v| (0.0..=288.).contains(&v.x) && (0.0..=174.).contains(&v.y)));
                if angle == 0 {
                    let mut rgb = vec![200u8; W * H * 3];
                    for q in g.draw.chunks_exact(6) {
                        for x in q[0].x as usize..q[1].x as usize {
                            let i = 3 * (q[0].y as usize * W + x);
                            rgb[i..i + 3].copy_from_slice(&q[0].color.to_be_bytes()[1..]);
                        }
                    }
                    let folder = std::path::Path::new("../../BSR_AI_WORKSPACE/REPORTS/8D1c");
                    fs::create_dir_all(folder).unwrap();
                    fs::write(folder.join(format!("{name}.rgb")), rgb).unwrap();
                }
            }
        }
    }
}

//! Keyboard-only setup. Native rows own selection, game state and callbacks.
use super::*;
#[path="champ.rs"]
pub(crate) mod champ;

const HEADS: [&str; 4] = ["CAR", "TRACK", "RACE SETTINGS", "CONDITIONS"];
struct Item {
    index: usize,
    group: usize,
    title: String,
    value: String,
    locked: bool,
}

fn next_group(groups: &[usize], current: usize, reverse: bool) -> Option<usize> {
    let at = groups.iter().rposition(|&i| i <= current)?;
    Some(groups[step(at, groups.len(), !reverse)])
}

unsafe fn tabs(menu: usize, groups: &[usize], current: usize) {
    static DOWN: AtomicBool = AtomicBool::new(false);
    let pressed = crate::freecam::game_has_focus() && GetAsyncKeyState(9) < 0;
    if DOWN.swap(pressed, Ordering::Relaxed) || !pressed || WAITING.load(Ordering::Relaxed) != 0 {
        return;
    }
    let Some(target) = next_group(groups, current, GetAsyncKeyState(16) < 0) else {
        return;
    };
    // Use BSR's next/previous handlers, including their disabled-row filtering.
    let advance: unsafe extern "fastcall" fn(usize, usize) =
        std::mem::transmute(if target < current {
            0x417b20usize
        } else {
            0x417ab0usize
        });
    for _ in 0..20 {
        let Some(i) = safe_read_u32(menu + 0x70) else {
            break;
        };
        if i as usize == target || row(menu, i as usize).is_none() {
            break;
        }
        advance(menu, 0);
    }
    log_debug(&format!(
        "[9Cc] tab from={current} target={target} actual={:?}",
        safe_read_u32(menu + 0x70)
    ));
}

fn geometry(vw: f32, vh: f32, h: f32) -> Option<(f32, f32, f32, f32, f32)> {
    let col = ((vw * 0.9 - 20.) / 3.).min(580.);
    let cap = h + 26.;
    let body = (vh * 0.48).min(18. * h).min(vh - 3. * cap - 66.);
    let top = (vh - body - cap - 12.) * 0.5;
    if col < 324. || top < cap + 20. || body < 9. * h + 40. {
        return None;
    }
    Some(((vw - 3. * col - 20.) / 2., col, top, top + body, cap))
}

// Rectangles use a top-left origin until the engine's viewport call.
fn box_for_car(left: f32, col: f32, top: f32, field: f32, h: f32) -> [f32; 4] {
    [left + 12., top + h + 17., col - 24., field - top - h - 27.]
}
fn car_view([x, y, w, h]: [f32; 4], vw: f32, vh: f32, s: f32) -> [i32; 4] {
    let ratio = 0.4 * vw / (0.45 * vh);
    let width = w.min(h * ratio);
    let height = width / ratio;
    [
        (s * (x + (w - width) * 0.5)).round() as i32,
        (s * (vh - y - (h + height) * 0.5)).round() as i32,
        (s * width).round() as i32,
        (s * height).round() as i32,
    ]
}
// The menu frame is composited after the stock car. Paint its inset
// before the 3D pass instead, so the wheels and shadow remain visible.
fn inset(v: &mut Vec<D3dTlVertex>, [x, y, w, h]: [f32; 4], s: f32) {
    let mut band = |dy: f32, hh: f32, argb| {
        push_quad(
            v,
            Quad {
                x0: x * s,
                x1: (x + w) * s,
                y0: (y + dy) * s,
                y1: (y + dy + hh) * s,
                argb,
            },
        )
    };
    band(0., h, 0xff303033);
    let mut dy = 2.;
    while dy + 1.3 < h {
        band(dy, 1.3, 0xff505052);
        dy += 4.;
    }
}
#[derive(Clone, Copy)]
struct Underlay {
    car: usize,
    renderer: usize,
    rect: [i32; 4],
    view: [f32; 4],
    scale: f32,
    screen: [u32; 2],
}
thread_local! { static PENDING:Cell<Option<Underlay>>=const{Cell::new(None)}; }

// 47580C..47581A calls the optional pre-view callback as cdecl(view, context).
unsafe extern "C" fn before_car(car: usize, _context: usize) {
    let slot = (car + 0x4c) as *mut usize;
    if *slot != before_car as *const () as usize {
        return;
    }
    *slot = 0;
    paint_backdrops(car, 0);
}

// Only the first pre-view callback is guaranteed to precede both 3D views.
// Drain both requests together while the menu still has its full canvas.
fn take_views(port: usize, first: usize) -> [Option<Underlay>; 2] {
    let jobs = [PENDING.with(Cell::get), MAP_JOB.with(Cell::get)];
    if jobs[first].is_none_or(|j| j.car != port) {
        return [None, None];
    }
    [PENDING.with(Cell::take), MAP_JOB.with(Cell::take)]
}

unsafe fn paint_backdrops(port: usize, first: usize) {
    let jobs = take_views(port, first);
    let Some(primary) = jobs[first] else { return };
    let Some(app) = safe_read_u32(VA_APP_GLOBAL) else {
        return;
    };
    let r = primary.renderer;
    if safe_read_u32(app as usize + 0x2dd4c) != Some(r as u32)
        || safe_read_u32(r + 12) != Some(primary.screen[0])
        || safe_read_u32(r + 16) != Some(primary.screen[1])
    {
        return;
    }
    let mut vertices = Vec::with_capacity(1280);
    let mut mask = 0;
    for (i, job) in jobs.into_iter().enumerate() {
        let Some(j) = job else { continue };
        if j.renderer != r
            || j.screen != primary.screen
            || safe_read_u32(app as usize + [0x2d6b4, 0x2d948][i]) != Some(j.car as u32)
            || IsBadReadPtr(j.car as *const c_void, 0x24) != 0
            || std::ptr::read((j.car + 0x14) as *const [i32; 4]) != j.rect
        {
            continue;
        }
        inset(&mut vertices, j.view, j.scale);
        mask |= 1usize << i;
    }
    let hr = crate::sectors::draw_layer(r, &vertices, false);
    static LAST: AtomicUsize = AtomicUsize::new(0);
    if LAST.swap(1 + mask + first * 4, Ordering::Relaxed) != 1 + mask + first * 4 {
        log_debug(&format!(
            "[9Ce] first={first} car={} track={} hr={hr:?}",
            mask & 1 != 0,
            mask & 2 != 0
        ));
    }
}

#[test]
fn paired_views_9ce() {
    let job = |car| Underlay {
        car,
        renderer: 1,
        view: [0.; 4],
        scale: 1.,
        rect: [0; 4],
        screen: [1920, 1061],
    };
    for mask in 1..=3 {
        for first in 0..2 {
            if mask & (1 << first) == 0 {
                continue;
            }
            PENDING.with(|p| p.set((mask & 1 != 0).then_some(job(10))));
            MAP_JOB.with(|p| p.set((mask & 2 != 0).then_some(job(11))));
            assert!(take_views(99, first).iter().all(Option::is_none));
            let got = take_views(10 + first, first);
            assert_eq!(got[0].is_some(), mask & 1 != 0);
            assert_eq!(got[1].is_some(), mask & 2 != 0);
            assert!(take_views(11 - first, 1 - first)
                .iter()
                .all(Option::is_none));
        }
    }
}

unsafe fn arm_inset(menu: usize, r: usize, view: [f32; 4], s: f32, rect: [i32; 4]) -> Option<bool> {
    let app = app_ready()?.0;
    let car = safe_read_u32(app + 0x2d6b4)? as usize;
    let slot = (car + 0x4c) as *mut usize;
    let cb = before_car as *const () as usize;
    let prior = safe_read_u32(slot as usize)? as usize;
    let custom = garage::custom_selected(menu);
    if custom {
        if prior == cb {
            *slot = 0;
        }
        PENDING.with(|p| p.set(None));
        return Some(true);
    }
    if prior != 0 && prior != cb {
        static WARN: AtomicBool = AtomicBool::new(false);
        if !WARN.swap(true, Ordering::Relaxed) {
            log_debug("[9Cc] retained existing pre-view callback");
        }
        return Some(false);
    }
    let screen = [safe_read_u32(r + 12)?, safe_read_u32(r + 16)?];
    PENDING.with(|p| {
        p.set(Some(Underlay {
            car,
            renderer: r,
            view,
            scale: s,
            rect,
            screen,
        }))
    });
    *slot = cb;
    Some(false)
}

#[test]
fn inset_9cc() {
    for s in [1., 1.5, 2.] {
        let mut v = Vec::new();
        inset(&mut v, [12., 44., 546., 302.], s);
        assert!(v.len() > 12 && v.len() % 6 == 0);
        assert!(v.iter().all(|p| p.x >= 12. * s
            && p.x <= 558. * s
            && p.y >= 44. * s
            && p.y <= 346. * s
            && p.color >> 24 == 255));
        assert_eq!(v[0].color, 0xff303033);
        assert!(v.iter().any(|p| p.color != v[0].color));
    }
}

unsafe fn position_car(rect: [i32; 4]) -> Option<usize> {
    let app = app_ready()?.0;
    let car = safe_read_u32(app + 0x2d6b4)? as usize;
    let track = safe_read_u32(app + 0x2d948)? as usize;
    if car < 65536
        || track < 65536
        || car == track
        || IsBadReadPtr(car as *const c_void, 0x24) != 0
        || IsBadReadPtr(track as *const c_void, 0x24) != 0
    {
        return None;
    }
    let current = std::ptr::read((car + 0x14) as *const [i32; 4]);
    if current != rect {
        let set: unsafe extern "fastcall" fn(usize, usize, i32, i32, i32, i32) -> u8 =
            std::mem::transmute(0x475b50usize);
        let [x, y, w, h] = rect;
        let ok = set(car, 0, x, y, w, h);
        let actual = std::ptr::read((car + 0x14) as *const [i32; 4]);
        static LAST: AtomicUsize = AtomicUsize::new(0);
        if LAST.swap(car, Ordering::Relaxed) != car {
            log_debug(&format!(
                "[9Cc] car before={current:?} requested={rect:?} actual={actual:?} ok={ok}"
            ));
        }
        if ok == 0 || actual != rect {
            return None;
        }
    }
    Some(track)
}
// Separate one-shot background for the stock Menutrack viewport.
thread_local! { static MAP_JOB:Cell<Option<Underlay>>=const{Cell::new(None)}; }
unsafe extern "C" fn before_track_view(viewport: usize, _ctx: usize) {
    let slot = (viewport + 0x4c) as *mut usize;
    if *slot != before_track_view as *const () as usize {
        return;
    }
    *slot = 0;
    paint_backdrops(viewport, 1);
}

unsafe fn official_view(
    port: usize,
    official: bool,
    r: usize,
    view: [f32; 4],
    s: f32,
    rect: [i32; 4],
) -> bool {
    let visible = (port + 12) as *mut u8;
    if *visible > 1 {
        return false;
    }
    let slot = (port + 0x4c) as *mut usize;
    let cb = before_track_view as *const () as usize;
    let prev = safe_read_u32(slot as usize).unwrap_or(1) as usize;
    if prev == cb {
        *slot = 0
    }
    MAP_JOB.with(|p| p.set(None));
    let ready = || -> Option<()> {
        if !official
            || (prev != 0 && prev != cb)
            || safe_read_u32(port + 0x2c)? < 65536
            || safe_read_u32(port + 0x24)? < 65536
        {
            return None;
        }
        let [x, y, w, h] = rect;
        let screen = [safe_read_u32(r + 12)?, safe_read_u32(r + 16)?];
        if std::ptr::read((port + 0x14) as *const [i32; 4]) != rect {
            let set: unsafe extern "fastcall" fn(usize, usize, i32, i32, i32, i32) -> u8 =
                std::mem::transmute(0x475b50usize);
            if set(port, 0, x, y, w, h) == 0
                || std::ptr::read((port + 0x14) as *const [i32; 4]) != rect
            {
                return None;
            }
        }
        MAP_JOB.with(|p| {
            p.set(Some(Underlay {
                car: port,
                renderer: r,
                view,
                scale: s,
                rect,
                screen,
            }))
        });
        *slot = cb;
        Some(())
    };
    let active = ready().is_some();
    *visible = active as u8;
    static LAST: AtomicUsize = AtomicUsize::new(0);
    let mode = if active {
        1
    } else if official {
        2
    } else {
        3
    };
    if LAST.swap(mode, Ordering::Relaxed) != mode {
        log_debug(&format!(
            "[9Cd] official={official} native={active} rect={rect:?}"
        ))
    }
    active
}

fn lap_distance(pts: &[[f32; 4]]) -> f32 {
    pts.iter()
        .zip(pts.iter().cycle().skip(1))
        .map(|(p, q)| (p[0] - q[0]).hypot(p[1] - q[1]))
        .sum()
}
#[test]
fn official_preview_9cd() {
    assert_eq!(
        lap_distance(&[[0., 0., 0., 20.], [0., 3., 0., 20.], [4., 3., 0., 20.]]),
        12.
    );
    for (w, h) in [(1920., 1061.), (1366., 768.), (1280., 720.), (2560., 1080.)] {
        let (x, col, t, e, _) = geometry(w, h, 26.).unwrap();
        let mid = x + col + 10.;
        let field = e - 3. * ((e - t - 20.) / 10.).min(40.) - 10.;
        let area = [mid + 12., t + 43., col - 24., field - 34. - t - 51.];
        let [a, b, c, d] = car_view(area, w, h, 1.).map(|i| i as f32);
        assert!(
            a > mid && a + c < mid + col && h - b - d > t + 26. && h - b < field - 34. && d > 80.
        );
    }
}

#[test]
fn preview_9cb() {
    for (vw, vh, s) in [
        (1920., 1061., 1.),
        (1366., 768., 1.),
        (1280., 720., 1.),
        (1920., 1080., 2.),
        (2560., 1080., 1.),
    ] {
        let (x, col, t, e, cap) = geometry(vw, vh, 26.).unwrap();
        let field = e - 3. * ((e - t - 20.) / 10.).min(40.) - 10.;
        let area = box_for_car(x, col, t, field, 26.);
        let [a, b, w, h] = car_view(area, vw, vh, s).map(|p| p as f32 / s);
        assert!(a >= x && a + w <= x + col && vh - b - h >= t + 26. && vh - b < field);
        assert!(((t - cap - 8.) - (vh - e - 2. * cap - 20.)).abs() < 1.);
    }
}
fn oem_path(key: &str) -> Option<&'static Card> {
    static MAPS: OnceLock<HashMap<String, Card>> = OnceLock::new();
    MAPS.get_or_init(|| {
        climate::oem::KEYS
            .into_iter()
            .filter_map(|name| {
                let data = std::fs::read(format!("Jobs/oem-{name}-0.brake")).ok()?;
                let pts = crate::pace::parse(&data)?;
                let mut path = Vec::with_capacity(256);
                for i in 0..256 {
                    let p = pts[i * pts.len() / 256];
                    path.push((p[0], p[1], 0));
                }
                Some((
                    name.to_owned(),
                    Card {
                        path,
                        length: format!("{:.0} M", lap_distance(&pts)),
                        author: String::new(),
                        used: [false; 4],
                    },
                ))
            })
            .collect()
    })
    .get(key)
}

fn route(v: &mut Vec<D3dTlVertex>, card: &Card, s: f32, x: f32, y: f32, w: f32, h: f32) {
    let (mut l, mut r, mut b, mut t) = (f32::MAX, f32::MIN, f32::MAX, f32::MIN);
    for &(a, c, _) in &card.path {
        l = l.min(a);
        r = r.max(a);
        b = b.min(c);
        t = t.max(c);
    }
    let zoom = (w / (r - l).max(0.001)).min(h / (t - b).max(0.001));
    let xy = |i: usize| {
        let (a, c, _) = card.path[i % 256];
        (
            x + w * 0.5 + (a - (r + l) * 0.5) * zoom,
            y + h * 0.5 - (c - (t + b) * 0.5) * zoom,
        )
    };
    for i in 0..256 {
        let (a, b) = xy(i);
        let (c, d) = xy(i + 1);
        let len = (a - c).hypot(b - d);
        if len < 0.001 {
            continue;
        }
        let (u, q) = ((c - a) * 2. / len, (d - b) * 2. / len);
        let pt = |x: f32, y: f32| D3dTlVertex {
            x: x * s,
            y: y * s,
            z: 0.,
            rhw: 1.,
            color: COLORS[card.path[i].2],
        };
        let p = pt(a - q - u * 0.3, b + u - q * 0.3);
        let f = pt(a + q - u * 0.3, b - u - q * 0.3);
        let m = pt(c - q + u * 0.3, d + u + q * 0.3);
        let n = pt(c + q + u * 0.3, d - u + q * 0.3);
        v.extend([p, f, n, p, n, m]);
    }
    let (a, b) = xy(0);
    push_quad(
        v,
        Quad {
            x0: (a - 4.) * s,
            y0: (b - 4.) * s,
            x1: (a + 4.) * s,
            y1: (b + 4.) * s,
            argb: 0xffef1414,
        },
    );
}

#[test]
fn layout_9ca() {
    for (w, h) in [(1920., 1061.), (1366., 768.), (1280., 720.), (1600., 900.)] {
        let (x, col, top, end, cap) = geometry(w, h, 26.).unwrap();
        assert!(x + 3. * col + 20. < w && top > cap && end + 2. * cap + 30. < h);
    }
    assert!(geometry(800., 600., 26.).is_none());
}

unsafe fn string(p: usize) -> String {
    if p < 65536 {
        return String::new();
    }
    let mut bytes = Vec::new();
    for i in 0..44 {
        let a = p.wrapping_add(i) as *const u8;
        if i % 16 == 0 && IsBadReadPtr(a.cast(), 16) != 0 {
            break;
        }
        if *a == 0 {
            break;
        }
        bytes.push(if (*a).is_ascii_graphic() { *a } else { b' ' });
    }
    String::from_utf8_lossy(&bytes).trim().to_owned()
}

unsafe fn items(menu: usize, p: &Pair) -> Option<Vec<Item>> {
    let n = safe_read_u32(menu + 0x18)? as usize;
    if !(10..=20).contains(&n) {
        return None;
    }
    let mut list = Vec::new();
    let mut group = 0;
    for i in 0..n {
        let a = row(menu, i)?;
        let id = safe_read_u32(a)?;
        if id == CATEGORY {
            group = 1
        }
        if id == 0x7f02 {
            group = 3
        }
        let flags = safe_read_u32(a + 0x18)?;
        if flags & 255 == 0 || (flags >> 8) & 255 == 1 {
            continue;
        }
        let title = string(safe_read_u32(a + 4)? as usize);
        let v = safe_read_u32(a + 0x10)? as usize;
        let mut value = String::new();
        if v >= 65536 {
            if let Some(w) = safe_read_u32(v + 4).filter(|&w| w >= 65536) {
                if let Some(ptr) = safe_read_u32(w as usize + 0x48) {
                    value = string(ptr as usize)
                }
            }
            if value.is_empty() && safe_read_u32(v) == Some(2) {
                value = string(v + 8)
            }
        }
        let title = match id {
            CATEGORY => {
                value = if p.index >= CUSTOM {
                    "CUSTOM"
                } else {
                    "OFFICIAL"
                }
                .into();
                "TRACK TYPE".into()
            }
            0x7f02 => "SEASON".into(),
            0x7f03 => "TIME OF DAY".into(),
            _ => title,
        };
        if title.is_empty() {
            return None;
        }
        list.push(Item {
            index: i,
            group,
            title,
            value,
            locked: flags & 0xff0000 != 0,
        });
        if group == 1 && a != p.category && a != p.track {
            group = 2
        }
    }
    if list.first()?.index != 0 || list.last()?.index != n - 1 || group != 3 {
        return None;
    }
    Some(list)
}

fn fit(mut msg: String, max: i32, measure: impl Fn(&str) -> i32) -> String {
    if measure(&msg) <= max {
        return msg;
    }
    while !msg.is_empty() && measure(&format!("{msg}..")) > max {
        msg.pop();
    }
    format!("{msg}..")
}

pub(super) unsafe fn render(
    manager: usize,
    window: usize,
    r: usize,
    menu: usize,
) -> Option<[f32; 4]> {
    let pair = current_pair(menu)?;
    let scale = current_ui_scale().max(1.);
    let vw = safe_read_u32(r + 12)? as f32 / scale;
    let vh = safe_read_u32(r + 16)? as f32 / scale;
    if !(960.0..=16384.).contains(&vw) || !(560.0..=16384.).contains(&vh) {
        return None;
    }
    let font = safe_read_u32(manager + 0x200)? as usize;
    let accent = safe_read_u32(manager + 0x204)? as usize;
    let grey = safe_read_u32(manager + 0x208)? as usize;
    if font.min(accent).min(grey) < 65536 {
        return None;
    }
    let mut x = 0;
    let mut y = 0;
    hook_menu_calc_pos(menu, 0, &mut x, &mut y);
    let mut list = items(menu, &pair)?;
    let (heading, hint) = if pair.mode == 0 {
        ("PRACTICE".to_string(), "TAB  /  SHIFT + TAB".to_string())
    } else {
        let labels = champ::header(menu, &pair, &mut list);
        champ::preset(menu, &pair, &list);
        labels
    };
    let go = list.first()?;
    let back = list.last()?;
    let fields = &list[1..list.len() - 1];
    let mut groups = vec![go.index];
    let mut counts = [0usize; 4];
    for g in 0..4 {
        counts[g] = fields.iter().filter(|a| a.group == g).count();
        if let Some(a) = fields.iter().find(|a| a.group == g && !a.locked) {
            groups.push(a.index)
        }
    }
    groups.push(back.index);
    let index = safe_read_u32(menu + 0x70)? as usize;
    if !list.iter().any(|a| a.index == index) || counts[0] != 3 || counts[1] != 3 {
        return None;
    }
    let h = (text_extent(font, "0").1 as f32 + 6.).clamp(22., 36.);
    let (left, col, top, end, cap) = geometry(vw, vh, h)?;
    let width = 3. * col + 20.;
    let mid = left + col + 10.;
    let right = mid + col + 10.;
    let mut v = Vec::with_capacity(8500);

    let mut labels = Vec::new();
    let mut put = |face: usize, x: f32, y: f32, w: f32, align: i32, msg: &str| {
        let msg = fit(msg.into(), w as i32, |st| text_extent(face, st).0);
        let (tw, th) = text_extent(face, &msg);
        let px = x + (w - tw as f32) * (align + 1) as f32 * 0.5;
        labels.push((
            face,
            px.round() as i32,
            (vh - y - (h + th as f32) * 0.5).round() as i32,
            msg,
        ));
    };

    let start = top - cap - 8.;
    classic_frame(&mut v, scale, mid, start, col, cap);
    put(font, mid, start + 13., col, 0, &heading);
    let cursor = safe_read_u32(pair.cv + 0x30)? as usize;
    let pct = launch::percentage(cursor);
    if pct.is_none() {
        tabs(menu, &groups, index)
    }
    let selected = safe_read_u32(menu + 0x70)? as usize;
    let pos = if pair.index >= CUSTOM {
        resident(safe_read_u32(VA_APP_GLOBAL)? as usize, pair.index)?.0
    } else {
        pair.index as usize
    };
    let sel = selection(menu, &pair, pos);
    let card = if pair.index >= CUSTOM {
        let entry = library()?.get(pos)?;
        let cards = DATA.get_or_init(|| {
            std::fs::read_to_string("cards.tsv")
                .unwrap_or_default()
                .lines()
                .filter_map(parse_card)
                .collect()
        });
        cards.get(std::str::from_utf8(&entry.key).ok()?)
    } else {
        let app = app_ready()?.0;
        let key = string(safe_read_u32(app + 0x1c8 + 4 * pair.index as usize)? as usize);
        oem_path(&key.to_ascii_lowercase())
    };
    let car_pitch = ((end - top - 20.) / 10.).min(40.);
    let field_y = end - 3. * car_pitch - 10.;
    let view = box_for_car(left, col, top, field_y, h);
    let track_port = position_car(car_view(view, vw, vh, scale))?;
    let conditions = end + 10.;
    let footer = conditions + cap + 10.;
    framed(&mut v, scale, left, top, col, end - top, Some(view));
    if arm_inset(menu, r, view, scale, car_view(view, vw, vh, scale)).unwrap_or(false) {
        inset(&mut v, view, scale);
    }
    let stats_y = field_y - h - 8.;
    let map_view = [mid + 12., top + h + 17., col - 24., stats_y - top - h - 25.];
    let native = official_view(
        track_port,
        pair.index < CUSTOM,
        r,
        map_view,
        scale,
        car_view(map_view, vw, vh, scale),
    );
    framed(
        &mut v,
        scale,
        mid,
        top,
        col,
        end - top,
        native.then_some(map_view),
    );
    classic_frame(&mut v, scale, right, top, col, end - top);
    classic_frame(&mut v, scale, left, conditions, width, cap);
    classic_frame(&mut v, scale, left, footer, width, cap);
    let map_y = top + h + 22.;
    if let Some(card) = card {
        if !native {
            route(
                &mut v,
                card,
                scale,
                mid + 26.,
                map_y,
                col - 52.,
                stats_y - map_y - 16. - if card.author.is_empty() { 0. } else { h },
            );
        }
        let surface = match card.used.iter().filter(|&&b| b).count() {
            0 => "",
            1 => NAMES[card.used.iter().position(|&b| b).unwrap_or(0)],
            _ => "MIXED",
        };
        put(font, mid + 15., stats_y, col * 0.3, -1, &card.length);
        put(font, mid + col * 0.3, stats_y, col * 0.29, 0, surface);
        if !card.author.is_empty() {
            put(
                font,
                mid + 14.,
                stats_y - h,
                col - 28.,
                0,
                &format!("BY {}", card.author),
            )
        }
    } else if !native {
        put(font, mid, top + (stats_y - top) / 2., col, 0, "PREVIEW N/A")
    }
    if let Some(pb) = sel.map(crate::records::card) {
        put(font, mid + col * 0.59, stats_y, col * 0.41 - 14., 1, &pb)
    }
    put(font, mid, top + 10., col, 0, "TRACK");
    put(font, left, top + 10., col, 0, "CAR");
    put(
        font,
        right,
        top + 10.,
        col,
        0,
        if pair.mode == 0 {
            "PRACTICE SETTINGS"
        } else {
            HEADS[2]
        },
    );
    if pair.mode == 0 && counts[2] == 1 {
        let keys = [
            ("UP / DOWN", "SELECT"),
            ("LEFT / RIGHT", "CHANGE"),
            ("TAB", "NEXT GROUP"),
            ("SHIFT + TAB", "PREV GROUP"),
            ("ENTER", "CONFIRM"),
            ("ESC", "BACK"),
        ];
        for (i, (key, action)) in keys.iter().enumerate() {
            let yy = top + 10. + h + (end - top - h - 20.) * (i as f32 + 1.5) / 7. - h * 0.5;
            put(font, left + 14., yy, col * 0.5 - 16., -1, key);
            put(font, left + col * 0.5, yy, col * 0.5 - 14., 1, action);
        }
    }
    for g in 0..4 {
        for (j, a) in fields.iter().filter(|a| a.group == g).enumerate() {
            let (xx, yy, ww) = match g {
                0 => (left, field_y + j as f32 * car_pitch, col),
                1 => (mid, field_y + j as f32 * car_pitch, col),
                2 if pair.mode == 0 && counts[2] == 1 => (
                    right,
                    top + 10. + h + (end - top - h - 20.) / 14. - h * 0.5,
                    col,
                ),
                2 => (
                    right,
                    top + h + 10. + (j as f32 + 0.5) * (end - top - h - 20.) / counts[g] as f32
                        - h * 0.5,
                    col,
                ),
                _ => (left + j as f32 * (col + 10.), conditions + 13., col),
            };
            let active = a.index == selected;
            let face = if a.locked {
                grey
            } else if active {
                accent
            } else {
                font
            };
            let value = if active && !a.locked && !a.value.is_empty() {
                format!("< {} >", a.value)
            } else {
                a.value.clone()
            };
            let lw = (text_extent(face, &a.title).0 as f32).min((ww - 40.) * 0.55);
            put(face, xx + 14., yy, lw + 1., -1, &a.title);
            put(face, xx + lw + 22., yy, ww - lw - 36., 1, &value);
        }
    }
    let status = if let Some(n) = pct {
        format!("LOADING   {n}%")
    } else if cursor == retry() {
        "RETRY".into()
    } else if cursor == busy() {
        "LOADING".into()
    } else {
        "GO!".into()
    };
    put(
        if selected == back.index { accent } else { font },
        left + 18.,
        footer + 13.,
        col * 0.4,
        -1,
        "BACK",
    );
    put(
        font,
        left + col * 0.45,
        footer + 13.,
        col * 0.54,
        0,
        "R  RECORDS",
    );
    put(font, mid, footer + 13., col, 0, &hint);
    put(
        if selected == 0 || pct.is_some() {
            accent
        } else {
            font
        },
        right,
        footer + 13.,
        col - 20.,
        1,
        &status,
    );
    if let Some(n) = pct {
        push_quad(
            &mut v,
            Quad {
                x0: (left + 14.) * scale,
                x1: (left + 14. + (width - 28.) * n.min(100) as f32 / 100.) * scale,
                y0: (footer + cap - 10.) * scale,
                y1: (footer + cap - 7.) * scale,
                argb: 0xffe00000,
            },
        );
    }
    // Same native window position setter as 41988C. Hide only its children.
    let move_window: unsafe extern "fastcall" fn(usize, usize, i32, i32) =
        std::mem::transmute(0x464ef0usize);
    move_window(window, 0, -20000, -20000);
    draw_tris(r, &v);
    let text: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    for (f, x, y, msg) in labels {
        if let Ok(c) = CString::new(msg) {
            text(f, 0, r, x, y, c.as_ptr())
        }
    }
    static LOGGED: AtomicUsize = AtomicUsize::new(0);
    if LOGGED.swap(menu, Ordering::Relaxed) != menu {
        log_debug(&format!(
            "[9Cc] {heading} {vw}x{vh} groups={groups:?} rows={:?}",
            list.iter()
                .map(|a| (&a.title, &a.value))
                .collect::<Vec<_>>()
        ));
    }
    Some(view.map(|a| a * scale))
}

#[test]
fn sections_9c() {
    for groups in [&[0, 1, 4, 7, 14, 18][..], &[0, 1, 4, 7, 8, 11][..]] {
        for (i, &item) in groups.iter().enumerate() {
            assert_eq!(
                next_group(groups, item, false),
                Some(groups[(i + 1) % groups.len()])
            );
            assert_eq!(
                next_group(groups, item, true),
                Some(groups[(i + groups.len() - 1) % groups.len()])
            );
        }
        assert_eq!(next_group(groups, 5, false), Some(7));
    }
    assert_eq!(fit("COUNTRYSIDE".into(), 7, |s| s.len() as i32), "COUNT..");
}

pub(super) fn classic_frame(v: &mut Vec<D3dTlVertex>, s: f32, left: f32, y: f32, w: f32, hh: f32) {
    framed(v, s, left, y, w, hh, None)
}
fn framed(
    v: &mut Vec<D3dTlVertex>,
    s: f32,
    left: f32,
    y: f32,
    w: f32,
    hh: f32,
    hole: Option<[f32; 4]>,
) {
    let fill = |v: &mut Vec<D3dTlVertex>, x: f32, y: f32, w: f32, h: f32, color: u32| {
        push_quad(
            v,
            Quad {
                x0: x * s,
                y0: y * s,
                x1: (x + w) * s,
                y1: (y + h) * s,
                argb: color,
            },
        );
    };

    let rect = |v: &mut Vec<D3dTlVertex>, x: f32, y: f32, w: f32, h: f32, color: u32| {
        if let Some([a, b, c, d]) = hole {
            let l = x.max(a);
            let r = (x + w).min(a + c);
            let u = y.max(b);
            let z = (y + h).min(b + d);
            if l < r && u < z {
                if y < u {
                    fill(v, x, y, w, u - y, color)
                }
                if z < y + h {
                    fill(v, x, z, w, y + h - z, color)
                }
                if x < l {
                    fill(v, x, u, l - x, z - u, color)
                }
                if r < x + w {
                    fill(v, r, u, x + w - r, z - u, color)
                }
                return;
            }
        }
        fill(v, x, y, w, h, color);
    };
    for (inset, color) in [
        (0., 0xff292426),
        (1., 0xffb3a8a6),
        (2., 0xffded8d5),
        (3., 0xff756d6d),
        (4., 0xff161416),
        (6., 0xff414142),
    ] {
        let rad = 18. - inset;
        let x = left + inset;
        let y0 = y + inset;
        let bw = w - 2. * inset;
        let bh = hh - 2. * inset;
        rect(v, x, y0 + rad, bw, bh - 2. * rad, color);
        for j in 0..rad as usize {
            let dy = j as f32;
            let cut = corner(rad, dy + 0.5);
            for yy in [y0 + dy, y0 + bh - 1. - dy] {
                rect(v, x + cut, yy, bw - 2. * cut, 1., color);
            }
        }
    }
    rect(
        v,
        left + w * 0.70,
        y + 6.,
        w * 0.30 - 18.,
        hh - 12.,
        0x45000000,
    );
    let mut dy = 7.;
    while dy + 1. < hh - 6. {
        let cut = 6. + corner(12., dy.min(hh - dy) - 6.);
        rect(v, left + cut, y + dy, w - 2. * cut, 1.3, 0x44dddddd);
        dy += 4.;
    }
}

#[test]
fn native_rows_9c() {
    for race in [1, 7] {
        let n = 11 + race;
        let mut menu = [0usize; 64];
        let mut rows = [[0usize; 8]; 20];
        let mut widget = [0usize; 24];
        let mut value = [0usize; 16];
        widget[18] = b"Expert STD\0".as_ptr() as usize;
        value[1] = widget.as_ptr() as usize;
        menu[6] = n;
        for i in 0..n {
            rows[i][0] = if i == 4 {
                CATEGORY as usize
            } else if i == n - 4 {
                0x7f02
            } else {
                i
            };
            rows[i][1] = b"CLASS\0".as_ptr() as usize;
            rows[i][4] = value.as_ptr() as usize;
            rows[i][6] = 1;
            menu[7 + i] = rows[i].as_ptr() as usize;
        }
        let p = Pair {
            total: 10,
            mode: 0,
            category: menu[11],
            track: menu[12],
            cv: 0,
            tv: 0,
            index: 8,
        };
        let list = unsafe { items(menu.as_ptr() as usize, &p) }.unwrap();
        assert_eq!(list[4].value, "CUSTOM");
        assert_eq!(list[2].value, "Expert STD");
        let mut counts = [0; 4];
        for a in &list[1..n - 1] {
            counts[a.group] += 1
        }
        assert_eq!(counts, [3, 3, race, 3]);
    }
}

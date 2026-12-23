//! Track information and race setup.
#[path="setup.rs"]
mod setup;
pub(crate) use setup::champ;
use super::*;
#[path="garage.rs"]
pub(super) mod garage;
use crate::sectors::{draw_tris, push_quad, text_extent, Quad};
use std::cell::Cell;
use std::collections::HashMap;
const COLORS: [u32; 4] = [0xfffafafa, 0xffffa455, 0xff78df83, 0xffffdf7b];
const NAMES: [&str; 4] = ["ASPHALT", "GRAVEL", "GRASS", "SAND"];
struct Card {
    length: String,
    author: String,
    path: Vec<(f32, f32, usize)>,
    used: [bool; 4],
}
fn parse_card(line: &str) -> Option<(String, Card)> {
    let mut f = line.split('\t');
    let key = f.next()?;
    let metres = f.next()?.parse::<f32>().ok()?;
    let author = f.next()?;
    if !(0.1..=4000.).contains(&metres)
        || author.len() > 24
        || !author.bytes().all(|b| (32..127).contains(&b))
    {
        return None;
    }
    let mut path = Vec::with_capacity(256);
    let mut used = [false; 4];
    for triple in f.next()?.split_ascii_whitespace().take(257) {
        let mut cols = triple.split(',');
        let x = cols.next()?.parse::<u16>().ok()?;
        let y = cols.next()?.parse::<u16>().ok()?;
        let k = cols.next()?.parse::<usize>().ok()?;
        if x > 1000 || y > 1000 || cols.next().is_some() {
            return None;
        }
        *used.get_mut(k)? = true;
        path.push((x as f32 / 1000., y as f32 / 1000., k));
    }
    if path.len() != 256 || f.next().is_some() {
        return None;
    }
    Some((
        key.into(),
        Card {
            length: format!("{metres:.1} M"),
            author: author.into(),
            path,
            used,
        },
    ))
}
static DATA: OnceLock<HashMap<String, Card>> = OnceLock::new();
thread_local! {static WINDOW:Cell<(usize,i32)>=const{Cell::new((0,0))};}
fn place(vw: i32, x: i32, width: i32) -> i32 {
    // At low resolutions allocate free space on one side of a centred window.
    if width < 100
        || width > vw
        || x.abs_diff((vw - width) / 2) > 4
        || vw - width < 228
        || space(vw, x, width).is_some()
    {
        return x;
    }
    (vw - width - 12).min(348)
}
pub(crate) unsafe fn placed(menu: usize, out: *mut i32) {
    if out.is_null() || !MENUS.iter().any(|m| m.load(Ordering::Relaxed) == menu) {
        return;
    }
    let Some(p) = current_pair(menu) else { return };
    if p.index < CUSTOM {
        WINDOW.with(|w| w.set((menu, *out)));
        return;
    }
    let geometry = || -> Option<(i32, i32)> {
        let manager = safe_read_u32(menu + 0x6c)? as usize;
        let win = safe_read_u32(manager + 0x1cc)? as usize;
        let ctx = safe_read_u32(win + 0x12c)? as usize;
        let r = safe_read_u32(ctx + 0x90)? as usize;
        let vw = (safe_read_u32(r + 12)? as f32 / current_ui_scale().max(1.)) as i32;
        if !(320..=16384).contains(&vw) {
            return None;
        }
        Some((vw, safe_read_u32(win + 16)? as i32))
    };
    if let Some((vw, width)) = geometry() {
        *out = place(vw, *out, width);
    }
    WINDOW.with(|w| w.set((menu, *out)));
}
fn corner(radius: f32, depth: f32) -> f32 {
    let d = (radius - depth).clamp(0., radius);
    radius - (radius * radius - d * d).sqrt()
}
fn space(vw: i32, x: i32, width: i32) -> Option<(i32, i32)> {
    if x < 0 || width < 100 || width > vw || x > vw - width {
        return None;
    }
    let right = vw - x - width;
    let w = (x.max(right) - 28).min(320);
    if w < 184 {
        return None;
    }
    Some((
        if x >= right {
            x - w - 12
        } else {
            x + width + 12
        },
        w,
    ))
}
pub(super) fn jump(pos: usize, n: usize, right: bool, fast: bool) -> usize {
    if !fast || n <= 10 {
        return step(pos, n, right);
    }
    if right {
        (pos + 10).min(n - 1)
    } else {
        pos.saturating_sub(10)
    }
}
type Paint = unsafe extern "fastcall" fn(usize, usize, usize, usize, usize) -> u8;
pub(super) unsafe extern "fastcall" fn paint(
    manager: usize,
    edx: usize,
    window: usize,
    renderer: usize,
    menu: usize,
) -> u8 {
    if champ::chooser(manager,window,renderer,menu).is_some(){return 1}
    let orig: Paint = std::mem::transmute(0x419860usize);
    let label = garage::display_model(menu);
    let view=setup::render(manager,window,renderer,menu);
    let grouped=view.is_some();
    if !grouped && MENUS.iter().any(|m|m.load(Ordering::Relaxed)==menu) {
        static FALLBACK:AtomicUsize=AtomicUsize::new(0);
        if FALLBACK.swap(menu,Ordering::Relaxed)!=menu {
            log_debug(&format!("[9Cb] original layout rows={:?} selected={:?}",safe_read_u32(menu+0x18),safe_read_u32(menu+0x70)));
        }
    }
    let result = if grouped {1} else {orig(manager, edx, window, renderer, menu)};
    if let Some((ptr, original)) = label { *ptr = original; }
    if result != 0 && MENUS.iter().any(|m| m.load(Ordering::Relaxed) == menu) {
        let _ = draw(manager, window, renderer, menu,view);
    }
    result
}
unsafe fn draw(manager: usize, window: usize, r: usize, menu: usize, view:Option<[f32;4]>) -> Option<()> {
    let grouped=view.is_some();
    let (owner, x) = WINDOW.with(Cell::get);
    if owner != menu || r < 65536 || window < 65536 || manager < 65536 {
        return None;
    }
    garage::preview(menu,r,x,window,view);
    let pair = current_pair(menu)?;
    let custom = if pair.index < CUSTOM {
        None
    } else {
        let (pos, _) = resident(safe_read_u32(VA_APP_GLOBAL)? as usize, pair.index)?;
        let list = library()?;
        let entry = list.get(pos)?;
        let cards = DATA.get_or_init(|| {
            std::fs::read_to_string("cards.tsv").unwrap_or_default()
                .lines().filter_map(parse_card).collect()
        });
        let card = cards.get(std::str::from_utf8(&entry.key).ok()?)?;
        Some((pos,entry,card,list.len()))
    };
    let pos=custom.map_or(pair.index as usize,|v|v.0);
    let s = current_ui_scale().max(1.);
    let rw = safe_read_u32(r + 12)? as f32;
    let rh = safe_read_u32(r + 16)? as f32;
    if !(320.0..=16384.).contains(&rw) || !(240.0..=16384.).contains(&rh) {
        return None;
    }
    let vh = rh / s;
    let width = safe_read_u32(window + 16)? as i32;
    let area = if grouped {Some(((rw/s*0.5-235.) as i32,470))}else{space((rw / s) as i32, x, width)};
    static LAST: AtomicUsize = AtomicUsize::new(0);
    let token = menu.wrapping_add(pos).wrapping_add(width as usize);
    if LAST.swap(token, Ordering::Relaxed) != token {
        log_debug(&format!(
            "[5V] item={} window={x}/{width} screen={rw}x{rh} scale={s} panel={area:?}",
            pos + 1
        ));
    }
    let (left, w) = area?;
    let left = left as f32;
    let w = w as f32;
    let font = safe_read_u32(manager + 0x200)? as usize;
    let accent = safe_read_u32(manager + 0x204)? as usize;
    if font < 65536 || accent < 65536 {
        return None;
    }
    let h = text_extent(font, "0").1.clamp(12, 36) as f32 + 4.;
    let lines = custom.map_or(0, |(_,_,card,_)|5 + card.used.iter().filter(|v| **v).count() + usize::from(!card.author.is_empty()));
    let fixed = h * lines as f32 + 75.;
    let size = (w - 32.).min(if grouped {(vh*0.53-fixed).max(86.)} else {vh - 80. - fixed});
    if size < 86. {
        return None;
    }
    let pointer = safe_read_u32(pair.cv + 0x30)? as usize;
    let progress = custom.and_then(|_|launch::percentage(pointer));
    let capacity = (((vh - 80. - 64.) / h).floor() as usize)
        .saturating_sub(2)
        .min(16);
    let selected=selection(menu,&pair,pos);
    let browser = if capacity >= 9 && progress.is_none() {
        selected.and_then(|sel| crate::records::browser::view(sel, capacity))
    } else {
        None
    };
    let hint = custom.is_none() && browser.is_none();
    if grouped && browser.is_none() {return Some(())}
    if hint && (capacity < 9 || selected.is_none()) { return None; }
    let height = if browser.is_some() {
        (capacity + 2) as f32 * h + 64.
    } else {
        fixed + size
    };
    let top = if grouped && browser.is_none(){vh-height-10.}else{(vh-height)*0.5};
    let bottom = top + height;
    let mut v = Vec::with_capacity(1800);
    let rect = |v: &mut Vec<D3dTlVertex>, x: f32, y: f32, w: f32, h: f32, color: u32| {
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
    let mut labels = Vec::new();
    let mut line = |face: usize, dx: f32, y: f32, mut msg: String| {
        while !msg.is_empty() && text_extent(face, &msg).0 as f32 > w - dx.max(14.) - 14. {
            msg.pop();
        }
        if !msg.is_empty() {
            let dx = if dx == 0. {
                (w - text_extent(face, &msg).0 as f32) * 0.5
            } else {
                dx
            };
            labels.push((face, left + dx, vh - y - h + 2., msg));
        }
    };
    // Two rounded frames echo the native title and list. Draw in virtual units.
    let cap = 2. * h + 20.;
    let map_y = top + cap + 15.;
    let map_x = left + (w - size) * 0.5;
    let mut frame = |y: f32, hh: f32| setup::classic_frame(&mut v,s,left,y,w,hh);
    if hint {
        // Use the free side of the menu, below the native track preview.
        let y = vh - h - 36.;
        frame(y, h + 24.);
        draw_tris(r, &v);
        let text: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
        let dx = (w - text_extent(font, "R  RECORDS").0 as f32) * 0.5;
        text(font, 0, r, (left + dx).round() as i32, 14, b"R  RECORDS\0".as_ptr().cast());
        return Some(());
    }
    frame(top, cap);
    frame(top + cap + 4., height - cap - 4.);
    line(
        font,
        0.,
        top + 10.,
        match &browser {
            Some((true, _)) => "LAP HISTORY".into(),
            Some((false, _)) => "RECORDS".into(),
            None => format!("CUSTOM   {:02} / {:02}", pos + 1, custom?.3),
        },
    );
    line(
        accent,
        0.,
        top + 10. + h,
        (match custom {
            Some((_,entry,_,_))=>entry.name.to_str().ok()?,
            None=>selected?.oem?,
        })
            .replace('_', " ")
            .to_ascii_uppercase(),
    );
    if let Some((_, rows)) = browser {
        for (i, (red, msg)) in rows.into_iter().enumerate() {
            line(
                if red { accent } else { font },
                0.,
                map_y + i as f32 * h,
                msg,
            );
        }
    } else {
        let (_,_,card,total)=custom?;
        rect(
            &mut v,
            left + 10.,
            map_y - 1.,
            w - 20.,
            size + 2.,
            0x700c0b0b,
        );
        rect(
            &mut v,
            left + 10.,
            map_y + size + 4.,
            w - 20.,
            1.,
            0x99d1cbcb,
        );
        let xy = |i: usize| {
            let (x, y, _) = card.path[i % 256];
            (
                map_x + 6. + (size - 12.) * x,
                map_y + 6. + (size - 12.) * (1. - y),
            )
        };
        for i in 0..256 {
            let (x, y) = xy(i);
            let (a, b) = xy(i + 1);
            let len = (a - x).hypot(b - y);
            if len < 0.001 {
                continue;
            }
            let u = (a - x) * 2. / len;
            let t = (b - y) * 2. / len;
            let color = COLORS[card.path[i].2];
            let point = |x: f32, y: f32| D3dTlVertex {
                x: x * s,
                y: y * s,
                z: 0.,
                rhw: 1.,
                color,
            };
            let p = point(x - t - u * 0.25, y + u - t * 0.25);
            let q = point(x + t - u * 0.25, y - u - t * 0.25);
            let m = point(a - t + u * 0.25, b + u + t * 0.25);
            let n = point(a + t + u * 0.25, b - u + t * 0.25);
            v.extend([p, q, n, p, n, m]);
        }
        let (sx, sy) = xy(0);
        rect(&mut v, sx - 5., sy - 5., 10., 10., 0xff100c0c);
        rect(&mut v, sx - 3., sy - 3., 6., 6., 0xffed191a);
        let mut y = map_y + size + 12.;
        line(font, 14., y, format!("LAP   {}", card.length));
        y += h;
        let pb = selection(menu, &pair, pos)
            .map(crate::records::card)
            .unwrap_or_else(|| "BEST  N/A".into());
        line(font, 14., y, pb);
        y += h;
        if !card.author.is_empty() {
            line(font, 14., y, format!("BY {}", card.author));
            y += h;
        }
        for i in 0..4 {
            if card.used[i] {
                rect(&mut v, left + 15., y + h * 0.5 - 3., 8., 6., COLORS[i]);
                line(font, 32., y, NAMES[i].to_owned());
                y += h;
            }
        }
        rect(
            &mut v,
            left + 12.,
            bottom - h - 21.,
            w - 24.,
            3.,
            0xff211e20,
        );
        if grouped {
            line(font,0.,bottom-h-14.,if total>10 {"SHIFT + ARROWS   10".into()} else {"R  RECORDS".into()});
        } else if let Some(pct) = progress {
            rect(
                &mut v,
                left + 12.,
                bottom - h - 21.,
                (w - 24.) * pct as f32 / 100.,
                3.,
                0xffed191a,
            );
            line(accent, 0., bottom - h - 14., format!("LOADING   {pct}%"));
        } else {
            line(
                font,
                0.,
                bottom - h - 14.,
                if capacity >= 9 {
                    "R  RECORDS"
                } else if total > 10 {
                    "SHIFT + ARROWS   10"
                } else {
                    "GO!"
                }
                .into(),
            );
        }
    }
    draw_tris(r, &v);
    let text: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    for (face, x, y, msg) in labels {
        let cs = CString::new(msg).ok()?;
        text(face, 0, r, x.round() as i32, y.round() as i32, cs.as_ptr());
    }
    Some(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn frame_corners() {
        for radius in 12..=18 {
            let r = radius as f32;
            assert_eq!(corner(r, 0.), r);
            assert_eq!(corner(r, r + 10.), 0.);
            for i in 0..radius {
                assert!(corner(r, i as f32) >= corner(r, i as f32 + 1.));
            }
        }
    }
    #[test]
    fn placement() {
        for vw in [640, 800, 1024, 1280, 1920, 2560] {
            for x in (0..=vw - 400).step_by(10) {
                if let Some((l, w)) = space(vw, x, 400) {
                    assert!(l >= 12 && l + w <= vw - 12 && (l + w <= x - 12 || l >= x + 412));
                }
            }
        }
        assert_eq!(space(640, 120, 400), None);
        for vw in 640..2048 {
            let x = place(vw, (vw - 400) / 2, 400);
            assert!(space(vw, x, 400).is_some() && x + 400 <= vw - 12);
        }
        assert_eq!(place(640, 70, 500), 70);
    }
    #[test]
    fn paging() {
        for n in [4, 50, 100] {
            for p in 0..n {
                for d in [false, true] {
                    assert!(jump(p, n, d, true) < n);
                    assert_eq!(jump(p, n, d, false), step(p, n, d));
                }
            }
        }
        assert_eq!(jump(5, 100, true, true), 15);
    }
    #[test]
    fn actual_cards() {
        let path = std::path::Path::new("../../BSR_Diagnostics/5X2/Game/cards.tsv");
        if !path.exists() {
            return;
        }
        let mut count = 0;
        for row in std::fs::read_to_string(path).unwrap().lines() {
            let (_, c) = parse_card(row).unwrap();
            assert!(c.used.iter().any(|b| *b));
            count += 1;
        }
        assert_eq!(
            count,
            std::fs::read_to_string("../../BSR_Diagnostics/5X2/Game/library.tsv")
                .unwrap()
                .lines()
                .count()
        );
    }
    #[test]
    fn cards() {
        let line = format!("zz0001\t250.0\tTEST\t{}", "500,1000,3 ".repeat(256));
        assert!(parse_card(&line).unwrap().1.used[3]);
        assert!(parse_card(&line.replace(",3", ",4")).is_none());
    }
}

// Snapshot the actual published variant once, never read the menu preference mid-race.
static STRIP: Mutex<Option<CString>> = Mutex::new(None);
pub(crate) fn loaded(meta: Option<&str>) {
    let value = meta.and_then(|m| {
        let key = std::path::Path::new(m).parent()?.file_name()?.to_str()?;
        let entry = library()?.get(ordinal(key)?)?;
        let tag = std::fs::read_to_string(format!("Jobs/{key}.ready")).ok()?;
        let caption = climate::caption(tag.trim())?;
        let name = entry
            .name
            .to_str()
            .ok()?
            .replace('_', " ")
            .to_ascii_uppercase();
        let text = format!("{name}  /  {caption}");
        if text.len() >= 50 {
            return CString::new(text.replace("  /  ", "/")).ok();
        }
        CString::new(text).ok()
    });
    if let Ok(mut strip) = STRIP.lock() {
        *strip = value;
    }
}
pub(crate) unsafe fn footer(renderer: usize) {
    if renderer < 65536 {
        return;
    }
    let Ok(strip) = STRIP.try_lock() else { return };
    let Some(cs) = strip.as_ref() else { return };
    let Some(app) = safe_read_u32(VA_APP_GLOBAL) else {
        return;
    };
    if app < 65536 {
        return;
    }
    let font = crate::sectors::app_font(app as usize, crate::sectors::APP_FONT_WHITE);
    if font == 0 {
        return;
    }
    let s = current_ui_scale().max(1.);
    let rw = *((renderer + 12) as *const i32) as f32;
    let rh = *((renderer + 16) as *const i32) as f32;
    let (w, h) = text_extent(font, cs.to_str().unwrap_or(""));
    if w <= 0 || h <= 0 || w as f32 * s > rw * 0.56 {
        return;
    }
    let x = (rw / s - w as f32) * 0.5;
    let y = 18.;
    let mut v = Vec::with_capacity(12);
    push_quad(
        &mut v,
        Quad {
            x0: (x - 9.) * s,
            y0: rh - (y + h as f32 + 4.) * s,
            x1: (x + w as f32 + 9.) * s,
            y1: rh - (y - 3.) * s,
            argb: 0xaf201e1e,
        },
    );
    push_quad(
        &mut v,
        Quad {
            x0: (x - 9.) * s,
            y0: rh - (y + h as f32 + 4.) * s,
            x1: (x - 7.) * s,
            y1: rh - (y - 3.) * s,
            argb: 0xffed191a,
        },
    );
    draw_tris(renderer, &v);
    let text: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    text(font, 0, renderer, x as i32, y as i32, cs.as_ptr());
}

//! Small list under the minimap shared by the CLASS and TEAMS modes: a dark backing, a title line and rows with a
//! colour swatch, a left text and a right-aligned text (the player's row is drawn with the green font).
//!
//! Same layout rules as the SECTORS standings: the engine draws text from the bottom of the glyph cell upwards, so
//! every row is placed from the real glyph height (`text_extent`), and the list starts `LIST_GAP` under the bottom
//! edge of the minimap (the origin the engine passes to `Minimap::DrawMap`).

use super::sectors::{
    app_font, draw_tris, minimap_bottom, push_quad, text_extent, Quad, APP_FONT_GREEN, APP_FONT_WHITE, LIST_GAP, LIST_TOP,
};
use super::*;

pub(crate) struct ListRow {
    /// ARGB colour of the swatch in front of the row (0 = no swatch).
    pub(crate) swatch: u32,
    pub(crate) left: String,
    pub(crate) right: String,
    /// The player's own row: drawn with the green font.
    pub(crate) me: bool,
}

pub(crate) unsafe fn draw_list(renderer: usize, title: &str, rows: &[ListRow]) {
    if renderer < 0x10000 || rows.is_empty() {
        return;
    }
    let Some(app) = safe_read_u32(0x004E_827C).map(|v| v as usize) else { return };
    if app < 0x10000 {
        return;
    }
    let white = app_font(app, APP_FONT_WHITE);
    let green = app_font(app, APP_FONT_GREEN);
    if white == 0 || green == 0 {
        return;
    }
    let rw = *((renderer + 0x0C) as *const i32) as f32;
    let rh = *((renderer + 0x10) as *const i32) as f32;
    let s = current_ui_scale();
    let vh = rh / s;
    let vw = rw / s;
    let h_small = {
        let h = text_extent(white, "0").1 as f32;
        if (6.0..=64.0).contains(&h) { h } else { 16.0 }
    };

    let list_x = 12.0f32;
    let pad = 6.0f32;
    let row_h = h_small + 3.0;
    // Width from the real text: swatch + left text + gap + right text of the widest row (and the title), at least 190.
    let sw = (h_small * 0.7).round().max(6.0);
    let mut need_w = text_extent(white, title).0 as f32;
    for row in rows {
        let font = if row.me { green } else { white };
        let lw = text_extent(font, &row.left).0 as f32;
        let rw_txt = if row.right.is_empty() { 0.0 } else { text_extent(font, &row.right).0 as f32 + 14.0 };
        let lead = if row.swatch != 0 { sw + 6.0 } else { 0.0 };
        need_w = need_w.max(lead + lw + rw_txt);
    }
    let list_w = need_w.max(190.0).min(vw * 0.6);
    let list_top = match minimap_bottom() {
        Some(oy) if (oy as f32) > vh * 0.3 && (oy as f32) <= vh => oy as f32 - LIST_GAP,
        _ => vh - LIST_TOP,
    };
    let n_lines = 1 + rows.len();
    let list_bottom = list_top - pad * 2.0 - n_lines as f32 * row_h + 3.0;
    let px = |x: f32| x * s;
    let py = |y: f32| rh - y * s;

    let mut verts: Vec<D3dTlVertex> = Vec::with_capacity(6 + rows.len() * 6);
    push_quad(&mut verts, Quad {
        x0: px(list_x - pad),
        y0: py(list_top),
        x1: px(list_x + list_w + pad),
        y1: py(list_bottom),
        argb: 0xA010_1018,
    });
    let first_y = list_top - pad - h_small - row_h;
    for (j, row) in rows.iter().enumerate() {
        if row.swatch == 0 {
            continue;
        }
        let y = first_y - j as f32 * row_h;
        let y_bot = y + (h_small - sw) * 0.5;
        push_quad(&mut verts, Quad {
            x0: px(list_x),
            y0: py(y_bot + sw),
            x1: px(list_x + sw),
            y1: py(y_bot),
            argb: row.swatch,
        });
    }
    draw_tris(renderer, &verts);

    let draw_txt: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    let text = |font: usize, x: f32, y: f32, msg: &str| {
        if let Ok(c) = CString::new(msg) {
            draw_txt(font, 0, renderer, x.round() as i32, y.round() as i32, c.as_ptr());
        }
    };
    text(white, list_x, list_top - pad - h_small, title);
    for (j, row) in rows.iter().enumerate() {
        let y = first_y - j as f32 * row_h;
        let font = if row.me { green } else { white };
        let tx = if row.swatch != 0 { list_x + sw + 6.0 } else { list_x };
        text(font, tx, y, &row.left);
        if !row.right.is_empty() {
            text(font, list_x + list_w - text_extent(font, &row.right).0 as f32, y, &row.right);
        }
    }
}

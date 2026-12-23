//! Read the collision mesh only. The game retains its own tyre model.
use super::{Face, Track, LIMIT};
use std::{io::Read, path::Path};

fn word(data: &[u8], offset: usize) -> Option<usize> {
    Some(u32::from_le_bytes(data.get(offset..offset + 4)?.try_into().ok()?) as usize)
}

fn parse(name: &str, data: &[u8], grip: [u8; 5]) -> Option<Track> {
    if data.get(..12)? != b"FST_Terrain\0" {
        return None;
    }
    let vertices = word(data, 12)?;
    let count = word(data, 16)?;
    if !(3..=LIMIT).contains(&vertices) || !(1..=LIMIT).contains(&count) {
        return None;
    }
    let offset = 20 + vertices * 12;
    let triangles = data.get(offset..offset + count * 60)?;
    let rows = triangles.chunks_exact(60).map(|row| {
        let mut p = [0.; 9];
        for corner in 0..3 {
            let index = word(row, 4 + corner * 4)?;
            if index >= vertices {
                return None;
            }
            for axis in 0..3 {
                p[corner * 3 + axis] =
                    f32::from_bits(word(data, 20 + 12 * index + 4 * axis)? as u32);
            }
        }
        // Verified against the AI lines and starting grids. Some circuits share
        // one material across the whole driving area, including painted strips.
        let kind = match (name, word(row, 16)?) {
            (_, 14) => 2,
            ("kzs", 39) | ("zwolle", 4 | 39) | ("velodrome", 10) | (_, 3 | 6 | 17) => 0,
            _ => 4,
        };
        Some(Face { p, kind })
    });
    Track::index(rows, grip, false)
}

pub(super) fn load(meta: &Path, grip: [u8; 5]) -> Option<Track> {
    let stem = meta.file_stem()?.to_str()?.to_ascii_lowercase();
    let name = stem.strip_suffix("_meta")?;
    if !matches!(
        name,
        "baanbreker" | "de_sluis" | "evmc" | "kzs" | "mach" | "real80" | "velodrome" | "zwolle"
    ) {
        return None;
    }
    let path = meta.with_file_name(format!("{name}_high.fst"));
    let mut data = Vec::new();
    let track = std::fs::File::open(path)
        .ok()
        .and_then(|f| f.take((20 + LIMIT * 72) as u64).read_to_end(&mut data).ok())
        .and_then(|_| parse(name, &data, grip));
    crate::log_debug(&format!(
        "[StockFX] track={name} faces={} grip={grip:?}",
        track.as_ref().map_or(0, |t| t.faces.len())
    ));
    track
}

#[test]
#[ignore = "requires installed original circuits"]
fn surface_stock_grids() {
    for (name, x, y, z) in [
        ("baanbreker", 9.686, -11.896, 0.),
        ("de_sluis", -2.939, 7.412, 0.),
        ("evmc", 0.781, -13.454, 0.),
        ("kzs", 18.315, 51.416, -1.188),
        ("mach", -8.320, -1.077, 0.123),
        ("real80", -0.104, 1.044, 0.),
        ("velodrome", 8.648, -15.451, 0.477),
        ("zwolle", 41.042, 4.611, 0.),
        ("zwolle", 41.862, 4.604, 0.),
    ] {
        let bytes = std::fs::read(format!("../../Data/Tracks/{name}_high.fst")).unwrap();
        let t = parse(name, &bytes, [100; 5]).unwrap();
        assert_eq!(t.surface(x, y, z), Some(0), "{name}");
        assert!(parse(name, &bytes[..40], [100; 5]).is_none());
        if !matches!(name, "kzs" | "zwolle" | "velodrome") {
            assert!(
                t.faces.iter().filter(|f| f.kind == 2).any(|f| {
                    let center = |i: usize| (f.p[i] + f.p[i + 3] + f.p[i + 6]) / 3.;
                    t.surface(center(0), center(1), center(2)) == Some(2)
                }),
                "{name}"
            );
        }
    }
}

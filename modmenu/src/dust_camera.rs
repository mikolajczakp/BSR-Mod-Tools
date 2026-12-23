use super::*;
type Matrix = [f32; 16];
#[derive(Default)]
struct Camera {
    view: Option<Matrix>,
    projection: Option<Matrix>,
    counts: std::collections::HashMap<u64, u32>,
    best: u32,
    scene: Option<(u32, Matrix)>,
}
static CAMERA: Mutex<Option<Camera>> = Mutex::new(None);
pub(crate) fn reset() {
    if let Ok(mut c) = CAMERA.lock() {
        *c = None;
    }
}
impl Camera {
    // The device can retain an unchanged VIEW across multiple HUD passes.
    // Count WORLD repetitions per rendered frame, not for the lifetime of VIEW.
    fn finish_frame(&mut self) -> u32 {
        self.counts.clear();
        std::mem::take(&mut self.best)
    }
    fn update(
        &mut self,
        state: u32,
        m: Matrix,
        now: impl Fn() -> u32,
        read: impl Fn(u32) -> Option<Matrix>,
    ) {
        match state {
            TS_VIEW => {
                self.view = Some(m);
            }
            TS_PROJECTION if is_scene_projection(&m) => self.projection = Some(m),
            TS_WORLD if is_rigid(&m) => {
                let key = key_of(state, &m);
                if self.counts.len() >= 4096 && !self.counts.contains_key(&key) {
                    return;
                }
                let n = self.counts.entry(key).or_default();
                *n = n.saturating_add(1);
                let hits = *n;
                if hits < 2 || hits <= self.best {
                    return;
                }
                // Query once per scene, including devices which set perspective before hook installation.
                if self.best == 0 {
                    if let Some(p) = read(TS_PROJECTION).filter(is_scene_projection) {
                        self.projection = Some(p);
                    }
                    if let Some(v) = read(TS_VIEW) {
                        self.view = Some(v);
                    }
                }
                self.best = hits;
                if let (Some(v), Some(p)) = (self.view, self.projection) {
                    self.scene = Some((now(), mul(&mul(&m, &v), &p)));
                }
            }
            _ => {}
        }
    }
}
pub(super) unsafe fn observe(dev: usize, state: u32, m: Matrix) {
    if let Ok(mut slot) = CAMERA.try_lock() {
        slot.get_or_insert_with(Camera::default).update(
            state,
            m,
            || GetTickCount(),
            |kind| {
                let vt = safe_read_u32(dev)? as usize;
                if vt < 0x10000 {
                    return None;
                }
                let ptr = safe_read_u32(vt + 0x30)? as usize;
                if ptr < 0x10000 {
                    return None;
                }
                let get: unsafe extern "system" fn(usize, u32, *mut f32) -> i32 =
                    std::mem::transmute(ptr);
                let mut out = [0.; 16];
                (get(dev, kind, out.as_mut_ptr()) >= 0 && out.iter().all(|x| x.is_finite()))
                    .then_some(out)
            },
        );
    }
}
pub(crate) fn finish_frame(now: u32) -> (Result<Matrix, &'static str>, u32) {
    let Ok(mut slot) = CAMERA.try_lock() else {
        return (Err("busy"), 0);
    };
    let Some(c) = slot.as_mut() else {
        return (Err("no-transforms"), 0);
    };
    let hits = c.finish_frame();
    (matrix(c, now), hits)
}
fn matrix(c: &Camera, now: u32) -> Result<Matrix, &'static str> {
    if is_active() || crate::mirror::is_active() {
        return Err("alternate-camera");
    }
    if let Some((tick, m)) = c.scene {
        if now.wrapping_sub(tick) < 150 {
            return Ok(m);
        }
        return Err("stale");
    }
    if c.view.is_none() {
        return Err("no-view");
    }
    if c.projection.is_none() {
        return Err("no-projection");
    }
    Err("no-world")
}
#[test]
fn surface_camera_survives_view_boundary_and_hud() {
    let mut c = Camera::default();
    let mut id = [0.; 16];
    for i in [0, 5, 10, 15] {
        id[i] = 1.;
    }
    let mut p = id;
    p[11] = 1.;
    p[15] = 0.;
    let mut send = |s, m| c.update(s, m, || 42, |_| None);
    send(TS_PROJECTION, p);
    send(TS_VIEW, id);
    for i in 1..220 {
        let mut w = id;
        w[12] = i as f32;
        send(TS_WORLD, w);
    }
    for _ in 0..5 {
        send(TS_WORLD, id);
    }
    send(TS_PROJECTION, id);
    send(TS_VIEW, id);
    assert_eq!(c.scene, Some((42, p)));
    assert_eq!(c.finish_frame(), 5);
    // Coasting with a fixed VIEW and a moving WORLD must update even if
    // the scenery is submitted fewer times than on the previous frame.
    for frame in 1..=60 {
        let mut world = id;
        world[12] = frame as f32 * 0.1;
        let tick = 42 + 16 * frame;
        for _ in 0..2 {
            c.update(TS_WORLD, world, || tick, |_| None);
        }
        assert_eq!(c.finish_frame(), 2);
        assert_eq!(c.scene, Some((tick, mul(&world, &p))));
    }
}

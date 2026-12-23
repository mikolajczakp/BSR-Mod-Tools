//! Surface label and short-lived world-space puffs for World V2.
use super::{
    sectors::{app_font, draw_tris, push_quad, text_extent, Quad, APP_FONT_WHITE},
    surface::Sample,
    *,
};
use std::sync::atomic::AtomicBool;
#[path = "opponent_fx.rs"]
pub(crate) mod opponents;
#[path = "puddles.rs"]
pub(crate) mod puddles;
#[path = "snowfall.rs"]
mod snowfall;

pub static HUD: AtomicI32 = AtomicI32::new(1);
pub static DUST: AtomicBool = AtomicBool::new(true);
static TRAIL: Mutex<Trail> = Mutex::new(Trail {
    last: None,
    puffs: Vec::new(),
    report: None,
    intensity: 100,
    weather: Weather::Dry,
});

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Weather {
    Dry,
    Spring,
    Autumn,
    Wet,
    Snow,
}
#[derive(Clone, Copy, Debug, PartialEq)]
enum Fx {
    Sand,
    WetSand,
    WetGravel,
    Earth,
    Gravel,
    Grass,
    GrassSpring,
    GrassAutumn,
    Mud,
    Spray,
    Powder,
}
impl Weather {
    pub fn parse(mode: &str) -> Self {
        match mode {
            "wet" => Self::Wet,
            "snow" | "winter" => Self::Snow,
            "spring" => Self::Spring,
            "autumn" => Self::Autumn,
            _ => Self::Dry,
        }
    }
    fn grass_fx(self) -> Fx {
        match self {
            Self::Spring => Fx::GrassSpring,
            Self::Autumn => Fx::GrassAutumn,
            _ => Fx::Grass,
        }
    }
    fn effect(self, s: Sample) -> Option<Fx> {
        use Fx::*;
        match (self, s.kind?, s.dust) {
            (_, 4, 3) => None, // non-grass paint or water
            (Self::Snow, 0..=3, _) | (Self::Snow, 4, 0..=2) => Some(Powder),
            (Self::Wet, 0, _) => Some(Spray),
            (Self::Wet, 1, _) => Some(WetGravel),
            (Self::Wet, 3, _) | (Self::Wet, 4, 1) => Some(WetSand),
            (Self::Wet, 2, _) | (Self::Wet, 4, 0 | 2) => Some(Mud),
            (Self::Dry | Self::Spring | Self::Autumn, 2, _)
            | (Self::Dry | Self::Spring | Self::Autumn, 4, 0) => Some(self.grass_fx()),
            (Self::Dry | Self::Spring | Self::Autumn, _, 1) => Some(Sand),
            (Self::Dry | Self::Spring | Self::Autumn, _, 2) => Some(Earth),
            (Self::Dry | Self::Spring | Self::Autumn, _, 3) => Some(Gravel),
            _ => None,
        }
    }
}
impl Fx {
    fn life(self) -> u32 {
        match self {
            Self::Grass | Self::GrassSpring | Self::GrassAutumn => 380,
            Self::Mud => 520,
            Self::Spray => 540,
            Self::WetSand => 640,
            Self::WetGravel => 720,
            Self::Powder => 900,
            _ => 1100,
        }
    }
}

struct Puff {
    pos: [f32; 3],
    born: u32,
    side: f32,
    dir: [f32; 2],
    fx: Fx,
    strength: f32,
    puddle: f32,
}

fn puddle_at(x: f32, y: f32) -> f32 {
    const CELL: f32 = 8.0;
    let cx = (x / CELL).floor() as i32;
    let cy = (y / CELL).floor() as i32;
    let mut h = (cx as u32)
        .wrapping_mul(0x9E37_79B1)
        ^ (cy as u32).wrapping_mul(0x85EB_CA6B);
    h ^= h >> 15;
    h = h.wrapping_mul(0x27D4_EB2D);
    h ^= h >> 13;
    if (h & 0xFF) >= 175 {
        return 0.;
    }
    let ox = ((h >> 8) & 0xFF) as f32 / 255. * 0.32 + 0.34;
    let oy = ((h >> 16) & 0xFF) as f32 / 255. * 0.32 + 0.34;
    let radius = 1.8 + ((h >> 24) & 0xFF) as f32 / 255. * 0.88;
    let dx = x - (cx as f32 + ox) * CELL;
    let dy = y - (cy as f32 + oy) * CELL;
    let (sn,cs)=(h as u8 as f32 * 0.37).sin_cos();
    let u=dx*cs+dy*sn;
    let v=dy*cs-dx*sn;
    let dist = u.hypot(1.48*v + 0.16*(u*3.1).sin())
        + 0.11*(x*4.3+y*2.7).sin()+0.07*(y*7.2-x).cos();
    if dist >= radius {
        return 0.;
    }
    let t = ((1. - dist / radius)*2.1).clamp(0.,1.);
    t * t * (3. - 2. * t)
}
struct Trail {
    last: Option<Sample>,
    puffs: Vec<Puff>,
    report: Option<u32>,
    intensity: u32,
    weather: Weather,
}

pub fn reset(intensity: u32, weather: Weather) {
    freecam::dust_camera::reset();
    if let Ok(mut t) = TRAIL.lock() {
        t.puffs.clear();
        t.last = None;
        t.report = None;
        t.intensity = intensity;
        t.weather = weather;
    }
}

impl Trail {
    fn step(&mut self, s: Sample) {
        self.puffs
            .retain(|p| s.tick.wrapping_sub(p.born) < p.fx.life());
        let Some(old) = self.last else {
            self.last = Some(s);
            return;
        };
        let dt = s.tick.wrapping_sub(old.tick);
        if dt < 38 {
            return;
        }
        self.last = Some(s);
        let dx = s.pos[0] - old.pos[0];
        let dy = s.pos[1] - old.pos[1];
        let d = dx.hypot(dy);
        let speed = 1000. * d / dt as f32;
        if dt > 170 || speed > 45. || (s.pos[2] - old.pos[2]).abs() > 0.6 {
            self.puffs.clear();
            return;
        }
        let Some(fx) = self.weather.effect(s) else {
            return;
        };
        if self.intensity == 0 || speed < 0.55 || self.puffs.len() >= 60 {
            return;
        }
        let (u, v) = (dx / d, dy / d);
        for side in [-1., 1.] {
            let r = side * 0.16;
            let pos = [
                s.pos[0] - u * 0.33 - r * v,
                s.pos[1] - v * 0.33 + r * u,
                s.pos[2] + 0.035,
            ];
            let native = puddles::native_spray();
            let wet_snow = self.weather==Weather::Snow && surface::wet_track() && puddles::native_lab();
            let water = if (self.weather == Weather::Wet || wet_snow) && matches!(s.kind,Some(0..=3)) {
                puddle_at(pos[0],pos[1])
            } else {0.};
            // Let the game's indexed spray own the wet core, per wheel.
            let blend = if native && (wet_snow || matches!(fx,Fx::WetSand|Fx::WetGravel)) {
                1. - (2. * water).min(1.)
            } else {1.};
            let blend = if wet_snow {
                blend * match s.kind {
                    Some(0) => 0.52,
                    Some(1 | 3) => 0.82,
                    _ => 1.,
                }
            } else { blend };
            let puddle = if native {0.} else {water};
            self.puffs.push(Puff {
                pos,
                born: s.tick,
                side,
                dir: [u, v],
                fx,
                strength: ((speed - 0.55) / 6.55).clamp(0., 1.).sqrt() * blend,
                puddle,
            });
        }
    }
}

fn project(m: &[f32; 16], p: [f32; 3], width: f32, height: f32) -> Option<[f32; 4]> {
    let col = |j: usize| p[0] * m[j] + p[1] * m[4 + j] + p[2] * m[8 + j] + m[12 + j];
    let w = col(3);
    if !w.is_finite() || w < 0.25 {
        return None;
    }
    let (x, y, z) = (col(0) / w, col(1) / w, col(2) / w);
    if !(x.abs() < 1. && y.abs() < 1. && (0.0..=1.).contains(&z)) {
        return None;
    }
    Some([(1. + x) * width * 0.5, (1. - y) * height * 0.5, z, 1. / w])
}

fn clouds(t: &Trail, now: u32, m: &[f32; 16], w: f32, h: f32) -> Vec<D3dTlVertex> {
    let mut verts = Vec::with_capacity(t.puffs.len() * 30);
    render_trail(t, now, m, w, h, 1, &mut verts);
    verts
}
fn render_trail(
    t: &Trail,
    now: u32,
    m: &[f32; 16],
    w: f32,
    h: f32,
    stride: usize,
    verts: &mut Vec<D3dTlVertex>,
) {
    render_particles(t,now,m,w,h,stride,verts,puddles::native_lab());
}

// Low, feathered wake. Project the rearward motion into the current camera
// so the plume follows the tyre in side views as well as chase views.
fn powder_wake(p: &Puff, age: f32, jitter: f32, intensity: u32, m: &[f32;16],
               w: f32, h: f32, lens: f32, verts: &mut Vec<D3dTlVertex>) {
    let alpha = (118. * p.strength * intensity as f32 * 0.01
        * (1. - age).powi(2) * (0.85 + 0.25 * jitter)).min(172.) as u32;
    if alpha < 2 { return; }
    let offset = p.side * age * (0.12 + 0.24 * jitter);
    let point = |back: f32| [
        p.pos[0] - back * p.dir[0] - offset * p.dir[1],
        p.pos[1] - back * p.dir[1] + offset * p.dir[0],
        p.pos[2] + age * (0.10 + 0.12 * jitter),
    ];
    let back = 0.085 + age * (0.22 + 0.16 * jitter);
    let Some([x,y,z,rhw]) = project(m,point(back),w,h) else { return };
    let unit = lens * rhw;
    let width = ((0.052 + age * (0.30 + 0.08 * jitter)) * unit).min(h * 0.095);
    if width < 0.6 { return; }
    let (dx,dy) = project(m,point(back+0.24),w,h)
        .map_or((0.,width), |q| (q[0]-x,q[1]-y));
    let len = dx.hypot(dy);
    let (u,v) = if len > 0.1 { (dx/len,dy/len) } else { (0.,1.) };
    let reach = (len * (1. + age) + width).min(h * 0.18);
    let vertex = |along: f32, across: f32, a: u32| D3dTlVertex {
        x: x + along * reach * u - across * width * v,
        y: y + along * reach * v + across * width * u,
        z, rhw, color: (a<<24) | 0xDCEAF3,
    };
    // Narrow leading edge, broad tail, transparent perimeter.
    let rim = [(-0.56,0.),(-0.32,-0.65),(0.14,-1.),(0.82,-0.84),
               (1.28,0.),(0.74,0.96),(0.1,1.),(-0.34,0.58)];
    for (i,&(s,t)) in rim.iter().enumerate() {
        let (a,b) = rim[(i+1)%rim.len()];
        verts.extend([vertex(0.,0.,alpha),vertex(s,t,0),vertex(a,b,0)]);
    }
}

fn render_particles(t:&Trail, now:u32, m:&[f32;16], w:f32,h:f32,stride:usize,
                    verts:&mut Vec<D3dTlVertex>, native_lab:bool) {
    let lens = w * 0.5 * (m[0] * m[0] + m[4] * m[4] + m[8] * m[8]).sqrt();
    let skip = (t.puffs.len() / 2).saturating_sub(1) % stride;
    for p in t.puffs.chunks(2).skip(skip).step_by(stride).flatten() {
        let elapsed = now.wrapping_sub(p.born);
        let age = elapsed as f32 / p.fx.life() as f32;
        if age >= 1. || p.strength <= 0. {
            continue;
        }
        let jitter = ((p.born % 37 + if p.side > 0. { 17 } else { 0 }) % 37) as f32 / 37.;
        use Fx::*;
        if p.fx == Powder {
            powder_wake(p,age,jitter,t.intensity,m,w,h,lens,verts);
            continue;
        }
        let soft_grit = native_lab && matches!(p.fx, WetSand | WetGravel);
        let is_grass = matches!(p.fx, Grass | GrassSpring | GrassAutumn);
        let chips = is_grass;
        let base_pieces = match p.fx {
            _ if soft_grit => 1,
            Grass | GrassSpring | GrassAutumn | Mud => 4,
            WetGravel => 3,
            Spray => 1,
            Gravel | WetSand => 2,
            _ => 0,
        };
        let pieces = base_pieces + (8. * p.puddle).round() as i32;
        for i in 0..pieces {
            let is_splash = i >= base_pieces;
            let seed = (jitter + 0.38197 * i as f32).fract();
            let sec = elapsed as f32 * 0.001;
            let vz = if is_splash {
                0.95 + 0.95 * seed
            } else if p.fx == Spray {
                0.45 + 0.55 * seed
            } else {
                1.05 + 0.8 * seed
            };
            let dz = sec * (vz - 4.905 * sec);
            if dz < 0. {
                continue;
            }
            let lateral = if is_splash {
                p.side * sec * (0.65 + 1.55 * seed) * (0.7 + 0.82 * p.puddle)
            } else {
                p.side * sec * (0.2 + seed)
            };
            let dist = sec * (0.45 + 0.7 * (1. - seed));
            let pos = [
                p.pos[0] - dist * p.dir[0] - lateral * p.dir[1],
                p.pos[1] - dist * p.dir[1] + lateral * p.dir[0],
                p.pos[2] + dz,
            ];
            let Some([x, y, z, rhw]) = project(m, pos, w, h) else {
                continue;
            };
            let size = ((0.006 + seed * 0.009) * lens * rhw).clamp(0.7, h * 0.018);
            let soft_drop =
                soft_grit || is_splash || p.fx == Spray || (p.fx == WetGravel && seed >= 0.5);
            let rgb = if is_splash {
                if p.fx == WetGravel {
                    0xCFE0EC
                } else {
                    0xE6F6FF
                }
            } else {
                match p.fx {
                    Grass => {
                        if seed < 0.5 {
                            0x779538
                        } else {
                            0xACC85B
                        }
                    }
                    GrassSpring => {
                        if seed < 0.5 {
                            0x88B844
                        } else {
                            0xC2E26E
                        }
                    }
                    GrassAutumn => {
                        if seed < 0.5 {
                            0xB87A28
                        } else {
                            0xD9A441
                        }
                    }
                    Mud => 0x673C21,
                    WetGravel => {
                        if seed < 0.5 {
                            0x4A3B2E
                        } else {
                            0xC8D8E4
                        }
                    }
                    WetSand => 0x8F7349,
                    Gravel => 0x76604D,
                    _ => 0xE0F4FF,
                }
            };
            let base_alpha = if soft_grit && !is_splash {
                78.
            } else if soft_drop {
                if is_splash { 98. } else { 56. }
            } else {
                235.
            };
            let alpha = (base_alpha * p.strength * t.intensity as f32 * 0.01 * (1. - age))
                .min(255.) as u32;
            if alpha == 0 {
                continue;
            }
            if soft_drop {
                let (rx,ry) = ((size*0.29).max(0.55).min(h*0.0028),(size*0.82).max(0.8).min(h*0.006));
                let (sn, cs) = (p.side * (0.35 + 0.25 * seed)).sin_cos();
                let ring = |k: u32| {
                    let a = std::f32::consts::TAU * k as f32 / 6.;
                    let (ea, eb) = (rx * a.cos(), ry * a.sin());
                    D3dTlVertex {
                        x: x + ea * cs - eb * sn,
                        y: y + ea * sn + eb * cs,
                        z,
                        rhw,
                        color: rgb,
                    }
                };
                for k in 0..6 {
                    verts.extend([
                        D3dTlVertex {
                            x,
                            y,
                            z,
                            rhw,
                            color: rgb | (alpha << 24),
                        },
                        ring(k),
                        ring(k + 1),
                    ]);
                }
            } else {
                let (sn, cs) = (seed * 6.28 + sec * 12. * p.side).sin_cos();
                let vertex = |a: f32, b: f32| D3dTlVertex {
                    x: x + size * (a * cs - b * sn),
                    y: y + size * (a * sn + b * cs),
                    z,
                    rhw,
                    color: rgb | (alpha << 24),
                };
                verts.extend([
                    vertex(-0.55, -0.6),
                    vertex(0.55, -0.4),
                    vertex(0., if is_grass { 2.1 } else { 0.95 }),
                ]);
            }
        }
        if chips {
            continue;
        }
        let spread = p.side * age * (0.08 + 0.18 * jitter + 0.24 * p.puddle);
        let center = [
            p.pos[0] - spread * p.dir[1],
            p.pos[1] + spread * p.dir[0],
            p.pos[2] + age * (if p.fx==Spray {0.08+0.12*jitter} else {0.17+0.23*jitter} + 0.23 * p.puddle),
        ];
        let Some([x, y, z, rhw]) = project(m, center, w, h) else {
            continue;
        };
        let radius_scale = match p.fx {
            _ if soft_grit => 0.46,
            WetGravel => 0.85,
            WetSand => 0.68,
            Mud => 0.58,
            _ => 1.0,
        } * (1.0 + 0.55 * p.puddle);
        let radius =
            ((0.105 + age * (0.45 + 0.10 * jitter)) * radius_scale * lens * rhw).min(h * 0.17);
        if radius < 0.7 {
            continue;
        }
        let (rgb, base_opacity) = match p.fx {
            WetSand if soft_grit => (0xBBAF97, 84.),
            WetGravel if soft_grit => (0xABA9A3, 94.),
            Sand => (0xF5D99A, 224.),
            WetSand => (0xCBB07A, 130.),
            WetGravel => (
                if p.puddle > 0.25 { 0xC7C2B9 } else { 0xB8ADA0 },
                162.,
            ),
            Mud => (0x8A7663, 112.),
            Earth => (0x996043, 218.),
            Spray => (0xB6C2C9, 64.),
            _ => (0xCDBDA7, 128.),
        };
        let opacity = (base_opacity + 115. * p.puddle).min(235.);
        let alpha = (opacity * t.intensity as f32 * 0.01 * p.strength * (1. - age).powf(1.35))
            .min(255.) as u32;
        if alpha == 0 {
            continue;
        }
        let outer = |i: u32| {
            let a = std::f32::consts::TAU * i as f32 / 10.;
            D3dTlVertex {
                x: x + radius * a.cos(),
                y: y + radius * 0.78 * a.sin(),
                z,
                rhw,
                color: rgb,
            }
        };
        for i in 0..10 {
            verts.extend([
                D3dTlVertex {
                    x,
                    y,
                    z,
                    rhw,
                    color: rgb | (alpha << 24),
                },
                outer(i),
                outer(i + 1),
            ]);
        }
    }
}

fn label(s: Option<Sample>) -> (&'static str, u32) {
    let Some(s) = s else {
        return ("GRIP --", 0xAAAAAA);
    };
    match s.kind {
        Some(0) => ("ASFALT", 0x7DD8EB),
        Some(1) => ("SZUTER", 0xE7AC6F),
        Some(2) => ("TRAWA", 0x87D087),
        Some(3) => ("PIASEK", 0xF5D589),
        Some(4) if s.dust == 2 => ("ZIEMIA", 0xC28961),
        Some(4) if s.dust == 1 => ("PIASEK", 0xF5D589),
        Some(4) => ("POBOCZE", 0x94B77E),
        _ => ("GRIP --", 0xAAAAAA),
    }
}

pub unsafe fn draw(renderer: usize) {
    if !surface::enabled() || renderer < 0x10000 {
        return;
    }
    let now = GetTickCount();
    let sample = surface::display(now).filter(|s| now.wrapping_sub(s.tick) < 400);
    let w = *((renderer + 0x0C) as *const i32) as f32;
    let h = *((renderer + 0x10) as *const i32) as f32;
    if w < 100. || h < 100. {
        return;
    }
    let dust = DUST.load(Ordering::Relaxed);
    let snow = surface::snowfall();
    let ghost = crate::records::ghost();
    let frame = (dust || snow > 0 || ghost.is_some()).then(|| freecam::dust_camera::finish_frame(now));
    if let (Some(([x,y,z],[dx,dy])),Some((Ok(m),_)))=(ghost,frame.as_ref()){
        // Translucent practice silhouette, with a shorter roof and a marked nose.
        let mut v=Vec::with_capacity(36);
        let mut quad=|a:f32,b:f32,half:f32,lo:f32,hi:f32,color:u32|{
            let base=v.len();
            for (u,l,hz) in [(a,-half,lo),(a,half,lo),(b,half,hi),(a,-half,lo),(b,half,hi),(b,-half,hi)] {
                let Some([sx,sy,sz,rhw])=project(m,[x+dx*u-dy*l,y+dy*u+dx*l,z+hz],w,h)
                else {v.truncate(base);return;};
                v.push(D3dTlVertex{x:sx,y:sy,z:sz,rhw,color});
            }
        };
        quad(-0.43,0.43,0.19,0.08,0.08,0x6034CCFF);
        quad(-0.43,-0.43,0.19,-0.04,0.08,0x9074EAFF);
        quad(-0.29,-0.16,0.15,0.08,0.19,0x8034CCFF);
        quad(-0.16,0.1,0.15,0.19,0.19,0x90A9F6FF);
        quad(0.1,0.27,0.15,0.19,0.08,0x8034CCFF);
        quad(0.43,0.43,0.19,0.08,-0.04,0x90FFFFFF);
        if !v.is_empty(){let _=sectors::draw_layer(renderer,&v,true);}
    }
    if snow > 0 {
        if let (Some((Ok(matrix), _)), Some(s)) = (frame.as_ref(), sample) {
            snowfall::draw(renderer, snow, s.pos, now, matrix, w, h);
        }
    }
    if let Some((cam, hits)) = frame.filter(|_| dust) {
        if let Ok(matrix) = cam.as_ref() {
            puddles::draw(renderer, matrix, w, h, sample);
        }
        if let Some(s) = sample.filter(|s| !s.solo) {
            opponents::draw(renderer, now, cam.ok(), w, h, s.tick);
        }
        if let (Some(s), Ok(mut trail)) = (sample, TRAIL.try_lock()) {
            trail.step(s);
            let count = trail.puffs.len();
            let effect = trail.weather.effect(s);
            if count > 0 || effect.is_some() {
                let verts = cam
                    .map(|m| clouds(&trail, now, &m, w, h))
                    .unwrap_or_default();
                let report = trail.report.map_or(true, |t| now.wrapping_sub(t) >= 1500);
                if report {
                    trail.report = Some(now);
                }
                drop(trail);
                let hr = sectors::draw_layer(renderer, &verts, true);
                if report {
                    let car = cam.ok().and_then(|m| project(&m, s.pos, w, h));
                    let peak = verts.iter().map(|v| v.color >> 24).max().unwrap_or(0);
                    log_debug(&format!("[Dust5Q] kind={} dust={} effect={effect:?} puffs={count} camera={} hits={hits} car={car:?} triangles={} peak={peak} hr={hr:?}",s.kind.unwrap_or(5),s.dust,cam.err().unwrap_or("ok"),verts.len()/3));
                }
            }
        }
    }
    if !surface::grip_enabled() || HUD.load(Ordering::Relaxed)==0 {
        return;
    }
    let Some(app) = safe_read_u32(0x004E_827C).map(|p| p as usize) else {
        return;
    };
    if app < 0x10000 {
        return;
    }
    let font = app_font(app, APP_FONT_WHITE);
    if font == 0 {
        return;
    }
    let (name, rgb) = label(sample);
    let value = sample.filter(|s| s.kind.is_some());
    let msg = if let Some(s) = value {
        format!("{name}  {}", s.pct)
    } else {
        name.to_string()
    };
    let (tw, th) = text_extent(font, &msg);
    let scale = current_ui_scale();
    let bottom = 124.;
    let high = (th as f32).clamp(12., 26.);
    let right = 24. + tw as f32;
    let mut verts = Vec::new();
    let mut rect = |x: f32, y: f32, width: f32, height: f32, argb: u32| {
        push_quad(
            &mut verts,
            Quad {
                x0: x * scale,
                x1: (x + width) * scale,
                y0: h - (bottom + y + height) * scale,
                y1: h - (bottom + y) * scale,
                argb,
            },
        );
    };
    rect(12., 0., right + 19., high + 12., 0xC0111B24);
    rect(12., 0., 3., high + 12., 0xFF000000 | rgb);
    if let Some(s) = value {
        rect(
            15.,
            0.,
            (right + 16.) * s.pct as f32 / 125.,
            2.,
            0xFF000000 | rgb,
        );
        // The game's bitmap font has no reliable percent glyph.
        let y = high * 0.5;
        rect(right + 2., y + 9., 3., 3., 0xFFFFFFFF);
        rect(right + 11., y, 3., 3., 0xFFFFFFFF);
        for i in 0..11 {
            rect(right + 2. + i as f32, y + i as f32, 2., 2., 0xFFFFFFFF);
        }
    }
    draw_tris(renderer, &verts);
    let draw_txt: FontDrawTextFn = std::mem::transmute(VA_FONT_DRAW_TEXT);
    if let Ok(cs) = CString::new(msg) {
        draw_txt(font, 0, renderer, 22, (bottom + 6.) as i32, cs.as_ptr());
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn trail_motion() {
        let mut trail = Trail {
            last: None,
            puffs: Vec::new(),
            report: None,
            intensity: 100,
            weather: Weather::Dry,
        };
        let mut s = Sample {
            tick: 100,
            pos: [0., 0., 0.],
            pct: 72,
            kind: Some(3),
            dust: 1,
            solo: true,
        };
        trail.step(s);
        s.tick += 50;
        trail.step(s);
        assert!(trail.puffs.is_empty());
        s.tick += 50;
        s.pos[0] += 0.4;
        trail.step(s);
        assert_eq!(trail.puffs.len(), 2);
        assert!(trail.puffs[0].pos[0] < s.pos[0]);
        s.kind = Some(4);
        s.dust = 0;
        s.tick += 50;
        s.pos[0] += 0.05;
        trail.step(s);
        assert_eq!(trail.puffs.len(), 4);
        assert_eq!(trail.puffs[2].fx, Fx::Grass);
        assert!(trail.puffs[2].strength > 0.);
        s.dust = 3;
        assert_eq!(Weather::Dry.effect(s), None);
        s.tick += 700;
        s.dust = 0;
        trail.step(s);
        assert!(trail.puffs.is_empty());
    }

    #[test]
    fn powder_is_a_single_fading_wake() {
        let p = Puff { pos:[0.,0.,0.4], born:0, side:1.,dir:[1.,0.],
                       fx:Fx::Powder, strength:1.,puddle:0. };
        let mut m = [0.;16];
        for i in [0,5,10,15] { m[i]=1.; }
        let draw = |age| {
            let mut v=vec![];
            powder_wake(&p,age,0.5,100,&m,800.,600.,400.,&mut v);
            v
        };
        let v = draw(0.);
        assert_eq!(v.len(),24);
        assert!(v.chunks_exact(3).all(|t| t[1].color>>24==0 && t[2].color>>24==0));
        assert!(v[0].color>>24 < 135 && draw(0.5)[0].color < v[0].color);
        assert!(draw(1.).is_empty());
    }

    #[test]
    fn surface_effects() {
        use Fx::*;
        use Weather::*;
        let mut m = [0.; 16];
        for i in [0, 5, 10, 15] {
            m[i] = 1.;
        }
        for (weather, kind, dust, fx) in [
            (Dry, 3, 1, Sand),
            (Dry, 4, 2, Earth),
            (Dry, 1, 3, Gravel),
            (Dry, 2, 0, Grass),
            (Spring, 2, 0, GrassSpring),
            (Autumn, 4, 0, GrassAutumn),
            (Wet, 0, 0, Spray),
            (Wet, 1, 3, WetGravel),
            (Wet, 2, 0, Mud),
            (Wet, 3, 0, WetSand),
            (Wet, 4, 1, WetSand),
            (Wet, 4, 0, Mud),
            (Wet, 4, 2, Mud),
            (Snow, 2, 0, Powder),
            (Snow, 4, 0, Powder),
            (Snow, 0, 0, Powder),
        ] {
            let mut t = Trail {
                last: None,
                puffs: vec![],
                report: None,
                intensity: 100,
                weather,
            };
            let mut s = Sample {
                tick: 100,
                pos: [0., 0., 0.1],
                pct: 100,
                kind: Some(kind),
                dust,
                solo: true,
            };
            t.step(s);
            s.tick += 50;
            s.pos[0] += 0.4;
            t.step(s);
            assert_eq!(t.puffs[0].fx, fx);
            assert!(!clouds(&t, 250, &m, 800., 600.).is_empty());
            assert!(clouds(&t, 150 + fx.life(), &m, 800., 600.).is_empty());
            if fx == Sand {
                assert!(!clouds(&t, 850, &m, 800., 600.).is_empty());
            }
            t.intensity = 0;
            assert!(clouds(&t, 250, &m, 800., 600.).is_empty());
            s.kind = Some(0);
            s.dust = 0;
            assert_eq!(Dry.effect(s), None);
            s.kind = None;
            assert_eq!(weather.effect(s), None);
        }
    }

    #[test]
    fn projection() {
        let mut m = [0.; 16];
        for i in [0, 5, 10, 15] {
            m[i] = 1.;
        }
        assert_eq!(
            project(&m, [0., 0., 0.5], 800., 600.),
            Some([400., 300., 0.5, 1.])
        );
        assert!(project(&m, [0., 0., -1.], 800., 600.).is_none());
        assert!(project(&m, [2., 0., 0.], 800., 600.).is_none());
    }

    #[test]
    fn surface_puddles_and_soft_spray() {
        let mut dry_hits = 0usize;
        let mut wet_hits = 0usize;
        for ix in -10..10 {
            for iy in -10..10 {
                let v = puddle_at(ix as f32 * 3.1, iy as f32 * 3.1);
                assert!((0.0..=1.0).contains(&v));
                if v == 0. {
                    dry_hits += 1;
                } else if v > 0.35 {
                    wet_hits += 1;
                }
            }
        }
        assert!(dry_hits > wet_hits && wet_hits > 0);
        let mut m = [0.; 16];
        for i in [0, 5, 10, 15] {
            m[i] = 1.;
        }
        let make = |puddle: f32| Trail {
            last: None,
            puffs: vec![Puff {
                pos: [0., 0., 0.1],
                born: 100,
                side: 1.,
                dir: [1., 0.],
                fx: Fx::Spray,
                strength: 1.,
                puddle,
            }],
            report: None,
            intensity: 100,
            weather: Weather::Wet,
        };
        let dry_v = clouds(&make(0.), 200, &m, 800., 600.);
        let wet_v = clouds(&make(0.9), 200, &m, 800., 600.);
        assert!(wet_v.len() > dry_v.len());
        assert!(dry_v.iter().any(|v| (v.color >> 24) == 0));
        for fx in [Fx::WetSand,Fx::WetGravel] {
            let mut trail=make(0.);
            trail.puffs[0].fx=fx;
            let mut v=vec![];
            render_particles(&trail,200,&m,800.,600.,1,&mut v,true);
            assert!(!v.is_empty());
            let peak = if fx == Fx::WetSand {84} else {94};
            assert!(v.iter().all(|p|p.color>>24<=peak));
            let mut fresh=vec![];
            render_particles(&trail,100,&m,800.,600.,1,&mut fresh,true);
            assert_eq!(fresh.iter().map(|p|p.color>>24).max(),Some(peak));
            assert!(fresh.iter().any(|p|p.color>>24==78));
            assert!(v.chunks_exact(3).all(|tri|tri[1].color>>24==0 && tri[2].color>>24==0));
            trail.puffs[0].strength=0.;
            v.clear();
            render_particles(&trail,200,&m,800.,600.,1,&mut v,true);
            assert!(v.is_empty());
        }
    }
}

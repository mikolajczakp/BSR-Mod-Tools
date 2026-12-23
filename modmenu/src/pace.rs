//! Local Quick Race controls. Restore the game's inputs after each solver call.
use super::*;
#[path="pilot.rs"]
mod pilot;
#[path="corner6f.rs"]
mod corner;
#[path="bridge6f.rs"]
mod bridge;
#[path="queue6f.rs"]
mod queue;
#[path="group6f.rs"]
pub(crate) mod group;
pub(crate) use group::{group_flags,group_hud};
pub(crate) use pilot::{arm,grid};
type Pos = [f32; 3];
#[derive(Default)]
struct Pace {
    queue: queue::Traffic,
    oem:Option<u32>,
    bridge:bridge::Bridge,
    group:group::Group,
    trial:Option<pilot::Trial>,
    traffic: traffic::Traffic,
    steering: std::collections::HashMap<usize, f32>,
    interventions: u32,
    path: Vec<[f32; 4]>,
    cars: [Motion; 32],
    origin: Option<Pos>,
    drift: f32,
    steps: u32,
    released: bool,
    last_frame: Option<std::time::Instant>,
}
#[derive(Default, Copy, Clone)]
struct Motion {
    guard:bridge::Guard,
    exit:bridge::Handoff,
    corner: corner::Assist,
    time: f32,
    pos: Pos,
    demand: f64,
    report: f32,
    push_log: f32,
}
static STATE: Mutex<Option<Pace>> = Mutex::new(None);
pub fn load(meta: Option<&str>) {
    trace6f::close();
    recovery::load(&[]);
    let Ok(mut lock) = STATE.lock() else { return };
    *lock = None;
    let Some(key) = meta.and_then(|m| std::path::Path::new(m).parent()?.file_name()?.to_str())
    else {
        return;
    };
    if key.len() != 6 || !key.starts_with("zz") || !key[2..].bytes().all(|v| v.is_ascii_hexdigit())
    {
        return;
    }
    let Ok(tag) = std::fs::read_to_string(format!("Jobs/{key}.ready")) else {
        return;
    };
    if tag.len() != 3 || !tag.bytes().all(|v| v.is_ascii_digit()) {
        return;
    }
    let rev = direction_value() & 1;
    let path = std::fs::read(format!("Jobs/{key}-{tag}-{rev}.brake"))
        .ok()
        .and_then(|b| parse(&b))
        .unwrap_or_default();
    recovery::load(&path);
    log_debug(&format!(
        "[5X2] {key} {tag} rev={rev} traffic={} mode={} brake_points={}",
        traffic::enabled(),
        traffic::mode(),
        path.len()
    ));
    let mut p = Pace { path, ..Default::default() };
    if traffic::mode() == 5 && matches!(std::fs::read("Jobs/6f.mode").as_deref(), Ok(b"all"|b"oem"|b"queue"))
        && matches!(std::fs::read("e4.lab").as_deref(), Ok(b"5S4E4"))
    {
        prepare_library(&mut p, &tag);
        log_debug(&format!("[6F8] {key} {tag} rev={rev} points={} spans={} armed={}",
                           p.path.len(), p.bridge.count(), p.group.armed));
    }
    *lock = Some(p);
}

// Only the Quick Race grid binds drivers. Never depend on recording a telemetry file.
fn prepare_library(p: &mut Pace, tag: &str) {
    if !matches!(tag.as_bytes(), [b'0'..=b'2',b'0'..=b'1',b'0'..=b'6'] |
                                 [b'3',b'0'..=b'1',b'0'..=b'7']) || p.path.len()<8 {
        return;
    }
    arm_group(p);
}

fn oem_route(key:&str, meta:&str, dir:i32)->Option<String> {
    let path=std::path::Path::new(meta);
    if !track_type::climate::oem::KEYS.contains(&key) || !(0..4).contains(&dir)
        || !path.parent()?.file_name()?.to_str()?.eq_ignore_ascii_case("tracks")
        || !path.file_name()?.to_str()?.eq_ignore_ascii_case(&format!("{key}_meta.fso")) {
        return None;
    }
    Some(format!("Jobs/oem-{key}-{}.brake",dir&1))
}

pub(crate) fn load_oem(key:&str, meta:&str, dir:i32, tag:u32) {
    let Some(file)=oem_route(key,meta,dir) else {return};
    if traffic::mode()!=5 || !matches!(std::fs::read("Jobs/6f.mode").as_deref(),Ok(b"oem"|b"queue"))
        || !matches!(std::fs::read("e4.lab").as_deref(),Ok(b"5S4E4")) {return;}
    let Some(path)=std::fs::read(file).ok().and_then(|b| parse(&b)) else {
        log_debug(&format!("[6F9] {key} missing route, native fallback"));
        return;
    };
    let mut p=Pace{path,oem:Some(tag),..Default::default()};
    arm_group(&mut p);
    log_debug(&format!("[6F9] {key} dir={dir} tag={tag} points={} spans={}",p.path.len(),p.bridge.count()));
    recovery::load(&p.path);
    if let Ok(mut g)=STATE.lock(){*g=Some(p);}
}

#[test]
fn oem_keys_and_directions(){
    for key in track_type::climate::oem::KEYS {
        for dir in 0..4 {
            let path=format!("Data/Tracks/{key}_meta.fso").to_uppercase();
            assert_eq!(oem_route(key,&path,dir).unwrap(),format!("Jobs/oem-{key}-{}.brake",dir&1));
        }
    }
    assert!(oem_route("kzs","Data/Tracks/real80_meta.fso",0).is_none());
    assert!(oem_route("real80","Data/Tracks/zz0001/real80_meta.fso",0).is_none());
    assert!(oem_route("zz0001","Data/Tracks/zz0001_meta.fso",0).is_none());
}

#[test]
fn oem_geometry_plans(){
    let Some(root)=std::env::var_os("BSR_OEM_FIXTURE") else {return};
    for key in track_type::climate::oem::KEYS {
        for rev in 0..2 {
            let file=std::path::Path::new(&root).join(format!("oem-{key}-{rev}.brake"));
            let path=parse(&std::fs::read(file).unwrap()).unwrap();
            let mut p=Pace{path,..Default::default()};
            arm_group(&mut p);
            assert!(p.group.bind(70000,80000,&[90000,91000]));
            let mut cuts=[0.;2];
            for (i,a) in p.path.iter().enumerate(){
                let b=p.path[(i+1)%p.path.len()];
                let len=(b[0]-a[0]).hypot(b[1]-a[1]);
                let axis=[(b[0]-a[0])*0.5/len,(b[1]-a[1])*0.5/len];
                for (j,mu) in [1.,0.6].into_iter().enumerate(){
                    let control=corner::plan(&p.path,[a[0],a[1],a[2]],[a[0]+axis[0],a[1]+axis[1],a[2]],0.05,axis,mu,4,Default::default(),true,true);
                    cuts[j]+=control.cut;
                }
            }
            assert!(cuts[1]>=cuts[0] && cuts[1]>0.,"{key} {rev} {cuts:?}");
        }
    }
}

fn arm_group(p:&mut Pace){
    p.queue.enabled=matches!(std::fs::read("Jobs/6f.mode").as_deref(),Ok(b"queue"));
    p.bridge.prepare(&p.path);
    p.bridge.smooth = true;
    p.bridge.skill = true;
    p.group.armed = true;
}

#[test]
fn library_groups() {
    for n in [37, 127, 411] {
        let path:Vec<_>=(0..n).map(|i| {
            let a=std::f32::consts::TAU*i as f32/n as f32;
            [20.*a.cos(),20.*a.sin(),0.,12.]
        }).collect();
        for tag in ["000","116","205","317","307","107","328",""] {
            let mut p=Pace{path:path.clone(),..Default::default()};
            prepare_library(&mut p,tag);
            assert!(!p.group.active());
            let ok=p.group.bind(70000,80000,&[90000,91000]);
            assert_eq!(ok, matches!(tag,"000"|"116"|"205"|"317"|"307"));
            if ok {assert!(p.bridge.skill && p.bridge.smooth && p.group.slot(80000).is_none());}
        }
    }
    let mut empty=Pace::default();
    prepare_library(&mut empty,"100");
    assert!(!empty.group.armed);
}
pub(super) fn parse(b: &[u8]) -> Option<Vec<[f32; 4]>> {
    if !b.starts_with(b"BRK1")
        || !(128..=131072).contains(&(b.len() - 4))
        || (b.len() - 4) % 16 != 0
    {
        return None;
    }
    let v: Vec<[f32; 4]> = b[4..]
        .chunks_exact(16)
        .map(|p| {
            std::array::from_fn(|i| f32::from_le_bytes(p[i * 4..i * 4 + 4].try_into().unwrap()))
        })
        .collect();
    v.iter()
        .all(|p| p.iter().all(|x| x.is_finite()) && (2.5..=20.).contains(&p[3]))
        .then_some(v)
}
pub(super) fn dist(a: Pos, b: Pos) -> f32 {
    (a[0] - b[0]).hypot(a[1] - b[1])
}
fn limit(path: &[[f32; 4]], p: Pos) -> Option<f32> {
    approach(path, p, 0.)
}
fn approach(path: &[[f32; 4]], p: Pos, preview: f32) -> Option<f32> {
    let mut best = 16.;
    let mut cap = None;
    for (i, &[x, y, z, v]) in path.iter().enumerate() {
        let dz = (p[2] - z).abs();
        if dz > 0.65 {
            continue;
        }
        let d = (x - p[0]).powi(2) + (y - p[1]).powi(2) + 16. * dz * dz;
        if d < best {
            best = d;
            // Move braking onset forward by up to one sample, never raise the existing limit.
            let mut target = v;
            if preview > 0. {
                let [a, b, _, next] = path[(i + 1) % path.len()];
                let len = (a - x).hypot(b - y).max(0.01);
                let along = ((p[0] - x) * (a - x) + (p[1] - y) * (b - y)) / len;
                target -= (v - next).max(0.) * ((preview + along) / len).clamp(0., 1.);
                if target < 7. {
                    target *= 0.96;
                }
            }
            cap = Some(target);
        }
    }
    cap.filter(|v| *v < 19.9)
}
pub(crate) fn protect_reverse(stalled:f32, recent:bool)->bool {
    recent && stalled < 10.5
}
fn forward_drive(state:u32,gear:f64,reset:u32)->bool {
    state==0 && gear==1. && reset==0
}
unsafe fn hybrid_brake(p:*mut f64,demand:f64)->Option<Inputs>{
    if demand<=0. || demand<=*p.add(2) {return None;}
    change(p,false,demand)
}
#[test]
fn hybrid_controls(){
    assert!(forward_drive(0,1.,0));
    for (state,gear,reset) in [(1,-1.,0),(0,-1.,0),(1,1.,0),(0,0.,0),(0,1.,1)] {
        assert!(!forward_drive(state,gear,reset));
    }
    assert!(protect_reverse(8.,true));
    assert!(!protect_reverse(10.5,true));
    assert!(!protect_reverse(8.,false));
    let old=[-0.8,0.91,0.,0.3,1.,0.];
    let mut inputs=old;
    unsafe {
        let p=inputs.as_mut_ptr();
        assert!(hybrid_brake(p,0.).is_none());
        let saved=hybrid_brake(p,0.52).unwrap();
        assert_eq!(inputs,[-0.8,0.,0.52,0.3,1.,0.]);
        assert!(hybrid_brake(p,0.4).is_none());
        saved.restore();
        assert_eq!(inputs,old);
    }
}
fn brake(speed: f32, cap: f32) -> f64 {
    ((speed - cap - 0.15) * 0.45).clamp(0., 0.88) as f64
}
pub unsafe fn frame(t: f32, count: usize) {
    if count < 2 {
        return;
    }
    let Ok(mut guard) = STATE.try_lock() else {
        return;
    };
    let Some(s) = guard.as_mut() else { return };
    if t > 0. {
        if !s.released {
            log_debug(&format!(
                "[5X2] GO t={t:.4} held_steps={} drift_m={:.3}",
                s.steps, s.drift
            ));
            s.released = true;
        }
        return;
    }
    if t != 0. {
        return;
    }
    if s.released {
        s.group.restart();
        *s = Pace {
            queue:std::mem::take(&mut s.queue),
            oem:s.oem,
            bridge: std::mem::take(&mut s.bridge),
            group: std::mem::take(&mut s.group),
            path: std::mem::take(&mut s.path),
            ..Default::default()
        };
    }
    if let Some((x, y, z)) = diagrec::car_pos(PLAYER1_OBJ.load(Ordering::Relaxed)) {
        let p = [x, y, z];
        let start = *s.origin.get_or_insert(p);
        s.drift = s.drift.max(dist(p, start).hypot(z - start[2]));
    }
    let prev = s.last_frame;
    drop(guard);
    // Keep countdown frame pacing independent of the user's racing FPS setting.
    if let Some(last) = prev {
        let wait = std::time::Duration::from_secs_f64(1. / 120.).saturating_sub(last.elapsed());
        if !wait.is_zero() {
            std::thread::sleep(wait)
        }
    }
    if let Ok(mut g) = STATE.try_lock() {
        if let Some(s) = g.as_mut() {
            s.last_frame = Some(std::time::Instant::now())
        }
    }
}
pub(crate) unsafe fn clock() -> Option<f32> {
    let race = CURRENT_RACE_PTR.load(Ordering::Relaxed);
    if race < 65536 || safe_read_u32(0x004E9804)? as usize != race {
        return None;
    }
    let cp = safe_read_u32(race + 0x6FC)? as usize;
    if cp < 65536 || !(2..=32).contains(&safe_read_u32(cp + 12)?) {
        return None;
    }
    safe_read_f32(cp + 4).filter(|v| v.is_finite() && *v >= 0.)
}
pub struct Inputs(*mut f64, [f64; 3]);
impl Inputs {
    pub unsafe fn restore(self) {
        std::ptr::copy_nonoverlapping(self.1.as_ptr(), self.0, 3);
    }
}
unsafe fn change(p: *mut f64, hold: bool, amount: f64) -> Option<Inputs> {
    let old = [*p, *p.add(1), *p.add(2)];
    if !old.iter().all(|v| v.is_finite() && v.abs() <= 1.01) {
        return None;
    }
    if hold {
        *p = 0.;
    }
    *p.add(1) = 0.;
    *p.add(2) = old[2].max(amount);
    Some(Inputs(p, old))
}
pub fn since_steer(id: usize, t: f32) -> f32 {
    STATE
        .try_lock()
        .ok()
        .and_then(|g| g.as_ref()?.steering.get(&id).copied())
        .map_or(-1., |start| t - start)
}
pub(crate) fn skill_active()->bool {
    STATE.try_lock().ok().is_some_and(|g|g.as_ref().is_some_and(|s|s.group.active() && s.bridge.skill))
}
pub fn observe(t: f32, dt: f32, samples: &[(usize, Pos, Pos)], wheels:&[(usize,[f32;8])]) {
    recovery::observe(t,samples);
    let Ok(mut g) = STATE.try_lock() else { return };
    if let Some(s) = g.as_mut() {
        if s.group.active(){
            s.bridge.sample(t,dt,samples);
            s.queue.update(&s.group,&s.path,t,dt,samples,wheels);
            return;
        }
        s.traffic
            .update(&s.path, t, dt, samples, PLAYER1_OBJ.load(Ordering::Relaxed),wheels)
    }
}
pub unsafe fn begin(model: usize, data: usize, ai: Option<(usize, usize, Pos)>, car_factor:f32) -> Option<Inputs> {
    if !matches!(model, 1 | 2) || data < 65536 || data % 8 != 0 {
        return None;
    }
    // Original and dry OEM tracks leave native tyre coefficients untouched.
    let ai=if ai.is_none() && !surface::grip_enabled() {
        if model!=1 || !STATE.try_lock().ok()?.as_ref().is_some_and(|s|s.oem.is_some() && s.group.active()) {return None;}
        roads::driver(safe_read_u32(VA_CUR_CAR_PHYSICS)? as usize)
    } else {ai};
    let t = clock()?;
    if model == 2
        && (t != 0.
            || PLAYER1_PHYS.load(Ordering::Relaxed) == 0
            || safe_read_u32(VA_CUR_CAR_PHYSICS)? as usize != PLAYER1_PHYS.load(Ordering::Relaxed))
    {
        return None;
    }
    if model == 1 && ai.is_none() {
        return None;
    }
    let mut g = STATE.try_lock().ok()?;
    let s = g.as_mut()?;
    if s.oem.is_some() && (model!=1 || !s.group.active()) {return None;}
    // Six contiguous input doubles copied by bamms_orig. First three are steer, throttle, brake.
    let p = (data + if model == 2 { 0x51c8 } else { 0x3968 }) as *mut f64;
    if IsBadReadPtr(p as *const c_void, 24) != 0 {
        return None;
    }
    if t == 0. {
        let saved = change(p, true, 1.)?;
        if model == 2 {
            s.steps = s.steps.saturating_add(1);
        }
        return Some(saved);
    }
    let (slot, id, pos) = ai?;
    if trace6f::native(id) { return None; }
    let grouped=s.group.active();
    let slot=if grouped {s.group.slot(id)?} else {slot};
    let hybrid = grouped || trace6f::hybrid(id);
    let smart = grouped || (hybrid && trace6f::smart());
    if hybrid {
        if IsBadReadPtr(p as *const c_void,48)!=0 {return None;}
        let state = safe_read_u32(id+0x5934)?;
        let gear = *p.add(4);
        let reset = safe_read_u32(id+0x58)? & 255;
        let reverse=state==1 && gear == -1. && reset==0;
        let protected=if grouped {s.group.update(slot,t,reverse,reset!=0)} else {
            if reverse {trace6f::reversing_at(t);}
            trace6f::recent_reverse(id,t)
        };
        if !forward_drive(state,gear,reset) || protected {
            *s.cars.get_mut(slot)? = Motion::default();
            return None;
        }
    } else if let Some(trial)=s.trial.as_mut().filter(|a|a.id!=0 && a.id==id){
        if !trial.stopped {
            let old=[*p,*p.add(1),*p.add(2)];
            match trial.compute(&s.path,t,pos,old){
                Ok(cmd) if trial.drive=>return trial.apply(p,old,cmd),
                Ok(_)=>(),
                Err(why)=>trial.stop(why,t),
            }
        }
        // On handover leave all three native values untouched for this race.
        if trial.drive{return None}
    }
    let m = s.cars.get_mut(slot)?;
    let dt = t - m.time;
    if m.time == 0. || !(0.0..=0.25).contains(&dt) {
        *m = Motion {
            time: t,
            pos,
            ..Default::default()
        };
        return None;
    }
    if dt >= 0.05 {
        let speed = dist(pos, m.pos) / dt;
        if smart {
            let start=grouped.then(std::time::Instant::now);
            let axis = safe_read_u32(id+0x34).filter(|c| (65536..0x7fff_f000).contains(c)).map(|c| {
                let w=trace6::wheels(c as usize);
                [(w[0]+w[2]-w[4]-w[6])*0.5,(w[1]+w[3]-w[5]-w[7])*0.5]
            }).unwrap_or([0.;2]);
            let mu=if grouped {
                match s.oem {
                    // Original weather uses the game's own Materials.bin. Only
                    // adjust the planner for wet slots or resolved Random.
                    Some(403|404) => 0.78,
                    Some(405) if surface::wet_track() => 0.78,
                    Some(_) if !surface::grip_enabled() => 1.,
                    _ => surface::planning_grip(pos)?,
                }
            } else {surface::opponent(pos,GetTickCount()).map_or(1.,|s|s.pct as f32/100.)};
            let tempo=grouped || trace6f::tempo();
            m.corner=corner::plan(&s.path,m.pos,pos,dt,axis,mu*car_factor,IN_GAME_AI_TIER.load(Ordering::Relaxed),m.corner,tempo,grouped && s.bridge.skill);
            if grouped && s.bridge.count()>0 {
                m.guard=s.bridge.plan(id,t,pos,axis,speed);
                if s.bridge.smooth {m.exit.preview(&s.path,pos,axis,m.guard);}
            }
            if let Some(start)=start {s.group.timed(start);}
            if !grouped && t>=m.report && m.corner.cut>0. {
                m.report=t+0.35;
                let stage=if tempo {"6F4"} else {"6F3"};
                log_debug(&format!("[{stage}] t={t:.2} v={speed:.2} mu={mu:.2} {:?}",m.corner));
            }
        }
        m.time = t;
        m.pos = pos;
        m.demand = 0.;
        if !smart && speed < 30. {
            let cap = if traffic::mode() >= 3 {
                approach(&s.path, pos, (speed * 0.115).clamp(0.15, 1.4))
            } else {
                limit(&s.path, pos)
            };
            if let Some(cap) = cap {
                let cap = tier_cap(cap, IN_GAME_AI_TIER.load(Ordering::Relaxed));
                m.demand = brake(speed, cap);
                if m.demand > 0. && t >= m.report {
                    m.report = t + 0.75;
                    log_debug(&format!("[5X2] BRAKE t={t:.2} slot={slot} p={pos:.2?} speed={speed:.2} target={cap:.2} demand={:.2} native={:.2}",m.demand,*p.add(2)));
                }
            }
        }
    }
    if hybrid {
        if smart {
            if grouped && s.bridge.count()>0 {
                let steer=*p;
                let mut saved=m.guard.apply(p,m.corner);
                if s.bridge.smooth {
                    let before=*p;
                    let first=m.exit.pending();
                    *p=if s.bridge.skill {m.exit.adaptive(t,steer,before)} else {m.exit.filter(t,steer,before)};
                    if *p!=before && saved.is_none(){saved=Some(Inputs(p,[steer,*p.add(1),*p.add(2)]));}
                    if first && *p!=before && m.exit.started() {
                        log_debug(&format!("[6F6a] t={t:.3} slot={slot} native={steer:.3} out={:.3}",*p));
                    }
                }
                if *p!=steer {
                    s.steering.insert(id,t);
                    if t>=m.report {
                        m.report=t+1.;
                        log_debug(&format!("[6F6] t={t:.2} slot={slot} steer={steer:.2}->{:.2} {:?}",*p,m.guard));
                    }
                }
                if m.guard.active || m.exit.pending() || m.exit.started() {return saved;}
                return s.queue.moves[slot].apply(t,p,saved);
            }
            let saved=m.corner.apply(p);
            if grouped {return s.queue.moves[slot].apply(t,p,saved);}
            return saved;
        }
        return hybrid_brake(p,m.demand);
    }
    let action = s.traffic.get(id, t);
    let demand = m.demand.max(action.brake);
    if action.predict {
        let old=[*p,*p.add(1),*p.add(2)];
        let new=traffic::apply_prediction(old,action,demand)?;
        *p=new[0]; *p.add(1)=new[1]; *p.add(2)=new[2];
        if new[0]!=old[0] {s.steering.insert(id,t);}
        return Some(Inputs(p,old));
    }
    if demand > 0. {
        return change(p, false, demand);
    }
    let old = [*p, *p.add(1), *p.add(2)];
    if action.deck_start && t < 2. && old[2]==0. && old[0].abs()>0.20 && old[0].abs()<=1.6
        && (action.offset.abs()<0.38 || action.offset as f64 * old[0]>0.) {
        // Keep small steering corrections, braking and recovery toward the centre.
        *p = old[0].clamp(-0.12,0.12);
        if action.push && (0.0..1.0).contains(&old[1]) { *p.add(1)=1.; }
        if t>=m.push_log {
            m.push_log=t+0.5;
            log_debug(&format!("[Bridge] start t={t:.2} slot={slot} pos={pos:.2?} steer={:.2}->{:.2}",old[0],*p));
        }
        return Some(Inputs(p,old));
    }
    if action.target != 0 {
        let control = pass_inputs(old, action);
        if t >= m.push_log {
            m.push_log = t + 0.40;
            log_debug(&format!("[5X5b] PASS t={t:.2} ai={id:x} target={:x} gap={:.2} offset={:.2} lane={:.2} parallel={} native={old:.2?} applied={control:.2?}",action.target,action.gap,action.offset,action.lane,action.parallel));
        }
        let new = control?;
        *p = new[0];
        *p.add(1) = new[1];
        *p.add(2) = new[2];
        if new[0] != old[0] {
            s.steering.insert(id, t);
        }
        return Some(Inputs(p, old));
    }
    if let Some(new) = avoid_inputs(old, action) {
        *p = new[0];
        *p.add(1) = new[1];
        *p.add(2) = new[2];
        if action.steer != 0. {
            s.steering.insert(id, t);
        }
        if t >= m.push_log {
            m.push_log = t + 0.65;
            log_debug(&format!("[5X5a] MOVE t={t:.2} slot={slot} parallel={} steer={:.2} gas={:.2} brake_before={:.2}",action.parallel,new[0],new[1],old[2]));
        }
        return Some(Inputs(p, old));
    }
    let push = action.push && old[0].abs() < 0.30 && (0.0..1.0).contains(&old[1]) && old[2] == 0.;
    if push {
        *p.add(1) = 1.;
        if t >= m.push_log {
            m.push_log = t + 2.;
            log_debug(&format!(
                "[5X5] FULL t={t:.3} slot={slot} launch={} native={:.2}",
                t < 2.,
                old[1]
            ));
        }
    }
    let coasting = traffic::mode() >= 2 && *p.add(1) == 0.;
    if action.steer != 0. && (*p).abs() < 0.25 && *p.add(2) < 0.05 && (*p.add(1) > 0. || coasting) {
        let saved = Inputs(p, old);
        *p += action.steer;
        let last = s.steering.insert(id, t).unwrap_or(-1.);
        if t - last > 0.35 && s.interventions < 96 {
            s.interventions += 1;
            log_debug(&format!(
                "[5X3a] STEER t={t:.3} ai={id:x} correction={:.3} parallel={} tier={} bend={}",
                action.steer,
                action.parallel,
                IN_GAME_AI_TIER.load(Ordering::Relaxed),
                action.bend
            ));
        }
        return Some(saved);
    }
    push.then_some(Inputs(p, old))
}
fn pass_inputs(old: [f64; 3], a: traffic::Action) -> Option<[f64; 3]> {
    if a.drive <= 0.
        || a.brake > 0.
        || !old.iter().all(|v| v.is_finite() && v.abs() <= 1.01)
        || old[1] < 0.
        || (old[2] > 0. && !a.release)
        || old[0].abs() > 0.80
    {
        return None;
    }
    // Retain the native line in bends. On straights limit countersteer into the blocker.
    let steer = if a.bend {
        old[0] + a.steer * 0.55
    } else {
        old[0] * 0.22 + a.steer
    };
    let gas = if !a.parallel && a.gap < 1.45 {
        a.drive
    } else {
        old[1].max(a.drive)
    };
    Some([steer.clamp(-0.88, 0.88), gas, 0.])
}
fn avoid_inputs(old: [f64; 3], a: traffic::Action) -> Option<[f64; 3]> {
    if a.drive <= 0.
        || a.brake > 0.
        || old[0].abs() > 0.42
        || !old.iter().all(|v| v.is_finite() && v.abs() <= 1.01)
        || old[1] < 0.
        || (old[2] > 0. && !a.release)
    {
        return None;
    }
    let steer = if a.parallel {
        (old[0] + a.steer).clamp(-0.5, 0.5)
    } else {
        a.steer
    };
    let gas = if a.parallel {
        old[1].max(a.drive)
    } else {
        a.drive
    };
    Some([steer, gas, 0.])
}
#[test]
fn inputs() {
    let mut a = [0.6, 1., 0.2];
    unsafe {
        let saved = change(a.as_mut_ptr(), true, 1.).unwrap();
        assert_eq!(a, [0., 0., 1.]);
        saved.restore();
        assert_eq!(a, [0.6, 1., 0.2]);
        let saved = change(a.as_mut_ptr(), false, 0.7).unwrap();
        assert_eq!(a, [0.6, 0., 0.7]);
        saved.restore();
        assert_eq!(a, [0.6, 1., 0.2]);
    }
}
#[test]
fn bridge() {
    let road = [[0., 0., 0., 4.], [0., 0., 2., 20.]];
    assert_eq!(limit(&road, [0., 0., 2.]), None);
    assert_eq!(limit(&road, [0., 0., 0.1]), Some(4.));
    assert_eq!(brake(3., 4.), 0.);
    assert!(brake(6., 4.) > 0.7);
    assert!(parse(&[]).is_none());
}

#[test]
fn preview_hairpin() {
    let r = [[0., 0., 0., 7.], [1., 0., 0., 5.], [2., 0., 0., 6.]];
    assert!(approach(&r, [0.; 3], 0.8).unwrap() < 6.);
    assert_eq!(approach(&r, [0., 0., 2.], 1.), None);
    assert_eq!(limit(&r, [0.; 3]), Some(7.));
}

#[test]
fn brake_priority_and_restart() {
    let mut a = traffic::Action {
        drive: 0.2,
        steer: 0.3,
        ..Default::default()
    };
    assert!(avoid_inputs([0., 0., 1.], a).is_none());
    a.release = true;
    assert_eq!(avoid_inputs([0., 0., 1.], a), Some([0.3, 0.2, 0.]));
    assert!(avoid_inputs([0., -0.4, 0.], a).is_none());
    a.brake = 0.1;
    assert!(avoid_inputs([0., 0., 0.], a).is_none());
}

#[test]
fn passing_controls() {
    let mut a = traffic::Action {
        drive: 0.85,
        steer: 0.35,
        gap: 3.,
        ..Default::default()
    };
    let u = pass_inputs([-0.5, 1., 0.], a).unwrap();
    assert!(u[0] > 0. && u[1] == 1.);
    assert!(pass_inputs([0., 0., 1.], a).is_none());
    a.release = true;
    assert_eq!(pass_inputs([0., 0., 1.], a).unwrap()[2], 0.);
    a.brake = 0.1;
    assert!(pass_inputs([0., 0., 0.], a).is_none());
}

fn tier_cap(cap:f32,tier:i32)->f32{
 let scale=[0.89,0.94,0.965,0.985,1.0][tier.clamp(0,4) as usize];
 (cap*scale).max(2.5).min(cap)
}
#[test]
fn tiers_preserve_ceiling(){
 for v in [4.25,10.14,16.]{
 for i in 0..4{assert!(tier_cap(v,i)<tier_cap(v,i+1));}
 assert_eq!(tier_cap(v,4),v);
 }
}

#[test]
#[ignore = "requires 6F.1 captures and Oval_01 BRK1"]
fn replay_hybrid() {
    let dir=std::path::Path::new("../../BSR_Diagnostics/5X2/Game");
    let path=parse(&std::fs::read(dir.join("Jobs/zz0003-100-0.brake")).unwrap()).unwrap();
    for pid in ["28164","29824"] {
        let file=std::fs::read_dir(dir.join("Telemetry6A")).unwrap().flatten()
            .find(|e|e.file_name().to_string_lossy().ends_with(&format!("-{pid}-0.bsr6f"))).unwrap();
        let data=std::fs::read(file.path()).unwrap();
        let mut last=None;
        let (mut count,mut reverse,mut evaluated)=(0,0,0);
        for r in data[1+data.iter().position(|v|*v==10).unwrap()..].chunks_exact(140){
            let f=|i:usize|f32::from_le_bytes(r[i*4..i*4+4].try_into().unwrap());
            let (t,p)=(f(0),[f(28),f(29),f(30)]);
            if !forward_drive(f(4).to_bits(),f(13) as f64,f(6).to_bits()){
                if f(13)==-1. {reverse+=1;}
                last=None;
                continue;
            }
            let (prev,q)=*last.get_or_insert((t,p));
            if t-prev<0.05 {continue;}
            last=Some((t,p));
            let speed=dist(p,q)/(t-prev);
            if speed>=30. {continue;}
            let Some(cap)=approach(&path,p,(speed*0.115).clamp(0.15,1.4)) else {continue};
            evaluated+=1;
            let mut raw:[f64;6]=std::array::from_fn(|i|f(9+i) as f64);
            let old=raw;
            unsafe {
                if let Some(saved)=hybrid_brake(raw.as_mut_ptr(),brake(speed,cap)){
                    assert!(speed>cap && raw[2]>old[2] && raw[1]==0.);
                    assert_eq!(raw[0],old[0]);
                    assert_eq!(raw[3..],old[3..]);
                    saved.restore();
                    assert_eq!(raw,old);
                    count+=1;
                }
            }
        }
        println!("{pid} braking={count} reverse={reverse} evaluated={evaluated}");
        assert!(evaluated>100);
        // Battle already drove a slower line. This is a snapshot regression, not a race simulation.
        if pid=="28164" {assert!(count>0); assert_eq!(reverse,180);}
        else {assert_eq!(count,0); assert_eq!(reverse,240);}
    }
}

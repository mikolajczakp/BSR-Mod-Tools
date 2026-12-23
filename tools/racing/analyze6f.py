"""Read the latest BSR6F1 capture or paths passed as arguments. Optional CSV."""
import argparse, csv, math, struct
from collections import Counter, deque
from pathlib import Path
ROW=struct.Struct('<f8I26f')
ROOT=Path(__file__).resolve().parents[3]/'BSR_Diagnostics/5X2/Game/Telemetry6A'
inputs='steer gas brake clutch gear park'.split()
cols=('t calls missed state sub phase reset car_gear flags'.split()
      +[prefix+s for prefix in ('raw_','out_') for s in inputs]
      +'mid88 mid22f0 mid22f8 mid1a18 mid2300 timer5938 timer594c x y z ax ay human_x human_y'.split())
def rows(path):
    with path.open('rb') as f:
        head=f.readline(1024)
        if not head.startswith(b'BSR6F1 ') or b' bytes=140 ' not in head:
            raise ValueError('Not BSR6F1/140')
        print(path.name,head.decode().strip())
        history=deque()
        while data:=f.read(ROW.size):
            if len(data)!=ROW.size:
                print('Incomplete last sample')
                return
            r=ROW.unpack(data)
            t=r[0];x,y,z,ax,ay,hx,hy=r[-7:]
            if r[6] or (history and (t<history[-1][0] or t-history[-1][0]>.06)):
                history.clear()
            while history and t-history[0][0]>.105:
                history.popleft()
            v=math.nan
            if history and not r[6]:
                t0,x0,y0,z0=history[0]
                dt=t-t0
                size=math.hypot(ax,ay)
                if dt>=.07 and .42<=size<=.6 and math.dist((x,y,z),(x0,y0,z0))<dt*20:
                    v=((x-x0)*ax+(y-y0)*ay)/size/dt
            if not r[6]:
                history.append((t,x,y,z))
            yield r+(v,math.hypot(x-hx,y-hy))
def analyze(path,export=False):
    from contextlib import nullcontext
    counts=Counter()
    prev=None
    with path.with_suffix('.6f.csv').open('x',newline='') if export else nullcontext() as f:
        if f:
            writer=csv.writer(f)
            writer.writerow(cols+['signed_mps','gap_xy'])
        for r in rows(path):
            if f:writer.writerow(r)
            t,calls,missed,state,sub,phase,reset,gear,flags=r[:9]
            raw=r[9:15];out=r[15:21]
            counts['rows']+=1
            if t<=0:continue
            counts['changed']+=raw!=out
            counts['gear_disagree']+=not math.isclose(gear-1,raw[4],abs_tol=.001)
            counts['solver_disagree']+=not math.isclose(out[4],r[24],abs_tol=.001)
            counts['reverse_request']+=out[4]<-.5
            counts['reverse_motion']+=r[-2]<-.5
            counts['no_surface_driver']+=not (flags&2)
            key=state,sub,phase,reset,gear,out[4]
            if key!=prev:
                print(f'{t:7.2f} state/sub/phase={state}/{sub}/{phase} reset={reset} gear={gear} MID={out[4]:g} gas={raw[1]:.2f}->{out[1]:.2f} brake={raw[2]:.2f}->{out[2]:.2f} v={r[-2]:.2f}')
                prev=key
    if counts: print('calls',calls,'missed',missed,dict(counts))
    return counts
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('paths',nargs='*',type=Path)
    parser.add_argument('--csv',action='store_true')
    args=parser.parse_args()
    paths=args.paths or sorted(ROOT.glob('*.bsr6f'))[-1:]
    if not paths:parser.error('No .bsr6f recording')
    for path in paths:analyze(path,args.csv)

"""6F.5 offline. Close pairs are geometry proxies, not confirmed impacts."""
from pathlib import Path
from itertools import groupby, combinations
import statistics, math, sys
from analyze6 import ROW, ROOT

def frames(f):
    while data:=f.read(ROW.size):
        if len(data)!=ROW.size:
            print("Truncated tail")
            return
        yield ROW.unpack(data)

def analyze(path):
    drivers=set()
    seen=set()
    reverse=set()
    last={}
    stalled={}
    close={}
    resets=near=jams=steer=total=active=0
    peak=0
    start={}
    laps=[]
    with path.open('rb') as f:
        header=f.readline(1024)
        if not header.startswith(b'BSR6v1 '): raise ValueError(path)
        print(path.name, 'group' if b'requested=group' in header else 'baseline')
        for t,rows in groupby(frames(f),lambda r:r[0]):
            if t<=0: continue
            field={}
            slow=set()
            for r in rows:
                i,h=r[1:3]
                if h not in (0,1): continue
                pos=r[10:13]
                field[i]=pos
                if h: continue
                flags=r[8]
                drivers.add(i)
                if flags&1:
                    seen.add(i)
                    active+=1
                if flags&2: reverse.add(i)
                total+=1
                steer+=int(math.isfinite(r[13]) and r[13]!=r[16])
                if i in last:
                    prev=last[i]
                    if flags&4 and not prev[8]&4: resets+=1
                    dt=t-prev[0]
                    if 0<dt<0.08 and math.dist(pos,prev[10:13])<dt*0.7:
                        slow.add(i)
                    if r[9]==prev[9]+1 and prev[9]>0:
                        if i in start: laps.append(t-start[i])
                        start[i]=t
                    elif r[9]==1 and prev[9]==0: start[i]=t
                last[i]=r
            jammed=set()
            for i,j in combinations(field,2):
                x,y,z=field[i]
                a,b,c=field[j]
                if abs(z-c)>0.30 or abs(x-a)>1.5: continue
                d=(x-a)**2+(y-b)**2
                if d<0.55**2:
                    key=min(i,j),max(i,j)
                    if t-close.get(key,-1)>0.5: near+=1
                    close[key]=t
                if t>3 and d<1.5**2 and i in slow and j in slow:
                    jammed.update((i,j))
            for i in list(stalled):
                if i not in jammed: del stalled[i]
            for i in jammed:
                since,counted=stalled.setdefault(i,(t,False))
                if not counted and t-since>=2:
                    jams+=1
                    stalled[i]=(since,True)
            peak=max(peak,sum(v[1] for v in stalled.values()))
    print(f"AI={len(drivers)} bound={len(seen)} coverage={active/max(total,1):.1%} steer_changes={steer} reversing_cars={len(reverse)} resets={resets} near_pairs={near} jam_car_events={jams} peak_jammed={peak} laps={len(laps)} median={statistics.median(laps) if laps else 0:.2f}")

if __name__=="__main__":
    for p in list(map(Path,sys.argv[1:])) or sorted(ROOT.glob("*.bsr6"))[-3:]:
        analyze(p)

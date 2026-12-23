"""Offline BSR6 telemetry. Default: summarize newest recording. --csv expands it."""
from pathlib import Path
import argparse
import csv
import math
import struct
from collections import defaultdict, deque
from contextlib import nullcontext

ROOT = Path(__file__).resolve().parents[3] / 'BSR_Diagnostics/5X2/Game/Telemetry6A'
ROW = struct.Struct('<f8BI17f')
NA = math.nan
COLS = ('t slot human model rank surface grip_pct checkpoint lap x y z '
        'native_steer native_gas native_brake steer gas brake speed_mps accel_mps2 '
        'course_deg body_axis_deg sideslip_deg yaw_dps').split()


def axis(x, y, wheels):
    # Major axis of four wheel centres. No assumption about wheel order.
    if not all(map(math.isfinite, wheels)):
        return NA
    cx, cy = sum(wheels[::2])/4, sum(wheels[1::2])/4
    if math.hypot(cx-x, cy-y) > 0.6:
        return NA
    pts = [(a-cx, b-cy) for a, b in zip(wheels[::2], wheels[1::2])]
    xx, yy = [sum(p[j]**2 for p in pts) for j in (0, 1)]
    xy = sum(a*b for a, b in pts)
    size = xx + yy
    anisotropy = math.hypot(xx-yy, 2*xy)
    if not (0.01 < size < 4 and 0.12*size < anisotropy < 0.98*size):
        return NA
    return math.degrees(math.atan2(2*xy, xx-yy))/2


def decode(raw, histories):
    t, slot, human, model, rank, kind, pct, gate, _, lap, x, y, z, *rest = raw
    body = axis(x, y, rest[6:])
    q = histories[slot]
    speed = accel = course = slip = yaw = NA
    pos = (x, y, z)
    if q:
        dt = t-q[-1][0]
        if not 0 < dt <= 0.15 or math.dist(pos,q[-1][1]) > 0.4+45*dt:
            q.clear()
    # Trailing window reduces position quantization noise. Never span a reset.
    if q:
        t0, p0, v0, a0 = q[0]
        dt = t-t0
        speed = math.dist(pos,p0)/dt
        if dt >= 0.05:
            accel = (speed-v0)/dt
            yaw = math.remainder(body-a0,180)/dt
        if math.hypot(x-p0[0],y-p0[1]) > dt:
            course = math.degrees(math.atan2(y-p0[1],x-p0[0]))
            slip = math.remainder(course-body,180)
    q.append((t,pos,speed,body))
    return (t,slot,human,model,rank,kind,pct,gate,lap,x,y,z,*rest[:6],speed,accel,course,body,slip,yaw)


def analyze(path, export=False):
    histories = defaultdict(lambda:deque(maxlen=4))
    totals = defaultdict(lambda:[0,0,0,0,0])
    frames = 0
    last = -1
    with path.open('rb') as f, (path.with_suffix('.csv').open('x', newline='') if export else nullcontext()) as out:
        header = f.readline(1024)
        if not header.startswith(b'BSR6v1 ') or not header.endswith(b'\n'):
            raise ValueError('Invalid BSR6 header')
        print(path.name, header.decode().strip())
        if out:
            writer = csv.writer(out)
            writer.writerow(COLS)
        while b := f.read(ROW.size):
            if len(b) != ROW.size:
                print('Incomplete last row, skipped')
                break
            row = decode(ROW.unpack(b), histories)
            t,slot,human,model = row[:4]
            if t != last:
                frames += 1
                if frames == 1:
                    start = t
                last = t
            stats = totals[slot]
            stats[0] += 1
            stats[1] += bool(model)
            stats[2] += math.isfinite(row[21])
            stats[3] += row[6] != 255
            stats[4] += human == 1
            if out:
                writer.writerow(round(v,5) if isinstance(v,float) else v for v in row)
    n,c,a,g,h = map(sum,zip(*totals.values())) if totals else [0]*5
    hz = (frames-1)/(last-start) if frames>1 else 0
    print(f'cars={len(totals)} frames={frames} hz={hz:.2f} human_rows={h} '
          f'controls={c/max(1,n):.1%} axis={a/max(1,n):.1%} grip={g/max(1,n):.1%}')
    return totals


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='*', type=Path)
    parser.add_argument('--csv', action='store_true')
    args = parser.parse_args()
    paths = args.paths or sorted(ROOT.glob('*.bsr6'), key=lambda p:p.stat().st_mtime_ns)[-1:]
    if not paths:
        parser.error('No recordings')
    for path in paths:
        analyze(path,args.csv)

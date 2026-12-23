"""Summarise lab passes from bsr_debug.log. Speeds are estimates from wall time."""
import math
from pathlib import Path
import re
import sys

LOAD = re.compile(r'\[Grip5Q\] loaded track=(\S+)')
ROW = re.compile(r'\[Grip5Q\] t=(\d+) surface=(\w+) pct=(\d+) x=([-.0-9]+) y=([-.0-9]+)')
SID = re.compile(r'\bsid=([^ ]+)')


def runs(lines):
    last = None
    track = None
    points = []
    for line in lines:
        if '[HISTORY]' in line or '[Grip5Q]' not in line:
            continue
        load = LOAD.search(line)
        if load:
            track = load[1].lower()
        match = ROW.search(line)
        if not match or track not in ('grip_5q','grip_100'):
            if points:
                yield last,points
            last,points = None,[]
            continue
        tick,kind,pct,x,y = match.groups()
        sid = SID.search(line)
        key = (track,sid[1] if sid else '-',kind,int(pct))
        point = int(tick),float(x),float(y)
        if points and (last!=key or not 0<point[0]-points[-1][0]<=600 or math.dist(point[1:],points[-1][1:])>12):
            yield last,points
            points = []
        last = key
        points.append(point)
    if points:
        yield last,points


def summary(lines):
    for (name,sid,kind,pct),points in runs(lines):
        if len(points)<3:
            continue
        speeds = [3600*math.dist(a[1:],b[1:])/(b[0]-a[0]) for a,b in zip(points,points[1:])]
        yield f'{name} {sid} {kind} {pct}% · {len(points)} próbek · {(points[-1][0]-points[0][0])/1000:.1f} s · maks. ~{max(speeds):.1f} km/h'


if __name__=='__main__':
    path = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'bsr_debug.log'
    with path.open(encoding='utf8',errors='replace') as lines:
        for report in summary(lines):
            print(report)

"""Local diagnostics for the layout editor and the command-line track generator."""
from __future__ import annotations

import json
import math
import os
import struct
import threading
import time
import traceback
from collections import Counter
from datetime import datetime
from pathlib import Path
from uuid import uuid4

_LOCK = threading.Lock()


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def folder(root):
    return Path(root) / "BSR_Diagnostics" / "editor"


def event(root, action, **fields):
    """Logging failures must not abort a build or mask its original exception."""
    try:
        row = dict(time=now(), pid=os.getpid(), action=action, **fields)
        target = folder(root)
        with _LOCK:
            target.mkdir(parents=True, exist_ok=True)
            with (target / "editor.jsonl").open("a", encoding="utf-8") as file:
                file.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except (OSError, ValueError, TypeError):
        pass


def atomic(path, content):
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def read_latest(root):
    """Keep the combined report small even after months of editor use."""
    directory = folder(root)
    result = {}
    try:
        run = json.loads((directory / "latest.json").read_text(encoding="utf-8"))
        if not isinstance(run, dict):
            raise ValueError("Invalid editor report")
        result["summary"] = summary(run)
        result["generation"] = run
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, KeyError) as err:
        result["read_error"] = str(err)
    try:
        with (directory / "editor.jsonl").open("rb") as stream:
            stream.seek(max(0, stream.seek(0, os.SEEK_END) - 131072))
            recent = []
            for raw in stream:
                try:
                    item = json.loads(raw)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(item, dict) and "action" in item and "time" in item:
                    recent.append(item)
            result["events"] = recent[-12:]
            result["errors"] = [r for r in recent if "traceback" in r or r.get("status") == "error"][-3:]
    except FileNotFoundError:
        pass
    except OSError as err:
        result["read_error"] = str(err)
    return result


def overview(editor):
    lines = list(editor.get("summary", []))
    if editor.get("read_error"):
        lines += ["", f"Problem z odczytem raportu edytora — {editor['read_error']}"]
    if editor.get("events"):
        last = editor["events"][-1]
        lines += ["", f"Ostatnia operacja edytora — {last['time']} · {last['action']}"]
    if editor.get("errors"):
        lines += ["", "Ostatnie błędy z końca dziennika edytora (także z wcześniejszych prób)", ""]
        for item in editor["errors"]:
            text = item.get("error") or item.get("traceback") or item["action"]
            lines.append(f"- {item['time']} · {str(text).strip().splitlines()[-1][:300]}")
    return lines


class Generation:
    """One run including optional installation. Keep partial results on failure."""

    def __init__(self, root, name, output, source="python", install=False):
        self.root = root
        self.uid = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + "_" + uuid4().hex[:8]
        self.path = folder(root) / "runs" / self.uid
        self.data = dict(id=self.uid, track=name, source=source, output=str(output),
                         install_requested=install, started=now(), status="running",
                         stages=[], scenes={}, issues=[], messages=[], diagnostic_errors=[])
        self.start = time.perf_counter()
        self.stage_start = self.start
        self.saved = False

    def __enter__(self):
        event(self.root, "generation_start", run=self.uid, track=self.data["track"],
              source=self.data["source"], install=self.data["install_requested"])
        self.step("Przygotowanie")
        return self

    def _stop(self):
        if self.data["stages"]:
            self.data["stages"][-1]["ms"] = round(1000 * (time.perf_counter() - self.stage_start), 2)

    def step(self, name):
        self._stop()
        self.data["stages"].append(dict(name=name))
        event(self.root, "stage", run=self.uid, stage=name)
        self.stage_start = time.perf_counter()

    def collect(self, fn, *args):
        try:
            fn(*args)
        except Exception:
            self.record_error(fn.__name__)

    def record_error(self, action):
        detail = traceback.format_exc()
        self.data["diagnostic_errors"].append(detail)
        event(self.root, action, run=self.uid, traceback=detail)

    def geometry(self, layout, ring, clearance):
        crossings = []
        for cr in getattr(ring, "crossings", []):
            upper, lower = (cr.s1, cr.s2) if cr.upper == 0 else (cr.s2, cr.s1)
            dz = ring.z(upper) - ring.z(lower)
            crossings.append(dict(points=[cr.a, cr.b], mode=cr.mode, angle_deg=round(math.degrees(cr.angle), 2),
                                  upper=cr.a if cr.upper == 0 else cr.b, delta_m=round(dz, 4)))
            if cr.mode == "most" and dz + 0.001 < clearance:
                self.data["issues"].append(("uwaga", f"Most {cr.a}/{cr.b}: różnica wysokości osi "
                                            f"{dz:.3f} m poniżej celu {clearance:.3f} m.", [cr.a, cr.b]))
        self.data.update(length_m=round(ring.length, 2), crossings=crossings,
                         bridges=sum(c["mode"] == "most" for c in crossings),
                         grade_pct=round(ring.max_grade() * 100, 2) if ring.hilly else 0,
                         grade_limit_pct=round(layout.max_grade * 100, 2),
                         heights_final=list(layout.heights))

    def objects(self, plan):
        self.data["placements"] = dict(Counter(item.kind for item in plan))

    def scene(self, lod, scene, geom, size):
        count = lambda offset: sum(struct.unpack_from("<I", m, offset)[0] for m in scene.meshes)
        self.data["scenes"][lod] = dict(nodes=len(scene.nodes), meshes=len(scene.meshes),
            vertices=count(geom.NV_REL), triangles=count(geom.NTRI_REL), bytes=size,
            material_records=len(scene.mats),
            materials=sorted({n for m in scene.mats for n in geom.mat_names(m)}))

    def textures(self, out, paths):
        items = self.data["textures"] = []
        for rel in paths:
            if not rel.lower().endswith(".fsp"):
                continue
            path = Path(out) / rel
            if not path.is_file():
                self.data["issues"].append(("uwaga", f"Brak oczekiwanej mapy {rel}", []))
                continue
            with path.open("rb") as f:
                w, h, fmt, flags, payload = struct.unpack("<5I", f.read(20))
            items.append(dict(path=rel, width=w, height=h, format=fmt, flags=flags,
                              payload=payload, bytes=path.stat().st_size))

    def __exit__(self, typ, exc, tb):
        self._stop()
        d = self.data
        d.update(status="error" if typ else "ok", ended=now(),
                 total_ms=round(1000 * (time.perf_counter() - self.start), 2))
        if typ:
            d.update(failed_stage=d["stages"][-1]["name"], error=f"{typ.__name__}: {exc}",
                     traceback="".join(traceback.format_exception(typ, exc, tb)))
        try:
            self.path.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(d, ensure_ascii=False, indent=2, default=str, allow_nan=False)
            atomic(self.path / "report.json", payload)
            atomic(self.path / "summary.md", "\n".join(summary(d)) + "\n")
            self.saved = True
            atomic(folder(self.root) / "latest.json", payload)
        except Exception:
            event(self.root, "report_error", run=self.uid, traceback=traceback.format_exc())
        event(self.root, "generation_end", run=self.uid, status=d["status"], ms=d["total_ms"],
              stage=d.get("failed_stage"), error=d.get("error"), report=self.saved,
              **({"traceback": d["traceback"]} if typ and not self.saved else {}))
        return False


def summary(d):
    lines = ["## Ostatnia generacja trasy", "", f"**{d['track']}** · {d['status']} · {d['ended']} · {d['total_ms']} ms",
             "", f"Raport `BSR_Diagnostics/editor/runs/{d['id']}/report.json`", ""]
    if "error" in d:
        lines += [f"**Przerwano na etapie „{d['failed_stage']}”** — {d['error']}", ""]
    if "length_m" in d:
        lines += [f"Pętla {d['length_m']} m · punkty {d['points']} · mosty {d['bridges']} · "
                  f"skrzyżowania jednopoziomowe {len(d['crossings']) - d['bridges']} · "
                  f"nachylenie maks. {d['grade_pct']}% przy limicie {d['grade_limit_pct']}%", ""]
    if "adjusted_points" in d:
        lines += [f"Skorygowane punkty profilu — {d['adjusted_points']}", ""]
    if "elevation_m" in d:
        lines += [f"Wysokość drogi od {d['elevation_m']['min']} do {d['elevation_m']['max']} m.", ""]
    if d["issues"]:
        lines += [f"- **{level}** — {msg}" for level, msg, pts in d["issues"] if level != "info"]
        lines.append("")
    for cr in d.get("crossings", []):
        lines.append(f"- {cr['mode']} · punkty {cr['points']} · {cr['angle_deg']}° · różnica wysokości osi {cr['delta_m']} m")
    if d["scenes"]:
        lines += ["", "| LOD | Węzły | Siatki | Wierzchołki | Trójkąty | Materiały unikalne |",
                  "|---|---:|---:|---:|---:|---:|"]
        for lod, s in d["scenes"].items():
            lines.append(f"| {lod} | {s['nodes']} | {s['meshes']} | {s['vertices']} | {s['triangles']} | {len(s['materials'])} |")
    if "placements" in d:
        lines += ["", "Plan dekoracji — " + (", ".join(f"{k} {v}" for k, v in d["placements"].items()) or "pusty")]
    if "collisions" in d:
        c = d["collisions"]
        lines += ["", f"Kolizje FST — {c['vertices']} wierzchołków, {c['triangles']} trójkątów."]
    if "textures" in d:
        lines += ["", f"Mapy FSP w katalogu wynikowym — {len(d['textures'])} plików, "
                  f"{sum(x['bytes'] for x in d['textures'])} B."]
    if "installed" in d:
        lines += ["", f"Instalacja — {d['installed']} plików."]
    if d["diagnostic_errors"]:
        lines += ["", "Część statystyk jest niepełna. Szczegóły w diagnostic_errors."]
    lines += ["", "| Etap | Czas [ms] |", "|---|---:|"]
    lines.extend(f"| {s['name']} | {s['ms']} |" for s in d["stages"])
    return lines

"""BSR Diagnostics: read game logs and optionally Windows Application Error events."""
import argparse
import json
import re
import subprocess
from collections import Counter, deque
from datetime import datetime
from pathlib import Path

import bsr_editor_diagnostics as editor_diag

ROOT = Path(__file__).resolve().parents[2]
FILES = ("bsrlog.txt", "bsr_debug.log", "bsr_watchdog.log", "bsr_modmenu.log",
         "bsr_mirror_report.txt", "bsr_mirror_trace.csv")
CRASH = re.compile(r"\[(CRASH DETECTED|EXCEPTION|FATAL)\]\s+Code=(0x[\da-f]+)\s+Address=(0x[\da-f]+)", re.I)
STAMP = re.compile(r"(\S+Z) sid=([A-F0-9]+-(\d+)) tid=(\d+) race=(\d+) build=(\S+) seq=(\d+) (\w+)$")
ERROR = re.compile(r"\b(error|failed|fatal|warning|panic|exception|missing)\b(?!\s*=\s*0\b)", re.I)


def split_event(line):
    body, separator, suffix = line.rpartition(" |@ ")
    match = STAMP.fullmatch(suffix) if separator else None
    if not match:
        return line, {}
    time, sid, pid, tid, race, build, seq, level = match.groups()
    return body.strip(), dict(time=time, sid=sid, pid=int(pid), tid=int(tid),
                              race=int(race), build=build, seq=int(seq), severity=level)


def scan(root):
    stats, exceptions, signals = {}, [], {}
    sessions, histories, pending, active = {}, [], {}, {}
    counts = Counter()
    for name in FILES:
        path = root / name
        info = stats[name] = {}
        tail = deque(maxlen=6)
        recent = deque(maxlen=8)
        detail = None
        try:
            st = path.stat()
            info.update(bytes=st.st_size, modified=datetime.fromtimestamp(st.st_mtime).isoformat(),
                        lines=0, warnings=0)
            with path.open(encoding="utf-8-sig", errors="replace") as stream:
                for i, raw in enumerate(stream, 1):
                    line = raw.strip()
                    info["lines"] = i
                    if not line:
                        continue
                    if name == "bsrlog.txt":
                        if line.startswith("Program version"):
                            signals["game_start"] = line
                            signals.pop("game_end", None)
                        if line.startswith("Program end"):
                            signals["game_end"] = line
                    elif name == "bsr_watchdog.log":
                        for key, prefix in (("hang_reports", "=== HANG #"), ("recovered", "window answers again"),
                                            ("exits", "=== PROCESS EXIT"), ("starts", "=== watchdog started")):
                            if line.startswith(prefix):
                                counts[key] += 1
                                signals[key] = line
                    elif name == "bsr_debug.log":
                        line, meta = split_event(line)
                        sid = meta.get("sid")
                        if line.startswith("[HISTORY"):
                            if line.startswith("[HISTORY BEGIN]"):
                                block = dict(**meta, reason=line[15:].strip(), events=[], complete=False)
                                active[sid] = block
                                histories.append(block)
                            elif line.startswith("[HISTORY END]"):
                                if sid in active:
                                    active.pop(sid)["complete"] = True
                            elif sid in active and len(active[sid]["events"]) < 256:
                                active[sid]["events"].append(dict(**meta, message=line[10:]))
                            continue
                        if sid:
                            session = sessions.setdefault(sid, dict(sid=sid, pid=meta["pid"], build=meta["build"],
                                first=meta["time"], level="?", exit_seen=False, faults=0, fatal=0, hangs=0,
                                recovered=0, races=0, last_events=[]))
                            session["last"] = meta["time"]
                            session["races"] = max(session["races"], meta["race"])
                            if line.startswith("[SESSION] level="):
                                session["level"] = line.partition("=")[2]
                            elif line == "[SESSION] PROCESS_EXIT":
                                session["exit_seen"] = True
                            elif line.startswith("[WATCHDOG] HANG"):
                                session["hangs"] += 1
                            elif line.startswith("[WATCHDOG] RECOVERED"):
                                session["recovered"] += 1
                            if meta["severity"] in ("NORMAL", "ERROR"):
                                session["last_events"].append(f"{meta['time']} {line[:240]}")
                                del session["last_events"][:-8]
                            if line == "[SESSION] START":
                                recent.clear()
                        match = CRASH.search(line)
                        if match:
                            stage = match[1].upper()
                            code, addr = int(match[2], 16), int(match[3], 16)
                            module = re.search(r" Module=(.*?) Op=(\S+) Target=(\S+)", line)
                            key = (sid, meta.get("tid"), code, addr, module.groups() if module else ())
                            previous = pending.pop(key, None) if sid and stage == "FATAL" else None
                            if previous and 0 < meta["seq"] - previous["seq"] <= 3:
                                previous.update(stage=stage, fatal_line=i, fatal_time=meta["time"])
                                session["fatal"] += 1
                                detail = None
                                continue
                            detail = dict(**meta, line=i, code=f"0x{code:08X}", address=f"0x{addr:08X}",
                                          stage=stage, context=list(recent), registers=[])
                            if module:
                                detail.update(module=module[1], operation=module[2], target=module[3])
                            if sid:
                                session["faults"] += 1
                                session["fatal"] += int(stage == "FATAL")
                                if stage == "EXCEPTION":
                                    pending[key] = detail
                            exceptions.append(detail)
                            recent.clear()
                            continue
                        if detail and i <= detail["line"] + 4 and line.startswith(("EIP=", "EBX=", "Stack[")):
                            detail["registers"].append(line)
                            continue
                        if line.startswith("[Camera] CAMERA FOV hook installed"):
                            recent.clear()
                        if line.startswith("[RACE START]"):
                            counts["race_markers"] += 1
                        if line.startswith(("[BSR Mod]", "[Camera]", "[RACE START]", "[Diag] session",
                                            "[Lap] ---", "[FreeCam]", "[WATCHDOG]")) or ERROR.search(line):
                            recent.append(f"{i} {line[:240]}")
                    if ERROR.search(line) and name != "bsr_mirror_trace.csv":
                        info["warnings"] += 1
                        tail.append(f"{i} {line[:240]}")
            info["warning_tail"] = list(tail)
            info["changed"] = (st.st_size, st.st_mtime_ns) != (path.stat().st_size, path.stat().st_mtime_ns)
        except OSError as err:
            info["error"] = str(err)
    return dict(files=stats, exceptions=exceptions, counts=dict(counts), latest_markers=signals,
                sessions=list(sessions.values()), histories=histories)


# Only the selected process's structured fields leave PowerShell.
EVENT_QUERY = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
try {
    Get-WinEvent -FilterHashtable @{LogName='Application';Id=1000;StartTime=(Get-Date).AddDays(-DAYS)} |
    Where-Object ProviderName -eq 'Application Error' | ForEach-Object {
        if ($_.Properties[0].Value -eq 'Big Scale Racing.exe') {
            [pscustomobject]@{
                time=$_.TimeCreated.ToString('o')
                record=$_.RecordId
                module=$_.Properties[3].Value
                code=$_.Properties[6].Value
                offset=$_.Properties[7].Value
                pid=$_.Properties[8].Value
            } | ConvertTo-Json -Compress
        }
    }
} catch {
    if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') { throw }
}
"""


def windows(days):
    if not days:
        return {"status": "pominięto", "events": []}
    try:
        proc = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                               EVENT_QUERY.replace("DAYS", str(int(days)))],
                              capture_output=True, timeout=30, encoding="utf-8", errors="replace", check=True)
        return dict(status=f"odczytano, okres {days} dni", events=[json.loads(s) for s in proc.stdout.splitlines() if s])
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        return dict(status=f"błąd odczytu ({type(err).__name__})", events=[])


def correlate(data):
    """Only mark a fault confirmed when Windows independently identifies the same incident."""
    for event in data["windows"]["events"]:
        try:
            at = datetime.fromisoformat(event["time"])
            pid = int(str(event["pid"]), 0)
            code = int(str(event["code"]), 16)
            offset = int(str(event["offset"]), 16)
        except (ValueError, TypeError):
            continue
        candidates = []
        for fault in data["exceptions"]:
            if fault.get("pid") != pid or int(fault["code"], 16) != code or "windows_record" in fault:
                continue
            name, sep, rel = fault.get("module", "").rpartition("+0x")
            if not sep or name.casefold() != str(event["module"]).casefold():
                continue
            try:
                delta = (at - datetime.fromisoformat(fault["time"].replace("Z", "+00:00"))).total_seconds()
                if -2 <= delta <= 120 and int(rel, 16) == offset:
                    candidates.append((abs(delta), fault))
            except (TypeError, ValueError):
                continue
        if candidates:
            fault = min(candidates, key=lambda pair: pair[0])[1]
            fault.update(status="CRASH_CONFIRMED", windows_record=event["record"])


def compare(data):
    # Legacy BSR v1.11 B EXE preferred base. Never apply this to another module.
    mod = Counter((e["code"], e["address"]) for e in data["exceptions"])
    groups = Counter((e["module"], e["code"], e["offset"]) for e in data["windows"]["events"])
    rows = []
    for (module, code, offset), count in groups.items():
        addr = hits = None
        if str(module).lower() == "big scale racing.exe":
            try:
                addr = f"0x{0x400000 + int(str(offset), 16):08X}"
                hits = mod[f"0x{int(str(code), 16):08X}", addr]
            except ValueError:
                pass
        rows.append(dict(module=module, code=code, offset=offset, address=addr, windows=count, mod=hits))
    return rows


def summary(data):
    events = data["windows"]
    entries = data["exceptions"]
    marks = data["latest_markers"]
    counts = data["counts"]
    lines = ["# BSR Diagnostics", "", f"Analiza {data['created']}  ", f"Źródło `{data['source']}`", "",
             "## Ostatnie znaczniki gry", "", marks.get("game_start", "Brak początku") + "  ",
             marks.get("game_end", "Brak znacznika końca"), "",
             f"Watchdog zarejestrował {counts.get('hang_reports', 0)} raportów braku odpowiedzi "
             f"i {counts.get('recovered', 0)} powrotów odpowiedzi w całym pliku.", "",
             "## Wyjątki moda", "", f"Wpisy w całym logu debugowania — {len(entries)}. "
             "Kilka wpisów może dotyczyć jednego błędu. Wyjątek mógł zostać obsłużony.", "",
             "| Kod | Adres | Wpisy | Ostatni wiersz |", "|---|---|---:|---:|"]
    groups = {}
    for entry in entries:
        groups.setdefault((entry["code"], entry["address"]), []).append(entry["line"])
    for (code, addr), rows in sorted(groups.items(), key=lambda item: -item[1][-1])[:20]:
        lines.append(f"| {code} | {addr} | {len(rows)} | {rows[-1]} |")
    if entries:
        lines.extend(["", "Ostatni wyjątek i poprzedzające wpisy z bsr_debug.log", "", "~~~",
                      *entries[-1]["context"], f"{entries[-1]['line']} {entries[-1]['code']} {entries[-1]['address']}", "~~~"])
    if data["sessions"]:
        s = data["sessions"][-1]
        faults = [e for e in entries if e.get("sid") == s["sid"]]
        confirmed = sum(e.get("status") == "CRASH_CONFIRMED" for e in faults)
        end = "odnotowano wyjście procesu" if s["exit_seen"] else "brak znacznika wyjścia"
        head = ["## Ostatnia sesja DLL", "", f"{s['build']} · {s['level']} · PID {s['pid']} · {s['sid']}",
                f"{s['first']} – {s['last']} · {end}", "",
                f"Sesje jazdy {s['races']} · wyjątki {s['faults']} · nieobsłużone {s['fatal']} · "
                f"potwierdzone przez Windows {confirmed}",
                f"Raporty braku odpowiedzi {s['hangs']} · powroty odpowiedzi {s['recovered']}", ""]
        for fault in faults[-4:]:
            head.append(f"- {fault['time']} {fault.get('status', fault['stage'])} {fault['code']} "
                        f"{fault.get('module', '?')} {fault.get('operation', '')} {fault.get('target', '')}")
        history = next((h for h in reversed(data["histories"]) if h.get("sid") == s["sid"]), None)
        if history:
            head.extend(["", f"Ostatni bufor {history['reason']} ({len(history['events'])} zdarzeń)", "",
                         "~~~", *[f"{e['time']} {e['message']}" for e in history["events"][-8:]], "~~~"])
        else:
            head.extend(["", "~~~", *s["last_events"], "~~~"])
        lines[4:4] = ["", *head]
    lines.extend(["", "## Windows Application Error 1000", "", events["status"], "",
                  "Powiązanie wymaga zgodności czasu, PID, modułu, kodu i przesunięcia. "
                  "Starsze logi nie pozwalają przypisać zdarzenia do sesji. Brak zdarzenia nie wyklucza awarii.", ""])
    if events["events"]:
        lines.extend([f"Liczba zdarzeń Windows — {len(events['events'])}. Porównanie według kodu i adresu "
                      "przy założeniu bazy EXE 0x00400000. Zakresy czasu mogą być różne.", "",
                      "| Moduł + offset | Kod | Adres EXE | Windows | Wpisy moda |", "|---|---|---|---:|---:|"])
        for row in data["comparison"][:20]:
            lines.append(f"| {row['module']} + {row['offset']} | {row['code']} | {row['address'] or '—'} "
                         f"| {row['windows']} | {row['mod'] if row['mod'] is not None else '—'} |")
        lines.extend(["", "Ostatnie zdarzenia (do 10)", ""])
    for e in events["events"][:10]:
        lines.append(f"- {e['time']} · {e['module']} + {e['offset']} · kod {e['code']} · PID {e['pid']}")
    lines.extend(["", "## Źródła", ""])
    for name, info in data["files"].items():
        if "error" in info:
            lines.append(f"- {name} — {info['error']}")
        else:
            note = " (zmieniony podczas odczytu)" if info["changed"] else ""
            lines.append(f"- {name} — {info['lines']} wierszy, sygnały tekstowe {info['warnings']}{note}")
    if data.get("editor"):
        lines.extend(["", *editor_diag.overview(data["editor"])])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--editor-only", action="store_true", help="Read only editor logs and the last generation")
    parser.add_argument("--windows-days", type=int, default=0, help="Look back 1-365 days, 0 disables Windows events")
    args = parser.parse_args()
    if not 0 <= args.windows_days <= 365 or not args.source.is_dir():
        parser.error("Invalid source or Windows time range")
    root = args.source.resolve()
    editor = editor_diag.read_latest(root)
    data = {} if args.editor_only else scan(root)
    only_editor = args.editor_only or all("error" in info for info in data["files"].values())
    if only_editor and not editor:
        parser.error("No readable logs. Open the editor or generate a track first.")
    now = datetime.now().astimezone()
    data.update(created=now.isoformat(), source=str(root), editor=editor)
    if only_editor:
        markdown = "# BSR Diagnostics · Edytor tras\n\n" + "\n".join(editor_diag.overview(editor)) + "\n"
    else:
        data["windows"] = windows(args.windows_days)
        correlate(data)
        data["comparison"] = compare(data)
        markdown = summary(data)
    out = ROOT / "BSR_Diagnostics" / "reports" / now.strftime("%Y%m%d_%H%M%S_%f")
    out.mkdir(parents=True)
    (out / "report.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "summary.md").write_text(markdown, encoding="utf-8")
    print(out / "summary.md")
    if "windows" in data:
        print(data["windows"]["status"])


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AbletonSpaceDrop v6.5.0 - Erweiterung fuer den 5.1.x-Core (Monkeypatch-Modul, aendert den Core nicht).

Neu in v6.5.0:
- Render-Bereich: erkennt Ausschnitt (Loop-Klammer/ganzer Song/Laenge in Takten) und beschriftet den Verlauf mit echten Taktzahlen; nur Bounces der neuesten Export-Session werden gemischt

Neu in v6.3.0:
- All-Tracks-Bounce-Matrix: erkennt alle Einzelspuren, Gruppen, Returns & Master (bis 64 Dateien, WAV/AIFF/MP3/M4A/FLAC/OGG) in _SpaceDrop/, _SpaceDrop/bounces/, direkt im Projektordner und in direkten Unterordnern neben _SpaceDrop
- Kompakte Stem-Klang-Tabelle im Snapshot & BRIEF.md + Detaildaten in SNAPSHOT_*.json

Neu in v6.2.0:
- Auto-Bounce-Analyse: erkennt WAV/AIFF/MP3-Bounces in _SpaceDrop/ oder im Projektordner und analysiert echten Mix-Klang (LUFS, Peak, Stereo, 6-Band-Vibe, 8-Takt-Dynamik)

Neu in v6.1.0:
- Bugfix Zahlenformat: 8000 Hz / 600 ms / 200 ms werden nicht mehr durch rstrip('0') zu 8 / 6 / 2 verkuerzt
- Clip-Automation-Ziel-IDs werden ueber die Parameter-Map (tmap) in echte Namen aufgeloest
- Kompaktes KI-Briefing (SNAPSHOT_*_BRIEF.md, ~8-15 KB) zusaetzlich zum Voll-Snapshot
- Vollstaendige Projektdatenbank (SNAPSHOT_*.json) inkl. aller MIDI-Noten, Glides, Geraete & Clips

Nutzung: wird von der GUI automatisch geladen (spacedrop_v6.install(core)).
CLI:  python3 spacedrop_v6.py <projekt.als|ordner>      |      python3 spacedrop_v6.py --selftest
"""
import datetime
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import sys
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

V6_VERSION = "6.5.0"
V6_UNITS_PER_ST = 8192.0 / 48.0   # Annahme: +-48 st Pitch-Bend-Bereich (170,667 pro Halbton)
PLUGIN_RANGES = {("echoboy", "feedback"): 1.25}   # (plugin, parameter) -> Faktor roh(0-1) -> Anzeige im Plugin
EQ_MODE_NAMES = {0: "LowCut48", 1: "LowCut12", 2: "LowShelf", 3: "Bell", 4: "Notch", 5: "HighShelf", 6: "HighCut12", 7: "HighCut48"}
V6_NOT_PARSED = ("GroovePool", "TrackDelay", "CrossFadeState", "MonitoringState", "TakeLanes", "Annotation")

core = None
A = M = sf = fnum = lin_to_db = midi_to_note = NOTE_NAMES = None
_LAST = {}
_TMAP = {}


def _bind(c):
    global core, A, M, sf, fnum, lin_to_db, midi_to_note, NOTE_NAMES
    core = c
    A, M, sf, fnum = c.A, c.M, c.sf, c.fnum
    lin_to_db, midi_to_note, NOTE_NAMES = c.lin_to_db, c.midi_to_note, c.NOTE_NAMES


def _f(v, nd=3):
    """Sichere Zahlenformatierung ohne den fnum(v, 0)-rstrip('0')-Bug bei ganzen Zahlen."""
    if v is None:
        return "-"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if nd <= 0:
        return str(int(round(f)))
    if f == int(f) and abs(f) < 1e9:
        return str(int(f))
    return f"{f:.{nd}f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- Geraete
def v6_mpe(dev):
    bits = []
    if str(A(dev, "MpeEnabled", "")).lower() == "true":
        ms = dev.find("MpeSettings")
        if ms is not None:
            bits.append(f"MPE AN (ZoneType {A(ms, 'ZoneType', '?')}, Kanal {A(ms, 'FirstNoteChannel', '?')}-{A(ms, 'LastNoteChannel', '?')} roh)")
        else:
            bits.append("MPE AN")
    if dev.tag == "OriginalSimpler":
        bend = A(dev, "Globals/MpePitchBendRange") or M(dev, "Globals/MpePitchBendRange")
        if bend is not None:
            bits.append(f"MPE-Bend-Range {_f(bend, 0)} st")
    return ", ".join(bits)


def v6_m4l_name(dev):
    for e in dev.iter():
        for v in (e.get("Value"), e.get("Dir"), e.get("Name")):
            if v and re.search(r"\.(amxd|maxpat|maxhelp)\b", v, re.I):
                return os.path.basename(v)
    return None


def v6_simpler(dev):
    g = lambda p: M(dev, p)
    out = []
    F = "Filter/Slot/Value/SimplerFilter/"
    if g(F + "Freq") is not None:
        on = "AN" if str(g("Filter/IsOn")).lower() != "false" else "aus"
        out.append(f"Filter {on}: {_f(g(F + 'Freq'), 0)} Hz, Res {sf(g(F + 'Res')) * 100:.0f} %, Drive {_f(g(F + 'Drive'), 2)}, "
                   f"Key {sf(g(F + 'ModByPitch')) * 100:.0f} %, Vel {sf(g(F + 'ModByVelocity')) * 100:.0f} %, LFO {sf(g(F + 'ModByLfo')) * 100:.0f} %")
        fe = F + "Envelope/"
        out.append(f"Filter-Env {'AN' if str(g(fe + 'IsOn')).lower() != 'false' else 'aus'}: Amount {_f(g(fe + 'Amount'), 1)}, "
                   f"A {_f(g(fe + 'AttackTime'), 1)} ms, D {_f(g(fe + 'DecayTime'), 0)} ms, S {_f(g(fe + 'SustainLevel'), 3)}, R {_f(g(fe + 'ReleaseTime'), 0)} ms")
    V = "VolumeAndPan/"
    if g(V + "Volume") is not None:
        out.append(f"Amp: Volume {_f(g(V + 'Volume'), 1)} dB, Vel->Vol {sf(g(V + 'VolumeVelScale')) * 100:.0f} %, "
                   f"Key->Vol {sf(g(V + 'VolumeKeyScale')) * 100:.0f} %, LFO->Vol {sf(g(V + 'VolumeLfoAmount')) * 100:.0f} %, Pan {_f(g(V + 'Panorama'), 2)}")
        ve = V + "Envelope/"
        if g(ve + "DecayTime") is not None:
            out.append(f"Amp-Env: A {_f(g(ve + 'AttackTime'), 1)} ms, D {_f(g(ve + 'DecayTime'), 0)} ms, "
                       f"S {lin_to_db(g(ve + 'SustainLevel'))}, R {_f(g(ve + 'ReleaseTime'), 0)} ms")
    if g("Pitch/TransposeKey") is not None:
        pe = g("Pitch/Envelope/Slot/Value/SimplerPitchEnvelope/Amount")
        out.append(f"Pitch: Transpose {_f(g('Pitch/TransposeKey'), 0)} st, Fine {_f(g('Pitch/TransposeFine'), 0)} ct, Pitch-Env Amount {_f(pe, 1)}")
    if str(g("Lfo/IsOn")).lower() == "true":
        out.append("Simpler-LFO an")
    return out


def _decorate(d, dev):
    try:
        d["mpe"] = v6_mpe(dev)
        if dev.tag == "OriginalSimpler":
            extra = v6_simpler(dev)
            if extra:
                d["params"] = (d.get("params") or "") + " | " + " | ".join(extra)
        elif dev.tag.startswith("Mx"):
            nm = v6_m4l_name(dev)
            if nm:
                d["name"] = f"Max for Live: {nm}"
        elif dev.tag == "Eq8" and d.get("params"):
            d["params"] = re.sub(r"\[m(\d+)\]", lambda m: f"[m{m.group(1)}:{EQ_MODE_NAMES.get(int(m.group(1)), '?')}]", d["params"])
        if d.get("kind") == "plugin" and d.get("plugin") and d.get("params"):
            for (pl, pn), fac in PLUGIN_RANGES.items():
                if pl == d["plugin"].lower():
                    d["params"] = re.sub(r"(^|, )(" + re.escape(pn) + r")=(-?[\d.]+)(?=,|$)",
                                         lambda m: f"{m.group(1)}{m.group(2)}={m.group(3)} (Plugin zeigt {_f(sf(m.group(3)) * fac)})",
                                         d["params"], flags=re.I)
    except Exception as exc:
        d["mpe"] = d.get("mpe") or ""
        d["params"] = (d.get("params") or "") + f" [v6-Fehler: {exc}]"


# ---------------------------------------------------------------- Noten / Glides
def v6_glides(c, meta):
    byid = {m[4]: m for m in meta if m[4] is not None}
    out = []
    for pl in c.iter("PerNoteEventList"):
        m = byid.get(pl.get("NoteId"))
        if m is None or pl.get("CC") != "-2":
            continue
        pts = sorted((sf(e.get("TimeOffset")), sf(e.get("Value"))) for e in pl.iter("PerNoteEvent"))
        if not pts:
            continue
        delta = pts[-1][1] / V6_UNITS_PER_ST
        peak = max(abs(p[1]) for p in pts) / V6_UNITS_PER_ST
        tgt = m[1] + int(round(delta)) if abs(delta) >= 0.5 else m[1]
        out.append({"nid": m[4], "t": m[0], "key": m[1], "vel": m[2], "dur": m[3], "first": pts[0][0], "last": pts[-1][0],
                    "delta": delta, "peak": peak, "target": tgt, "npts": len(pts)})
    out.sort(key=lambda g: (g["t"], g["key"]))
    return out


def v6_eff_notes(meta, glides):
    gl = {g["nid"]: g for g in glides if abs(g["delta"]) >= 0.5}
    eff = []
    for t, key, vel, dur, nid in meta:
        g = gl.get(nid) if nid is not None else None
        if g:
            if g["first"] > 0.001:
                eff.append((t, key, vel, min(g["first"], dur)))
            if dur > g["last"] + 0.001:
                eff.append((t + g["last"], g["target"], vel, dur - g["last"]))
        else:
            eff.append((t, key, vel, dur))
    eff.sort(key=lambda x: (x[0], x[1]))
    return eff


def _bs(x):
    return f"{int(x // 4) + 1}:{(x % 4) + 1:.2f}"


def v6_glide_text(g):
    if abs(g["delta"]) < 0.5:
        return (f"{midi_to_note(g['key'])}: Pitch-Modulation (Spitze {g['peak']:.2f} st, Ende {g['delta']:+.2f} st, {g['npts']} Punkte), "
                f"Takt:Schlag {_bs(g['t'] + g['first'])} bis {_bs(g['t'] + g['last'])} (relativ zum Clipstart)")
    return (f"{midi_to_note(g['key'])} -> {midi_to_note(g['target'])} ({g['delta']:+.2f} st, {g['npts']} Kurvenpunkte), "
            f"Takt:Schlag {_bs(g['t'] + g['first'])} bis {_bs(g['t'] + g['last'])} (relativ zum Clipstart)")


def v6_clip_extra(c, d):
    vis = d["eb"] - d["sb"]
    lp = d.get("loop")
    d["hidden_beats"] = 0.0
    d["hidden_notes"] = 0
    if lp and lp[0] and (lp[2] - lp[1]) > vis + 0.01:
        d["hidden_beats"] = (lp[2] - lp[1]) - vis
    raw = (d.get("midi") or {}).get("raw") if d.get("type") == "MIDI" else None
    if raw:
        if lp and lp[2] > lp[1]:
            ls_, le_ = lp[1], lp[2]
        else:
            ls_, le_ = 0.0, max(vis, max(n[0] + n[3] for n in raw))
        if not (lp and lp[0] and (lp[2] - lp[1]) <= vis + 0.01):
            d["hidden_notes"] = sum(1 for n in raw if ls_ <= n[0] < le_ and (n[0] - ls_) >= vis - 0.001)
    envs = []
    if c is not None:
        for e in c.iter("ClipEnvelope"):
            pid = A(e, "EnvelopeTarget/PointeeId", "?")
            pts = list(e.iter("FloatEvent"))
            vals = [sf(p.get("Value")) for p in pts if p.get("Value") is not None]
            rng = f"{_f(min(vals), 2)}..{_f(max(vals), 2)}" if vals else ""
            envs.append((pid, len(pts), rng))
    d["env_list"] = envs


# ---------------------------------------------------------------- Alerts / Abschnitte
def v6_augment_alerts(tracks, alerts, scale):
    for i, (sev, msg) in enumerate(list(alerts)):
        if not msg.startswith("Fremdtoene auf ") or "| Glides:" in msg:
            continue
        for t in tracks:
            for c in t["arr"] + t["ses"]:
                if c["type"] != "MIDI":
                    continue
                head = f"Fremdtoene auf {t['name']} (T{c['start']:.0f}-{c['end']:.0f}):"
                gl = [g for g in (c["midi"].get("glides") or []) if abs(g["delta"]) >= 0.5]
                if gl and msg.startswith(head):
                    sfx = " | Glides: " + ", ".join(f"{midi_to_note(g['key'])}->{midi_to_note(g['target'])}" for g in gl[:6])
                    if scale.get("allowed") and all(g["target"] % 12 in scale["allowed"] for g in gl):
                        sfx += " (alle Zieltoene in der Skala)"
                    alerts[i] = (sev, msg + sfx)
    for t in tracks:
        hid = [c for c in t["arr"] if c.get("hidden_beats", 0) > 0.01 or c.get("hidden_notes", 0)]
        if hid:
            nn = sum(c.get("hidden_notes", 0) for c in hid)
            ex = "; ".join(f"T{c['start']:.0f}-{c['end']:.0f}: sichtbar {c['eb'] - c['sb']:g}"
                           + (f" von {c['loop'][2] - c['loop'][1]:g}" if c.get("loop") and c["loop"][0] else "") + " Beats" for c in hid[:3])
            alerts.append(("warn" if nn else "info", f"{t['name']}: {len(hid)} Clip(s) zeigen nur einen Teil des Inhalts ({ex}{'; ...' if len(hid) > 3 else ''}); {nn} Noten liegen hinter dem Clip-Ende und klingen nicht"))
        arr = sorted(t["arr"], key=lambda x: x["sb"])
        for a, b in zip(arr, arr[1:]):
            if b["sb"] < a["eb"] - 0.01:
                alerts.append(("warn", f"{t['name']}: Clips ueberlappen sich bei T{b['start']:.0f} ({a['eb'] - b['sb']:g} Beats)"))


def v6_transport(ls, ret_names):
    L = []
    tr = ls.find("Transport") if ls is not None else None
    if tr is not None:
        on = str(A(tr, "LoopOn", "false")).lower() == "true"
        st, ln = sf(A(tr, "LoopStart")), sf(A(tr, "LoopLength"))
        L.append(f"- Loop-Klammer: {'AN' if on else 'aus'}, Takt {st / 4 + 1:g} bis {(st + ln) / 4 + 1:g} ({ln / 4:g} Takte)"
                 + (" - beim Abspielen springt Live am Ende zurueck!" if on else ""))
        L.append(f"- Punch In/Out: {str(A(tr, 'PunchIn', 'false')).lower()}/{str(A(tr, 'PunchOut', 'false')).lower()}")
    sp = ls.find("SendsPre") if ls is not None else None
    if sp is not None:
        vals = [x.get("Value") for x in sp.iter() if x is not sp and x.get("Value") is not None]
        if vals:
            L.append("- Send-Modus: " + ", ".join(f"{chr(65 + i)} ({ret_names[i] if i < len(ret_names) else '?'}): {'PRE' if str(v).lower() == 'true' else 'POST'}-Fader" for i, v in enumerate(vals)))
    return L


def _resolve_target(pid, ls=None):
    if pid in _TMAP:
        return _TMAP[pid]
    if ls is not None:
        for el in ls.iter():
            if el.tag == "AutomationTarget" and el.get("Id") == str(pid):
                return f"ID {pid}"
    return f"Ziel-ID {pid}"


def v6_sections(tracks, scale, transport, ls=None):
    L = ["## Glides und Per-Note-Expression (v6)",
         "Pitch-Kurven pro Note (PerNoteEventList, CC -2). Ein Halbton entspricht 170,667 Einheiten bei +-48 st Bereich (Annahme). Harmonie-Tabelle und Fremdton-Pruefung nutzen den Zielton nach dem Glide."]
    n = 0
    for t in tracks:
        for c in sorted(t["arr"] + t["ses"], key=lambda x: x["start"]):
            gl = (c.get("midi") or {}).get("glides") if c["type"] == "MIDI" else None
            for g in gl or []:
                n += 1
                ok = ""
                if scale.get("allowed") and abs(g["delta"]) >= 0.5:
                    ok = " | Zielton in Skala: " + ("ja" if g["target"] % 12 in scale["allowed"] else "NEIN")
                L.append(f"- {t['name']} | Clip T{c['start']:.0f}-{c['end']:.0f}: {v6_glide_text(g)}{ok}")
    if not n:
        L.append("- keine Per-Note-Pitch-Kurven gefunden")
    L += ["", "## Clip-Integritaet (v6)"]
    m = 0
    for t in tracks:
        arr = sorted(t["arr"], key=lambda x: x["sb"])
        for c in arr:
            vis = c["eb"] - c["sb"]
            if c.get("hidden_beats", 0) > 0.01 or c.get("hidden_notes", 0):
                m += 1
                lp = c.get("loop")
                L.append(f"- {t['name']} | {c['type']} {c['name']} T{c['start']:.0f}-{c['end']:.0f}: sichtbar {vis:g} Beats"
                         + (f" von {lp[2] - lp[1]:g} Beats Loop-Inhalt" if lp and lp[0] else "") + f"; {c.get('hidden_notes', 0)} Noten liegen hinter dem Clip-Ende und klingen nicht")
            for env_item in c.get("env_list", []):
                m += 1
                pid, npts = env_item[0], env_item[1]
                rng = env_item[2] if len(env_item) > 2 and env_item[2] else ""
                lbl = _resolve_target(pid, ls)
                L.append(f"- {t['name']} | {c['type']} {c['name']} T{c['start']:.0f}: Clip-Automation ({lbl}, {npts} Punkte" + (f", Bereich {rng}" if rng else "") + ")")
        for a, b in zip(arr, arr[1:]):
            if b["sb"] < a["eb"] - 0.01:
                m += 1
                L.append(f"- {t['name']} | Ueberlappung {a['eb'] - b['sb']:g} Beats bei T{b['start']:.0f}")
    if not m:
        L.append("- keine abgeschnittenen Loops, Ueberlappungen oder Clip-Automationen gefunden")
    L.append("")
    if transport:
        L += ["## Transport und Send-Modi (v6)"] + transport + [""]
    return L


def v6_coverage(ls, tracks):
    blind = sorted({d["name"] for t in tracks for d in t["devices"] if d.get("placeholders") and d.get("state_bytes") and not d.get("kv")})
    L = ["## Abdeckung (v6)"]
    found = []
    if ls is not None:
        for tg in V6_NOT_PARSED:
            k = sum(1 for _ in ls.iter(tg))
            if k:
                found.append(f"{tg} (x{k})")
    L.append("- In der .als vorhanden, aber nicht ausgewertet: " + (", ".join(found) if found else "nichts aus der Pruefliste gefunden"))
    L.append("- Plugins mit unlesbarem Zustand (proprietaer/binaer): " + (", ".join(blind) if blind else "keine"))
    L.append("- Plugin-Skalierung (roh 0-1 -> Anzeige) nur fuer: " + ", ".join(f"{a}:{b} x{f:g}" for (a, b), f in PLUGIN_RANGES.items()) + " (Tabelle PLUGIN_RANGES in spacedrop_v6.py erweiterbar)")
    L.append("")
    return L



# ---------------------------------------------------------------- Auto-Bounce-Analyse (v6.3 All-Tracks)
BOUNCE_EXTS = {".wav", ".aif", ".aiff", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".caf"}
_SKIP_DIRS = {"Samples", "Backup", "Ableton Project Info", "archiv", ".git", "__pycache__"}


def _load_audio_any(path):
    """Laedt WAV/AIFF/MP3/M4A/FLAC/OGG/CAF als (sr, stereo_float32) - nutzt afconvert/ffmpeg falls noetig."""
    p = Path(path)
    ext = p.suffix.lower()
    tmp_wav = None
    try:
        target = p
        if ext != ".wav":
            tmp_wav = Path(tempfile.mktemp(suffix=".wav", prefix="asd_bnc_"))
            ok = False
            for cmd in (
                ["afconvert", "-f", "WAVE", "-d", "LEI16", str(p), str(tmp_wav)],
                ["ffmpeg", "-y", "-v", "error", "-i", str(p), "-ac", "2", "-sample_fmt", "s16", str(tmp_wav)],
            ):
                try:
                    r = subprocess.run(cmd, capture_output=True, timeout=60)
                    if r.returncode == 0 and tmp_wav.exists() and tmp_wav.stat().st_size > 44:
                        ok = True
                        break
                except FileNotFoundError:
                    continue
            if not ok:
                return None, None
            target = tmp_wav
        import wave, numpy as np
        with wave.open(str(target), "rb") as w:
            ch, sw, sr, nf = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(min(nf, sr * 600))
        if sw == 2:
            x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif sw == 3:
            b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
            v = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
            v = np.where(v >= 0x800000, v - 0x1000000, v)
            x = v.astype(np.float32) / 8388608.0
        elif sw == 4:
            x = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            return None, None
        if ch >= 2:
            x = x.reshape(-1, ch)[:, :2]
        else:
            x = np.column_stack([x, x])
        return sr, x
    except Exception:
        return None, None
    finally:
        if tmp_wav and tmp_wav.exists():
            try:
                tmp_wav.unlink()
            except OSError:
                pass


def _find_bounces(als_path, out_dir):
    """Findet alle Bounces in _SpaceDrop/, _SpaceDrop/bounces/, im Projektordner und in direkten Unterordnern neben _SpaceDrop."""
    proj = Path(als_path).parent
    od = Path(out_dir)
    search_dirs = [od, od / "bounces", proj]
    # Direkte Unterordner neben _SpaceDrop (z. B. 'bounces/', 'stems/', 'export/') ebenfalls durchsuchen
    if proj.is_dir():
        for sub in sorted(proj.iterdir()):
            if sub.is_dir() and sub != od and sub.name not in _SKIP_DIRS and not sub.name.startswith("."):
                search_dirs.append(sub)
    found = []
    for d in search_dirs:
        if not d.is_dir():
            continue
        for f in d.iterdir():
            if f.is_file() and f.suffix.lower() in BOUNCE_EXTS and not f.name.startswith("."):
                found.append(f)
    if not found:
        return []
    # Deduplizieren nach Dateiname (neueste Version gewinnt)
    found.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    newest = found[0].stat().st_mtime
    found = [f for f in found if newest - f.stat().st_mtime <= 600]
    seen, out = set(), []
    for f in found:
        if f.name not in seen:
            seen.add(f.name)
            out.append(f)
        if len(out) >= 64:
            break
    # Master zuerst, dann alphabetisch (Spur-Reihenfolge 1-..., 2-..., Returns)
    out.sort(key=lambda f: (0 if "master" in f.stem.lower() else 1, f.name.lower()))
    return out


def _analyze_bounce(path, tempo):
    import numpy as np
    sr, x = _load_audio_any(path)
    if sr is None or len(x) < sr // 4:
        return None
    L, R = x[:, 0], x[:, 1]
    mono = 0.5 * (L + R)
    side = 0.5 * (L - R)
    dur = len(mono) / float(sr)
    peak = float(np.max(np.abs(x)))
    rms = float(np.sqrt(np.mean(mono ** 2)))
    peak_db = 20 * math.log10(max(peak, 1e-9))
    rms_db = 20 * math.log10(max(rms, 1e-9))
    crest = peak_db - rms_db
    clipped = int(np.sum(np.abs(x) >= 0.999))
    corr = float(np.corrcoef(L, R)[0, 1]) if np.std(L) > 1e-7 and np.std(R) > 1e-7 else 1.0
    side_db = 20 * math.log10(max(float(np.sqrt(np.mean(side ** 2))), 1e-9)) - rms_db
    nfft = 16384
    step = max(nfft // 2, len(mono) // 48)
    win = np.hanning(nfft)
    acc = np.zeros(nfft // 2 + 1, dtype=np.float64)
    cnt = 0
    for i in range(0, max(1, len(mono) - nfft), step):
        seg = mono[i:i + nfft]
        if len(seg) < nfft:
            break
        acc += np.abs(np.fft.rfft(seg * win)) ** 2
        cnt += 1
    if cnt == 0:
        seg = np.pad(mono[:nfft], (0, max(0, nfft - len(mono))))
        acc = np.abs(np.fft.rfft(seg * win)) ** 2
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    bands_def = [("Sub", 20, 60), ("Bass", 60, 180), ("LowMid", 180, 500),
                 ("Mid", 500, 2000), ("Pres", 2000, 6000), ("Air", 6000, 18000)]
    tot = float(np.sum(acc[(freqs >= 20) & (freqs <= 18000)])) + 1e-12
    bands = {nm: round(100.0 * float(np.sum(acc[(freqs >= lo) & (freqs < hi)])) / tot, 1) for nm, lo, hi in bands_def}
    sec_per_8bars = 8.0 * 4.0 * 60.0 / max(tempo, 40.0)
    secs = []
    n_sec = min(16, int(math.ceil(dur / sec_per_8bars)))
    for si in range(n_sec):
        a, b = int(si * sec_per_8bars * sr), int(min(dur, (si + 1) * sec_per_8bars) * sr)
        if b - a < sr // 4:
            continue
        s_rms = 20 * math.log10(max(float(np.sqrt(np.mean(mono[a:b] ** 2))), 1e-9))
        s_pk = 20 * math.log10(max(float(np.max(np.abs(x[a:b]))), 1e-9))
        secs.append((si, s_rms, s_pk))
    return {"name": path.name, "folder": path.parent.name, "dur": round(dur, 1), "sr": sr, "bars": dur * max(tempo, 40.0) / 240.0,
            "peak_db": round(peak_db, 1), "rms_db": round(rms_db, 1), "crest": round(crest, 1),
            "clipped": clipped, "corr": round(corr, 2), "side_db": round(side_db, 1),
            "bands": bands, "secs": secs}


def _guess_range(bars_len, ls, arr_end):
    """Ermittelt den gerenderten Ausschnitt. Zeitauswahl wird NICHT in der .als gespeichert, Loop-Klammer schon."""
    try:
        tr = ls.find("Transport") if ls is not None else None
        if tr is not None and str(A(tr, "LoopOn", "false")).lower() == "true":
            st, ln = sf(A(tr, "LoopStart")), sf(A(tr, "LoopLength"))
            if abs(ln / 4.0 - bars_len) <= 1.0:
                return st / 4.0 + 1, "Loop-Klammer in der .als"
    except Exception:
        pass
    if arr_end and bars_len >= arr_end - 1.0:
        return 1.0, "ganzer Song"
    return None, ""


def v6_bounce_section(als_path, out_dir, tempo, ls=None, arr_end=None):
    H = ["## Echter Mix-Klang (Auto-Bounce-Matrix, v6.5)"]
    bounces = _find_bounces(als_path, out_dir)
    if not bounces:
        _LAST["bounces"] = []
        return H + [
            "- Keine Audio-Bounces in `_SpaceDrop/`, `_SpaceDrop/bounces/` oder im Projektordner gefunden.",
            "- Tipp: In Ableton `Shift+Cmd+R` -> `All Individual Tracks` (oder `Master`) in `_SpaceDrop/bounces/` oder direkt in den Projektordner exportieren.",
            ""
        ]
    results = []
    for b in bounces:
        info = _analyze_bounce(b, tempo)
        if info:
            results.append(info)
    _LAST["bounces"] = results
    if not results:
        return H + ["- Audio-Dateien gefunden, aber keine konnte dekodiert werden.", ""]
    ref = ([r for r in results if "master" in r["name"].lower()] or results)[0]
    start_bar, src_txt = _guess_range(ref["bars"], ls, arr_end)
    for r in results:
        r["start_bar"] = start_bar
    L = list(H)
    if start_bar is not None:
        L.append(f"- **Gerenderter Ausschnitt:** Takt {start_bar:g} bis {start_bar + ref['bars']:g} ({ref['bars']:.1f} Takte, Quelle: {src_txt}). Alle Taktangaben unten gelten in diesen Taktnummern.")
    else:
        L.append(f"- **Gerenderter Ausschnitt:** ca. {ref['bars']:.1f} Takte lang (Start unbekannt: eine Zeitauswahl in Live wird nicht in der .als gespeichert). Der Verlauf unten zaehlt ab Render-Start (+0). Gilt Tempo konstant {tempo:g} BPM.")
    L.append(f"- **{len(results)} Audio-Bounce(s) erkannt & analysiert** (Master + Einzelspuren/Returns):")
    L.append("")
    L.append("| Datei / Spur | Dauer | Peak dBFS | RMS/LUFS | Crest | Clip | Korr | Side/Mid | Sub | Bass | LowMid | Mid | Pres | Air |")
    L.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for r in results:
        bd = r["bands"]
        L.append(
            f"| `{r['name']}` | {r['dur']:.0f}s | {r['peak_db']:+.1f} | {r['rms_db']:.1f} | {r['crest']:.1f} | {r['clipped']} | "
            f"{r['corr']:+.2f} | {r['side_db']:+.1f} | {bd['Sub']:.0f}% | {bd['Bass']:.0f}% | {bd['LowMid']:.0f}% | "
            f"{bd['Mid']:.0f}% | {bd['Pres']:.0f}% | {bd['Air']:.0f}% |"
        )
    L.append("")
    masters = [r for r in results if "master" in r["name"].lower()] or results[:1]
    for m in masters[:2]:
        if m["secs"]:
            parts = []
            for si, s_rms, s_pk in m["secs"][:12]:
                if start_bar is not None:
                    a, b = start_bar + si * 8, start_bar + (si + 1) * 8
                    parts.append(f"T{a:g}-{b:g}: RMS {s_rms:.1f}/Pk {s_pk:.1f}")
                else:
                    parts.append(f"+{si * 8}-{(si + 1) * 8}: RMS {s_rms:.1f}/Pk {s_pk:.1f}")
            L.append(f"- **8-Takt-Verlauf (`{m['name']}`):** " + " ; ".join(parts))
    L.append("")
    return L


# ---------------------------------------------------------------- Snapshot-Datenbank & Briefing
def v6_model(tracks, alerts, scale, tempo, ts, fhash):
    m = {"version": V6_VERSION, "time": datetime.datetime.now().isoformat(timespec="seconds"), "hash": fhash,
         "tempo": tempo, "ts": ts, "scale": scale["label"], "tracks": [], "alerts": [[s, x] for s, x in alerts]}
    for t in tracks:
        clips = []
        for c in t["arr"] + t["ses"]:
            e = {"scope": c["scope"], "type": c["type"], "name": c["name"], "start": round(c["sb"], 3), "end": round(c["eb"], 3)}
            if c["type"] == "MIDI":
                mm = c["midi"]
                e.update(notes=mm.get("count", 0), sig=hashlib.md5(repr(mm.get("sig")).encode()).hexdigest()[:8],
                         glides=len(mm.get("glides") or []),
                         raw_notes=mm.get("raw") or [],
                         glide_details=mm.get("glides") or [])
            else:
                e.update(file=c.get("file"), warped=c.get("warped"), pitch=c.get("pitch"))
            clips.append(e)
        m["tracks"].append({"name": t["name"], "type": t["type"], "vol": t["vol"], "pan": t["pan"], "group": t["group"],
                            "sends": t["sends"], "in": t["in"], "out": t["out"], "active": t["active"],
                            "devices": [{"name": d["name"], "status": d["status"], "preset": d["preset"], "params": d["params"],
                                         "mpe": d.get("mpe", ""), "depth": d["depth"]} for d in t["devices"]],
                            "clips": clips, "autos": t["autos"]})
    return m


def v6_brief_markdown(md):
    """Erzeugt ein kompaktes KI-Briefing (~8-15 KB) ohne ASCII-Spektrogramme und Einzel-Clip-Listen."""
    keep_sections = (
        "## Aktualitaets-Check", "## Aenderungen seit letztem Snapshot", "## Projekt-Diagnose",
        "## Struktur:", "## Harmonie-Verlauf", "## Glides und Per-Note-Expression",
        "## Clip-Integritaet", "## Transport und Send-Modi", "## Mixer-Matrix",
        "## Echter Mix-Klang", "## Master-Kette", "## Abdeckung"
    )
    out = []
    in_keep = True
    for line in md.splitlines():
        if line.startswith("## "):
            in_keep = any(line.startswith(k) for k in keep_sections)
        if in_keep:
            out.append(line)
    out.append("\n---\n*Kompaktes Briefing (v6.1). Fuer alle Einzel-Noten, Clips und Plugin-Details siehe die zugehoerige SNAPSHOT_*.json oder die volle SNAPSHOT_*.md.*\n")
    return "\n".join(out)


def v6_prev_model(od):
    od = Path(od)
    cands = list(od.glob("SNAPSHOT_*.json")) + (list((od / "archiv").glob("SNAPSHOT_*.json")) if (od / "archiv").is_dir() else [])
    if not cands:
        return None
    try:
        return json.loads(max(cands, key=lambda x: x.stat().st_mtime).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _toks(s):
    return [x.strip() for x in re.split(r" \| |, (?![^()]*\))", s or "") if x.strip()]


def _kv(t):
    m = re.match(r"^([^=:]+)[=:]\s*(.*)$", t)
    return (m.group(1).strip(), m.group(2)) if m else (t, None)


def v6_diff_lines(old, new):
    H = ["## Aenderungen seit letztem Snapshot (v6)"]
    if not old:
        return H + ["- Kein frueherer Snapshot-JSON vorhanden; ab dem naechsten Snapshot wird verglichen.", ""]
    try:
        L = [f"- Vergleich mit Snapshot vom {old.get('time', '?')} (Datei-Hash {old.get('hash', '?')} -> {new.get('hash', '?')})"]
        ot = {(t["type"], t["name"]): t for t in old.get("tracks", [])}
        nt = {(t["type"], t["name"]): t for t in new.get("tracks", [])}
        for k in nt:
            if k not in ot:
                L.append(f"- NEUE Spur: {k[1]} ({k[0]})")
        for k in ot:
            if k not in nt:
                L.append(f"- Spur ENTFERNT: {k[1]} ({k[0]})")
        for k, n in nt.items():
            o = ot.get(k)
            if not o:
                continue
            nm = k[1]
            for fld, lbl in (("vol", "Pegel"), ("pan", "Pan"), ("group", "Gruppe"), ("out", "Out"), ("in", "In"), ("active", "aktiv")):
                if o.get(fld) != n.get(fld):
                    L.append(f"- {nm}: {lbl} {o.get(fld)} -> {n.get(fld)}")
            if o.get("sends") != n.get("sends"):
                L.append(f"- {nm}: Sends {'; '.join(o.get('sends', [])) or '-'} -> {'; '.join(n.get('sends', [])) or '-'}")
            od_, nd_ = {}, {}
            for lst, dd in ((o.get("devices", []), od_), (n.get("devices", []), nd_)):
                cnt = {}
                for d in lst:
                    cnt[d["name"]] = cnt.get(d["name"], 0) + 1
                    dd[(d["name"], cnt[d["name"]])] = d
            for dk, d in nd_.items():
                if dk not in od_:
                    L.append(f"- {nm}: Geraet NEU: {d['name']}")
            for dk, d in od_.items():
                if dk not in nd_:
                    L.append(f"- {nm}: Geraet ENTFERNT: {d['name']}")
            for dk, d in nd_.items():
                d0 = od_.get(dk)
                if not d0:
                    continue
                if d0["status"] != d["status"]:
                    L.append(f"- {nm} / {d['name']}: {d0['status']} -> {d['status']}")
                if d0.get("mpe") != d.get("mpe"):
                    L.append(f"- {nm} / {d['name']}: MPE {d0.get('mpe') or '-'} -> {d.get('mpe') or '-'}")
                if d0["params"] != d["params"]:
                    a = {}
                    for t_ in _toks(d0["params"]):
                        kk, vv = _kv(t_)
                        a[kk] = vv
                    newkeys = {_kv(x)[0] for x in _toks(d["params"])}
                    ch = []
                    for t_ in _toks(d["params"]):
                        kk, vv = _kv(t_)
                        if kk in a and a[kk] != vv:
                            ch.append(f"{kk}: {a[kk]} -> {vv}")
                        elif kk not in a:
                            ch.append(f"{kk}: neu {vv if vv is not None else ''}".strip())
                    gone = [kk for kk in a if kk not in newkeys]
                    if gone:
                        ch.append("weg: " + ", ".join(gone[:4]))
                    if ch:
                        L.append(f"- {nm} / {d['name']}: " + "; ".join(ch[:8]) + (f" (+{len(ch) - 8})" if len(ch) > 8 else ""))
            oc = {(c["scope"], c["type"], c["start"], c["end"], c["name"]): c for c in o.get("clips", [])}
            nc = {(c["scope"], c["type"], c["start"], c["end"], c["name"]): c for c in n.get("clips", [])}
            for ck, c in nc.items():
                if ck not in oc:
                    L.append(f"- {nm}: Clip NEU/verschoben {c['type']} {c['name'] or '-'} T{c['start'] / 4 + 1:g}-{c['end'] / 4 + 1:g}")
                elif oc[ck].get("sig") != c.get("sig") or oc[ck].get("glides") != c.get("glides"):
                    L.append(f"- {nm}: Clip-Inhalt geaendert T{c['start'] / 4 + 1:g}-{c['end'] / 4 + 1:g} (Noten {oc[ck].get('notes')} -> {c.get('notes')}, Glides {oc[ck].get('glides')} -> {c.get('glides')})")
            for ck, c in oc.items():
                if ck not in nc:
                    L.append(f"- {nm}: Clip WEG/verschoben {c['type']} {c['name'] or '-'} T{c['start'] / 4 + 1:g}-{c['end'] / 4 + 1:g}")
            if o.get("autos") != n.get("autos"):
                L.append(f"- {nm}: Automation geaendert ({len(o.get('autos', []))} -> {len(n.get('autos', []))} Kurven)")
        oa = {x[1] for x in old.get("alerts", []) if x[0] == "warn"}
        na = {x[1] for x in new.get("alerts", []) if x[0] == "warn"}
        for x in sorted(na - oa)[:6]:
            L.append(f"- Neue Warnung: {x[:160]}")
        for x in sorted(oa - na)[:6]:
            L.append(f"- Warnung behoben: {x[:160]}")
        if len(L) == 1:
            L.append("- Keine Aenderungen seit dem letzten Snapshot.")
        if len(L) > 80:
            L = L[:79] + [f"- ... {len(L) - 79} weitere Aenderungen (gekuerzt)"]
        return H + L + [""]
    except Exception as exc:
        return H + [f"- Diff-Fehler: {exc}", ""]


# ---------------------------------------------------------------- Wrapper um den Core
def _read_liveset(p):
    try:
        raw = Path(p).read_bytes()
        xml = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        return ET.fromstring(xml).find("LiveSet")
    except Exception:
        return None


def install(c):
    """Haengt die v6-Funktionen in den geladenen Core (ableton_spacedrop_core) ein."""
    if getattr(c, "_v6_installed", False):
        return c
    need = ("midi_clip", "clip_events", "render_track_sim", "parse_devices", "dev_lines", "collect_clips", "build_markdown", "analyze_als")
    missing = [n for n in need if not hasattr(c, n)]
    if missing:
        raise RuntimeError("Core nicht kompatibel, es fehlt: " + ", ".join(missing))
    _bind(c)
    c._v6_installed = True
    c.VERSION = V6_VERSION

    o_midi_clip, o_clip_events, o_render = c.midi_clip, c.clip_events, c.render_track_sim
    o_parse_devices, o_dev_lines, o_collect = c.parse_devices, c.dev_lines, c.collect_clips
    o_build, o_analyze = c.build_markdown, c.analyze_als

    def midi_clip(el, allowed):
        d = o_midi_clip(el, allowed)
        try:
            if d.get("count"):
                meta = []
                for kt in el.iter("KeyTrack"):
                    key = int(sf(A(kt, "MidiKey", 60), 60))
                    for ev in kt.iter("MidiNoteEvent"):
                        if ev.get("IsEnabled", "true") == "false":
                            continue
                        meta.append((sf(ev.get("Time")), key, int(sf(ev.get("Velocity", 100), 100)), sf(ev.get("Duration"), 0.25), ev.get("NoteId")))
                gl = v6_glides(el, meta)
                d["glides"] = gl
                if any(abs(g["delta"]) >= 0.5 for g in gl):
                    eff = v6_eff_notes(meta, gl)
                    d["raw_eff"] = eff
                    hist = [0.0] * 12
                    for _, k, _, dur in eff:
                        hist[k % 12] += max(dur, 0.05)
                    d["hist"] = hist
        except Exception:
            pass
        return d

    def clip_events(cl):
        m = cl.get("midi") or {}
        if m.get("raw_eff"):
            saved = m["raw"]
            m["raw"] = m["raw_eff"]
            try:
                return o_clip_events(cl)
            finally:
                m["raw"] = saved
        return o_clip_events(cl)

    def render_track_sim(t, bs, total_sec, sample_cache, load_sample):
        swapped = []
        for cl in t["arr"] + t["ses"]:
            m = cl.get("midi") or {}
            if m.get("raw_eff"):
                swapped.append((m, m["raw"]))
                m["raw"] = m["raw_eff"]
        try:
            return o_render(t, bs, total_sec, sample_cache, load_sample)
        finally:
            for m, raw in swapped:
                m["raw"] = raw

    def parse_devices(devs_el, tmap, ctx, depth=0):
        out = o_parse_devices(devs_el, tmap, ctx, depth)
        try:
            if isinstance(tmap, dict):
                _TMAP.update(tmap)
            tops = [d for d in out if d["depth"] == depth and d["kind"] != "branch"]
            els = list(devs_el) if devs_el is not None else []
            if len(tops) == len(els):
                for d, dev in zip(tops, els):
                    _decorate(d, dev)
        except Exception:
            pass
        return out

    def dev_lines(devs):
        saved = []
        for d in devs:
            if d.get("mpe") and d.get("kind") != "branch":
                saved.append((d, d["name"]))
                d["name"] = f"{d['name']} | {d['mpe']}"
        try:
            return o_dev_lines(devs)
        finally:
            for d, nm in saved:
                d["name"] = nm

    def collect_clips(tr, ctx, allowed):
        arr, ses = o_collect(tr, ctx, allowed)
        try:
            els = list(tr.findall(".//MainSequencer/Sample/ArrangerAutomation/Events/AudioClip")) + \
                list(tr.findall(".//MainSequencer/ClipTimeable/ArrangerAutomation/Events/MidiClip"))
            for i, d in enumerate(arr):
                v6_clip_extra(els[i] if len(els) == len(arr) else None, d)
            for d in ses:
                v6_clip_extra(None, d)
        except Exception:
            pass
        return arr, ses

    def build_markdown(*args, **kw):
        p, fhash, creator, tempo, ts, scale, scenes, locators, tracks, mdevs, tempo_auto, alerts = args[:12]
        ret_names = args[18] if len(args) > 18 else []
        try:
            v6_augment_alerts(tracks, alerts, scale)
        except Exception:
            pass
        md = o_build(*args, **kw)
        try:
            od = c.out_dir_for(p)
            model = v6_model(tracks, alerts, scale, tempo, ts, fhash)
            diff = v6_diff_lines(v6_prev_model(od), model)
            ls = _read_liveset(p)
            arr_end = max([c["eb"] for t in tracks for c in t["arr"]] or [0]) / 4.0
            secs = v6_sections(tracks, scale, v6_transport(ls, ret_names), ls=ls) + v6_bounce_section(p, od, tempo, ls=ls, arr_end=arr_end)
            cov = v6_coverage(ls, tracks)
            _LAST["model"] = model
            md = md.replace("## Projekt-Diagnose", "\n".join(diff) + "\n## Projekt-Diagnose", 1) if "## Projekt-Diagnose" in md else \
                md.replace("## Struktur: Arrangement-Energie", "\n".join(diff) + "\n## Struktur: Arrangement-Energie", 1)
            md = md.replace("## Mixer-Matrix", "\n".join(secs) + "\n## Mixer-Matrix", 1)
            md = md.replace("## Lese-Hinweise fuer die KI", "\n".join(cov) + "\n## Lese-Hinweise fuer die KI", 1)
            md += ("- v6.1: Harmonie-Tabelle, Skalen-Passung und SIM nutzen bei Per-Note-Glides den Zielton nach dem Glide; die Kurven stehen im Abschnitt Glides. "
                   "Plugin-Reglerwerte sind roh (0-1), ausser wenn 'Plugin zeigt' dabeisteht.\n")
            _LAST["brief"] = v6_brief_markdown(md)
        except Exception as exc:
            md += f"\n- v6-Zusatzabschnitte konnten nicht erzeugt werden: {exc}\n"
        return md

    def analyze_als(als_path, progress_cb=None):
        c._v6_last_als = str(als_path)
        _LAST.clear()
        _TMAP.clear()
        res = o_analyze(als_path, progress_cb)
        try:
            out = Path(res["out_md"])
            model = _LAST.get("model")
            brief = _LAST.get("brief")
            if model is not None:
                od = out.parent
                arch = od / "archiv"
                for pat in ("SNAPSHOT_*.json", "SNAPSHOT_*_BRIEF.md"):
                    for old in od.glob(pat):
                        arch.mkdir(exist_ok=True)
                        shutil.move(str(old), str(arch / old.name))
                model["bounces"] = _LAST.get("bounces", [])
                out.with_suffix(".json").write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
                if brief:
                    out.with_name(out.stem + "_BRIEF.md").write_text(brief, encoding="utf-8")
        except Exception:
            pass
        return res

    for name, fn in (("midi_clip", midi_clip), ("clip_events", clip_events), ("render_track_sim", render_track_sim),
                     ("parse_devices", parse_devices), ("dev_lines", dev_lines), ("collect_clips", collect_clips),
                     ("build_markdown", build_markdown), ("analyze_als", analyze_als), ("analyze_als_to_markdown", analyze_als)):
        setattr(c, name, fn)
    return c


# ---------------------------------------------------------------- Selbsttest / CLI
def _selftest():
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    import ableton_spacedrop_core as c
    install(c)
    tmp = Path(tempfile.mkdtemp(prefix="asd_v6_selftest_"))
    proj = tmp / "Test Project"
    proj.mkdir(parents=True)
    ev = lambda nid, t, d: f'<MidiNoteEvent Time="{t}" Duration="{d}" Velocity="100" IsEnabled="true" NoteId="{nid}"/>'
    kt = lambda key, e: f'<KeyTrack><Notes>{e}</Notes><MidiKey Value="{key}"/></KeyTrack>'
    pn = lambda nid, a, b, v: (f'<PerNoteEventList Id="{nid}" NoteId="{nid}" CC="-2"><Events><PerNoteEvent TimeOffset="{a}" Value="0"/>'
                               f'<PerNoteEvent TimeOffset="{b}" Value="{v}"/></Events></PerNoteEventList>')
    chop = (f'<MidiClip><CurrentStart Value="0"/><CurrentEnd Value="44"/><Name Value=""/><Loop><LoopStart Value="0"/><LoopEnd Value="44"/><StartRelative Value="0"/><LoopOn Value="false"/></Loop>'
            f'<Notes><KeyTracks>{kt(84, ev(1, 0, 40))}{kt(91, ev(2, 0, 40))}{kt(96, ev(3, 0, 40))}</KeyTracks>'
            f'<PerNoteEventStore><EventLists>{pn(1, 28.04, 32, 170.666672)}{pn(2, 28.06, 32, 170.666672)}{pn(3, 28.04, 32, -170.666672)}</EventLists></PerNoteEventStore></Notes></MidiClip>')
    chords = (f'<MidiClip><CurrentStart Value="44"/><CurrentEnd Value="68"/><Name Value=""/><Loop><LoopStart Value="0"/><LoopEnd Value="32"/><StartRelative Value="0"/><LoopOn Value="true"/></Loop>'
              f'<Envelopes><Envelopes><ClipEnvelope><EnvelopeTarget><PointeeId Value="777"/></EnvelopeTarget><Automation><Events><FloatEvent Time="0" Value="0.2"/><FloatEvent Time="4" Value="0.8"/></Events></Automation></ClipEnvelope></Envelopes></Envelopes>'
              f'<Notes><KeyTracks>{kt(85, ev(4, 0, 8))}{kt(92, ev(5, 0, 8))}{kt(95, ev(6, 0, 8))}{kt(85, ev(7, 24, 8))}</KeyTracks></Notes></MidiClip>')
    simp = ('<OriginalSimpler><On><Manual Value="true"/></On><Globals><MpePitchBendRange Value="48"/></Globals>'
            '<Filter><IsOn><Manual Value="true"/></IsOn><Slot><Value><SimplerFilter><Freq><Manual Value="8000"/></Freq><Res><Manual Value="0.15"/></Res></SimplerFilter></Value></Slot></Filter>'
            '<VolumeAndPan><Volume><Manual Value="-3.4"/></Volume><Envelope><DecayTime><Manual Value="200"/></DecayTime><SustainLevel><Manual Value="0.000326"/></SustainLevel></Envelope></VolumeAndPan>'
            '<Player><Reverse><Manual Value="false"/></Reverse></Player></OriginalSimpler>')
    mx = '<MxDeviceMidiEffect><On><Manual Value="true"/></On><MxPatchRef><FileRef><Path Value="/x/Producer_Pal.amxd"/></FileRef></MxPatchRef></MxDeviceMidiEffect>'
    eq = ('<Eq8><On><Manual Value="true"/></On><Bands.0><ParameterA><IsOn><Manual Value="true"/></IsOn><Freq><Manual Value="186"/></Freq><Gain><Manual Value="-15"/></Gain>'
          '<Q><Manual Value="0.71"/></Q><Mode><Manual Value="2"/></Mode></ParameterA></Bands.0></Eq8>')
    omni = ('<PluginDevice><On><Manual Value="true"/></On><MpeEnabled Value="true"/><MpeSettings><ZoneType Value="2"/><FirstNoteChannel Value="0"/><LastNoteChannel Value="7"/></MpeSettings>'
            '<PluginDesc><Vst3PluginInfo><Name Value="Omnisphere"/></Vst3PluginInfo></PluginDesc><ParameterList>'
            '<PluginFloatParameter><ParameterName Value="Cutoff"/><ParameterValue><Manual Value="0.5"/><AutomationTarget Id="777"/></ParameterValue></PluginFloatParameter>'
            '</ParameterList></PluginDevice>')
    echo = ('<PluginDevice><On><Manual Value="true"/></On><PluginDesc><Vst3PluginInfo><Name Value="EchoBoy"/></Vst3PluginInfo></PluginDesc><ParameterList>'
            '<PluginFloatParameter><ParameterName Value="Feedback"/><ParameterValue><Manual Value="0.224"/></ParameterValue></PluginFloatParameter>'
            '<PluginFloatParameter><ParameterName Value="Mix"/><ParameterValue><Manual Value="1"/></ParameterValue></PluginFloatParameter></ParameterList></PluginDevice>')
    mixr = lambda s: (f'<Mixer><Speaker><Manual Value="true"/></Speaker><Volume><Manual Value="1"/></Volume><Pan><Manual Value="0"/></Pan><Sends>{s}</Sends></Mixer>')
    send = '<TrackSendHolder><Send><Manual Value="0.4"/></Send></TrackSendHolder>'
    xml = f"""<?xml version="1.0"?><Ableton Creator="Ableton Live 12.4.5"><LiveSet>
<ScaleInformation><Root Value="8"/><Name Value="1"/></ScaleInformation>
<Transport><LoopOn Value="true"/><LoopStart Value="96"/><LoopLength Value="32"/><PunchIn Value="false"/><PunchOut Value="false"/></Transport>
<SendsPre><SendPreBool Value="false"/></SendsPre>
<Tracks>
<MidiTrack Id="1"><Name><EffectiveName Value="OUTRO CHOP"/></Name><DeviceChain>{mixr(send)}<DeviceChain><Devices>{omni}</Devices></DeviceChain></DeviceChain>
<MainSequencer><ClipTimeable><ArrangerAutomation><Events>{chop}{chords}</Events></ArrangerAutomation></ClipTimeable></MainSequencer></MidiTrack>
<MidiTrack Id="2"><Name><EffectiveName Value="PLUCK"/></Name><DeviceChain>{mixr('')}<DeviceChain><Devices>{mx}{simp}{eq}</Devices></DeviceChain></DeviceChain></MidiTrack>
<ReturnTrack Id="3"><Name><EffectiveName Value="C-EchoBoy"/></Name><DeviceChain>{mixr('')}<DeviceChain><Devices>{echo}</Devices></DeviceChain></DeviceChain></ReturnTrack>
</Tracks></LiveSet></Ableton>"""
    als = proj / "Test.als"
    with gzip.open(als, "wb") as f:
        f.write(xml.encode("utf-8"))
    import numpy as np, wave as _w
    _bd = c.out_dir_for(als); _bd.mkdir(parents=True, exist_ok=True)
    _t = np.arange(44100 * 16) / 44100.0
    _sig = (0.3 * np.sin(2 * np.pi * 110 * _t) + 0.1 * np.sin(2 * np.pi * 880 * _t))
    for _bp in (_bd / "Test Master.wav", proj / "1-MELODY.wav"):
        with _w.open(str(_bp), "wb") as _wf:
            _wf.setnchannels(2); _wf.setsampwidth(2); _wf.setframerate(44100)
            _wf.writeframes((np.column_stack([_sig, _sig * 0.9]) * 32767).astype(np.int16).tobytes())
    res = c.analyze_als(str(als))
    md = Path(res["out_md"]).read_text(encoding="utf-8")
    with gzip.open(als, "wb") as f:
        f.write(xml.replace('<Send><Manual Value="0.4"/>', '<Send><Manual Value="0.25"/>', 1).encode("utf-8"))
    res2 = c.analyze_als(str(als))
    md2 = Path(res2["out_md"]).read_text(encoding="utf-8")
    checks = {
        "version": c.VERSION == V6_VERSION and "AbletonSpaceDrop v6.5.0" in md,
        "glide_c5": "C5 -> C#5 (+1.00 st" in md, "glide_c6": "C6 -> B5 (-1.00 st" in md,
        "mpe": "MPE AN (ZoneType 2, Kanal 0-7 roh)" in md,
        "simpler_8000": "Filter AN: 8000 Hz, Res 15 %" in md and "D 200 ms" in md and "S -69.7 dB" in md,
        "clip_auto_name": "Clip-Automation (Omnisphere:Cutoff, 2 Punkte, Bereich 0.2..0.8)" in md,
        "bend": "MPE-Bend-Range 48 st" in md, "m4l": "Max for Live: Producer_Pal.amxd" in md,
        "eqmode": "B1[m2:LowShelf]" in md, "echo": "Feedback=0.224 (Plugin zeigt 0.28)" in md,
        "hidden": "zeigen nur einen Teil" in md, "transport": "Loop-Klammer: AN, Takt 25 bis 33" in md,
        "harm_eff": any(("C#" in l and "G#" in l and "B" in l) for l in md.splitlines() if l.startswith("| T9-")),
        "diff0": "Kein frueherer Snapshot-JSON" in md, "diff1": "Sends A:" in md2 and "Aenderungen seit letztem Snapshot" in md2,
        "json": any(Path(res2["out_dir"]).glob("SNAPSHOT_*.json")),
        "brief": any(Path(res2["out_dir"]).glob("SNAPSHOT_*_BRIEF.md")),
        "bounce": "`Test Master.wav`" in md and "`1-MELODY.wav`" in md and "2 Audio-Bounce(s) erkannt" in md and "Takt 25 bis 33" in md,
        "cov": "Abdeckung (v6)" in md,
    }
    shutil.rmtree(tmp, ignore_errors=True)
    return checks, md


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        checks, md = _selftest()
        bad = [k for k, v in checks.items() if not v]
        print("V6 SELFTEST", "OK" if not bad else f"FEHLER: {bad}", f"({len(md) / 1024:.1f} KB)")
        sys.exit(0 if not bad else 1)
    if len(sys.argv) > 1:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import ableton_spacedrop_core as c
        install(c)
        f = c.find_als(sys.argv[1])
        if not f:
            print("Keine .als gefunden")
            sys.exit(1)
        print(c.analyze_als(f)["out_md"])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()

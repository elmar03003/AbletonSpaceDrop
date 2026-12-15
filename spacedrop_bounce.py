#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AbletonSpaceDrop v6.6 - robuste Bounce-Analyse (Erweiterung zu spacedrop_v6.py).

- Dekodierung: eigener WAV-Leser (PCM 8/16/24/32 Bit, Float 32/64, WAVE_FORMAT_EXTENSIBLE) plus afconvert/ffmpeg-Fallback
- Render-Bereich: Live nutzt die Loop-Klammer NICHT fuer den Export (nur eine markierte Zeitauswahl). Wurde der ganze Song
  gerendert, schneidet die Analyse (im Speicher, Dateien bleiben unveraendert) den Bereich der Loop-Klammer aus.
- Export-Pruefung: Format, Bit-Tiefe, Samplerate, Mono/Stereo, verlustbehaftet, Einzelspuren vs. nur Main
- Erkennt Live-12-Namen 'Main' genauso wie 'Master'
Aktivierung: spacedrop_bounce.install(spacedrop_v6)    Selbsttest: python3 spacedrop_bounce.py --selftest
"""
import gzip
import math
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

BOUNCE_EXTS = {".wav", ".aif", ".aiff", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".caf"}
LOSSY_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".opus"}
SKIP_DIRS = {"Samples", "Backup", "Ableton Project Info", "archiv", ".git", "__pycache__"}
MAIN_WORDS = ("master", "main")
MAX_SECONDS = 900


def is_main(name):
    n = name.lower()
    return any(w in n for w in MAIN_WORDS)


def _decode_pcm(raw, tag, bits, nch):
    import numpy as np
    if tag == 1 and bits == 8:
        a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
    elif tag == 1 and bits == 16:
        a = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
    elif tag == 1 and bits == 24:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        v = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        v = np.where(v >= 0x800000, v - 0x1000000, v)
        a = v.astype(np.float32) / 8388608.0
    elif tag == 1 and bits == 32:
        a = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648.0
    elif tag == 3 and bits == 32:
        a = np.frombuffer(raw, "<f4").astype(np.float32)
    elif tag == 3 and bits == 64:
        a = np.frombuffer(raw, "<f8").astype(np.float32)
    else:
        return None
    return a.reshape(-1, nch)


def read_wav(path, max_sec=MAX_SECONDS):
    """Liest WAV/RF64 (PCM und Float). Gibt (sr, stereo_float32, info) oder (None, None, None)."""
    import numpy as np
    try:
        with open(path, "rb") as f:
            hdr = f.read(12)
            if len(hdr) < 12 or hdr[:4] not in (b"RIFF", b"RF64") or hdr[8:12] != b"WAVE":
                return None, None, None
            fmt = None
            raw = None
            while True:
                ch = f.read(8)
                if len(ch) < 8:
                    break
                cid, size = ch[:4], struct.unpack("<I", ch[4:])[0]
                if cid == b"fmt ":
                    b = f.read(size + (size & 1))
                    tag, nch, sr, _, _, bits = struct.unpack("<HHIIHH", b[:16])
                    if tag == 0xFFFE and size >= 26:
                        tag = struct.unpack("<H", b[24:26])[0]
                    fmt = (tag, nch, sr, bits)
                elif cid == b"data":
                    if fmt is None:
                        return None, None, None
                    tag, nch, sr, bits = fmt
                    frame = max(1, nch * (bits // 8))
                    limit = sr * frame * max_sec
                    n = limit if size == 0xFFFFFFFF else min(size, limit)
                    n -= n % frame
                    raw = f.read(n)
                    break
                else:
                    f.seek(size + (size & 1), 1)
            if fmt is None or raw is None:
                return None, None, None
        tag, nch, sr, bits = fmt
        a = _decode_pcm(raw, tag, bits, nch)
        if a is None or len(a) == 0:
            return None, None, None
        x = a[:, :2] if nch >= 2 else np.column_stack([a[:, 0], a[:, 0]])
        return sr, x.astype(np.float32), {"container": "WAV", "bits": bits, "float": tag == 3, "src_channels": nch, "sr": sr}
    except Exception:
        return None, None, None


def load_audio(path):
    """Beliebiges Format -> (sr, stereo_float32, info). Eigener Leser zuerst, dann afconvert/ffmpeg."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".wav":
        sr, x, info = read_wav(p)
        if sr is not None:
            return sr, x, info
    tmp = Path(tempfile.mktemp(suffix=".wav", prefix="asd_bnc_"))
    try:
        for cmd in (["afconvert", "-f", "WAVE", "-d", "LEF32", str(p), str(tmp)],
                    ["ffmpeg", "-y", "-v", "error", "-i", str(p), "-c:a", "pcm_f32le", str(tmp)]):
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=120)
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 44:
                sr, x, info = read_wav(tmp)
                if sr is not None:
                    info = dict(info or {})
                    info.update({"container": ext.lstrip(".").upper(), "bits": None, "lossy": ext in LOSSY_EXTS, "converted": True})
                    return sr, x, info
        return None, None, None
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def find_bounces(als_path, out_dir):
    proj = Path(als_path).parent
    od = Path(out_dir)
    dirs = [od, od / "bounces", proj]
    if proj.is_dir():
        for sub in sorted(proj.iterdir()):
            if sub.is_dir() and sub != od and sub.name not in SKIP_DIRS and not sub.name.startswith("."):
                dirs.append(sub)
    found = []
    for d in dirs:
        if d.is_dir():
            for f in d.iterdir():
                if f.is_file() and f.suffix.lower() in BOUNCE_EXTS and not f.name.startswith("."):
                    found.append(f)
    if not found:
        return []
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
    out.sort(key=lambda f: (0 if is_main(f.stem) else 1, f.name.lower()))
    return out


def decide_range(bars_full, brace, arr_end):
    """brace = (start_beats, length_beats) oder None. Gibt dict(mode, start_bar, bars, src)."""
    full = bool(arr_end) and bars_full >= arr_end - 1.5
    if brace and brace[1] > 0:
        b_start, b_bars = brace[0] / 4.0 + 1.0, brace[1] / 4.0
        if abs(bars_full - b_bars) <= 1.0:
            return {"mode": "as_is", "start_bar": b_start, "src": "Laenge entspricht der Loop-Klammer"}
        if full and b_bars < bars_full - 1.0:
            return {"mode": "crop", "start_bar": b_start, "bars": b_bars, "src": "ganzer Song gerendert, Loop-Klammer ausgeschnitten"}
    if full:
        return {"mode": "full", "start_bar": 1.0, "src": "ganzer Song"}
    return {"mode": "unknown", "start_bar": None, "src": ""}


def analyze(path, tempo, brace=None, arr_end=None):
    import numpy as np
    sr, x, info = load_audio(path)
    if sr is None or len(x) < sr // 4:
        return None
    tempo = max(float(tempo), 40.0)
    bars_full = len(x) / float(sr) * tempo / 240.0
    rng = decide_range(bars_full, brace, arr_end)
    if rng["mode"] == "crop":
        a = int(brace[0] * 60.0 / tempo * sr)
        b = int((brace[0] + brace[1]) * 60.0 / tempo * sr)
        a, b = max(0, min(a, len(x) - 1)), max(1, min(b, len(x)))
        if b - a > sr // 2:
            x = x[a:b]
    L, R = x[:, 0], x[:, 1]
    mono = 0.5 * (L + R)
    side = 0.5 * (L - R)
    dur = len(mono) / float(sr)
    peak = float(np.max(np.abs(x)))
    rms = float(np.sqrt(np.mean(mono ** 2)))
    db = lambda v: 20 * math.log10(max(v, 1e-9))
    peak_db, rms_db = db(peak), db(rms)
    clipped = int(np.sum(np.abs(x) >= 0.999))
    corr = float(np.corrcoef(L, R)[0, 1]) if np.std(L) > 1e-7 and np.std(R) > 1e-7 else 1.0
    side_db = db(float(np.sqrt(np.mean(side ** 2)))) - rms_db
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
        acc = np.abs(np.fft.rfft(np.pad(mono[:nfft], (0, max(0, nfft - len(mono)))) * win)) ** 2
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    tot = float(np.sum(acc[(freqs >= 20) & (freqs <= 18000)])) + 1e-12
    bands = {nm: round(100.0 * float(np.sum(acc[(freqs >= lo) & (freqs < hi)])) / tot, 1)
             for nm, lo, hi in (("Sub", 20, 60), ("Bass", 60, 180), ("LowMid", 180, 500), ("Mid", 500, 2000), ("Pres", 2000, 6000), ("Air", 6000, 18000))}
    sec8 = 8.0 * 4.0 * 60.0 / tempo
    secs = []
    for si in range(min(16, int(math.ceil(dur / sec8)))):
        a, b = int(si * sec8 * sr), int(min(dur, (si + 1) * sec8) * sr)
        if b - a >= sr // 4:
            secs.append((si, db(float(np.sqrt(np.mean(mono[a:b] ** 2)))), db(float(np.max(np.abs(x[a:b]))))))
    return {"name": Path(path).name, "ext": Path(path).suffix.lower(), "folder": Path(path).parent.name, "dur": round(dur, 1), "sr": sr,
            "bars": dur * tempo / 240.0, "full_bars": bars_full, "range": rng, "info": info or {},
            "peak_db": round(peak_db, 1), "rms_db": round(rms_db, 1), "crest": round(peak_db - rms_db, 1), "clipped": clipped,
            "corr": round(corr, 2), "side_db": round(side_db, 1), "bands": bands, "secs": secs}


def export_check(results):
    """Prueft, ob der Live-Export zur Analyse taugt. Gibt Zeilen zurueck."""
    L = []
    fmts = {}
    for r in results:
        inf = r["info"]
        bits = inf.get("bits")
        label = r["ext"].lstrip(".").upper()
        if r["ext"] == ".wav":
            label += f" {'Float ' if inf.get('float') else ''}{bits}-bit"
        label += f", {r['sr'] / 1000:g} kHz, {'Mono' if inf.get('src_channels') == 1 else 'Stereo'}"
        fmts.setdefault(label, 0)
        fmts[label] += 1
    L.append("- **Export-Pruefung:** Format " + "; ".join(f"{k} (x{v})" for k, v in fmts.items()))
    warn = []
    if any(r["ext"] in LOSSY_EXTS for r in results):
        warn.append("verlustbehaftetes Format (MP3/AAC/OGG): Hoehen ueber ca. 16 kHz, Transienten und Stereo-Phase sind nicht exakt. Besser WAV oder AIFF, 24 Bit.")
    if any(r["ext"] == ".wav" and r["info"].get("bits") == 16 for r in results):
        warn.append("16 Bit: Dynamik und Headroom nur eingeschraenkt auswertbar, 24 Bit ist besser.")
    if any(r["info"].get("src_channels") == 1 for r in results):
        warn.append("Mono-Datei erkannt (Convert to Mono in Live aus?). Stereo-Werte sind dann nicht aussagekraeftig.")
    stems = [r for r in results if not is_main(r["name"])]
    if len(results) == 1 and is_main(results[0]["name"]):
        warn.append("Nur die Main-Spur wurde gerendert. In Live im Export-Fenster Rendered Track auf All Individual Tracks stellen, damit jede Spur und jeder Return einzeln analysiert wird.")
    elif not stems:
        warn.append("Keine Einzelspuren gefunden, nur Main/Master-Dateien.")
    durs = sorted({round(r["dur"]) for r in results})
    if len(durs) > 1 and max(durs) - min(durs) > 2:
        warn.append("Die Dateien sind unterschiedlich lang (" + ", ".join(f"{d}s" for d in durs[:5]) + "); vermutlich aus verschiedenen Exporten.")
    for w in warn:
        L.append(f"- **Achtung Export:** {w}")
    if not warn:
        L.append("- Export passt: verlustfrei, Stereo, Einzelspuren vorhanden.")
    return L


def section(v6, als_path, out_dir, tempo, ls=None, arr_end=None):
    H = ["## Echter Mix-Klang (Auto-Bounce-Matrix, v6.6)"]
    files = find_bounces(als_path, out_dir)
    if not files:
        v6._LAST["bounces"] = []
        return H + ["- Keine Audio-Bounces in `_SpaceDrop/`, `_SpaceDrop/bounces/` oder im Projektordner gefunden.",
                    "- Tipp: In Live `Shift+Cmd+R` -> Rendered Track `All Individual Tracks`, WAV, 24 Bit, in den Projektordner exportieren.", ""]
    brace = None
    try:
        tr = ls.find("Transport") if ls is not None else None
        if tr is not None:
            brace = (v6.sf(v6.A(tr, "LoopStart")), v6.sf(v6.A(tr, "LoopLength")))
    except Exception:
        brace = None
    results = []
    for f in files:
        r = analyze(f, tempo, brace, arr_end)
        if r:
            results.append(r)
    v6._LAST["bounces"] = results
    if not results:
        return H + ["- Audio-Dateien gefunden, aber keine liess sich dekodieren (weder eigener WAV-Leser noch afconvert/ffmpeg).", ""]
    ref = ([r for r in results if is_main(r["name"])] or results)[0]
    rng = ref["range"]
    L = list(H)
    if rng["mode"] == "crop":
        L.append(f"- **Analysierter Ausschnitt:** Takt {rng['start_bar']:g} bis {rng['start_bar'] + ref['bars']:g} ({ref['bars']:.1f} Takte) = Loop-Klammer. "
                 f"Live hat den ganzen Song gerendert ({ref['full_bars']:.1f} Takte, Live nutzt die Loop-Klammer nur bei markierter Zeitauswahl); die Analyse schneidet den Bereich im Speicher aus, die Dateien bleiben unveraendert.")
    elif rng["mode"] == "as_is":
        L.append(f"- **Analysierter Ausschnitt:** Takt {rng['start_bar']:g} bis {rng['start_bar'] + ref['bars']:g} ({ref['bars']:.1f} Takte), entspricht der Loop-Klammer.")
    elif rng["mode"] == "full":
        L.append(f"- **Analysierter Ausschnitt:** ganzer Song, Takt 1 bis {1 + ref['bars']:g} ({ref['bars']:.1f} Takte).")
    else:
        L.append(f"- **Analysierter Ausschnitt:** ca. {ref['bars']:.1f} Takte; weder Loop-Klammer noch Songlaenge passen, Startposition unbekannt (Verlauf zaehlt ab +0).")
    L += export_check(results)
    L.append(f"- **{len(results)} Audio-Datei(en) analysiert** (Main + Einzelspuren/Returns), Tempo konstant {tempo:g} BPM angenommen:")
    L += ["", "| Datei / Spur | Dauer | Peak dBFS | RMS/LUFS | Crest | Clip | Korr | Side/Mid | Sub | Bass | LowMid | Mid | Pres | Air |",
          "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for r in results:
        b = r["bands"]
        L.append(f"| `{r['name']}` | {r['dur']:.0f}s | {r['peak_db']:+.1f} | {r['rms_db']:.1f} | {r['crest']:.1f} | {r['clipped']} | {r['corr']:+.2f} | {r['side_db']:+.1f} | "
                 f"{b['Sub']:.0f}% | {b['Bass']:.0f}% | {b['LowMid']:.0f}% | {b['Mid']:.0f}% | {b['Pres']:.0f}% | {b['Air']:.0f}% |")
    L.append("")
    start = rng.get("start_bar")
    for m in ([r for r in results if is_main(r["name"])] or results[:1])[:2]:
        parts = []
        for si, rr, pk in m["secs"][:12]:
            lab = f"T{start + si * 8:g}-{start + (si + 1) * 8:g}" if start is not None else f"+{si * 8}-{(si + 1) * 8}"
            parts.append(f"{lab}: RMS {rr:.1f}/Pk {pk:.1f}")
        if parts:
            L.append(f"- **8-Takt-Verlauf (`{m['name']}`):** " + " ; ".join(parts))
    L.append("")
    return L


def install(v6):
    """Ersetzt die Bounce-Funktionen in spacedrop_v6 (build_markdown ruft sie ueber den Modulnamen auf)."""
    v6._load_audio_any = lambda p: load_audio(p)[:2]
    v6._find_bounces = find_bounces
    v6.v6_bounce_section = lambda als_path, out_dir, tempo, ls=None, arr_end=None: section(v6, als_path, out_dir, tempo, ls, arr_end)
    return v6


def _write_wav(path, x, bits, float_fmt=False):
    import numpy as np
    n, ch = x.shape
    if float_fmt:
        data, tag, bps = x.astype("<f4").tobytes(), 3, 32
    elif bits == 24:
        v = np.clip(np.round(x * 8388607.0), -8388608, 8388607).astype(np.int32)
        b = np.stack([v & 255, (v >> 8) & 255, (v >> 16) & 255], axis=-1).astype(np.uint8)
        data, tag, bps = b.tobytes(), 1, 24
    else:
        data, tag, bps = np.clip(np.round(x * 32767.0), -32768, 32767).astype("<i2").tobytes(), 1, 16
    fmt = struct.pack("<HHIIHH", tag, ch, 44100, 44100 * ch * bps // 8, ch * bps // 8, bps)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(data)) + data)


def _selftest():
    import numpy as np
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    import ableton_spacedrop_core as c
    import spacedrop_v6 as v6
    v6.install(c)
    install(v6)
    ok = {}
    t = np.arange(44100 * 2) / 44100.0
    sig = np.column_stack([0.3 * np.sin(2 * np.pi * 110 * t), 0.2 * np.sin(2 * np.pi * 220 * t)])
    tmp = Path(tempfile.mkdtemp(prefix="asd_bounce_test_"))
    for nm, bits, fl in (("a16", 16, False), ("a24", 24, False), ("a32f", 32, True)):
        _write_wav(tmp / f"{nm}.wav", sig, bits, fl)
        sr, x, info = load_audio(tmp / f"{nm}.wav")
        ok["decode_" + nm] = sr == 44100 and x is not None and abs(float(np.max(np.abs(x))) - 0.3) < 0.01 and info["bits"] == bits and info["float"] == fl
    r = decide_range(16.0, (16.0, 32.0), 16.0)
    ok["range_crop"] = r["mode"] == "crop" and r["start_bar"] == 5.0
    ok["range_asis"] = decide_range(8.0, (16.0, 32.0), 16.0)["mode"] == "as_is"
    ok["range_full"] = decide_range(16.0, None, 16.0)["mode"] == "full"
    ok["range_unknown"] = decide_range(5.0, (16.0, 32.0), 16.0)["mode"] == "unknown"
    ok["is_main"] = is_main("Song Main.wav") and is_main("x Master.wav") and not is_main("1-LEAD.wav")
    fake = lambda nm, ext=".wav", bits=24: {"name": nm, "ext": ext, "sr": 44100, "dur": 30.0, "info": {"bits": bits, "float": False, "src_channels": 2}}
    only_main = "\n".join(export_check([fake("Song Main.wav")]))
    ok["check_only_main"] = "All Individual Tracks" in only_main
    mp3 = "\n".join(export_check([fake("Song Main.mp3", ".mp3", None), fake("1-LEAD.mp3", ".mp3", None)]))
    ok["check_lossy"] = "verlustbehaftet" in mp3
    good = "\n".join(export_check([fake("Song Main.wav"), fake("1-LEAD.wav")]))
    ok["check_good"] = "Export passt" in good
    proj = tmp / "Test Project"
    proj.mkdir()
    mixr = '<Mixer><Speaker><Manual Value="true"/></Speaker><Volume><Manual Value="1"/></Volume><Pan><Manual Value="0"/></Pan><Sends></Sends></Mixer>'
    clip = ('<MidiClip><CurrentStart Value="0"/><CurrentEnd Value="64"/><Name Value=""/><Loop><LoopStart Value="0"/><LoopEnd Value="64"/><StartRelative Value="0"/><LoopOn Value="false"/></Loop>'
            '<Notes><KeyTracks><KeyTrack><Notes><MidiNoteEvent Time="0" Duration="4" Velocity="100" IsEnabled="true" NoteId="1"/></Notes><MidiKey Value="60"/></KeyTrack></KeyTracks></Notes></MidiClip>')
    xml = ('<?xml version="1.0"?><Ableton Creator="Ableton Live 12.4.5"><LiveSet><ScaleInformation><Root Value="0"/><Name Value="1"/></ScaleInformation>'
           '<Transport><LoopOn Value="false"/><LoopStart Value="16"/><LoopLength Value="32"/><PunchIn Value="false"/><PunchOut Value="false"/></Transport><Tracks>'
           f'<MidiTrack Id="1"><Name><EffectiveName Value="LEAD"/></Name><DeviceChain>{mixr}<DeviceChain><Devices></Devices></DeviceChain></DeviceChain>'
           f'<MainSequencer><ClipTimeable><ArrangerAutomation><Events>{clip}</Events></ArrangerAutomation></ClipTimeable></MainSequencer></MidiTrack></Tracks></LiveSet></Ableton>')
    als = proj / "T.als"
    with gzip.open(als, "wb") as f:
        f.write(xml.encode("utf-8"))
    od = c.out_dir_for(als)
    od.mkdir(parents=True, exist_ok=True)
    tl = np.arange(44100 * 32) / 44100.0
    full = np.column_stack([0.3 * np.sin(2 * np.pi * 110 * tl), 0.3 * np.sin(2 * np.pi * 110 * tl)])
    _write_wav(od / "T Main.wav", full, 24)
    _write_wav(od / "1-LEAD.wav", full, 32, True)
    res = c.analyze_als(str(als))
    md = Path(res["out_md"]).read_text(encoding="utf-8")
    ok["section_crop"] = "Takt 5 bis 13" in md and "= Loop-Klammer" in md
    ok["section_main"] = "`T Main.wav`" in md and "`1-LEAD.wav`" in md and "Export passt" in md
    ok["section_label"] = "T5-13:" in md
    shutil.rmtree(tmp, ignore_errors=True)
    return ok


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        ok = _selftest()
        bad = [k for k, v in ok.items() if not v]
        print("BOUNCE SELFTEST", "OK" if not bad else f"FEHLER: {bad}")
        sys.exit(0 if not bad else 1)
    print(__doc__)


if __name__ == "__main__":
    main()

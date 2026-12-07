#!/usr/bin/env python3
"""AbletonSpaceDrop v5 Core - Ableton Live 11/12 .als Deep Analyzer.

Liest Projektstruktur, Mixer, Geraete, Plugin-Zustaende, Automationen, Clips (Arrangement + Session),
und analysiert Audiodateien (Roh-Samples und Freeze-Dateien) direkt von der Festplatte:
Pegel, ~LUFS, Stereo, Spektrum, ASCII-Spektrogramm, Tonart, Tempo.
"""
import datetime
import gzip
import hashlib
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

VERSION = "5.1.7"
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
WARP_MODES = {"0": "Beats", "1": "Tones", "2": "Texture", "3": "Re-Pitch", "4": "Complex", "6": "Complex Pro"}
SCALES = {
    "major": [0, 2, 4, 5, 7, 9, 11], "minor": [0, 2, 3, 5, 7, 8, 10], "dorian": [0, 2, 3, 5, 7, 9, 10],
    "phrygian": [0, 1, 3, 5, 7, 8, 10], "lydian": [0, 2, 4, 6, 7, 9, 11], "mixolydian": [0, 2, 4, 5, 7, 9, 10],
    "locrian": [0, 1, 3, 5, 6, 8, 10], "harmonic minor": [0, 2, 3, 5, 7, 8, 11],
    "melodic minor": [0, 2, 3, 5, 7, 9, 11], "minor pentatonic": [0, 3, 5, 7, 10],
    "major pentatonic": [0, 2, 4, 7, 9], "whole tone": [0, 2, 4, 6, 8, 10], "minor blues": [0, 3, 5, 6, 7, 10],
}
KK_MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KK_MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
AUDIO_EXT = {".wav", ".aif", ".aiff", ".flac", ".mp3", ".m4a", ".ogg", ".caf", ".aifc"}
BAND_EDGES = [20, 45, 90, 180, 355, 710, 1400, 2800, 5600, 11200, 20000]
MAX_ANALYZED_FILES = 80
SIM_SR = 44100
SIM_MAX_SEC = 600
LIVE_SCALE_INDEX = {"0": "major", "1": "minor", "2": "dorian", "3": "mixolydian", "4": "lydian", "5": "phrygian", "6": "locrian"}
MAX_SECONDS = 600
PLACEHOLDER = 0.123
STOCK_NAMES = {
    "Eq8": "EQ Eight", "Compressor2": "Compressor", "GlueCompressor": "Glue Compressor", "AutoFilter": "Auto Filter",
    "AutoFilter2": "Auto Filter", "PingPongDelay": "Echo/PingPong", "Reverb": "Reverb", "Limiter": "Limiter",
    "Saturator": "Saturator", "Gate": "Gate", "MultibandDynamics": "Multiband Dynamics", "StereoGain": "Utility",
    "Chorus2": "Chorus-Ensemble", "Phaser": "Phaser", "Redux2": "Redux", "Roar": "Roar", "Echo": "Echo",
    "OriginalSimpler": "Simpler", "MultiSampler": "Sampler", "InstrumentVector": "Wavetable", "UltraAnalog": "Analog",
    "Drift": "Drift", "Meld": "Meld", "DrumGroupDevice": "Drum Rack", "InstrumentGroupDevice": "Instrument Rack",
    "AudioEffectGroupDevice": "Audio Effect Rack", "MidiEffectGroupDevice": "MIDI Effect Rack",
}


# ---------------------------------------------------------------- helpers
def sf(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def A(el, path, default=None):
    if el is None:
        return default
    n = el.find(path)
    if n is None:
        return default
    return n.get("Value", default)


def M(el, path, default=None):
    return A(el, path + "/Manual", default)


def fnum(v, nd=3):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f) and abs(f) < 1e9:
        return str(int(f))
    return f"{f:.{nd}f}".rstrip("0").rstrip(".")


def lin_to_db(v):
    f = sf(v, 1.0)
    if f <= 0.00001:
        return "-inf dB"
    return f"{20.0 * math.log10(f):+.1f} dB"


def midi_to_note(m):
    return f"{NOTE_NAMES[m % 12]}{(m // 12) - 2}"


def midi_to_hz(m):
    return 440.0 * (2.0 ** ((m - 69) / 12.0))


def db(x, floor=1e-9):
    return 20.0 * math.log10(max(float(x), floor))


# ---------------------------------------------------------------- scale / key
def parse_scale(live_set):
    cands, raws = [], []
    direct = live_set.find("ScaleInformation")
    if direct is not None:
        cands.append(direct)
    for si in live_set.iter("ScaleInformation"):
        if si is not direct:
            cands.append(si)
    chosen = None
    for si in cands:
        d = {ch.tag: ch.get("Value") for ch in si if ch.get("Value") is not None}
        if d and d not in raws and len(raws) < 4:
            raws.append(d)
        if chosen is None:
            root = d.get("Root", d.get("RootNote"))
            name = d.get("Name")
            if root is not None and name is not None:
                chosen = (root, name)
    res = {"label": None, "allowed": None, "source": None, "raw": raws}
    if chosen:
        r = int(sf(chosen[0])) % 12
        key = str(chosen[1]).strip().lower().replace("_", " ")
        key = LIVE_SCALE_INDEX.get(key, key)
        if key in SCALES:
            res.update(label=f"{NOTE_NAMES[r]} {key.title()}",
                       allowed=[(r + iv) % 12 for iv in SCALES[key]], source="Projekt-XML")
        else:
            res.update(label=f"{NOTE_NAMES[r]} (Scale-Name '{chosen[1]}')", source="Projekt-XML")
    return res


def detect_key(hist):
    h = np.asarray(hist, dtype=float)
    if h.sum() <= 0 or np.allclose(h, h[0]):
        return None
    best = None
    for r in range(12):
        for mode, prof in (("Major", KK_MAJ), ("Minor", KK_MIN)):
            c = np.corrcoef(h, np.roll(prof, r))[0, 1]
            if np.isnan(c):
                continue
            if best is None or c > best[0]:
                best = (float(c), r, mode)
    return best


def key_allowed(root, mode):
    return [(root + iv) % 12 for iv in SCALES[mode.lower()]]


# ---------------------------------------------------------------- audio IO
def read_wav(path):
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] not in (b"RIFF", b"RF64") or head[8:12] != b"WAVE":
            return None
        fmt, data = None, None
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            cid, size = hdr[:4], struct.unpack("<I", hdr[4:])[0]
            if cid == b"fmt ":
                fmt = f.read(size)
            elif cid == b"data":
                limit = size if size != 0xFFFFFFFF else None
                data = f.read(limit) if limit is not None else f.read()
                break
            else:
                f.seek(size + (size & 1), 1)
        if fmt is None or data is None:
            return None
    tag, ch, sr = struct.unpack("<HHI", fmt[:8])
    bits = struct.unpack("<H", fmt[14:16])[0]
    if tag == 0xFFFE and len(fmt) >= 26:
        tag = struct.unpack("<H", fmt[24:26])[0]
    ch = max(1, ch)
    if tag == 1:
        if bits == 16:
            a = np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        elif bits == 24:
            n = len(data) // 3
            b = np.frombuffer(data[: n * 3], dtype=np.uint8).reshape(-1, 3).astype(np.int32)
            v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
            v = np.where(v >= (1 << 23), v - (1 << 24), v)
            a = v.astype(np.float32) / float(1 << 23)
        elif bits == 32:
            a = np.frombuffer(data[: len(data) // 4 * 4], dtype="<i4").astype(np.float32) / 2147483648.0
        elif bits == 8:
            a = (np.frombuffer(data, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        else:
            return None
    elif tag == 3:
        if bits == 32:
            a = np.frombuffer(data[: len(data) // 4 * 4], dtype="<f4").astype(np.float32)
        elif bits == 64:
            a = np.frombuffer(data[: len(data) // 8 * 8], dtype="<f8").astype(np.float32)
        else:
            return None
    else:
        return None
    n = len(a) // ch
    return sr, a[: n * ch].reshape(n, ch)


def read_aiff(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:4] != b"FORM" or raw[8:12] != b"AIFF":
        return None
    pos, comm, ssnd = 12, None, None
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], struct.unpack(">I", raw[pos + 4:pos + 8])[0]
        body = raw[pos + 8: pos + 8 + size]
        if cid == b"COMM":
            comm = body
        elif cid == b"SSND":
            ssnd = body
        pos += 8 + size + (size & 1)
    if comm is None or ssnd is None:
        return None
    ch, frames, bits = struct.unpack(">hIh", comm[:8])
    e = comm[8:18]
    expo = ((e[0] & 0x7F) << 8) | e[1]
    mant = int.from_bytes(e[2:10], "big")
    sr = int(round(mant * (2.0 ** (expo - 16383 - 63))))
    off = struct.unpack(">I", ssnd[:4])[0]
    data = ssnd[8 + off:]
    if bits == 16:
        a = np.frombuffer(data[: len(data) // 2 * 2], dtype=">i2").astype(np.float32) / 32768.0
    elif bits == 24:
        n = len(data) // 3
        b = np.frombuffer(data[: n * 3], dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = (b[:, 0] << 16) | (b[:, 1] << 8) | b[:, 2]
        v = np.where(v >= (1 << 23), v - (1 << 24), v)
        a = v.astype(np.float32) / float(1 << 23)
    elif bits == 32:
        a = np.frombuffer(data[: len(data) // 4 * 4], dtype=">i4").astype(np.float32) / 2147483648.0
    else:
        return None
    ch = max(1, ch)
    n = len(a) // ch
    return sr, a[: n * ch].reshape(n, ch)


def load_audio(path):
    """Returns (sr, data[n,ch], note) or (None, None, reason)."""
    try:
        ext = Path(path).suffix.lower()
        res = None
        if ext == ".wav":
            res = read_wav(path)
        elif ext in (".aif", ".aiff"):
            res = read_aiff(path)
        if res is None:
            exe = shutil.which("afconvert")
            if exe:
                tmp = tempfile.mkdtemp(prefix="asd_")
                out = os.path.join(tmp, "x.wav")
                r = subprocess.run([exe, "-f", "WAVE", "-d", "LEI16", str(path), out], capture_output=True, timeout=120)
                if r.returncode == 0 and os.path.exists(out):
                    res = read_wav(out)
                shutil.rmtree(tmp, ignore_errors=True)
            if res is None:
                return None, None, f"Format {ext or '?'} nicht lesbar"
        sr, data = res
        if len(data) > sr * MAX_SECONDS:
            data = data[: sr * MAX_SECONDS]
        return sr, data, ""
    except Exception as exc:
        return None, None, f"Lesefehler: {exc}"


# ---------------------------------------------------------------- audio analysis
def _biquad_mag(b, a, w):
    z = np.exp(-1j * w)
    num = b[0] + b[1] * z + b[2] * z ** 2
    den = a[0] + a[1] * z + a[2] * z ** 2
    return np.abs(num / den)


def k_weight_curve(freqs, sr):
    w = 2 * np.pi * freqs / sr
    g, q, fc = 3.999843853973347, 0.7071752369554196, 1681.9744509555319
    k = math.tan(math.pi * fc / sr)
    vh = 10 ** (g / 20.0)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    b = [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0]
    a = [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    h1 = _biquad_mag(b, a, w)
    q2, fc2 = 0.5003270373253953, 38.13547087613982
    k2 = math.tan(math.pi * fc2 / sr)
    a02 = 1 + k2 / q2 + k2 * k2
    a2 = [1.0, 2 * (k2 * k2 - 1) / a02, (1 - k2 / q2 + k2 * k2) / a02]
    h2 = _biquad_mag([1.0, -2.0, 1.0], a2, w)
    return h1 * h2


def approx_lufs(data, sr):
    total = 0.0
    for c in range(data.shape[1]):
        x = data[:, c].astype(np.float64)
        n = len(x)
        if n < 16:
            continue
        X = np.fft.rfft(x)
        H = k_weight_curve(np.fft.rfftfreq(n, 1.0 / sr), sr)
        p = np.abs(X) ** 2 * H ** 2
        s = p[0] + 2 * p[1:-1].sum() + p[-1] if n % 2 == 0 else p[0] + 2 * p[1:].sum()
        total += s / float(n) ** 2
    if total <= 0:
        return -120.0
    return -0.691 + 10.0 * math.log10(total)


def stft_bands(mono, sr, n=4096):
    if len(mono) < n:
        mono = np.pad(mono, (0, n - len(mono)))
    hop = max(n // 2, len(mono) // 2500)
    nframes = 1 + (len(mono) - n) // hop
    win = np.hanning(n).astype(np.float32)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    masks = [(freqs >= lo) & (freqs < hi) for lo, hi in zip(BAND_EDGES[:-1], BAND_EDGES[1:])]
    P = np.zeros((nframes, len(masks)), dtype=np.float64)
    avg = np.zeros(len(freqs), dtype=np.float64)
    step = 256
    ar = np.arange(n)[None, :]
    for s in range(0, nframes, step):
        idx = np.arange(s, min(s + step, nframes))
        frames = mono[idx[:, None] * hop + ar] * win
        spec = np.abs(np.fft.rfft(frames, axis=1)) ** 2
        avg += spec.sum(0)
        for bi, m in enumerate(masks):
            P[idx, bi] = spec[:, m].sum(1)
    return P, avg / nframes, freqs


def estimate_tempo(mono, sr):
    n, hop = 1024, 512
    if len(mono) < sr * 2:
        return None
    win = np.hanning(n).astype(np.float32)
    nframes = 1 + (len(mono) - n) // hop
    ar = np.arange(n)[None, :]
    prev, flux = None, []
    for s in range(0, nframes, 512):
        idx = np.arange(s, min(s + 512, nframes))
        spec = np.abs(np.fft.rfft(mono[idx[:, None] * hop + ar] * win, axis=1))
        spec = np.log1p(10 * spec)
        if prev is not None:
            spec = np.vstack([prev, spec])
            d = np.maximum(0, np.diff(spec, axis=0)).sum(1)
        else:
            d = np.concatenate([[0.0], np.maximum(0, np.diff(spec, axis=0)).sum(1)])
        prev = spec[-1:]
        flux.append(d)
    x = np.concatenate(flux)
    x = x - x.mean()
    if x.std() < 1e-6:
        return None
    ac = np.fft.irfft(np.abs(np.fft.rfft(x, n=2 * len(x))) ** 2)[: len(x)]
    fr = sr / float(hop)
    lo, hi = int(fr * 60 / 200.0), int(fr * 60 / 60.0)
    if hi >= len(ac) - 1 or lo < 2:
        return None
    lag = lo + int(np.argmax(ac[lo:hi]))
    conf = float(ac[lag] / (ac[0] + 1e-9))
    onsets = float((x > x.std() * 1.5).sum()) / (len(x) / fr)
    return 60.0 * fr / lag, conf, onsets


def analyze_audio(sr, data, cols_max=32):
    n, ch = data.shape
    mono = data.mean(axis=1).astype(np.float32)
    res = {"sr": sr, "ch": ch, "dur": n / float(sr)}
    peak = float(np.max(np.abs(data))) if n else 0.0
    rms = float(np.sqrt(np.mean(data.astype(np.float64) ** 2))) if n else 0.0
    res.update(peak_db=db(peak), rms_db=db(rms), crest=db(peak) - db(rms),
               lufs=approx_lufs(data, sr), clipped=int(np.sum(np.abs(data) >= 0.999)),
               dc=float(np.mean(mono)) if n else 0.0)
    if ch >= 2:
        L, R = data[:, 0].astype(np.float64), data[:, 1].astype(np.float64)
        den = math.sqrt(float(np.sum(L * L) * np.sum(R * R))) + 1e-12
        mid, side = (L + R) / 2, (L - R) / 2
        res["corr"] = float(np.sum(L * R) / den)
        res["side_mid_db"] = db(math.sqrt(float(np.mean(side ** 2)))) - db(math.sqrt(float(np.mean(mid ** 2))) + 1e-12)
        lr = 0.5 * (db(math.sqrt(float(np.mean(L ** 2)))) + db(math.sqrt(float(np.mean(R ** 2)))))
        res["mono_loss"] = db(math.sqrt(float(np.mean(mid ** 2)))) - lr
    P, avg, freqs = stft_bands(mono, sr)
    band_mean = P.mean(0)
    tot = band_mean.sum() + 1e-18
    res["band_pct"] = (100.0 * band_mean / tot).tolist()
    cols = min(cols_max, P.shape[0])
    groups = np.array_split(np.arange(P.shape[0]), cols)
    grid = np.array([10 * np.log10(P[g].mean(0) + 1e-12) for g in groups])
    res["grid"] = grid
    pw = avg[(freqs >= 20) & (freqs <= 20000)]
    fr = freqs[(freqs >= 20) & (freqs <= 20000)]
    ptot = pw.sum() + 1e-18
    res["centroid"] = float((fr * pw).sum() / ptot)
    cum = np.cumsum(pw) / ptot
    res["rolloff"] = float(fr[min(len(fr) - 1, int(np.searchsorted(cum, 0.85)))])
    mask = (freqs >= 30) & (freqs <= 5000)
    res["peak_hz"] = float(freqs[mask][int(np.argmax(avg[mask]))]) if mask.any() else 0.0
    geo = np.exp(np.mean(np.log(pw + 1e-18)))
    res["flatness"] = float(geo / (pw.mean() + 1e-18))
    cmask = (freqs >= 80) & (freqs <= 2000)
    pcs = np.round(12 * np.log2(freqs[cmask] / 440.0) + 69).astype(int) % 12
    chroma = np.zeros(12)
    np.add.at(chroma, pcs, np.sqrt(avg[cmask]))
    res["chroma"] = chroma.tolist()
    k = detect_key(chroma)
    res["key"] = k
    res["tempo"] = estimate_tempo(mono, sr)
    cols2 = 48
    seg = np.array_split(np.arange(len(mono)), min(cols2, max(1, len(mono))))
    res["env"] = [db(math.sqrt(float(np.mean(mono[s].astype(np.float64) ** 2))) if len(s) else 0.0) for s in seg]
    return res


RAMP = " .:-=+*#%@"
BARS = "_.-~=*#"


def render_heatmap(grid):
    top = float(grid.max())
    lines = []
    labels = [f"{lo/1000:g}k" if lo >= 1000 else f"{lo}" for lo in BAND_EDGES[:-1]]
    for bi in range(grid.shape[1] - 1, -1, -1):
        row = ""
        for ci in range(grid.shape[0]):
            lvl = (grid[ci, bi] - (top - 60.0)) / 60.0
            row += RAMP[int(max(0.0, min(0.999, lvl)) * len(RAMP))]
        lines.append(f"{labels[bi]:>6} Hz |{row}|")
    return lines


def render_env(env):
    top = max(env) if env else 0.0
    out = ""
    for v in env:
        lvl = (v - (top - 48.0)) / 48.0
        out += BARS[int(max(0.0, min(0.999, lvl)) * len(BARS))]
    return out


def audio_block(label, name, path, res, project_scale, heat=True):
    L = []
    ch = "stereo" if res["ch"] >= 2 else "mono"
    L.append(f"- **{label}** `{name}` - {res['sr']} Hz, {ch}, {res['dur']:.1f}s")
    if res.get("bar_marks"):
        L.append(f"  - Zeitachse des Spektrogramms (gleiche Zeit pro Spalte, Tempo-Automation beruecksichtigt): {res['bar_marks']}")
    L.append(f"  - Pegel: Peak `{res['peak_db']:.1f} dBFS`, RMS `{res['rms_db']:.1f} dBFS`, Crest `{res['crest']:.1f} dB`, ~LUFS `{res['lufs']:.1f}` (ungated), Clipping-Samples `{res['clipped']}`, DC `{res['dc']:+.4f}`")
    if "corr" in res:
        L.append(f"  - Stereo: Korrelation `{res['corr']:+.2f}`, Side/Mid `{res['side_mid_db']:+.1f} dB`, Mono-Summenverlust `{res['mono_loss']:+.1f} dB`")
    L.append(f"  - Spektrum: Schwerpunkt `{int(res['centroid'])} Hz`, Roll-off 85% `{int(res['rolloff'])} Hz`, Peak `{int(res['peak_hz'])} Hz`, Flatness `{res['flatness']:.3f}`")
    bands = " | ".join(f"{lo/1000:g}k" if lo >= 1000 else str(lo) for lo in BAND_EDGES[:-1])
    pct = " | ".join(f"{p:.0f}%" for p in res["band_pct"])
    L.append(f"  - Energie je Band (Hz ab): `{bands}` -> `{pct}`")
    extra = []
    k = res.get("key")
    chm = np.array(res["chroma"])
    conc = float(chm.max() / (chm.sum() + 1e-12))
    if conc > 0.6:
        extra.append(f"Grundton ~ `{NOTE_NAMES[int(chm.argmax())]}` (Einzelton, keine Tonart ableitbar)")
    elif k and k[0] >= 0.5:
        extra.append(f"Tonart ~ `{NOTE_NAMES[k[1]]} {k[2]}` (r={k[0]:.2f})")
    else:
        extra.append("Tonart: nicht eindeutig (perkussiv/atonal)")
    if res.get("tempo") and not res.get("no_tempo"):
        bpm, conf, ons = res["tempo"]
        extra.append(f"Tempo ~ `{bpm:.0f} BPM` (Konfidenz {conf:.2f}, evtl. x2 oder /2), Onsets `{ons:.1f}/s`")
    L.append("  - " + "; ".join(extra))
    L.append(f"  - Verlauf (Pegel): `{render_env(res['env'])}`")
    if not heat:
        L.append("  - Spektrogramm: siehe SIM-Eintrag dieser Spur (Zeitachse = Projekt)")
        return L
    L.append("  - Spektrogramm (Zeit nach rechts, hohe Frequenzen oben, dunkel=leise, @=laut):")
    L.append("    ```text")
    for ln in render_heatmap(res["grid"]):
        L.append("    " + ln)
    L.append("    ```")
    return L


# ---------------------------------------------------------------- plugin state decoding
STATE_TAGS = ("Buffer", "ProcessorState", "ControllerState")
KV_NOISE = re.compile(r"^(version|encoding|xmlns|pluginVersion|uid|schemaVersion|xml|id|value|val|name|key|param|v)$", re.I)


def _printable_ratio(b):
    if not b:
        return 0.0
    ok = sum(1 for x in b[:4000] if 32 <= x <= 126 or x in (9, 10, 13))
    return ok / float(min(len(b), 4000))


def _kv_from_text(txt, kv, hints):
    for m in re.finditer(r'\b(?:id|name|param|key)="([^"<>]{1,48})"\s+(?:value|val|v)="([^"<>]{0,32})"', txt):
        item = f"{m.group(1)}={m.group(2)}"
        if item not in kv and len(kv) < 70:
            kv.append(item)
    for m in re.finditer(r'"([A-Za-z0-9_ \-\./]{2,40})"\s*:\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|true|false|"[^"\\]{0,40}")', txt):
        item = f"{m.group(1)}={m.group(2).strip(chr(34))}"
        if item not in kv and len(kv) < 70:
            kv.append(item)
    for m in re.finditer(r'\b([A-Za-z][A-Za-z0-9_]{1,24})="([^"<>]{1,36})"', txt):
        if KV_NOISE.match(m.group(1)):
            continue
        item = f"{m.group(1)}={m.group(2)}"
        if item not in kv and len(kv) < 70:
            kv.append(item)
    for s in re.findall(r"[A-Za-z0-9_\-\./ \(\)\[\]#+]{5,64}", txt):
        s = s.strip()
        if re.match(r"^[0-9\.\-\s]+$", s):
            continue
        if re.search(r"\.(wav|aif|aiff|flac|mp3|fxp|fxb|vstpreset|ffp|s2p|serumpreset|nksf)\b", s, re.I) or \
                re.search(r"(preset|patch|program|factory|user bank)", s, re.I):
            if s not in hints and len(hints) < 10:
                hints.append(s)


def decode_state(raws):
    kv, hints, comp, total = [], [], 0, 0
    for raw in raws:
        total += len(raw)
        txt = raw[:3_000_000].decode("latin-1")
        _kv_from_text(txt, kv, hints)
        for magic in (b"\x78\x9c", b"\x78\xda", b"\x78\x01", b"\x1f\x8b"):
            start, tries = 0, 0
            while tries < 24:
                i = raw.find(magic, start)
                if i < 0:
                    break
                tries += 1
                start = i + 2
                try:
                    out = gzip.decompress(raw[i:]) if magic == b"\x1f\x8b" else zlib.decompressobj().decompress(raw[i:], 4_000_000)
                except Exception:
                    continue
                if len(out) > 32 and _printable_ratio(out) > 0.55:
                    comp += 1
                    _kv_from_text(out.decode("latin-1"), kv, hints)
    names = []
    for raw in raws:
        txt = raw[:3_000_000].decode("latin-1")
        for m in re.finditer(r"(?:origPatchName|presetName|PresetName|patchName|Preset Name)[^A-Za-z0-9]{0,10}([ -~]{3,64})", txt):
            v = re.split(r"[\"'<>\\]", m.group(1))[0].strip(" =")
            if len(v) >= 3 and "=" not in v and re.search(r"[A-Za-z0-9]", v) and v not in names and not re.match(r"^(Type|Value|Dictionary)", v) and not re.match(r"^[A-Za-z]+_\d+$", v):
                names.append(v)
        for mk in (b"bplist00", b"<?xml"):
            i = raw.find(mk)
            if i < 0:
                continue
            try:
                import plistlib
                obj = plistlib.loads(raw[i:])
            except Exception:
                continue
            flat = []

            def walk(o, pre="", depth=0):
                if len(flat) >= 40 or depth > 4:
                    return
                if isinstance(o, dict):
                    for k2, v2 in o.items():
                        walk(v2, f"{pre}{k2}.", depth + 1)
                elif isinstance(o, (list, tuple)):
                    for j, v2 in enumerate(o[:8]):
                        walk(v2, f"{pre}{j}.", depth + 1)
                elif isinstance(o, (int, float, bool, str)):
                    flat.append(f"{pre.rstrip('.')}={str(o)[:40]}")
            walk(obj)
            for item in flat:
                if item not in kv and len(kv) < 70:
                    kv.append(item)
            if flat:
                comp += 1
    for item in kv:
        if item.startswith("presetName=") and item.split("=", 1)[1] and item.split("=", 1)[1] not in names:
            names.append(item.split("=", 1)[1])
    return {"bytes": total, "kv": kv, "hints": hints, "compressed": comp, "names": names[:3]}


def state_bytes(dev):
    raws = []
    for el in dev.iter():
        if el.tag in STATE_TAGS and el.text and len(el.text.strip()) > 32:
            try:
                raws.append(bytes.fromhex(re.sub(r"\s+", "", el.text)[:16_000_000]))
            except ValueError:
                continue
    return raws


# ---------------------------------------------------------------- device parsing
SKIP_MANUAL = {"On", "Speaker", "LomId", "LomIdView", "ViewStateFxSlotCount", "ViewStateSessionMixerHeight"}
SKIP_CONTAINERS = {"Branches", "Devices", "DeviceChain", "PluginDesc", "ParameterList", "Preset", "Buffer",
                   "ProcessorState", "ControllerState", "UserName", "SampleRef", "MultiSampleMap", "AutomationTarget",
                   "ModulationTarget", "Pointee", "WarpMarkers", "SideChain", "PresetRef", "LastPresetRef"}


class Ctx:
    def __init__(self, proj):
        self.proj = Path(proj)
        self.plugins = {}
        self.samples = {}
        self._index = None

    def index(self):
        if self._index is None:
            idx, count = {}, 0
            for root, dirs, files in os.walk(self.proj):
                dirs[:] = [d for d in dirs if d not in ("Backup", ".git", "node_modules")]
                for fn in files:
                    if Path(fn).suffix.lower() in AUDIO_EXT:
                        idx.setdefault(fn.lower(), os.path.join(root, fn))
                        count += 1
                if count > 40000:
                    break
            self._index = idx
        return self._index

    def resolve(self, fileref):
        if fileref is None:
            return None, ""
        name = A(fileref, "Name", "") or ""
        cands = []
        p = A(fileref, "Path")
        if p:
            cands.append(Path(p))
        rel = fileref.find("RelativePath")
        if rel is not None:
            rv = rel.get("Value")
            if rv:
                cands.append(self.proj / rv)
            elems = [e.get("Dir") for e in rel.findall("RelativePathElement") if e.get("Dir")]
            if elems or name:
                cands.append(self.proj.joinpath(*elems, name))
        for c in cands:
            try:
                if c.is_file():
                    return str(c), name or c.name
            except OSError:
                pass
        base = os.path.basename(p) if p else name
        hit = self.index().get((base or "").lower())
        return (hit, name or base) if hit else (None, name or base)


def stock_values(el, limit=26):
    out = []

    def rec(node, prefix, depth):
        for ch in node:
            if len(out) >= limit:
                return
            if ch.tag in SKIP_MANUAL:
                continue
            m = ch.find("Manual")
            nm = prefix + ch.tag
            if m is not None and m.get("Value") is not None:
                out.append(f"{nm}={fnum(m.get('Value'), 2)}")
            elif depth < 3 and len(ch) > 0 and ch.tag not in SKIP_CONTAINERS:
                rec(ch, nm + ".", depth + 1)

    rec(el, "", 0)
    return out


def sidechain_of(dev):
    parts = []
    for el in dev.iter():
        if el.tag.startswith("SideChain"):
            on = A(el, "OnOff/Manual")
            for sub in el.iter():
                if sub.tag in ("UpperDisplayString", "LowerDisplayString") and sub.get("Value"):
                    v = sub.get("Value").strip()
                    if v and v not in ("No Output", "Pre FX", "Post FX", "Post Mixer") and v not in parts:
                        parts.append(v)
            if on == "true" and "AN" not in parts:
                parts.insert(0, "AN")
    return " / ".join(parts)


def plugin_names(dev):
    name, fmt, preset = "", "Plugin", ""
    desc = dev.find("PluginDesc")
    if desc is not None:
        for tag, lbl, tags in (("Vst3PluginInfo", "VST3", ("Name", "PlugName", "ProductName")),
                               ("AuPluginInfo", "AU", ("Name", "ComponentName", "Manufacturer")),
                               ("VstPluginInfo", "VST2", ("PlugName", "Name", "FileName"))):
            info = desc.find(f".//{tag}")
            if info is not None:
                fmt = lbl
                for t in tags:
                    v = A(info, t, "")
                    if v and v.strip():
                        name = v.strip()
                        break
                preset = A(info, "PresetName", "") or ""
                if name:
                    break
        if not name:
            for ch in desc.iter():
                if ch.tag in ("Name", "PlugName") and (ch.get("Value") or "").strip():
                    name = ch.get("Value").strip()
                    break
    if not name:
        name = (A(dev, "UserName", "") or "").strip()
    return name or dev.tag, fmt, preset


def parse_devices(devs_el, tmap, ctx, depth=0):
    out = []
    if devs_el is None:
        return out
    for dev in list(devs_el):
        tag = dev.tag
        status = "ON" if str(M(dev, "On", "true")).lower() != "false" else "OFF"
        uname = (A(dev, "UserName", "") or "").strip()
        _on = dev.find("On/AutomationTarget")
        if _on is not None and _on.get("Id"):
            tmap[_on.get("Id")] = f"{STOCK_NAMES.get(tag, tag)}{' (' + uname + ')' if uname else ''}:On(an/aus)"
        d = {"depth": depth, "tag": tag, "status": status, "sidechain": sidechain_of(dev), "preset": "",
             "params": "", "placeholders": [], "kv": [], "hints": [], "state_bytes": 0, "audio": None, "kind": "stock"}
        if tag in ("PluginDevice", "AuPluginDevice"):
            name, fmt, preset = plugin_names(dev)
            d.update(kind="plugin", name=f"{name} [{fmt}]", plugin=name)
            at_on = dev.find("On/AutomationTarget")
            if at_on is not None and at_on.get("Id"):
                tmap[at_on.get("Id")] = f"{name}:On(an/aus)"
            refs = []
            for pr in dev.iter("PresetRef"):
                for sub in pr.iter():
                    if sub.tag in ("Name", "FileName", "Path") and sub.get("Value"):
                        refs.append(os.path.basename(sub.get("Value")))
            d["preset"] = preset or (refs[0] if refs else "")
            plist = dev.find("ParameterList")
            params, ph = [], []
            if plist is not None:
                for p in list(plist):
                    pn = A(p, "ParameterName") or A(p, "Name")
                    node = p.find("ParameterValue")
                    at = node.find("AutomationTarget") if node is not None else None
                    if at is not None and pn:
                        tmap[at.get("Id")] = f"{name}:{pn}"
                    pv = A(p, "ParameterValue/Manual")
                    if pn and pv is not None:
                        if abs(sf(pv, -1) - PLACEHOLDER) < 6e-4:
                            ph.append(pn)
                        else:
                            params.append(f"{pn}={fnum(pv)}")
            d["params"] = ", ".join(params[:60]) + (f" (+{len(params)-60})" if len(params) > 60 else "")
            d["placeholders"] = ph
            raws = state_bytes(dev)
            if raws:
                st = decode_state(raws)
                d.update(kv=st["kv"], hints=st["hints"], state_bytes=st["bytes"])
                if st.get("names") and not d["preset"]:
                    d["preset"] = " / ".join(st["names"]) + " (aus Plugin-Zustand, heuristisch)"
            ctx.plugins[f"{name} [{fmt}]"] = ctx.plugins.get(f"{name} [{fmt}]", 0) + 1
        elif tag in ("AudioEffectGroupDevice", "InstrumentGroupDevice", "DrumGroupDevice", "MidiEffectGroupDevice"):
            macros = []
            for i in range(16):
                mn = A(dev, f"MacroDisplayNames.{i}")
                mc = dev.find(f"MacroControls.{i}")
                if mn and mc is not None and mn != f"Macro {i+1}":
                    at = mc.find("AutomationTarget")
                    if at is not None:
                        tmap[at.get("Id")] = f"Macro:{mn}"
                    macros.append(f"{mn}={fnum(A(mc, 'Manual'), 1)}")
            d.update(kind="rack", name=STOCK_NAMES.get(tag, tag) + (f" ({uname})" if uname else ""), params=", ".join(macros))
            out.append(d)
            branches = dev.find("Branches")
            if branches is not None:
                for br in list(branches):
                    bname = (A(br, "Name/EffectiveName") or A(br, "Name/UserName") or br.tag).strip()
                    label = f"Kette/Pad: {bname}"
                    out.append({"depth": depth + 1, "tag": "Branch", "status": "ON", "sidechain": "", "preset": "",
                                "params": "", "placeholders": [], "kv": [], "hints": [], "state_bytes": 0,
                                "audio": None, "kind": "branch", "name": label})
                    sub = br.find(".//Devices")
                    if sub is not None:
                        out.extend(parse_devices(sub, tmap, ctx, depth + 2))
            continue
        elif tag == "Eq8":
            bands = []
            for i in range(8):
                pA = dev.find(f".//Bands.{i}/ParameterA")
                if pA is None or str(M(pA, "IsOn", "false")).lower() != "true":
                    continue
                mode = fnum(M(pA, "Mode", ""), 0)
                bands.append(f"B{i+1}[m{mode}]:{int(round(sf(M(pA, 'Freq', 0))))}Hz({sf(M(pA, 'Gain', 0)):+.1f}dB,Q{sf(M(pA, 'Q', 0)):.2f})")
            d.update(name="EQ Eight" + (f" ({uname})" if uname else ""), params=", ".join(bands) or "keine aktiven Baender")
        elif tag in ("OriginalSimpler", "MultiSampler"):
            fr = dev.find(".//SampleRef/FileRef")
            path, nm = ctx.resolve(fr) if fr is not None else (None, "")
            if nm:
                ctx.samples[nm] = path
            extra = stock_values(dev.find("Player"), 14) if dev.find("Player") is not None else []
            d.update(name=STOCK_NAMES.get(tag, tag) + (f" ({uname})" if uname else ""),
                     params=(f"Sample: {nm}" if nm else "kein Sample") + (" | " + ", ".join(extra) if extra else ""))
            d["audio"] = path
        else:
            for ch in dev:
                at = ch.find("AutomationTarget")
                if at is not None and at.get("Id"):
                    tmap[at.get("Id")] = f"{STOCK_NAMES.get(tag, tag)}:{ch.tag}"
            vals = stock_values(dev, 26)
            d.update(name=STOCK_NAMES.get(tag, tag) + (f" ({uname})" if uname else ""), params=", ".join(vals))
        out.append(d)
    return out


# ---------------------------------------------------------------- clips

# ---------------------------------------------------------------- Harmonie-Helfer
CHORD_T = [("", (0, 4, 7)), ("m", (0, 3, 7)), ("dim", (0, 3, 6)), ("aug", (0, 4, 8)), ("sus4", (0, 5, 7)), ("sus2", (0, 2, 7)),
           ("7", (0, 4, 7, 10)), ("maj7", (0, 4, 7, 11)), ("m7", (0, 3, 7, 10)), ("m(maj7)", (0, 3, 7, 11)), ("m7b5", (0, 3, 6, 10)),
           ("6", (0, 4, 7, 9)), ("m6", (0, 3, 7, 9)), ("add9", (0, 2, 4, 7)), ("madd9", (0, 2, 3, 7)), ("m9", (0, 2, 3, 7, 10)),
           ("maj9", (0, 2, 4, 7, 11)), ("9", (0, 2, 4, 7, 10))]


def chord_name(keys, bass=None):
    """Akkord-Heuristik aus MIDI-Keys. Gibt '' zurueck, wenn nichts Eindeutiges passt."""
    keys = list(keys)
    pcs = set(k % 12 for k in keys)
    if len(pcs) < 3:
        return ""
    b = (min(keys) if bass is None else bass) % 12
    best = None
    for root in pcs:
        for nm, iv in CHORD_T:
            tpl = set((root + i) % 12 for i in iv)
            match, extra, miss = len(pcs & tpl), len(pcs - tpl), len(tpl - pcs)
            if extra > 1 or match < 3:
                continue
            score = match * 3 - extra * 4 - miss * 2 + (1.5 if root == b else 0) - len(iv) * 0.1
            if best is None or score > best[0]:
                best = (score, root, nm)
    if best is None:
        return ""
    name = NOTE_NAMES[best[1]] + best[2]
    return name + (f"/{NOTE_NAMES[b]}" if b != best[1] else "")


def clip_events(c):
    """Absolute MIDI-Events (Beat, Key, Velocity, Dauer) eines Arrangement-Clips inkl. Loop-Wiederholung."""
    raw = c["midi"].get("raw") or []
    if not raw:
        return []
    lp = c.get("loop")
    clip_len = c["eb"] - c["sb"]
    if lp and lp[2] > lp[1]:
        ls, le = lp[1], lp[2]
    else:
        ls, le = 0.0, max(clip_len, max(n[0] + n[3] for n in raw))
    period = max(le - ls, 0.25)
    reps = int(math.ceil(clip_len / period)) if (lp and lp[0]) else 1
    out = []
    for k in range(max(reps, 1)):
        for n in raw:
            if ls <= n[0] < le:
                tb = c["sb"] + (n[0] - ls) + k * period
                if tb < c["sb"] + clip_len:
                    out.append((tb, n[1], n[2], n[3]))
    return out


def harmony_section(tracks, max_bar):
    ev = []
    for t in tracks:
        if not t["active"] or any(d["tag"] == "DrumGroupDevice" for d in t["devices"]):
            continue
        for c in t["arr"]:
            if c["type"] == "MIDI" and not c["muted"]:
                ev += [(e[0], e[1], e[3], t["name"]) for e in clip_events(c)]
    if not ev:
        return []
    rows = []
    total_bars = int(math.ceil(max_bar - 1))
    for b0 in range(0, total_bars, 2):
        st, en = b0 * 4.0, b0 * 4.0 + 8.0
        wt, low, names = [0.0] * 12, None, set()
        for tb, key, dur, nm in ev:
            ov = min(tb + dur, en) - max(tb, st)
            if ov > 0.05:
                wt[key % 12] += ov
                low = key if low is None or key < low else low
                names.add(nm)
        if sum(wt) == 0:
            continue
        mx = max(wt)
        pcs = [i for i in sorted(range(12), key=lambda i: -wt[i]) if wt[i] >= 0.2 * mx]
        ch = chord_name([60 + i for i in pcs] + ([low] if low is not None else []), bass=low)
        tones = ", ".join(NOTE_NAMES[i] for i in pcs)
        key_ = (tones, ch)
        if rows and rows[-1][0] == key_ and rows[-1][2] == b0 + 1:
            rows[-1][2] = b0 + 3
            rows[-1][3] |= names
        else:
            rows.append([key_, b0 + 1, b0 + 3, set(names)])
    L = ["## Harmonie-Verlauf (aus allen aktiven MIDI-Spuren ohne Drums, 2-Takt-Bloecke, Heuristik)",
         "Toene nach Dauer gewichtet (>=20% des staerksten Tons); Akkordname ist eine Heuristik, Bass = tiefster Ton im Block. Audio-Spuren (Pads/Samples) sind hier NICHT enthalten, siehe deren Tonart-Schaetzung unter Klang-Analyse.",
         "| Takte | Toene | Akkord (Heuristik) | Spuren |", "| :--- | :--- | :--- | :--- |"]
    for (tones, ch), a, b, names in rows:
        nm = ", ".join(sorted(names))
        L.append(f"| T{a}-{b - 1} | {tones} | {ch or '-'} | {nm[:90]} |")
    L.append("")
    return L


def midi_clip(c, allowed):
    notes = []
    for kt in c.iter("KeyTrack"):
        key = int(sf(A(kt, "MidiKey", 60), 60))
        for ev in kt.iter("MidiNoteEvent"):
            if ev.get("IsEnabled", "true") == "false":
                continue
            notes.append((sf(ev.get("Time")), key, int(sf(ev.get("Velocity", 100), 100)), sf(ev.get("Duration"), 0.25)))
    if not notes:
        return {"count": 0, "keys": [], "hist": [0] * 12, "ook": []}
    notes.sort(key=lambda x: (x[0], x[1]))
    ks = [n[1] for n in notes]
    vs = [n[2] for n in notes]
    hist = [0.0] * 12
    for _, k, _, dur in notes:
        hist[k % 12] += max(dur, 0.05)
    pcs = sorted(set(k % 12 for k in ks))
    ook = [NOTE_NAMES[p] for p in pcs if allowed and p not in allowed]
    const_vel = len(set(vs)) == 1
    onsets = sorted(set(round(n[0], 3) for n in notes))
    prev = []
    for ot in onsets[:600]:
        new = [n for n in notes if abs(n[0] - ot) < 0.001]
        sound = [n for n in notes if n[0] <= ot + 0.001 and n[0] + n[3] > ot + 0.01]
        ch_ = chord_name([n[1] for n in sound])
        ns = "+".join(midi_to_note(n[1]) + ("" if const_vel else f"v{n[2]}") for n in new)
        prev.append(f"{int(ot // 4) + 1}:{(ot % 4) + 1:g} {ns}" + (f" [{ch_}]" if ch_ else "") + f" {max(n[3] for n in new):g}b")
    if len(onsets) > 600:
        prev.append(f"... +{len(onsets) - 600} weitere Zeitpunkte")
    env = sum(1 for _ in c.iter("ClipEnvelope"))
    return {"count": len(notes), "keys": ks, "hist": hist, "ook": ook,
            "range": f"{midi_to_note(min(ks))}-{midi_to_note(max(ks))} ({int(midi_to_hz(min(ks)))}-{int(midi_to_hz(max(ks)))} Hz)",
            "pcs": ", ".join(NOTE_NAMES[p] for p in pcs), "vel": f"{min(vs)}/{int(sum(vs) / len(vs))}/{max(vs)}",
            "dur_max": max(n[3] for n in notes), "preview": " | ".join(prev), "sig": tuple((round(n[0], 3), n[1], n[2]) for n in notes),
            "envs": env, "raw": [(n[0], n[1], n[2], n[3]) for n in notes]}


def audio_clip(c, ctx):
    fr = c.find(".//SampleRef/FileRef")
    path, nm = ctx.resolve(fr) if fr is not None else (None, "")
    if nm:
        ctx.samples[nm] = path
    warped = str(A(c, "IsWarped", "false")).lower() == "true"
    wm = WARP_MODES.get(str(A(c, "WarpMode", "0")), "Other")
    pc, pf = int(sf(A(c, "PitchCoarse", 0))), int(sf(A(c, "PitchFine", 0)))
    gain = sf(A(c, "SampleVolume", 1.0), 1.0)
    loop = c.find("Loop")
    loop_s = ""
    if loop is not None:
        loop_s = f"Loop {'AN' if str(A(loop, 'LoopOn', 'false')).lower() == 'true' else 'aus'} {sf(A(loop, 'LoopStart')):.2f}-{sf(A(loop, 'LoopEnd')):.2f}, Offset {sf(A(loop, 'StartRelative')):.2f}"
    wms = c.findall(".//WarpMarkers/WarpMarker")
    seg = ""
    if len(wms) >= 2:
        s1, b1 = sf(wms[0].get("SecTime")), sf(wms[0].get("BeatTime"))
        s2, b2 = sf(wms[1].get("SecTime")), sf(wms[1].get("BeatTime"))
        if s2 > s1:
            seg = f"{(b2 - b1) / (s2 - s1) * 60.0:.2f}"
    fi, fo = sf(A(c, ".//FadeInLength", 0)), sf(A(c, ".//FadeOutLength", 0))
    det = [f"Warp:{'ON' if warped else 'OFF'} ({wm})", f"Pitch {pc:+d}st/{pf:+d}ct"]
    if seg:
        det.append(f"Seg.BPM~{seg} ({len(wms)} Marker)")
    if abs(gain - 1.0) > 0.001:
        det.append(f"Clip-Gain {lin_to_db(gain)}")
    if fi > 0 or fo > 0:
        det.append(f"Fades in {fi:.3f}/out {fo:.3f}")
    if loop_s:
        det.append(loop_s)
    envs = sum(1 for _ in c.iter("ClipEnvelope"))
    if envs:
        det.append(f"{envs} Clip-Envelope")
    return {"file": nm, "path": path, "pitch": pc, "pitch_fine": pf, "warped": warped, "gain": gain,
            "loop_on": bool(loop is not None and str(A(loop, "LoopOn", "false")).lower() == "true"),
            "details": ", ".join(det)}


def collect_clips(tr, ctx, allowed):
    arr, ses = [], []

    def one(c, scope, slot=None):
        s = sf(A(c, "CurrentStart", 0)) / 4.0 + 1.0
        e = sf(A(c, "CurrentEnd", 0)) / 4.0 + 1.0
        lp = c.find("Loop")
        d = {"scope": scope, "slot": slot, "start": s, "end": e,
             "sb": sf(A(c, "CurrentStart", 0)), "eb": sf(A(c, "CurrentEnd", 0)),
             "loop": ((str(A(lp, "LoopOn", "false")).lower() == "true"), sf(A(lp, "LoopStart", 0)), sf(A(lp, "LoopEnd", 0))) if lp is not None else None, "name": (A(c, "Name", "") or "").strip() or "Clip",
             "muted": str(A(c, "Disabled", "false")).lower() == "true"}
        cs = c.find("ScaleInformation")
        if cs is not None:
            d["clip_scale"] = {x.tag: x.get("Value") for x in cs if x.get("Value") is not None}
        if c.tag == "AudioClip":
            d.update(type="Audio", **audio_clip(c, ctx))
        else:
            d.update(type="MIDI", midi=midi_clip(c, allowed))
        return d

    for path in (".//MainSequencer/Sample/ArrangerAutomation/Events/AudioClip",
                 ".//MainSequencer/ClipTimeable/ArrangerAutomation/Events/MidiClip"):
        for c in tr.findall(path):
            arr.append(one(c, "arr"))
    for csl in tr.iter("ClipSlotList"):
        for i, slot in enumerate(csl.findall("ClipSlot")):
            for c in list(slot.iter("AudioClip")) + list(slot.iter("MidiClip")):
                ses.append(one(c, "ses", i))
    return arr, ses


def frozen_files(tr, ctx):
    out = []
    fs = tr.find("FreezeSequencer")
    if fs is not None:
        for fr in fs.iter("FileRef"):
            p, nm = ctx.resolve(fr)
            if p and p not in out:
                out.append(p)
    return out


def automations(tr, tmap):
    res = []
    for el in tr.iter():
        if el.tag in ("PluginFloatParameter", "Send", "Volume", "Pan", "Tempo") or el.find("AutomationTarget") is not None:
            at = el.find("AutomationTarget")
            if at is not None and at.get("Id") and at.get("Id") not in tmap:
                tmap[at.get("Id")] = el.tag
    for env in tr.iter("AutomationEnvelope"):
        tid = A(env, "EnvelopeTarget/PointeeId")
        pts, init = [], None
        for ev in env.iter():
            if ev.tag in ("FloatEvent", "BoolEvent", "EnumEvent"):
                t = sf(ev.get("Time"), 0.0)
                raw = ev.get("Value", "0")
                v = 1.0 if raw == "true" else 0.0 if raw == "false" else sf(raw)
                if t < 0:
                    init = v
                else:
                    pts.append((t / 4.0 + 1.0, v))
        if not pts and init is None:
            continue
        pts.sort()
        vals = [p[1] for p in pts] or [init]
        step = max(1, len(pts) // 24)
        sample = ", ".join(f"T{b:.1f}:{fnum(v, 2)}" for b, v in pts[::step][:24])
        label = tmap.get(tid, f"Param#{tid}")
        res.append(f"{label} [{len(pts)} Pkt, Start {fnum(init, 2) if init is not None else '-'}, {fnum(min(vals), 2)}..{fnum(max(vals), 2)}] {sample}")
    return res




def tempo_points(main, mtmap):
    """Tempo-Automation als [(beat, bpm)] (aufsteigend); leer wenn keine."""
    if main is None:
        return []
    pts, init = [], None
    for env in main.iter("AutomationEnvelope"):
        if mtmap.get(A(env, "EnvelopeTarget/PointeeId")) != "Tempo":
            continue
        for ev in env.iter("FloatEvent"):
            t, v = sf(ev.get("Time"), 0.0), sf(ev.get("Value"), 0.0)
            if v <= 0:
                continue
            if t < 0:
                init = v
            else:
                pts.append((t, v))
    pts.sort()
    if init is None and pts:
        init = pts[0][1]
    return ([(0.0, init)] + pts) if init else []


def make_beat_maps(points, default_bpm, total_beats):
    """Liefert (beat->sekunden, sekunden->beat) unter Beruecksichtigung der Tempo-Automation."""
    step = 0.125
    grid = np.arange(0.0, total_beats + 16.0, step)
    if len(points) >= 2:
        bpm = np.interp(grid, [p[0] for p in points], [p[1] for p in points])
    else:
        bpm = np.full(len(grid), points[0][1] if points else default_bpm)
    dt = step * 60.0 / np.maximum(bpm, 1.0)
    cum = np.concatenate([[0.0], np.cumsum(dt)[:-1]])
    return (lambda b: float(np.interp(b, grid, cum))), (lambda sec: float(np.interp(sec, cum, grid)))

# ---------------------------------------------------------------- Arrangement-Simulation (kein Bounce noetig)
def _to_sim_sr(data, sr):
    mono = data.mean(axis=1).astype(np.float32) if data.ndim == 2 else data.astype(np.float32)
    if sr == SIM_SR:
        return mono
    ratio = sr / float(SIM_SR)
    if ratio > 1.5:
        k = int(round(ratio))
        c = np.cumsum(np.insert(mono, 0, 0.0), dtype=np.float64)
        mono = ((c[k:] - c[:-k]) / k).astype(np.float32)
    idx = np.arange(0, len(mono) - 1, ratio)
    return np.interp(idx, np.arange(len(mono)), mono).astype(np.float32)


def _repitch(x, semis):
    if abs(semis) < 0.01 or len(x) < 4:
        return x
    f = 2.0 ** (semis / 12.0)
    idx = np.arange(0, len(x) - 1, f)
    return np.interp(idx, np.arange(len(x)), x).astype(np.float32)


def _add(buf, x, pos, gain=1.0):
    if pos >= len(buf) or len(x) == 0:
        return
    if pos < 0:
        x = x[-pos:]
        pos = 0
    n = min(len(x), len(buf) - pos)
    if n > 0:
        buf[pos:pos + n] += x[:n] * gain


def _synth_note(freq, dur_s, vel):
    n = int((dur_s + 0.25) * SIM_SR)
    t = np.arange(n) / float(SIM_SR)
    w = np.zeros(n, dtype=np.float32)
    for h in range(1, 8):
        if freq * h < SIM_SR / 2.2:
            w += (np.sin(2 * np.pi * freq * h * t) / (h ** 1.3)).astype(np.float32)
    env = np.minimum(1.0, t / 0.004) * np.where(t < dur_s, 1.0, np.exp(-(t - dur_s) / 0.07))
    return (w * env * (vel / 127.0) * 0.25).astype(np.float32)


def _drum_hit(key, vel):
    n = int(0.3 * SIM_SR)
    t = np.arange(n) / float(SIM_SR)
    rng = np.random.default_rng(key)
    if key <= 37:
        f = 120.0 * np.exp(-t * 18.0) + 45.0
        x = np.sin(2 * np.pi * np.cumsum(f) / SIM_SR) * np.exp(-t * 9.0)
    elif key <= 41:
        x = (rng.standard_normal(n) * 0.6 + np.sin(2 * np.pi * 190 * t) * 0.5) * np.exp(-t * 18.0)
    else:
        x = np.diff(rng.standard_normal(n + 1)) * np.exp(-t * (40.0 if key < 49 else 14.0))
    return (x * (vel / 127.0) * 0.3).astype(np.float32)


def render_track_sim(t, bs, total_sec, sample_cache, load_sample):
    """Rendert eine Spur aus .als-Daten (Arrangement) zu Mono-Audio. Naeherung: ohne Plugins, Warp-Stretch, Mixer-Effekte."""
    buf = np.zeros(int(total_sec * SIM_SR) + SIM_SR, dtype=np.float32)
    clips = [c for c in t["arr"] if not c["muted"]]
    shifted = False
    if not clips and t["ses"]:
        c0 = t["ses"][0]
        clips = [dict(c0, sb=0.0, eb=c0["eb"] - c0["sb"])]
        shifted = True
    if not clips:
        return None, ""
    mode = []
    drum = any(d["tag"] == "DrumGroupDevice" for d in t["devices"])
    smp = next((d["audio"] for d in t["devices"] if d.get("audio")), None)
    for c in clips:
        pos = int(bs(c["sb"]) * SIM_SR)
        length = int(max(bs(c["eb"]) - bs(c["sb"]), 0.0) * SIM_SR)
        if c["type"] == "Audio" and c.get("path"):
            x = load_sample(c["path"])
            if x is None:
                continue
            x = _repitch(x, c.get("pitch", 0) + c.get("pitch_fine", 0) / 100.0)
            if len(x) < length and (c.get("loop_on") or c.get("warped")):
                x = np.tile(x, int(np.ceil(length / max(len(x), 1))))
            _add(buf, x[:length] if length else x, pos, c.get("gain", 1.0))
            mode.append("Audio-Clips")
        elif c["type"] == "MIDI":
            raw = c["midi"].get("raw") or []
            if not raw:
                continue
            lp = c.get("loop")
            if lp and lp[2] > lp[1]:
                ls, le = lp[1], lp[2]
            else:
                ls, le = 0.0, max(c["eb"] - c["sb"], max(n[0] + n[3] for n in raw))
            period = max(le - ls, 0.25)
            clip_len = c["eb"] - c["sb"]
            reps = int(np.ceil(clip_len / period)) if (lp and lp[0]) else 1
            raw = [n for n in raw if ls <= n[0] < le]
            events = [(c["sb"] + (n[0] - ls) + k * period, n[1], n[2], n[3]) for k in range(max(reps, 1)) for n in raw]
            events = [e for e in events if e[0] < c["sb"] + clip_len]
            if len(events) > 3000:
                events = events[:: int(np.ceil(len(events) / 3000))]
            smp_x = None
            if smp and not drum:
                smp_x = load_sample(smp)
            for tb, key, vel, dur in events:
                p = int(bs(tb) * SIM_SR)
                if drum:
                    _add(buf, _drum_hit(key, vel), p)
                elif smp_x is not None:
                    y = _repitch(smp_x[: int(SIM_SR * 4)], key - 60)
                    y = y[: int(((bs(tb + dur) - bs(tb)) + 0.3) * SIM_SR)]
                    _add(buf, y, p, vel / 127.0)
                else:
                    _add(buf, _synth_note(midi_to_hz(key), max(bs(tb + dur) - bs(tb), 0.04), vel), p)
            mode.append("Drum-Rack-Naeherung" if drum else ("Sampler-Noten" if smp_x is not None else "Additiv-Synth aus MIDI"))
    if not mode:
        return None, ""
    return buf, ", ".join(sorted(set(mode))) + (" (Session-Clip 1)" if shifted else "")


# ---------------------------------------------------------------- project
def find_als(path):
    p = Path(path)
    if p.is_file() and p.suffix.lower() == ".als":
        return str(p)
    if p.is_dir():
        c = [x for x in p.rglob("*.als") if "Backup" not in x.parts]
        if c:
            return str(max(c, key=lambda x: x.stat().st_mtime))
    return None


def freeze_dirs(proj):
    return [d for d in (Path(proj) / "Samples" / "Processed" / "Freeze",) if d.is_dir()]


def project_signature(als_path):
    p = Path(als_path)
    sig = [p.stat().st_mtime]
    for d in freeze_dirs(p.parent):
        try:
            sig.append(max([x.stat().st_mtime for x in d.iterdir()] or [0]))
        except OSError:
            pass
    return tuple(sig)


def out_dir_for(als):
    d = Path(als).parent / "_SpaceDrop"
    try:
        d.mkdir(exist_ok=True)
        test = d / ".w"
        test.write_text("x")
        test.unlink()
        return d
    except OSError:
        d = Path.home() / "Documents" / "AbletonSpaceDrop"
        d.mkdir(parents=True, exist_ok=True)
        return d


def analyze_als(als_path, progress_cb=None):
    cb = progress_cb or (lambda ev: None)
    p = Path(als_path)
    proj = p.parent
    cb({"msg": f"Lese {p.name} ...", "cur": 1, "tot": 8})
    raw = p.read_bytes()
    fhash = hashlib.sha256(raw).hexdigest()[:12]
    xml = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    root = ET.fromstring(xml)
    ls = root.find("LiveSet")
    if ls is None:
        raise ValueError("Kein gueltiges Ableton LiveSet gefunden.")
    ctx = Ctx(proj)
    creator = root.get("Creator", "Ableton Live")
    main = ls.find("MainTrack")
    if main is None:
        main = ls.find("MasterTrack")
    tempo = sf(M(main, ".//Tempo", None) if main is not None else None, 0.0) or sf(M(main, "DeviceChain/Mixer/Tempo", 120.0), 120.0)
    ts = None
    scope = main if main is not None else ls
    for rts in list(scope.iter("RemoteableTimeSignature")) + list(ls.iter("RemoteableTimeSignature")):
        n, dn = A(rts, "Numerator"), A(rts, "Denominator")
        if n and dn:
            ts = f"{int(sf(n))}/{int(sf(dn))}"
            break
    scale = parse_scale(ls)
    scenes = [(A(s, "Name", "") or "").strip() for s in ls.findall("Scenes/Scene")]
    locators = sorted(((sf(A(l, "Time", 0)) / 4.0 + 1.0, (A(l, "Name", "") or "").strip()) for l in ls.iter("Locator")))

    tracks_el = ls.find("Tracks")
    elements = list(tracks_el) if tracks_el is not None else []
    returns = [e for e in elements if e.tag == "ReturnTrack"]
    ret_names = [(A(e, "Name/EffectiveName") or "Return").strip() for e in returns]
    group_names = {e.get("Id"): (A(e, "Name/EffectiveName") or "Gruppe").strip() for e in elements if e.tag == "GroupTrack"}

    cb({"msg": "Analysiere Spuren, Geraete, Plugin-Zustaende ...", "cur": 2, "tot": 8})
    tracks, alerts = [], []
    max_bar, hist_total = 32.0, [0.0] * 12
    for idx, tr in enumerate(elements, start=1):
        ttype = tr.tag.replace("Track", "")
        name = (A(tr, "Name/EffectiveName") or f"Track {idx}").strip()
        mixer = tr.find("DeviceChain/Mixer")
        if mixer is None:
            mixer = tr.find(".//Mixer")
        tmap = {}
        active = str(M(mixer, "Speaker", "true")).lower() != "false"
        solo = str(A(tr, "Solo", A(mixer, "Solo/Manual", "false"))).lower() == "true"
        vol = M(mixer, "Volume", 1.0)
        pan = sf(M(mixer, "Pan", 0.0))
        sends = []
        if mixer is not None:
            for si, sh in enumerate(mixer.findall(".//Sends/TrackSendHolder")):
                at = sh.find("Send/AutomationTarget")
                if at is not None:
                    tmap[at.get("Id")] = f"Send {chr(65 + si)}"
                sv = sf(A(sh, "Send/Manual", 0.0))
                if sv > 0.0005:
                    nm = ret_names[si] if si < len(ret_names) else "?"
                    sends.append(f"{chr(65 + si)}:{lin_to_db(sv)} ({nm})")
        for t, key in (("Volume", "Mixer:Volume"), ("Pan", "Mixer:Pan"), ("Speaker", "Mixer:Track-Aktivator(Mute)")):
            at = mixer.find(f"{t}/AutomationTarget") if mixer is not None else None
            if at is not None:
                tmap[at.get("Id")] = key
        devs = parse_devices(tr.find("DeviceChain/DeviceChain/Devices"), tmap, ctx)
        arr, ses = collect_clips(tr, ctx, scale["allowed"])
        for c in arr:
            max_bar = max(max_bar, c["end"])
        for c in arr + ses:
            if c["type"] == "MIDI":
                for i in range(12):
                    hist_total[i] += c["midi"]["hist"][i]
        frozen = str(A(tr, "Freeze", "false")).lower() == "true"
        tracks.append({
            "idx": idx, "type": ttype, "name": name, "active": active, "solo": solo, "frozen": frozen,
            "vol": lin_to_db(vol), "vol_lin": sf(vol, 1.0), "pan": f"{pan:+.2f}" if abs(pan) > 0.01 else "C",
            "in": A(tr, "DeviceChain/AudioInputRouting/UpperDisplayString") or A(tr, "DeviceChain/MidiInputRouting/UpperDisplayString") or "-",
            "out": A(tr, "DeviceChain/AudioOutputRouting/UpperDisplayString") or "-",
            "group": group_names.get(A(tr, "TrackGroupId", "-1"), ""), "sends": sends, "devices": devs,
            "arr": arr, "ses": ses, "autos": automations(tr, tmap), "freeze_files": frozen_files(tr, ctx),
        })

    key_auto = None
    if not scale["label"]:
        k = detect_key(hist_total)
        if k:
            key_auto = k
            scale.update(label=f"{NOTE_NAMES[k[1]]} {k[2]} (aus MIDI erkannt, r={k[0]:.2f})",
                         allowed=key_allowed(k[1], k[2]), source="Auto (MIDI)")
            for t in tracks:
                for c in t["arr"] + t["ses"]:
                    if c["type"] == "MIDI":
                        c["midi"]["ook"] = [NOTE_NAMES[q] for q in sorted(set(k2 % 12 for k2 in c["midi"]["keys"])) if q not in scale["allowed"]]
    mdevs = parse_devices(main.find("DeviceChain/DeviceChain/Devices"), {}, ctx) if main is not None else []
    mtmap = {}
    if main is not None:
        for el in main.iter():
            at = el.find("AutomationTarget")
            if at is not None and at.get("Id"):
                mtmap[at.get("Id")] = el.tag
    tempo_auto = automations(main, mtmap) if main is not None else []

    # ---- audio analysis
    cb({"msg": "Analysiere Audio (Roh-Samples & Freeze-Dateien) ...", "cur": 3, "tot": 8})
    cache, analyses, notes_missing, budget = {}, [], [], MAX_ANALYZED_FILES
    fdir_files = []
    for d in freeze_dirs(proj):
        fdir_files += [x for x in d.iterdir() if x.suffix.lower() in AUDIO_EXT]
    used_freeze = set()

    def get(path):
        nonlocal budget
        if path in cache:
            return cache[path]
        if budget <= 0:
            cache[path] = ("limit", None)
            return cache[path]
        budget -= 1
        cb({"msg": f"Audio: {os.path.basename(path)}", "cur": 4, "tot": 8})
        sr, data, note = load_audio(path)
        cache[path] = (note, analyze_audio(sr, data) if data is not None and len(data) > 64 else None)
        if data is not None and len(data) <= 64:
            cache[path] = ("Datei leer/zu kurz", None)
        return cache[path]

    need_freeze = []
    for t in tracks:
        t["sources"] = []
        fz = [f for f in t["freeze_files"] if os.path.isfile(f)]
        if not fz and t["frozen"]:
            low = t["name"].lower()
            fz = [str(x) for x in fdir_files if low and low in x.stem.lower()]
        if fz:
            for f in fz[:2]:
                used_freeze.add(f)
                note, res = get(f)
                t["sources"].append(("POST-FX (Freeze, inkl. Plugins)", os.path.basename(f), f, note, res))
        else:
            seen = []
            for c in t["arr"] + t["ses"]:
                if c["type"] == "Audio" and c.get("path") and c["path"] not in seen:
                    seen.append(c["path"])
                elif c["type"] == "Audio" and c.get("file") and not c.get("path"):
                    notes_missing.append(f"{t['name']}: Sample nicht gefunden ({c['file']})")
            for d in t["devices"]:
                if d.get("audio") and d["audio"] not in seen:
                    seen.append(d["audio"])
            for pth in seen[:3]:
                note, res = get(pth)
                t["sources"].append(("PRE-FX (Roh-Sample)", os.path.basename(pth), pth, note, res))
            has_vst = any(d["kind"] == "plugin" for d in t["devices"])
            if t["type"] in ("Midi", "Audio") and (t["arr"] or t["ses"]) and (has_vst or t["devices"]) and not t["frozen"]:
                need_freeze.append(t["name"])
    # ---- Arrangement-Simulation fuer JEDE Spur ohne Freeze (kein Bounce, kein Freeze noetig)
    cb({"msg": "Rendere Spuren aus dem Arrangement (Simulation) ...", "cur": 5, "tot": 8})
    total_beats = max((max_bar - 1.0) * 4.0, 16.0)
    tpts = tempo_points(main, mtmap)
    ctx.tempo_pts = tpts
    bs, bs_inv = make_beat_maps(tpts, tempo, total_beats)
    total_sec = min(bs(total_beats) + 1.0, SIM_MAX_SEC)
    sample_cache = {}
    grp = {x["name"]: x for x in tracks if x["type"] == "Group"}

    def eff_gain(t):
        g, cur, n = 1.0, t, 0
        while cur is not None and n < 6:
            if not cur["active"]:
                return 0.0
            g *= cur["vol_lin"]
            cur = grp.get(cur["group"]) if cur["group"] and cur["group"] != cur["name"] else None
            n += 1
        return g

    def load_sample(path):
        if path in sample_cache:
            return sample_cache[path]
        sr_, data_, note_ = load_audio(path)
        x = _to_sim_sr(data_, sr_) if data_ is not None and len(data_) > 64 else None
        sample_cache[path] = x
        return x


    def bar_marks(res):
        n = max(res["grid"].shape[0], 1)
        out = []
        for ci in range(0, n, max(n // 8, 1)):
            out.append(f"Spalte {ci + 1}=Takt {bs_inv(ci * res['dur'] / n) / 4.0 + 1.0:.1f}")
        return ", ".join(out)

    mix_buf = np.zeros(int(total_sec * SIM_SR) + SIM_SR, dtype=np.float32)
    mix_n = 0
    for t in tracks:
        t["eff_gain"] = eff_gain(t)
        if t["type"] not in ("Midi", "Audio") or not (t["arr"] or t["ses"]):
            continue
        if t["sources"] and t["sources"][0][0].startswith("POST"):
            continue
        try:
            buf, how = render_track_sim(t, bs, total_sec, sample_cache, load_sample)
        except Exception as exc:
            t["sources"].append(("SIM", "Arrangement-Render", "", f"Render-Fehler: {exc}", None))
            continue
        if buf is None or float(np.max(np.abs(buf))) < 1e-6:
            continue
        g = t["eff_gain"]
        mix_buf += buf * np.float32(g)
        mix_n += 1
        res = analyze_audio(SIM_SR, buf[:, None] * np.float32(g if g > 0 else 1.0), cols_max=64)
        res["bar_marks"] = bar_marks(res)
        res["no_tempo"] = True
        res["sim"] = True
        t["sources"].append((f"SIM Arrangement-Naeherung ({how}; ohne Plugins/Warp-Stretch, mit Spur- und Gruppenpegel)", "Arrangement-Render", "", "", res))
    ctx.mix_sim = None
    if mix_n and float(np.max(np.abs(mix_buf))) > 1e-6:
        mres = analyze_audio(SIM_SR, mix_buf[:, None], cols_max=64)
        mres["bar_marks"] = bar_marks(mres)
        mres["no_tempo"] = True
        mres["sim"] = True
        ctx.mix_sim = (mix_n, mres)
    del mix_buf

    loose = [x for x in fdir_files if str(x) not in used_freeze]
    loose.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    loose_res = []
    for x in loose[:6]:
        note, res = get(str(x))
        loose_res.append((x, note, res))

    # ---- alerts
    clip_map, off_list, ph_map, blind = {}, [], {}, set()
    for t in tracks:
        if not t["active"]:
            alerts.append(("info", f"Spur gemutet: {t['name']}"))
        if t["type"] in ("Audio", "Midi") and not (t["arr"] or t["ses"]):
            alerts.append(("info", f"Leere Spur: {t['name']}"))
        if t["vol_lin"] > 1.0:
            alerts.append(("warn", f"Spurpegel ueber 0 dB: {t['name']} ({t['vol']})"))
        for d in t["devices"]:
            if d["status"] == "OFF":
                off_list.append(f"{t['name']} -> {d['name']}")
            if t["type"] == "Return" and re.search(r"(?:^|, )Mix=(0\.\d+)", d["params"]):
                v = sf(re.search(r"(?:^|, )Mix=(0\.\d+)", d["params"]).group(1))
                if v < 0.98:
                    alerts.append(("warn", f"Return {t['name']}: {d['name']} Mix={v} (nicht 100% Wet)"))
            if d["placeholders"]:
                nm0 = d["name"]
                ph_map.setdefault(nm0, [0, 0])
                ph_map[nm0][0] += 1
                ph_map[nm0][1] += len(d["placeholders"])
                if d["state_bytes"] and not d["kv"]:
                    blind.add(nm0)
        for c in t["arr"] + t["ses"]:
            if c["type"] == "MIDI" and c["midi"].get("ook"):
                alerts.append(("warn", f"Fremdtoene auf {t['name']} (T{c['start']:.0f}-{c['end']:.0f}): {', '.join(c['midi']['ook'])} vs. {scale['label']}"))
            if c["type"] == "Audio" and c.get("file"):
                m = re.search(r"(\d{2,3})\s*bpm", c["file"], re.I)
                if m and not c["warped"] and abs(int(m.group(1)) / max(tempo, 1) - 1) > 0.1:
                    alerts.append(("warn", f"{t['name']}: {c['file']} ({m.group(1)} BPM) ist ungewarpt bei {tempo:.0f} BPM"))
        for lbl, nm, pth, note, res in t["sources"]:
            if res and res["clipped"] > 0 and not res.get("sim"):
                clip_map.setdefault((nm, res["clipped"]), [])
                if (t["name"], t.get("eff_gain", 1.0)) not in clip_map[(nm, res["clipped"])]:
                    clip_map[(nm, res["clipped"])].append((t["name"], t.get("eff_gain", 1.0)))
            if note and note != "limit":
                alerts.append(("info", f"{t['name']}: {nm} nicht analysierbar ({note})"))
    small, big = [], []
    for (nm, n_cl), trs in sorted(clip_map.items(), key=lambda kv: -kv[0][1]):
        (big if n_cl >= 100 else small).append((nm, n_cl, trs))
    for nm, n_cl, trs in big:
        worst = max(g for _, g in trs)
        names = ", ".join(sorted(set(n for n, _ in trs)))
        alerts.append(("info", f"{nm}: {n_cl} geclippte Samples im ORIGINAL-Sample (Spuren: {names}). Betrifft nur die Datei selbst; im Mix wirkt Spur-/Gruppenpegel (hier {lin_to_db(worst)}) und die Master-Kette (z.B. Limiter), echtes Clipping zeigt erst ein Export-Bounce."))
    if small:
        alerts.append(("info", f"{len(small)} weitere Original-Samples mit nur 1-{max(x[1] for x in small)} geclippten Samples (vernachlaessigbar): " + ", ".join(f"{x[0]} ({x[1]})" for x in small)))
    if off_list:
        alerts.append(("info", f"{len(off_list)} deaktivierte Geraete: " + "; ".join(off_list)))
    if ph_map:
        alerts.append(("info", "Plugin-Parameter mit Platzhalterwert 0.123 (von Live nicht verlaesslich exportiert, einfach ignorieren): " + ", ".join(f"{k} (x{v[0]}, {v[1]} Param.)" for k, v in sorted(ph_map.items()))))
    if blind:
        alerts.append(("info", "Einstellungen NICHT auslesbar (Plugin-Zustand proprietaer/binaer, in Live nicht ueber Configure freigegeben): " + ", ".join(sorted(blind)) + ". Loesung: in Live pro Instanz Configure aktivieren und die wichtigen Regler anklicken/bewegen, dann speichern; oder Preset-Namen in den Spurnamen schreiben."))
    if scale["label"] and scale["source"] == "Projekt-XML" and scale["allowed"] and sum(hist_total) > 0:
        kk = detect_key(hist_total)
        if kk and kk[0] > 0.6:
            inside = sum(hist_total[pc] for pc in range(12) if pc in scale["allowed"]) / (sum(hist_total) or 1.0)
            if inside < 0.9:
                alerts.append(("warn", f"Projekt-Scale {scale['label']} passt nur zu {inside * 100:.0f}% der MIDI-Noten; Noten klingen nach {NOTE_NAMES[kk[1]]} {kk[2]} (r={kk[0]:.2f})."))
    for m in sorted(set(notes_missing)):
        alerts.append(("warn", m))
    if not any(d["kind"] == "plugin" or d["tag"] == "Limiter" for d in mdevs):
        alerts.append(("info", "Master-Kette ohne Limiter/Plugin"))

    cb({"msg": "Schreibe kompakten Space-Snapshot ...", "cur": 6, "tot": 8})
    md = build_markdown(p, fhash, creator, tempo, ts, scale, scenes, locators, tracks, mdevs, tempo_auto, alerts,
                        max_bar, ctx, need_freeze, loose_res, freeze_dirs(proj), key_auto, ret_names)
    od = out_dir_for(p)
    arch = od / "archiv"
    for old in od.glob("SNAPSHOT_*.md"):
        arch.mkdir(exist_ok=True)
        shutil.move(str(old), str(arch / old.name))
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    out = od / f"SNAPSHOT_{p.stem.replace(' ', '_')}_{stamp}.md"
    out.write_text(md, encoding="utf-8")
    cb({"msg": f"Gespeichert: {out.name}", "cur": 8, "tot": 8})
    n_audio = sum(1 for t in tracks for s in t["sources"] if s[4])
    return {"out_md": str(out), "out_dir": str(od), "tracks": len(tracks), "plugins": len(ctx.plugins),
            "clips": sum(len(t["arr"]) + len(t["ses"]) for t in tracks), "audio": n_audio,
            "frozen": sum(1 for t in tracks if t["frozen"]), "alerts": sum(1 for sv, _ in alerts if sv == "warn"), "infos": sum(1 for sv, _ in alerts if sv != "warn"), "tempo": tempo,
            "scale": scale["label"] or "unbekannt", "need_freeze": need_freeze, "size_kb": len(md) / 1024.0}


# ---------------------------------------------------------------- markdown
def dev_lines(devs):
    L = []
    for d in devs:
        pad = "  " * d["depth"]
        if d["kind"] == "branch":
            L.append(f"{pad}- {d['name']}")
            continue
        s = f"{pad}- `[{d['status']}]` **{d['name']}**"
        if d["preset"]:
            s += f" Preset `{d['preset']}`"
        if d["sidechain"]:
            s += f" Sidechain `{d['sidechain']}`"
        if d["params"]:
            s += f" - `{d['params']}`"
        L.append(s)
        if d["kind"] == "plugin":
            sub = []
            if d["placeholders"]:
                sub.append("Platzhalter 0.123 (unzuverlaessig): " + ", ".join(d["placeholders"][:8]))
            if d["state_bytes"]:
                info = f"Zustand gespeichert ({d['state_bytes'] / 1024:.1f} KB)"
                if d["kv"]:
                    info += ", lesbare Werte (Auswahl): " + ", ".join([x for x in d["kv"] if not re.match(r"^p(Pan|Level|Latch|Trigger|SusEn)\d+=", x)][:14])
                else:
                    info += ", Binaerformat nicht lesbar"
                if d["hints"]:
                    info += " | Hinweise: " + ", ".join(d["hints"][:6])
                sub.append(info)
            for x in sub:
                L.append(f"{pad}  - {x}")
    return L


def scale_fit(res, scale, shift):
    k = res.get("key")
    if not k or k[0] < 0.5 or not scale["allowed"]:
        return None
    ch = res["chroma"]
    if max(ch) / (sum(ch) + 1e-12) > 0.6:
        return None
    tot = sum(ch) or 1.0
    inside = sum(ch[pc] for pc in range(12) if (pc + shift) % 12 in scale["allowed"])
    return 100.0 * inside / tot, NOTE_NAMES[(k[1] + shift) % 12] + " " + k[2]


def build_markdown(p, fhash, creator, tempo, ts, scale, scenes, locators, tracks, mdevs, tempo_auto, alerts,
                   max_bar, ctx, need_freeze, loose_res, fdirs, key_auto, ret_names):
    now = datetime.datetime.now()
    mod = datetime.datetime.fromtimestamp(p.stat().st_mtime)
    age = (now - mod).total_seconds() / 60.0
    L = [f"# ABLETON LIVE PROJEKT-SNAPSHOT (AbletonSpaceDrop v{VERSION})", ""]
    L += [f"- **Snapshot erstellt:** `{now:%d.%m.%Y %H:%M:%S}`",
          f"- **`.als` zuletzt gespeichert:** `{mod:%d.%m.%Y %H:%M:%S}` (vor {age:.0f} min), Hash `{fhash}`, Datei `{p.name}`",
          f"- **Live:** `{creator}` | **Tempo:** `{tempo:.2f} BPM` | **Taktart:** `{ts or 'nicht gefunden'}` | **Laenge:** `~{math.ceil(max_bar)} Takte`",
          f"- **Scale:** `{scale['label'] or 'unbekannt'}` (Quelle: {scale['source'] or '-'})",
          f"- **Umfang:** {len(tracks)} Spuren, {sum(len(t['arr']) for t in tracks)} Arrangement-Clips, {sum(len(t['ses']) for t in tracks)} Session-Clips, {len(ctx.plugins)} verschiedene externe Plugins, {len(ctx.samples)} Samples",
          ""]
    tp = getattr(ctx, "tempo_pts", None)
    if tp and len(set(round(v, 2) for _, v in tp)) > 1:
        if L and L[-1] == "":
            L.pop()
        L.append("- **Tempo-Automation:** " + " -> ".join(f"T{b / 4.0 + 1:g}:{v:g}" for b, v in tp[:14]) + " BPM (der Wert oben ist nur der gespeicherte Anzeigewert; massgeblich ist diese Kurve)")
        L.append("")
    L += ["## Aktualitaets-Check",
          "- Dieser Snapshot spiegelt nur den **gespeicherten** Stand wider (Cmd+S). Aenderungen nach dem Speichern fehlen.",
          f"- Freeze-Ordner im Projekt: {', '.join(str(d) for d in fdirs) if fdirs else 'keiner vorhanden (keine eingefrorenen Spuren)'}", ""]
    if alerts:
        L.append("## Projekt-Diagnose")
        for sev, msg in alerts:
            L.append(f"- {'**[WARNUNG]**' if sev == 'warn' else '[Info]'} {msg}")
        L.append("")

    L += ["## Struktur: Arrangement-Energie (8-Takt-Bloecke)", "| Bereich | Aktive Spuren | Elemente |", "| :--- | :---: | :--- |"]
    for b in range(1, math.ceil(max_bar) + 1, 8):
        act = [t["name"] for t in tracks if t["active"] and any((not c["muted"]) and c["start"] < b + 8 and c["end"] > b for c in t["arr"])]
        L.append(f"| T{b}-{b + 8} | {len(act)} | {', '.join(act) if act else '(Stille)'} |")
    L.append("")
    if locators:
        L.append("**Locators:** " + ", ".join(f"T{b:.0f} {n}" for b, n in locators))
    if scenes:
        L.append("**Szenen:** " + ", ".join(f"{i + 1}:{n or '-'}" for i, n in enumerate(scenes)))
    if tempo_auto:
        L.append("**Tempo-/Master-Automation:** " + " | ".join(tempo_auto))
    L.append("")

    L += harmony_section(tracks, max_bar)
    L += ["## Mixer-Matrix", "| # | Spur | Typ | Gruppe | Pegel | Pan | Sends | In | Out | Status |", "| ---: | :--- | :--- | :--- | ---: | ---: | :--- | :--- | :--- | :--- |"]
    for t in tracks:
        st = ", ".join(x for x in ("aktiv" if t["active"] else "MUTED", "SOLO" if t["solo"] else "", "FROZEN" if t["frozen"] else "") if x)
        L.append(f"| {t['idx']} | {t['name']} | {t['type']} | {t['group'] or '-'} | {t['vol']} | {t['pan']} | {'; '.join(t['sends']) or '-'} | {t['in']} | {t['out']} | {st} |")
    L.append("")

    has_audio = [t for t in tracks if t["sources"]]
    L.append("## Klang-Analyse (direkt aus Audiodateien, ohne Bounce)")
    L.append("Hinweis: PRE-FX = Roh-Sample ohne Plugins/Warp/Pegel (ganze Datei). POST-FX = Freeze-Datei (mit Plugins, exakt). SIM = automatisch aus Arrangement-Daten berechnet (MIDI per Synth/Sampler-Naeherung, Audio-Clips zeitlich platziert), Zeitachse = ganzes Projekt, ohne Plugin-Klang.")
    L.append("")
    if not has_audio and not loose_res:
        L.append("Keine analysierbaren Audiodateien gefunden.")
    for t in has_audio:
        L.append(f"### {t['name']}")
        for lbl, nm, pth, note, res in t["sources"]:
            if not res:
                L.append(f"- **{lbl}** `{nm}` - nicht analysiert ({note})")
                continue
            has_sim = any(x[0].startswith("SIM") and x[4] for x in t["sources"])
            L += audio_block(lbl, nm, pth, res, scale, heat=not (lbl.startswith("PRE") and has_sim))
            shift = 0
            for c in t["arr"] + t["ses"]:
                if c["type"] == "Audio" and c.get("path") == pth:
                    shift = c["pitch"]
                    break
            fit = scale_fit(res, scale, shift)
            if fit and lbl.startswith("PRE"):
                L.append(f"  - Passung zur Projekt-Skala nach Transpose {shift:+d} st: `{fit[1]}`, `{fit[0]:.0f}%` der Tonenergie in der Skala")
        L.append("")
    if loose_res:
        L.append("### Freeze-Dateien ohne eindeutige Spurzuordnung (neueste zuerst)")
        for x, note, res in loose_res:
            if res:
                L += audio_block("POST-FX (Freeze)", x.name, str(x), res, scale)
            else:
                L.append(f"- `{x.name}` nicht analysiert ({note})")
        L.append("")

    ms = getattr(ctx, "mix_sim", None)
    if ms:
        L.append("## Gesamt-Mix (Simulation aus allen Spuren, ohne Plugins/Sends/Returns)")
        L.append(f"Summe aus {ms[0]} gerenderten Spuren mit Spur- und Gruppenpegel (ohne Master-Kette, Sends, Returns; Peak kann ueber 0 dBFS liegen). Gut fuer Frequenz-Balance und Arrangement-Dichte, NICHT fuer exakte Lautheit oder Tempo.")
        L += audio_block("SIM Mix", "Gesamt-Mix-Naeherung", "", ms[1], scale)
        L.append("")
    L.append("## Freeze-Status")
    fro = [t["name"] for t in tracks if t["frozen"]]
    L.append(f"- Eingefroren: {', '.join(fro) if fro else 'keine'}")
    if need_freeze:
        L.append(f"- Ohne POST-FX-Analyse (kein Freeze): {', '.join(need_freeze)}")
        L.append("- Optional fuer exakten Plugin-Klang: Spuren markieren, Rechtsklick > **Freeze Track**, Cmd+S. Die App nimmt Freeze-Dateien danach automatisch (POST-FX) statt der SIM. Ohne Freeze liefert die App fuer jede Spur trotzdem eine SIM-Analyse.")
    L.append("")

    L.append("## Externe Plugins und Samples")
    L.append("- Plugins: " + (", ".join(f"{k} x{v}" for k, v in sorted(ctx.plugins.items())) or "keine"))
    L.append("- Samples: " + (", ".join(f"{k}{'' if v else ' (NICHT GEFUNDEN)'}" for k, v in sorted(ctx.samples.items())) or "keine"))
    L.append("")

    L.append("## Master-Kette")
    L += dev_lines(mdevs) or ["- (leer)"]
    L.append("")

    L.append("## Spuren im Detail")
    for t in tracks:
        flags = ", ".join(x for x in ("aktiv" if t["active"] else "MUTED", "FROZEN" if t["frozen"] else "") if x)
        L.append(f"### {t['idx']:02d}. [{t['type']}] {t['name']} ({flags}; Pegel {t['vol']}; Pan {t['pan']}; Gruppe {t['group'] or '-'}; In {t['in']}; Out {t['out']}; Sends {'; '.join(t['sends']) or '-'})")
        if t["devices"]:
            L.append("**Geraete (Signalweg von oben nach unten):**")
            L += dev_lines(t["devices"])
        if t["autos"]:
            L.append("**Automationen:**")
            L += [f"- {a}" for a in t["autos"]]
        if t["arr"]:
            L.append("**Arrangement-Clips (gleiche Clips zusammengefasst; Takt-Bereiche, direkt aneinander grenzende Clips verschmolzen):**")
            groups, order = {}, []
            for c in sorted(t["arr"], key=lambda x: x["start"]):
                mf = " [MUTED]" if c["muted"] else ""
                if c["type"] == "Audio":
                    key = ("A", c["name"], c["details"], c.get("file"), mf)
                else:
                    mm = c["midi"]
                    key = ("M", c["name"], mm["sig"] if mm["count"] else None, mf)
                if key not in groups:
                    groups[key] = {"rng": [], "c": c, "n": 0}
                    order.append(key)
                gp = groups[key]
                gp["n"] += 1
                r = gp["rng"]
                if r and abs(r[-1][1] - c["start"]) < 0.01:
                    r[-1][1] = c["end"]
                else:
                    r.append([c["start"], c["end"]])
            for key in order:
                gp = groups[key]
                c, mf = gp["c"], key[-1]
                rs = ", ".join(f"{a:g}-{b:g}" for a, b in [(round(x, 1), round(y, 1)) for x, y in gp["rng"][:12]])
                if len(gp["rng"]) > 12:
                    rs += f", ... +{len(gp['rng']) - 12} Bereiche"
                head = f"- Takt `{rs}` ({gp['n']}x)"
                if c["type"] == "Audio":
                    L.append(f"{head} | Audio **{c['name']}**{mf} - {c['details']}" + (f" | Datei `{c['file']}`" if c.get("file") else ""))
                else:
                    m = c["midi"]
                    if not m["count"]:
                        L.append(f"{head} | MIDI **{c['name']}**{mf} (leer)")
                    else:
                        L.append(f"{head} | MIDI **{c['name']}**{mf} - {m['count']} Noten, {m['range']}, Toene {m['pcs']}, Vel min/avg/max {m['vel']}, laengste Note {m['dur_max']:.2f} Beats" + (f", Fremdtoene {', '.join(m['ook'])}" if m['ook'] else ""))
                        L.append(f"  - Noten (Takt:Schlag Toene [Akkord-Heuristik der klingenden Noten] Laenge in Beats; relativ zum Clipstart; Velocity nur wenn variabel, vNN): `{m['preview']}`")
        if t["ses"]:
            L.append("**Session-Clips:**")
            for c in t["ses"]:
                sc = scenes[c["slot"]] if c["slot"] is not None and c["slot"] < len(scenes) else ""
                head = f"- Szene {c['slot'] + 1}{' (' + sc + ')' if sc else ''}"
                if c["type"] == "Audio":
                    L.append(f"{head} | Audio **{c['name']}** - {c['details']}")
                else:
                    m = c["midi"]
                    L.append(f"{head} | MIDI **{c['name']}** - {m['count']} Noten" + (f", {m['range']}, Toene {m['pcs']}" if m["count"] else ""))
        L.append("")
    L.append("## Lese-Hinweise fuer die KI")
    L.append("- Plugin-Regler zeigen nur Parameter, die Live exponiert (Configure) bzw. aus dem Plugin-Zustand lesbar waren. Fehlende Regler bedeuten nicht, dass sie auf Standard stehen.")
    L.append(f"- Scale-Rohdaten aus der Projektdatei: {scale['raw'] or 'keine ScaleInformation-Elemente gefunden'}")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- selftest
def _write_wav(path, sr, data, bits=16):
    data = np.clip(data, -1, 1)
    n, ch = data.shape
    if bits == 16:
        raw = (data * 32767).astype("<i2").tobytes()
    else:
        v = (data * 8388607).astype(np.int32).reshape(-1)
        b = np.stack([v & 255, (v >> 8) & 255, (v >> 16) & 255], axis=1).astype(np.uint8)
        raw = b.tobytes()
    fmt = struct.pack("<HHIIHH", 1, ch, sr, sr * ch * bits // 8, ch * bits // 8, bits)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(raw)) + b"WAVEfmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(raw)) + raw)


def selftest(keep=None):
    tmp = Path(keep or tempfile.mkdtemp(prefix="asd_selftest_"))
    proj = tmp / "Test Project"
    (proj / "Samples" / "Imported").mkdir(parents=True, exist_ok=True)
    (proj / "Samples" / "Processed" / "Freeze").mkdir(parents=True, exist_ok=True)
    sr = 44100
    t = np.arange(sr * 5) / sr
    arp = np.concatenate([0.3 * np.sin(2 * np.pi * f * np.arange(int(sr * 0.5)) / sr) * np.exp(-np.arange(int(sr * 0.5)) / sr * 3)
                          for f in [415.3, 493.9, 622.3, 830.6, 554.4, 622.3, 415.3, 369.99, 415.3, 493.9]])
    _write_wav(proj / "Samples" / "Imported" / "vox 96 BPM.wav", sr, np.column_stack([arp, arp * 0.7]), 24)
    _write_wav(proj / "Samples" / "Processed" / "Freeze" / "Lead frozen.wav", sr, np.column_stack([arp * 0.5, arp * 0.5]), 16)
    _write_wav(proj / "Samples" / "Imported" / "pluck.wav", sr, np.column_stack([0.4 * np.sin(2 * np.pi * 440 * t)] * 2), 16)
    state = b'<state><PARAM id="cutoff" value="0.37"/><PARAM id="res" value="0.5"/></state> user preset Glass Pluck.vstpreset ' + \
            zlib.compress(b'{"osc1_wave": 3, "filter_type": "LP24", "name": "Init Saw"}' * 3)
    hexs = state.hex()

    def plug(name, params="", st=""):
        return (f'<PluginDevice><On><Manual Value="true"/></On><PluginDesc><Vst3PluginInfo><Name Value="{name}"/></Vst3PluginInfo></PluginDesc>'
                f'<ParameterList>{params}</ParameterList><Preset><Vst3Preset><ProcessorState>{st}</ProcessorState></Vst3Preset></Preset></PluginDevice>')

    pf = lambda n, v, i: (f'<PluginFloatParameter><ParameterName Value="{n}"/><ParameterValue><Manual Value="{v}"/>'
                          f'<AutomationTarget Id="{i}"/></ParameterValue></PluginFloatParameter>')
    notes = "".join(f'<KeyTrack><MidiKey Value="{k}"/><Notes><MidiNoteEvent Time="{tm}" Duration="0.5" Velocity="100" IsEnabled="true"/></Notes></KeyTrack>'
                    for k, tm in [(56, 0), (59, 1), (63, 2), (68, 3), (56, 4)])
    midi = lambda s, e: (f'<MidiClip><CurrentStart Value="{s}"/><CurrentEnd Value="{e}"/><Name Value="riff"/><Notes><KeyTracks>{notes}</KeyTracks></Notes></MidiClip>')
    mix = lambda vol, sends="": (f'<Mixer><Speaker><Manual Value="true"/></Speaker><Volume><Manual Value="{vol}"/><AutomationTarget Id="77"/></Volume>'
                                 f'<Pan><Manual Value="0"/></Pan><Sends>{sends}</Sends></Mixer>')
    send = '<TrackSendHolder><Send><Manual Value="0.4"/><AutomationTarget Id="55"/></Send></TrackSendHolder>'
    xml = f"""<?xml version="1.0"?><Ableton Creator="Ableton Live 12.4.5"><LiveSet>
<ScaleInformation><Root Value="8"/><Name Value="Minor"/></ScaleInformation>
<Scenes><Scene><Name Value="Intro"/></Scene></Scenes>
<Locators><Locators><Locator><Time Value="32"/><Name Value="Drop"/></Locator></Locators></Locators>
<MainTrack><DeviceChain><Mixer><Tempo><Manual Value="136"/><AutomationTarget Id="900"/></Tempo></Mixer><DeviceChain><Devices>{plug("Ozone 12")}</Devices></DeviceChain></DeviceChain>
<AutomationEnvelopes><Envelopes><AutomationEnvelope><EnvelopeTarget><PointeeId Value="900"/></EnvelopeTarget><Automation><Events><FloatEvent Time="-63072000" Value="136"/><FloatEvent Time="64" Value="140"/></Events></Automation></AutomationEnvelope></Envelopes></AutomationEnvelopes></MainTrack>
<Tracks>
<GroupTrack Id="1"><Name><EffectiveName Value="Melodie"/></Name><DeviceChain>{mix(1)}<DeviceChain><Devices/></DeviceChain></DeviceChain></GroupTrack>
<MidiTrack Id="2"><Name><EffectiveName Value="Lead"/></Name><TrackGroupId Value="1"/><Freeze Value="true"/><DeviceChain>{mix(0.8, send)}
<DeviceChain><Devices>{plug("Serum 2", pf("Cutoff", 0.42, 101) + pf("Band 1 Gain", 0.123, 102), hexs)}<Eq8><On><Manual Value="true"/></On><Bands.0><ParameterA><IsOn><Manual Value="true"/></IsOn><Freq><Manual Value="186"/></Freq><Gain><Manual Value="-15"/></Gain><Q><Manual Value="0.71"/></Q><Mode><Manual Value="1"/></Mode></ParameterA></Bands.0></Eq8></Devices></DeviceChain></DeviceChain>
<MainSequencer><ClipTimeable><ArrangerAutomation><Events>{midi(16, 24)}{midi(24, 32)}</Events></ArrangerAutomation></ClipTimeable>
<ClipSlotList><ClipSlot><ClipSlot><Value>{midi(0, 8)}</Value></ClipSlot></ClipSlot></ClipSlotList></MainSequencer>
<AutomationEnvelopes><Envelopes><AutomationEnvelope><EnvelopeTarget><PointeeId Value="101"/></EnvelopeTarget><Automation><Events><FloatEvent Time="-63072000" Value="0.2"/><FloatEvent Time="64" Value="0.9"/><FloatEvent Time="96" Value="0.1"/></Events></Automation></AutomationEnvelope></Envelopes></AutomationEnvelopes>
<FreezeSequencer><Sample><ArrangerAutomation><Events><AudioClip><SampleRef><FileRef><RelativePath Value="Samples/Processed/Freeze/Lead frozen.wav"/><Name Value="Lead frozen.wav"/></FileRef></SampleRef></AudioClip></Events></ArrangerAutomation></Sample></FreezeSequencer>
</MidiTrack>
<AudioTrack Id="3"><Name><EffectiveName Value="Vocal"/></Name><DeviceChain>{mix(0.7, send)}<AudioInputRouting><UpperDisplayString Value="Ext. In"/></AudioInputRouting><AudioOutputRouting><UpperDisplayString Value="Main"/></AudioOutputRouting>
<DeviceChain><Devices><Compressor2><On><Manual Value="true"/></On><Threshold><Manual Value="0.5"/></Threshold><SideChain><OnOff><Manual Value="true"/></OnOff><RoutedInput><UpperDisplayString Value="Lead"/></RoutedInput></SideChain></Compressor2></Devices></DeviceChain></DeviceChain>
<MainSequencer><Sample><ArrangerAutomation><Events><AudioClip><CurrentStart Value="64"/><CurrentEnd Value="96"/><Name Value="vox"/><IsWarped Value="true"/><WarpMode Value="4"/><PitchCoarse Value="-2"/>
<SampleRef><FileRef><RelativePath Value="Samples/Imported/vox 96 BPM.wav"/><Name Value="vox 96 BPM.wav"/></FileRef></SampleRef><WarpMarkers><WarpMarker SecTime="0" BeatTime="0"/><WarpMarker SecTime="1" BeatTime="1.6"/></WarpMarkers></AudioClip></Events></ArrangerAutomation></Sample></MainSequencer></AudioTrack>
<MidiTrack Id="4"><Name><EffectiveName Value="Pluck"/></Name><DeviceChain>{mix(0.9)}<DeviceChain><Devices><OriginalSimpler><On><Manual Value="true"/></On><Player><Reverse><Manual Value="false"/></Reverse></Player><SampleRef><FileRef><Name Value="pluck.wav"/></FileRef></SampleRef></OriginalSimpler></Devices></DeviceChain></DeviceChain>
<MainSequencer><ClipTimeable><ArrangerAutomation><Events>{midi(16, 24)}</Events></ArrangerAutomation></ClipTimeable></MainSequencer></MidiTrack>
<ReturnTrack Id="5"><Name><EffectiveName Value="A-Reverb"/></Name><DeviceChain>{mix(1)}<DeviceChain><Devices><Reverb><On><Manual Value="true"/></On><Mix><Manual Value="0.5"/></Mix></Reverb></Devices></DeviceChain></DeviceChain></ReturnTrack>
</Tracks></LiveSet></Ableton>"""
    als = proj / "Test.als"
    with gzip.open(als, "wb") as f:
        f.write(xml.encode("utf-8"))
    res = analyze_als(str(als))
    md = Path(res["out_md"]).read_text(encoding="utf-8")
    checks = {
        "scale": "G# Minor" in md, "plugin_name": "Serum 2 [VST3]" in md, "kv_juce": "cutoff=0.37" in md,
        "kv_zlib": "osc1_wave=3" in md, "placeholder": "Platzhalter 0.123" in md, "eq": "B1[m1]:186Hz(-15.0dB" in md,
        "session": "Szene 1 (Intro)" in md, "freeze": "POST-FX (Freeze" in md, "preaudio": "PRE-FX" in md,
        "sidechain": "Sidechain `AN / Lead`" in md, "send_name": "(A-Reverb)" in md, "auto": "Serum 2:Cutoff" in md,
        "tempo_auto": "Tempo" in md and "140" in md, "dedupe": "(2x)" in md, "24bit": "vox 96 BPM.wav" in md,
        "heatmap": "Spektrogramm" in md, "group": "Melodie" in md, "return_mix": "Mix=0.5" in md,
        "sim": "SIM Arrangement" in md, "mixsim": "Gesamt-Mix (Simulation" in md, "grouped": "gleiche Clips zusammengefasst" in md, "unwarped_bpm": True, "simpler": "Sample: pluck.wav" in md, "rel_resolve": "NICHT GEFUNDEN" not in md,
    }
    return res, md, checks, tmp


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        r, md, checks, tmp = selftest()
        bad = [k for k, v in checks.items() if not v]
        print("SELFTEST", "OK" if not bad else f"FEHLER: {bad}", f"({r['size_kb']:.1f} KB)")
        shutil.rmtree(tmp, ignore_errors=True)
        sys.exit(0 if not bad else 1)
    elif len(sys.argv) > 1:
        f = find_als(sys.argv[1])
        if not f:
            print("Keine .als gefunden")
            sys.exit(1)
        print(analyze_als(f)["out_md"])


analyze_als_to_markdown = analyze_als

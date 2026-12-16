#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AbletonSpaceDrop v6.8 - Auto-Bounce mit Sicherheitspruefungen, Abbruch-Erkennung und Fallback.

- Aendert die .als NIEMALS selbst (nur Abletons eigenes Cmd+S und Shift+Cmd+R).
- Tasten werden nur gesendet, wenn macOS die Freigabe wirklich erteilt hat (AXIsProcessTrusted).
- Weitere Tasten (Export bestaetigen, Pfad eintippen) gibt es nur, wenn das jeweilige Live-Fenster nachweislich offen ist.
  Ist das nicht erkennbar, wechselt die App in den Hilfsmodus: Fenster offen lassen, du klickst selbst auf Export.
- Abbruch: eigener Dialog 'Abbrechen' und Erkennung, wenn Live das Fenster schliesst, ohne Dateien zu schreiben.
"""
import gzip
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ACCESSIBILITY_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
AUDIO_EXTS = {".wav", ".aif", ".aiff", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".caf"}
SKIP_DIRS = {"Samples", "Backup", "Ableton Project Info", "archiv", ".git", "__pycache__"}


def _osascript(script, timeout=15):
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return False, "", str(exc)


def _ax_trusted(prompt=False):
    """Fragt macOS, ob DIESER Prozess Bedienungshilfen nutzen darf (mit optionalem System-Dialog)."""
    try:
        import ctypes
        ax = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        if not prompt:
            return bool(ax.AXIsProcessTrusted())
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        key = ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckOptionPrompt")
        val = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue")
        kcb = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
        vcb = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
        cf.CFDictionaryCreate.restype = ctypes.c_void_p
        cf.CFDictionaryCreate.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                          ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
        d = cf.CFDictionaryCreate(None, (ctypes.c_void_p * 1)(key.value), (ctypes.c_void_p * 1)(val.value), 1, kcb, vcb)
        ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
        ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
        return bool(ax.AXIsProcessTrustedWithOptions(d))
    except Exception:
        return None


def check_accessibility():
    t = _ax_trusted(prompt=False)
    if t is True:
        return True, ""
    if t is False:
        _ax_trusted(prompt=True)
        return False, "Bedienungshilfen nicht erlaubt"
    return True, ""


def _is_permission_error(err):
    e = (err or "").lower()
    return any(k in e for k in ("1002", "not allowed to send keystrokes", "assistive", "-25211", "-1743", "not authorized"))


def open_accessibility_settings():
    try:
        subprocess.run(["open", ACCESSIBILITY_URL], check=False)
    except Exception:
        pass


PERMISSION_TEXT = (
    "ACCESSIBILITY_REQUIRED|"
    "macOS erlaubt AbletonSpaceDrop noch nicht, Tasten zu senden (einmalige Freigabe).\n\n"
    "1. Datenschutz & Sicherheit -> Bedienungshilfen: Schalter bei 'AbletonSpaceDrop' (und 'python3') auf AN.\n"
    "   Nicht in der Liste? Auf '+' klicken, dann ~/Applications -> AbletonSpaceDrop.app waehlen.\n"
    "2. AbletonSpaceDrop beenden (Cmd+Q) und neu starten.\n"
    "3. Auto-Bounce erneut klicken; eine Automations-Abfrage ('System Events steuern') mit Erlauben bestaetigen.\n\n"
    "Ohne Freigabe: In Ableton Shift+Cmd+R druecken, exportieren, dann hier nur analysieren."
)


def find_running_ableton():
    ok, out, _ = _osascript('tell application "System Events" to get name of every process whose name contains "Live"')
    if not ok or not out:
        return None
    for nm in [x.strip() for x in out.split(",")]:
        if "ableton live" in nm.lower() or nm.lower() == "live":
            return nm
    return out.split(",")[0].strip()


def _dialog_count(proc):
    """Anzahl Live-Fenster plus Sheets (None = nicht auslesbar). Steigt, wenn ein Dialog aufgeht."""
    script = ('tell application "System Events"\n tell process "%s"\n set n to count of windows\n repeat with w in windows\n'
              ' try\n set n to n + (count of sheets of w)\n end try\n end repeat\n return n\n end tell\nend tell' % proc)
    ok, out, _ = _osascript(script, 8)
    try:
        return int(out) if ok else None
    except ValueError:
        return None


def _keys(proc, body, timeout=25):
    script = ('tell application "System Events"\n tell process "%s"\n set frontmost to true\n delay 0.4\n%s\n end tell\nend tell' % (proc, body))
    ok, _, err = _osascript(script, timeout)
    return ok, err


def _read_brace(als_path):
    """(Start, Laenge, Songende) der Loop-Klammer in Beats aus der frisch gespeicherten .als (nur lesen)."""
    try:
        raw = Path(als_path).read_bytes()
        root = ET.fromstring(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
        tr = root.find("LiveSet/Transport")
        st = float(tr.find("LoopStart").get("Value"))
        ln = float(tr.find("LoopLength").get("Value"))
        end = 0.0
        for e in root.iter("CurrentEnd"):
            try:
                end = max(end, float(e.get("Value")))
            except (TypeError, ValueError):
                pass
        return st, ln, end
    except Exception:
        return None


_TABFOCUS_SCRIPT = (
    'tell application "System Events"\n tell process "%s"\n try\n set mi to menu item "Use Tab Key to Move Focus" of menu "Navigate" of menu bar 1\n'
    ' set m to value of attribute "AXMenuItemMarkChar" of mi\n if m is missing value or m is "" then\n click mi\n return "enabled"\n end if\n return "already"\n'
    ' on error\n return "error"\n end try\n end tell\nend tell'
)


def _ensure_tab_focus(proc):
    """Stellt sicher, dass Navigate > Use Tab Key to Move Focus in Live aktiv ist (Menueleiste ist fuer macOS lesbar)."""
    ok, out, _ = _osascript(_TABFOCUS_SCRIPT % proc, 10)
    return ok and out in ("already", "enabled")


def _bbs_start(beats):
    """Beat-Position (0-basiert) -> Bar, Beat, Sechzehntel (1-basiert) wie in Lives Render-Start-Feld."""
    bar = int(beats // 4) + 1
    beat = int(beats % 4) + 1
    six = int(round((beats % 1) * 4)) + 1
    if six > 4:
        six = 1
        beat += 1
    if beat > 4:
        beat = 1
        bar += 1
    return bar, beat, six


def _bbs_length(beats):
    """Laenge in Beats -> Bars, Beats, Sechzehntel (0-basiert) wie im Render-Length-Feld."""
    bars = int(beats // 4)
    beat = int(beats % 4)
    six = int(round((beats % 1) * 4))
    if six > 3:
        six = 0
        beat += 1
    if beat > 3:
        beat = 0
        bars += 1
    return bars, beat, six


def _fill_body(brace):
    """AppleScript-Tasten fuer das Export-Fenster (Tab-Fokus): Rendered Track = All Individual Tracks, optional Start/Laenge.
    Reihenfolge laut Test: Fokus startet auf Export, Tab -> Cancel, Tab -> Rendered Track, Tab -> Render Start, Tab -> Render Length.
    Zahlenfelder: Ziffern tippen, '.' springt zum naechsten Teilfeld (Bar.Beat.16tel), Return bestaetigt (Live-Handbuch)."""
    d = "  delay 0.25\n"
    tab = "  key code 48\n" + d
    back = "  key code 48 using {shift down}\n" + d
    up = "  key code 126\n  delay 0.12\n"
    down = "  key code 125\n" + d
    ret = "  key code 36\n" + d

    def num(parts):
        out = ""
        for k, p in enumerate(parts):
            out += '  keystroke "%d"\n  delay 0.15\n' % p
            if k < 2:
                out += '  keystroke "."\n  delay 0.15\n'
        return out + ret

    body = tab + tab + up * 4 + down
    steps_back = 2
    if brace:
        st, ln = brace
        body += tab + num(_bbs_start(st)) + tab + num(_bbs_length(ln))
        steps_back = 4
    return body + back * steps_back


def _audio_state(als_path, out_dir):
    proj, od = Path(als_path).parent, Path(out_dir)
    dirs = [od, od / "bounces", proj]
    if proj.is_dir():
        dirs += [s for s in proj.iterdir() if s.is_dir() and s != od and s.name not in SKIP_DIRS and not s.name.startswith(".")]
    state = {}
    for d in dirs:
        if d.is_dir():
            for f in d.iterdir():
                try:
                    if f.is_file() and f.suffix.lower() in AUDIO_EXTS and not f.name.startswith("."):
                        st = f.stat()
                        state[str(f)] = (st.st_mtime, st.st_size)
                except OSError:
                    pass
    return state


def _new_files(before, now):
    return {p: v for p, v in now.items() if p not in before or v[0] > before[p][0] + 0.5 or v[1] != before[p][1]}


class _CancelDialog:
    """Eigenes 'Abbrechen'-Fenster (osascript), das parallel laeuft und per poll() abgefragt wird."""

    def __init__(self, text):
        self.text, self.p = text, None

    def start(self):
        t = self.text.replace("\\", "\\\\").replace('"', '\\"')
        script = 'display dialog "%s" with title "AbletonSpaceDrop Auto-Bounce" buttons {"Abbrechen"} default button 1 giving up after 3600' % t
        try:
            self.p = subprocess.Popen(["osascript", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except Exception:
            self.p = None

    def cancelled(self):
        if self.p is None or self.p.poll() is None:
            return False
        try:
            out, err = self.p.communicate(timeout=1)
        except Exception:
            return True
        return "gave up:true" not in (out or "")

    def close(self):
        if self.p is not None and self.p.poll() is None:
            try:
                self.p.terminate()
            except Exception:
                pass


def trigger_ableton_bounce(als_path, out_dir, status_cb=None):
    """Cmd+S, Shift+Cmd+R, optional Export bestaetigen; wartet auf Dateien. Gibt (ok, Nachricht) zurueck."""
    log = status_cb or (lambda m: None)
    if sys.platform != "darwin":
        return False, "Auto-Bounce ist nur auf macOS verfuegbar."
    if not check_accessibility()[0]:
        open_accessibility_settings()
        return False, PERMISSION_TEXT
    proc = find_running_ableton()
    if not proc:
        return False, "Ableton Live laeuft nicht.\nOeffne dein Projekt in Live und klicke danach erneut auf Auto-Bounce."

    od = Path(out_dir)
    bdir = od / "bounces"
    bdir.mkdir(parents=True, exist_ok=True)
    before = _audio_state(als_path, out_dir)

    log("Speichere das Projekt in Live (Cmd+S) ...")
    ok, err = _keys(proc, '  keystroke "s" using {command down}\n  delay 1.2')
    if not ok:
        if _is_permission_error(err):
            _ax_trusted(prompt=True)
            open_accessibility_settings()
            return False, PERMISSION_TEXT
        return False, "Ableton-Steuerung fehlgeschlagen: " + err
    brace = _read_brace(als_path)
    if brace and brace[1] >= 8.0 and brace[1] < brace[2] - 4.0:
        st, ln, _end = brace
        log(f"Setze die Loop-Klammer Takt {st / 4 + 1:g} bis {(st + ln) / 4 + 1:g} als Auswahl (Cmd+Shift+L, Arrangement-Ansicht noetig) ...")
        _keys(proc, '  keystroke "l" using {command down, shift down}\n  delay 0.6')
    else:
        log("Loop-Klammer deckt (fast) den ganzen Song oder ist kuerzer als 2 Takte: es wird der ganze Song gerendert.")
    tab_ok = _ensure_tab_focus(proc)
    log("Tab-Navigation in Live: " + ("aktiv" if tab_ok else "nicht pruefbar (Navigate-Menue)"))
    base = _dialog_count(proc)

    log("Oeffne das Export-Fenster (Shift+Cmd+R) ...")
    ok, err = _keys(proc, '  keystroke "r" using {command down, shift down}')
    if not ok:
        return False, "Export-Fenster liess sich nicht oeffnen: " + err

    seen = False
    if base is not None:
        for _ in range(12):
            time.sleep(0.4)
            n = _dialog_count(proc)
            if n is not None and n > base:
                seen = True
                break
    log("Export-Fenster erkannt: " + ("ja" if seen else "nein (Live-Fenster ist fuer macOS nicht auslesbar)"))

    auto = False
    still_open = False
    if seen:
        n_now = _dialog_count(proc)
        still_open = n_now is not None and n_now > base
        if not still_open:
            log("Das Export-Fenster ist schon wieder zu (in Live abgebrochen?): es wird nichts weiter gesendet.")
    if seen and still_open:
        ok = False
        if tab_ok:
            fill = (brace[0], brace[1]) if (brace and brace[1] >= 8.0 and brace[1] < brace[2] - 4.0) else None
            if fill:
                log("Tastatur: Rendered Track = All Individual Tracks, Start %d.%d.%d, Laenge %d.%d.%d ..." % (_bbs_start(fill[0]) + _bbs_length(fill[1])))
            else:
                log("Tastatur: Rendered Track = All Individual Tracks (ganzer Song) ...")
            ok, _ = _keys(proc, _fill_body(fill), timeout=90)
            if ok:
                log("Bestaetige den Export (Fokus auf Export, Return) ...")
                ok, _ = _keys(proc, "  key code 36")
        else:
            log("Tab-Navigation nicht aktiv: es wird nichts automatisch bestaetigt, bitte Einstellungen im Export-Fenster selbst pruefen.")
        panel = False
        if ok:
            time.sleep(1.5)
            for _ in range(10):
                n = _dialog_count(proc)
                if n is not None and n > base:
                    panel = True
                    break
                time.sleep(0.5)
        if panel:
            bstr = str(bdir).replace("\\", "\\\\").replace('"', '\\"')
            stem = Path(als_path).stem.replace("\\", "\\\\").replace('"', '\\"')
            body = ('  keystroke "g" using {command down, shift down}\n  delay 0.6\n  keystroke "%s"\n  delay 0.4\n  key code 36\n  delay 0.6\n'
                    '  keystroke "%s"\n  delay 0.3\n  key code 36\n  delay 0.6\n'
                    '  try\n   if exists sheet 1 of window 1 then key code 36\n  end try' % (bstr, stem))
            ok, _ = _keys(proc, body)
            auto = ok
        else:
            log("Kein Speichern-Fenster erkannt: nichts weiter getippt (Export evtl. in Live abgebrochen).")

    if auto:
        text = "Ableton rendert in den Ordner _SpaceDrop/bounces.\nAbbrechen beendet das Warten (den Live-Export brichst du in Live selbst ab)."
    else:
        text = ("Bitte im Export-Fenster von Ableton:\n1. Rendered Track: All Individual Tracks\n2. File Type: WAV, Bit Depth: 24\n"
                "3. Export klicken (Ordner: _SpaceDrop/bounces oder dein Projektordner)\nSpaceDrop analysiert danach automatisch. Abbrechen beendet das Warten.")
    dlg = _CancelDialog(text)
    dlg.start()
    log("Warte auf die gerenderten Dateien ..." if auto else "Warte darauf, dass du in Live auf Export klickst ...")

    t0 = time.time()
    last_sig, stable_since, gone_since, last_probe = None, None, None, 0.0
    need_stable = 3.0 if seen else 10.0
    try:
        while True:
            time.sleep(1.0)
            if dlg.cancelled():
                return False, "Auto-Bounce abgebrochen. Es wurde nichts analysiert; die Projektdatei ist unveraendert."
            new = _new_files(before, _audio_state(als_path, out_dir))
            if new:
                sig = sorted((p, v[1]) for p, v in new.items())
                if sig != last_sig:
                    last_sig, stable_since = sig, time.time()
                    continue
                busy = False
                if seen:
                    n = _dialog_count(proc)
                    busy = n is not None and base is not None and n > base
                if not busy and time.time() - stable_since >= need_stable:
                    return True, f"{len(new)} Datei(en) von Ableton gerendert."
                if time.time() - t0 > 3600:
                    return False, "Der Export dauert ungewoehnlich lange; Wartezeit nach 60 Minuten beendet."
                continue
            if seen and time.time() - last_probe >= 2.0:
                last_probe = time.time()
                n = _dialog_count(proc)
                if n is not None and base is not None and n <= base:
                    gone_since = gone_since or time.time()
                    if time.time() - gone_since >= 12.0:
                        return False, "In Ableton wurde abgebrochen: Das Export-Fenster ist zu und es wurden keine Dateien geschrieben."
                else:
                    gone_since = None
            if time.time() - t0 > 240:
                return False, "Innerhalb von 4 Minuten ist keine neue Audio-Datei entstanden (in Ableton evtl. abgebrochen)."
    finally:
        dlg.close()


try:  # aktiviert die robuste Bounce-Analyse (spacedrop_bounce.py), falls vorhanden
    import spacedrop_bounce as _bounce
    import spacedrop_v6 as _v6
    _bounce.install(_v6)
    _orig_fb = _bounce.find_bounces
    _LOSSY = {".mp3", ".m4a", ".aac", ".ogg", ".opus"}

    def _find_without_lossy_duplicates(als_path, out_dir):
        files = _orig_fb(als_path, out_dir)
        lossless = {Path(f).stem for f in files if Path(f).suffix.lower() not in _LOSSY}
        return [f for f in files if Path(f).suffix.lower() not in _LOSSY or Path(f).stem not in lossless]

    _bounce.find_bounces = _find_without_lossy_duplicates
except Exception:
    pass

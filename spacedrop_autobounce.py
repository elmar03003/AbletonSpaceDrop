#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AbletonSpaceDrop v6.6 - Auto-Bounce mit Sicherheitspruefungen, Abbruch-Erkennung und Fallback.

- Aendert die .als NIEMALS selbst (nur Abletons eigenes Cmd+S und Shift+Cmd+R).
- Tasten werden nur gesendet, wenn macOS die Freigabe wirklich erteilt hat (AXIsProcessTrusted).
- Weitere Tasten (Export bestaetigen, Pfad eintippen) gibt es nur, wenn das jeweilige Live-Fenster nachweislich offen ist.
  Ist das nicht erkennbar, wechselt die App in den Hilfsmodus: Fenster offen lassen, du klickst selbst auf Export.
- Abbruch: eigener Dialog 'Abbrechen' und Erkennung, wenn Live das Fenster schliesst, ohne Dateien zu schreiben.
"""
import subprocess
import sys
import time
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
        log("Bestaetige den Export mit den zuletzt in Live gesetzten Einstellungen ...")
        ok, _ = _keys(proc, "  key code 36")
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
except Exception:
    pass

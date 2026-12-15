#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''AbletonSpaceDrop v6.4 - 1-Klick Auto-Bounce + Analyse (macOS GUI-Automation mit Fallbacks).

Sicherheit:
- Aendert die .als-Datei NIEMALS direkt (ruft nur Abletons eigenes Cmd+S und Shift+Cmd+R auf).
- Prueft zuerst macOS Bedienungshilfen (Accessibility) und oeffnet bei Bedarf direkt die richtigen Systemeinstellungen.
- Wenn Auto-Bounce nicht moeglich ist (z. B. Ableton laeuft nicht oder Export-Dialog abgebrochen),
  faellt es sauber auf eine reine Analyse oder eine klare Schritt-fuer-Schritt-Anleitung zurueck.
'''
import os
import subprocess
import sys
import time
from pathlib import Path

ACCESSIBILITY_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"


def _osascript(script, timeout=15):
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return False, "", str(exc)


def check_accessibility():
    '''Prueft, ob System Events Tastatursteuerung (Bedienungshilfen) erlaubt ist.'''
    ok, out, err = _osascript('tell application "System Events" to get UI elements enabled')
    if ok and out.lower() == "true":
        return True, ""
    ok2, _, err2 = _osascript('tell application "System Events" to get name of first process whose frontmost is true')
    if ok2:
        return True, ""
    return False, err or err2 or "Bedienungshilfen nicht aktiviert"


def open_accessibility_settings():
    '''Oeffnet direkt Systemeinstellungen -> Datenschutz & Sicherheit -> Bedienungshilfen.'''
    try:
        subprocess.run(["open", ACCESSIBILITY_URL], check=False)
    except Exception:
        pass


def find_running_ableton():
    '''Findet den exakten Prozessnamen einer laufenden Ableton Live Instanz (Live 11/12 Suite/Standard/Intro/Trial).'''
    ok, out, _ = _osascript('tell application "System Events" to get name of every process whose name contains "Live"')
    if not ok or not out:
        return None
    for nm in [x.strip() for x in out.split(",")]:
        if "ableton live" in nm.lower() or nm.lower() == "live":
            return nm
    return out.split(",")[0].strip() if out else None


def trigger_ableton_bounce(als_path, out_dir, status_cb=None):
    '''Fuehrt Cmd+S und Shift+Cmd+R -> Enter in Ableton Live aus und wartet auf neue Bounces.'''
    log = status_cb or (lambda m: None)
    if sys.platform != "darwin":
        return False, "Auto-Bounce ist nur auf macOS verfuegbar."

    ok_acc, _ = check_accessibility()
    if not ok_acc:
        open_accessibility_settings()
        return False, (
            "ACCESSIBILITY_REQUIRED|"
            "macOS Bedienungshilfen (Accessibility) sind fuer AbletonSpaceDrop noch nicht erlaubt.\n\n"
            "Ich habe dir die richtigen Systemeinstellungen gerade geoeffnet!\n"
            "So aktivierst du es in 5 Sekunden:\n"
            "1. Klicke unten links ggf. auf das Schloss (Passwort/Touch ID).\n"
            "2. Zieh 'AbletonSpaceDrop.app' aus deinem Programme-Ordner direkt in die Liste\n"
            "   (oder schalte den Schalter neben AbletonSpaceDrop / Python / Terminal auf AN).\n"
            "3. Starte den Auto-Bounce danach einfach nochmal."
        )

    proc = find_running_ableton()
    if not proc:
        return False, (
            "Ableton Live laeuft gerade nicht.\n"
            "Oeffne dein Projekt in Ableton Live und klicke danach erneut auf Auto-Bounce."
        )

    bdir = Path(out_dir) / "bounces"
    bdir.mkdir(parents=True, exist_ok=True)
    before = {f.name: f.stat().st_mtime for f in bdir.glob("*") if f.is_file()}
    before_root = {f.name: f.stat().st_mtime for f in Path(out_dir).glob("*") if f.is_file()}
    before_proj = {f.name: f.stat().st_mtime for f in Path(als_path).parent.glob("*") if f.is_file()}

    log(f"Aktiviere {proc} & speichere Projekt (Cmd+S)...")
    bdir_str = str(bdir).replace("\\", "\\\\").replace('"', '\\"')
    als_stem = Path(als_path).stem.replace("\\", "\\\\").replace('"', '\\"')
    lines = [
        'tell application "System Events"',
        f'  tell process "{proc}"',
        '    set frontmost to true',
        '    delay 0.4',
        '    keystroke "s" using {command down}',
        '    delay 1.0',
        '    keystroke "r" using {command down, shift down}',
        '    delay 1.2',
        '    key code 36',
        '    delay 1.2',
        '    keystroke "g" using {command down, shift down}',
        '    delay 0.6',
        f'    keystroke "{bdir_str}"',
        '    delay 0.4',
        '    key code 36',
        '    delay 0.6',
        f'    keystroke "{als_stem}"',
        '    delay 0.3',
        '    key code 36',
        '    delay 0.5',
        '    try',
        '      if exists sheet 1 of window 1 then',
        '        key code 36',
        '      end if',
        '    end try',
        '  end tell',
        'end tell',
    ]
    ok, _, err = _osascript("\n".join(lines), timeout=30)
    if not ok:
        return False, f"Ableton-Steuerung fehlgeschlagen: {err}\nFallback: Druecke in Ableton manuell Shift+Cmd+R -> Export."

    log("Ableton rendert... warte auf fertige Bounces...")
    exts = {".wav", ".aif", ".aiff", ".mp3", ".m4a", ".flac"}
    t0 = time.time()
    last_change = t0
    found_new = False
    sizes = {}
    while time.time() - t0 < 300:
        time.sleep(1.0)
        cur = []
        for d, prev in ((bdir, before), (Path(out_dir), before_root), (Path(als_path).parent, before_proj)):
            if not d.is_dir():
                continue
            for f in d.iterdir():
                if f.is_file() and f.suffix.lower() in exts:
                    mt = f.stat().st_mtime
                    sz = f.stat().st_size
                    if mt > prev.get(f.name, 0) + 0.5:
                        found_new = True
                        if sizes.get(str(f)) != sz:
                            sizes[str(f)] = sz
                            last_change = time.time()
                        cur.append(f)
        if found_new and (time.time() - last_change) >= 2.5:
            log(f"{len(cur)} neue Bounce-Datei(en) fertig!")
            return True, f"{len(cur)} Bounce(s) erfolgreich von Ableton gerendert."
        if not found_new and (time.time() - t0) > 25:
            log("Warte auf Ableton-Export (falls ein Dialog offen ist, kurz Enter druecken)...")
    if found_new:
        return True, "Bounce abgeschlossen (Timeout-Ende)."
    return False, "Keine neuen Bounces innerhalb von 5 Min erkannt. Du kannst in Ableton einfach manuell Shift+Cmd+R druecken."

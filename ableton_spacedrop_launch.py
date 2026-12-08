#!/usr/bin/env python3
"""Startet die AbletonSpaceDrop-GUI mit der v6-Erweiterung (spacedrop_v6.py).
Aufruf (vom .app-Launcher): python ableton_spacedrop_launch.py <pfad/ableton_spacedrop_gui.py> [args]
Schlaegt das Laden von v6 fehl, laeuft die GUI unveraendert mit dem 5.1.x-Core weiter."""
import runpy
import sys
from pathlib import Path

app = Path(__file__).resolve().parent
sys.path.insert(0, str(app))
try:
    import ableton_spacedrop_core as core
    import spacedrop_v6
    spacedrop_v6.install(core)
except Exception as exc:  # nie den App-Start verhindern
    print("spacedrop_v6 nicht geladen:", exc, file=sys.stderr)
gui = sys.argv[1] if len(sys.argv) > 1 else str(app / "ableton_spacedrop_gui.py")
sys.argv = [gui] + sys.argv[2:]
runpy.run_path(gui, run_name="__main__")

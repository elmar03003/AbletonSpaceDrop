# Changelog

## 6.3.0 - 2026-12-15

- **All-Tracks-Bounce-Matrix:** Erkennt bis zu 64 Audio-Bounces (Master + alle Einzelspuren, Gruppen & Returns) in jedem gaengigen Format (WAV, AIFF, MP3, M4A, AAC, FLAC, OGG, OPUS, CAF via macOS `afconvert` / `ffmpeg`) — egal ob in `_SpaceDrop/`, `_SpaceDrop/bounces/`, direkt im Projektordner oder in einem Unterordner neben `_SpaceDrop`.
- **Kompakte Stem-Klang-Tabelle:** Fasst alle Spuren in einer uebersichtlichen Markdown-Tabelle (Peak, RMS/LUFS, Crest, Clipping, Stereokorrelation, Side/Mid, 6-Band-Spektrum) im Snapshot und `*_BRIEF.md` zusammen und speichert alle Detaildaten inkl. 8-Takt-Verlauf in `SNAPSHOT_*.json`.

## 6.2.0 - 2026-12-15

- **Auto-Bounce-Analyse:** Erkennt automatisch WAV-, AIFF-, MP3- und M4A-Bounces in `_SpaceDrop/`, `_SpaceDrop/bounces/` oder im Projektordner und schreibt den echten Post-FX-Mix-Klang (Peak, RMS/ca. LUFS, Crest-Faktor, Clipping, Stereokorrelation, Side/Mid, 6-Band-Frequenz-Vibe und 8-Takt-Verlauf) direkt in den Snapshot und ins kompakte `*_BRIEF.md`.

## 6.1.0 - 2026-12-15

- **Bugfix Simpler-Zahlen:** `_f(v, 0)` schneidet bei ganzen Zahlen keine Nullen mehr ab (`8000 Hz`, `600 ms`, `200 ms` statt `8 Hz`, `6 ms`, `2 ms`).
- **Clip-Automation aufgeloest:** Ziel-IDs werden ueber die Parameter-Map in echte Parameternamen aufgeloest inkl. Wertebereich (z.B. `Omnisphere:Cutoff, 2 Punkte, Bereich 0.2..0.8`).
- **Zwei-Schichten-Export:** Neben dem Voll-Snapshot entsteht automatisch ein kompaktes KI-Briefing (`SNAPSHOT_*_BRIEF.md`, ~8-15 KB) sowie eine erweiterte `SNAPSHOT_*.json` inkl. aller Roh-Noten und Glide-Details fuer gezielte Python-Abfragen.

## 6.0.0 - 2026-12-08

Added as an extension module (`spacedrop_v6.py`). The 5.1.x core is unchanged; `ableton_spacedrop_launch.py` loads the extension at start-up. If the extension fails to load, the app simply runs as 5.1.7.

- Per-note pitch curves (glides): the harmony table, the out-of-key check and the track simulation use the target pitch after the glide; a new section lists every glide.
- MPE flags per device, full Simpler filter/amp/pitch values with units, EQ Eight mode names, Max for Live device names.
- Plugin parameter scaling table (`PLUGIN_RANGES`), e.g. EchoBoy Feedback raw 0.224 = 0.28 in the plugin.
- Clip integrity: loops cut off by the clip end, notes behind the clip end, overlapping clips, clip envelopes.
- Transport (loop brace, punch) and send pre/post mode.
- Snapshot diff: `SNAPSHOT_*.json` next to every snapshot and a section "Aenderungen seit letztem Snapshot".
- Coverage section: data that exists in the .als but is not evaluated.
- Installer: backs up the previous app to `app_backup_<date>`, runs a v6 self-test and removes the extension if the test fails.

## 5.1.7

Harmony timeline with chord names, tempo-automation aware spectrogram axis.

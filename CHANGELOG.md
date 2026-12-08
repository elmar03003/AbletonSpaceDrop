# Changelog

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

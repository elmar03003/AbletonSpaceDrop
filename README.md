<div align="center">

# AbletonSpaceDrop

**Drop any Ableton Live project → get a complete, AI-ready snapshot for Perplexity Spaces.**

*Native macOS drag-and-drop app · 100% local · reads your `.als` directly · MIDI, harmony, mixer, automations & spectrograms for every track · no bouncing*

[English](README.md) · [Deutsch](README.de.md) · [Live Page](https://elmar03003.github.io/AbletonSpaceDrop/)

<br/>

<img src="assets/ableton-spacedrop-preview.svg" alt="AbletonSpaceDrop macOS App Preview" width="760"/>

</div>

---

## Why AbletonSpaceDrop?

You are mid-track and want a second pair of ears: *"Why does my chorus feel thin?"*, *"Which chords are in my drop?"*, *"Is my sidechain set up right?"* An AI can only answer if it actually knows your project. Screenshots show one window at a time and miss most of the session.

**AbletonSpaceDrop** reads your saved Live Set (`.als`) locally and writes one clean Markdown file that you drop into a **Perplexity Space**. From then on you can ask about your *real* project, not a guess:

- **Harmony & melody:** every MIDI note per clip, chord names (heuristic) and a 2-bar harmony timeline.
- **Arrangement:** locators, scenes, energy per 8-bar block, which tracks play when, tempo automation.
- **Mixing:** levels, pan, groups, sends, routing, sidechain sources, EQ Eight bands, stock device settings.
- **Plugins:** names, order, on/off state, preset names and every parameter that Live or the plugin exposes.
- **Automation:** device on/off, filters, sends, volume and more, with the bars where they happen.
- **Sound:** peak / RMS / approx. LUFS, band energy, ASCII spectrogram and key estimate for **every track**, without bouncing.

---

## Before vs. After

| Without AbletonSpaceDrop | With AbletonSpaceDrop |
|---|---|
| Screenshot of one window, the AI guesses the rest | One Markdown snapshot of the whole project |
| "What key / chords is this?" → you type notes by hand | Notes, chord guesses and harmony timeline included |
| Bounce every track to get a spectrum | Spectrogram per track is simulated from project data automatically |
| Frozen tracks must be exported manually | Freeze files are picked up and analysed automatically (post-FX) |
| Old exports pile up | New snapshot replaces the old one, older ones go to `archiv/` |
| Manual cleanup after upload | One click **„Hochgeladen → Löschen“** moves the snapshot to Trash |

---

## Install on macOS (1 command)

Open **Terminal** and run:

```bash
curl -fsSL https://raw.githubusercontent.com/elmar03003/AbletonSpaceDrop/main/install.sh | zsh
```

The installer:
1. Creates an isolated Python environment in `~/Library/Application Support/AbletonSpaceDrop/venv` (no `sudo`, your system Python stays untouched).
2. Installs `Pillow`, `numpy` and `pyobjc-framework-Cocoa` into that environment.
3. Runs a built-in self-test.
4. Creates **`~/Applications/AbletonSpaceDrop.app`** (with icon) and launches it.

> **Requirements:** macOS with `python3` (if missing: `xcode-select --install`). Ableton Live 11 or 12 projects (`.als`).

### Update

Run the install command again. It overwrites the app and keeps your snapshots.

---

## Uninstall

One command in **Terminal**:

```bash
curl -fsSL https://raw.githubusercontent.com/elmar03003/AbletonSpaceDrop/main/uninstall.sh | zsh
```

Or manually:

```bash
pkill -f ableton_spacedrop_gui.py
rm -rf "$HOME/Applications/AbletonSpaceDrop.app"
rm -rf "$HOME/Library/Application Support/AbletonSpaceDrop"
rm -f  "$HOME/Library/Logs/AbletonSpaceDrop.log"
```

If the app is pinned in the Dock, drag its icon out. Your Ableton projects and the generated `_SpaceDrop` folders (next to each project) are **not** touched. Delete them yourself if you no longer need them. If a project folder was not writable, snapshots are in `~/Documents/AbletonSpaceDrop`.

---

## 3-Step Workflow

1. **Save** your project in Live (`Cmd+S`), then **drop** the `.als` file or the project folder onto **AbletonSpaceDrop**.
2. **Upload** the new `SNAPSHOT_*.md` from the `_SpaceDrop` folder into your **Perplexity Space** (delete the old snapshot there).
3. **Ask away.** When you are done, click **„Hochgeladen → Löschen“** to move the snapshot to the Trash (your project stays untouched).

Optional: switch on **auto re-export**. The app then exports again about 5 seconds after you save (`Cmd+S`) or after new freeze files appear. It never controls Live and never freezes tracks by itself.

### Example questions for your Space

- *"Which chords does the drop use, and which tone clashes with the bass?"*
- *"Compare the frequency balance of my kick, bass and lead. Where do they mask each other?"*
- *"Is anything above 0 dB? Is my sidechain compressor listening to the right track?"*
- *"Suggest a melody variation for bars 69–85 in the key of the project."*
- *"Which automations run in the build-up, and what is missing for a stronger transition?"*

### What is inside the snapshot?

```text
SNAPSHOT_<Project>_<date>.md
├── Header          tempo (incl. tempo automation), time signature, scale, length
├── Diagnosis       real warnings first, noise condensed
├── Structure       energy per 8-bar block, locators, scenes
├── Harmony         2-bar timeline with tones and chord guesses
├── Mixer matrix    level, pan, group, sends, routing
├── Sound analysis  per-track spectrum / spectrogram + full-mix simulation
├── Master chain    devices and readable settings
└── Track details   devices, automation, all clips with all MIDI notes
```

---

## Privacy, Security & Honest Limits

- **100% local:** no cloud APIs, no telemetry, no automatic upload. You decide what goes into your Space.
- **Saved state only:** the snapshot shows what was saved (`Cmd+S`). Unsaved changes are missing.
- **Plugin settings:** presets are stored in each plugin's own binary format. AbletonSpaceDrop reads what it can (parameters exposed by Live, readable text and key-value data, preset names). Plugins like Pro-Q 4 may stay opaque unless you expose their parameters in Live's *Configure* mode.
- **Spectrograms without freezing are simulations:** MIDI is rendered with a simple synth or sampler approximation and audio clips are placed in time. Plugins, warp stretching, sends and the master chain are not included. Freeze a track and save to get the exact post-FX sound.
- **Chord names are heuristics.** Treat the listed tones as the reliable part.
- **Not included:** MIDI CC, pitch bend and clip envelopes (only their count).
- **Unofficial:** this is an independent community tool. It is not affiliated with or endorsed by Ableton or Perplexity. *Ableton* and *Live* are trademarks of Ableton AG, *Perplexity* of Perplexity AI.

## License

MIT — see [LICENSE](LICENSE).

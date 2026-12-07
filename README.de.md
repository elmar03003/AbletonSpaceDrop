<div align="center">

# AbletonSpaceDrop

**Zieh ein beliebiges Ableton-Live-Projekt rein → bekomme einen kompletten, KI-fertigen Snapshot für Perplexity Spaces.**

*Native macOS-Drag-and-Drop-App · 100 % lokal · liest deine `.als` direkt · MIDI, Harmonie, Mixer, Automationen & Spektrogramme für jede Spur · ohne Bouncen*

[English](README.md) · [Deutsch](README.de.md) · [Live Page](https://elmar03003.github.io/AbletonSpaceDrop/)

<br/>

<img src="assets/ableton-spacedrop-preview.svg" alt="AbletonSpaceDrop macOS App Vorschau" width="760"/>

</div>

---

## Warum AbletonSpaceDrop?

Du steckst mitten im Track und willst ein zweites Paar Ohren: *„Warum klingt mein Refrain dünn?“*, *„Welche Akkorde hat mein Drop?“*, *„Ist mein Sidechain richtig gesetzt?“* Eine KI kann das nur beantworten, wenn sie dein Projekt wirklich kennt. Screenshots zeigen immer nur ein Fenster und lassen den Großteil der Session aus.

**AbletonSpaceDrop** liest dein gespeichertes Live Set (`.als`) lokal und schreibt eine saubere Markdown-Datei, die du in einen **Perplexity Space** ziehst. Danach kannst du Fragen zu deinem *echten* Projekt stellen, nicht zu einer Vermutung:

- **Harmonie & Melodie:** jede MIDI-Note pro Clip, Akkordnamen (Heuristik) und ein Harmonie-Verlauf in 2-Takt-Blöcken.
- **Arrangement:** Locators, Szenen, Energie pro 8-Takt-Block, welche Spuren wann spielen, Tempo-Automation.
- **Mixing:** Pegel, Pan, Gruppen, Sends, Routing, Sidechain-Quellen, EQ-Eight-Bänder, Einstellungen der Ableton-Geräte.
- **Plugins:** Namen, Reihenfolge, An/Aus, Preset-Namen und alle Parameter, die Live oder das Plugin preisgibt.
- **Automationen:** Geräte An/Aus, Filter, Sends, Lautstärke und mehr, mit den Takten, in denen sie passieren.
- **Klang:** Peak / RMS / ca. LUFS, Bandenergie, ASCII-Spektrogramm und Tonart-Schätzung für **jede Spur**, ohne Bouncen.

---

## Vorher / Nachher

| Ohne AbletonSpaceDrop | Mit AbletonSpaceDrop |
|---|---|
| Screenshot von einem Fenster, die KI rät den Rest | Ein Markdown-Snapshot des ganzen Projekts |
| „Welche Tonart / Akkorde?“ → du tippst Noten von Hand | Noten, Akkord-Vorschläge und Harmonie-Verlauf sind dabei |
| Jede Spur bouncen, um ein Spektrum zu bekommen | Spektrogramm pro Spur wird automatisch aus den Projektdaten simuliert |
| Eingefrorene Spuren müssen manuell exportiert werden | Freeze-Dateien werden automatisch erkannt und analysiert (Post-FX) |
| Alte Exporte sammeln sich an | Neuer Snapshot ersetzt den alten, ältere landen in `archiv/` |
| Aufräumen nach dem Upload per Hand | Ein Klick auf **„Hochgeladen → Löschen“** schiebt den Snapshot in den Papierkorb |

---

## Installation auf macOS (1 Befehl)

Öffne das **Terminal** und führe aus:

```bash
curl -fsSL https://raw.githubusercontent.com/elmar03003/AbletonSpaceDrop/main/install.sh | zsh
```

Der Installer:
1. Legt eine isolierte Python-Umgebung unter `~/Library/Application Support/AbletonSpaceDrop/venv` an (kein `sudo`, dein System-Python bleibt unberührt).
2. Installiert `Pillow`, `numpy` und `pyobjc-framework-Cocoa` in diese Umgebung.
3. Führt einen eingebauten Selbsttest aus.
4. Erstellt **`~/Applications/AbletonSpaceDrop.app`** (mit Icon) und startet sie.

> **Voraussetzungen:** macOS mit `python3` (falls es fehlt: `xcode-select --install`). Ableton-Live-11- oder -12-Projekte (`.als`).

### Update

Führe den Installationsbefehl einfach noch einmal aus. Er überschreibt die App, deine Snapshots bleiben erhalten.

---

## Deinstallation

Ein Befehl im **Terminal**:

```bash
curl -fsSL https://raw.githubusercontent.com/elmar03003/AbletonSpaceDrop/main/uninstall.sh | zsh
```

Oder manuell:

```bash
pkill -f ableton_spacedrop_gui.py
rm -rf "$HOME/Applications/AbletonSpaceDrop.app"
rm -rf "$HOME/Library/Application Support/AbletonSpaceDrop"
rm -f  "$HOME/Library/Logs/AbletonSpaceDrop.log"
```

Ist die App im Dock fixiert, zieh ihr Icon heraus. Deine Ableton-Projekte und die erzeugten `_SpaceDrop`-Ordner (neben jedem Projekt) werden **nicht** angefasst, lösche sie selbst, wenn du sie nicht mehr brauchst. War ein Projektordner nicht beschreibbar, liegen die Snapshots in `~/Documents/AbletonSpaceDrop`.

---

## Ablauf in 3 Schritten

1. **Speichere** dein Projekt in Live (`Cmd+S`) und **zieh** die `.als`-Datei oder den Projektordner auf **AbletonSpaceDrop**.
2. **Lade** die neue `SNAPSHOT_*.md` aus dem Ordner `_SpaceDrop` in deinen **Perplexity Space** hoch (alten Snapshot dort löschen).
3. **Frag los.** Wenn du fertig bist, klick auf **„Hochgeladen → Löschen“**: Der Snapshot wandert in den Papierkorb (dein Projekt bleibt unberührt).

Optional: Schalte den **automatischen Neu-Export** ein. Die App exportiert dann ca. 5 Sekunden nach dem Speichern (`Cmd+S`) oder nach neuen Freeze-Dateien erneut. Sie steuert Live nicht und friert nie selbst Spuren ein.

### Beispiel-Fragen für deinen Space

- *„Welche Akkorde nutzt der Drop und welcher Ton reibt sich mit dem Bass?“*
- *„Vergleiche die Frequenzbalance von Kick, Bass und Lead. Wo maskieren sie sich?“*
- *„Liegt etwas über 0 dB? Hört mein Sidechain-Kompressor auf die richtige Spur?“*
- *„Schlag mir eine Melodie-Variation für Takt 69–85 in der Tonart des Projekts vor.“*
- *„Welche Automationen laufen im Build-up und was fehlt für einen stärkeren Übergang?“*

### Was steht im Snapshot?

```text
SNAPSHOT_<Projekt>_<Datum>.md
├── Kopf            Tempo (inkl. Tempo-Automation), Taktart, Scale, Länge
├── Diagnose        echte Warnungen zuerst, Rauschen zusammengefasst
├── Struktur        Energie pro 8-Takt-Block, Locators, Szenen
├── Harmonie        2-Takt-Verlauf mit Tönen und Akkord-Vorschlägen
├── Mixer-Matrix    Pegel, Pan, Gruppe, Sends, Routing
├── Klang-Analyse   Spektrum / Spektrogramm pro Spur + Gesamt-Mix-Simulation
├── Master-Kette    Geräte und lesbare Einstellungen
└── Spuren im Detail  Geräte, Automationen, alle Clips mit allen MIDI-Noten
```

---

## Datenschutz, Sicherheit & ehrliche Grenzen

- **100 % lokal:** keine Cloud-APIs, keine Telemetrie, kein automatischer Upload. Du entscheidest, was in deinen Space kommt.
- **Nur gespeicherter Stand:** Der Snapshot zeigt, was gespeichert wurde (`Cmd+S`). Ungespeicherte Änderungen fehlen.
- **Plugin-Einstellungen:** Presets liegen im Binärformat des jeweiligen Plugins. AbletonSpaceDrop liest, was geht (von Live freigegebene Parameter, lesbare Text- und Key-Value-Daten, Preset-Namen). Plugins wie Pro-Q 4 bleiben evtl. undurchsichtig, solange du ihre Parameter nicht im *Configure*-Modus von Live freigibst.
- **Spektrogramme ohne Freeze sind Simulationen:** MIDI wird mit einem einfachen Synth bzw. Sampler-Näherung gerendert, Audio-Clips werden zeitlich platziert. Plugins, Warp-Stretching, Sends und Master-Kette sind nicht enthalten. Friere eine Spur ein und speichere, dann bekommst du den exakten Klang nach den Plugins.
- **Akkordnamen sind Heuristiken.** Verlässlich sind die aufgelisteten Töne.
- **Nicht enthalten:** MIDI-CC, Pitch-Bend und Clip-Envelopes (nur deren Anzahl).
- **Inoffiziell:** Dies ist ein unabhängiges Community-Tool und steht in keiner Verbindung zu Ableton oder Perplexity und wird von ihnen nicht unterstützt. *Ableton* und *Live* sind Marken der Ableton AG, *Perplexity* von Perplexity AI.

## Lizenz

MIT — siehe [LICENSE](LICENSE).

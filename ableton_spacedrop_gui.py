#!/usr/bin/env python3
"""AbletonSpaceDrop v6.4 GUI - native macOS AppKit (Liquid-Glass-Vibrancy, SpaceDrop-Stil, Violett)."""
import subprocess
import sys
import threading
import traceback
from pathlib import Path

import AppKit
import objc
from AppKit import (NSAlert, NSApplication, NSButton, NSColor, NSFont, NSImage, NSImageView, NSMenu, NSMenuItem,
                    NSOpenPanel, NSProgressIndicator, NSScrollView, NSTextField, NSTextView, NSVisualEffectView,
                    NSView, NSWindow)
from Foundation import NSAttributedString, NSFileManager, NSMakeRect, NSObject, NSTimer, NSURL
from PyObjCTools import AppHelper

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ableton_spacedrop_core as core
try:
    import spacedrop_autobounce as autobounce
except Exception:
    autobounce = None

ICON_PATH = Path.home() / "Library" / "Application Support" / "AbletonSpaceDrop" / "icon.png"
LOG_FILE = Path.home() / "Library" / "Logs" / "AbletonSpaceDrop.log"
W, H = 680, 800


def const(name, default):
    return getattr(AppKit, name, default)


def label(text, x, top, w, h, size=13.0, bold=False, color=None, center=False, wrap=False):
    tf = NSTextField.wrappingLabelWithString_(text) if wrap else NSTextField.labelWithString_(text)
    tf.setFrame_(NSMakeRect(x, H - top - h, w, h))
    tf.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
    tf.setTextColor_(color or NSColor.labelColor())
    if center:
        tf.setAlignment_(1)
    return tf


def symbol(name, size):
    try:
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
        if img is None:
            return None
        cfg = AppKit.NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, 0.0)
        return img.imageWithSymbolConfiguration_(cfg) or img
    except Exception:
        return None


class DropZoneView(NSView):
    @objc.python_method
    def configure(self, callback):
        self.callback, self.highlight = callback, False
        self.registerForDraggedTypes_([const("NSPasteboardTypeFileURL", "public.file-url"), "NSFilenamesPboardType"])
        self.setWantsLayer_(True)
        self.restyle()

    @objc.python_method
    def restyle(self):
        layer = self.layer()
        if layer is None:
            return
        layer.setCornerRadius_(18.0)
        layer.setBorderWidth_(2.0)
        if self.highlight:
            layer.setBorderColor_(NSColor.systemPurpleColor().CGColor())
            layer.setBackgroundColor_(NSColor.systemPurpleColor().colorWithAlphaComponent_(0.18).CGColor())
        else:
            layer.setBorderColor_(NSColor.tertiaryLabelColor().CGColor())
            layer.setBackgroundColor_(NSColor.controlBackgroundColor().colorWithAlphaComponent_(0.55).CGColor())

    def draggingEntered_(self, sender):
        self.highlight = True
        self.restyle()
        return 1

    def draggingExited_(self, sender):
        self.highlight = False
        self.restyle()

    def prepareForDragOperation_(self, sender):
        return True

    def performDragOperation_(self, sender):
        self.highlight = False
        self.restyle()
        pb = sender.draggingPasteboard()
        paths = []
        try:
            urls = pb.readObjectsForClasses_options_([NSURL], {const("NSPasteboardURLReadingFileURLsOnlyKey", "NSPasteboardURLReadingFileURLsOnlyKey"): True})
            paths = [str(u.path()) for u in (urls or [])]
        except Exception:
            pass
        if not paths:
            try:
                paths = [str(p) for p in (pb.propertyListForType_("NSFilenamesPboardType") or [])]
            except Exception:
                paths = []
        for p in paths:
            f = core.find_als(p)
            if f:
                self.callback(f)
                return True
        return False


class AppController(NSObject):
    @objc.python_method
    def setup(self):
        self.busy, self.last_md, self.last_dir, self.als = False, None, None, None
        self.last_sig, self.pending_sig, self.pending_n, self.run_sig = None, None, 0, None
        self.card_values = {}
        self.build_ui()
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(2.5, self, "tick:", None, True)
        return self

    @objc.python_method
    def card(self, parent, x, key, title, color):
        w, h, top = 148, 74, 396
        box = NSView.alloc().initWithFrame_(NSMakeRect(x, H - top - h, w, h))
        box.setWantsLayer_(True)
        box.layer().setCornerRadius_(14.0)
        box.layer().setBackgroundColor_(NSColor.controlBackgroundColor().colorWithAlphaComponent_(0.6).CGColor())
        num = NSTextField.labelWithString_("0")
        num.setFrame_(NSMakeRect(0, 28, w, 36))
        num.setFont_(NSFont.boldSystemFontOfSize_(28))
        num.setTextColor_(color)
        num.setAlignment_(1)
        cap = NSTextField.labelWithString_(title)
        cap.setFrame_(NSMakeRect(0, 8, w, 18))
        cap.setFont_(NSFont.systemFontOfSize_(11.5))
        cap.setTextColor_(NSColor.secondaryLabelColor())
        cap.setAlignment_(1)
        box.addSubview_(num)
        box.addSubview_(cap)
        parent.addSubview_(box)
        self.card_values[key] = num

    @objc.python_method
    def button(self, parent, title, x, top, w, action, primary=False, enabled=True):
        b = NSButton.alloc().initWithFrame_(NSMakeRect(x, H - top - 34, w, 34))
        b.setTitle_(title)
        b.setBezelStyle_(const("NSBezelStyleRounded", 1))
        b.setTarget_(self)
        b.setAction_(action)
        b.setEnabled_(enabled)
        if primary:
            b.setKeyEquivalent_("\r")
        parent.addSubview_(b)
        return b

    @objc.python_method
    def switch(self, parent, title, top, on=True):
        s = NSButton.alloc().initWithFrame_(NSMakeRect(28, H - top - 22, W - 56, 22))
        s.setButtonType_(const("NSButtonTypeSwitch", 3))
        s.setTitle_(title)
        s.setState_(1 if on else 0)
        parent.addSubview_(s)
        return s

    @objc.python_method
    def build_ui(self):
        style = const("NSWindowStyleMaskTitled", 1) | const("NSWindowStyleMaskClosable", 2) | const("NSWindowStyleMaskMiniaturizable", 4)
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(0, 0, W, H), style, 2, False)
        self.window.setTitle_("Ableton SpaceDrop")
        self.window.center()
        root = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
        root.setMaterial_(21)
        root.setBlendingMode_(0)
        root.setState_(1)
        self.window.setContentView_(root)

        icon = NSImageView.alloc().initWithFrame_(NSMakeRect(26, H - 74, 48, 48))
        if ICON_PATH.exists():
            img = NSImage.alloc().initWithContentsOfFile_(str(ICON_PATH))
            if img is not None:
                icon.setImage_(img)
        root.addSubview_(icon)
        root.addSubview_(label("Ableton SpaceDrop", 84, 26, 540, 30, 23, True))
        root.addSubview_(label("Projekt oder .als reinziehen - Deep-Export mit All-Tracks Auto-Bounce & Spektrogramm.", 84, 58, 560, 18, 12, False, NSColor.secondaryLabelColor()))

        self.drop = DropZoneView.alloc().initWithFrame_(NSMakeRect(28, H - 262, W - 56, 170))
        self.drop.configure(self.start_file)
        root.addSubview_(self.drop)
        dz_icon = NSImageView.alloc().initWithFrame_(NSMakeRect((W - 56) / 2 - 24, 96, 48, 48))
        dimg = symbol("waveform.badge.plus", 38) or symbol("tray.and.arrow.down", 38)
        if dimg is not None:
            dz_icon.setImage_(dimg)
            try:
                dz_icon.setContentTintColor_(NSColor.systemPurpleColor())
            except Exception:
                pass
        self.drop.addSubview_(dz_icon)
        t = NSTextField.labelWithString_("Hier ablegen")
        t.setFrame_(NSMakeRect(0, 58, W - 56, 28))
        t.setFont_(NSFont.boldSystemFontOfSize_(18))
        t.setAlignment_(1)
        self.drop.addSubview_(t)
        s = NSTextField.labelWithString_(".als-Datei oder Projektordner \u00b7 Plugins \u00b7 Automationen \u00b7 MIDI \u00b7 Bounces \u00b7 Freeze")
        s.setFrame_(NSMakeRect(0, 34, W - 56, 18))
        s.setFont_(NSFont.systemFontOfSize_(12))
        s.setTextColor_(NSColor.secondaryLabelColor())
        s.setAlignment_(1)
        self.drop.addSubview_(s)

        self.pick_btn = self.button(root, "Ausw\u00e4hlen \u2026", 28, 282, 108, "chooseFile:", primary=True)
        self.bounce_btn = self.button(root, "Auto-Bounce", 144, 282, 118, "autoBounce:", enabled=(autobounce is not None))
        self.open_btn = self.button(root, "Ordner", 270, 282, 82, "openFolder:", enabled=False)
        self.report_btn = self.button(root, "Snapshot", 360, 282, 92, "openMd:", enabled=False)
        self.delete_btn = self.button(root, "Hochgeladen \u2192 L\u00f6schen", 460, 282, 192, "trashOutput:", enabled=False)

        self.auto = self.switch(root, "Zielordner nach dem Export automatisch im Finder zeigen", 318, True)
        self.watch = self.switch(root, "Automatisch neu exportieren, sobald das Projekt gespeichert (Cmd+S) oder eingefroren wird", 342, False)

        root.addSubview_(label("Ergebnis", 28, 370, 200, 18, 11.5, True, NSColor.secondaryLabelColor()))
        self.card(root, 28, "tracks", "Spuren", NSColor.systemPurpleColor())
        self.card(root, 188, "plugins", "Plugins", NSColor.systemGreenColor())
        self.card(root, 348, "audio", "Spektren", NSColor.secondaryLabelColor())
        self.card(root, 508, "alerts", "Warnungen", NSColor.systemOrangeColor())

        self.progress = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(28, H - 502, W - 56, 12))
        self.progress.setStyle_(0)
        self.progress.setIndeterminate_(False)
        self.progress.setMinValue_(0)
        self.progress.setMaxValue_(100)
        root.addSubview_(self.progress)
        self.status = label("Bereit.", 28, 512, W - 56, 20, 13, True)
        root.addSubview_(self.status)
        self.current = label("", 28, 534, W - 56, 18, 11.5, False, NSColor.secondaryLabelColor())
        root.addSubview_(self.current)
        self.next_hint = label("", 28, 558, W - 56, 52, 12, False, NSColor.systemPurpleColor(), wrap=True)
        root.addSubview_(self.next_hint)

        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(28, 24, W - 56, H - 620 - 24))
        scroll.setHasVerticalScroller_(True)
        scroll.setBorderType_(0)
        scroll.setDrawsBackground_(False)
        self.log_view = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, W - 76, 120))
        self.log_view.setEditable_(False)
        self.log_view.setDrawsBackground_(False)
        self.log_view.setTextColor_(NSColor.labelColor())
        self.log_view.setVerticallyResizable_(True)
        self.log_view.setAutoresizingMask_(2)
        scroll.setDocumentView_(self.log_view)
        root.addSubview_(scroll)
        self.log("Bereit. Lege eine .als-Datei oben ab oder klicke 'Auto-Bounce' fuer 1-Klick-Export aus Ableton.", dim=True)
        self.window.makeKeyAndOrderFront_(None)

    @objc.python_method
    def log(self, text, dim=False, color=None):
        try:
            font = NSFont.monospacedSystemFontOfSize_weight_(11.5, 0.0)
        except Exception:
            font = NSFont.userFixedPitchFontOfSize_(11.5)
        c = color or (NSColor.secondaryLabelColor() if dim else NSColor.labelColor())
        attrs = {const("NSForegroundColorAttributeName", "NSColor"): c, const("NSFontAttributeName", "NSFont"): font}
        self.log_view.textStorage().appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(text + "\n", attrs))
        self.log_view.scrollToEndOfDocument_(None)

    @objc.python_method
    def set_cards(self, d):
        for k in ("tracks", "plugins", "audio", "alerts"):
            self.card_values[k].setStringValue_(str(d.get(k, 0)))

    @objc.python_method
    def start_file(self, path, auto=False):
        if not path or not Path(path).exists() or self.busy:
            return
        self.busy, self.als = True, path
        try:
            self.run_sig = core.project_signature(path)
        except Exception:
            self.run_sig = None
        for b in (self.pick_btn, self.bounce_btn, self.open_btn, self.report_btn, self.delete_btn):
            b.setEnabled_(False)
        self.log_view.setString_("")
        self.next_hint.setStringValue_("")
        self.set_cards({})
        self.progress.setDoubleValue_(5)
        self.status.setStringValue_(("Auto-Export \u2026 " if auto else "Analysiere \u2026 ") + Path(path).name)

        def cb(ev):
            AppHelper.callAfter(self.on_progress, ev)

        def worker():
            try:
                res = core.analyze_als(path, progress_cb=cb)
                AppHelper.callAfter(self.finish, res, None, auto)
            except Exception as exc:
                LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
                with open(LOG_FILE, "a", encoding="utf-8") as f:
                    f.write(traceback.format_exc() + "\n")
                AppHelper.callAfter(self.finish, None, str(exc), auto)

        threading.Thread(target=worker, daemon=True).start()

    @objc.python_method
    def on_progress(self, ev):
        if ev.get("msg"):
            self.log(ev["msg"], dim=True)
            self.current.setStringValue_(ev["msg"][:90])
        if ev.get("tot"):
            self.progress.setDoubleValue_(100.0 * ev["cur"] / ev["tot"])

    @objc.python_method
    def finish(self, res, err, auto):
        self.busy = False
        self.pick_btn.setEnabled_(True)
        if autobounce is not None:
            self.bounce_btn.setEnabled_(True)
        self.current.setStringValue_("")
        if err:
            self.status.setStringValue_("Fehler beim Export")
            self.log("FEHLER: " + err + "  (Details: ~/Library/Logs/AbletonSpaceDrop.log)", color=NSColor.systemRedColor())
            return
        self.last_sig = self.run_sig
        self.last_md, self.last_dir = res["out_md"], res["out_dir"]
        self.set_cards(res)
        self.progress.setDoubleValue_(100)
        self.status.setStringValue_(f"Fertig \u00b7 {res['tempo']:.0f} BPM \u00b7 {res['scale']} \u00b7 {res['size_kb']:.0f} KB")
        hint = "N\u00e4chster Schritt: die neue SNAPSHOT_*_BRIEF.md aus dem Ordner _SpaceDrop in deinen Perplexity Space ziehen."
        self.next_hint.setStringValue_(hint)
        self.log(f"Gespeichert: {Path(self.last_md).name}", color=NSColor.systemGreenColor())
        for b in (self.open_btn, self.report_btn, self.delete_btn):
            b.setEnabled_(True)
        if self.auto.state() == 1 and not auto:
            subprocess.run(["open", "-R", self.last_md], check=False)

    def autoBounce_(self, sender):
        if self.busy or autobounce is None:
            return
        als = self.als
        if not als or not Path(als).exists():
            panel = NSOpenPanel.openPanel()
            panel.setCanChooseFiles_(True)
            panel.setCanChooseDirectories_(True)
            panel.setPrompt_("Auto-Bounce starten")
            if panel.runModal() != 1:
                return
            als = core.find_als(str(panel.URLs()[0].path()))
            if not als:
                self.log("Keine .als-Datei gefunden.", color=NSColor.systemRedColor())
                return
            self.als = als
        self.busy = True
        for b in (self.pick_btn, self.bounce_btn, self.open_btn, self.report_btn, self.delete_btn):
            b.setEnabled_(False)
        self.progress.setDoubleValue_(10)
        self.status.setStringValue_("Auto-Bounce in Ableton Live \u2026")
        self.log("Starte 1-Klick Auto-Bounce (Cmd+S -> Shift+Cmd+R -> _SpaceDrop/bounces/)...", dim=True)

        def _status(msg):
            AppHelper.callAfter(self.current.setStringValue_, msg[:90])
            AppHelper.callAfter(self.log, msg, True)

        def _worker():
            od = core.out_dir_for(Path(als))
            ok, msg = autobounce.trigger_ableton_bounce(als, od, status_cb=_status)
            AppHelper.callAfter(self._after_autobounce, als, ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    @objc.python_method
    def _after_autobounce(self, als, ok, msg):
        self.busy = False
        self.pick_btn.setEnabled_(True)
        self.bounce_btn.setEnabled_(True)
        if ok:
            self.log(msg, color=NSColor.systemGreenColor())
            self.start_file(als, auto=False)
            return
        alert = NSAlert.alloc().init()
        if msg.startswith("ACCESSIBILITY_REQUIRED|"):
            alert.setMessageText_("Einmalige macOS-Freigabe n\u00f6tig (Bedienungshilfen)")
            alert.setInformativeText_(msg.split("|", 1)[1])
            alert.addButtonWithTitle_("Einstellungen erneut \u00f6ffnen")
            alert.addButtonWithTitle_("OK")
            if alert.runModal() == 1000:
                autobounce.open_accessibility_settings()
        else:
            alert.setMessageText_("Auto-Bounce Hinweis (Fallback)")
            alert.setInformativeText_(msg)
            alert.addButtonWithTitle_("Trotzdem nur .als analysieren")
            alert.addButtonWithTitle_("Abbrechen")
            if alert.runModal() == 1000:
                self.start_file(als, auto=False)
                return
        self.status.setStringValue_("Bereit.")

    def tick_(self, timer):
        if self.busy or not self.als or self.watch.state() != 1:
            return
        try:
            sig = core.project_signature(self.als)
        except Exception:
            return
        if sig == self.last_sig:
            self.pending_sig, self.pending_n = None, 0
            return
        if sig != self.pending_sig:
            self.pending_sig, self.pending_n = sig, 1
            return
        self.pending_n += 1
        if self.pending_n >= 2:
            self.pending_sig, self.pending_n = None, 0
            self.start_file(self.als, auto=True)

    def chooseFile_(self, sender):
        panel = NSOpenPanel.openPanel()
        panel.setCanChooseFiles_(True)
        panel.setCanChooseDirectories_(True)
        panel.setPrompt_("Analysieren")
        if panel.runModal() == 1:
            f = core.find_als(str(panel.URLs()[0].path()))
            if f:
                self.start_file(f)
            else:
                self.log("Keine .als-Datei gefunden.", color=NSColor.systemRedColor())

    def openFolder_(self, sender):
        if self.last_dir:
            subprocess.run(["open", str(self.last_dir)], check=False)

    def openMd_(self, sender):
        if self.last_md:
            subprocess.run(["open", str(self.last_md)], check=False)

    def trashOutput_(self, sender):
        md = Path(self.last_md) if self.last_md else None
        if not md or not md.exists():
            return
        if not (md.name.startswith("SNAPSHOT_") and md.parent.name in ("_SpaceDrop", "AbletonSpaceDrop")):
            self.log("Sicherheitsstopp: keine AbletonSpaceDrop-Datei.", color=NSColor.systemRedColor())
            return
        alert = NSAlert.alloc().init()
        alert.setMessageText_("Snapshot in den Papierkorb legen?")
        alert.setInformativeText_(f"Schon im Perplexity Space hochgeladen?\n\n{md.name} wird in den Papierkorb verschoben. Dein Ableton-Projekt bleibt unber\u00fchrt.")
        alert.addButtonWithTitle_("In den Papierkorb")
        alert.addButtonWithTitle_("Abbrechen")
        if alert.runModal() != 1000:
            return
        ok, _, e = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(NSURL.fileURLWithPath_(str(md)), None, None)
        if ok:
            self.log(f"In den Papierkorb verschoben: {md.name}", color=NSColor.systemGreenColor())
            self.status.setStringValue_("Snapshot gel\u00f6scht (im Papierkorb).")
            self.last_md = None
            self.report_btn.setEnabled_(False)
            self.delete_btn.setEnabled_(False)
        else:
            self.log(f"Konnte nicht gel\u00f6scht werden: {e}", color=NSColor.systemRedColor())

    def application_openFiles_(self, app, filenames):
        try:
            app.replyToOpenOrPrint_(0)
        except Exception:
            pass
        for f in filenames:
            p = core.find_als(str(f))
            if p:
                self.start_file(p)
                break

    def applicationShouldTerminateAfterLastWindowClosed_(self, app):
        return True


def main():
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(0)
    menubar = NSMenu.alloc().init()
    app_item = NSMenuItem.alloc().init()
    menubar.addItem_(app_item)
    app_menu = NSMenu.alloc().init()
    app_menu.addItem_(NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Ableton SpaceDrop beenden", "terminate:", "q"))
    app_item.setSubmenu_(app_menu)
    app.setMainMenu_(menubar)
    controller = AppController.alloc().init().setup()
    app.setDelegate_(controller)
    app.activateIgnoringOtherApps_(True)
    args = [a for a in sys.argv[1:] if not a.startswith("-") and Path(a).exists()]
    for a in args:
        f = core.find_als(a)
        if f:
            AppHelper.callLater(0.6, controller.start_file, f)
            break
    app.run()


if __name__ == "__main__":
    main()

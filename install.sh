#!/bin/zsh
# AbletonSpaceDrop installer (macOS). Usage:
#   curl -fsSL https://raw.githubusercontent.com/elmar03003/AbletonSpaceDrop/main/install.sh | zsh
# Or from a cloned repo: zsh install.sh
set -eu

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "AbletonSpaceDrop needs macOS (native AppKit GUI + iconutil)."
  exit 1
fi

REPO_RAW="https://raw.githubusercontent.com/elmar03003/AbletonSpaceDrop/main"
BASE="$HOME/Library/Application Support/AbletonSpaceDrop"
APP_CODE="$BASE/app"
VENV="$BASE/venv"
SRC_DIR="${0:A:h}"
mkdir -p "$APP_CODE" "$HOME/Applications"

# Backup of the currently installed version (restore: copy the backup folder's files back into app/)
if [[ -f "$APP_CODE/ableton_spacedrop_core.py" ]]; then
  BACKUP="$BASE/app_backup_$(date +%Y%m%d_%H%M%S)"
  cp -R "$APP_CODE" "$BACKUP"
  echo "Backup of the previous version: $BACKUP"
fi

pkill -f ableton_spacedrop_gui.py >/dev/null 2>&1 || true
pkill -f ableton_spacedrop_launch.py >/dev/null 2>&1 || true

for f in ableton_spacedrop_core.py ableton_spacedrop_gui.py spacedrop_v6.py spacedrop_bounce.py spacedrop_autobounce.py ableton_spacedrop_launch.py; do
  if [[ -f "$SRC_DIR/$f" ]]; then
    cp "$SRC_DIR/$f" "$APP_CODE/$f"
  else
    echo "Downloading $f ..."
    curl -fsSL "$REPO_RAW/$f" -o "$APP_CODE/$f"
  fi
done

PY="$(command -v python3 || true)"
if [[ -z "$PY" ]]; then
  echo "python3 not found. Please run: xcode-select --install"
  exit 1
fi
if [[ ! -x "$VENV/bin/python" ]]; then
  "$PY" -m venv "$VENV"
fi

echo "Installing dependencies (Pillow, numpy, pyobjc-framework-Cocoa) ..."
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q Pillow numpy pyobjc-framework-Cocoa

echo "Running self-test ..."
"$VENV/bin/python" "$APP_CODE/ableton_spacedrop_core.py" --selftest
echo "Running v6 self-test ..."
if ! "$VENV/bin/python" "$APP_CODE/spacedrop_v6.py" --selftest; then
  echo "WARNING: v6 self-test failed. The app will start without the v6 extension."
  rm -f "$APP_CODE/spacedrop_v6.py"
fi
echo "Running bounce self-test ..."
if ! "$VENV/bin/python" "$APP_CODE/spacedrop_bounce.py" --selftest; then
  echo "WARNING: bounce self-test failed. The built-in bounce analysis is used instead."
  rm -f "$APP_CODE/spacedrop_bounce.py"
fi

"$VENV/bin/python" - <<'PY_BUNDLE'
import os, shutil, plistlib, tempfile, subprocess
from pathlib import Path
from PIL import Image, ImageDraw

home = Path.home()
base = home / "Library" / "Application Support" / "AbletonSpaceDrop"
python = base / "venv" / "bin" / "python"
gui = base / "app" / "ableton_spacedrop_gui.py"
launch = base / "app" / "ableton_spacedrop_launch.py"
icon_png = base / "icon.png"

k, S = 4, 1024
W = S * k
q = lambda v: int(round(v * k))
img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
pad, rad = 100, 185
x0, y0, x1, y1 = pad, pad, S - pad, S - pad
grad = Image.new("RGBA", (W, W), (0, 0, 0, 0))
gd = ImageDraw.Draw(grad)
for y in range(q(y0), q(y1)):
    t = (y - q(y0)) / (q(y1) - q(y0))
    gd.line([(q(x0), y), (q(x1), y)], fill=(int(18 + 94 * (t ** 1.15)), int(12 + 34 * (t ** 1.25)), int(38 + 188 * (t ** 1.05)), 255))
mask = Image.new("L", (W, W), 0)
ImageDraw.Draw(mask).rounded_rectangle([q(x0), q(y0), q(x1), q(y1)], radius=q(rad), fill=255)
img.paste(grad, (0, 0), mask)
d = ImageDraw.Draw(img)
d.rounded_rectangle([q(x0 + 5), q(y0 + 5), q(x1 - 5), q(y1 - 5)], radius=q(rad - 5), outline=(216, 180, 254, 110), width=q(8))
fg = (248, 246, 255, 248)
fg_soft = (221, 214, 254, 225)
d.rounded_rectangle([q(268), q(615), q(756), q(745)], radius=q(44), outline=fg, width=q(36))
cut = Image.new("L", (W, W), 0)
ImageDraw.Draw(cut).rectangle([q(306), q(575), q(718), q(668)], fill=255)
img.paste(grad, (0, 0), cut)
d = ImageDraw.Draw(img)
d.ellipse([q(268), q(615), q(304), q(651)], fill=fg)
d.ellipse([q(720), q(615), q(756), q(651)], fill=fg)
for i, (bx, top, bot) in enumerate([(368, 340, 470), (440, 290, 520), (512, 245, 575), (584, 290, 520), (656, 340, 470)]):
    d.rounded_rectangle([q(bx - 21), q(top), q(bx + 21), q(bot)], radius=q(21), fill=fg if i == 2 else fg_soft)
cx = 512
d.polygon([(q(cx), q(645)), (q(cx - 76), q(565)), (q(cx - 44), q(538)), (q(cx), q(585)), (q(cx + 44), q(538)), (q(cx + 76), q(565))], fill=fg)
img = img.resize((S, S), Image.Resampling.LANCZOS)
img.save(icon_png)

app = home / "Applications" / "AbletonSpaceDrop.app"
if app.exists():
    shutil.rmtree(app)
(app / "Contents" / "MacOS").mkdir(parents=True)
(app / "Contents" / "Resources").mkdir(parents=True)
launcher = app / "Contents" / "MacOS" / "AbletonSpaceDrop"
launcher.write_text('#!/bin/zsh\nexec "%s" "%s" "%s" "$@"\n' % (python, launch, gui))
launcher.chmod(0o755)

tmp_dir = Path(tempfile.mkdtemp(prefix="asd_icon_"))
try:
    iconset = tmp_dir / "AppIcon.iconset"
    iconset.mkdir()
    for sz in (16, 32, 128, 256, 512):
        img.resize((sz, sz), Image.Resampling.LANCZOS).save(iconset / f"icon_{sz}x{sz}.png")
        img.resize((sz * 2, sz * 2), Image.Resampling.LANCZOS).save(iconset / f"icon_{sz}x{sz}@2x.png")
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(app / "Contents" / "Resources" / "AppIcon.icns")], check=True)
finally:
    shutil.rmtree(tmp_dir, ignore_errors=True)

plist = {
    "CFBundleName": "AbletonSpaceDrop", "CFBundleDisplayName": "Ableton SpaceDrop",
    "CFBundleIdentifier": "local.abletonspacedrop", "CFBundleVersion": "6.6.0", "CFBundleShortVersionString": "6.6.0",
    "CFBundleExecutable": "AbletonSpaceDrop", "CFBundleIconFile": "AppIcon", "CFBundlePackageType": "APPL",
    "NSHighResolutionCapable": True,
    "CFBundleDocumentTypes": [{"CFBundleTypeName": "Ableton Live Set", "CFBundleTypeExtensions": ["als"],
                               "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate"}],
}
with open(app / "Contents" / "Info.plist", "wb") as f:
    plistlib.dump(plist, f)

os.utime(app, None)
lsreg = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if os.path.exists(lsreg):
    subprocess.run([lsreg, "-f", str(app)], check=False)
print("AbletonSpaceDrop installed:", app)
subprocess.run(["open", str(app)], check=True)
PY_BUNDLE

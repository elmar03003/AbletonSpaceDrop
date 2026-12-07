#!/bin/zsh
set -u
echo "Uninstalling AbletonSpaceDrop ..."
pkill -f ableton_spacedrop_gui.py >/dev/null 2>&1 || true
rm -rf "$HOME/Applications/AbletonSpaceDrop.app"
rm -rf "$HOME/Library/Application Support/AbletonSpaceDrop"
rm -f "$HOME/Library/Logs/AbletonSpaceDrop.log"
echo "Done. AbletonSpaceDrop was removed."
echo "Your Ableton projects and the *_SpaceDrop snapshot folders were NOT touched."
echo "If the app is still pinned in the Dock, drag its icon out of the Dock."

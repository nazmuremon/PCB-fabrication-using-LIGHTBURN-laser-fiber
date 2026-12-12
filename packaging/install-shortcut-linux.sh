#!/usr/bin/env bash
# Adds PCB2LBurn Studio (this portable folder) to the application menu.
# Run it again after moving the folder.  ./install-shortcut.sh --remove  undoes it.
set -eu
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
DESKTOP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/pcb2lburn-studio.desktop"

if [ "${1:-}" = "--remove" ]; then
    rm -f "$DESKTOP_FILE"
    echo "Removed $DESKTOP_FILE"
    exit 0
fi

mkdir -p "$(dirname "$DESKTOP_FILE")"
cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=PCB2LBurn Studio
Comment=Convert PCB designs to LightBurn .lbrn2 files
Exec="$HERE/PCB2LBurnStudio" %F
Path=$HERE
Terminal=false
Categories=Graphics;Engineering;Electronics;
EOF
chmod +x "$DESKTOP_FILE" "$HERE/PCB2LBurnStudio"
echo "Added \"PCB2LBurn Studio\" to the application menu ($DESKTOP_FILE)."

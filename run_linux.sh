#!/usr/bin/env bash
# ===========================================================================
#  PCB2LBurn Studio - one-click start from source (Linux)
#
#  Double-click this file (choose "Run" if your file manager asks) or run
#      ./run_linux.sh [file-or-folder ...]
#
#  The first start creates a private Python environment (.venv), installs all
#  dependencies (needs internet once) and adds "PCB2LBurn Studio" to your
#  application menu. Later starts open the app directly.
#
#  Set PCB2LBURN_NO_SHORTCUT=1 to skip the application-menu entry.
# ===========================================================================
set -u

HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
cd "$HERE" || exit 1

VENV="$HERE/.venv"
VPY="$VENV/bin/python"
STAMP="$VENV/.deps-installed"

# Started by double-click (no terminal) and setup still needed? Re-open in a
# terminal so the progress and any error message are visible.
needs_setup() {
    [ ! -x "$VPY" ] || [ ! -f "$STAMP" ] || [ requirements.txt -nt "$STAMP" ]
}
if ! [ -t 1 ] && [ -z "${PCB2LBURN_IN_TERMINAL:-}" ] && needs_setup; then
    export PCB2LBURN_IN_TERMINAL=1
    self="$HERE/$(basename "${BASH_SOURCE[0]}")"
    for term in x-terminal-emulator gnome-terminal konsole xfce4-terminal mate-terminal tilix kitty alacritty xterm; do
        if command -v "$term" >/dev/null 2>&1; then
            case "$term" in
                gnome-terminal|tilix) exec "$term" -- bash "$self" "$@" ;;
                *)                    exec "$term" -e bash "$self" "$@" ;;
            esac
        fi
    done
fi

pause_on_error() {
    echo
    echo "Setup FAILED: $1"
    if [ -n "${PCB2LBURN_IN_TERMINAL:-}" ]; then
        read -r -p "Press Enter to close..." _
    fi
    exit 1
}

# ---------------------------------------------------------------- Python ---
if [ ! -x "$VPY" ]; then
    PY=""
    for cand in python3.13 python3.12 python3.11 python3.10 python3 python; do
        if command -v "$cand" >/dev/null 2>&1 &&
           "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
            PY="$cand"; break
        fi
    done
    if [ -z "$PY" ]; then
        echo "Python 3.10 or newer was not found. Install it, for example:"
        echo "  Debian/Ubuntu/Mint : sudo apt install python3 python3-venv"
        echo "  Fedora             : sudo dnf install python3"
        echo "  Arch / Manjaro     : sudo pacman -S python"
        pause_on_error "no suitable Python"
    fi
    echo "First start: creating the Python environment with $PY ..."
    if ! "$PY" -m venv "$VENV"; then
        rm -rf "$VENV"
        echo "Creating the environment failed. On Debian/Ubuntu/Mint install the"
        echo "venv module first:  sudo apt install python3-venv"
        pause_on_error "python venv module missing"
    fi
fi

# ---------------------------------------------------------- dependencies ---
if [ ! -f "$STAMP" ] || [ requirements.txt -nt "$STAMP" ]; then
    echo "Installing dependencies - this happens only once ..."
    "$VPY" -m pip install --disable-pip-version-check -q --upgrade pip &&
    "$VPY" -m pip install --disable-pip-version-check -q -r requirements.txt ||
        pause_on_error "pip install failed (check your internet connection)"
    touch "$STAMP"
fi

# ------------------------------------------------- Qt system libraries -----
# PySide6 wheels bundle Qt itself but need a few system libraries.
if ! "$VPY" -c 'from PySide6 import QtWidgets' 2>/dev/null; then
    echo "Qt could not be loaded. Install the Qt runtime libraries, for example:"
    echo "  Debian/Ubuntu/Mint : sudo apt install libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libfontconfig1 libdbus-1-3"
    echo "  Fedora             : sudo dnf install mesa-libEGL mesa-libGL libxkbcommon-x11 xcb-util-cursor fontconfig dbus-libs"
    echo "  Arch / Manjaro     : sudo pacman -S libglvnd libxkbcommon-x11 xcb-util-cursor fontconfig"
    "$VPY" -c 'from PySide6 import QtWidgets' 2>&1 | tail -n 3
    pause_on_error "Qt runtime libraries missing"
fi
if [ "${XDG_SESSION_TYPE:-}" = "x11" ] || [ -n "${DISPLAY:-}" ]; then
    if command -v ldconfig >/dev/null 2>&1 && ! ldconfig -p 2>/dev/null | grep -q libxcb-cursor.so.0; then
        echo "Note: libxcb-cursor0 seems to be missing; if the window does not open run"
        echo "      sudo apt install libxcb-cursor0   (or your distribution's xcb-util-cursor)"
    fi
fi

# ------------------------------------------------- application menu entry --
DESKTOP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/pcb2lburn-studio.desktop"
if [ -z "${PCB2LBURN_NO_SHORTCUT:-}" ] && [ ! -f "$DESKTOP_FILE" ]; then
    mkdir -p "$(dirname "$DESKTOP_FILE")" &&
    cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=PCB2LBurn Studio
Comment=Convert PCB designs to LightBurn .lbrn2 files
Exec="$HERE/run_linux.sh" %F
Path=$HERE
Terminal=false
Categories=Graphics;Engineering;Electronics;
EOF
    chmod +x "$DESKTOP_FILE" 2>/dev/null
    echo "Added \"PCB2LBurn Studio\" to the application menu."
fi

# -------------------------------------------------------------------- run --
echo "Starting PCB2LBurn Studio ..."
if [ -n "${PCB2LBURN_IN_TERMINAL:-}" ]; then
    # detach so the helper terminal can close
    nohup "$VPY" -m pcb2lburn "$@" >/dev/null 2>&1 &
    sleep 1
    exit 0
fi
exec "$VPY" -m pcb2lburn "$@"

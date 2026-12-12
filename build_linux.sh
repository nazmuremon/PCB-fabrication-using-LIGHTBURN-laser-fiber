#!/usr/bin/env bash
# ===========================================================================
#  PCB2LBurn Studio - one-click Linux portable build
#
#      ./build_linux.sh
#
#  Creates a private build environment, installs every dependency, builds the
#  app with PyInstaller and packs it as
#
#      dist/PCB2LBurnStudio/PCB2LBurnStudio                 (portable folder)
#      dist/PCB2LBurnStudio-<version>-linux-x86_64.tar.gz
#
#  The result runs without Python on Linux distributions with the same or a
#  newer glibc than the build machine (build on the oldest distro you target).
# ===========================================================================
set -euo pipefail
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"

PY=""
for cand in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1 &&
       "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
        PY="$cand"; break
    fi
done
[ -n "$PY" ] || { echo "Python 3.10+ not found (Debian/Ubuntu: sudo apt install python3 python3-venv)"; exit 1; }

VENV=build/venv-linux
if [ ! -x "$VENV/bin/python" ]; then
    echo "=== Creating build environment in $VENV ..."
    "$PY" -m venv "$VENV"
fi
VPY="$VENV/bin/python"

echo "=== Installing dependencies ..."
"$VPY" -m pip install --disable-pip-version-check -q --upgrade pip
"$VPY" -m pip install --disable-pip-version-check -q -r requirements-dev.txt

VER="$("$VPY" -c 'import pcb2lburn; print(pcb2lburn.__version__)')"
ARCH="$(uname -m)"

echo "=== Building PCB2LBurn Studio $VER ..."
"$VPY" -m PyInstaller --noconfirm --clean pcb2lburn.spec

echo "=== Self-test of the built program ..."
QT_QPA_PLATFORM=offscreen dist/PCB2LBurnStudio/PCB2LBurnStudio \
    convert reference_design.svg -o build/selftest.lbrn2 -q

cp packaging/README-portable.txt dist/PCB2LBurnStudio/README.txt
cp packaging/install-shortcut-linux.sh dist/PCB2LBurnStudio/install-shortcut.sh
chmod +x dist/PCB2LBurnStudio/PCB2LBurnStudio dist/PCB2LBurnStudio/install-shortcut.sh

TAR="dist/PCB2LBurnStudio-$VER-linux-$ARCH.tar.gz"
echo "=== Packing $TAR ..."
tar -C dist -czf "$TAR" PCB2LBurnStudio

echo
echo "Done."
echo "  Portable folder : dist/PCB2LBurnStudio/PCB2LBurnStudio"
echo "  Portable archive: $TAR"

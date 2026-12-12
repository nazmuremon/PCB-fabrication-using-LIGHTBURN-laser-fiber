# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for PCB2LBurn Studio (portable Windows / Linux build)
#
#   pyinstaller pcb2lburn.spec        (or simply run build_windows.bat /
#                                      build_linux.sh)
#
# Produces the portable folder dist/PCB2LBurnStudio/ with
#   PCB2LBurnStudio(.exe)  the desktop app (no console window)
#   pcb2lburn-cli(.exe)    the same program with a console, for
#                          `pcb2lburn-cli convert ...` batch conversion
# and the reference template bundled.

import os

block_cipher = None

a = Analysis(
    ["run_app.py"],
    pathex=[os.path.abspath(".")],
    binaries=[],
    datas=[
        ("pcb2lburn/resources/reference_output.lbrn2",
         "pcb2lburn/resources"),
    ],
    hiddenimports=[
        "pcb2lburn",
        "gerbonara",
        "gerbonara.rs274x",
        "gerbonara.excellon",
        "pcb2lburn.importers.gerber_set",
        "pcb2lburn.importers.kicad_importer",
        "pcb2lburn.importers.layer_detect",
        "pcb2lburn.importers.pcb_finalize",
        "ezdxf",
        "pymupdf",
        "potrace",
        "PIL",
        "numpy",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PCB2LBurnStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

exe_cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="pcb2lburn-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    exe_cli,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="PCB2LBurnStudio",
)

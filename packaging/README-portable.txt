PCB2LBurn Studio - portable edition
===================================

Nothing to install: Python, Qt and every library are inside this folder.
Keep the folder together (the program needs the files next to it).

Start
-----
  Windows : double-click  PCB2LBurnStudio.exe
            (if SmartScreen warns: "More info" -> "Run anyway")
  Linux   : double-click  PCB2LBurnStudio   or run  ./PCB2LBurnStudio
            ./install-shortcut.sh  adds it to the application menu.
            If the window does not open, install the Qt system libraries:
              Debian/Ubuntu/Mint: sudo apt install libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libfontconfig1
              Fedora:             sudo dnf install mesa-libEGL libxkbcommon-x11 xcb-util-cursor fontconfig

You can also drop a .kicad_pcb, Gerber .zip or folder onto the program
to open it.

Command line (batch conversion)
-------------------------------
  pcb2lburn-cli convert board.kicad_pcb -o board.lbrn2
  pcb2lburn-cli convert gerber_folder/ -o board.lbrn2 --double-sided
  pcb2lburn-cli convert --help

Documentation, source code and updates:
  https://github.com/nazmuremon/PCB-fabrication-using-LIGHTBURN-laser-fiber

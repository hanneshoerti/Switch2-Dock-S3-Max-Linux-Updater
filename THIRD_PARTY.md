# Drittanbieter-Komponenten im AppImage

Der Quellcode in diesem Repository steht unter der MIT-Lizenz. Das AppImage bündelt zusätzlich:

| Komponente | Lizenz | Quelle |
|---|---|---|
| CPython 3.12 (python-build-standalone) | PSF License 2.0 (+ Lizenzen der enthaltenen Bibliotheken, siehe `python.LICENSE.txt`) | https://github.com/astral-sh/python-build-standalone |
| Tcl/Tk 8.6 (in python-build-standalone) | Tcl/Tk License (BSD-artig) | https://www.tcl.tk |
| pyusb 1.3.1 | BSD-3-Clause | https://github.com/pyusb/pyusb |
| libusb 1.0 | LGPL-2.1-or-later, unverändert als eigene Shared Library (`usr/lib/libusb-1.0.so.0`), kann ausgetauscht werden | https://libusb.info |
| AppImage type2-runtime | MIT | https://github.com/AppImage/type2-runtime |

Die Lizenztexte liegen im AppImage unter `usr/share/licenses/`.

Die **Firmware** des CH7218 ist **nicht** enthalten. Sie gehört dem Hersteller und liegt dessen
Update-Kit bei.

#!/usr/bin/env bash
# Baut CH7218-Firmware-Update-x86_64.AppImage
#
# Voraussetzungen: bash, curl, sha256sum, mksquashfs (squashfs-tools), python3,
#                  libusb-1.0 (Systembibliothek, wird ins AppImage kopiert)
#
# Optional:  FIRMWARE=/pfad/zu/CH7218A-IMG....IMG ./appimage/build-appimage.sh
#            legt eine Firmware-Datei als Vorauswahl ins AppImage (nur für private Builds,
#            die Firmware des Herstellers bitte NICHT weiterverbreiten).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$ROOT/build"
DIST="$ROOT/dist"
APPDIR="$WORK/AppDir"
DL="$WORK/downloads"

PY_TAG="20251014"
PY_FILE="cpython-3.12.12+${PY_TAG}-x86_64-unknown-linux-gnu-install_only.tar.gz"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/${PY_FILE//+/%2B}"
PY_SHA="1ab2b6594d1c3d76cbebea09d6bc3e6ba68d8eb3b6322080375c4cc3dd188f34"

PYUSB_FILE="pyusb-1.3.1-py3-none-any.whl"
PYUSB_SHA="bf9b754557af4717fe80c2b07cc2b923a9151f5c08d17bdb5345dac09d6a0430"

RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64"

need() { command -v "$1" >/dev/null || { echo "Fehlt: $1" >&2; exit 1; }; }
need curl; need sha256sum; need mksquashfs; need python3

LIBUSB="$(ldconfig -p 2>/dev/null | awk '/libusb-1\.0\.so\.0 .*x86-64/ {print $NF; exit}')"
[ -n "$LIBUSB" ] || { echo "libusb-1.0 nicht gefunden (Paket libusb-1.0-0 / libusb installieren)" >&2; exit 1; }

mkdir -p "$DL" "$DIST"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/app" "$APPDIR/usr/share/licenses"

# --- Python (python-build-standalone, inkl. Tk) ---
if [ ! -f "$DL/$PY_FILE" ]; then
    curl -fL -o "$DL/$PY_FILE" "$PY_URL"
fi
echo "$PY_SHA  $DL/$PY_FILE" | sha256sum -c -
tar -xzf "$DL/$PY_FILE" -C "$APPDIR/usr"
P="$APPDIR/usr/python"
# Verkleinern (python3.12 selbst NICHT strippen, das zerstört die Symbolversionen)
rm -rf "$P/include" "$P/share" "$P/lib/pkgconfig" \
       "$P"/lib/libpython3*.so* "$P"/lib/libpython3*.a \
       "$P/lib/python3.12/"{test,idlelib,ensurepip,lib2to3,turtledemo,pydoc_data} \
       "$P"/lib/python3.12/config-3.12-* \
       "$P"/lib/python3.12/site-packages/pip* "$P"/bin/pip* "$P"/bin/idle* "$P"/bin/2to3*
find "$P" -name __pycache__ -prune -exec rm -rf {} +

# --- pyusb ---
if [ ! -f "$DL/$PYUSB_FILE" ]; then
    curl -fL -o "$DL/$PYUSB_FILE" "https://files.pythonhosted.org/packages/py3/p/pyusb/$PYUSB_FILE"
fi
echo "$PYUSB_SHA  $DL/$PYUSB_FILE" | sha256sum -c -
python3 -I -m zipfile -e "$DL/$PYUSB_FILE" "$P/lib/python3.12/site-packages/"

# --- libusb ---
cp -L "$LIBUSB" "$APPDIR/usr/lib/libusb-1.0.so.0"

# --- App ---
cp "$ROOT/ch7218_update.py" "$ROOT/ch7218_gui.py" "$ROOT/70-ch7218.rules" "$APPDIR/usr/app/"
cp "$ROOT/appimage/AppRun" "$APPDIR/AppRun"; chmod +x "$APPDIR/AppRun"
cp "$ROOT/appimage/ch7218-update.desktop" "$ROOT/appimage/ch7218-update.png" "$APPDIR/"
cp "$ROOT/appimage/ch7218-update.png" "$APPDIR/.DirIcon"
if [ -n "${FIRMWARE:-}" ]; then
    mkdir -p "$APPDIR/usr/app/firmware"
    cp "$FIRMWARE" "$APPDIR/usr/app/firmware/"
    echo "Firmware eingebettet: $(basename "$FIRMWARE")  (privater Build, nicht weitergeben)"
fi

# --- Lizenzen ---
cp "$ROOT/LICENSE" "$APPDIR/usr/share/licenses/ch7218-updater.LICENSE"
cp "$ROOT/THIRD_PARTY.md" "$APPDIR/usr/share/licenses/"
cp "$P/lib/python3.12/LICENSE.txt" "$APPDIR/usr/share/licenses/python.LICENSE.txt"
cp "$P"/lib/python3.12/site-packages/pyusb-*.dist-info/LICENSE "$APPDIR/usr/share/licenses/pyusb.LICENSE"
for f in /usr/share/doc/libusb-1.0-0/copyright /usr/share/licenses/libusb/COPYING /usr/share/licenses/libusb1/COPYING; do
    [ -f "$f" ] && { cp "$f" "$APPDIR/usr/share/licenses/libusb.LICENSE"; break; }
done

# --- Runtime + squashfs ---
[ -f "$DL/runtime-x86_64" ] || curl -fL -o "$DL/runtime-x86_64" "$RUNTIME_URL"
OUT="$DIST/CH7218-Firmware-Update-x86_64.AppImage"
mksquashfs "$APPDIR" "$WORK/app.squashfs" -root-owned -noappend -comp zstd -Xcompression-level 19 -quiet -no-progress
cat "$DL/runtime-x86_64" "$WORK/app.squashfs" > "$OUT"
chmod +x "$OUT"
echo
echo "Fertig: $OUT"
sha256sum "$OUT"

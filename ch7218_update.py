#!/usr/bin/env python3
"""
ch7218_update.py - Linux-Port des "Chrontel CH7218 Update Tool V01.01.03"
                   (S3 Max Update Tool N.exe + CH_USB.dll)

Nachgebaut aus der Disassembly des Windows-Tools. Gleiche USB-Befehle,
gleiche Reihenfolge, gleiche Prüfungen, gleiche Retry-Logik.

USB-Protokoll (aus CH_USB.dll, libusb):
    Register schreiben:  bmRequestType=0x40, bRequest=0xA0, wValue=0, wIndex=REG
    Register lesen:      bmRequestType=0xC0, bRequest=0xB0, wValue=0, wIndex=REG
    Timeout 5000 ms

Befehle:
    info    Gerät suchen, Version / Speicher-Typ / Takt anzeigen   (nur lesen)
    backup  kompletten 64-KB-Flash in eine Datei sichern           (nur lesen, FLASH-Typ)
    flash   Firmware-IMG schreiben (wie "Update" im Original-Tool)

Benötigt: python3, pyusb  (Debian/Ubuntu: sudo apt install python3-usb,
          Arch: sudo pacman -S python-pyusb, Fedora: sudo dnf install python3-pyusb)
"""

import argparse
import datetime
import os
import sys
import time

VID = 0x0639
# 0x7218 = CH7218 (Standard), 0x7219 = "Customer"-Default im Original,
# 0x7216/0x7217 werden vom Original zusätzlich per SetupDi gesucht.
PIDS = (0x7218, 0x7219, 0x7216, 0x7217)

REQ_WRITE = 0xA0
REQ_READ = 0xB0
TIMEOUT_MS = 5000

IMG_SIZE = 0x10000
IMG_PREFIX = "CH7218A-IMG."

# Register
REG_VERSION = 0x5002      # 2 Byte: [lo, hi] -> V{lo>>4:02}.{lo&15:02}.{hi}
REG_MEMTYPE = 0x0307      # Bit0: 1 = EEPRAM, 0 = FLASH
REG_CLOCK = 0x0403        # Bits 7..6: 2 = Crystal 60MHz, 3 = Crystal 25MHz, sonst RC 12.5MHz
REG_SPI_CMD = 0x0520      # 16/32-Byte SPI-Befehlspuffer
REG_SPI_GO = 0x052B       # Trigger: 0 = Befehl, 2 = Befehl + Daten schreiben, 4 = lesen
REG_SPI_DATA = 0x0510     # Status- / Lesedaten
REG_UNLOCK = 0x0410       # Schlüssel 5D 5C 5B 5A
REG_UNLOCK_STAT = 0x0469

CLOCK_NAMES = {2: "Crystal 60MHz", 3: "Crystal 25MHz"}


class ToolError(Exception):
    pass


def die(msg, code=1):
    raise ToolError(msg)


# Ausgabe-Hooks (die GUI ersetzt diese)
def log(msg=""):
    print(msg, flush=True)


def _progress_cli(label, done, total):
    pct = 100.0 * done / total if total else 100.0
    end = "\n" if done >= total else ""
    print(f"\r  {label}: {pct:6.2f} %", end=end, flush=True)


PROGRESS = _progress_cli


def progress_printer(label, done, total):
    PROGRESS(label, done, total)


def _read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def _write_bytes(path, data):
    with open(path, "wb") as fh:
        fh.write(data)


def sleep_us(us):
    time.sleep(us / 1_000_000)


# --------------------------------------------------------------------------
# USB-Zugriff (entspricht CH_USB_ReadRegMap / CH_USB_WriteRegMap)
# --------------------------------------------------------------------------
class Chip:
    def __init__(self, usbdev, trace=None):
        self.dev = usbdev
        self.trace = trace

    def _log(self, kind, reg, data):
        if self.trace:
            self.trace.write(f"{kind} {reg:04X} {bytes(data).hex(' ')}\n")

    def write(self, reg, data):
        data = bytes(data)
        self._log("W", reg, data)
        n = self.dev.ctrl_transfer(0x40, REQ_WRITE, 0, reg, data, TIMEOUT_MS)
        if n != len(data):
            raise IOError(f"Schreiben auf Register 0x{reg:04X}: nur {n}/{len(data)} Bytes")

    def read(self, reg, length):
        data = bytes(self.dev.ctrl_transfer(0xC0, REQ_READ, 0, reg, length, TIMEOUT_MS))
        self._log("R", reg, data)
        if len(data) != length:
            raise IOError(f"Lesen von Register 0x{reg:04X}: nur {len(data)}/{length} Bytes")
        return data

    # ---- Infos (0x404f70 im Original) ----
    def version_bytes(self):
        return self.read(REG_VERSION, 2)

    def version_str(self):
        lo, hi = self.version_bytes()
        return f"V{lo >> 4:02d}.{lo & 0xF:02d}.{hi}"

    def is_eepram(self):
        return bool(self.read(REG_MEMTYPE, 1)[0] & 1)

    def clock_code(self):
        return self.read(REG_CLOCK, 1)[0] >> 6


def find_device(vid=None, pid=None, trace=None):
    try:
        import usb.core
    except ImportError:
        die("pyusb fehlt. Installieren mit:\n"
            "  Debian/Ubuntu: sudo apt install python3-usb\n"
            "  Arch:          sudo pacman -S python-pyusb\n"
            "  Fedora:        sudo dnf install python3-pyusb\n"
            "  oder:          pip install pyusb")
    backend = None
    lib = os.environ.get("CH7218_LIBUSB")
    if lib and os.path.exists(lib):
        import usb.backend.libusb1
        backend = usb.backend.libusb1.get_backend(find_library=lambda _n: lib)
    vid = vid or VID
    pids = (pid,) if pid else PIDS
    for p in pids:
        d = usb.core.find(idVendor=vid, idProduct=p, backend=backend)
        if d is not None:
            try:
                d.ctrl_transfer(0xC0, REQ_READ, 0, REG_VERSION, 2, TIMEOUT_MS)
            except usb.core.USBError as e:
                if getattr(e, "errno", None) == 13:
                    die(f"Gerät {vid:04x}:{p:04x} gefunden, aber keine Berechtigung.\n"
                        "Zugriff einrichten (udev-Regel 70-ch7218.rules) und Dock neu anstecken.")
                raise
            return Chip(d, trace), p
    return None, None


# --------------------------------------------------------------------------
# SPI-Flash-Engine (FLASH-Typ). Der 32-Byte-Puffer ist - wie im Original
# (globaler Puffer bei 0x58c4bc) - persistent; es werden immer nur die
# Bytes geändert, die das Original ändert.
# --------------------------------------------------------------------------
class SpiFlash:
    def __init__(self, chip):
        self.c = chip
        self.buf = bytearray(64)

    def load_buf_from_device(self):                     # 0x405098
        self.buf[0:16] = self.c.read(REG_SPI_CMD, 16)

    def _send16(self):
        self.c.write(REG_SPI_CMD, self.buf[0:16])

    def _go(self, v):
        self.c.write(REG_SPI_GO, [v])

    def _addr(self, a):
        self.buf[1] = (a >> 16) & 0xFF
        self.buf[2] = (a >> 8) & 0xFF
        self.buf[3] = a & 0xFF

    def wren(self):                                     # 06
        self.buf[0] = 0x06
        self.buf[0xA], self.buf[0xB] = 0x10, 0x01
        self._send16()
        self._go(0)

    def rdsr(self):                                     # 05
        self.buf[0] = 0x05
        self.buf[0xA:0xE] = b"\x10\x05\x01\x00"
        self._send16()
        self._go(4)
        return self.c.read(REG_SPI_DATA, 1)[0]

    def unlock(self):                                   # erster Teil von 0x404e40
        self.c.read(REG_UNLOCK_STAT, 1)
        self.c.write(REG_UNLOCK, b"\x5d\x5c\x5b\x5a")
        self.c.read(REG_UNLOCK_STAT, 1)

    def prepare(self):                                  # 0x404e40
        self.unlock()
        if self.rdsr() & 0x80:                          # SRWD gesetzt -> Status-Register löschen
            self.wren()
            self.buf[0] = 0x01
            self.buf[0xA], self.buf[0xB] = 0x10, 0x03
            self.buf[0xC], self.buf[0xD] = 0x01, 0x00
            self.buf[0x10] = 0x00
            self._send16()
            self._go(2)
            sleep_us(200)
            sleep_us(50_000)

    def erase_64k_block0(self):                         # 0x403c50 (D8 @ 0)
        self.buf[0:4] = b"\xd8\x00\x00\x00"
        self.buf[0xA], self.buf[0xB] = 0x40, 0x01
        self._send16()
        self._go(0)
        sleep_us(1_000_000)
        while self.rdsr() & 1:
            pass
        sleep_us(1_000_000)

    def erase_first_60k(self):                          # 0x403d10 (52 @ 0, 7x 20 @ 0x8000..0xE000)
        self.wren()
        if not self.rdsr() & 2:
            return False
        self.buf[0:4] = b"\x52\x00\x00\x00"
        self.buf[0xA], self.buf[0xB] = 0x40, 0x01
        self._send16()
        self._go(0)
        while self.rdsr() & 1:
            pass
        for i in range(7):
            self.wren()
            if not self.rdsr() & 2:
                return False
            self.buf[0] = 0x20
            self._addr((i + 8) << 12)
            self.buf[0xA], self.buf[0xB] = 0x40, 0x01
            self._send16()
            self._go(0)
            while self.rdsr() & 1:
                pass
        return True

    def program(self, img, length, progress):           # 0x403f40
        n16, rem = length >> 4, length & 0xF
        k = addr = 0
        while True:
            self.wren()
            if k == n16 and rem == 0:
                break
            self.buf[0] = 0x02
            self._addr(addr)
            self.buf[0xA:0xE] = b"\x40\x03\x10\x00"
            chunk = bytes(img[addr:addr + 16])
            self.buf[0x10:0x20] = chunk + b"\xff" * (16 - len(chunk))
            self.c.write(REG_SPI_CMD, self.buf[0:0x20])
            self._go(2)
            if (addr & 0xFFF) == 0:
                progress("Programmieren", addr, length)
            k += 1
            addr += 16
            if k > n16:
                break
        progress("Programmieren", length, length)

    def read_chunk(self, addr, n=16):                   # Fast-Read 0B
        self.buf[0] = 0x0B
        self._addr(addr)
        self.buf[4] = 0x00
        self.buf[0xA:0xE] = b"\x50\x05\x10\x00"
        self._send16()
        self._go(4)
        return self.c.read(REG_SPI_DATA, n)

    def read_range(self, start, end, progress=None, label="Lesen"):
        out = bytearray()
        for a in range(start, end, 16):
            out += self.read_chunk(a)
            if progress and ((a - start) & 0xFFF) == 0:
                progress(label, a - start, end - start)
        if progress:
            progress(label, end - start, end - start)
        return out


# --------------------------------------------------------------------------
# Prüfsummen der gerätespezifischen Daten im letzten 4-KB-Sektor (0x404540)
# --------------------------------------------------------------------------
def check_key_info(rb):
    """rb: 64-KB-Puffer (gültig ab 0xF000). Gibt (ok, fehlertext) zurück."""
    if not (rb[0xF2FF] == 0 and rb[0xF2FE] == 0):
        if sum(rb[0xF200:0xF2FE]) & 0xFFFF != rb[0xF2FE] | rb[0xF2FF] << 8:
            return False, "SVID"
    if sum(rb[0xF800:0xFF3C]) & 0xFFFF != rb[0xFF3C] | rb[0xFF3D] << 8:
        return False, "HDCP"
    if (sum(rb[0xFFCA:0xFFD2]) & 0xFF) + 1 != rb[0xFFD2]:
        return False, "TRIM1"
    if (sum(rb[0xFFD3:0xFFDB]) & 0xFF) + 1 != rb[0xFFDB]:
        return False, "TRIM2"
    if sum(rb[0xFFE0:0xFFFE]) & 0xFFFF != rb[0xFFFE] | rb[0xFFFF] << 8:
        return False, "HEADER"
    return True, ""


# --------------------------------------------------------------------------
# IMG-Datei prüfen (Größe, Name, "USB burning"-Regel) wie im Original
# --------------------------------------------------------------------------
def load_img(path):
    if not os.path.isfile(path):
        die("[Error]: IMG File path does not exist !!!")
    data = _read_bytes(path)
    if len(data) != IMG_SIZE:
        die(f"[Error]: IMG file does not comply with regulations (SIZE) !!!  ({len(data)} statt {IMG_SIZE} Bytes)")
    name = os.path.basename(path)
    # Original: Right(name, L).Left(12) == "CH7218A-IMG." für L in 29,30,30,31,
    # danach zwei Zahlen per Right(n).Left(2).
    lens = (0x1D, 0x1E, 0x1E, 0x1F)
    n1_off = (0x0C, 0x0C, 0x0D, 0x0D)
    n2_off = (0x09, 0x09, 0x0A, 0x0A)
    ok = False
    for i in range(4):
        s = name[-lens[i]:]
        if s[:12] == IMG_PREFIX:
            ok = True
            break
    if not ok:
        die("[Error]: IMG file does not comply with regulations (Name) !!!\n"
            "Die Datei muss so heißen wie geliefert, z. B. CH7218A-IMG.G607E.09.09.08.IMG")

    def atoi(t):
        digits = ""
        for ch in t.strip():
            if ch.isdigit():
                digits += ch
            else:
                break
        return int(digits) if digits else 0

    n1 = atoi(s[-n1_off[i]:][:2]) & 0xFF
    n2 = atoi(s[-n2_off[i]:][:2]) & 0xFF
    if (n1 < 7 and n2 % 2 == 1) or n1 == 7:
        die("[Error]: The IMG file does not conform to USB burning, please check !!!")
    return bytearray(data)


def stamp():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


# --------------------------------------------------------------------------
# Update FLASH-Typ (0x405070)
# --------------------------------------------------------------------------
def update_flash(chip, img, clock, outdir, backup=True):
    spi = SpiFlash(chip)

    if backup:
        # Zusatz gegenüber dem Original: vollständige Sicherung vor jedem Schreibzugriff.
        spi.load_buf_from_device()
        spi.unlock()
        dump = spi.read_range(0, IMG_SIZE, progress_printer, "Sicherung lesen")
        bpath = os.path.join(outdir, f"ch7218-backup-{stamp()}.bin")
        _write_bytes(bpath, dump)
        log(f"  Sicherung gespeichert: {bpath}")

    spi.load_buf_from_device()
    spi.prepare()

    work = bytearray(img)
    if (clock << 6) == img[0xFFE0]:
        length = IMG_SIZE - 0x1000
        log("[Status]: Modus: erste 60 KB neu schreiben, letzter 4-KB-Sektor (Keys) bleibt unberührt")
        erase = "60k"
        if not spi.erase_first_60k():
            log("  Warnung: Write-Enable nicht bestätigt (Original ignoriert das ebenfalls)")
    else:
        length = IMG_SIZE
        log("[Status]: Modus: kompletter 64-KB-Block, gerätespezifische Daten werden übernommen")
        rb = bytearray(IMG_SIZE)
        rb[0xF000:0x10000] = spi.read_range(0xF000, 0x10000)
        ok, what = check_key_info(rb)
        if not ok:
            log(f"[Error]: Read exception ({what}) !")
            die("[Result]: The key information read is abnormal, please check !!!\n"
                "Es wurde NICHTS geschrieben.")
        work[0xF200:0xF300] = rb[0xF200:0xF300]
        work[0xF800:0xFFE0] = rb[0xF800:0xFFE0]
        lpath = os.path.join(outdir, "FW_Last_Data(4K).bin")
        _write_bytes(lpath, work)
        log(f"  Zusammengeführtes Image gespeichert: {lpath}")
        erase = "64k"
        spi.wren()
        spi.erase_64k_block0()

    attempt = 1
    while True:
        spi.program(work, length, progress_printer)
        log("[Status]: Verifying...")
        rb = bytearray(length)
        n16 = length >> 4
        for k in range(n16):
            a = k * 16
            rb[a:a + 16] = spi.read_chunk(a)
            if (a & 0xFFF) == 0:
                progress_printer("Prüfen", a, length)
        progress_printer("Prüfen", length, length)
        bad = next((i for i in range(length) if work[i] != rb[i]), None)
        if bad is None:
            log("[Result]: FW Update Successful !!!")
            return True
        if attempt >= 4:
            die(f"[Result]: FW Update Failed !!! ({bad:04X})")
        attempt += 1
        log(f"[Status]: Retry ! ({bad:04X})")
        if erase == "60k":
            spi.erase_first_60k()
        else:
            spi.wren()
            spi.erase_64k_block0()


# --------------------------------------------------------------------------
# Update EEPRAM-Typ (0x4059b0)
# --------------------------------------------------------------------------
def update_eepram(chip, img, outdir, backup=True):
    buf = bytearray(64)

    def skip(i):
        return 0x780 <= i < 0x7FF          # 0xF000..0xFFDF wird nie angefasst

    def read_all(label):
        rb = bytearray(IMG_SIZE)
        for i, a in enumerate(range(0, IMG_SIZE, 0x20)):
            if skip(i):
                continue
            buf[0], buf[1], buf[2] = 0xA6, (a >> 8) & 0xFF, (i << 5) & 0xFF
            chip.write(0x0738, buf[0:3])
            sleep_us(500)
            chip.write(0x0738, [0xA7])
            sleep_us(500)
            rb[a:a + 0x20] = chip.read(0x0705, 0x20)
            sleep_us(3000)
            if (a & 0xFFF) == 0:
                progress_printer(label, a, IMG_SIZE)
        progress_printer(label, IMG_SIZE, IMG_SIZE)
        return rb

    chip.write(0xA5F0, [0xA5])
    sleep_us(2000)
    chip.write(0xA5F0, [0xA5])
    sleep_us(2000)

    attempt = 1
    first = True
    while True:
        chip.write(0x0905, [0x02])
        chip.write(0x041F, [0xA7])
        buf[0:4] = b"\x5d\x5c\x5b\x5a"
        chip.write(0x0410, buf[0:4])
        buf[0:4] = b"\x07\x12\x09\x01"
        chip.write(0x0734, buf[0:4])

        if first and backup:
            # Zusatz: Sicherung mit der Lese-Routine des Originals (0xF000..0xFFDF wird nicht gelesen)
            dump = read_all("Sicherung lesen")
            bpath = os.path.join(outdir, f"ch7218-backup-{stamp()}.bin")
            _write_bytes(bpath, dump)
            log(f"  Sicherung gespeichert: {bpath}")
        first = False

        log("[Status]: Programming ...")
        for i, a in enumerate(range(0, IMG_SIZE, 0x20)):
            if skip(i):
                continue
            buf[0], buf[1], buf[2] = 0xA6, (a >> 8) & 0xFF, (i << 5) & 0xFF
            buf[3:0x23] = img[a:a + 0x20]
            chip.write(0x0738, buf[0:0x23])
            sleep_us(5000)
            if (a & 0xFFF) == 0:
                progress_printer("Programmieren", a, IMG_SIZE)
        progress_printer("Programmieren", IMG_SIZE, IMG_SIZE)

        log("[Status]: Verifying...")
        rb = read_all("Prüfen")
        bad = next((i for i in range(IMG_SIZE)
                    if img[i] != rb[i] and not (0xF000 <= i <= 0xFFDF)), None)
        if bad is None:
            log("[Result]: FW Update Successful !!!")
            return True
        if attempt >= 4:
            die(f"[Result]: FW Update Failed !!! ({bad:04X})")
        attempt += 1
        log(f"[Status]: Retry ! ({bad:04X})")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def describe(chip, pid):
    eep = chip.is_eepram()
    clk = chip.clock_code()
    mem = "EEPRAM" if eep else "FLASH"
    log(f"[Status]: Detected USB device - Chrontel CH7218 ({VID:04x}:{pid:04x}, {mem}, "
          f"{CLOCK_NAMES.get(clk, 'RC 12.5MHz')})")
    log(f"[FW Version]: {chip.version_str()}")
    return eep, clk


def open_or_die(args, trace=None):
    chip, pid = find_device(args.vid, args.pid, trace)
    if chip is None:
        die("Kein CH7218 gefunden (0639:7218). Dock per USB-C anstecken und mit 'lsusb' prüfen.")
    return chip, pid


def fw_version_in_image(data):
    """Version aus der Gerätekennungs-Tabelle der Firmware ('CH7218D' + 2 Byte)."""
    i = bytes(data[:0xF000]).find(b"CH7218D")
    if i < 0 or i + 9 > 0xF000:
        return None
    lo, hi = data[i + 7], data[i + 8]
    return f"V{lo >> 4:02d}.{lo & 0xF:02d}.{hi}"


def cmd_info(args):
    chip, pid = open_or_die(args)
    eep, clk = describe(chip, pid)
    if args.img:
        img = load_img(args.img)
        log(f"[IMG  Path]: {args.img}")
        log(f"Version in Datei: {fw_version_in_image(img) or 'unbekannt'}")
        if eep:
            log("Update-Weg: EEPRAM (32-Byte-Seiten über 0x0738, Bereich 0xF000-0xFFDF bleibt unberührt)")
        elif (clk << 6) == img[0xFFE0]:
            log("Update-Weg: FLASH, 60 KB (letzter 4-KB-Sektor bleibt unberührt)")
        else:
            log("Update-Weg: FLASH, 64 KB (Key-Daten werden vom Gerät übernommen)")


def cmd_backup(args):
    chip, pid = open_or_die(args)
    eep, _ = describe(chip, pid)
    if eep:
        die("Sicherung im Nur-Lese-Modus wird nur für den FLASH-Typ unterstützt.\n"
            "Beim EEPRAM-Typ legt 'flash' vor dem Schreiben automatisch eine Sicherung an.")
    spi = SpiFlash(chip)
    spi.load_buf_from_device()
    spi.unlock()
    dump = spi.read_range(0, IMG_SIZE, progress_printer, "Lesen")
    out = args.output or f"ch7218-backup-{stamp()}.bin"
    _write_bytes(out, dump)
    ok, what = check_key_info(dump)
    log(f"Gespeichert: {out}")
    log(f"Version in Sicherung: {fw_version_in_image(dump) or 'unbekannt'}")
    log("Key-Daten (SVID/HDCP/TRIM/HEADER): " + ("OK" if ok else f"Prüfsumme FEHLERHAFT ({what})"))


def cmd_flash(args):
    img = load_img(args.img)
    trace = open(args.trace, "w") if args.trace else None
    chip, pid = open_or_die(args, trace)
    eep, clk = describe(chip, pid)
    log(f"[IMG  Path]: {args.img}")
    log(f"[Update FW]: {os.path.basename(args.img)}")
    log(f"Version in Datei: {fw_version_in_image(img) or 'unbekannt'}")
    if not args.yes:
        log("\nWÄHREND DES UPDATES: Dock NICHT abstecken, Laptop nicht in den Standby schicken.")
        if input("Update jetzt starten? [ja/nein] ").strip().lower() not in ("ja", "j", "yes", "y"):
            log("Abgebrochen, nichts geschrieben."); return
    outdir = args.outdir or os.getcwd()
    try:
        if eep:
            update_eepram(chip, img, outdir, backup=not args.no_backup)
        else:
            update_flash(chip, img, clk, outdir, backup=not args.no_backup)
    except ToolError:
        raise
    except Exception as e:
        die(f"\nUSB-Fehler: {e}\n"
            "Dock NICHT abstecken. Das Update einfach erneut starten, es löscht und schreibt neu.")
    finally:
        if trace:
            trace.close()
    time.sleep(1)
    log("Fertig. Dock jetzt ab- und wieder anstecken und mit 'info' die Version prüfen.")


def check_restore(chip, backup):
    """Prüft, ob eine Sicherung gefahrlos auf genau dieses Dock zurückgespielt werden kann.
    Gibt den Takt-Code zurück, sonst ToolError."""
    if chip.is_eepram():
        die("Zurückspielen wird nur für den FLASH-Typ unterstützt.")
    clk = chip.clock_code()
    ok, what = check_key_info(backup)
    if not ok:
        die(f"Die Sicherung ist beschädigt (Prüfsumme {what}). Abbruch, nichts geschrieben.")
    if backup[0xFFE0] != (clk << 6):
        die("Der Header der Sicherung passt nicht zum Takt dieses Docks. Abbruch, nichts geschrieben.")
    spi = SpiFlash(chip)
    spi.load_buf_from_device()
    spi.unlock()
    dev_tail = spi.read_range(0xF000, IMG_SIZE)
    if bytes(dev_tail) != bytes(backup[0xF000:IMG_SIZE]):
        die("Diese Sicherung stammt nicht von diesem Dock (Key-Bereich 0xF000-0xFFFF weicht ab).\n"
            "Abbruch, nichts geschrieben.")
    return clk


def load_backup(path):
    if not os.path.isfile(path):
        die(f"Datei nicht gefunden: {path}")
    data = _read_bytes(path)
    if len(data) != IMG_SIZE:
        die(f"Keine gültige Sicherung: {len(data)} statt {IMG_SIZE} Bytes.")
    return bytearray(data)


def cmd_restore(args):
    backup = load_backup(args.backup)
    trace = open(args.trace, "w") if getattr(args, "trace", None) else None
    chip, pid = open_or_die(args, trace)
    describe(chip, pid)
    log(f"[Sicherung]: {args.backup}")
    log(f"Version in Sicherung: {fw_version_in_image(backup) or 'unbekannt'}")
    clk = check_restore(chip, backup)
    log("Prüfung OK: Sicherung gehört zu diesem Dock, Key-Bereich identisch.")
    if not args.yes:
        log("\nWÄHREND DES VORGANGS: Dock NICHT abstecken, Laptop nicht in den Standby schicken.")
        if input("Sicherung jetzt zurückspielen? [ja/nein] ").strip().lower() not in ("ja", "j", "yes", "y"):
            log("Abgebrochen, nichts geschrieben."); return
    outdir = getattr(args, "outdir", None) or os.getcwd()
    try:
        update_flash(chip, backup, clk, outdir, backup=True)
    except ToolError:
        raise
    except Exception as e:
        die(f"\nUSB-Fehler: {e}\n"
            "Dock NICHT abstecken. Den Vorgang einfach erneut starten, er löscht und schreibt neu.")
    finally:
        if trace:
            trace.close()
    time.sleep(1)
    log("Fertig. Dock jetzt ab- und wieder anstecken und mit 'info' die Version prüfen.")


def main():
    p = argparse.ArgumentParser(description="Linux-Firmware-Updater für Chrontel CH7218 (z. B. Switch-2-Dock S3 Max)")
    p.add_argument("--vid", type=lambda x: int(x, 16), help="USB-Vendor-ID (hex), Standard 0639")
    p.add_argument("--pid", type=lambda x: int(x, 16), help="USB-Product-ID (hex), Standard 7218")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("info", help="Gerät und Firmware-Version anzeigen (nur lesen)")
    s.add_argument("img", nargs="?", help="optional: IMG-Datei, zeigt den Update-Weg an")
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("backup", help="64-KB-Flash in Datei sichern (nur lesen)")
    s.add_argument("-o", "--output")
    s.set_defaults(func=cmd_backup)

    s = sub.add_parser("flash", help="Firmware-IMG schreiben")
    s.add_argument("img")
    s.add_argument("-y", "--yes", action="store_true", help="ohne Rückfrage")
    s.add_argument("--no-backup", action="store_true", help="keine Sicherung vor dem Schreiben")
    s.add_argument("--outdir", help="Ordner für Sicherung / FW_Last_Data (Standard: aktueller Ordner)")
    s.add_argument("--trace", help="alle USB-Transfers in diese Datei protokollieren")
    s.set_defaults(func=cmd_flash)

    s = sub.add_parser("restore", help="eine mit diesem Tool erstellte Sicherung zurückspielen")
    s.add_argument("backup")
    s.add_argument("-y", "--yes", action="store_true", help="ohne Rückfrage")
    s.add_argument("--outdir", help="Ordner für die neue Sicherung (Standard: aktueller Ordner)")
    s.add_argument("--trace", help="alle USB-Transfers in diese Datei protokollieren")
    s.set_defaults(func=cmd_restore)

    args = p.parse_args()
    try:
        args.func(args)
    except ToolError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()

# Switch 2 Dock S3 Max – Linux Firmware Updater

Firmware-Updater für Linux für das **Switch-2-Dock „S3 Max“** und andere Geräte mit dem
**Chrontel CH7218** (USB-C → HDMI). Der Hersteller liefert nur ein Tool für Windows und macOS
(„Chrontel CH7218 Update Tool V01.01.03“). Dieses Projekt baut es für Linux nach: als
**AppImage mit grafischer Oberfläche** und als Python-Skript für die Kommandozeile.

> 🇬🇧 **English:** Linux firmware updater for the Switch 2 dock "S3 Max" and other Chrontel
> CH7218 based USB-C → HDMI devices. It is a re-implementation of the vendor's Windows tool,
> made by reverse-engineering its USB protocol. Download the AppImage from *Releases* and select
> the `.IMG` file from the vendor's update kit. Use at your own risk.

![Oberfläche](docs/screenshot.png)

## Funktionen

- **Gerät prüfen:** zeigt Firmware-Version, Speichertyp (FLASH/EEPRAM) und Takt, dazu die Version, die *in der IMG-Datei* steckt
- **Sicherung:** liest den kompletten 64-KB-Flash in eine Datei, ohne etwas zu schreiben
- **Firmware flashen:** gleicher Ablauf wie im Original-Tool, mit denselben Prüfungen und Wiederholungen. Vorher wird automatisch eine Sicherung angelegt
- **Sicherung zurückspielen:** zurück auf den vorherigen Stand. Akzeptiert nur Sicherungen, deren gerätespezifischer Bereich exakt mit dem angesteckten Dock übereinstimmt
- **USB-Zugriff einrichten:** installiert die udev-Regel per `pkexec`

Gerätespezifische Daten (HDCP-Keys, SVID, Trim-Werte im letzten 4-KB-Sektor) werden
**nie** aus der IMG-Datei übernommen. Bevor irgendetwas gelöscht wird, prüft das Tool deren
Prüfsummen.

## Schnellstart (AppImage)

1. `CH7218-Firmware-Update-x86_64.AppImage` aus den [Releases](../../releases) laden
2. Ausführbar machen und starten:
   ```bash
   chmod +x CH7218-Firmware-Update-x86_64.AppImage
   ./CH7218-Firmware-Update-x86_64.AppImage
   ```
3. Dock per USB-C anstecken und einmalig **„USB-Zugriff einrichten“** klicken, danach das Dock neu anstecken
4. Über **„Durchsuchen...“** die Firmware wählen, z. B.
   `S3_Max_Firmware_Upgrade_Kit/Windows/CH7218A-IMG.G607E.09.09.08.IMG`
5. Der Reihe nach **1. Gerät prüfen → 2. Sicherung → 3. Firmware flashen**
6. Dock ab- und wieder anstecken und mit **„1. Gerät prüfen“** die neue Version kontrollieren

Sicherungen und USB-Protokolle landen in `~/CH7218-Update/`.

Startet das AppImage nicht und es erscheint eine Meldung zu FUSE:
`./CH7218-Firmware-Update-x86_64.AppImage --appimage-extract-and-run`

> ⚠️ Während des Flashens das Dock **nicht abstecken** und den Rechner **nicht in den Standby** schicken.

## Kommandozeile

Mit dem AppImage (`./CH7218-…AppImage <befehl>`) oder direkt mit Python
(benötigt `pyusb`: Arch `python-pyusb`, Debian/Ubuntu `python3-usb`, Fedora `python3-pyusb`):

```bash
python3 ch7218_update.py info  CH7218A-IMG.G607E.09.09.08.IMG   # nur lesen
python3 ch7218_update.py backup -o sicherung.bin                  # nur lesen
python3 ch7218_update.py flash CH7218A-IMG.G607E.09.09.08.IMG --trace usb-log.txt
python3 ch7218_update.py restore sicherung.bin
```

udev-Regel manuell installieren:

```bash
sudo cp 70-ch7218.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
```

## Firmware-Dateien

Die Firmware gehört dem Hersteller und ist **nicht** in diesem Repository enthalten.
Sie liegt dem offiziellen Update-Kit bei (Ordner `Windows`, Datei `CH7218A-IMG.….IMG`).

**Hinweis zur Versionsnummer:** Der Dateiname sagt nichts Verlässliches über die Version aus.
`CH7218A-IMG.G607E.09.09.08.IMG` enthält zum Beispiel die Firmware **V09.09.81**. Ein S3 Max
wurde mit **V09.09.84** ausgeliefert, das Update war dort also ein Downgrade. „Gerät prüfen“
zeigt deshalb beide Versionen an, die im Dock und die in der Datei. Über „Sicherung
zurückspielen“ kommt man jederzeit zurück.

## Wie funktioniert das?

Das Windows-Tool besteht aus einer MFC-Oberfläche und `CH_USB.dll` (statisch gelinktes libusb).
Das Gerät meldet sich als USB-Billboard-Gerät `0639:7218`. Alle Zugriffe sind
Vendor-Control-Transfers auf Register, ein Treiber ist dafür nicht nötig. Die Details stehen in
[docs/PROTOCOL.md](docs/PROTOCOL.md).

## Tests

Ohne Gerät, gegen einen Register-Simulator des Chips:

```bash
python3 tests/test_simulator.py
```

Geprüft werden beide Update-Wege (FLASH 60 KB / 64 KB), der EEPRAM-Weg, der Abbruch bei
beschädigten Key-Daten, die Wiederholungslogik, Sicherung → Flashen → Zurückspielen und die
Dateinamen-Regeln.

## AppImage selbst bauen

```bash
sudo apt install squashfs-tools libusb-1.0-0   # bzw. squashfs-tools libusb unter Arch
./appimage/build-appimage.sh                   # Ergebnis: dist/CH7218-Firmware-Update-x86_64.AppImage
```

## Getestet

| Gerät | Chip-Variante | Vorher → Nachher | Ergebnis |
|---|---|---|---|
| Switch 2 Dock S3 Max | CH7218, FLASH, Crystal 25MHz | V09.09.84 → V09.09.81 | ✅ |

Rückmeldungen zu anderen Geräten gerne als Issue, idealerweise mit der Ausgabe von „Gerät prüfen“.

## Haftungsausschluss

Inoffizielles Projekt, ohne Verbindung zu Chrontel, Nintendo oder dem Hersteller des Docks.
Firmware-Updates können ein Gerät unbrauchbar machen. Nutzung auf eigenes Risiko.

## Lizenz

[MIT](LICENSE). Das AppImage enthält Komponenten von Drittanbietern (Python, Tcl/Tk, pyusb,
libusb), siehe [THIRD_PARTY.md](THIRD_PARTY.md).

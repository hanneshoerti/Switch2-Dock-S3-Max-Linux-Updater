# CH7218 USB-Update-Protokoll

Rekonstruiert aus `S3 Max Update Tool N.exe` (Chrontel CH7218 Update Tool V01.01.03) und
`CH_USB.dll`. Adressen in Klammern verweisen auf Funktionen in der EXE, Image-Basis `0x400000`.

## USB

| | |
|---|---|
| Gerät | VID `0x0639`, PID `0x7218` („Chrontel / Billboard / CH7218“). Das Original sucht zusätzlich `0x7219` sowie `0x7216`/`0x7217` |
| Register schreiben | `bmRequestType=0x40`, `bRequest=0xA0`, `wValue=0`, `wIndex=Register`, Daten |
| Register lesen | `bmRequestType=0xC0`, `bRequest=0xB0`, `wValue=0`, `wIndex=Register`, Länge |
| Timeout | 5000 ms |

Ein Interface wird nicht geclaimt, alle Transfers gehen an das Gerät (Recipient Device).

## Register

| Register | Bedeutung |
|---|---|
| `0x5002` (2 Byte) | Firmware-Version `[lo, hi]` → `V{lo>>4:02}.{lo&15:02}.{hi}` |
| `0x5003` | Das Original schreibt nach dem Update `Wert+1` und liest zurück (Verbindungstest) |
| `0x0307` Bit 0 | Speichertyp: 1 = „EEPRAM“, 0 = „FLASH“ (SPI) |
| `0x0403` Bits 7–6 | Takt: 2 = Crystal 60 MHz, 3 = Crystal 25 MHz, sonst RC 12.5 MHz |
| `0x0410` (4 Byte) | Schlüssel `5D 5C 5B 5A` |
| `0x0469` | wird vor/nach dem Schlüssel gelesen (Ergebnis wird ignoriert) |
| `0x0510…` | SPI-Status bzw. Lesedaten (16 Byte) |
| `0x0520…` | SPI-Befehlspuffer (16 Byte Befehl, +16 Byte Schreibdaten ab `0x0530`) |
| `0x052B` | SPI-Trigger: `0` = Befehl, `2` = Befehl + Daten schreiben, `4` = lesen |

In der Firmware steht die Version zusätzlich hinter der Kennung `CH7218D`
(z. B. `43 48 37 32 31 38 44 99 51` → V09.09.81).

## FLASH-Typ: SPI über den Befehlspuffer

Der Puffer (`buf`, 32 Byte) ist im Original global und persistent. Vor dem Update wird er mit
den aktuellen Werten von `0x0520` (16 Byte) gefüllt, danach werden nur einzelne Bytes geändert.

| Befehl | buf[0] | buf[1..3] | buf[4] | buf[0xA..0xD] | Trigger | Danach |
|---|---|---|---|---|---|---|
| WREN | `06` | – | – | `10 01 · ·` | 0 | |
| RDSR | `05` | – | – | `10 05 01 00` | 4 | 1 Byte von `0x0510` lesen |
| WRSR | `01` | – | – | `10 03 01 00` | 2 | (nur bei gesetztem SRWD-Bit 7) |
| Sector Erase 4K | `20` | Adresse | – | `40 01 · ·` | 0 | RDSR bis WIP=0 |
| Block Erase 32K | `52` | Adresse | – | `40 01 · ·` | 0 | RDSR bis WIP=0 |
| Block Erase 64K | `D8` | Adresse | – | `40 01 · ·` | 0 | 1 s warten, RDSR bis WIP=0, 1 s warten |
| Page Program | `02` | Adresse | – | `40 03 10 00` | 2 | 32 Byte ab `0x0520` schreiben (16 Byte Daten in buf[0x10..0x1F]) |
| Fast Read | `0B` | Adresse | `00` | `50 05 10 00` | 4 | 16 Byte von `0x0510` lesen |

`·` = Byte bleibt unverändert. Der Befehl wird immer erst mit 16 Byte (bzw. 32 Byte bei Page
Program) nach `0x0520` geschrieben, danach kommt ein einzelnes Byte an `0x052B`.

### Ablauf (`0x405070`)

1. `buf[0..15] ← read(0x0520, 16)`
2. Vorbereitung (`0x404e40`): read `0x0469`, write `0x0410 = 5D 5C 5B 5A`, read `0x0469`,
   RDSR. Ist Bit 7 gesetzt: WREN + WRSR, 200 µs + 50 ms warten
3. **Weg A**, wenn `(Takt << 6) == IMG[0xFFE0]` (Header passt zum Board):
   - Länge = `0xF000`
   - Löschen (`0x403d10`): WREN, RDSR (WEL prüfen), `52 @ 0x0000`, dann 7 × (WREN, RDSR, `20 @ 0x8000…0xE000`)
   - Der letzte 4-KB-Sektor `0xF000–0xFFFF` bleibt unberührt
4. **Weg B**, sonst:
   - Länge = `0x10000`
   - `0xF000–0xFFFF` vom Gerät lesen und Prüfsummen kontrollieren (`0x404540`, siehe unten). Bei einem Fehler wird abgebrochen
   - Gerätedaten ins Image übernehmen: `IMG[0xF200..0xF2FF]` und `IMG[0xF800..0xFFDF]` ← Gerät
   - Zusammengeführtes Image als `FW_Last_Data(4K).bin` speichern
   - WREN, `D8 @ 0x0000`
5. Programmieren (`0x403f40`): für jeden 16-Byte-Block WREN + Page Program. Dazwischen gibt es kein Status-Polling, am Ende ein zusätzliches WREN
6. Prüfen (`0x404250`): Fast Read über die Länge, Byte-Vergleich mit dem Image
7. Bei Abweichung bis zu 3 Wiederholungen (insgesamt 4 Versuche): erneut löschen (Weg A: `0x403d10`, Weg B: WREN + `D8`) und ab Schritt 5. Danach „FW Update Failed (Offset)“

### Prüfsummen im letzten Sektor (`0x404540`)

| Bereich | Daten | Prüfsumme |
|---|---|---|
| SVID | `0xF200–0xF2FD` | `sum & 0xFFFF == LE16(0xF2FE)`. Übersprungen, wenn `0xF2FE`/`0xF2FF` beide 0 sind |
| HDCP | `0xF800–0xFF3B` | `sum & 0xFFFF == LE16(0xFF3C)` |
| TRIM1 | `0xFFCA–0xFFD1` | `(sum & 0xFF) + 1 == [0xFFD2]` |
| TRIM2 | `0xFFD3–0xFFDA` | `(sum & 0xFF) + 1 == [0xFFDB]` |
| HEADER | `0xFFE0–0xFFFD` | `sum & 0xFFFF == LE16(0xFFFE)` |

## EEPRAM-Typ (`0x4059b0`)

1. `write 0xA5F0 = A5`, 2 ms warten, das Ganze zweimal
2. Pro Versuch: `0x0905 = 02`, `0x041F = A7`, `0x0410 = 5D 5C 5B 5A`, `0x0734 = 07 12 09 01`
3. Programmieren (`0x405500`): für jeden 32-Byte-Block *i* (Adresse *a* = 32·*i*), außer bei
   `0x780 ≤ i < 0x7FF` (also `0xF000–0xFFDF`):
   `write 0x0738 = A6, a>>8, (i<<5)&0xFF, 32 Byte Daten`, danach 5 ms warten
4. Prüfen (`0x405740`): `write 0x0738 = A6, a>>8, a&0xFF` (0,5 ms) → `write 0x0738 = A7` (0,5 ms) →
   `read 0x0705, 32` (3 ms)
5. Vergleich über 64 KB, Abweichungen in `0xF000–0xFFDF` werden ignoriert. Bis zu 4 Versuche

## Prüfung der IMG-Datei

- Die Größe muss genau 65.536 Byte betragen
- Name: `Right(name, L).Left(12) == "CH7218A-IMG."` für L ∈ {29, 30, 30, 31}
- Zwei Zahlen aus dem Namen (z. B. `…G607E.`**`09`**`.`**`09`**`.08.IMG`): erste < 7 → zweite muss gerade sein; erste == 7 → abgelehnt

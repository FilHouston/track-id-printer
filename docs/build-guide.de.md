<!--
SPDX-FileCopyrightText: 2026 Fil Houston
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Bauanleitung

[English](build-guide.md) | **Deutsch**

Diese Anleitung führt dich von einem Haufen Teile zu einem funktionierenden Track ID Printer: Teile,
Werkzeug, Verdrahtung, Image-Build, Flashen, Ersteinrichtung und Einsatz am DJ-Pult.

> **Status: Es wurde noch kein Gerät gebaut.** Die Schritte unten folgen der
> [Stückliste](../hardware/bom.md), dem [Verdrahtungsplan](../hardware/wiring.md)
> und der [Image-Konfiguration](../image/README.md), wurden aber noch nicht auf
> echter Hardware durchgeführt (Meilensteine M2–M5, siehe die
> [Roadmap](roadmap.md)). Bei Schritten mit der Markierung **UNGETESTET** sind
> Korrekturen zu erwarten. Wenn du ein Gerät baust, melde bitte, was funktioniert hat und was
> nicht, in einem [Issue](https://github.com/FilHouston/track-id-printer/issues) – genau diese
> Informationen brauchen die offenen Meilensteine.

Die englische Fassung ist maßgeblich; bei Abweichungen gilt sie.

Bau und Betrieb des Geräts erfolgen auf eigene Gefahr. Der Drucker zieht hohe
Spitzenströme, und ein Verdrahtungsfehler auf der 9-V-Schiene kann den Raspberry Pi zerstören.

## Inhalt

1. [Was du baust](#1-was-du-baust)
2. [Teile und Werkzeug](#2-teile-und-werkzeug)
3. [Teile vorbereiten und testen](#3-teile-vorbereiten-und-testen)
4. [Stromversorgung verdrahten](#4-stromversorgung-verdrahten)
5. [Signale verdrahten](#5-signale-verdrahten)
6. [Prüfung vor dem ersten Einschalten](#6-prüfung-vor-dem-ersten-einschalten)
7. [Gehäuse](#7-gehäuse)
8. [Image bauen](#8-image-bauen)
9. [microSD-Karte flashen](#9-microsd-karte-flashen)
10. [Erster Start und Einrichtung](#10-erster-start-und-einrichtung)
11. [Einsatz am DJ-Pult](#11-einsatz-am-dj-pult)
12. [Updates und Backups](#12-updates-und-backups)
13. [Fehlersuche](#13-fehlersuche)

## 1. Was du baust

Eine kleine Box mit einem 58-mm-Thermodrucker in der Frontplatte, einem beleuchteten
Taster, einer Netzwerkbuchse und einem USB-C-Stromeingang auf der Rückseite. Im Inneren:

```mermaid
flowchart LR
    PSU[USB-C-PD-Netzteil] --> PD[PD-Trigger 9 V]
    PD --> PRN[Thermodrucker]
    PD --> BUCK[Step-down 9 V → 5 V] --> PI[Raspberry Pi Zero 2 W<br/>+ Ethernet/USB-HAT]
    PD --> LED[LED-Ring des Tasters]
    PI -->|UART| PRN
    PI -->|GPIO| BTN[Taster + LED-Ring]
    PI -->|I2C| RTC[DS3231 Echtzeituhr]
    PI -->|Ethernet| SW[Switch im DJ-Netzwerk]
```

- Der Pi hört passiv im Pro-DJ-Link-Netzwerk mit und liest Tracktitel
  von den USB-Sticks oder SD-Karten der Player, strikt schreibgeschützt
  ([Architektur](architecture.md)).
- Ein Druck auf den Taster druckt den laufenden Track. Der LED-Ring
  „atmet“, solange ein Druck etwas drucken würde.
- Die Konfiguration läuft über WLAN in einer Weboberfläche; die Weboberfläche ist
  im DJ-Netzwerk nie erreichbar.

## 2. Teile und Werkzeug

### Teile

Die vollständige Liste mit Spezifikationen und Beispielpreisen (etwa 133 EUR) steht in
[hardware/bom.md](../hardware/bom.md). Kurzfassung:

| # | Teil | Hinweis |
| ---: | --- | --- |
| 1 | Raspberry Pi Zero 2 WH | „H“ = GPIO-Leiste bereits angelötet |
| 2 | Waveshare ETH/USB HUB HAT | Ethernet-Anschluss für das DJ-Netzwerk |
| 3 | microSD-Karte 16–32 GB | Typ mit hoher Haltbarkeit (High Endurance) bevorzugt |
| 4 | 58-mm-Thermodrucker zum Einbau, TTL-seriell, ESC/POS | z. B. QR701, QR204 oder kompatibel |
| 5 | Thermopapierrollen 57 mm | Maximalen Rollendurchmesser deines Druckers prüfen |
| 6 | Beleuchteter Taster 16 oder 19 mm, Tastfunktion, LED-Ring 12 V | |
| 7–8 | DS3231-RTC-Modul + CR2032-Zelle | Variante ohne Ladeschaltung, siehe [3.3](#33-echtzeituhr) |
| 9 | USB-C-PD-Trigger, fest 9 V, ≥ 2 A | |
| 10 | Step-down-Wandler 9 V → 5 V, ≥ 2,5 A | Einstellbar oder fest 5 V |
| 11 | Logic-Level-N-Kanal-MOSFET, Widerstände 100 Ω und 100 kΩ | Schaltet den LED-Ring |
| 12 | Widerstände 10 kΩ und 20 kΩ, Elko 1000 µF / 16 V | Spannungsteiler und Pufferung der Versorgung |
| 13 | USB-C-Netzteil mit Power Delivery, 9 V ≥ 3 A | 27–30 W |
| 14 | RJ45-Einbaudurchführung | |
| 15 | Gehäuse | 3D-gedruckt, siehe [7](#7-gehäuse) |
| 16 | Draht, Steckverbinder, M2.5-Abstandshalter und Schrauben, Gewindeeinsätze zum Einschmelzen | |

Dazu brauchst du ein Netzwerkkabel zum DJ-Switch.

### Werkzeug

- Lötkolben, Lötzinn, Seitenschneider, Abisolierzange, Schrumpfschlauch
- Multimeter (Spannung und Durchgang) – Pflicht, nicht optional
- Kleiner Schraubendreher für das Trimmpoti des Step-down-Wandlers
- 3D-Drucker (oder ein Druckservice) für das Gehäuse
- Für die Software: ein Linux-Rechner (x86-64 oder ARM) mit Docker, git,
  Python 3.11 oder neuer und einem microSD-Kartenleser. Auf einem x86-64-Rechner zusätzlich
  `qemu-user-static` mit binfmt-Unterstützung (Debian/Ubuntu-Paket
  `qemu-user-static`).
- Ein Smartphone oder Laptop mit WLAN und Browser für die Einrichtung

## 3. Teile vorbereiten und testen

Teste jedes Teil einzeln, bevor etwas mit dem Pi verbunden wird. Ein Fehler,
der hier auffällt, kostet Minuten; später kann er den Pi kosten.

### 3.1 USB-C-PD-Trigger

1. Stecke den PD-Trigger in das USB-C-Netzteil.
2. Miss den Ausgang: Er muss etwa 9 V zeigen. Manche Trigger haben eine Lötbrücke
   oder einen kleinen Schalter für die Spannung; stelle sie auf 9 V.
3. Misst du 5 V, bietet das Netzteil keine 9 V an oder der Trigger ist
   falsch eingestellt. Mach erst weiter, wenn du 9 V siehst.

### 3.2 Step-down-Wandler

Der Pi wird direkt über Pin 2 der Stiftleiste versorgt. Das umgeht seinen Eingangsschutz,
deshalb muss die Spannung stimmen, **bevor** der Pi angeschlossen wird.

1. Verbinde den Eingang des Wandlers mit dem 9-V-Ausgang des PD-Triggers
   (Polarität beachten).
2. Miss ohne Last den Ausgang und drehe am Trimmpoti, bis er
   **5,1 V** anzeigt. Ein Modul mit festen 5 V braucht keine Einstellung; miss trotzdem nach.
3. Markiere das Trimmpoti mit einem Farb- oder Nagellacktupfer, damit es nicht versehentlich
   verstellt wird.

### 3.3 Echtzeituhr

Der DS3231 hält die Uhrzeit, solange das Gerät vom Strom getrennt ist; das Gerät hat
im DJ-Netzwerk kein Internet.

1. Viele billige DS3231-Module enthalten eine Ladeschaltung (eine Diode und ein
   Widerstand nahe dem Batteriehalter) für wiederaufladbare Zellen. Bei einer
   normalen CR2032 muss diese Schaltung weg: Löse die Diode aus oder kaufe ein Modul,
   das als „ohne Ladeschaltung“ verkauft wird. Prüfe die Schaltung deines Moduls.
2. Setze die CR2032 ein.
3. Das Modul wird später über den Pi getestet (`/dev/rtc0`, I2C-Adresse 0x68).

### 3.4 Thermodrucker

1. Lege eine Papierrolle ein, wie am Drucker abgebildet.
2. Verbinde den Stromanschluss des Druckers (oft mit VH und GND beschriftet) mit dem 9-V-Ausgang
   des PD-Triggers.
3. Die meisten dieser Drucker drucken eine Selbsttestseite, wenn beim Einschalten die
   Vorschubtaste gehalten wird. Die Seite zeigt meist die eingestellte
   **Baudrate**. Notiere sie; du trägst sie später in der Weboberfläche ein
   (Standard in der Software: 9600).
4. Notiere die Pin-Beschriftungen des Datensteckers (typischerweise RX, TX, GND, manchmal
   DTR). Die Beschriftungen unterscheiden sich je nach Modell; maßgeblich ist das Datenblatt
   des Druckers.

Der Drucker zieht beim Drucken dunkler Flächen kurze Spitzen von 1,5–2,5 A. Verwende
für seine Versorgung Leitungen von mindestens 0,5 mm² (AWG 20).

### 3.5 Taster und LED-Ring

Ein beleuchteter Taster hat zwei getrennte Teile: die Schaltkontakte und den LED-Ring.

1. Finde die Schaltkontakte mit dem Multimeter im Durchgangsmodus: das Paar,
   das bei gedrücktem Taster Durchgang hat (oft mit C und NO beschriftet). Der
   NC-Kontakt wird nicht benutzt.
2. Finde die LED-Kontakte (oft mit + und − markiert) und verbinde sie kurz mit
   9 V: Der Ring muss leuchten. Ein Ring für 12 V mit eingebautem Vorwiderstand
   läuft an 9 V etwas dunkler, das ist gewollt. Ein Ring für 5 V oder
   ohne eingebauten Vorwiderstand braucht einen zusätzlichen Vorwiderstand.

## 4. Stromversorgung verdrahten

Alle Massen werden zu **einer gemeinsamen Masse** verbunden: PD-Trigger, Step-down-Wandler,
Drucker, Pi und der Source-Anschluss des MOSFETs.

```mermaid
flowchart LR
    PSU[USB-C-PD-Netzteil<br/>9 V ≥ 3 A] -->|USB-C| PD[PD-Trigger<br/>fest 9 V]
    PD -->|9 V| CAP[1000 µF] --> PRN[Thermodrucker<br/>VH / GND]
    PD -->|9 V| BUCK[Step-down<br/>9 V → 5 V]
    PD -->|9 V| LEDP[LED-Ring +]
    BUCK -->|5,1 V| PI[Raspberry Pi<br/>Pin 2 5 V, Pin 6 GND]
```

1. **Drucker:** 9 V und GND vom PD-Trigger an den Stromanschluss des Druckers.
   Löte den 1000-µF-Elko direkt am Stromanschluss des Druckers an:
   der **Minusstreifen an GND**, das andere Bein an 9 V. Ein falsch gepolter Elko
   kann platzen.
2. **Step-down-Wandler:** Eingang an 9 V und GND des PD-Triggers.
3. **LED-Ring Plus:** an 9 V. Die Minusseite des Rings wird vom
   MOSFET geschaltet (Abschnitt 5).
4. **Schließe den Pi noch nicht an.** Seine Versorgung (Pin 2 = 5 V, Pin 6 = GND) kommt
   zuletzt, nach der Prüfung in Abschnitt 6.

Versorge den Pi nie über seinen eigenen Micro-USB-Anschluss, solange er mit dem
Step-down-Wandler verdrahtet ist.

## 5. Signale verdrahten

Die Pinnummern sind die physischen Nummern der 40-poligen Stiftleiste des Pi. Pin 1 hat
das quadratische Lötpad und sitzt an dem Ende der Leiste, das am microSD-Slot liegt;
ungerade Nummern liegen in der inneren Reihe, gerade am Platinenrand. Vollständige
Referenz: [hardware/wiring.md](../hardware/wiring.md).

| Was | Pi-Pin | GPIO | Wohin |
| --- | ---: | --- | --- |
| Druckerdaten aus | 8 | GPIO14 (TXD) | Drucker-RX |
| Druckerdaten ein | 10 | GPIO15 (RXD) | Drucker-TX über Spannungsteiler |
| Taster | 11 | GPIO17 | Tasterkontakt; anderer Kontakt an GND |
| LED-Ring | 12 | GPIO18 | 100 Ω → MOSFET-Gate |
| RTC-Daten | 3 | GPIO2 (SDA) | DS3231 SDA |
| RTC-Takt | 5 | GPIO3 (SCL) | DS3231 SCL |
| RTC-Versorgung | 1 | 3,3 V | DS3231 VCC |
| Masse | 6, 9, 14 | GND | Gemeinsame Masse |
| Pi-Versorgung | 2 | 5 V | Ausgang des Step-down-Wandlers (5,1 V) |

### 5.1 Ethernet/USB-HAT

Der Waveshare-HAT sitzt **unter** dem Pi Zero und kontaktiert dessen USB-Testpads
mit Federkontaktstiften (Pogo-Pins); er benutzt die GPIO-Leiste nicht.

1. Verschraube Pi und HAT mit den M2.5-Abstandshaltern, die dem HAT beiliegen,
   sodass die Pogo-Pins gleichmäßig auf die Pads drücken.
2. Verbinde die RJ45-Einbaudurchführung mit der Netzwerkbuchse des HATs.

### 5.2 Datenleitung zum Drucker (UART)

1. Pi-Pin 8 (TXD) → Drucker-**RX**.
2. Drucker-**TX** → Spannungsteiler → Pi-Pin 10 (RXD). Der Teiler schützt den
   3,3-V-Eingang des Pi vor dem 5-V-Signal des Druckers:

   ```text
   Drucker-TX ──[ 10 kΩ ]──┬──── Pi-Pin 10 (RXD)
                           │
                        [ 20 kΩ ]
                           │
                          GND
   ```

3. Daten-GND des Druckers → gemeinsame Masse.

Hat der Drucker einen DTR- oder Busy-Pin, lass ihn unbeschaltet; die Software
funktioniert auch ohne.

### 5.3 Taster

1. Ein Schaltkontakt → Pi-Pin 11 (GPIO17).
2. Der andere Schaltkontakt → GND (zum Beispiel Pin 9).

Ein Widerstand ist nicht nötig: Die Software schaltet den internen Pull-up des Pi ein.

### 5.4 LED-Ring mit MOSFET

Der Pi kann einen 9-V-LED-Ring nicht direkt treiben. Der MOSFET schaltet die Minusseite
des Rings; der Pi steuert den MOSFET und dimmt den Ring per PWM.

```text
9 V ────────────── LED-Ring +
                   LED-Ring − ──── MOSFET-Drain
Pi-Pin 12 ──[100 Ω]──┬────────── MOSFET-Gate
                     │
                  [100 kΩ]
                     │
GND ─────────────────┴────────── MOSFET-Source
```

- Der 100-kΩ-Widerstand zwischen Gate und GND hält den Ring aus, während der Pi
  bootet.
- Prüfe die Pinbelegung im Datenblatt deines MOSFETs. Beim AO3400 im
  SOT-23 ist sie meist 1 = Gate, 2 = Source, 3 = Drain; beim IRLZ34N im
  TO-220 von vorn gesehen: Gate, Drain, Source.

### 5.5 Echtzeituhr

1. DS3231 VCC → Pi-Pin 1 (3,3 V). **Nicht** 5 V.
2. GND → gemeinsame Masse.
3. SDA → Pin 3, SCL → Pin 5.

Viele DS3231-Module haben eigene Pull-up-Widerstände an SDA und SCL; das ist
bei 3,3 V in Ordnung.

## 6. Prüfung vor dem ersten Einschalten

Ziehe das Netzteil ab und gehe diese Liste mit dem Multimeter durch:

- [ ] Kein Durchgang zwischen 9 V und GND.
- [ ] Kein Durchgang zwischen 5 V (Pin 2) und GND.
- [ ] Keine Verbindung zwischen der 9-V-Schiene und irgendeinem Pi-Pin.
- [ ] Polarität des Elkos: Minusstreifen an GND.
- [ ] Spannungsteiler: 10 kΩ auf der Druckerseite, 20 kΩ nach GND.
- [ ] RTC an 3,3 V (Pin 1), nicht an 5 V.
- [ ] Der Micro-USB-Stromanschluss des Pi ist frei.

Stecke dann das Netzteil **ohne** microSD-Karte ein und miss erneut:
9 V am Drucker, 5,1 V zwischen Pin 2 und Pin 6. Ohne Karte bootet der Pi nicht;
dieser Schritt prüft nur die Spannungen. Ziehe das Netzteil wieder ab.

## 7. Gehäuse

Das Gehäuse ist noch nicht entworfen; es folgt nach dem ersten Hardware-Aufbau,
wenn die Maße feststehen ([hardware/enclosure/](../hardware/enclosure/README.md)).
Bis dahin baust du das Gerät auf einem Brett oder in einer fertigen Projektbox auf.

Anforderungen, wenn du ein eigenes entwirfst:

- Ausschnitt für den Einbaudrucker mit Zugang zum Papierfach.
- Loch für den Taster mit 16 oder 19 mm.
- RJ45-Durchführung und USB-C-Eingang auf der Rückseite.
- Abstandshalter für Pi + HAT, Halterung für Step-down-Wandler, PD-Trigger und RTC.
- Belüftung für den Step-down-Wandler; keine Wärme in der Nähe des Papiers (Thermopapier
  dunkelt bei Wärme nach).
- Schraublöcher oder Kabelbinderschlitze für die Montage im DJ-Pult.
- Druckbar ohne Stützstrukturen, z. B. in PETG.

Entwürfe sind als Beitrag unter CERN-OHL-S-2.0 willkommen.

## 8. Image bauen

Es gibt noch kein herunterladbares Image; du baust es selbst. Der Ablauf ist
ausführlich in [image/README.md](../image/README.md) beschrieben. Der gesamte
Abschnitt ist **UNGETESTET**: Bisher wurde kein Image gebaut.

Das Ergebnis ist ein Raspberry Pi OS Lite (Bookworm, 64 Bit) mit schreibgeschütztem Root-Dateisystem,
ohne SSH und ohne Login. Die Anwendung liegt auf einer eigenen
Datenpartition.

### 8.1 Quellcode holen

```sh
git clone https://github.com/FilHouston/track-id-printer.git
cd track-id-printer
```

### 8.2 Optional: Update-Schlüssel erzeugen

Ohne Schlüssel nimmt das Gerät keine Software-Updates an; du müsstest die Karte
für jede neue Version neu flashen. Mit einem Schlüssel kannst du später signierte
Updates über die Weboberfläche einspielen ([ADR 0015](adr/0015-update-bundles.md)).

```sh
mkdir -p ~/tip-keys/public
openssl genpkey -algorithm ed25519 -out ~/tip-keys/tip-1.key
openssl pkey -in ~/tip-keys/tip-1.key -pubout -out ~/tip-keys/public/tip-1.pem
```

- Der Dateiname des öffentlichen Schlüssels ohne `.pem` (hier `tip-1`) ist die Schlüssel-ID,
  die du beim Bauen eines Bundles angibst.
- Bewahre den privaten Schlüssel (`tip-1.key`) offline auf und lege ein Backup an. Geht er verloren,
  nehmen bestehende Geräte erst nach erneutem Flashen wieder Updates an.

### 8.3 Image des Betriebssystems bauen

```sh
TIP_UPDATE_KEYS=~/tip-keys/public image/build.sh
```

Lass `TIP_UPDATE_KEYS=…` weg, wenn du 8.2 übersprungen hast. Das Skript klont pi-gen
(Branch `bookworm-arm64`) nach `build/pi-gen`, fügt die Stage des Projekts hinzu und
startet den Docker-Build. Das dauert eine Weile (oft eine Stunde oder mehr). Das Ergebnis
ist ein komprimiertes Image in `build/pi-gen/deploy/`. Entpacke es:

```sh
unxz build/pi-gen/deploy/*.img.xz
```

### 8.4 Wheels der Anwendung bauen

Die Anwendung und ihre Python-Abhängigkeiten kommen als Wheels für 64-Bit-ARM und Python 3.11
(das System-Python von Bookworm) auf die Datenpartition.
`gpiozero` und `lgpio` dürfen **nicht** enthalten sein; das Image liefert sie mit.

```sh
image/scripts/build-wheelhouse.sh
```

Auf einem 64-Bit-ARM-Rechner mit Python 3.11 nutzt das Skript pip direkt; auf
jedem anderen Rechner startet es pip im öffentlichen Container-Image
`python:3.11-slim-bookworm` für ARM (Docker mit `qemu-user-static`, siehe
[Werkzeug](#werkzeug)). Das Ergebnis landet in `build/wheelhouse/` und wird
automatisch geprüft: Jedes Wheel muss zum Image passen, und das Wheel der
Anwendung muss genau einmal vorhanden sein. Die Abhängigkeiten sind genau die
Versionen aus `requirements/device.txt`, geprüft gegen ihre Prüfsummen.

Alternativ lädst du das Artefakt `wheelhouse-aarch64-cp311` des letzten
erfolgreichen Laufs des
[Wheelhouse-Workflows](https://github.com/FilHouston/track-id-printer/actions/workflows/wheelhouse.yml)
herunter (dafür braucht es ein GitHub-Konto) und entpackst es nach
`build/wheelhouse/`. Der Workflow baut dieselben Wheels auf ARM-Runnern von
GitHub und testet, dass sie sich installieren und starten lassen.

### 8.5 Datenpartition hinzufügen

```sh
sudo image/scripts/add-data-partition.sh build/pi-gen/deploy/<image>.img build/wheelhouse 0.0.0
```

Das hängt die Partition `tipdata` an (standardmäßig 1,5 GiB, mit `DATA_SIZE_MIB`
änderbar), erstellt die virtuelle Umgebung, installiert die Wheels und markiert
Release `0.0.0` als das aktuelle. Ohne Wheelhouse hat das Gerät
nichts, was es starten kann.

## 9. microSD-Karte flashen

1. Schreibe die `.img` auf die Karte, entweder mit Raspberry Pi Imager
   („Choose OS“ → „Use custom“) oder mit `dd`:

   ```sh
   sudo dd if=build/pi-gen/deploy/<image>.img of=/dev/<card> bs=4M conv=fsync status=progress
   ```

   Prüfe vorher den Gerätenamen mit `lsblk` – `dd` überschreibt das Ziel
   ohne Nachfrage.
2. Nutze im Raspberry Pi Imager **nicht** die OS-Anpassung (Benutzername,
   WLAN, SSH). Das Image hat keinen Schritt beim ersten Start und ist nicht dafür gedacht,
   auf diesem Weg verändert zu werden.
3. Stecke die Karte in den Pi.

## 10. Erster Start und Einrichtung

### 10.1 Einschalten

1. Verbinde optional die Netzwerkbuchse mit einem Switch.
2. Stecke das USB-C-Netzteil ein. Der erste Start kann ein bis zwei Minuten dauern.
3. Das Gerät findet kein bekanntes WLAN und öffnet deshalb 15 Minuten lang einen eigenen
   Access Point. Der LED-Ring blinkt alle zwei Sekunden kurz, solange
   der Access Point offen ist.

### 10.2 Zugangsdaten holen

Das Passwort des Access Points wird beim ersten Start erzeugt. Aus Sicherheitsgründen wird es
nur auf Anforderung gedruckt:

1. Halte den Taster **5 Sekunden** gedrückt.
2. Der Drucker druckt einen Bon „Setup access“ mit Netzwerkname
   (`track-id-printer-…`), Passwort und Adresse (`http://10.42.0.1`).

Dieser Bon ist zugleich der erste Test von Drucker, Taster und Verdrahtung. Kommt nichts
heraus, siehe [Fehlersuche](#13-fehlersuche).

### 10.3 Ersteinrichtung im Browser

1. Verbinde dein Smartphone oder deinen Laptop mit dem WLAN vom Bon.
2. Öffne `http://10.42.0.1`.
3. Die Seite „First-time setup“ (Ersteinrichtung) fragt ab:
   - **Admin password** (10 bis 128 Zeichen). Es schützt die Weboberfläche.
     Wiederherstellen lässt es sich nicht: Geht es verloren, hilft nur
     erneutes Flashen der Karte, und das löscht alle Einstellungen.
   - **Wi-Fi country** (zwei Buchstaben, z. B. DE, GB, US). Es bestimmt die zulässigen
     Kanäle und die Sendeleistung.
   - **Time zone** (z. B. Europe/Berlin).
4. „Save and continue“ speichert, meldet dich an und öffnet die
   Einstellungsübersicht.

### 10.4 Empfohlene Einstellungen

| Seite | Was zu tun ist |
| --- | --- |
| Printer | Setze die **serial speed** auf die Baudrate von der Selbsttestseite (3.4). Papierbreite 58 mm. Drucke das **test pattern**; ist der Druck zu blass oder zu dunkel, stelle Heizzeit und Heizpunkte (heating time, heating dots) ein, speichere und teste erneut. |
| Receipt | Gestalte den Bon: Logo (PNG oder JPEG), Kopf- und Fußzeile, Trackfelder, optional ein QR-Code. Die Live-Vorschau zeigt das Ergebnis vor dem Speichern. Danach **test print**. |
| Network | Füge dein Heim-WLAN als bekanntes Netzwerk hinzu, damit du das Gerät später ohne den Access Point konfigurieren kannst. Ändere das Passwort des Access Points, wenn du willst. |
| System | Stelle die Uhr über den Browser, wenn das Gerät keinen Internetzugang hat; danach hält die RTC die Zeit. Exportiere die Einstellungen als Backup. |

Alle Einstellungen sind in [docs/settings.md](settings.md) beschrieben.

## 11. Einsatz am DJ-Pult

### Anschließen

1. Stecke das Netzwerkkabel in einen freien Port des Switches im DJ-Netzwerk oder in einen
   LAN-Port eines Link-fähigen Mixers mit eingebautem Hub.
2. Stecke das Netzteil ein. Das Gerät bezieht eine Adresse per DHCP, falls ein Server
   existiert, und in jedem Fall eine Link-Local-Adresse (169.254.x.x), wie die
   Player. Auf der DJ-Seite muss nichts konfiguriert werden.

Die Tracks müssen von einem USB-Stick oder einer SD-Karte gespielt werden, der oder die mit
rekordbox exportiert wurde. Tracks von einem Laptop (Link Export), CDs und nicht analysierte Dateien werden
nicht unterstützt.

### Bedienen

| Anzeige / Geste | Bedeutung |
| --- | --- |
| LED-Ring atmet | Ein Druck würde jetzt drucken. |
| LED-Ring dunkel | Nichts ist druckbar (kein Player, kein Track läuft, oder das Gerät ist sich nicht sicher). Ein Druck druckt nichts. |
| Kurzes Aufblitzen alle 2 s | Der Setup-Access-Point ist offen. |
| Schnelles Blinken | Der Drucker meldet Papierende (sofern der Drucker das unterstützt). |
| Kurzer Druck | Druckt den aktuellen Track (bei zwei hörbaren Tracks: beide, der Tempo-Master markiert). |
| Doppelter Druck | Druckt die zuletzt gespielten Tracks, wenn „Tracklist receipt“ eingeschaltet ist. |
| 5 s halten | Öffnet den Access Point für 15 Minuten und druckt die Zugangsdaten. |

Nach einem Druck ist der Taster für die Sperrzeit gesperrt (standardmäßig 10 s), und es werden
höchstens 4 Bons pro Minute gedruckt (einstellbar).

Welcher Track als „aktuell gespielt“ gilt, erklärt die
[Auswahlregel](architecture.md#track-selection). Die Statusseite in der
Weboberfläche zeigt vor Ort, was ein Druck drucken würde und warum.

### Was das Gerät nie tut

Es belegt nie eine Player-Nummer, sendet nie Beats, wird nie Tempo-Master,
schreibt nie auf Player oder Medien und stellt im DJ-Netzwerk nie etwas bereit.
Details: [README – Sicherheitsversprechen](../README.de.md#sicherheitsversprechen).

## 12. Updates und Backups

- **Backup der Einstellungen:** Seite System → Export. Die Datei enthält alles
  außer Passwörtern. Sie lässt sich auf einem anderen Gerät importieren, um ein Setup zu klonen.
- **Software-Update:** Baue ein Bundle (`track-id-printer-bundle build`, danach
  `sign` mit deinem privaten Schlüssel) und lade das `.tipbundle` auf der Seite System hoch.
  Das Update wird abgelehnt, wenn in den letzten 60 Sekunden Player im DJ-Netzwerk gesehen wurden.
  Nach dem Hochladen startet das Gerät neu und testet die neue
  Version; läuft sie nicht fehlerfrei an, kehrt es automatisch zur vorherigen
  zurück ([ADR 0015](adr/0015-update-bundles.md)).
- **Betriebssystem:** wird durch Flashen eines neuen Images aktualisiert. Exportiere vorher die
  Einstellungen und importiere sie danach.

## 13. Fehlersuche

| Problem | Wahrscheinliche Ursache und Abhilfe |
| --- | --- |
| Pi startet nicht, grüne LED bleibt aus | Keine 5 V an Pin 2: Prüfe den Ausgang des Step-down-Wandlers und den PD-Trigger (9 V?). |
| Pi startet beim Drucken neu | Spannungseinbruch durch Druckerspitzen: Elko am Drucker fehlt oder ist falsch gepolt, Leitungen zu dünn, Netzteil unter 27 W oder ohne 9 V. |
| Langer Druck druckt nichts | Drucker-TX/RX vertauscht, falsche Baudrate (Standard des Druckers weicht von 9600 ab), Daten-GND des Druckers fehlt, kein Papier. |
| Druck zeigt zufällige Zeichen | Baudrate passt nicht: Stelle auf der Seite Printer den Wert von der Selbsttestseite ein. |
| Druck zu blass | Erhöhe auf der Seite Printer die Heizzeit; prüfe die Versorgungsspannung unter Last. |
| LED-Ring leuchtet nie | MOSFET-Pins vertauscht, Gate-Widerstand fehlt, Ring-Plus nicht an 9 V. |
| LED-Ring immer an | MOSFET-Drain und -Source vertauscht, oder der MOSFET ist defekt. |
| Taster tut nichts | Kontakt an NC statt NO, oder nicht mit Pin 11 / GND verbunden. |
| Falsche Uhrzeit nach dem Einschalten | RTC-Batterie leer oder fehlt, Ladediode nicht entfernt (Batterie entladen), SDA/SCL vertauscht. Stelle die Uhr auf der Seite System. |
| Access Point nicht sichtbar | Das 15-Minuten-Fenster ist abgelaufen: Halte den Taster 5 Sekunden gedrückt. |
| Weboberfläche über das Netzwerkkabel nicht erreichbar | Gewollt: Die Weboberfläche wird nur über WLAN angeboten. |
| LED atmet während eines Sets nie | Statusseite: Sind die Player aufgelistet? Wurden die Tracks mit rekordbox exportiert? Hängt das Gerät am selben Switch wie die Player? |

Hilft nichts davon, eröffne ein
[Issue](https://github.com/FilHouston/track-id-printer/issues/new/choose) mit
dem Inhalt der Statusseite und einer Beschreibung deines Aufbaus (Player-Modelle,
Mixer, Switch). Poste keine Tracktitel aus deiner Bibliothek.

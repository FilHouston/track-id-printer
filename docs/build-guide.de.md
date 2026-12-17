<!--
SPDX-FileCopyrightText: 2026 Fil Houston
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Bauanleitung

[English](build-guide.md) | **Deutsch**

Diese Anleitung führt dich von einem Haufen Teile zu einem funktionierenden Track ID Printer: Teile,
Werkzeug, Verdrahtung, Image-Build, Flashen, Ersteinrichtung und Einsatz am DJ-Pult.

> **Status: teilweise auf einem Gerät getestet.** Ein Raspberry Pi 4 mit dem
> Bluetooth-Drucker Netum NT-1809DD, dem Taster, dem LED-Ring und einer
> DS3231-Uhr lief: Boot, schreibgeschütztes Root, Datenpartition,
> Ersteinrichtung, Weboberfläche, Bluetooth-Druck, Einrichtungs-Access-Point
> mit Captive Portal, Tastergesten, Setzen der Uhr und Stromausfälle
> funktionieren, ebenso die Stromversorgung aus Abschnitt 4 (USB-C-Einbaubuchse
> mit dem angelöteten Ladekabel des Druckers). Testbuilds dieses Codes
> liefen außerdem in einem DJ-Netz ohne DHCP-Server mit einem echten
> CDJ-900NXS (Ethernet mit festem Link-Local-Fallback, Pro DJ Link,
> `export.pdb` über NFS, ein Bon bei Tastendruck, ein Update über die
> Weboberfläche). Ethernet mit DHCP-Server, WLAN-Client-Modus und die
> Bluetooth-Druckersuche sind mit dem 0.1.11-Code verifiziert. Schritte mit der Markierung
> **UNGETESTET** sind noch mit dem 0.1.11-Image zu prüfen (siehe die
> [Testliste](../image/README.md#to-be-tested), englisch)
> und brauchen voraussichtlich Korrekturen. Schritte mit der Markierung
> **an keinem Referenzaufbau verifiziert** sind entworfen, aber nicht gebaut
> oder getestet: das Gehäuse und die Verdrahtung des übrigen
> Referenzaufbaus. Wenn du ein Gerät baust, melde bitte, was funktioniert hat
> und was nicht, in einem [Issue](https://github.com/FilHouston/track-id-printer/issues) –
> genau diese Informationen brauchen die offenen Meilensteine.

Die englische Fassung ist maßgeblich; bei Abweichungen gilt sie.

Bau und Betrieb des Geräts erfolgen auf eigene Gefahr. Ein Verdrahtungsfehler
an der 5-V-Versorgung kann den Raspberry Pi zerstören.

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

Eine kleine Box mit einem akkubetriebenen 58-mm-Bondrucker unter einem magnetischen
Deckel, einem beleuchteten Taster auf der Vorderseite, einer Netzwerkbuchse und einem
USB-C-Stromeingang auf der Rückseite. Im Inneren:

```mermaid
flowchart LR
    PSU[USB-C-Netzteil 5 V] --> SOCK[USB-C-Einbaubuchse]
    SOCK --> PI[Raspberry Pi 4 Model B]
    SOCK --> LED[LED-Ring des Tasters]
    SOCK -->|5 V: Laden| PRN[Akku-Bondrucker]
    PI -.->|Bluetooth: Bons| PRN
    PI -->|GPIO| BTN[Taster + LED-Ring]
    PI -->|I2C| RTC[DS3231 Echtzeituhr]
    PI -->|Ethernet| SW[Switch im DJ-Netzwerk]
```

- Der Pi meldet sich im Pro-DJ-Link-Netzwerk als zusätzliches Gerät an (nie als
  Player) und liest Tracktitel
  von den USB-Sticks oder SD-Karten der Player, strikt schreibgeschützt
  ([Architektur](architecture.md)).
- Ein Druck auf den Taster druckt den laufenden Track. Der LED-Ring
  „atmet“, solange ein Druck etwas drucken würde.
- Die Konfiguration läuft über WLAN in einer Weboberfläche; die Weboberfläche ist
  im DJ-Netzwerk nie erreichbar.

## 2. Teile und Werkzeug

### Teile

Die vollständige Liste mit Spezifikationen und Beispielpreisen (etwa 160 EUR) steht in
[hardware/bom.md](../hardware/bom.md). Kurzfassung:

| # | Teil | Hinweis |
| ---: | --- | --- |
| 1 | Raspberry Pi 4 Model B | Beliebige Speichergröße; Ethernet für das DJ-Netzwerk, Bluetooth für den Drucker |
| 2 | Kleiner passiver Kühlkörper für den Pi 4 | Höchstens 6 mm hoch |
| 3 | microSD-Karte 16–32 GB | Typ mit hoher Haltbarkeit (High Endurance) bevorzugt |
| 4 | Akkubetriebener 58-mm-Bondrucker mit USB, ESC/POS | Referenzmodell Netum NT-1809DD |
| 5 | Thermopapierrollen 57 mm | Höchstens 40 mm Durchmesser |
| 6 | Beleuchteter Taster 19 mm, Tastfunktion, LED-Ring 5 V oder 6 V | |
| 7–8 | DS3231-RTC-Modul + CR2032-Zelle | Variante ohne Ladeschaltung, siehe [3.2](#32-echtzeituhr) |
| 9 | USB-C-Einbaubuchse mit CC-Widerständen | Siehe [3.1](#31-usb-c-einbaubuchse) |
| 10 | Logic-Level-N-Kanal-MOSFET, Widerstände 100 Ω und 100 kΩ | Schaltet den LED-Ring |
| 11 | USB-C-Netzteil, 5 V ≥ 3 A | Am besten 5,1 V |
| 12 | USB-Kabel von USB-A zum Drucker | Liegt dem Drucker oft bei; der USB-A-Stecker wird abgeschnitten, siehe [4](#4-stromversorgung-verdrahten) |
| 13 | RJ45-Einbaudurchführung | |
| 14 | Gehäuse | 3D-gedruckt, siehe [7](#7-gehäuse) |
| 15 | Draht, Steckverbinder, M2.5-Schrauben, Gewindeeinsätze, Magnete | |
| 16 | Keramikkondensator 100 nF, 50 V X7R | Entstörung des Tastereingangs, siehe [5.3](#53-taster) |

Dazu brauchst du ein Netzwerkkabel zum DJ-Switch.

### Werkzeug

- Lötkolben, Lötzinn, Seitenschneider, Abisolierzange, Schrumpfschlauch
- Multimeter (Spannung, Widerstand und Durchgang) – Pflicht, nicht optional
- 3D-Drucker (oder ein Druckservice) für das Gehäuse
- Für die Software: ein Linux-Rechner (x86-64 oder ARM) mit Docker, git,
  Python 3.11 oder neuer und einem microSD-Kartenleser. Auf einem x86-64-Rechner zusätzlich
  `qemu-user-static` mit binfmt-Unterstützung (Debian/Ubuntu-Paket
  `qemu-user-static`).
- Ein Smartphone oder Laptop mit WLAN und Browser für die Einrichtung

## 3. Teile vorbereiten und testen

Teste jedes Teil einzeln, bevor etwas mit dem Pi verbunden wird. Ein Fehler,
der hier auffällt, kostet Minuten; später kann er den Pi kosten.

### 3.1 USB-C-Einbaubuchse

Der Pi wird direkt über Pin 2 der Stiftleiste versorgt. Das umgeht seinen Eingangsschutz,
deshalb muss die Buchse saubere 5 V mit der richtigen Polarität liefern.

1. Miss den Widerstand von jedem CC-Pin (falls zugänglich) nach GND: etwa
   5,1 kΩ. Ohne diese Widerstände schaltet ein USB-C-Netzteil keine Spannung
   auf.
2. Verbinde die Buchse mit einem USB-C-Kabel mit dem USB-C-Netzteil und miss zwischen der roten
   (VBUS) und der schwarzen (GND) Leitung: etwa 5 V. Markiere die Leitungen,
   wenn die Farben unklar sind.

### 3.2 Echtzeituhr

Der DS3231 hält die Uhrzeit, solange das Gerät vom Strom getrennt ist; das Gerät hat
im DJ-Netzwerk kein Internet.

1. Viele billige DS3231-Module enthalten eine Ladeschaltung (eine Diode und ein
   Widerstand nahe dem Batteriehalter) für wiederaufladbare Zellen. Bei einer
   normalen CR2032 muss diese Schaltung weg: Löse die Diode aus oder kaufe ein Modul,
   das als „ohne Ladeschaltung“ verkauft wird. Prüfe die Schaltung deines Moduls.
2. Setze die CR2032 ein.
3. Das Modul wird später über den Pi getestet (`/dev/rtc0`, I2C-Adresse 0x68).

### 3.3 Thermodrucker

1. Lade den Drucker und lege eine Papierrolle ein, wie in seiner Anleitung beschrieben.
2. Drucke die Selbsttestseite des Druckers (meist: Vorschubtaste beim Einschalten
   halten). Sie zeigt die Firmware und oft den unterstützten Befehlssatz; ESC/POS
   ist Pflicht.
3. Notiere, wie lange der Drucker ohne Benutzung eingeschaltet bleibt und ob er sich
   abschaltet, während er an USB-Strom hängt. Hat dein Modell eine
   Auto-Aus-Einstellung, schalte sie aus oder wähle die längste Zeit.
4. Notiere die **Bluetooth-Adresse** des Druckers (sechs Zeichenpaare wie
   `AA:BB:CC:DD:EE:FF`). Die meisten Modelle drucken sie auf die
   Selbsttestseite; sonst zeigt sie jedes Handy bei der Suche nach
   Bluetooth-Geräten. Das Gerät schickt die Bons per Bluetooth
   ([ADR 0019](adr/0019-print-over-bluetooth.md)); der Referenzdrucker braucht
   keinen PIN.

### 3.4 Taster und LED-Ring

Ein beleuchteter Taster hat zwei getrennte Teile: die Schaltkontakte und den LED-Ring.

1. Finde die Schaltkontakte mit dem Multimeter im Durchgangsmodus: das Paar,
   das bei gedrücktem Taster Durchgang hat (oft mit C und NO beschriftet). Der
   NC-Kontakt wird nicht benutzt.
2. Finde die LED-Kontakte (oft mit + und − markiert) und verbinde sie kurz mit
   5 V: Der Ring muss leuchten. Ein Ring für 5 V oder 6 V mit eingebautem
   Vorwiderstand ist richtig. Ein Ring ohne eingebauten Vorwiderstand braucht
   einen zusätzlichen Vorwiderstand; ein 12-V-Ring bleibt sehr dunkel.

## 4. Stromversorgung verdrahten

Alle Massen werden zu **einer gemeinsamen Masse** verbunden: USB-C-Buchse, Pi,
Druckerkabel und der Source-Anschluss des MOSFETs.

```mermaid
flowchart LR
    PSU[USB-C-Netzteil<br/>5 V ≥ 3 A] -->|USB-C| SOCK[USB-C-Einbaubuchse]
    SOCK -->|5 V| PI[Raspberry Pi<br/>Pin 2 5 V, Pin 6 GND]
    SOCK -->|5 V| LEDP[LED-Ring +]
    SOCK -->|5 V, GND| PRN[USB-Kabel des Druckers<br/>rot +, schwarz −]
```

1. **LED-Ring Plus:** an 5 V der Buchse. Die Minusseite des Rings wird vom
   MOSFET geschaltet (Abschnitt 5).
2. **Ladekabel des Druckers:** Der Drucker wird **nicht** am Pi eingesteckt; ein
   USB-Anschluss des Pi liefert seinen Ladestrom nicht zuverlässig
   ([ADR 0021](adr/0021-charge-the-printer-from-the-power-socket.md)).
   Stattdessen bekommt sein USB-Kabel den Strom direkt von der Buchse:
   1. Schneide den USB-A-Stecker ab und lass so viel Kabel stehen, dass es vom
      Drucker bis zur USB-C-Buchse reicht (etwa 30 cm). Entferne den
      Außenmantel auf etwa 3 cm.
   2. Darin liegen vier Adern: **rot = Plus (5 V)**, **schwarz = Minus (GND)**,
      weiß und grün = Daten. Weichen die Farben ab, finde Plus und Minus mit
      dem Durchgangsprüfer des Multimeters am abgeschnittenen Stecker: Blickst
      du in den USB-A-Stecker mit den Kontakten oben, ist Plus der äußere
      Kontakt links, Minus der äußere Kontakt rechts.
   3. Löte Rot an 5 V (VBUS) und Schwarz an GND der Buchse, parallel zu den
      Versorgungsleitungen des Pi; isoliere die Lötstellen mit Schrumpfschlauch.
   4. Kürze Weiß und Grün und isoliere beide einzeln. Sie bleiben unbeschaltet.
3. **Versorgung des Pi:** Schließe die Versorgungsleitungen von der Buchse an
   Pin 2 (5 V) und Pin 6 (GND) des Pi an; verwende Leitungen von mindestens
   0,5 mm² (AWG 20). Stecke die microSD-Karte **noch nicht** ein und versorge
   die Buchse erst mit Strom, wenn die Prüfung in Abschnitt 6 erledigt ist.

Versorge den Pi nie über seinen eigenen USB-C-Anschluss, solange er mit der
USB-C-Einbaubuchse verdrahtet ist.

## 5. Signale verdrahten

Die Pinnummern sind die physischen Nummern der 40-poligen Stiftleiste des Pi. Pin 1 hat
das quadratische Lötpad und sitzt an dem Ende der Leiste, das am microSD-Slot liegt;
ungerade Nummern liegen in der inneren Reihe, gerade am Platinenrand. Vollständige
Referenz: [hardware/wiring.md](../hardware/wiring.md).

| Was | Pi-Pin | GPIO | Wohin |
| --- | ---: | --- | --- |
| Taster | 11 | GPIO17 | Tasterkontakt; anderer Kontakt an GND; 100-nF-Kondensator an GND (Abschnitt 5.3) |
| LED-Ring | 12 | GPIO18 | 100 Ω → MOSFET-Gate |
| RTC-Daten | 3 | GPIO2 (SDA) | DS3231 SDA |
| RTC-Takt | 5 | GPIO3 (SCL) | DS3231 SCL |
| RTC-Versorgung | 1 | 3,3 V | DS3231 VCC |
| Masse | 6, 9, 14 | GND | Gemeinsame Masse |
| Pi-Versorgung | 2 | 5 V | VBUS der USB-C-Buchse |

### 5.1 Netzwerk und Kühlkörper

1. Klebe den Kühlkörper auf den Prozessor des Pi (den großen, mit Metall
   abgedeckten Chip in der Mitte der Platine).
2. Verbinde die RJ45-Einbaudurchführung mit der Netzwerkbuchse des Pi.

### 5.2 Drucker

Hier gibt es nichts zu verdrahten: Der Drucker wird über die USB-C-Buchse geladen
(Abschnitt 4) und bekommt die Bons über Bluetooth. Stecke ihn nicht an einen
USB-Anschluss des Pi.

### 5.3 Taster

1. Ein Schaltkontakt → Pi-Pin 11 (GPIO17).
2. Der andere Schaltkontakt → GND (zum Beispiel Pin 9).
3. Löte einen Keramikkondensator 100 nF (50 V, X7R) zwischen Pin 11 und GND. Halte
   die Anschlussdrähte kurz und löte ihn nah am Pi-Ende des Tasterkabels an.

Ein Widerstand ist nicht nötig: Die Software schaltet den internen Pull-up des Pi ein.
Der Kondensator hält den Eingang ruhig, weil der schwache Pull-up auf einem
ungeschirmten Kabel Störungen aufnimmt. Die Software filtert den Eingang zwar
ebenfalls, der Kondensator ist aber die eigentliche Abhilfe.

### 5.4 LED-Ring mit MOSFET

Ein GPIO-Pin kann den LED-Ring nicht direkt treiben. Der MOSFET schaltet die Minusseite
des Rings; der Pi steuert den MOSFET und dimmt den Ring per PWM.

```text
5 V ────────────── LED-Ring +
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

Die microSD-Karte bleibt für diese Prüfung draußen. Ziehe das Netzteil ab und
gehe diese Liste mit dem Multimeter durch:

- [ ] Kein Durchgang zwischen 5 V (Pin 2) und GND.
- [ ] 5 V der Buchse an Pin 2, GND an Pin 6 – nicht vertauscht.
- [ ] RTC an 3,3 V (Pin 1), nicht an 5 V.
- [ ] Der USB-C-Stromanschluss des Pi ist frei.
- [ ] Druckerkabel: Rot an 5 V, Schwarz an GND der Buchse – nicht vertauscht;
      Weiß und Grün isoliert; kein Durchgang zwischen Rot und Schwarz.
- [ ] Das Kabel des Druckers steckt in keinem USB-Anschluss des Pi.

Stecke dann das Netzteil ein (der Pi weiterhin **ohne** microSD-Karte, der
Drucker nicht angeschlossen) und miss etwa 5 V zwischen Pin 2 und Pin 6. Ohne
Karte bootet der Pi nicht; dieser Schritt prüft nur die Spannung. Ziehe das
Netzteil wieder ab. Erst danach steckst du die geflashte Karte ein
([9](#9-microsd-karte-flashen)).

## 7. Gehäuse

Das Gehäuse wird ohne Stützen aus PETG gedruckt: Unterteil, Magnetdeckel und
ein optionaler Klemmhalter für eine DJ-Booth-Wand. STL- und STEP-Dateien,
Druckeinstellungen, die nötigen Schrauben, Gewindeeinsätze und Magnete sowie
die Maße, die noch geschätzt sind, stehen in
[hardware/enclosure/](../hardware/enclosure/README.md) (englisch).

**An keinem Referenzaufbau verifiziert:** Das Gehäuse folgt der offiziellen
Maßzeichnung des Raspberry Pi 4, wurde aber weder gedruckt noch aufgebaut.
Vergleiche die Lage der Buchsen deines Pi vor dem Druck des ganzen
Unterteils mit dem STEP-Modell.

1. Drucke Unterteil und Deckel (und bei Bedarf den Halter).
2. Drücke die Gewindeeinsätze mit dem Lötkolben ein: vier M2,5 in die Säulen
   des Elektronikfachs, vier M3 in den Boden.
3. Klebe die Magnete in Unterteil und Deckel. Markiere vorher die Polung
   paarweise, damit sich jedes Paar anzieht.
4. Baue Taster, USB-C-Einbaubuchse und RJ45-Einbaudurchführung ein, dann den
   Pi auf die Säulen (USB- und Ethernet-Buchsen nach rechts), Echtzeituhr und
   MOSFET-Platine mit doppelseitigem Klebeband in ihre Rahmen.
5. Führe das Ladekabel des Druckers von der USB-C-Buchse durch den Kanal rechts
   neben dem Drucker nach vorn. Es wird nicht am Pi eingesteckt; die
   USB-Anschlüsse des Pi bleiben frei.
6. Lege den Drucker in sein Fach, stecke sein USB-Kabel ein und fixiere die
   Kabelreserve mit Kabelbindern.

## 8. Image bauen

**Abkürzung:** Jedes [Release](https://github.com/FilHouston/track-id-printer/releases)
enthält ein fertiges Image `track-id-printer-<version>.img.xz`, in dem die
Anwendung schon installiert ist. Lade es herunter, prüfe es mit der Datei
`.sha256`, entpacke es (`unxz`) und mach mit [9](#9-microsd-karte-flashen)
weiter. Das veröffentlichte Image enthält den Release-Schlüssel des Projekts und
nimmt deshalb die signierten Update-Bundles späterer Releases des Projekts an
(siehe [12](#12-updates-und-backups)). Baue das Image selbst (8.1–8.5), wenn du
es ändern willst; füge deinen eigenen Schlüssel (8.2) hinzu, wenn du Bundles
installieren willst, die du selbst signierst.

Der Ablauf ist ausführlich in [image/README.md](../image/README.md)
beschrieben. Das Image wird für jedes Release automatisch gebaut. Testbuilds dieses Codes liefen
auf einem Gerät; was mit dem 0.1.11-Image noch zu prüfen ist, steht in
[image/README.md](../image/README.md#to-be-tested) (englisch).

Das Ergebnis ist ein Raspberry Pi OS Lite (Bookworm, 64 Bit) mit schreibgeschütztem Root-Dateisystem,
ohne SSH und ohne Login. Die Anwendung liegt auf einer eigenen
Datenpartition.

### 8.1 Quellcode holen

```sh
git clone https://github.com/FilHouston/track-id-printer.git
cd track-id-printer
```

### 8.2 Optional: Update-Schlüssel erzeugen

Jedes Image enthält den Release-Schlüssel des Projekts. Ohne eigenen Schlüssel
nimmt das Gerät die signierten Update-Bundles des Projekts an, aber keine aus
eigenem, verändertem Code. Mit einem eigenen Schlüssel kannst du über die
Weboberfläche auch Bundles einspielen, die du selbst signierst
([ADR 0015](adr/0015-update-bundles.md)).

```sh
mkdir -p ~/tip-keys/public
openssl genpkey -algorithm ed25519 -out ~/tip-keys/tip-1.key
openssl pkey -in ~/tip-keys/tip-1.key -pubout -out ~/tip-keys/public/tip-1.pem
```

- Der Dateiname des öffentlichen Schlüssels ohne `.pem` (hier `tip-1`) ist die Schlüssel-ID,
  die du beim Bauen eines Bundles angibst.
- Bewahre den privaten Schlüssel (`tip-1.key`) offline auf und lege ein Backup an. Geht er verloren,
  nehmen bestehende Geräte Bundles mit einem neuen Schlüssel erst nach erneutem Flashen an.

### 8.3 Image des Betriebssystems bauen

```sh
TIP_UPDATE_KEYS=~/tip-keys/public image/build.sh
```

Lass `TIP_UPDATE_KEYS=…` weg, wenn du 8.2 übersprungen hast (der Release-Schlüssel
des Projekts ist in jedem Fall enthalten). Das Skript klont pi-gen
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
3. Trage die Bluetooth-Adresse des Druckers aus [3.3](#33-thermodrucker) ein:
   Stecke die Karte erneut in den Computer, öffne die kleine FAT-Partition
   (`bootfs`) und bearbeite `track-id-printer.txt`. Entferne das `#` vor der
   Adresszeile und trage die Adresse ein:

   ```text
   printer_bluetooth_address=AA:BB:CC:DD:EE:FF
   ```

   Ohne diesen Schritt kann das Gerät die Zugangsdaten in
   [10.2](#102-zugangsdaten-holen) nicht drucken. Das Gerät übernimmt die
   Adresse beim ersten Start; danach ist die Seite Printer der Weboberfläche
   maßgeblich.
4. Stecke die Karte in den Pi.

## 10. Erster Start und Einrichtung

### 10.1 Einschalten

1. Verbinde optional die Netzwerkbuchse mit einem Switch.
2. Stecke das USB-C-Netzteil ein. Der erste Start kann ein bis zwei Minuten dauern.
3. Das Gerät findet kein bekanntes WLAN und öffnet deshalb 15 Minuten lang (Standard, einstellbar) einen eigenen
   Access Point. Der LED-Ring blinkt alle zwei Sekunden kurz, solange
   der Access Point offen ist.

### 10.2 Zugangsdaten holen

Das Passwort des Access Points wird beim ersten Start erzeugt. Aus Sicherheitsgründen wird es
nur auf Anforderung gedruckt:

1. Halte den Taster **5 Sekunden** gedrückt.
2. Der Drucker druckt einen Bon „Setup access“ mit Netzwerkname
   (`track-id-printer-…`), Passwort, Adresse (`http://10.42.0.1`) und einem
   QR-Code zum Verbinden mit dem WLAN.

Dieser Bon ist zugleich der erste Test von Drucker, Taster und Verdrahtung. Kommt nichts
heraus, siehe [Fehlersuche](#13-fehlersuche).

### 10.3 Ersteinrichtung im Browser

1. Verbinde dein Smartphone oder deinen Laptop mit dem WLAN vom Bon: Scanne
   den QR-Code mit der Handykamera oder gib Netzwerkname und Passwort ein.
2. Öffne `http://10.42.0.1`. Die meisten Handys und Laptops merken, dass der
   Access Point kein Internet hat, und bieten von selbst „Im Netzwerk
   anmelden“ an; ein Tipp darauf öffnet dieselbe Seite. Erscheint das nicht,
   öffne die Adresse von Hand.
3. Die Seite „First-time setup“ (Ersteinrichtung) fragt ab:
   - **Admin password** (10 bis 128 Zeichen). Es schützt die Weboberfläche.
     Wiederherstellen lässt es sich nicht: Geht es verloren, hilft nur
     erneutes Flashen der Karte, und das löscht alle Einstellungen.
   - **Wi-Fi country** (zwei Buchstaben, z. B. DE, GB, US). Es bestimmt die zulässigen
     Kanäle und die Sendeleistung.
   - **Time zone**, aus einer Liste gewählt (z. B. Europe/Berlin).
4. „Save and continue“ speichert, meldet dich an und öffnet die
   Einstellungsübersicht.
5. Hat sich die Seite im kleinen Fenster „Im Netzwerk anmelden“ geöffnet,
   weist sie dich jetzt darauf hin, dieses Fenster zu schließen und
   `http://10.42.0.1` im normalen Browser zu öffnen. Tu das für alles, was eine
   Dateiauswahl braucht, etwa das Hochladen eines Logos oder einer Schrift: Das
   kleine Fenster kann keine öffnen. Sobald du angemeldet bist, behandelt das
   Gerät dein Handy als online, das Netzwerk gilt dann nicht mehr als
   Anmeldeportal. Es merkt sich das bis zum nächsten Neustart, auch nach dem
   Abmelden.

### 10.4 Empfohlene Einstellungen

| Seite | Was zu tun ist |
| --- | --- |
| Printer | Papierbreite 58 mm. Drücke **Test print**; ist der Druck zu blass oder zu dunkel, stelle Heizzeit und Heizpunkte (heating time, heating dots) ein (beide zusammen oder beide leer), speichere und teste erneut. |
| Receipt | Gestalte den Bon: Logo (PNG oder JPEG), Kopf- und Fußzeile, Trackfelder, optional ein QR-Code. Die Live-Vorschau zeigt das Ergebnis vor dem Speichern. Danach **Test print**. |
| Network | Füge dein Heim-WLAN als bekanntes Netzwerk hinzu, damit du das Gerät später ohne den Access Point konfigurieren kannst. Ändere das Passwort des Access Points, wenn du willst. |
| System | Stelle die Uhr über den Browser, wenn das Gerät keinen Internetzugang hat; danach hält die RTC die Zeit. Exportiere die Einstellungen als Backup. |

Alle Einstellungen sind in [docs/settings.md](settings.md) beschrieben.

## 11. Einsatz am DJ-Pult

### Anschließen

1. Stecke das Netzwerkkabel in einen freien Port des Switches im DJ-Netzwerk oder in einen
   LAN-Port eines Link-fähigen Mixers mit eingebautem Hub.
2. Stecke das Netzteil ein. Das Gerät bezieht eine DHCP-Adresse, wo ein
   DHCP-Server antwortet; sonst nimmt es nach etwa 15 Sekunden eine feste
   Link-Local-Adresse (169.254.x.x, abgeleitet aus der Seriennummer der
   Platine), wie die Player. Auf der DJ-Seite muss nichts konfiguriert werden.
   Verifiziert mit einem CDJ-900NXS an einer Strecke ohne DHCP-Server: Der
   DHCP-Versuch scheitert nach 15 Sekunden, dann übernimmt die feste Adresse.
   Ebenfalls verifiziert: In einem Netz mit DHCP-Server wird der Lease
   bezogen, auch wenn das Kabel erst nach dem Boot eingesteckt wird.

Die Tracks müssen von einem USB-Stick oder einer SD-Karte gespielt werden, der oder die mit
rekordbox exportiert wurde. Tracks von einem Laptop (Link Export), CDs und nicht analysierte Dateien werden
nicht unterstützt.

### Bedienen

| Anzeige / Geste | Bedeutung |
| --- | --- |
| LED-Ring atmet | Ein Druck würde jetzt drucken. |
| LED-Ring dunkel | Nichts ist druckbar (kein Player, kein Track läuft, oder das Gerät ist sich nicht sicher), oder die Sperre nach einem Druck läuft (Sperrzeit, Mengenbegrenzung). Ein Druck druckt nichts. |
| Kurzes Aufblitzen alle 2 s | Der Setup-Access-Point ist offen. |
| Kurzer Druck | Druckt den aktuellen Track (bei zwei hörbaren Tracks: beide, der Tempo-Master markiert). |
| Doppelter Druck | Druckt die zuletzt gespielten Tracks, wenn „Tracklist receipt“ eingeschaltet ist. |
| 5 s halten | Öffnet den Access Point für 15 Minuten (Standard, einstellbar) und druckt die Zugangsdaten, sobald der Access Point läuft. |

Nachdem ein Bon an den Drucker gesendet wurde, ist der Taster für die Sperrzeit gesperrt
(standardmäßig 10 s), und es werden höchstens 4 Bons pro Minute gedruckt (einstellbar).
Ein Bon, der nicht gesendet werden konnte, weil der Drucker nicht erreichbar war, verbraucht
weder Sperrzeit noch Kontingent: Es gilt nur ein kurzer Schutz von wenigen Sekunden gegen
Doppeldruck, sodass du erneut drücken kannst, sobald der Drucker wieder da ist. Bricht die
Verbindung mitten im Bon ab, druckt das Gerät ihn nicht von selbst erneut und zählt ihn als
gedruckt, weil ein Teil schon auf dem Papier sein kann.

Welcher Track als „aktuell gespielt“ gilt, erklärt die
[Auswahlregel](architecture.md#track-selection). Die Statusseite in der
Weboberfläche zeigt vor Ort, was ein Druck drucken würde und warum.

### Was das Gerät nie tut

Es belegt nie einen Player-Platz, sendet nie Beats, wird nie Tempo-Master,
schreibt nie auf Player oder Medien und stellt im DJ-Netzwerk nie etwas bereit.
Details: [README – Sicherheitskonzept](../README.de.md#sicherheitskonzept).

## 12. Updates und Backups

- **Backup der Einstellungen:** Seite System → Export. Die Datei enthält alles
  außer Passwörtern. Sie lässt sich auf einem anderen Gerät importieren, um ein Setup zu klonen.
- **Software-Update:** Das Gerät hat keinen Internetzugang und aktualisiert sich
  nie selbst. Lade zuerst `track-id-printer-<version>.tipbundle` aus dem
  [Release](https://github.com/FilHouston/track-id-printer/releases) herunter.
  - *Update über die Seite System:* Lade das Bundle auf der Seite System hoch.
    Das Update wird abgelehnt, solange in den letzten 60 Sekunden ein
    Pro-DJ-Link-Gerät im DJ-Netzwerk gesehen wurde. Nach dem Hochladen startet
    das Gerät neu und testet die neue Version; läuft sie nicht fehlerfrei an,
    kehrt es automatisch zur vorherigen zurück
    ([ADR 0015](adr/0015-update-bundles.md)).
  - *Upload vor der Ersteinrichtung:* Die Einrichtungsseite bietet denselben
    Upload an, so bringst du ein neues Gerät zuerst auf den neuesten Stand.
  - *Eigene Bundles:* Mit selbst gebautem Image und eigenem Schlüssel (8.2)
    baust du ein Bundle (`track-id-printer-bundle build`, danach `sign` mit
    deinem privaten Schlüssel).
  - Das Bundle enthält auch die Systemdateien des Geräts; das Gerät installiert
    sie bei jedem Start aus der laufenden Version, die Rückkehr zur vorherigen
    Version stellt also auch deren Dateien wieder her
    ([ADR 0022](adr/0022-system-files-in-update-bundles.md)).
- **Betriebssystem:** wird durch Flashen eines neuen Images aktualisiert. Exportiere vorher die
  Einstellungen und importiere sie danach.

## 13. Fehlersuche

| Problem | Wahrscheinliche Ursache und Abhilfe |
| --- | --- |
| Pi startet nicht, grüne LED bleibt aus | Keine 5 V an Pin 2: CC-Widerstände in der USB-C-Buchse fehlen, Leitungen vertauscht oder Netzteil aus. |
| Pi startet beim Drucken oder Laden neu | Spannungseinbruch: Leitungen zu dünn, Netzteil unter 3 A, oder der Drucker steckt am USB-Anschluss des Pi statt an der Buchse. |
| Drucker lädt nicht | Rot und Schwarz des Druckerkabels nicht an 5 V / GND der Buchse oder vertauscht; Drucker ausgeschaltet (manche Modelle laden nur eingeschaltet). |
| Langer Druck druckt nichts | Drucker ausgeschaltet oder Akku leer, falsche Bluetooth-Adresse, kein Papier. Die Statusseite zeigt, ob der Drucker bei der letzten Prüfung erreichbar war. |
| LED atmet nie, Statusseite meldet „printer not reachable“ | Drucker ausgeschaltet, Akku leer oder falsche Bluetooth-Adresse auf der Seite Printer. |
| Druck zu blass | Erhöhe auf der Seite Printer die Heizzeit (Heizzeit und Heizpunkte werden zusammen oder gar nicht gesetzt); lade den Drucker. |
| Drucker setzt aus, während der Einrichtungs-Access-Point lange offen ist | Siehe [bekannte Einschränkung](#bekannte-einschränkungen): Warte, bis der Access Point schließt, oder nutze den WLAN-Client-Modus. |
| LED-Ring leuchtet nie | MOSFET-Pins vertauscht, Gate-Widerstand fehlt, Ring-Plus nicht an 5 V, 12-V-Ring an 5 V. |
| LED-Ring immer an | MOSFET-Drain und -Source vertauscht, oder der MOSFET ist defekt. |
| Taster tut nichts | Kontakt an NC statt NO, oder nicht mit Pin 11 / GND verbunden. |
| Statusseite meldet „Clock not set“, oder falsches Datum und falsche Uhrzeit auf den Bons | Die RTC hat den Strom verloren oder wird nicht gefunden: Knopfzelle leer, fehlt oder sitzt locker im Halter, Ladeschaltung nicht entfernt (Zelle entladen), SDA/SCL vertauscht. Behebe die Ursache und stelle dann die Uhr auf der Seite System. Kommt die Warnung nach einem Neustart wieder, ist die Uhr erneut stehen geblieben. |
| Access Point nicht sichtbar | Das Zeitfenster (standardmäßig 15 Minuten) ist abgelaufen: Halte den Taster 5 Sekunden gedrückt. |
| Ein Problem, das du nicht einordnen kannst | Nutze auf der Seite Status oder System „Download log“ und hebe die Datei auf; sie enthält die Meldungen von Gerätesoftware, Netzwerk, Uhr und Start-Prüfungen seit dem letzten Start (für den vorherigen Start der Ausschnitt, der beim letzten Herunterfahren oder Neustart gesichert wurde; nach einem Stromausfall gibt es keinen, und eine Datei von einem früheren Herunterfahren trägt ihre Speicherzeit). Hänge sie als Erstes an ein Issue. Willst du das Protokoll des aktuellen Starts als „vorherigen Start“ herunterladen, nutze auf der Seite System „Restart device“: Das startet das ganze Gerät neu. |
| Weboberfläche über das Netzwerkkabel nicht erreichbar | Gewollt: Die Weboberfläche wird nur über WLAN angeboten. |
| LED atmet während eines Sets nie | Statusseite: Sind die Player aufgelistet? Wurden die Tracks mit rekordbox exportiert? Hängt das Gerät am selben Switch wie die Player? |

### Bekannte Einschränkungen

- **Gelegentliche Bluetooth-Aussetzer:** Das Gerät verliert den Drucker
  manchmal und findet ihn von selbst wieder, meist innerhalb einer Minute.
  Einmal dauerte es etwa 10 Minuten, kurz nachdem ein Langdruck den
  Einrichtungs-Access-Point geöffnet hatte. Kurze Aussetzer gab es auch bei
  ausgeschaltetem WLAN, der Access Point ist also nicht die einzige Ursache;
  die genaue Ursache ist nicht bekannt. Ein fehlgeschlagener Bon wird nicht
  wiederholt: warten, bis die Statusseite den Drucker als erreichbar anzeigt,
  dann erneut drücken. Den Drucker nah am Gerät aufstellen.

Hilft nichts davon, eröffne ein
[Issue](https://github.com/FilHouston/track-id-printer/issues/new/choose) mit
dem Inhalt der Statusseite und einer Beschreibung deines Aufbaus (Player-Modelle,
Mixer, Switch). Poste keine Tracktitel aus deiner Bibliothek.

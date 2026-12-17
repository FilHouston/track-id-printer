# Track ID Printer

[![CI](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml)
[![REUSE compliant](https://img.shields.io/badge/REUSE-compliant-green)](https://reuse.software/)
[![Software license: GPL-3.0-or-later](https://img.shields.io/badge/software-GPL--3.0--or--later-blue)](LICENSE)
[![Hardware license: CERN-OHL-S-2.0](https://img.shields.io/badge/hardware-CERN--OHL--S--2.0-blue)](hardware/LICENSE)

[English](README.md) | **Deutsch**

**„Was läuft da gerade?“ Einmal drücken und die Antwort mit nach Hause nehmen.**

Eine kleine Box neben dem DJ-Pult: Taster drücken, und sie druckt Artist und
Titel des laufenden Tracks auf einen 58-mm-Bon. Zweimal drücken ergibt eine
kurze Tracklist (optionale Einstellung). Sie hängt mit einem Netzwerkkabel am
Pro-DJ-Link-Setup und läuft auf einem Raspberry Pi; kein Laptop, keine Cloud.

<p align="center">
  <img src="docs/images/device-demo.webp" alt="Eine Hand drückt den beleuchteten Taster am schwarzen Gehäuse; der Bon mit dem laufenden Track kommt oben aus dem Schlitz und wird abgerissen" width="480">
  <img src="docs/images/sample-receipt.png" alt="Beispiel-Bon: Logo, Kopfzeile, zwei Tracks mit Titel und Artist, der Tempo-Master markiert, Datum und Uhrzeit, QR-Code, Fußzeile" width="200">
  <br>
  <em>Links: das Gerät an einem DJ-Pult. Rechts: ein von der Software gerenderter Bon (erfundener Inhalt).</em>
</p>

Direkt einsteigen:

- [Ohne Hardware ausprobieren](#ohne-hardware-ausprobieren): ein Szenario auf
  dem eigenen Rechner abspielen und die Bons als PNG-Dateien erhalten.
- [Selbst bauen](docs/build-guide.de.md): von den Teilen bis zum ersten Bon.
- [Kompatibilität](#unterstützte-setups): was getestet ist und was nicht.

| Auf einen Blick | |
| --- | --- |
| Kosten | etwa 160 EUR für den Referenzaufbau ([Stückliste](hardware/bom.md)) |
| Rechner | Raspberry Pi 4 Model B |
| Drucker | akkubetriebener 58-mm-Bluetooth-ESC/POS-Drucker, Referenzmodell Netum NT-1809DD |
| Getestet mit | CDJ-900NXS; Ethernet mit und ohne DHCP-Server ([Status](#status)) |

## Was es kann

- Druckt Artist und Titel des laufenden Tracks; wahlweise auch Datum und
  Uhrzeit, Album, Label, Genre, Tonart, Jahr, BPM, ein Logo, eigene Kopf- und
  Fußzeile und einen QR-Code (zum Beispiel einen Link auf die Suche in einem
  Musik-Shop).
- Wählt den Track, den der Raum tatsächlich hört: on air am Mixer, wenn ein
  Link-fähiger Mixer vorhanden ist, nach den ersten und vor den letzten 10 %
  des Tracks, Tempo-Master zuerst. Während eines Übergangs stehen beide Tracks
  auf dem Bon.
- Optional ein Tracklist-Bon per Doppeldruck: die letzten 3 bis 20 Tracks, die
  zu hören waren.
- Einrichtung vom Handy aus: Das Gerät öffnet einen eigenen WLAN-Access-Point
  und eine Weboberfläche mit Live-Vorschau und Testdruck.

## Ohne Hardware ausprobieren

Die Software läuft ohne DJ-Equipment, ohne Raspberry Pi und ohne Drucker. Du
brauchst einen Checkout dieses Repositorys und Python 3.11 oder neuer in einer
aktivierten virtuellen Umgebung:

```sh
python -m pip install -e .
python -m track_id_printer simulate examples/scenarios/transition.toml --out out
python -m track_id_printer simulate examples/scenarios/tracklist.toml --out out
```

Das erste Szenario (zwei Decks on air, dann eines ausgeblendet) schreibt zwei
Bons als PNG-Dateien nach `out/`. Das zweite (drei Tracks nacheinander, dann
ein Doppeldruck) schreibt einen Tracklist-Bon mit allen drei Tracks. Weitere
Szenarien und ein interaktiver Modus:
[examples/scenarios](examples/scenarios/README.md) (englisch).

## Status

**Erstes Release (0.1.11), frühes Stadium.** Image und Update-Bundle liegen
auf der [Release-Seite](https://github.com/FilHouston/track-id-printer/releases).

Auf einem Gerät verifiziert:

- Boot, schreibgeschütztes Root-Dateisystem, Stromausfälle.
- Einrichtungs-Access-Point mit Captive Portal und die Weboberfläche.
- Bluetooth-Druck, Tastergesten, LED-Ring.
- Ethernet ohne DHCP-Server mit einem CDJ-900NXS: Anmeldung als virtuelles
  Gerät, `export.pdb` über NFS lesen, den laufenden Track drucken.
- Ethernet mit DHCP-Server, auch ein später Lease (Kabel erst nach dem Boot
  eingesteckt).
- Die Firewall auf Ethernet: Die Weboberfläche ist dort nicht erreichbar, und
  zwischen WLAN und Ethernet wird nichts weitergeleitet.
- WLAN-Client-Modus mit einem bekannten Netz, auch der Name
  `<Hostname>.local`.
- Die Bluetooth-Druckersuche in der Weboberfläche.
- Ein Update über die Weboberfläche.

Noch nicht verifiziert:

- Die Bluetooth-Druckersuche, während ein Bon gedruckt wird.
- Die Ursache gelegentlicher Bluetooth-Aussetzer des Druckers, die sich von
  selbst beheben.
- Der Knopf „Restart device“, das Log des vorherigen Starts und der Rollback nach
  einem fehlgeschlagenen Update.
- Andere Player als der CDJ-900NXS.
- Die [Messung „keine Störung“](docs/testing/README.md) an echten Playern.

Die vollständige Liste steht in der
[Testliste](image/README.md#to-be-tested) (englisch); siehe auch die
[Roadmap](docs/roadmap.md).

## Sicherheitskonzept

Das Gerät darf ein laufendes DJ-Set nie stören. Diese Regeln werden im Code,
durch Tests und durch eine Firewall am Ethernet-Port durchgesetzt; Änderungen,
die sie aufweichen, werden nicht akzeptiert:

- Es belegt nie einen Player-Platz. Es meldet sich mit einer virtuellen
  Gerätenummer von 7 bis 15 an, oberhalb jeder Player-Nummer, und verstummt
  sofort, wenn ein anderes Gerät dieselbe Nummer benutzt.
- Es sendet nie Beat-Pakete, beansprucht nie die Rolle des Tempo-Masters und
  nimmt nie am Sync teil.
- Es schreibt nie auf Player oder Medien. Der Medienzugriff ist schreibgeschützt,
  ratenbegrenzt und pausiert, solange ein Player einen Track lädt.
- Es betreibt nie einen DHCP-Server im DJ-Netzwerk. Es bezieht eine
  DHCP-Adresse, wo ein DHCP-Server antwortet, und nimmt sonst nach 15 Sekunden
  eine feste Link-Local-Adresse (169.254.0.0/16), abgeleitet aus der
  Seriennummer der Platine, so wie die Player auch.
- Es stellt seine Weboberfläche nie im DJ-Netzwerk bereit und verbindet das
  DJ-Netzwerk nie mit dem WLAN.
- Wenn nicht sicher bekannt ist, was läuft, druckt es nichts und der LED-Ring
  atmet nicht.

**Noch nicht gemessen:** Das [Messprotokoll](docs/testing/README.md)
(englisch) für echte Player wurde noch nicht durchgeführt. „Stört ein Set
nicht“ ist ein Entwurfsziel, noch kein Messergebnis. Führe das Protokoll an
deinem eigenen Aufbau durch, bevor du das Gerät während eines Live-Auftritts
einsetzt.

## Funktionsweise

1. Das Gerät lauscht auf die Status-Pakete, die Pro-DJ-Link-Player ohnehin
   senden: welcher Track auf welchem Player geladen ist, ob er gespielt wird,
   welcher Player Tempo-Master ist und, mit einem Link-fähigen Mixer, welcher
   Kanal on air ist.
2. Wird ein Track von USB-Stick oder SD-Karte geladen, liest es die
   rekordbox-Datenbank (`export.pdb`) dieses Mediums über das Netzwerk, strikt
   schreibgeschützt, damit die Metadaten bereitliegen, bevor jemand drückt.
3. Beim Tasterdruck wendet es die
   [Auswahlregel](docs/architecture.md#track-selection) an, rendert den Bon
   und schickt ihn per Bluetooth an den Drucker im Gehäuse.

Details: [docs/architecture.md](docs/architecture.md) und die
[Architecture Decision Records](docs/adr/).

## Voraussetzungen

<img src="docs/images/device.jpg" alt="Das schwarze 3D-gedruckte Gehäuse mit dem beleuchteten Taster vorn und dem Papierschlitz oben" width="320" align="right">

- Raspberry Pi 4 Model B
- Ein akkubetriebener 58-mm-Bluetooth-ESC/POS-Bondrucker (Referenzmodell:
  Netum NT-1809DD)
- Ein Taster, am besten mit LED-Ring, und ein DS3231-Echtzeituhr-Modul
  (korrekte Uhrzeit ohne Internet)
- Eine microSD-Karte (16-32 GB, möglichst High-Endurance-Typ)
- Ein USB-C-Netzteil (5 V) und ein Netzwerkkabel zum Switch des DJ-Netzwerks
  oder zu einem Link-fähigen Mixer
- Player, die rekordbox-USB-/SD-Exporte (`export.pdb`) lesen

Teileliste (etwa 160 EUR), Verdrahtung und das 3D-gedruckte Gehäuse mit
magnetischem Deckel stehen in [hardware/](hardware/); die
[Bauanleitung](docs/build-guide.de.md) führt Schritt für Schritt von den
Teilen bis zum ersten Bon.

<br clear="right">

## Installation

1. Hardware bauen, siehe [Bauanleitung](docs/build-guide.de.md).
2. `track-id-printer-<version>.img.xz` und die zugehörige `.sha256`-Datei vom
   [aktuellen Release](https://github.com/FilHouston/track-id-printer/releases/latest)
   herunterladen. Die Prüfsumme
   prüfen (`sha256sum -c`), das Image entpacken (`unxz`) und mit Raspberry Pi
   Imager („Eigenes Image“) oder `dd` auf die microSD-Karte schreiben. Die
   OS-Anpassung des Imagers nicht benutzen. Details:
   [Bauanleitung, Abschnitt 9](docs/build-guide.de.md#9-microsd-karte-flashen).
3. Vor dem ersten Start die Bluetooth-Adresse des Druckers in
   `track-id-printer.txt` auf der Boot-Partition der Karte eintragen und das
   führende `#` entfernen (gleicher Abschnitt). Ohne diese Adresse kann das
   Gerät die Zugangsdaten fürs Setup-WLAN nicht drucken.
4. Einschalten. Den Taster 5 Sekunden halten, um die Zugangsdaten zu drucken,
   dann das Gerät im Browser einrichten:
   [erster Start und Einrichtung](docs/build-guide.de.md#10-erster-start-und-einrichtung).
5. Updates: das signierte `.tipbundle` eines neueren Releases auf der Seite
   „System“ hochladen:
   [Updates und Backups](docs/build-guide.de.md#12-updates-und-backups).

## Konfiguration

Logo, Texte, Schriften, Bon-Felder, QR-Code, Drucker- und
Netzwerkeinstellungen werden in der Weboberfläche mit Live-Vorschau und
Testdruck eingestellt. Das Gerät verbindet sich mit einem bekannten WLAN oder
öffnet nach dem Einschalten oder nach langem Tasterdruck 15 Minuten lang einen
eigenen, passwortgeschützten Access Point; Handys und Laptops bieten dann „Im
Netzwerk anmelden“ an und öffnen die Weboberfläche von selbst. Ein
Log-Download hilft bei der Fehlersuche. Alle Einstellungen:
[docs/settings.md](docs/settings.md) (englisch).

## Unterstützte Setups

| Setup | Status |
| --- | --- |
| Pioneer-DJ-/AlphaTheta-Player mit Pro-DJ-Link-Unterstützung, die Tracks von einem rekordbox-USB-/SD-Export abspielen | Ziel |
| CDJ-900NXS | Auf einem Gerät verifiziert (Netz ohne DHCP-Server) |
| CDJ-2000NXS2, CDJ-3000 | Geplant (Kompatibilitätstest offen, siehe [Roadmap](docs/roadmap.md)) |
| Link-fähiger Mixer zur On-air-Erkennung | Optional, verbessert die Auswahl |
| Tracks, die von rekordbox auf einem Laptop (Link Export), von CDs oder aus nicht analysierten Dateien abgespielt werden | Nicht unterstützt |
| Engine DJ, Traktor, Serato und andere Software- oder Hardware-Ökosysteme | Nicht unterstützt |

## Einschränkungen

- Metadaten kommen nur aus `export.pdb` über NFS. Das Gerät nutzt das
  dbserver-Protokoll nicht; rekordbox Link, Streaming und Laptop-Quellen
  werden deshalb nicht unterstützt.
- Ein Tasterdruck druckt nichts, wenn kein Deck die
  [Auswahlregel](docs/architecture.md#track-selection) erfüllt, zum Beispiel
  während alle Fader unten sind.
- Eine große `export.pdb` zu lesen dauert eine Weile: Das Gerät liest bewusst
  langsam, um den Player wenig zu belasten. Die Statusseite zeigt den
  Fortschritt.
- Nur der Referenzdrucker wurde getestet. Er meldet keinen Papierstatus, daher
  kann das Gerät nicht warnen, wenn das Papier ausgeht.
- Gehäuse sowie Verdrahtung und Teileliste des Referenzaufbaus sind nicht an
  einem Referenzaufbau verifiziert.

## Mitwirken, Sicherheit und Verhaltenskodex

- [CONTRIBUTING.md](CONTRIBUTING.md) (englisch): Grundregeln,
  Entwicklungsumgebung, Simulation, Tests und Releases.
- [SECURITY.md](SECURITY.md) (englisch): Sicherheitslücken vertraulich über die
  private Schwachstellenmeldung von GitHub melden.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) (englisch): Contributor Covenant 2.1.

Das Raspberry-Pi-OS-Image ist in [image/](image/) beschrieben.

## Marken und Unabhängigkeit

Pioneer DJ, rekordbox, CDJ und Pro DJ Link sind Marken der AlphaTheta
Corporation. Raspberry Pi ist eine Marke der Raspberry Pi Ltd. Die
Wortmarke Bluetooth gehört Bluetooth SIG, Inc. Netum ist eine Marke ihres
Inhabers. Dieses Projekt steht in keiner Verbindung zu diesen Unternehmen und
wird von ihnen weder unterstützt noch gefördert. Marken- und Produktnamen
dienen nur zur Beschreibung der Kompatibilität.

Die Behandlung von Pro DJ Link und `export.pdb` wurde unabhängig anhand
öffentlich verfügbarer Protokolldokumentation (zum Beispiel der
[DJ Link Ecosystem Analysis](https://djl-analysis.deepsymmetry.org/) von Deep
Symmetry) und eigener Beobachtung umgesetzt. Das Repository enthält keine
Firmware, keine Software und keine Daten der Hersteller; alle Test-Fixtures
werden synthetisch erzeugt (siehe [docs/licenses.md](docs/licenses.md)).

## Lizenzierung

Dieses Projekt verwendet für verschiedene Teile unterschiedliche Lizenzen. Es
ist [REUSE](https://reuse.software/)-konform; jede Datei enthält oder erbt ihre
Lizenzinformationen (siehe `REUSE.toml` und `LICENSES/`).

| Teil | Lizenz |
| --- | --- |
| Software (`src/`, `tests/`, Tooling) und ihre Dokumentation (`README.md`, `docs/` und andere Dateien außerhalb von `hardware/`) | [GPL-3.0-or-later](LICENSE) |
| Hardware-Entwurfsdateien und Hardware-Dokumentation (`hardware/`) | [CERN-OHL-S-2.0](hardware/LICENSE) |
| `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1) | [CC-BY-4.0](LICENSES/CC-BY-4.0.txt) |
| Mitgelieferte Bon-Schrift (IBM Plex Sans) | [OFL-1.1](LICENSES/OFL-1.1.txt), siehe [docs/licenses.md](docs/licenses.md) |

Die Begründung ist in [ADR 0002](docs/adr/0002-software-license-gpl-3.0-or-later.md)
und [ADR 0003](docs/adr/0003-hardware-license-cern-ohl-s-2.0.md) festgehalten.
Komponenten von Drittanbietern und ihre Lizenzen sind in
[docs/licenses.md](docs/licenses.md) aufgeführt.

Die englische Fassung dieser Datei ist maßgeblich.

## Haftungsausschluss

Das Gerät wird wie besehen und ohne Gewährleistung bereitgestellt. Bau und
Nutzung erfolgen auf eigenes Risiko.

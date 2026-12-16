# Track ID Printer

[![CI](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml)
[![REUSE compliant](https://img.shields.io/badge/REUSE-compliant-green)](https://reuse.software/)
[![Software license: GPL-3.0-or-later](https://img.shields.io/badge/software-GPL--3.0--or--later-blue)](LICENSE)
[![Hardware license: CERN-OHL-S-2.0](https://img.shields.io/badge/hardware-CERN--OHL--S--2.0-blue)](hardware/LICENSE)

[English](README.md) | **Deutsch**

**„Was läuft da gerade?“ Einmal drücken und die Antwort mit nach Hause nehmen.**

Ein Raspberry Pi im Pro-DJ-Link-Setup druckt Artist und Titel des laufenden
Tracks auf einen 58-mm-Bon. Mit dem Doppeldruck (Einstellung, standardmäßig
aus) gibt es eine kurze Tracklist. Kein Laptop und keine Cloud nötig: ein
Netzwerkkabel zum DJ-Switch, ein USB-C-Netzteil. Der Bon kann außerdem Datum und
Uhrzeit, Album, BPM, ein Logo und einen QR-Code zeigen.

<p align="center">
  <img src="docs/images/sample-receipt.png" alt="Beispiel-Bon: Logo, Kopfzeile, zwei Tracks mit Titel und Artist, der Tempo-Master markiert, Datum und Uhrzeit, QR-Code, Fußzeile" width="288">
  <br>
  <em>Beispiel-Bon, von der Software gerendert (erfundener Inhalt, 58-mm-Papier).</em>
</p>

Direkt einsteigen:

- [Ohne Hardware ausprobieren](#ohne-hardware-ausprobieren): ein Szenario auf
  dem eigenen Rechner abspielen und die Bons als PNG-Dateien erhalten.
- [Selbst bauen](docs/build-guide.de.md): von den Teilen bis zum ersten Bon.
- [Kompatibilität](#unterstützte-setups): was getestet ist und was nicht.

| Auf einen Blick | |
| --- | --- |
| Kosten | etwa 160 EUR für den Referenzaufbau ([Stückliste](hardware/)) |
| Rechner | Raspberry Pi 4 Model B |
| Drucker | 58-mm-Bluetooth-ESC/POS-Drucker, Referenzmodell Netum NT-1809DD |
| Getestet mit | CDJ-900NXS in einem Netz ohne DHCP-Server ([Status](#status)) |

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
ein Doppeldruck) schreibt einen Tracklist-Bon mit allen drei Tracks. Die
Dateinamen sehen so aus: `receipt-20261216-171544-0001.png`. Weitere Szenarien
und ein interaktiver Modus: [examples/scenarios](examples/scenarios/README.md)
(englisch).

## Status

**Erstes Release (0.1.10), frühes Stadium.** Lies die Listen unten und die
[Einschränkungen](#einschränkungen), bevor du das Gerät baust oder einsetzt.
Das erste Release ist noch nicht veröffentlicht; bis dahin gibt es kein Image
zum Herunterladen.

Auf einem Gerät verifiziert (Testbuilds des Codes dieses Releases):

- Boot, schreibgeschütztes Root-Dateisystem, Stromausfälle.
- Einrichtungs-Access-Point mit Captive Portal und die Weboberfläche.
- Bluetooth-Druck, Tastergesten, LED-Ring (Atmen und Access-Point-Blinken).
- Ethernet ohne DHCP-Server mit einem CDJ-900NXS: Anmeldung als virtuelles
  Gerät, `export.pdb` über NFS, ein Bon mit dem laufenden Track.
- Ein Update über die Weboberfläche.

Noch nicht verifiziert:

- Ethernet mit DHCP-Server und WLAN-Client-Modus.
- Die Bluetooth-Druckersuche in der Weboberfläche.
- Eine langfristig stabile Druckerverbindung bei offenem Einrichtungs-Access-Point.
- Der Rollback des Boot-Guards nach einem fehlgeschlagenen Update.
- Andere Player als der CDJ-900NXS.
- Das [Messprotokoll „keine Störung“](docs/testing/README.md) auf echten Playern.

Die vollständige Liste steht in der
[Testliste](image/README.md#to-be-tested) (englisch); siehe auch die
[Roadmap](docs/roadmap.md).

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

## Funktionsweise

1. Das Gerät lauscht auf die Status-Pakete, die Pro-DJ-Link-Player ohnehin im
   Netzwerk senden: welcher Track auf welchem Player geladen ist, ob er
   gespielt wird, welcher Player Tempo-Master ist und, falls ein Link-fähiger
   Mixer vorhanden ist, welcher Kanal on air ist.
2. Beim Druck auf den Taster entscheidet es, welcher Track „gerade läuft“
   (siehe [Auswahlregel](docs/architecture.md#track-selection)).
3. Es liest Titel und Artist aus dem rekordbox-`export.pdb` auf dem USB-Stick
   oder der SD-Karte des Players über das Netzwerk, strikt schreibgeschützt.
4. Es rendert einen Bon und druckt ihn auf dem akkubetriebenen 58-mm-Bluetooth-Thermodrucker im
   Gehäuse.

Details: [docs/architecture.md](docs/architecture.md) und die
[Architecture Decision Records](docs/adr/).

## Sicherheitskonzept

Das Gerät ist darauf ausgelegt, ein laufendes DJ-Set nie zu stören. Diese
Regeln sind feste Vorgaben des Entwurfs:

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
  Seriennummer der Platine, wie sie auch die Player haben.
- Es stellt seine Weboberfläche nie im DJ-Netzwerk bereit und verbindet das
  DJ-Netzwerk nie mit dem WLAN.
- Wenn nicht sicher bekannt ist, was läuft, druckt es nichts und der LED-Ring
  atmet nicht.

Diese Regeln werden im Code, durch Tests und durch eine Firewall am
Ethernet-Port durchgesetzt. Änderungen, die einen dieser Punkte aufweichen,
werden nicht akzeptiert.

Das Messprotokoll für echte Player
([docs/testing/README.md](docs/testing/README.md), englisch) wurde noch nicht
durchgeführt. „Stört ein Set nicht“ ist deshalb ein Entwurfsziel und noch nicht
durch Messung belegt. Setze das Gerät nicht in einem Live-Auftritt ein, bevor
du das Protokoll an deinem eigenen Aufbau durchgeführt hast.

## Voraussetzungen

- Raspberry Pi 4 Model B
- Ein akkubetriebener 58-mm-Bluetooth-ESC/POS-Bondrucker (Referenzmodell:
  Netum NT-1809DD)
- Ein Taster, am besten beleuchtet (der LED-Ring ist optional), und ein
  DS3231-Echtzeituhr-Modul
- Eine microSD-Karte (16-32 GB, möglichst High-Endurance-Typ)
- Ein Netzwerkkabel zum Switch des DJ-Netzwerks oder zu einem Link-fähigen Mixer
- Player, die rekordbox-USB-/SD-Exporte (`export.pdb`) lesen

Die genaue Teileliste, Verdrahtung und das Gehäuse stehen in
[hardware/](hardware/) und in der
[Bauanleitung](docs/build-guide.de.md#2-teile-und-werkzeug).

## Installation

1. Hardware bauen, siehe [Bauanleitung](docs/build-guide.de.md).
2. `track-id-printer-<version>.img.xz` und die zugehörige `.sha256`-Datei vom
   [aktuellen Release](https://github.com/FilHouston/track-id-printer/releases/latest)
   herunterladen, sobald eines veröffentlicht ist (bis zum ersten
   veröffentlichten Release gibt es kein Image zum Herunterladen;
   [probier in der Zwischenzeit die Simulation aus](#ohne-hardware-ausprobieren)).
   Die Prüfsumme prüfen (`sha256sum -c`), das Image entpacken (`unxz`) und mit
   Raspberry Pi Imager („Eigenes Image“) oder `dd` auf die microSD-Karte
   schreiben. Die OS-Anpassung des Imagers darf nicht benutzt werden. Details: [Bauanleitung, Abschnitt 9](docs/build-guide.de.md#9-microsd-karte-flashen).
3. Vor dem ersten Start die Bluetooth-Adresse des Druckers in
   `track-id-printer.txt` auf der Boot-Partition der Karte eintragen und das
   führende `#` entfernen (gleicher Abschnitt). Ohne diese Adresse kann der
   Drucker die Zugangsdaten fürs Setup-WLAN nicht ausgeben.
4. Einschalten. Den Taster 5 Sekunden halten, um die Zugangsdaten zu drucken,
   dann das Gerät im Browser einrichten:
   [erster Start und Einrichtung](docs/build-guide.de.md#10-erster-start-und-einrichtung).
5. Updates: das signierte `.tipbundle` eines neueren Releases auf der
   Seite „System“ hochladen:
   [Updates und Backups](docs/build-guide.de.md#12-updates-und-backups).

## Konfiguration

Logo, Texte, Schriften, QR-Code, Drucker- und Netzwerkeinstellungen werden in
einer Weboberfläche mit Live-Vorschau und Testdruck konfiguriert. Das Gerät
verbindet sich mit einem bekannten WLAN oder öffnet nach dem Einschalten (oder
nach langem Tasterdruck) 15 Minuten lang einen eigenen, passwortgeschützten
Access Point; Handys und Laptops bieten „Im Netzwerk anmelden“ an und öffnen
die Weboberfläche von selbst (Captive Portal). Ein Log-Download hilft bei der
Fehlersuche. Siehe [docs/settings.md](docs/settings.md).

## Unterstützte Setups

| Setup | Status |
| --- | --- |
| Pioneer-DJ-/AlphaTheta-Player mit Pro-DJ-Link-Unterstützung, die Tracks von einem rekordbox-USB-/SD-Export abspielen | Ziel |
| CDJ-900NXS | Datenweg auf einem Gerät mit Testbuilds verifiziert (Netz ohne DHCP-Server); die Messung „keine Störung“ wurde nicht durchgeführt |
| CDJ-2000NXS2, CDJ-3000 | Geplant (Kompatibilitätstest offen, siehe [Roadmap](docs/roadmap.md)) |
| Link-fähiger Mixer zur On-air-Erkennung | Optional, verbessert die Auswahl |
| Tracks, die von rekordbox auf einem Laptop (Link Export), von CDs oder aus nicht analysierten Dateien abgespielt werden | Nicht unterstützt |
| Engine DJ, Traktor, Serato und andere Software- oder Hardware-Ökosysteme | Nicht unterstützt |

## Einschränkungen

- Nur der CDJ-900NXS wurde getestet. Andere Player sind ungetestet.
- Metadaten kommen nur aus `export.pdb` über NFS. Das Gerät nutzt das
  dbserver-Protokoll nicht; rekordbox Link, Streaming und Laptop-Quellen
  werden deshalb nicht unterstützt.
- Die Trackdaten werden gelesen, wenn ein Track von USB-Stick oder SD-Karte
  geladen wird.
- Es druckt nur, wenn die [Auswahlregel](docs/architecture.md#track-selection)
  ein passendes Deck findet; sonst druckt ein Tasterdruck nichts.
- Nur das Referenz-Druckermodell wurde getestet.
- Gehäuse sowie Verdrahtung und Teileliste des Referenzaufbaus sind nicht an
  einem Referenzaufbau verifiziert.
- Die Messung „keine Störung“ auf echten Playern wurde nicht durchgeführt (siehe
  [Sicherheitskonzept](#sicherheitskonzept)).

## Hardware-Überblick

- Raspberry Pi 4 Model B (Ethernet und USB eingebaut)
- Akkubetriebener 58-mm-Bondrucker mit Bluetooth (ESC/POS), z. B. Netum NT-1809DD
- Beleuchteter Taster mit LED-Ring
- DS3231-Echtzeituhr (korrekte Uhrzeit ohne Internet)
- 5-V-Versorgung über eine USB-C-Buchse
- 3D-gedrucktes Gehäuse mit magnetischem Deckel

Stückliste (etwa 160 EUR), Verdrahtung und Gehäuse: [hardware/](hardware/).
Schritt für Schritt von den Teilen bis zum ersten Bon: [Bauanleitung](docs/build-guide.de.md).

## Mitwirken, Sicherheit und Verhaltenskodex

- [CONTRIBUTING.md](CONTRIBUTING.md) (englisch): Grundregeln, Entwicklungsumgebung,
  Simulation, Tests und Releases. Die Software läuft ohne DJ-Equipment und ohne
  Raspberry Pi: `pip install -e '.[dev]'`, dann `pytest`.
- [SECURITY.md](SECURITY.md) (englisch): Sicherheitslücken vertraulich über die
  private Schwachstellenmeldung von GitHub melden.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) (englisch): Contributor Covenant 2.1.

Das Raspberry-Pi-OS-Image ist in [image/](image/) beschrieben.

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

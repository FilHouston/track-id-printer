# Track ID Printer

[![CI](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FilHouston/track-id-printer/actions/workflows/ci.yml)
[![REUSE compliant](https://img.shields.io/badge/REUSE-compliant-green)](https://reuse.software/)
[![Software license: GPL-3.0-or-later](https://img.shields.io/badge/software-GPL--3.0--or--later-blue)](LICENSE)
[![Hardware license: CERN-OHL-S-2.0](https://img.shields.io/badge/hardware-CERN--OHL--S--2.0-blue)](hardware/LICENSE)

[English](README.md) | **Deutsch**

Eine kleine eigenständige Box, die an den Netzwerk-Switch eines Pro-DJ-Link-Setups
angeschlossen wird und auf Tastendruck einen Bon mit dem Track druckt, der
gerade läuft: Titel, Artist, Uhrzeit, ein optionales Logo und ein QR-Code.

Sie braucht keinen Laptop, keinen Cloud-Dienst und keine weitere Infrastruktur:
ein Netzwerkkabel zum DJ-Switch, ein USB-C-Netzteil.

> **Status: erstes Release 0.1.9, teilweise auf einem Gerät getestet.** Die
> Software läuft in der Simulation durchgängig: Paket-Parsing, Metadaten aus
> `export.pdb` über NFS, Track-Auswahl, Bon-Rendering, ESC/POS-Druck, Taster-
> und LED-Logik, WLAN und Weboberfläche, signierte Updates und die
> Image-Konfiguration. Der Weg zu Playern und Drucker ist nicht neu: Ein
> Raspberry Pi 4, der sich mit einer virtuellen Gerätenummer anmeldet,
> `export.pdb` über NFS von CDJ-900NXS liest und Rasterbons per Bluetooth an
> den Referenzdrucker schickt, ist seit Monaten im Live-Einsatz. Das Image lief
> außerdem auf einem Raspberry Pi 4 mit Drucker, Taster und DS3231-Uhr: Boot,
> schreibgeschütztes Root, Ersteinrichtung, Weboberfläche, Bluetooth-Druck,
> Einrichtungs-Access-Point mit Captive Portal, Tastergesten und Stromausfälle
> funktionieren. Testbuilds dieses Codes (15.12.2026) funktionierten außerdem
> in einem DJ-Netz ohne DHCP-Server mit einem echten CDJ-900NXS: Ethernet mit
> dem festen Link-Local-Fallback, Anmeldung als virtuelles Gerät, Lesen von
> `export.pdb` über NFS und ein Bon mit dem laufenden Track bei Tastendruck,
> dazu ein Update über die Weboberfläche. Unter anderem mit dem 0.1.9-Image
> noch zu testen: Ethernet mit DHCP-Server, WLAN-Client-Modus, die
> Bluetooth-Druckersuche und die Druckerverbindung bei stundenlang offenem
> Einrichtungs-Access-Point. Gehäuse sowie Verdrahtung und Teileliste des
> Referenzaufbaus sind entworfen, aber nicht an einem Referenzaufbau
> verifiziert. Siehe die [Roadmap](docs/roadmap.md) und die
> [Testliste](image/README.md#to-be-tested-with-the-019-image) (englisch).

<p align="center">
  <img src="docs/images/sample-receipt.png" alt="Beispiel-Bon: Logo, Kopfzeile, zwei Tracks mit Titel und Artist, der Tempo-Master markiert, Datum und Uhrzeit, QR-Code, Fußzeile" width="288">
  <br>
  <em>Beispiel-Bon, von der Software gerendert (erfundener Inhalt, 58-mm-Papier).</em>
</p>

## Funktionsweise

1. Das Gerät lauscht auf die Status-Pakete, die Pro-DJ-Link-Player ohnehin im
   Netzwerk senden: welcher Track auf welchem Player geladen ist, ob er
   gespielt wird, welcher Player Tempo-Master ist und, falls ein Link-fähiger
   Mixer vorhanden ist, welcher Kanal on air ist.
2. Beim Druck auf den Taster entscheidet es, welcher Track „gerade läuft“
   (siehe [Auswahlregel](docs/architecture.md#track-selection)).
3. Es liest Titel und Artist aus dem rekordbox-`export.pdb` auf dem USB-Stick
   oder der SD-Karte des Players über das Netzwerk, strikt schreibgeschützt.
4. Es rendert einen Bon und druckt ihn auf einem eingebauten 58-mm-Thermodrucker.

Details: [docs/architecture.md](docs/architecture.md) und die
[Architecture Decision Records](docs/adr/).

## Sicherheitsversprechen

Das Gerät darf ein laufendes DJ-Set nie stören. Das ist eine harte Invariante,
kein Ziel:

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

Änderungen, die einen dieser Punkte aufweichen, werden nicht akzeptiert.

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
| CDJ-900NXS | Datenweg im Live-Einsatz erprobt und mit diesem Gerät am 15.12.2026 verifiziert (Testbuilds, Netz ohne DHCP-Server; Meilenstein M3) |
| CDJ-2000NXS2, CDJ-3000 | Geplant (Meilenstein M6, Kompatibilitätstest) |
| Link-fähiger Mixer zur On-air-Erkennung | Optional, verbessert die Auswahl |
| Tracks, die von rekordbox auf einem Laptop (Link Export), von CDs oder aus nicht analysierten Dateien abgespielt werden | Nicht unterstützt |
| Engine DJ, Traktor, Serato und andere Software- oder Hardware-Ökosysteme | Nicht unterstützt |

Das Projekt arbeitet mit Pioneer-DJ-/AlphaTheta-Playern zusammen, die Pro DJ
Link unterstützen. Marken- und Produktnamen dienen nur zur Beschreibung der
Kompatibilität.

## Hardware-Überblick

- Raspberry Pi 4 Model B (Ethernet und USB eingebaut)
- Akkubetriebener 58-mm-Bondrucker mit Bluetooth (ESC/POS), z. B. Netum NT-1809DD
- Beleuchteter Taster mit LED-Ring
- DS3231-Echtzeituhr (korrekte Uhrzeit ohne Internet)
- 5-V-Versorgung über eine USB-C-Buchse
- 3D-gedrucktes Gehäuse mit magnetischem Deckel

Stückliste (etwa 160 EUR), Verdrahtung und Gehäuse: [hardware/](hardware/).
Schritt für Schritt von den Teilen bis zum ersten Bon: [Bauanleitung](docs/build-guide.de.md).

## Entwicklung

Der gesamte Software-Stack ist so ausgelegt, dass er ohne DJ-Equipment und ohne
Raspberry Pi getestet werden kann: aufgezeichnete oder synthetische Pakete,
synthetische `export.pdb`-Fixtures und ein Simulationsmodus, der den Bon in
eine PNG-Datei rendert.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pre-commit install
pytest
```

### Simulation

`track-id-printer simulate` spielt eine Szenariodatei (Player, ein optionaler
Mixer, Medien mit erfundenen Tracks und eine Zeitleiste aus Ladevorgängen,
Wiedergaben, Tasterdrücken) durch die gesamte Pipeline ab und schreibt die Bons
als PNG-Dateien. Sie braucht kein Netzwerk, kein DJ-Equipment und keinen
Raspberry Pi und wartet nicht in Echtzeit.

```sh
track-id-printer simulate examples/scenarios/transition.toml --out out
track-id-printer simulate examples/scenarios/single-deck.toml --interactive
```

Jeder Tasterdruck wird mit der simulierten Zeit protokolliert, dazu, ob ein Bon
gedruckt wurde und warum jedes Deck ausgewählt oder nicht ausgewählt wurde. Mit
`--interactive` läuft das Szenario in Echtzeit und jede Enter-Taste ist ein
Tasterdruck (`q` beendet). Szenarioformat und die Beispielszenarien:
[examples/scenarios/](examples/scenarios/).

### Geräte-Dienst und Weboberfläche auf einem Computer

Der Geräte-Dienst läuft auch auf einem normalen Computer, mit Fake-Hardware,
PNG-Ausgabe statt Drucker und der Weboberfläche auf localhost:

```sh
track-id-printer run --fake-hardware --no-wifi --settings /tmp/tip/settings.json \
    --assets /tmp/tip/assets --png-dir out
```

Auf stdin ist Enter ein Tasterdruck, `d` ein Doppeldruck und `l` ein langer
Druck. Der Dienst lauscht auf UDP 50000 und 50002 auf echte Pro-DJ-Link-Pakete,
falls der Computer mit einem DJ-Netzwerk verbunden ist, und sendet auf diesen
Ports nie. Nur die Weboberfläche:
`track-id-printer web --settings /tmp/tip/settings.json`.

### Image

Das Raspberry-Pi-OS-Image ist in [image/](image/) beschrieben (pi-gen-Stage,
schreibgeschütztes Root-Dateisystem, Firewall, systemd-Units, Boot-Guard für
Updates).

Siehe [CONTRIBUTING.md](CONTRIBUTING.md).

## Lizenzierung

Dieses Projekt verwendet für verschiedene Teile unterschiedliche Lizenzen. Es
ist [REUSE](https://reuse.software/)-konform; jede Datei enthält oder erbt ihre
Lizenzinformationen (siehe `REUSE.toml` und `LICENSES/`).

| Teil | Lizenz |
| --- | --- |
| Software (`src/`, `tests/`, Tooling) und ihre Dokumentation (`README.md`, `docs/` und andere Dateien außerhalb von `hardware/`) | [GPL-3.0-or-later](LICENSE) |
| Hardware-Entwurfsdateien und Hardware-Dokumentation (`hardware/`) | [CERN-OHL-S-2.0](hardware/LICENSE) |
| `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1) | [CC-BY-4.0](LICENSES/CC-BY-4.0.txt) |

Die Begründung ist in [ADR 0002](docs/adr/0002-software-license-gpl-3.0-or-later.md)
und [ADR 0003](docs/adr/0003-hardware-license-cern-ohl-s-2.0.md) festgehalten.
Komponenten von Drittanbietern und ihre Lizenzen sind in
[docs/licenses.md](docs/licenses.md) aufgeführt.

Die englische Fassung dieser Datei ist maßgeblich.

## Haftungsausschluss

Dies ist ein unabhängiges Projekt. Es steht in keiner Verbindung zu Pioneer DJ,
AlphaTheta oder einem anderen Hersteller und wird von diesen weder unterstützt
noch gefördert. Alle Marken sind Eigentum ihrer jeweiligen Inhaber und dienen
nur zur Beschreibung der Kompatibilität. Das Repository enthält keine Firmware,
keine Software und keine Daten dieser Hersteller; alle Test-Fixtures werden
synthetisch erzeugt.

Das Gerät wird wie besehen und ohne Gewährleistung bereitgestellt. Bau und
Nutzung erfolgen auf eigenes Risiko.

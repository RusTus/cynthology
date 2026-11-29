# Apps

Alles finden Sie im **Hauptmenü** (oben links). Manche Apps installieren ihre Software beim ersten Öffnen.

## Fotos

Eine Zeitleiste Ihrer Fotos und Videos, nach Monaten gruppiert, mit Alben, Favoriten und einer Ordneransicht.

- **Ihre eigenen Fotos** liegen im Ordner `Photos` Ihres Home-Ordners - nur Sie sehen sie (auch Administratoren
  nicht). Laden Sie sie in der App hoch, kopieren Sie sie mit File Station oder über das Netzwerk, oder lassen Sie sie von der Nextcloud-App auf Ihrem
  Smartphone automatisch hochladen.
- **Geteilte Fotos**: Ein Administrator wählt freigegebene Ordner für Fotos aus (⚙ in der App; standardmäßig ein Ordner namens
  `photo`). Jeder sieht die Fotos in den Ordnern, die er öffnen darf.
- Klicken Sie auf ein Foto für die Vollbildansicht: Pfeiltasten oder Wischen, ⓘ für Datum, Kamera und Ort, ♡ für Favoriten,
  ＋ zum Hinzufügen zu einem Album.
- Neue Fotos erscheinen innerhalb einer Stunde - oder drücken Sie ⟳.

Gesichtserkennung ist nicht eingebaut; das erledigt die App **Immich** aus dem Paket-Zentrum (und vieles mehr), wenn Sie das möchten.

## Kalender & Kontakte

Ihre Kalender und Adressbücher, im Browser und synchronisiert mit Ihren Geräten. Ein Administrator installiert die App einmal
(beim Öffnen von Kalender erscheint die Schaltfläche). Danach zeigt **Geräte verbinden** in der App die Adresse an und erstellt ein
App-Passwort für Ihr Smartphone:

- **iPhone / iPad**: Einstellungen > Apps > Kalender (und Kontakte) > Accounts > Account hinzufügen > Andere > CalDAV (CardDAV).
- **Mac**: Systemeinstellungen > Internetaccounts > Anderen Account hinzufügen > CalDAV / CardDAV, Typ Manuell.
- **Android**: die kostenlose App **DAVx⁵**.
- **Thunderbird**: Neuer Kalender > Im Netzwerk, und CardDAV-Adressbuch hinzufügen.

Umzug von Google oder Outlook: Exportieren Sie dort als .ics / .vcf und verwenden Sie **Importieren** in den Einstellungen des Kalenders oder
Adressbuchs (⋯).

## Universal Search

Die Lupe oben: findet Dateien nach Namen und nach Inhalt (Text, PDF, Office-Dokumente) in den freigegebenen
Ordnern. Sie finden nur, was Sie öffnen dürfen. Der Index wird stündlich aktualisiert; ein Administrator wählt die Ordner
in den Einstellungen.

## Download Station

Links (http, https, ftp), Magnet-Links und .torrent-Dateien werden direkt in einen freigegebenen Ordner Ihrer Wahl heruntergeladen,
während Ihr Computer ausgeschaltet ist. Jeder sieht nur seine eigenen Downloads.

## Medien: Jellyfin

Paket-Zentrum > **Jellyfin**: Ihre Filme, Serien und Musik auf Fernsehern, Smartphones und im Browser, mit
Hardware-Transkodierung, wenn der Prozessor des NAS sie unterstützt.

## Paket-Zentrum

- **Synology-Pakete** von SynoCommunity (und anderen kompatiblen Quellen) - installiert und ausgeführt ganz ohne
  Synology-Software.
- **Container**: Apps mit einem Klick wie Immich, Nextcloud, Home Assistant, Vaultwarden, Paperless-ngx, Audiobookshelf, Pi-hole.
- **Synology-Alternativen**: Open-Source-Ersatz für die eigenen Apps von DSM an einem Ort.

## Container-Manager

Docker-Container und Compose-Projekte, mit ihren Protokollen und Einstellungen. Für Apps, die es nicht im Paket-Zentrum gibt.

## Virtual Machine Manager

Führen Sie Windows, Linux und andere Systeme in virtuellen Maschinen aus, mit ihrem Bildschirm im Browser. Erstellen Sie eine VM aus einem
Installationsabbild (.iso) in einem freigegebenen Ordner, oder importieren Sie eine Festplatte aus VMware, VirtualBox, Hyper-V oder Proxmox. Erstellen Sie
Snapshots vor riskanten Änderungen. Für gute Geschwindigkeit braucht der Prozessor des NAS Hardware-Virtualisierung (Intel VT-x / AMD-V, im
BIOS eingeschaltet).

## Surveillance

Zeichnen Sie IP-Kameras (RTSP/HTTP-Streams) ununterbrochen im freigegebenen Ordner `surveillance` auf, mit Livebild und
Wiedergabe. Alte Aufnahmen werden nach der von Ihnen gewählten Anzahl an Tagen entfernt.

## Active Backup for PCs

Siehe [Ihre Daten schützen](backup.md).

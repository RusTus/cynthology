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

**Personen**: Sobald ein Administrator *Gesichter erkennen* einschaltet (⚙ in Fotos), werden die Gesichter in Ihren Fotos
nach Personen gruppiert. Geben Sie Namen, führen Sie zwei Gruppen derselben Person zusammen, entfernen Sie falsche
Gesichter oder blenden Sie eine Person aus. Alles läuft auf dem NAS (beim ersten Mal werden etwa 150 MB installiert) –
kein Foto und kein Gesicht wird irgendwohin gesendet. Die Personen in Ihrem eigenen Fotos-Ordner gehören nur Ihnen;
Personen in freigegebenen Ordnern benennen Administratoren. Beim Ausschalten werden alle gefundenen Gesichter und Namen
gelöscht.

**Orte**: Fotos mit Standort (die meisten Handys speichern ihn) werden nach Ort und Land gruppiert. Der Ort wird auf dem
NAS aus einer eingebauten Liste (GeoNames) ermittelt – Ihre Standorte bleiben zu Hause.

Sie möchten auch Handy-Backup, geteilte Alben und Erinnerungen? Das erledigt die App **Immich** aus dem Paket-Zentrum.


## Git Server

Bewahren Sie Git-Repositorys auf dem NAS auf und pushen und pullen Sie sie per SSH (ein Administrator öffnet
**Git Server** im Hauptmenü).

- Haken Sie die Benutzer an, die es verwenden dürfen. Sie können pushen und pullen und SFTP nutzen, solange es
  eingeschaltet ist – sie können kein Terminal öffnen und nichts anderes ausführen. Administratoren können git
  immer mit ihren eigenen Konten verwenden.
- **Neues Repository** legt ein leeres Repository in einem freigegebenen Ordner an; dessen Berechtigungen bestimmen,
  wer es lesen und schreiben darf.
- Klonen: `git clone ssh://alice@nas/volume1/projects/website.git`
- Serverseitige Hooks laufen nicht (sonst könnte jeder mit Schreibrecht ein Programm hinterlegen, das als die nächste
  Person läuft, die pusht).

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

## Mailserver

E-Mail auf Ihrer eigenen Domain für die Benutzer des NAS (Hauptmenü > **Mailserver**, Administratoren): Postfächer
`<user>@<domain>`, Webmail, gemeinsame Kalender und Kontakte sowie ActiveSync für Telefone. Postfix, Dovecot und
SOGo von Debian, hier eingerichtet.

1. **Installieren**, dann **Einstellungen**: die Mail-Domain (z. B. `example.com`), der Name des Mailservers (z. B.
   `mail.example.com` – das Zertifikat des NAS sollte ihn abdecken), das Volume für die Postfächer und wer eines erhält.
2. **DNS-Einträge**: Tragen Sie die angezeigten A-, MX-, SPF-, DKIM- und DMARC-Einträge beim DNS-Anbieter Ihrer
   Domain ein und bitten Sie Ihren Internetanbieter um Reverse-DNS (PTR) für Ihre öffentliche Adresse. Leiten Sie
   Port 25 (Empfang) und 465/587/993 (Mail-Apps) an das NAS weiter und erlauben Sie *Mailserver* in der Firewall.
3. **Einschalten**, dann *Testnachricht senden* an eine Adresse anderswo: „DKIM: pass" und „SPF: pass" in ihren
   Details bedeuten, dass alles stimmt.

- **Passwörter:** Alle melden sich mit Benutzername und Passwort des NAS an – in der Webmail und in Mail-Apps.
- **Meine Mail** (Hauptmenü, für alle mit Postfach): eigene Adresse und Aliase, eine Webmail-Schaltfläche, die
  Einstellungen für Mail-Apps und eine Einrichtungsdatei, die Mail, Kalender und Kontakte auf iPhone, iPad oder Mac
  hinzufügt. Abwesenheitsnotiz, Weiterleitung und Filter finden sich in der Webmail unter *Einstellungen > Mail*.
- **Webmail, Kalender, Kontakte:** `https://<NAS>/SOGo` (über Web Station). Telefone: ein *Exchange*-Konto mit dem
  Namen des NAS hinzufügen. Kalender-/Kontakte-Apps: `https://<NAS>/SOGo/dav/<user>/`.
- **Mail-Apps:** IMAP Port 993 (SSL), Senden 587 (STARTTLS) oder 465 (SSL), mit Benutzername und Passwort des NAS.
- **Kein Senden über Port 25 möglich?** Viele Heimanschlüsse sperren ihn: Richten Sie unter Einstellungen ein Relay
  ein (den SMTP-Server Ihres Anbieters oder einen Dienst wie SMTP2GO, Mailgun oder Amazon SES).
- **Aliasse** (z. B. `info@`) stellen an eine oder mehrere Personen zu. Niemand kann mit der Adresse eines anderen
  senden.
- **Mail importieren** übernimmt Postfächer per IMAP von einem anderen Server (Hoster, Gmail oder Microsoft 365
  mit App-Passwort, eine Synology mit MailPlus): alle Ordner, Gelesen-/Markiert-Status und Datum. Ein erneuter Lauf
  holt nur neue Mail - einmal importieren, dann noch einmal kurz vor dem Umstellen des MX-Eintrags. Der andere Server
  braucht ein gültiges Zertifikat; Passwörter werden nur während des Imports aufbewahrt.
- Postfächer liegen in `@mail` auf dem gewählten Volume (kein freigegebener Ordner); seine Snapshots schließen sie ein.
- Domänenkonten (Active Directory) können IMAP und Mail-Apps nutzen; die Webmail ist vorerst für lokale Benutzer des
  NAS.
- **Spam & Viren:** Rspamd prüft eingehende Mail. Wahrscheinlicher Spam kommt in den *Junk*-Ordner der Person,
  eindeutiger Spam wird abgewiesen; wie streng, legen Sie unter **Spam & Viren** fest, wahlweise mit Greylisting.
  Eine Nachricht nach *Junk* verschieben (oder heraus) bringt dem Filter etwas bei. Virenprüfung von Anhängen braucht
  ClamAV (*ClamAV installieren*, etwa 1 GB RAM). Ein vor 1.21.3 installierter Mail Server zeigt dort zuerst
  *Spamfilter installieren*.

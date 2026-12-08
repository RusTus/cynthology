# Ihre Daten schützen

Denken Sie in drei Ebenen. Nutzen Sie alle drei.

## 1. Snapshots - "Rückgängig" für die letzten Tage und Wochen

**Snapshots** (Hauptmenü): ein schreibgeschütztes Abbild eines freigegebenen Ordners zu einem Zeitpunkt - in einer Sekunde erstellt, und es belegt Platz nur
für das, was sich später ändert. Schalten Sie pro Ordner einen Zeitplan ein (stündlich, täglich oder wöchentlich) und legen Sie fest, wie viele behalten werden - z. B. stündlich, die letzten 72 behalten.

- Eine einzelne Datei zurückholen: File Station > Rechtsklick > **Frühere Versionen…**, oder einen Snapshot durchsuchen.
- Einen ganzen Ordner im früheren Zustand zurückholen: Snapshots > der Snapshot > **Wiederherstellen**.
- **Unveränderliche Snapshots**: Sperren Sie neue Snapshots für N Tage. Vorher kann sie nichts löschen - kein Benutzer, kein
  Versehen eines Administrators, keine Ransomware mit einem Administratorpasswort. Nutzen Sie das für wichtige Ordner.

Snapshots liegen auf denselben Laufwerken wie Ihre Daten. Sie helfen nicht, wenn das NAS selbst verloren geht.

## 2. Sicherungen - eine Kopie an einem anderen Ort

**Sicherung** (Hauptmenü) > Erstellen: Wählen Sie freigegebene Ordner und das Ziel:

- ein **USB-Laufwerk** (einstecken; es erscheint als Ziel),
- **ein anderes Cairnstone** (dessen Backup-Tresor - **nur anfügend**, sodass ein gehacktes NAS dort seine eigenen Sicherungen nicht löschen kann),
- **ein anderer Server** über SFTP, eine **S3-kompatible Cloud** (Backblaze B2, Wasabi, AWS, MinIO) oder ein restic-REST-Server.

Sicherungen sind verschlüsselt, versioniert und übertragen nur Änderungen. Legen Sie einen Zeitplan fest und wie viele Versionen behalten werden.
**Notieren Sie sich das Sicherungspasswort** - ohne es kann niemand (auch Sie nicht) wiederherstellen.

Wiederherstellen: Sicherung > die Aufgabe > **Versionen** > Dateien oder ganze Ordner durchsuchen und wiederherstellen - in den Ordner oder
daneben. Sie können auch auf einem anderen Rechner mit dem Standardwerkzeug `restic` wiederherstellen.

Die klassische Regel: **3 Kopien, auf 2 verschiedenen Speicherarten, 1 davon an einem anderen Ort** (z. B. das NAS, ein
USB-Laufwerk zu Hause und die Cloud oder ein NAS bei Freunden).

**Cloud-Synchronisierung** (Hauptmenü) ist etwas anderes: Sie spiegelt Ordner mit Google Drive, OneDrive, Dropbox und anderen.
Auch eine Löschung wird gespiegelt - daher ist das keine Sicherung.

## 3. Active Backup for PCs - Ihre Computer

**Active Backup** (Hauptmenü) > Computer hinzufügen: Laden Sie das Einrichtungsskript für Windows, Mac oder Linux herunter und führen Sie es einmal auf
dem Computer aus. Danach sichert er täglich (nur Änderungen) auf das NAS. Der Computer kann seine alten Sicherungen nicht löschen oder ändern,
daher kann Ransomware darauf sie nicht mitreißen. Stellen Sie Dateien aus jeder Version in einen freigegebenen Ordner wieder her.

## 4. Microsoft 365 Backup – E-Mails und OneDrive Ihrer Organisation

Sichert die **Exchange-E-Mails** und **OneDrive**-Dateien aller Benutzer Ihres Microsoft 365-Mandanten in einen
freigegebenen Ordner auf dem NAS – inkrementell (nur, was sich seit dem letzten Lauf geändert hat) und nach Zeitplan
(Hauptmenü > **Microsoft 365 Backup**, Administratoren).

- **Einmal verbinden:** Registrieren Sie im Microsoft Entra Admin Center eine App mit den Anwendungsberechtigungen
  `User.Read.All`, `Mail.Read`, `Files.Read.All`, `Calendars.Read`, `Contacts.Read` und `Sites.Read.All`, erteilen Sie die Administratorzustimmung, erstellen Sie einen
  geheimen Clientschlüssel und tragen Sie Mandanten-ID, Client-ID und Schlüssel unter Einstellungen ein. Die Seite
  führt Sie durch; *Verbindung testen* prüft jede Berechtigung.
- **Ergebnis:** `<shared folder>/Microsoft 365/<user>/Mail/<folder>/… .eml` (jede Nachricht, lesbar mit
  jedem Mailprogramm) und `…/<user>/OneDrive/…` (die Dateien unverändert). Öffnen Sie sie in File Station oder im Netzwerk.
- Wählen Sie einen freigegebenen Ordner, den **nur Administratoren öffnen können** – die Sicherungen enthalten die
  E-Mails aller Benutzer.
- In Microsoft 365 gelöschte Elemente bleiben erhalten, sofern Sie das nicht ausschalten. Für frühere Versionen
  schalten Sie Snapshots für den freigegebenen Ordner ein.
- Der geheime Clientschlüssel läuft ab (Microsoft erlaubt bis zu zwei Jahre): Notieren Sie das Datum und tragen Sie
  rechtzeitig einen neuen ein.
- Alles geht direkt von Microsoft auf Ihr NAS; der Schlüssel wird nur auf dem NAS gespeichert (und in Ihren
  verschlüsselten Konfigurationssicherungen).
- **Kalender, Kontakte, SharePoint** (außer SharePoint standardmäßig an): Fügen Sie die Anwendungsberechtigungen
  `Calendars.Read`, `Contacts.Read` und für SharePoint `Sites.Read.All` hinzu. Jeder Kalender wird zu
  `…/<user>/Calendar/<calendar>.ics` und jeder Kontaktordner zu `…/<user>/Contacts/<folder>.vcf` – importierbar in
  jeden Kalender und jedes Adressbuch (eine `.json`-Datei daneben enthält alle Details). Dokumentbibliotheken landen in
  `<shared folder>/Microsoft 365/SharePoint/<site>/<library>/`; Sie können sie auf einige Websites beschränken.
- **Eigene Sicherungen der Benutzer:** Unter Einstellungen > *Eigene Sicherungen der Benutzer* können Sie jeder Person
  erlauben, in **Meine Microsoft 365-Sicherung** (Hauptmenü) ihre eigenen Mails, Dateien, Kalender und Kontakte zu
  durchsuchen und herunterzuladen – keine fremden, obwohl der freigegebene Ordner für sie geschlossen bleibt. Sie legen
  fest, wer wer ist: als Liste `NAS user = Microsoft 365 address` oder über den Benutzernamen (Teil der Adresse vor dem
  @). Die E-Mail-Adresse, die Benutzer in ihrem eigenen Profil eintragen, wird nie verwendet.
- **In Microsoft 365 wiederherstellen:** Unter Einstellungen > *In Microsoft 365 wiederherstellen* verbinden Sie eine
  zweite App-Registrierung mit Schreibrechten (Mail.ReadWrite, Files.ReadWrite.All, Calendars.ReadWrite,
  Contacts.ReadWrite) – die App der Sicherung bleibt nur lesend. Danach bringt **Wiederherstellen…** neben einem Benutzer
  Mails, OneDrive-Dateien, Kalender und Kontakte in neue Ordner namens *Restored from NAS <Datum>* zurück; nichts wird
  überschrieben, und Kalenderteilnehmer werden nicht erneut eingeladen. Wenn Sie es erlauben, können Benutzer ihre eigene
  Sicherung auch selbst über **Meine Microsoft 365-Sicherung** in ihr eigenes Konto zurückholen.

## 5. VMware Backup – virtuelle Maschinen auf ESXi und vCenter

Sichert VMs von VMware ESXi oder vCenter in einen freigegebenen Ordner auf dem NAS (Hauptmenü > **VMware Backup**,
Administratoren). In den VMs und auf den Hosts wird nichts installiert.

- **Verbinden:** Geben Sie die Adresse Ihres vCenter (oder eines einzelnen ESXi-Hosts) und ein Konto ein, das Snapshots
  erstellen, Dateien auf Datenspeichern lesen und für Wiederherstellungen VMs anlegen darf. Das eigene Zertifikat von
  ESXi ist selbstsigniert: Vergleichen Sie den angezeigten Fingerabdruck mit dem auf dem Host und bestätigen Sie ihn
  einmal – danach wird nur genau dieses Zertifikat akzeptiert.
- **So funktioniert es:** Jede VM erhält einen Snapshot (anwendungskonsistent über VMware Tools, wenn sie laufen), ihre
  Festplatten werden über das Netzwerk gelesen, und der Snapshot wird wieder entfernt. Jede Sicherung ist eine
  vollständige Kopie, aber Teile, die schon auf dem NAS liegen, werden nicht erneut gespeichert (leerer Platz gar
  nicht) – nur Änderungen belegen Platz. Mit *Nur Geändertes lesen* (Changed Block Tracking von VMware) werden ab der
  zweiten Sicherung nur die geänderten Teile der Festplatten gelesen; einmal im Monat wird alles gelesen. Legen Sie fest, wie viele Versionen pro VM bleiben; der tägliche Zeitplan
  läuft zur gewählten Stunde.
- **Sicherungsaufgaben:** Jede Aufgabe hat ihre VMs, Tage und Uhrzeit sowie ihre Aufbewahrungsregeln – die letzten N
  Sicherungen plus je eine pro Tag, Woche und Monat, so lange Sie möchten (z. B. letzte 7, wöchentlich 4, monatlich 12).
  Eine VM gehört zu einer Aufgabe. Unter Einstellungen legen Sie fest, wie viele VMs gleichzeitig gesichert werden.
- **Prüfungen:** Jeden Sonntag liest das NAS jedes gesicherte Teil erneut und vergleicht seine Prüfsumme (*Sicherungen
  prüfen* startet das sofort) und nennt die Versionen mit beschädigten oder fehlenden Teilen. *Starttest* startet die
  neueste Sicherung jeder VM per Sofortwiederherstellung ohne Netzwerk, wartet, bis sie läuft (VMware Tools antworten),
  behält ein Bildschirmfoto als Nachweis und entfernt sie wieder – auf Wunsch auch nach jedem Lauf einer Aufgabe.
- **Wiederherstellen:** *Wiederherstellen* legt eine Version als **neue** VM neben dem Original auf einem Datenspeicher
  ab, mit neuer Identität und neuen Netzwerkkarten-Adressen. Unter *Versionen* können Sie auch jede Datei
  herunterladen – die `-flat.vmdk` einer Festplatte ist das rohe Festplatten-Image.
  Sie kann auch **über die ursprüngliche VM** gehen (diese wird ausgeschaltet und umbenannt aufbewahrt, …-before-restore-
  <Datum>; die wiederhergestellte VM erhält ihren Namen und ihre Identität) oder nur **eine Festplatte** betreffen, die
  auf einen Datenspeicher zurückkommt und an eine VM Ihrer Wahl angehängt wird.
- **Sofortwiederherstellung:** *Versionen > Sofortwiederherstellung* startet die VM in Sekunden direkt aus der
  Sicherung: Das NAS stellt diese Version dem gewählten ESXi-Host per NFS als temporären Datenspeicher bereit (die
  Sicherung selbst wird nicht verändert), und die VM wird dort registriert und gestartet – mit getrenntem Netzwerk,
  sofern Sie nichts anderes wählen. Mit *Auf Datenspeicher verschieben* wechselt sie im laufenden Betrieb auf Ihren
  eigenen Speicher (Storage vMotion, benötigt vCenter), *Beenden* entfernt sie. Ist die Firewall des NAS
  eingeschaltet, erlauben Sie NFS für den Host.
- **Einzelne Dateien:** *Versionen > Dateien durchsuchen* öffnet eine Festplatte der VM schreibgeschützt im Reiter
  *Dateien* – Partitionen, LVM in der VM, ext2/3/4, XFS, NTFS, FAT und btrfs –, um Dateien oder ganze Ordner
  herunterzuladen. Sie wird geschlossen, wenn Sie fertig sind, oder nach 30 Minuten ohne Nutzung.
- Eigene Snapshots einer VM werden so gesichert, wie sie sind; eine Wiederherstellung führt sie zu einer Festplatte
  zusammen, und Thin-Festplatten kommen als Thin zurück.
- **Noch nicht:** vSAN- und vVols-Datenspeicher.
- Wählen Sie einen freigegebenen Ordner, den **nur Administratoren öffnen können**: Die Sicherungen enthalten die
  Festplatten der VMs.
- **Externe Kopie:** *Übersicht > Externe Kopie > Externe Kopie einrichten* legt einen Sicherungsauftrag (Abschnitt 2)
  an, dessen Quelle der VMware-Sicherungsordner ist: auf ein USB-Laufwerk, ein anderes NAS, einen Backup Vault oder
  S3-Speicher – mit eigenem Passwort verschlüsselt, und nach der ersten Kopie werden nur neue Teile übertragen. Er kann
  direkt nach jeder VMware-Sicherung laufen. Geht dieses NAS verloren, richten Sie denselben Auftrag auf dem neuen ein
  und holen mit *Zurückholen…* die Version einer VM zurück (nur die fehlenden Teile); sie ist dann wie gewohnt in den
  Sicherungen und bleibt mindestens 14 Tage erhalten.
- **Verschlüsselung:** *Einstellungen > Verschlüsselung* verschlüsselt die VM-Sicherungen mit einem Passwort
  (AES-256-GCM, Teile und Manifeste; vorhandene Sicherungen werden im Hintergrund verschlüsselt). Dieses NAS bewahrt den
  Schlüssel auf, damit Sicherungen von selbst laufen; auf einem anderen NAS – nach einem Ausfall, aus einer externen
  Kopie – öffnet sie das Passwort (*Entsperren*). Ohne es lassen sie sich nirgends sonst öffnen: Bewahren Sie es
  außerhalb dieses NAS auf. Auch die Konfigurationssicherung enthält den Schlüssel.

## 6. Proxmox Backup Server – für Proxmox-VE-Hosts

Proxmox-VE-Hosts sichern ihre VMs und Container auf dem NAS (Hauptmenü > **Proxmox Backup Server**, Administratoren):
inkrementell und dedupliziert, wiederhergestellt aus Proxmox (ganze VMs, einzelne Dateien oder live). Es ist der
Open-Source-Proxmox-Backup-Server von Proxmox selbst, der in einem Container auf dem NAS läuft und aus dem Proxmox-
Repository erstellt wird (sein Signaturschlüssel wird geprüft); die Sicherungen liegen in einem freigegebenen Ordner.

- **Einrichten:** Einstellungen – wählen Sie einen freigegebenen Ordner, den nur Administratoren öffnen können, dann
  *Einrichten* (einige Minuten).
- **Proxmox VE verbinden:** *Token für einen Proxmox-VE-Host erstellen* zeigt, was unter Rechenzentrum > Storage >
  Hinzufügen > Proxmox Backup Server einzugeben ist (Server, Benutzername, Passwort, Datenspeicher, Fingerabdruck).
  Dann sichern Sie wie gewohnt aus Proxmox.
- **Aufräumen:** Die Aufbewahrungsregeln dünnen alte Sicherungen täglich aus; die Speicherbereinigung gibt ihren
  Platz frei; die Sicherungen werden wöchentlich geprüft.
- Die eigene Weboberfläche von Proxmox Backup Server (Port 8007) ist für alles Weitere da – setzen Sie unter
  Einstellungen ein Passwort für admin@pbs. Erlauben Sie Port 8007 in der Firewall, wenn sie eingeschaltet ist.

## Die Konfigurationssicherung

**Systemsteuerung > Aktualisieren & Wiederherstellen > Konfigurationssicherung**: eine Datei mit Ihren Einstellungen - Benutzer, Gruppen, freigegebene
Ordner und ihre Berechtigungen, Einstellungen der Apps (nicht Ihre Dateien). Laden Sie nach größeren Änderungen eine herunter und bewahren Sie sie außerhalb
des NAS auf. Falls die Systemfestplatte einmal ausfällt: Installieren Sie Cairnstone erneut auf einer neuen Festplatte, importieren Sie den Speicherpool, stellen Sie diese
Datei wieder her - und alles ist wie vorher.

## Wenn die Systemfestplatte ausfällt

Ihre Daten liegen auf den Datenlaufwerken, nicht auf der Systemfestplatte. Installieren Sie Debian und Cairnstone auf einer neuen Systemfestplatte, dann
**Speicher-Manager > Importieren** für den vorhandenen Pool (es wird nichts gelöscht), und stellen Sie die Konfigurationssicherung wieder her.

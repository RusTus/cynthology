# Ihre Dateien überall

## Im Browser: File Station

Laden Sie Dateien hoch, indem Sie sie ins Fenster ziehen. Herunterladen (mehrere Elemente kommen als eine .zip-Datei), kopieren, verschieben, umbenennen,
komprimieren und entpacken. Doppelklicken Sie auf ein Foto, Video, PDF oder eine Textdatei, um es anzusehen. Mit Rechtsklick (oder langem Tippen auf dem
Smartphone) erreichen Sie alles andere, auch **Frühere Versionen…** und **Link teilen…**.

## Office-Dokumente

Doppelklicken Sie auf eine Word-, Excel- oder PowerPoint-Datei (oder OpenDocument), um sie in einem neuen
Browser-Tab zu bearbeiten - auch zu mehreren gleichzeitig. Die Änderungen werden im freigegebenen Ordner
gespeichert, wenn der Letzte sie schließt. Hat jemand die Datei in der Zwischenzeit auf anderem Weg geändert,
wird Ihre Fassung als Kopie daneben gespeichert. Ältere Formate (.doc, .xls, .ppt) und Ordner, die Sie nur
lesen dürfen, öffnen sich schreibgeschützt. Ein Administrator schaltet das einmal ein: File Station >
Einstellungen > **Office-Dokumente…** (installiert ONLYOFFICE Docs; der Editor nutzt Port 5002).

## Unter Windows

Datei-Explorer > Adressleiste: `\\<your-nas>` (oder `\\192.168.1.20`). Melden Sie sich mit Ihrem NAS-Benutzernamen und Passwort an und
setzen Sie den Haken bei "Anmeldedaten speichern". Um einen Ordner als Laufwerksbuchstaben zu behalten: Rechtsklick darauf > **Netzlaufwerk verbinden**.

## Auf einem Mac

Finder > Gehe zu > Mit Server verbinden (⌘K): `smb://<your-nas>`. Das NAS erscheint auch unter **Netzwerk** in der
Finder-Seitenleiste. Für **Time Machine** schaltet ein Administrator die Funktion in Systemsteuerung > Dateidienste ein; das NAS erscheint dann
in Systemeinstellungen > Allgemein > Time Machine.

## Unter Linux

Dateimanager: `smb://<your-nas>/` - oder NFS, SFTP und rsync (Systemsteuerung > Dateidienste).

## Auf Smartphones und Tablets

Installieren Sie die kostenlose **Nextcloud**-App (iPhone, Android) und geben Sie `https://<your-nas>:5001` als Serveradresse ein. Sie
melden sich im Browser an; die App erhält dann ein eigenes **App-Passwort** (Sie können es unter Persönlich > Sicherheit widerrufen).
Die App kann **Ihre Kamerafotos automatisch hochladen** - wählen Sie Ihren Ordner `home/Photos`, dann erscheinen die Bilder
in Fotos.

Die Nextcloud-Desktop-App (Windows, Mac, Linux) funktioniert genauso und hält einen Ordner synchron.

Weitere Möglichkeiten: WebDAV (jede WebDAV-App, Ports 5005/5006) und die Weboberfläche selbst, die auch auf Smartphones funktioniert.

## Von unterwegs

Am sichersten ist der **VPN Server** (Systemsteuerung): Fügen Sie ein Gerät hinzu, scannen Sie seinen QR-Code mit der WireGuard-App, und
Ihr Smartphone oder Laptop ist "zu Hause", wo immer es gerade ist. Portweiterleitungen am Router zum NAS funktionieren auch, aber dann
ist das NAS für das gesamte Internet erreichbar - siehe die [Sicherheits-Checkliste](security.md).

## Freigabelinks

File Station > Rechtsklick > **Link teilen…**: ein Link für Personen ohne Konto. Optional: Passwort, Ablaufdatum,
maximale Anzahl an Downloads. Alle Ihre Links: File Station > Geteilte Links.
Ein Administrator kann jeden Link sehen und widerrufen.

## Versehentlich etwas gelöscht?

1. **Papierkorb**: der Ordner `#recycle` des freigegebenen Ordners (in File Station sichtbar, wenn der Papierkorb eingeschaltet ist). Verschieben Sie die Datei zurück.
2. **Frühere Versionen**: Rechtsklick auf die Datei oder den Ordner > Frühere Versionen… - jeder Snapshot und jede Sicherung, die sie enthält,
   mit einer Schaltfläche Wiederherstellen (wird neben der aktuellen Datei wiederhergestellt, nie darüber).
3. Windows-Benutzer können für Dateien auf dem NAS auch **Eigenschaften > Vorgängerversionen** verwenden.

Snapshots gibt es nur, wenn sie für diesen Ordner eingeschaltet sind: siehe [Ihre Daten schützen](backup.md).

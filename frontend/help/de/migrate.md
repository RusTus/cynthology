# Umzug von einer Synology

Der **Migrationsassistent** (Hauptmenü) holt freigegebene Ordner, Benutzer, Gruppen und Home-Ordner von einer Synology
(oder einem anderen NAS). Er liest nur vom alten NAS - dort wird nichts verändert - Sie können es also weiter nutzen, bis
alles angekommen ist.

## Bevor Sie beginnen

Auf der Synology:

1. **Systemsteuerung > Terminal & SNMP > SSH-Dienst aktivieren** (Sie können ihn danach wieder ausschalten).
2. Verwenden Sie ein Konto der Gruppe **administrators**.
3. Falls der Kopiervorgang später Dateien meldet, die er nicht lesen konnte: **Systemsteuerung > Dateidienste > rsync > rsync-Dienst aktivieren**.

Auf Cynthology: Erstellen Sie zuerst den Speicherpool und schalten Sie den **Benutzer-Home-Dienst** ein (Systemsteuerung > Benutzer &
Gruppen), wenn Home-Ordner mitkommen sollen.

## Schritt für Schritt

1. **Verbinden**: die Adresse der Synology, SSH-Port (22), Benutzername und Passwort des Administrators.
2. **Fingerabdruck prüfen**: Der Assistent zeigt den Fingerabdruck des SSH-Schlüssels der Synology. Um sicherzugehen, dass Sie mit
   Ihrem eigenen NAS verbunden sind (und niemand dazwischen sitzt), melden Sie sich einmal per SSH von einem vertrauenswürdigen Computer an - `ssh admin@<synology>`
   zeigt beim ersten Mal denselben Fingerabdruck. Fahren Sie nur fort, wenn er übereinstimmt.
3. **Auswählen**: die freigegebenen Ordner (Sie können sie umbenennen), die Benutzer und Gruppen, und ob Home-Ordner mitkommen.
   Legen Sie für jeden Ordner fest, wer ihn hier nutzen darf:
   - *Jeder Benutzer darf lesen und schreiben*,
   - *Nur Administratoren* (Berechtigungen später festlegen), oder
   - *Wie auf dem alten NAS* - klicken Sie zuerst auf **Berechtigungen aus DSM lesen**; der Assistent meldet sich auf die gleiche Weise bei DSM (Port 5001) an,
     nachdem Sie den Fingerabdruck des DSM-Zertifikats bestätigt haben (Ihr Browser zeigt ihn beim Schloss an, wenn Sie DSM öffnen).
4. **Starten**. Benutzer und Ordner werden sofort angelegt; das Kopieren läuft im Hintergrund - Sie können das Fenster schließen.
   **Neue Passwörter**: Passwörter lassen sich nicht übernehmen (DSM speichert sie nur in unlesbarer Form), daher erhält jeder neue Benutzer ein
   neues Passwort, das einmal angezeigt wird. Laden Sie die Liste herunter und geben Sie die Passwörter weiter; jeder kann seines unter Persönlich ändern.

## Umstellen

1. Während alle weiter mit dem alten NAS arbeiten, lassen Sie die erste Kopie fertig werden (bei vielen Terabyte kann das Stunden dauern).
2. Wenn Sie umstellen möchten: Bitten Sie alle, das alte NAS nicht mehr zu nutzen, und klicken Sie dann auf **Änderungen kopieren**. Nur neue
   und geänderte Dateien werden kopiert, daher geht das schnell. Setzen Sie den Haken bei *Auch hier löschen, was auf dem alten NAS gelöscht wurde*, wenn
   inzwischen aufgeräumt wurde.
3. Richten Sie Computer, Smartphones und Sicherungen auf das neue NAS aus. Lassen Sie das alte für einige Wochen unverändert, für alle Fälle.

## Was mitkommt und was nicht

| Kommt mit | Kommt nicht mit |
|---|---|
| Dateien und Ordner, Datumsangaben, Besitzer (nach Benutzername) | Passwörter (es werden neue erstellt) |
| Benutzer mit vollständigem Namen, Gruppen und Mitglieder | Eigene Datenbanken der Synology-Apps (Photos-Alben, Drive-Verlauf, Calendar) - exportieren Sie diese zuerst in DSM |
| Home-Ordner | Snapshots und der Inhalt des Papierkorbs |
| Berechtigungen (optional, über DSM) | Synology-Metadatenordner (`@eaDir`, `#recycle`) und setuid-Bits, mit Absicht |

Synology Calendar: Exportieren Sie jeden Kalender in DSM als .ics und importieren Sie ihn hier in Kalender. Alben von Synology Photos: Die
Fotos kommen mit ihren Ordnern; Alben müssen neu angelegt werden.

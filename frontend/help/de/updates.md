# Updates und Zurückkehren

## Aktualisieren

**Systemsteuerung > Aktualisieren & Wiederherstellen**: zeigt die installierte Version und ob es eine neuere gibt, mit den Änderungen.
**Jetzt aktualisieren** installiert sie; die Weboberfläche startet neu, und Sie melden sich nach einer Minute wieder an.

- Schalten Sie **automatische Updates** ein: täglich oder wöchentlich, zu einer Zeit, in der niemand das NAS nutzt (es wartet, solange eine Sicherung,
  ein Neuaufbau oder ein Scan läuft). Setzen Sie den Haken bei *Auch Debians Systemupdates installieren*, damit auch das darunterliegende Betriebssystem
  aktuell bleibt - empfohlen; der Sicherheitsberater warnt, wenn Debian-Sicherheitsupdates warten.
- Jedes Update ist **signiert**; das NAS lehnt ein Update ohne Signatur ab.

Ihre Dateien und Einstellungen bleiben erhalten. Apps aus dem Paket-Zentrum werden getrennt aktualisiert: Paket-Zentrum > Installiert > **Alle aktualisieren**,
oder jede Nacht von selbst, wenn Sie in Paket-Zentrum > Einstellungen die **Automatische Aktualisierung** einschalten.

## Wenn ein Update schiefgeht

Vor jedem Update speichert das NAS einen **Wiederherstellungspunkt** des Systems (nicht Ihrer Dateien).

- **Automatisch**: Wenn die Weboberfläche nach einem Update nicht wieder erreichbar ist, kehrt das NAS von selbst zum Wiederherstellungspunkt
  zurück und informiert Sie.
- **Manuell**: Systemsteuerung > Aktualisieren & Wiederherstellen > **Zu einer früheren Version zurückkehren**. Oder, wenn Sie die Weboberfläche
  nicht erreichen, an der Konsole des NAS: `sudo /usr/lib/cynthology/rollback list`, dann
  `sudo /usr/lib/cynthology/rollback restore <point>`.

Die zwei neuesten Wiederherstellungspunkte werden behalten.

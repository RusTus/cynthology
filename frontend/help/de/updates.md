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

## Update-Kanal: stabil oder ein Entwicklungs-Branch

**Stabile Versionen** sind Standard und empfohlen: Jede Version ist mit dem Cynthology-Release-Schlüssel signiert,
und die Signatur wird vor jeder Installation geprüft.

Zum Testen kann ein Administrator stattdessen einem **Entwicklungs-Branch** des Repositorys RusTus/cynthology folgen
(Systemsteuerung > Update & Wiederherstellung > *Update-Kanal*). Die Liste der Branches kommt live von GitHub.

- Entwicklungs-Builds sind **experimentell und nicht signiert**. Sie werden per HTTPS direkt von GitHub geladen und
  geprüft, dass es genau der angezeigte Commit ist – mehr bürgt nicht dafür. Die Update-Seite kennzeichnet sie deutlich.
- Updates auf einem Branch werden am **Commit** erkannt: Ein neuer Commit ist ein Update, auch bei gleicher
  Versionsnummer. Der installierte Build zeigt Branch und Commit (z. B. `1.6.0-dev.6a2b93a`).
- Der gewählte Kanal bleibt über Updates, Wiederherstellungen und Neustarts erhalten. Installiert wird erst, wenn Sie
  *Entwicklungs-Build installieren* drücken (oder `sudo cynthology update` ausführen).
- Ein Wechsel behält Einstellungen, Pakete, Speicherpools und Daten. Vor jedem Update wird ein Wiederherstellungspunkt
  gespeichert, und ein Build, der nicht startet, wird von selbst rückgängig gemacht – wie bei Versionen.
- Zurück zu stabil: *Stabile Versionen* wählen und Update drücken.
- Automatische Updates installieren nur signierte Versionen: Solange Sie einem Branch folgen, pausieren sie, und
  Entwicklungs-Builds installieren Sie selbst.

Auf der Befehlszeile:

```
cynthology channel                      # what's installed, the channel, and whether there's an update
cynthology channel branches             # the branches on GitHub
sudo cynthology channel branch main     # follow a development branch
sudo cynthology channel stable          # back to stable signed releases
sudo cynthology update                  # install the newest build of the channel
```

Ein Branch, der vor den Update-Kanälen entstand, zeigt die Kanalwahl auf seiner Update-Seite nicht. Die Befehle oben
funktionieren dort trotzdem (auch `sudo cynthology-channel stable` und `sudo cynthology-channel update`), der Weg zurück
zu stabil ist also immer offen.

# Fehlerbehebung

## Ich finde das NAS nicht im Netzwerk

- Die Adresse wird nach dem Start auf der Konsole des NAS (Bildschirm) angezeigt und in der Geräteliste Ihres Routers.
- Windows: `\\<name>` braucht eingeschaltete Netzwerkerkennung; verwenden Sie stattdessen die IP-Adresse (`\\192.168.1.20`).
- Wenn Sie nach dem Ändern der Netzwerkeinstellungen die Verbindung verlieren: Das NAS kehrt von selbst zu den vorherigen Einstellungen zurück,
  wenn Ihr Browser es nicht innerhalb von 180 Sekunden wieder erreicht.

## Der Browser warnt vor dem Zertifikat

Das NAS verwendet ein eigenes Zertifikat, bis Sie ein vertrauenswürdiges einrichten: Systemsteuerung > Sicherheit (Let's Encrypt braucht einen
Namen, der aus dem Internet auf Ihr NAS zeigt). In Ihrem Heimnetz ist es in Ordnung, die Warnung
einmal zu akzeptieren.

## Ich habe mein Passwort vergessen

- Ein anderer Administrator kann ein neues festlegen: Systemsteuerung > Benutzer & Gruppen.
- Wenn Sie der einzige Administrator sind: Melden Sie sich an der Konsole des NAS (Bildschirm und Tastatur, oder die Konsole der VM)
  mit einem beliebigen Benutzer mit sudo-Rechten an und führen Sie `sudo passwd <your-user>` und `sudo smbpasswd <your-user>` aus.
- Wenn sich niemand an der Konsole anmelden kann: Starten Sie neu, drücken Sie im Bootmenü **e**, fügen Sie `init=/bin/bash` am Ende
  der Zeile an, die mit `linux` beginnt, drücken Sie **Ctrl+X**, dann:
  ```
  mount -o remount,rw /
  passwd <your-user>
  exec /sbin/reboot -f
  ```

## Gerät für die Anmeldung in zwei Schritten verloren

Verwenden Sie einen der Backup-Codes, die Sie beim Einschalten gespeichert haben. Andernfalls kann ein anderer Administrator für Ihr Konto
**2-Schritt zurücksetzen** wählen (Systemsteuerung > Benutzer & Gruppen). Wenn Sie der einzige Administrator sind, an der Konsole
des NAS:
```
sudo python3 -c "import json,sys; p='/var/lib/cairnstone/2fa.json'; d=json.load(open(p)); d.pop(sys.argv[1], None); json.dump(d, open(p,'w'))" <your-user>
```

## Ein freigegebener Ordner ist "gesperrt"

Er ist verschlüsselt und wurde nach einem Neustart nicht entsperrt: Systemsteuerung > Freigegebene Ordner > Entsperren, mit seinem Passwort oder
Wiederherstellungsschlüssel. Wählen Sie dort *Beim Start des NAS automatisch entsperren*, wenn das NAS an einem sicheren Ort steht.

## "Die Systemfestplatte ist voll"

Die Bootfestplatte enthält Debian, die Einstellungen und Protokolle - und, bis Sie sie verschieben, die Images und Container von Docker.
Wenn sie voll ist, funktionieren Datenbanken, der Virenschutz und Updates nicht mehr. Cairnstone warnt bei 90% und räumt von selbst auf, was
gefahrlos entfernt werden kann (heruntergeladene Update-Dateien, alte Protokolle). Den meisten Platz belegt meist Docker:
**Container-Manager > Einstellungen > Docker-Daten verschieben** kopiert Images, Container und ihre Daten auf einen Speicherpool (Container
pausieren während des Kopierens und starten danach wieder).

## Etwas anderes

- **Log Center** (Hauptmenü): Anmeldungen, Dateiänderungen, Warnungen und die eigenen Protokolle des Systems.
- **Ressourcen-Monitor**: was Prozessor, Arbeitsspeicher, Netzwerk und Festplatten belegt.
- **Info-Center** (Systemsteuerung): Version, Hardware, Adressen.
- Melden Sie Probleme unter <https://github.com/RusTus/cynthology/issues> - mit der Version und dem, was Log Center anzeigt.

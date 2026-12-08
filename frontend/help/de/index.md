# Cairnstone-Benutzerhandbuch

Cairnstone macht aus einem PC oder einer virtuellen Maschine mit Debian 13 ein NAS, das ähnlich aussieht und funktioniert wie eine Synology:
freigegebene Ordner, Benutzer, Sicherungen, Fotos, Kalender, Apps - in Ihrem Browser unter `https://<your-nas>:5001`.

Dieses Handbuch richtet sich an alle, die das NAS einrichten und nutzen. Sie finden es auch in Cairnstone selbst: **Hauptmenü > Hilfe**.

1. [Erste Schritte](getting-started.md) - Installation, Anmeldung, der erste Speicherpool, freigegebene Ordner und Benutzer
2. [Ihre Dateien überall](files.md) - File Station, Windows und Mac, Smartphones, Freigabelinks, der Papierkorb und frühere Versionen
3. [Apps](apps.md) - Fotos, Kalender & Kontakte, Universal Search, Download Station, Medien, Paket-Zentrum, Container, virtuelle Maschinen, Kameras
4. [Umzug von einer Synology](migrate.md) - der Migrationsassistent, Schritt für Schritt
5. [Ihre Daten schützen](backup.md) - Snapshots, Sicherungen, Active Backup for PCs, die Konfigurationssicherung, Wiederherstellen
6. [Wenn ein Laufwerk ausfällt](drives.md) - was Sie sehen, ein Laufwerk ersetzen, größere Laufwerke
7. [Updates und Zurückkehren](updates.md) - Updates, automatisches Zurücksetzen, manuell zurückkehren
8. [Sicherheits-Checkliste](security.md) - Anmeldung in zwei Schritten, Passkeys, Sicherheitsberater, Zugriff von außen
9. [Fehlerbehebung](troubleshooting.md) - NAS nicht gefunden, Passwort vergessen und andere häufige Probleme

**Die drei wichtigsten Regeln**

- **RAID ist keine Sicherung.** Es hält das NAS am Laufen, wenn ein Laufwerk ausfällt. Es hilft nicht, wenn Dateien gelöscht,
  von Ransomware verschlüsselt werden oder das NAS gestohlen wird oder abbrennt. Bewahren Sie mindestens eine Sicherung an einem anderen Ort auf (Kapitel 5).
- **Richten Sie Benachrichtigungen ein** (Systemsteuerung > Benachrichtigungen), damit Sie von einem ausfallenden Laufwerk noch am selben Tag erfahren.
- **Notieren Sie sich** die Wiederherstellungsschlüssel verschlüsselter freigegebener Ordner und die Passwörter Ihrer Sicherungen - an einem anderen Ort als auf dem NAS.

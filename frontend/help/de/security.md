# Sicherheits-Checkliste

Beginnen Sie mit **Systemsteuerung > Sicherheitsberater**: Er prüft rund zwanzig Dinge und bietet für die meisten eine Schaltfläche **Beheben**.
Er läuft jeden Tag und informiert Sie über neue Funde.

## Konten

- **Anmeldung in zwei Schritten** für jeden Administrator: Persönlich > Sicherheit > Bestätigung in zwei Schritten (jede Authenticator-App).
- Noch besser: **Passkeys / Sicherheitsschlüssel** (Face ID, Windows Hello, ein YubiKey) - Persönlich > Sicherheit.
- Ein Konto pro Person; teilen Sie das Administratorkonto nicht. Geben Sie Administratorrechte nur denen, die sie brauchen.
- Apps und Geräte (Smartphones, Nextcloud-App, Kalender) verwenden **App-Passwörter** - widerrufen Sie eines, wenn ein Gerät verloren geht.

## Zugriff von außen

- Nutzen Sie lieber den **VPN Server** (Systemsteuerung), als Ports am Router zu öffnen. Ein VPN macht einen kleinen, gut getesteten
  Dienst erreichbar; eine Portweiterleitung macht die Weboberfläche für jeden Scanner im Internet erreichbar.
- Keine öffentliche Adresse vom Anbieter, oder Sie möchten den Router nicht anfassen: **Tailscale** (Systemsteuerung >
  Externer Zugriff). Installieren Sie die Tailscale-App auf Telefon und Laptop; sie erreichen das NAS von überall,
  am Router wird nichts geöffnet.
- Wenn Sie doch Ports weiterleiten: nur 5001 (HTTPS), niemals 5000, 22 (SSH) oder 445 (SMB). Verwenden Sie ein vertrauenswürdiges Zertifikat
  (Systemsteuerung > Sicherheit > Let's Encrypt) und einen DDNS-Namen (Systemsteuerung > Externer Zugriff).
- **Firewall** (Systemsteuerung): Beschränken Sie Dienste auf Ihr Heimnetz; ihre **Automatische Blockierung** sperrt Adressen nach
  wiederholten fehlgeschlagenen Anmeldungen.
- **Anwendungsberechtigungen**: Beschränken Sie Apps auf bestimmte Benutzer oder auf Ihr Heimnetz.

## Ransomware

- **Unveränderliche Snapshots** für wichtige Ordner: Nichts kann sie vor ihrem Ablauf löschen.
- Eine Sicherung in den **Backup-Tresor** eines anderen Cairnstone (nur anfügend) oder auf ein USB-Laufwerk, das Sie danach abziehen.
- **Virenschutz** (Hauptmenü) durchsucht freigegebene Ordner nach Zeitplan.

## Verschlüsselte freigegebene Ordner

Systemsteuerung > Freigegebene Ordner: Legen Sie einen Ordner verschlüsselt an, oder wählen Sie bei einem
bestehenden **Verschlüsseln…** (die Dateien werden in verschlüsselten Speicher kopiert; der Ordner ist so lange
nicht erreichbar, und seine Snapshots werden gelöscht, weil sie die Dateien unverschlüsselt enthalten). Bewahren
Sie den Wiederherstellungsschlüssel sicher auf - ohne ihn oder das Passwort kann niemand die Dateien lesen.
Wenn Sie das Entsperren beim Start wählen, liegt der Schlüssel auf dem NAS: Das schützt vor einem gestohlenen
Laufwerk, nicht vor einem gestohlenen NAS.

Um einen Ordner unauffällig zu halten: Berechtigungen > **Diesen freigegebenen Ordner in der „Netzwerkumgebung“
ausblenden** (er öffnet sich weiterhin unter `\\NAS\name` für Berechtigte) und **Unterordner und Dateien vor
Benutzern ohne Berechtigung ausblenden**.

## Auf dem neuesten Stand bleiben

Schalten Sie automatische Updates ein, auch die von Debian (Systemsteuerung > Aktualisieren & Wiederherstellen). Entfernen Sie Apps und Container, die Sie nicht mehr nutzen.

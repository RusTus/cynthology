# Erste Schritte

## 1. Installieren

Cairnstone wird auf einem einfachen Debian 13 installiert: zuerst Debian, dann ein Befehl. Die ausführliche Anleitung
mit allen Bildschirmen (auch für VMware, Proxmox und VirtualBox) finden Sie in
[INSTALL.md](https://github.com/RusTus/cynthology/blob/main/INSTALL.md). Kurz gesagt:

1. Installieren Sie Debian 13 (amd64, "netinst") auf einer kleinen Systemfestplatte. Lassen Sie das root-Passwort **leer** - Ihr eigener Benutzer
   wird dann Administrator. Entfernen Sie den Haken bei allen Desktop-Umgebungen; wählen Sie nur **SSH server** und **standard system utilities**.
2. Melden Sie sich bei Debian an und führen Sie aus:
   ```
   wget -qO- https://raw.githubusercontent.com/RusTus/cynthology/main/get.sh | sudo bash
   ```
3. Am Ende wird die Adresse der Weboberfläche angezeigt, z. B. `https://192.168.1.20:5001`.

Ihre **Datenlaufwerke** bleiben unberührt, bis Sie darauf einen Speicherpool erstellen.

## 2. Anmelden

Öffnen Sie die Adresse in einem Browser. Das NAS startet mit einem eigenen Zertifikat, daher warnt der Browser einmal - akzeptieren Sie es
(später können Sie ein kostenloses vertrauenswürdiges Zertifikat einrichten: Systemsteuerung > Sicherheit > Let's Encrypt). Melden Sie sich mit dem Debian-Benutzer
und dem Passwort an, die Sie bei der Installation angelegt haben.

Beim ersten Mal fragt ein kurzer **Einrichtungsassistent** nach dem Servernamen, der Zeitzone, HTTPS und dem ersten Speicherpool.

## 3. Einen Speicherpool erstellen

**Speicher-Manager > Erstellen**: Wählen Sie die Datenlaufwerke und wie sie sich gegenseitig schützen:

| Auswahl | Laufwerke | Darf verlieren | Hinweise |
|---|---|---|---|
| SHR (empfohlen) | 1 oder mehr | 1 Laufwerk (ab 2 Laufwerken) | Nutzt gemischte Laufwerksgrößen gut; wächst, wenn Sie Laufwerke hinzufügen oder ersetzen |
| SHR-2 | 4 oder mehr | 2 Laufwerke | Für viele oder große Laufwerke |
| RAID 1 / 5 / 6 / 10 | 2 / 3 / 4 / 4 | 1 / 1 / 2 / 1 pro Spiegel | Klassische Anordnungen |
| Basic | 1 | 0 | Kein Schutz - nur für unwichtige Daten |

Die ausgewählten Laufwerke werden **gelöscht**. Der Aufbau des Pools dauert einen Moment; Sie können ihn sofort nutzen, während er
im Hintergrund fertig wird ("optimizing").

## 4. Freigegebene Ordner

**Systemsteuerung > Freigegebene Ordner > Erstellen**. Ein freigegebener Ordner ist das, was Sie in File Station und als Netzlaufwerk
auf Ihren Computern sehen. Für jeden Ordner legen Sie fest:

- **Wer lesen und wer schreiben darf** (Benutzer und Gruppen). Administratoren dürfen immer alles.
- **Papierkorb**: Gelöschte Dateien landen zuerst in `#recycle` im Ordner.
- **Größenlimit**, **Verschlüsselung** (braucht ein Passwort; **notieren Sie sich den Wiederherstellungsschlüssel**), NFS für Linux-Computer.

Snapshots und Sicherungen funktionieren pro freigegebenem Ordner - daher ist es hilfreich, Zusammengehöriges (Fotos, Dokumente,
die Musik der Familie) in einem eigenen Ordner aufzubewahren.

## 5. Benutzer und Gruppen

**Systemsteuerung > Benutzer & Gruppen**: ein Konto pro Person. Schalten Sie dort den **Benutzer-Home-Dienst** ein, damit
jeder einen privaten `home`-Ordner erhält (dort liegen auch seine Fotos).

- **Anwendungsberechtigungen** (Systemsteuerung) legt fest, wer File Station, Download Station, Fotos,
  Kalender & Kontakte und die Dateidienste nutzen darf - auf Wunsch auch nur aus Ihrem eigenen Netzwerk.
- Jede Person kann in **Persönlich** (ihr Name, oben rechts) ihr Passwort ändern sowie die Anmeldung in zwei Schritten und Passkeys einschalten.

## 6. Wie geht es weiter?

- Verbinden Sie Ihre Computer und Smartphones: [Ihre Dateien überall](files.md).
- Richten Sie **noch heute** eine Sicherung ein: [Ihre Daten schützen](backup.md).
- Schalten Sie Benachrichtigungen ein: Systemsteuerung > Benachrichtigungen (E-Mail, Push über ntfy, Telegram, Webhook, SMS).

# Wenn ein Laufwerk ausfällt

Laufwerke nutzen sich ab - alle paar Jahre fällt eines aus. Mit SHR, RAID 1, 5, 6 oder 10 arbeitet das NAS weiter, wenn ein Laufwerk
(SHR-2 / RAID 6: zwei Laufwerke) ausfällt. Wichtig ist, es bald zu ersetzen.

## Was Sie sehen

- Eine **Benachrichtigung** (wenn unter Systemsteuerung > Benachrichtigungen eingerichtet), und **Systemzustand** auf dem Desktop wird rot.
- **Speicher-Manager**: Der Pool zeigt **degraded**; das Laufwerk ist als **Fehlgeschlagen** markiert oder fehlt. Laufwerke, die
  Probleme melden (defekte Sektoren, zu heiß), werden unter Laufwerke markiert, bevor sie ausfallen - ersetzen Sie auch diese.

Starten Sie nicht immer wieder neu, und ziehen Sie keine anderen Laufwerke heraus. Stellen Sie nach Möglichkeit sicher, dass Ihre Sicherung aktuell ist.

## Das Laufwerk ersetzen

1. **Laufwerk finden**: Speicher-Manager > Laufwerke zeigt die Seriennummer jedes Laufwerks - sie steht auf seinem Etikett. Notieren Sie sie.
2. Fahren Sie das NAS herunter (Hauptmenü > Herunterfahren), außer Ihr Gehäuse unterstützt Hot-Swap. Tauschen Sie das Laufwerk gegen eines, das mindestens
   genauso groß ist, und starten Sie das NAS wieder.
3. **Speicher-Manager** > der Pool > **Reparieren** > das neue Laufwerk auswählen. Der Pool wird im Hintergrund neu aufgebaut; Sie können
   ihn weiter nutzen. Bei großen Laufwerken dauert das Stunden.

Wenn der Pool **not available** zeigt (mehr Laufwerke ausgefallen, als er verkraften kann): Hören Sie auf, legen Sie nichts Neues auf diesen
Laufwerken an, und stellen Sie Ihre Daten aus der Sicherung auf neuen Laufwerken wieder her.

## Größere Laufwerke

Ersetzen Sie Laufwerke nacheinander durch größere: Speicher-Manager > Laufwerke > **Ersetzen** (das neue Laufwerk wird befüllt, während
der Pool geschützt bleibt). Mit SHR wird der zusätzliche Platz nutzbar, sobald genug Laufwerke größer sind - z. B. bei zwei
Laufwerken, nachdem beide ersetzt wurden. Dann **Erweitern** Sie den Pool.

Sie können einem Pool auch ein Laufwerk hinzufügen oder RAID 1 → RAID 5 → RAID 6 umstellen, während er in Betrieb ist.

## Die Laufwerke prüfen

Speicher-Manager > Laufwerke zeigt Zustand, Temperatur und Betriebsstunden. Das NAS führt regelmäßig eine **Datenbereinigung** durch: Es
liest alles und vergleicht es mit den Prüfsummen, sodass unbemerkte Fehler gefunden werden, bevor Sie die Daten brauchen. Die
Seite des Pools zeigt das letzte Ergebnis, und Sie können dort auch manuell eine starten.

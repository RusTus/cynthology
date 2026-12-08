# Problemen oplossen

## Ik kan de NAS niet vinden op het netwerk

- Het adres verschijnt na het opstarten op de console (het scherm) van de NAS, en in de apparatenlijst van uw router.
- Windows: `\\<name>` werkt alleen als netwerkdetectie aan staat; gebruik in plaats daarvan het IP-adres (`\\192.168.1.20`).
- Na het wijzigen van netwerkinstellingen de verbinding kwijt: de NAS gaat uit zichzelf terug naar de vorige instellingen
  als uw browser hem niet binnen 180 seconden weer kan bereiken.

## De browser waarschuwt voor het certificaat

De NAS gebruikt zijn eigen certificaat tot u een vertrouwd certificaat krijgt: Configuratiescherm > Beveiliging (Let's Encrypt heeft een
naam nodig die vanaf internet naar uw NAS wijst). Binnen uw thuisnetwerk is het prima om de waarschuwing
één keer te accepteren.

## Ik ben mijn wachtwoord vergeten

- Een andere beheerder kan een nieuw wachtwoord instellen: Configuratiescherm > Gebruikers en groepen.
- Als u de enige beheerder bent: meld u op de console van de NAS (scherm en toetsenbord, of de console van de VM) aan als
  een gebruiker met sudo-rechten en voer `sudo passwd <your-user>` en `sudo smbpasswd <your-user>` uit.
- Als niemand zich op de console kan aanmelden: start opnieuw op, druk in het opstartmenu op **e**, voeg `init=/bin/bash` toe aan het einde van
  de regel die begint met `linux`, druk op **Ctrl+X**, en dan:
  ```
  mount -o remount,rw /
  passwd <your-user>
  exec /sbin/reboot -f
  ```

## 2-stapsapparaat kwijt

Gebruik een van de back-upcodes die u hebt bewaard toen u het inschakelde. Anders kan een andere beheerder voor uw account op
**2-staps resetten** drukken (Configuratiescherm > Gebruikers en groepen). Als u de enige beheerder bent, op de console van de
NAS:
```
sudo python3 -c "import json,sys; p='/var/lib/cairnstone/2fa.json'; d=json.load(open(p)); d.pop(sys.argv[1], None); json.dump(d, open(p,'w'))" <your-user>
```

## Een gedeelde map is "locked"

Hij is versleuteld en na een herstart niet ontgrendeld: Configuratiescherm > Gedeelde mappen > Ontgrendelen, met het wachtwoord of de
herstelsleutel. Kies daar *Automatisch ontgrendelen bij het starten van de NAS* als de NAS op een veilige plek staat.

## "De systeemschijf is vol"

De opstartschijf bevat Debian, de instellingen en logboeken - en, tot u ze verplaatst, de images en containers van Docker.
Als hij volloopt, werken databases, de antivirus en updates niet meer. Cairnstone waarschuwt bij 90% en ruimt uit zichzelf op wat
veilig kan (gedownloade updatebestanden, oude logboeken). Meestal neemt Docker de meeste ruimte in: **Containerbeheer
> Instellingen > Docker-gegevens verplaatsen** kopieert images, containers en hun gegevens naar een opslagpool (containers
pauzeren tijdens het kopiëren en starten daarna weer).

## Iets anders

- **Log Center** (Hoofdmenu): aanmeldingen, bestandswijzigingen, waarschuwingen en de eigen logboeken van het systeem.
- **Bronnenmonitor**: wat de processor, het geheugen, het netwerk en de schijven gebruikt.
- **Infocentrum** (Configuratiescherm): versie, hardware, adressen.
- Meld problemen op <https://github.com/RusTus/cynthology/issues> - vermeld de versie en wat Log Center toont.

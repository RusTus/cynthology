# Overstappen van een Synology

De **Migratie-assistent** (Hoofdmenu) haalt gedeelde mappen, gebruikers, groepen en thuismappen over van een Synology
(of een andere NAS). Hij leest alleen van de oude NAS - daar verandert niets - dus u kunt die blijven gebruiken tot
alles is overgekomen.

## Voordat u begint

Op de Synology:

1. **Configuratiescherm > Terminal & SNMP > SSH-service inschakelen** (u kunt het daarna weer uitzetten).
2. Gebruik een account in de groep **administrators**.
3. Als het kopiëren later bestanden meldt die niet gelezen konden worden: **Configuratiescherm > Bestandsservices > rsync > rsync-service inschakelen**.

Op Cairnstone: maak eerst de opslagpool, en zet de **thuismapdienst** aan (Configuratiescherm > Gebruikers en
groepen) als thuismappen mee moeten komen.

## Stap voor stap

1. **Verbinden**: het adres van de Synology, de SSH-poort (22), de gebruikersnaam en het wachtwoord van de beheerder.
2. **Controleer de vingerafdruk**: de assistent toont de vingerafdruk van de SSH-sleutel van de Synology. Om zeker te weten dat u met
   uw eigen NAS praat (en niemand ertussen zit), meldt u zich één keer aan met SSH vanaf een computer die u vertrouwt - `ssh admin@<synology>`
   toont de eerste keer dezelfde vingerafdruk. Ga alleen verder als die overeenkomt.
3. **Kies** de gedeelde mappen (u kunt ze een andere naam geven), de gebruikers en groepen, en of thuismappen ook meekomen.
   Kies per map wie hem hier mag gebruiken:
   - *Elke gebruiker mag lezen en schrijven*,
   - *Alleen beheerders* (de rechten later instellen), of
   - *Zoals op de oude NAS* - druk eerst op **Rechten uit DSM lezen**; dit meldt zich op dezelfde manier aan bij DSM (poort 5001),
     nadat u de vingerafdruk van het certificaat van DSM hebt bevestigd (uw browser toont die bij het slotje als u DSM opent).
4. **Starten**. Gebruikers en mappen worden meteen gemaakt; het kopiëren loopt op de achtergrond - u kunt het venster sluiten.
   **Nieuwe wachtwoorden**: wachtwoorden kunnen niet worden overgenomen (DSM bewaart ze alleen versleuteld), dus elke nieuwe gebruiker krijgt een
   nieuw wachtwoord, dat één keer wordt getoond. Download de lijst en deel ze uit; iedereen kan zijn wachtwoord wijzigen in Persoonlijk.

## Overschakelen

1. Laat de eerste kopie afronden terwijl iedereen op de oude NAS doorwerkt (bij veel terabytes kan dat uren duren).
2. Als u klaar bent om over te schakelen: vraag iedereen te stoppen met de oude NAS en druk dan op **Kopiëren wat veranderd is**. Alleen nieuwe
   en gewijzigde bestanden worden gekopieerd, dus dit gaat snel. Vink *Ook hier verwijderen wat op de oude NAS verwijderd is* aan als
   er intussen is opgeruimd.
3. Laat computers, telefoons en back-ups naar de nieuwe NAS wijzen. Laat de oude een paar weken onaangeroerd, voor het geval dat.

## Wat komt er mee, en wat niet

| Komt mee | Komt niet mee |
|---|---|
| Bestanden en mappen, datums, eigenaren (op gebruikersnaam) | Wachtwoorden (er worden nieuwe gemaakt) |
| Gebruikers met hun volledige naam, groepen en leden | De eigen databases van Synology-apps (albums in Photos, geschiedenis van Drive, Calendar) - exporteer die eerst in DSM |
| Thuismappen | Snapshots en de inhoud van de prullenbak |
| Rechten (optioneel, via DSM) | Metadatamappen van Synology (`@eaDir`, `#recycle`) en setuid-bits, met opzet |

Synology Calendar: exporteer elke agenda als .ics in DSM en importeer hem hier in Agenda. Albums uit Synology Photos: de
foto's komen mee met hun mappen; albums moet u opnieuw maken.

## Een andere manier: de schijven zelf verhuizen

In plaats van over het netwerk te kopiëren, kunnen de schijven van de Synology in het Cairnstone-apparaat worden gezet
en kan hun volume zo worden gebruikt (SHR, SHR-2, RAID of Basic). Dit werkt voor **ext4**-volumes. De **Btrfs**-volumes
van DSM bevatten eigen DSM-uitbreidingen die het huidige Linux niet opent (de NAS meldt dat en wijzigt niets) – haal
die in plaats daarvan over met de migratie-assistent.

1. **Eerst in DSM:** verwijder een eventuele SSD-cache (*Opslagbeheer > SSD-cache > Verwijderen*). Een lees-schrijfcache
   bevat gegevens die nog niet op de harde schijven staan – zonder die cache kan het volume beschadigd raken. Zorg voor
   een back-up.
2. Zet de Synology uit, verplaats al haar schijven en start Cairnstone.
3. *Opslagbeheer > Overzicht* toont **Synology-volume gevonden**. *Naar binnen kijken (alleen-lezen)* opent het zonder
   iets op de schijven te wijzigen en toont de mappen.
4. Vink de mappen aan die gedeelde mappen worden en kies *Overnemen* (typ TAKE OVER). Het volume wordt hier /volumeN.
   De eigen mappen van DSM (@eaDir, #recycle …) blijven zoals ze zijn.

Daarna: de rechten van DSM gaan niet mee – de gedeelde mappen zijn eerst alleen voor beheerders (op de achtergrond
ingesteld); geef gebruikers toegang onder *Configuratiescherm > Gedeelde mappen*. De gebruikers zelf komen mee met de
migratie-assistent of worden opnieuw aangemaakt. De schijven werken daarna niet meer zoals voorheen in de Synology.
Schijven toevoegen of vervangen in zo'n volume wordt nog niet ondersteund; RAID-herstel, opschoning en snapshots
werken. Versleutelde gedeelde mappen en volumeversleuteling van DSM kunnen nog niet worden geopend.

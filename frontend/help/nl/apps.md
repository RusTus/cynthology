# Apps

Alles staat in het **Hoofdmenu** (linksboven). Sommige apps installeren hun software de eerste keer dat u ze opent.

## Foto's

Een tijdlijn van uw foto's en video's, gegroepeerd per maand, met albums, favorieten en een mapweergave.

- **Uw eigen foto's** staan in de map `Photos` van uw thuismap - alleen u ziet ze (beheerders ook
  niet). Upload ze in de app, kopieer ze met File Station of via het netwerk, of laat de Nextcloud-app op uw
  telefoon ze automatisch uploaden.
- **Gedeelde foto's**: een beheerder kiest gedeelde mappen voor Foto's (⚙ in de app; standaard een map met de naam
  `photo`). Iedereen ziet de foto's in de mappen die hij mag openen.
- Klik op een foto voor de schermvullende weergave: pijltjestoetsen of vegen, ⓘ voor datum, camera en plaats, ♡ voor favorieten,
  ＋ om hem aan een album toe te voegen.
- Nieuwe foto's verschijnen binnen het uur - of druk op ⟳.

**Personen**: zodra een beheerder *Gezichten herkennen* inschakelt (⚙ in Foto's), worden de gezichten in uw foto's per
persoon gegroepeerd. Geef namen, voeg twee groepen van dezelfde persoon samen, haal verkeerde gezichten weg of verberg
een persoon. Alles draait op de NAS (de eerste keer wordt ongeveer 150 MB geïnstalleerd) – er wordt geen foto of
gezicht verstuurd. De personen in uw eigen map Foto's zijn alleen van u; personen in gedeelde mappen worden door
beheerders benoemd. Uitschakelen verwijdert alle gevonden gezichten en namen.

**Plaatsen**: foto's met een locatie (de meeste telefoons voegen die toe) worden gegroepeerd per plaats en land. De
plaats wordt op de NAS bepaald uit een ingebouwde lijst (GeoNames), zodat uw locaties thuis blijven.

Wilt u ook telefoonback-up, gedeelde albums en herinneringen? De app **Immich** in Pakketcentrum doet dat allemaal.


## Git Server

Bewaar Git-repository's op de NAS en push en pull ze via SSH (een beheerder opent **Git Server** vanuit het
hoofdmenu).

- Vink de gebruikers aan die het mogen gebruiken. Ze kunnen pushen en pullen, en SFTP gebruiken zolang dat aan
  staat – ze kunnen geen terminal openen en niets anders uitvoeren. Beheerders kunnen git altijd met hun eigen
  accounts gebruiken.
- **Nieuwe repository** maakt een lege repository in een gedeelde map; de rechten van de map bepalen wie hem mag
  lezen en schrijven.
- Klonen: `git clone ssh://alice@nas/volume1/projects/website.git`
- Hooks op de server draaien niet (anders kan iedereen die in een repository mag schrijven er een programma
  neerzetten dat draait als de volgende persoon die pusht).

## Agenda & contacten

Uw agenda's en adresboeken, in de browser en gesynchroniseerd met uw apparaten. Een beheerder installeert het één keer
(als u Agenda opent, ziet u de knop). Daarna toont **Uw apparaten verbinden** in de app het adres en maakt het een app-wachtwoord
voor uw telefoon:

- **iPhone / iPad**: Instellingen > Apps > Agenda (en Contacten) > Accounts > Voeg account toe > Anders > CalDAV (CardDAV).
- **Mac**: Systeeminstellingen > Internetaccounts > Voeg ander account toe > CalDAV / CardDAV, type Handmatig.
- **Android**: de gratis app **DAVx⁵**.
- **Thunderbird**: Nieuwe agenda > Op het netwerk, en CardDAV-adresboek toevoegen.

Overstappen van Google of Outlook: exporteer daar als .ics / .vcf en gebruik **Importeren** in de instellingen (⋯) van de agenda of
het adresboek.

## Universal Search

Het vergrootglas bovenaan: vindt bestanden op naam en op inhoud (tekst, pdf, Office-documenten) in de gedeelde
mappen. U vindt alleen wat u mag openen. De index wordt elk uur bijgewerkt; een beheerder kiest de mappen
in de Instellingen.

## Download Station

Links (http, https, ftp), magnetlinks en .torrent-bestanden worden rechtstreeks gedownload naar een gedeelde map die u kiest,
terwijl uw computer uit staat. Iedereen ziet alleen zijn eigen downloads.

## Media: Jellyfin

Pakketcentrum > **Jellyfin**: uw films, series en muziek op tv's, telefoons en in de browser, met hardwarematige
transcodering als de processor van de NAS dat ondersteunt.

## Pakketcentrum

- **Synology-pakketten** van SynoCommunity (en andere compatibele bronnen) - geïnstalleerd en uitgevoerd zonder enige
  Synology-software.
- **Containers**: apps met één klik, zoals Immich, Nextcloud, Home Assistant, Vaultwarden, Paperless-ngx, Audiobookshelf, Pi-hole.
- **Synology-alternatieven**: opensource-vervangers voor de eigen apps van DSM op één plek.

## Containerbeheer

Docker-containers en compose-projecten, met hun logboeken en instellingen. Voor apps die niet in Pakketcentrum staan.

## Virtual Machine Manager

Draai Windows, Linux en andere systemen in virtuele machines, met hun scherm in de browser. Maak een VM van een
installatie-image (.iso) in een gedeelde map, of importeer een schijf uit VMware, VirtualBox, Hyper-V of Proxmox. Maak
snapshots vóór riskante wijzigingen. Voor een goede snelheid heeft de processor van de NAS hardwarevirtualisatie nodig (Intel VT-x / AMD-V,
ingeschakeld in het BIOS).

## Surveillance

Neem IP-camera's (RTSP/HTTP-streams) continu op in de gedeelde map `surveillance`, met live beeld en
terugkijken. Oude opnamen worden verwijderd na het aantal dagen dat u kiest.

## Active Backup voor pc's

Zie [Uw gegevens veilig houden](backup.md).

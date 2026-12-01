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

## Mailserver

E-mail op uw eigen domein voor de gebruikers van de NAS (hoofdmenu > **Mailserver**, beheerders): mailboxen
`<user>@<domain>`, webmail, gedeelde agenda's en contactpersonen, en ActiveSync voor telefoons. Postfix, Dovecot
en SOGo van Debian, hier ingesteld.

1. **Installeren**, dan **Instellingen**: het maildomein (bijv. `example.com`), de naam van de mailserver (bijv.
   `mail.example.com` – het certificaat van de NAS moet die dekken), het volume voor de mailboxen en wie er een krijgt.
2. **DNS-records**: voeg de getoonde A-, MX-, SPF-, DKIM- en DMARC-records toe bij de DNS-provider van uw domein en
   vraag uw internetprovider om reverse DNS (PTR) voor uw publieke adres. Stuur poort 25 (ontvangen) en 465/587/993
   (mail-apps) door naar de NAS en sta *Mailserver* toe in de firewall.
3. **Inschakelen**, dan *Testbericht versturen* naar een adres elders: "DKIM: pass" en "SPF: pass" in de details
   betekenen dat alles klopt.

- **Wachtwoorden:** iedereen meldt zich aan met de gebruikersnaam en het wachtwoord van de NAS – in de webmail en in
  mail-apps.
- **Mijn mail** (hoofdmenu, voor iedereen met een mailbox): het eigen adres en aliassen, een webmailknop, de
  instellingen voor mail-apps en een instellingsbestand dat mail, agenda's en contacten toevoegt aan een iPhone, iPad
  of Mac. Afwezigheidsbericht, doorsturen en filters staan in de webmail onder *Voorkeuren > Mail*.
- **Webmail, agenda's, contactpersonen:** `https://<NAS>/SOGo` (via Web Station). Telefoons: voeg een
  *Exchange*-account toe met de naam van de NAS. Agenda-/contacten-apps: `https://<NAS>/SOGo/dav/<user>/`.
- **Mail-apps:** IMAP poort 993 (SSL), verzenden 587 (STARTTLS) of 465 (SSL), met de gebruikersnaam en het
  wachtwoord van de NAS.
- **Verzenden via poort 25 lukt niet?** Veel thuisverbindingen blokkeren die: stel onder Instellingen een relay in
  (de SMTP-server van uw provider of een dienst als SMTP2GO, Mailgun of Amazon SES).
- **Aliassen** (bijv. `info@`) leveren af bij een of meer personen. Niemand kan versturen met het adres van een ander.
- **Mail importeren** haalt mailboxen via IMAP over van een andere server (hostingprovider, Gmail of Microsoft 365
  met een app-wachtwoord, een Synology met MailPlus): alle mappen, gelezen/gemarkeerd en datums. Opnieuw uitvoeren
  haalt alleen nieuwe mail op - importeer eenmaal en nog eens vlak voor het omzetten van het MX-record. De andere
  server heeft een geldig certificaat nodig; wachtwoorden worden alleen bewaard zolang de import loopt.
- Mailboxen staan in `@mail` op het gekozen volume (geen gedeelde map); de snapshots ervan bevatten ze.
- Domeinaccounts (Active Directory) kunnen IMAP en mail-apps gebruiken; de webmail is voorlopig voor lokale
  NAS-gebruikers.
- **Spam & virussen:** Rspamd controleert binnenkomende mail. Waarschijnlijke spam gaat naar de *Junk*-map van de
  persoon, zekere spam wordt geweigerd; kies hoe streng onder **Spam & virussen**, en eventueel greylisting. Een
  bericht naar *Junk* verplaatsen (of eruit halen) leert het filter. Virusscan van bijlagen vereist ClamAV
  (*ClamAV installeren*, ongeveer 1 GB RAM). Een Mail Server die vóór 1.21.3 is geïnstalleerd toont daar eerst
  *Spamfilter installeren*.

# Uw gegevens veilig houden

Denk in drie lagen. Gebruik ze alle drie.

## 1. Snapshots - "ongedaan maken" voor de afgelopen dagen en weken

**Snapshots** (Hoofdmenu): een alleen-lezen momentopname van een gedeelde map - gemaakt in een seconde, en neemt alleen ruimte in
voor wat later verandert. Zet per map een planning aan (elk uur, elke dag of elke week) en hoeveel u er wilt bewaren - bijv. elk uur, de laatste 72 bewaren.

- Eén bestand terughalen: File Station > rechtermuisknop > **Vorige versies**, of blader door een snapshot.
- Een hele map terugzetten zoals hij was: Snapshots > de snapshot > **Terugzetten**.
- **Onveranderlijke snapshots**: vergrendel nieuwe snapshots voor N dagen. Niets kan ze eerder verwijderen - geen gebruiker, geen
  vergissing van een beheerder, geen ransomware met een beheerderswachtwoord. Gebruik dit voor belangrijke mappen.

Snapshots staan op dezelfde schijven als uw gegevens. Ze helpen niet als de NAS zelf verloren gaat.

## 2. Back-ups - een kopie ergens anders

**Back-up** (Hoofdmenu) > Maken: kies gedeelde mappen en de bestemming:

- een **USB-schijf** (sluit hem aan; hij verschijnt als bestemming),
- **een andere Cairnstone** (de Back-upkluis daarvan - **alleen toevoegen**, dus een gehackte NAS kan zijn eigen back-ups daar niet verwijderen),
- **een andere server** via SFTP, een **S3-compatibele cloud** (Backblaze B2, Wasabi, AWS, MinIO) of een restic REST-server.

Back-ups zijn versleuteld, hebben versies en versturen alleen wat er veranderd is. Stel een planning in en hoeveel versies u wilt bewaren.
**Schrijf het back-upwachtwoord op** - zonder dat kan niemand (ook u niet) iets terugzetten.

Terugzetten: Back-up > de taak > **Versies** > blader en zet bestanden of hele mappen terug - in de map of ernaast.
U kunt ook op een andere machine terugzetten met de standaardtool `restic`.

De klassieke regel: **3 kopieën, op 2 verschillende soorten opslag, waarvan 1 op een andere plek** (bijv. de NAS, een USB-schijf
thuis, en de cloud of een NAS bij een vriend).

**Cloudsynchronisatie** (Hoofdmenu) is iets anders: het spiegelt mappen met Google Drive, OneDrive, Dropbox en andere.
Een verwijdering wordt ook gespiegeld - dus het is geen back-up.

## 3. Active Backup voor pc's - uw computers

**Active Backup** (Hoofdmenu) > Computer toevoegen: download het installatiescript voor Windows, Mac of Linux en voer het één keer uit op
de computer. Daarna maakt die elke dag een back-up (alleen wat veranderd is) naar de NAS. De computer kan zijn oude back-ups niet verwijderen
of wijzigen, dus ransomware op de computer kan ze niet meenemen. Zet bestanden uit elke versie terug in een gedeelde map.

## 4. Microsoft 365-back-up – de mail en OneDrive van uw organisatie

Maakt een back-up van de **Exchange-mail** en **OneDrive**-bestanden van alle gebruikers in uw Microsoft 365-tenant
naar een gedeelde map op de NAS – incrementeel (alleen wat sinds de vorige keer veranderde) en volgens schema
(hoofdmenu > **Microsoft 365-back-up**, beheerders).

- **Eenmalig koppelen:** registreer in het Microsoft Entra-beheercentrum een app met de toepassingsmachtigingen
  `User.Read.All`, `Mail.Read`, `Files.Read.All`, `Calendars.Read`, `Contacts.Read` en `Sites.Read.All`, verleen beheerderstoestemming, maak een clientgeheim en vul de
  tenant-id, client-id en het geheim in bij Instellingen. De pagina leidt u erdoorheen; *Verbinding testen*
  controleert elke machtiging.
- **Resultaat:** `<shared folder>/Microsoft 365/<user>/Mail/<folder>/… .eml` (elk bericht, leesbaar met elke mailapp)
  en `…/<user>/OneDrive/…` (de bestanden zoals ze zijn). Open ze in File Station of via het netwerk.
- Kies een gedeelde map die **alleen beheerders kunnen openen** – de back-ups bevatten ieders mail.
- Items die in Microsoft 365 zijn verwijderd, blijven bewaard tenzij u dat uitzet. Voor eerdere versies zet u
  snapshots aan voor de gedeelde map.
- Het clientgeheim verloopt (Microsoft staat tot twee jaar toe): noteer de datum en vul op tijd een nieuw in.
- Alles gaat rechtstreeks van Microsoft naar uw NAS; het geheim staat alleen op de NAS (en in uw versleutelde
  configuratieback-ups).
- **Agenda's, contactpersonen, SharePoint** (standaard aan, behalve SharePoint): voeg de toepassingsmachtigingen
  `Calendars.Read`, `Contacts.Read` en, voor SharePoint, `Sites.Read.All` toe. Elke agenda wordt
  `…/<user>/Calendar/<calendar>.ics` en elke map met contactpersonen `…/<user>/Contacts/<folder>.vcf` – te importeren
  in elke agenda of elk adresboek (een `.json`-bestand ernaast bewaart alle details). Documentbibliotheken komen in
  `<shared folder>/Microsoft 365/SharePoint/<site>/<library>/`; u kunt ze beperken tot enkele sites.
- **Eigen back-ups van gebruikers:** onder Instellingen > *Eigen back-ups van gebruikers* laat u iedereen in
  **Mijn Microsoft 365-back-up** (hoofdmenu) de eigen mail, bestanden, agenda's en contactpersonen bekijken en
  downloaden – niet die van een ander, ook al blijft de gedeelde map voor hen dicht. U bepaalt wie wie is: een lijst
  `NAS user = Microsoft 365 address`, of op gebruikersnaam (het deel van het adres vóór de @). Het e-mailadres dat
  mensen in hun eigen profiel invullen, wordt nooit gebruikt.
- **Terugzetten naar Microsoft 365:** koppel onder Instellingen > *Terugzetten naar Microsoft 365* een tweede
  app-registratie met schrijfrechten (Mail.ReadWrite, Files.ReadWrite.All, Calendars.ReadWrite, Contacts.ReadWrite) – de
  app van de back-up blijft alleen-lezen. Daarna zet **Herstellen…** naast een gebruiker e-mail, OneDrive-bestanden,
  agenda's en contactpersonen terug in nieuwe mappen met de naam *Restored from NAS <datum>*; er wordt niets
  overschreven en deelnemers worden niet opnieuw uitgenodigd. Als u het toestaat, kan iedereen de eigen back-up ook zelf
  terugzetten via **Mijn Microsoft 365-back-up**.

## 5. VMware-back-up – virtuele machines op ESXi en vCenter

Maakt back-ups van VM's op VMware ESXi of vCenter naar een gedeelde map op de NAS (hoofdmenu > **VMware-back-up**,
beheerders). Er wordt niets geïnstalleerd in de VM's of op de hosts.

- **Verbinden:** vul het adres van uw vCenter (of een losse ESXi-host) in en een account dat snapshots mag maken,
  bestanden op datastores mag lezen en voor herstel VM's mag aanmaken. Het eigen certificaat van ESXi is
  zelfondertekend: vergelijk de getoonde vingerafdruk met die op de host en bevestig hem één keer – daarna wordt alleen
  dat certificaat geaccepteerd.
- **Zo werkt het:** elke VM krijgt een snapshot (applicatieconsistent via VMware Tools als die draaien), de schijven
  worden via het netwerk gelezen en de snapshot wordt weer verwijderd. Elke back-up is een volledige kopie, maar stukken
  die al op de NAS staan, worden niet opnieuw opgeslagen (en lege ruimte helemaal niet), dus alleen wijzigingen nemen
  ruimte in. Met *Alleen lezen wat veranderde* (changed block tracking van VMware) worden vanaf de tweede back-up
  alleen de gewijzigde delen van de schijven gelezen; eens per maand wordt alles gelezen. Kies hoeveel versies per VM bewaard blijven; het dagelijkse schema draait op het gekozen uur.
- **Back-uptaken:** elke taak heeft zijn VM's, dagen en tijd, en zijn bewaarregels – de laatste N back-ups plus één per
  dag, week en maand zo lang u wilt (bijv. laatste 7, wekelijks 4, maandelijks 12). Een VM zit in één taak. Onder
  Instellingen kiest u hoeveel VM's tegelijk een back-up krijgen.
- **Controles:** elke zondag leest de NAS elk geback-upt stuk opnieuw en vergelijkt de controlesom (*Back-ups
  controleren* doet het meteen) en noemt de versies met beschadigde of ontbrekende stukken. *Starttest* start de
  nieuwste back-up van elke VM met direct herstel, zonder netwerk, wacht tot hij draait (VMware Tools antwoorden),
  bewaart een schermafbeelding als bewijs en verwijdert hem weer – ook na elke run van een taak als u dat in de taak
  aanvinkt.
- **Herstellen:** *Herstellen* zet een versie op een datastore terug als **nieuwe** VM naast het origineel, met een
  nieuwe identiteit en nieuwe netwerkkaartadressen. Onder *Versies* kunt u ook elk bestand downloaden – de
  `-flat.vmdk` van een schijf is de ruwe schijfimage.
  Het kan ook **over de oorspronkelijke VM** (die wordt uitgeschakeld en bewaard, hernoemd tot …-before-restore-<datum>;
  de teruggezette VM krijgt zijn naam en identiteit), of alleen **één schijf**, teruggezet op een datastore en gekoppeld
  aan een VM naar keuze.
- **Direct herstel:** *Versies > Direct herstel* start de VM in seconden rechtstreeks vanuit de back-up: de NAS deelt die
  versie via NFS als tijdelijke datastore met de gekozen ESXi-host (de back-up zelf wordt niet gewijzigd), en de VM
  wordt daar geregistreerd en gestart – met losgekoppeld netwerk, tenzij u anders kiest. Daarna verplaatst *Naar
  datastore verplaatsen* hem tijdens het draaien naar uw eigen opslag (Storage vMotion, vereist vCenter), of
  verwijdert *Stoppen* hem. Staat de firewall van de NAS aan, sta dan NFS toe voor de host.
- **Losse bestanden:** *Versies > Bestanden bekijken* opent een van de schijven van de VM alleen-lezen op het tabblad
  *Bestanden* – partities, LVM in de VM, ext2/3/4, XFS, NTFS, FAT en btrfs – om bestanden of hele mappen te downloaden.
  Hij sluit als u klaar bent of na 30 minuten zonder gebruik.
- Eigen snapshots van een VM worden zoals ze zijn meegenomen; bij herstel worden ze samengevoegd tot één schijf, en
  thin-schijven komen thin terug.
- **Nog niet:** vSAN- en vVols-datastores.
- Kies een gedeelde map die **alleen beheerders kunnen openen**: de back-ups bevatten de schijven van de VM's.
- **Externe kopie:** *Overzicht > Externe kopie > Externe kopie instellen* maakt een back-uptaak (deel 2) met de map met
  VMware-back-ups als bron: naar een USB-schijf, een andere NAS, een Backup Vault of S3-opslag – versleuteld met een
  eigen wachtwoord, en na de eerste kopie worden alleen nieuwe stukken verzonden. Ze kan direct na elke VMware-back-up
  draaien. Gaat deze NAS verloren, maak dan dezelfde taak op de nieuwe en haal met *Terughalen…* de versie van een VM
  terug (alleen de ontbrekende stukken); die staat daarna zoals altijd in Back-ups en blijft minstens 14 dagen bewaard.
- **Versleuteling:** *Instellingen > Versleuteling* versleutelt de VM-back-ups met een wachtwoord (AES-256-GCM, stukken
  en manifesten; bestaande back-ups worden op de achtergrond versleuteld). Deze NAS bewaart de sleutel, zodat back-ups
  vanzelf lopen; op een andere NAS – na een ramp, vanuit een externe kopie – opent het wachtwoord ze (*Ontgrendelen*).
  Zonder het wachtwoord gaan ze nergens anders open: bewaar het buiten deze NAS. Ook de configuratieback-up bevat de
  sleutel.

## 6. Proxmox Backup Server – voor Proxmox VE-hosts

Proxmox VE-hosts maken back-ups van hun VM's en containers naar de NAS (hoofdmenu > **Proxmox Backup Server**,
beheerders): incrementeel en gededupliceerd, terug te zetten vanuit Proxmox (hele VM's, losse bestanden of live). Het
is de opensource-Proxmox Backup Server van Proxmox zelf, die in een container op de NAS draait, gebouwd vanuit de
Proxmox-repository (de ondertekeningssleutel wordt gecontroleerd); de back-ups staan in een gedeelde map.

- **Instellen:** Instellingen – kies een gedeelde map die alleen beheerders kunnen openen, dan *Instellen* (een paar
  minuten).
- **Proxmox VE koppelen:** *Token maken voor een Proxmox VE-host* toont wat u invult onder Datacenter > Opslag >
  Toevoegen > Proxmox Backup Server (server, gebruikersnaam, wachtwoord, datastore, vingerafdruk). Maak daarna zoals
  gewoonlijk back-ups vanuit Proxmox.
- **Opschonen:** de bewaarregels schonen oude back-ups elke dag op; garbage collection maakt hun ruimte vrij; de
  back-ups worden elke week gecontroleerd.
- De eigen webinterface van Proxmox Backup Server (poort 8007) is er voor de rest – stel onder Instellingen een
  wachtwoord in voor admin@pbs. Sta poort 8007 toe in de firewall als die aan staat.

## De configuratieback-up

**Configuratiescherm > Bijwerken en herstellen > Configuratieback-up**: een bestand met uw instellingen - gebruikers, groepen, gedeelde
mappen en hun rechten, instellingen van apps (niet uw bestanden). Download er een na grotere wijzigingen en bewaar het buiten
de NAS. Als de systeemschijf ooit kapotgaat: installeer Cairnstone opnieuw op een nieuwe schijf, importeer de opslagpool, zet dit
bestand terug - en alles is zoals vroeger.

## Als de systeemschijf kapotgaat

Uw gegevens staan op de gegevensschijven, niet op de systeemschijf. Installeer Debian en Cairnstone op een nieuwe systeemschijf, gebruik
**Opslagbeheer > Importeren** voor de bestaande pool (er wordt niets gewist), en zet de configuratieback-up terug.

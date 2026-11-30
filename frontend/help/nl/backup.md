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
- **een andere Cynthology** (de Back-upkluis daarvan - **alleen toevoegen**, dus een gehackte NAS kan zijn eigen back-ups daar niet verwijderen),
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

## De configuratieback-up

**Configuratiescherm > Bijwerken en herstellen > Configuratieback-up**: een bestand met uw instellingen - gebruikers, groepen, gedeelde
mappen en hun rechten, instellingen van apps (niet uw bestanden). Download er een na grotere wijzigingen en bewaar het buiten
de NAS. Als de systeemschijf ooit kapotgaat: installeer Cynthology opnieuw op een nieuwe schijf, importeer de opslagpool, zet dit
bestand terug - en alles is zoals vroeger.

## Als de systeemschijf kapotgaat

Uw gegevens staan op de gegevensschijven, niet op de systeemschijf. Installeer Debian en Cynthology op een nieuwe systeemschijf, gebruik
**Opslagbeheer > Importeren** voor de bestaande pool (er wordt niets gewist), en zet de configuratieback-up terug.

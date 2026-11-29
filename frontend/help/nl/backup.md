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

## De configuratieback-up

**Configuratiescherm > Bijwerken en herstellen > Configuratieback-up**: een bestand met uw instellingen - gebruikers, groepen, gedeelde
mappen en hun rechten, instellingen van apps (niet uw bestanden). Download er een na grotere wijzigingen en bewaar het buiten
de NAS. Als de systeemschijf ooit kapotgaat: installeer Cynthology opnieuw op een nieuwe schijf, importeer de opslagpool, zet dit
bestand terug - en alles is zoals vroeger.

## Als de systeemschijf kapotgaat

Uw gegevens staan op de gegevensschijven, niet op de systeemschijf. Installeer Debian en Cynthology op een nieuwe systeemschijf, gebruik
**Opslagbeheer > Importeren** voor de bestaande pool (er wordt niets gewist), en zet de configuratieback-up terug.

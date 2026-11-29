# Uw bestanden overal

## In de browser: File Station

Upload door bestanden naar het venster te slepen, download (meerdere items komen als één .zip), kopieer, verplaats, wijzig de naam,
comprimeer en pak uit. Dubbelklik op een foto, video, pdf of tekstbestand om het te bekijken. Klik met de rechtermuisknop (of houd op een
telefoon lang ingedrukt) voor al het andere, waaronder **Vorige versies** en **Link delen**.

## Office-documenten

Dubbelklik op een Word-, Excel- of PowerPoint-bestand (of OpenDocument) om het in een nieuw browsertabblad te
bewerken - met meerdere mensen tegelijk. De wijzigingen worden in de gedeelde map opgeslagen als de laatste het
sluit. Heeft iemand het bestand intussen op een andere manier gewijzigd, dan wordt uw versie ernaast als kopie
opgeslagen. Oudere formaten (.doc, .xls, .ppt) en mappen die u alleen mag lezen, openen alleen-lezen. Een
beheerder zet dit één keer aan: File Station > Instellingen > **Office-documenten…** (dit installeert ONLYOFFICE
Docs; de editor gebruikt poort 5002).

## Op Windows

Verkenner > adresbalk: `\\<your-nas>` (of `\\192.168.1.20`). Meld u aan met uw gebruikersnaam en wachtwoord van de NAS en
vink "Mijn referenties onthouden" aan. Om een map als stationsletter te houden: klik er met de rechtermuisknop op > **Netwerkverbinding maken**.

## Op een Mac

Finder > Ga > Verbind met server (⌘K): `smb://<your-nas>`. De NAS staat ook onder **Netwerk** in de navigatiekolom
van de Finder. Voor **Time Machine** zet een beheerder het aan in Configuratiescherm > Bestandsservices; de NAS verschijnt dan
in Systeeminstellingen > Algemeen > Time Machine.

## Op Linux

Bestandsbeheerder: `smb://<your-nas>/` - of NFS, SFTP en rsync (Configuratiescherm > Bestandsservices).

## Op telefoons en tablets

Installeer de gratis **Nextcloud**-app (iPhone, Android) en gebruik `https://<your-nas>:5001` als serveradres. U
meldt u aan in de browser; de app krijgt dan een eigen **app-wachtwoord** (u kunt het intrekken in Persoonlijk > Beveiliging).
De app kan **uw filmrol automatisch uploaden** - kies uw map `home/Photos` en de foto's verschijnen
in Foto's.

De Nextcloud-desktopapp (Windows, Mac, Linux) werkt op dezelfde manier en houdt een map gesynchroniseerd.

Andere mogelijkheden: WebDAV (elke WebDAV-app, poorten 5005/5006), en de webinterface zelf, die ook op telefoons werkt.

## Buitenshuis

De veiligste manier is de **VPN Server** (Configuratiescherm): voeg een apparaat toe, scan de QR-code met de WireGuard-app, en
uw telefoon of laptop is "thuis", waar hij ook is. Poorten op uw router doorsturen naar de NAS werkt ook, maar dan
staat de NAS open voor het hele internet - zie de [Beveiligingschecklist](security.md).

## Deellinks

File Station > rechtermuisknop > **Link delen**: een link voor mensen zonder account. Optioneel: wachtwoord, vervaldatum,
maximaal aantal downloads. Al uw links: File Station > Gedeelde links.
Een beheerder kan elke link zien en intrekken.

## Per ongeluk iets verwijderd?

1. **Prullenbak**: de `#recycle` van de map (zichtbaar in File Station als de prullenbak aan staat). Zet het bestand terug.
2. **Vorige versies**: klik met de rechtermuisknop op het bestand of de map > Vorige versies - elke snapshot en back-up waarin het staat,
   met een knop Terugzetten (teruggezet naast het huidige bestand, nooit eroverheen).
3. Windows-gebruikers kunnen ook **Eigenschappen > Vorige versies** gebruiken voor bestanden op de NAS.

Snapshots bestaan alleen als ze voor die map zijn ingeschakeld: zie [Uw gegevens veilig houden](backup.md).

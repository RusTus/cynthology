# Beveiligingschecklist

Begin met **Configuratiescherm > Beveiligingsadviseur**: die controleert zo'n twintig zaken en biedt voor de meeste een knop **Oplossen**.
Hij draait elke dag en meldt nieuwe bevindingen.

## Accounts

- **Aanmelden in 2 stappen** voor elke beheerder: Persoonlijk > Beveiliging > Verificatie in twee stappen (elke authenticator-app).
- Nog beter: **passkeys / beveiligingssleutels** (Face ID, Windows Hello, een YubiKey) - Persoonlijk > Beveiliging.
- Eén account per persoon; deel het beheerdersaccount niet. Geef beheerdersrechten alleen aan wie ze nodig heeft.
- Apps en apparaten (telefoons, Nextcloud-app, agenda's) gebruiken **app-wachtwoorden** - trek er een in als een apparaat kwijt is.

## Toegang van buitenaf

- Kies liever de **VPN Server** (Configuratiescherm) dan poorten op uw router openzetten. Een VPN stelt één kleine, goed geteste
  dienst bloot; port forwarding stelt de webinterface bloot aan elke scanner op internet.
- Geen openbaar adres van uw provider, of u wilt de router liever niet aanraken: **Tailscale** (Configuratiescherm >
  Externe toegang). Installeer de Tailscale-app op uw telefoon en laptop; ze bereiken de NAS overal, op de router
  wordt niets geopend.
- Als u toch poorten doorstuurt: alleen 5001 (HTTPS), nooit 5000, 22 (SSH) of 445 (SMB). Gebruik een vertrouwd certificaat
  (Configuratiescherm > Beveiliging > Let's Encrypt) en een DDNS-naam (Configuratiescherm > Externe toegang).
- **Firewall** (Configuratiescherm): beperk diensten tot uw thuisnetwerk; **Automatisch blokkeren** blokkeert adressen na
  herhaalde mislukte aanmeldingen.
- **Toepassingsrechten**: beperk apps tot bepaalde gebruikers, of tot uw thuisnetwerk.

## Ransomware

- **Onveranderlijke snapshots** voor belangrijke mappen: niets kan ze verwijderen voordat ze verlopen.
- Een back-up naar de **Back-upkluis** van een andere Cynthology (alleen toevoegen) of naar een USB-schijf die u daarna loskoppelt.
- **Antivirus** (Hoofdmenu) scant gedeelde mappen volgens een planning.

## Versleutelde gedeelde mappen

Configuratiescherm > Gedeelde mappen: maak een map versleuteld aan, of kies **Versleutelen…** bij een bestaande
(de bestanden worden naar versleutelde opslag gekopieerd; de map is zolang offline, en de snapshots worden
verwijderd omdat ze de bestanden onversleuteld bevatten). Bewaar de herstelsleutel op een veilige plek - zonder
die sleutel of het wachtwoord kan niemand de bestanden lezen. Kiest u voor ontgrendelen bij het opstarten, dan staat
de sleutel op de NAS: dat beschermt tegen een gestolen schijf, niet tegen een gestolen NAS.

Om een map uit het zicht te houden: Rechten > **Deze gedeelde map verbergen in 'Mijn netwerklocaties'** (opent
nog steeds via `\\NAS\name` voor wie toegang heeft) en **Submappen en bestanden verbergen voor gebruikers zonder
toegang**.

## Houd alles actueel

Zet automatische updates aan, ook die van Debian (Configuratiescherm > Bijwerken en herstellen). Verwijder apps en containers die u niet meer gebruikt.

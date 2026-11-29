# Aan de slag

## 1. Installeren

Cynthology wordt geïnstalleerd bovenop een kale Debian 13: eerst Debian, dan één opdracht. De uitgebreide instructies,
scherm voor scherm (ook voor VMware, Proxmox en VirtualBox), staan in
[INSTALL.md](https://github.com/RusTus/cynthology/blob/main/INSTALL.md). In het kort:

1. Installeer Debian 13 (amd64, "netinst") op een kleine systeemschijf. Laat het root-wachtwoord **leeg** - uw eigen gebruiker
   wordt dan de beheerder. Vink alle desktopomgevingen uit; vink alleen **SSH server** en **standard system utilities** aan.
2. Meld u aan bij Debian en voer uit:
   ```
   wget -qO- https://raw.githubusercontent.com/RusTus/cynthology/main/get.sh | sudo bash
   ```
3. Als het klaar is, toont het het adres van de webinterface, bijv. `https://192.168.1.20:5001`.

Uw **gegevensschijven** blijven onaangeroerd tot u er een opslagpool op maakt.

## 2. Aanmelden

Open het adres in een browser. De NAS begint met een eigen certificaat, dus de browser waarschuwt één keer - accepteer dat
(later kunt u een gratis vertrouwd certificaat krijgen: Configuratiescherm > Beveiliging > Let's Encrypt). Meld u aan met de Debian-gebruiker
en het wachtwoord die u tijdens het installeren hebt gemaakt.

De eerste keer vraagt een korte **installatiewizard** naar de servernaam, de tijdzone, HTTPS en de eerste opslagpool.

## 3. Een opslagpool maken

**Opslagbeheer > Maken**: kies de gegevensschijven en hoe ze elkaar beschermen:

| Keuze | Schijven | Mag verliezen | Opmerkingen |
|---|---|---|---|
| SHR (aanbevolen) | 1 of meer | 1 schijf (vanaf 2 schijven) | Gaat goed om met schijven van verschillende grootte; groeit mee als u schijven toevoegt of vervangt |
| SHR-2 | 4 of meer | 2 schijven | Voor veel of grote schijven |
| RAID 1 / 5 / 6 / 10 | 2 / 3 / 4 / 4 | 1 / 1 / 2 / 1 per mirror | Klassieke indelingen |
| Basic | 1 | 0 | Geen bescherming - alleen voor tijdelijke gegevens |

De schijven die u kiest, worden **gewist**. Het opbouwen van de pool duurt even. U kunt de pool meteen gebruiken terwijl hij
op de achtergrond afrondt ("optimizing").

## 4. Gedeelde mappen

**Configuratiescherm > Gedeelde mappen > Maken**. Een gedeelde map ziet u in File Station en als netwerkschijf
op uw computers. Per map kiest u:

- **Wie mag lezen en wie mag schrijven** (gebruikers en groepen). Beheerders mogen altijd alles.
- **Prullenbak**: verwijderde bestanden gaan eerst naar `#recycle` in de map.
- **Limiet**, **versleuteling** (vraagt een wachtwoord; **schrijf de herstelsleutel op**), NFS voor Linux-computers.

Snapshots en back-ups werken per gedeelde map - het helpt dus om wat bij elkaar hoort (foto's, documenten,
de muziek van het gezin) in een eigen map te bewaren.

## 5. Gebruikers en groepen

**Configuratiescherm > Gebruikers en groepen**: één account per persoon. Zet daar de **thuismapdienst** aan om
iedereen een eigen `home`-map te geven (daar staan ook hun Foto's).

- **Toepassingsrechten** (Configuratiescherm) bepaalt wie File Station, Download Station, Foto's,
  Agenda & contacten en de bestandsservices mag gebruiken - desgewenst ook alleen vanaf uw eigen netwerk.
- Iedereen kan zijn wachtwoord wijzigen en aanmelden in 2 stappen en passkeys inschakelen in **Persoonlijk** (zijn naam, rechtsboven).

## 6. Hierna

- Verbind uw computers en telefoons: [Uw bestanden overal](files.md).
- Stel **vandaag nog** een back-up in: [Uw gegevens veilig houden](backup.md).
- Zet meldingen aan: Configuratiescherm > Meldingen (e-mail, push via ntfy, Telegram, webhook, sms).

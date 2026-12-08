# Cairnstone-gebruikershandleiding

Cairnstone maakt van een pc of virtuele machine met Debian 13 een NAS die er net zo uitziet en werkt als een Synology:
gedeelde mappen, gebruikers, back-ups, foto's, agenda's, apps - in uw browser op `https://<your-nas>:5001`.

Deze handleiding is voor de mensen die de NAS inrichten en gebruiken. U vindt hem ook in Cairnstone zelf: **Hoofdmenu > Help**.

1. [Aan de slag](getting-started.md) - installeren, aanmelden, de eerste opslagpool, gedeelde mappen en gebruikers
2. [Uw bestanden overal](files.md) - File Station, Windows en Mac, telefoons, deellinks, de prullenbak en eerdere versies
3. [Apps](apps.md) - Foto's, Agenda & contacten, Universal Search, Download Station, media, Pakketcentrum, containers, virtuele machines, camera's
4. [Overstappen van een Synology](migrate.md) - de Migratie-assistent, stap voor stap
5. [Uw gegevens veilig houden](backup.md) - snapshots, back-ups, Active Backup voor pc's, de configuratieback-up, terugzetten
6. [Als een schijf uitvalt](drives.md) - wat u ziet, een schijf vervangen, grotere schijven
7. [Updates en teruggaan](updates.md) - updates, automatisch terugdraaien, met de hand teruggaan
8. [Beveiligingschecklist](security.md) - aanmelden in 2 stappen, passkeys, Beveiligingsadviseur, toegang van buitenaf
9. [Problemen oplossen](troubleshooting.md) - de NAS niet kunnen vinden, wachtwoord vergeten en andere veelvoorkomende problemen

**De drie belangrijkste regels**

- **RAID is geen back-up.** RAID houdt de NAS draaiend als een schijf uitvalt. Het helpt niet als bestanden worden verwijderd,
  door ransomware worden versleuteld, of als de NAS wordt gestolen of afbrandt. Bewaar minstens één back-up ergens anders (hoofdstuk 5).
- **Stel meldingen in** (Configuratiescherm > Meldingen), zodat u een falende schijf nog dezelfde dag opmerkt.
- **Schrijf** de herstelsleutels van versleutelde gedeelde mappen en de wachtwoorden van uw back-ups **op** - ergens anders dan op de NAS.

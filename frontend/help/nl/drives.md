# Als een schijf uitvalt

Schijven slijten - om de paar jaar valt er een uit. Met SHR, RAID 1, 5, 6 of 10 blijft de NAS werken als één schijf
(SHR-2 / RAID 6: twee schijven) uitvalt. Waar het om gaat, is dat u hem snel vervangt.

## Wat u ziet

- Een **melding** (als die is ingesteld in Configuratiescherm > Meldingen) en **Systeemstatus** op het bureaublad die rood wordt.
- **Opslagbeheer**: de pool toont **degraded**; de schijf is gemarkeerd als **Mislukt** of ontbreekt. Schijven die
  problemen melden (slechte sectoren, te heet) worden in Schijven gemarkeerd voordat ze uitvallen - vervang die ook.

Start niet steeds opnieuw op en trek geen andere schijven uit. Zorg dat uw back-up actueel is als dat kan.

## De schijf vervangen

1. **Zoek de schijf**: Opslagbeheer > Schijven toont het serienummer van elke schijf - dat staat op het label. Noteer het.
2. Sluit de NAS af (Hoofdmenu > Afsluiten), tenzij uw behuizing hot-swap ondersteunt, vervang de schijf door een die minstens even
   groot is, en start de NAS weer op.
3. **Opslagbeheer** > de pool > **Repareren** > kies de nieuwe schijf. De pool wordt op de achtergrond opnieuw opgebouwd; u kunt
   hem blijven gebruiken. Bij grote schijven duurt dat uren.

Als de pool **not available** toont (er zijn meer schijven uitgevallen dan hij kan missen): stop, maak niets nieuws op die
schijven, en zet uw back-up terug op nieuwe schijven.

## Grotere schijven

Vervang schijven één voor één door grotere: Opslagbeheer > Schijven > **Vervangen** (de nieuwe schijf wordt gekopieerd terwijl
de pool beschermd blijft). Met SHR wordt de extra ruimte bruikbaar zodra genoeg schijven groter zijn - bijv. bij twee
schijven nadat beide zijn vervangen. Gebruik dan **Uitbreiden** voor de pool.

U kunt ook een schijf aan een pool toevoegen, of RAID 1 → RAID 5 → RAID 6 wijzigen, terwijl de pool in gebruik is.

## De schijven controleren

Opslagbeheer > Schijven toont gezondheid, temperatuur en gebruiksuren. De NAS voert regelmatig **gegevensopschoning** uit: hij
leest alles en controleert het aan de hand van de controlesommen, zodat stille fouten worden gevonden voordat u de gegevens nodig hebt. De
pagina van de pool toont het laatste resultaat, en u kunt er daar met de hand een starten.

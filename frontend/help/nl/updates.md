# Updates en teruggaan

## Bijwerken

**Configuratiescherm > Bijwerken en herstellen**: toont de geïnstalleerde versie en of er een nieuwere is, met wat er veranderd is.
**Nu bijwerken** installeert hem; de webinterface start opnieuw en u meldt u na een minuut opnieuw aan.

- Zet **automatische updates** aan: dagelijks of wekelijks, op een tijd dat niemand de NAS gebruikt (hij wacht zolang er een back-up,
  herstelopbouw of scan loopt). Vink *Ook Debians systeemupdates installeren* aan om het onderliggende besturingssysteem ook actueel
  te houden - aanbevolen; Beveiligingsadviseur waarschuwt als er Debian-beveiligingsupdates klaarstaan.
- Elke update is **ondertekend**; de NAS weigert een update die dat niet is.

Uw bestanden en instellingen blijven behouden. Apps uit Pakketcentrum worden apart bijgewerkt: Pakketcentrum > Geïnstalleerd > **Alles bijwerken**,
of elke nacht vanzelf als u **Automatisch bijwerken** inschakelt in Pakketcentrum > Instellingen.

## Als een update misgaat

Vóór elke update slaat de NAS een **herstelpunt** van het systeem op (niet van uw bestanden).

- **Automatisch**: als de webinterface na een update niet terugkomt, gaat de NAS uit zichzelf terug naar het herstelpunt
  en laat u dat weten.
- **Met de hand**: Configuratiescherm > Bijwerken en herstellen > **Terug naar een eerdere versie**. Of, als u de webinterface
  niet kunt bereiken, op de console van de NAS: `sudo /usr/lib/cynthology/rollback list`, daarna
  `sudo /usr/lib/cynthology/rollback restore <point>`.

De twee meest recente herstelpunten worden bewaard.

## Updatekanaal: stabiel of een ontwikkelbranch

**Stabiele versies** zijn de standaard en aanbevolen: elke versie is ondertekend met de releasesleutel van Cairnstone,
en de handtekening wordt gecontroleerd voordat er iets wordt geïnstalleerd.

Om te testen kan een beheerder in plaats daarvan een **ontwikkelbranch** van de repository RusTus/cynthology volgen
(Configuratiescherm > Update en herstel > *Updatekanaal*). De lijst met branches komt live van GitHub.

- Ontwikkelversies zijn **experimenteel en niet ondertekend**. Ze worden via HTTPS rechtstreeks van GitHub gedownload en
  gecontroleerd dat het precies de getoonde commit is – verder staat niets ervoor in. De updatepagina markeert ze duidelijk.
- Op een branch worden updates herkend aan de **commit**: een nieuwe commit is een update, ook bij hetzelfde
  versienummer. De geïnstalleerde versie toont branch en commit (bijv. `1.6.0-dev.6a2b93a`).
- Het gekozen kanaal blijft behouden bij updates, herstel en herstarts. Er wordt niets geïnstalleerd totdat u op
  *Ontwikkelversie installeren* drukt (of `sudo cairnstone update` uitvoert).
- Wisselen behoudt instellingen, pakketten, opslagpools en gegevens. Voor elke update wordt een herstelpunt opgeslagen,
  en een versie die niet start wordt vanzelf teruggedraaid, net als bij gewone versies.
- Terug naar stabiel: kies *Stabiele versies* en druk op Bijwerken.
- Automatische updates installeren alleen ondertekende versies: zolang u een branch volgt, zijn ze gepauzeerd en
  installeert u ontwikkelversies zelf.

Op de opdrachtregel:

```
cairnstone channel                      # what's installed, the channel, and whether there's an update
cairnstone channel branches             # the branches on GitHub
sudo cairnstone channel branch main     # follow a development branch
sudo cairnstone channel stable          # back to stable signed releases
sudo cairnstone update                  # install the newest build of the channel
```

Een branch die is gemaakt voordat er updatekanalen waren, toont de kanaalkeuze niet op zijn updatepagina. De
opdrachten hierboven werken daar toch (ook `sudo cynthology-channel stable` en `sudo cynthology-channel update`), dus
de weg terug naar stabiel blijft altijd open.

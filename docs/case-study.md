# Van AI-demo naar een app voor echte klanten, in 7 stappen

*Case study: offerte-assistent voor installateurs. Stef de Heij, november 2026.*

## Het uitgangspunt

Een werkende demo: een chat op de website van een installateur die een aanvraag aanneemt, en een
dashboard waarop de installateur een conceptofferte ziet. Claude (het AI-model van Anthropic)
stelt de vragen en kiest regels uit de prijslijst; de prijzen rekent de software zelf uit, nooit
de AI.

Zo'n demo overtuigt in een gesprek, maar is niet klaar voor echte klanten. Er waren geen
automatische tests, nauwelijks beveiliging, geen grip op kosten, en niemand wist hoe goed de AI
antwoordde. Precies de vragen die een bedrijf stelt voordat het AI op zijn website zet.

## De 7 stappen

| # | Stap | Wat het oplevert |
|---|---|---|
| 1 | **Tests** | 199 automatische tests: prijsberekening, foutafhandeling, privacy van de logs. |
| 2 | **Automatisch testen (CI)** | Elke wijziging wordt automatisch getest; onderdelen van anderen staan vast op één exacte versie. |
| 3 | **Softwarepakket (Docker)** | Draait zonder beheerdersrechten, controleert of het nog werkt, en wordt gescand op bekende beveiligingslekken. |
| 4 | **Robuustheid** | De app logt niets van wat klanten typen en geen IP-adressen. Limieten per bezoeker, een kostengrens per gesprek en per dag, en een vaste vragenlijst als de AI uitvalt, zodat de klant zijn aanvraag toch kan afmaken. |
| 5 | **AI-toetsen (evals)** | 22 testgesprekken die meten of de AI goed antwoordt, beoordeeld door code en door een tweede AI. |
| 6 | **Servers en uitrol** | Google Cloud Run in Nederland, vastgelegd als code (Terraform), op een paar eenmalige handelingen na. Elke wijziging die alle tests doorstaat, gaat automatisch live. Inloggen gebeurt met een tijdelijk identiteitsbewijs in plaats van een opgeslagen sleutel. |
| 7 | **Monitoring** | Een dashboard en e-mailwaarschuwingen: app onbereikbaar, fouten, AI valt uit, ongewoon gebruik. |

## De cijfers

| | |
|---|---|
| Kwaliteit van de AI | van 42 naar **44 van 44** goed (22 testgesprekken, elk twee keer beoordeeld) |
| AI-kosten | ongeveer **$0,15** voor een gemeten gesprek van 7 berichten; een toetsronde kost ongeveer $1 |
| Van wijziging tot live | ongeveer **2 minuten**, inclusief tests, scan en controle van de nieuwe versie |
| Opgeslagen sleutels en wachtwoorden (code, GitHub, cloud) | **0** |
| Servers bij weinig bezoekers | vrijwel gratis: de app draait alleen als er bezoekers zijn |

## Wat er misging, en wat ik ervan leerde

**Ook een AI-beoordelaar moet je testen.** De toetsen keurden eerst goede antwoorden af. Een vraag
aan de beoordelaar heette `herhaling`; die las "ja" als "er wordt iets herhaald", dus precies
omgekeerd. Daarna sprak het goedkopere model soms zijn eigen uitleg tegen. Na duidelijkere vragen
en een sterker beoordelingsmodel test ik nu met vijf opzettelijk slechte antwoorden of de
beoordelaar die ook echt afkeurt.

**Meten maakt verbeteren concreet.** De toetsen vonden één echte zwakte: bij een vage vraag ("ik
heb een probleem met de verwarming") stelde de AI drie vragen tegelijk, terwijl de regel hooguit
twee is. Na één gerichte aanpassing van de instructies ging dat goed, en in de andere
testgesprekken werd niets slechter.

**Limieten in het geheugen zijn geen harde grens.** De kostengrens en de limieten per bezoeker tellen
opnieuw vanaf nul als de server herstart. Ze stoppen een ontspoord gesprek, geen vastberaden
misbruiker. De harde grens is de bestedingslimiet bij Anthropic zelf. Dat staat ook eerlijk in de
documentatie.

**De cloud heeft eigen regels.** Cloud Run reserveert sommige adressen die op een "z" eindigen,
waardoor de standaard-gezondheidscheck van buitenaf onbereikbaar was, en de eerste automatische
uitrol verwees naar een verkeerde kopie van de app. Beide kwamen boven voordat er bezoekers waren.
Sindsdien krijgt een nieuwe versie pas bezoekers als ze van buitenaf gecontroleerd is; anders
blijft de vorige draaien.

## Wat ik voor een echte klant nog zou doen

- **Privacy (AVG):** een privacyverklaring en bewaartermijnen. De servers staan in Nederland,
  maar de chatteksten gaan voor de AI naar Anthropic in de VS, en Cloud Run bewaart IP-adressen van
  bezoekers 30 dagen. Dat hoort in de verklaring, met verwerkersovereenkomsten.
- **Transparantie:** in de chat duidelijk melden dat de klant met AI praat.
- **Een echt dashboard voor de installateur:** met inlog, aanvragen die worden opgeslagen en
  doorgestuurd, en prijzen die ook bij een aangepast aantal op de server worden nagerekend.
- **Limieten in een database**, zodat ze een herstart overleven.
- **Lagere kosten:** de vaste instructies laten cachen en kortere antwoorden van de AI.
- **Toetsen met echte gesprekken** (geanonimiseerd) zodra die er zijn; de huidige 22 zijn
  zelfgeschreven.

---

Code, tests, toetsen en infrastructuur: [github.com/StefdeHeij/offerte-assistent](https://github.com/StefdeHeij/offerte-assistent)

# AI-kontroll v2.6

Kontrollpanel och Windows-agent för ett lokalt LM Studio-API, med en MacBook som klient. Agenten styr modelladdningen via LM Studios Python-SDK och mäter GPU-minne med `nvidia-smi`. Den historiska referensen är Ryzen 5 3600, RTX 3060 Ti 8 GB och 32 GB RAM. Den nya testdatorn har i5-9600K, RTX 3070 Ti 8 GB + RTX 3060 Ti 8 GB och 64 GB RAM. Modeller ingår inte i kodpaketet.

## Slutförd jämförelse med två GPU:er

[Projektplan](docs/project-plan.md) och [resultatsammanfattning](docs/dual-gpu-results.md) beskriver den slutförda jämförelsen och modellernas begränsningar. Alla nya jämförelsekörningar använder båda korten; den gamla säkerhetskopian används som oförändrad referens. Ingen modell är godkänd för automatiska kandidatbeslut.

`windows-agent/experiment.py` kör en uttryckligen vald profil med separat CPU-/GPU-vakt, oförändrat v2-facit och fullständiga privata resultat utanför Git. `telemetry.py` mäter varje kort med UUID; äldre paneldata visar kortet med minst ledigt minne och behåller också listan över samtliga kort.

På den förberedda datorn finns Python-miljön i den överordnade mappen `runtime`, modellernas versions- och checksummeförteckning i `model-downloads.json` och resultat i `experiments/dual-gpu-20261017`. CPU-läsaren måste köras som administratör. Källkoden finns i detta repos `monitoring/cpu-monitor.ps1`; den använda runtime-kopian ligger i den överordnade mappens `monitoring` och publicerar `cpu-latest.json` där. Den läser endast CPU-sensorer genom den befintliga FanControl-installationen.

Testfilen kan anges med `--suite-file`. Experimentverktygen är bundna till den förberedda datorns privata testfil, modellmanifest och Strata-konfigurationer. En ny klon kan därför användas för kodgranskning och syntetiska tester men startar inte jämförelsen utan dessa lokala förutsättningar. Privata prompter, facit, fullständiga modellsvar, diskrapporter och modellfiler distribueras inte. `scripts/package.py` bygger den vanliga agenten; experimentverktyg och statusvy körs från källkoden.

Exempel från kodmappens rot, efter att CPU-vakten och LM Studios lokala server startats:

```powershell
..\runtime\Scripts\python.exe windows-agent\experiment.py gemma-reference
..\runtime\Scripts\python.exe windows-agent\experiment.py qwen38-q4
..\runtime\Scripts\python.exe windows-agent\experiment.py qwen38-q4 --extended --reasoning on
..\runtime\Scripts\python.exe windows-agent\experiment.py qwen38-q4 --stability-minutes 30
```

Använd bara en körning åt gången. Reasoning-jämförelsen och stabilitetskörningen görs efter faktagranskning och profilval, enligt planen. Den ordinarie adaptiva GPU-optimeraren används inte för denna jämförelse.

En separat avgränsad kö kan övervakas med `windows-agent/campaign.py run <resultatmapp>` när en privat `plan.json` och frysta testfiler har förberetts. `status <resultatmapp>` visar läget och `stop <resultatmapp>` sparar STOP. Övervakaren kan avbryta även ett fastnat barnanrop, begränsar planen till högst90försök/sex timmar och sparar alla misslyckanden. Efter varje etapp krävs ett dokumenterat faktagranskat beslut för att utöka planen. En uttrycklig återupptagning behåller ursprunglig deadline och försöken; STOP återställs separat och journalförs med `clear-stop`. Säkerhetsstopp ska undersökas före beslut om återupptagning. Ingen automatisk omstart installeras.

Strata startas med `windows-agent/strata_loader.py --context 8192` efter dess installation; startvakten kontrollerar båda korten även under laddningen. Därefter körs `experiment.py strata`. För den separata reasoning-omgången startas laddaren med `--context 16384`. Modellens ursprungliga installationskonfiguration skrivs inte över.

`Start-Local.cmd` öppnar den vanliga panelen på loopback-adressen.

## Funktioner

- API-kontroll, egna prompter, svarstid och tokenstatistik.
- GPU-optimering: adaptiv GPU-offload, batchstorlek och verifierbar KV-cache, följt av JSON-kontroller.
- Separat kvalitetstest med en JSON-fil med uppgifter, schema och lokalt facit.
- Kö för upp till 20 modeller. Alla laddade modeller ejectas och urladdningen verifieras före nästa modell.
- Sparade profiler per modell, historik och jämförelse av kompletta kvalitetstester med samma testfil och protokoll.
- Lokal Windows-panel och valfri Mac-hjälp. Panelen behöver inga externa typsnitt eller CDN-resurser.

## Starta på Windows

1. Installera Python 3.10 eller senare och LM Studio. Starta LM Studios API på port 1234. Modellerna ska redan vara nedladdade.
2. Öppna `windows-agent` och dubbelklicka på `Start-Windows.cmd`. Första starten installerar LM Studios Python-SDK. Panelen öppnas på `http://127.0.0.1:8765`.
3. För åtkomst från en Mac, starta agenten med `Start-Windows.cmd --listen DIN-IP`. Ersätt `DIN-IP` med IPv4-adressen som `ipconfig` visar för Windows-datorns aktiva nätverkskort.
4. Öppna `http://DIN-IP:8765` på Macen och ange innehållet i `windows-agent/agent-token.txt` i **Anslutningshjälp**. Välj native API och kontrollera API.

Om du redan ändrat programfilerna manuellt: stäng agenten, packa upp hela det nya paketet i
samma mapp och ersätt programfilerna. Behåll `.venv`, `agent-token.txt`, personliga testfiler,
`recommended.json`, `recommendations.json`, `test-history.json`, dess backup och `history/`.
Paketet innehåller inga sådana privata filer och skriver inte över dem.

Felsök först lokalt på Windows via `http://127.0.0.1:8765` och sedan på Mac via nätverksadressen.
Om den lokala sidan fungerar men Macen inte når Wi-Fi-adressen, kontrollera Windows-brandväggens
regel för agentens Python på det aktuella hemnätverket samt att datorerna inte ligger i ett isolerat gästnät.
Om sidan öppnas men visar 401, ange agentens token i Anslutningshjälp.
Ett LM Studio-fel efter anslutning felsöks separat mot dess lokala API på port 1234.

Om Windows-datorn har en annan lokal IP-adress, öppna PowerShell i `windows-agent` och kör följande med den aktuella adressen:

```powershell
.\Start-Windows.cmd --listen DIN-IP
```

`--port` ändrar agentporten och `--lm-port` ändrar LM Studios lokala API-port. Om LM Studio kräver en egen API-token, sätt miljövariabeln `LM_API_TOKEN` före starten. Den är skild från agentens token.

Agenten behöver normalt inga administratörsrättigheter. Tillåt vid behov nätverksåtkomst på ditt privata hemnätverk. LM Studio nås av agenten via loopback. Agenten skapar ingen internet-tunnel.

Pausa ditt Java-program och andra LM Studio-anrop under testerna. Låt Windows och agenten vara igång. Kön fortsätter även om MacBookens flik stängs. Avsluta agenten med Ctrl+C och låt återställningen bli klar.

## Välj testtyp

1. Kör **GPU-optimering · hitta inställningar** för varje modell först. Välj en modell eller flera modeller i kö.
2. Kör sedan **Kvalitet · jämför modeller med facit** med samma kvalitetstestfil för alla modeller. Varje modell använder sin sparade profil; GPU-sökningen upprepas inte.
3. Granska poäng, kritiska fel, svar och svarstid. Fria motiveringar har heuristiska kontroller och behöver också granskas manuellt.

GPU-testet börjar vid 0 % offload när VRAM-mätning finns, förfinar nära minnesgränsen och stannar även vid tydliga hastighetsfall, 100 % eller 24 GPU-steg. Minst 384 MiB ledig VRAM krävs när minnet mäts. Utan mätning används begränsade profiler. SDK-andelen är inte ett uppmätt exakt antal GPU-lager. Testet kan inte garantera bästa inställningar för längre indata eller samtidiga anrop.

Kvalitetstestet mäter de valda arbetsuppgifterna, inte generell intelligens. Tekniskt ofullständiga körningar utesluts från jämförelsen. Facit granskas lokalt av agenten och skickas inte som prompt. Välj **Reasoning för kvalitetstestet → Av** för ett separat protokoll utan reasoning, eller behåll modellens standard för tidigare protokoll.

Personliga testfiler ingår **inte** i detta kodpaket. Behåll din befintliga `job-quality-v1.json` separat. Spara nya personliga testfiler i en lokal `private-data`-mapp, som Git ignorerar. Formatet `ai-kontroll-quality-v1` valideras i `windows-agent/quality.py`; syntetiska exempel finns i `tests/quality_test.py`.

## Lokala filer och privat data

Separata arbetsprofiler för kvalitetstest ligger i `windows-agent/working-profiles.json`.
Panelens **Arbetsprofil för kvalitetstestet** visar dem per exakt modellnyckel.
Originalvalet använder fortsatt `recommendations.json`. En vald profil skickas som
`workingProfileId`; agenten verifierar hela laddningskonfigurationen med SDK och
sparar profilens ID, namn och faktiskt använda inställningar i resultat och export.
Saknad profil eller avvikande budget/reasoning stoppar testet utan reservval.
Profilvalet gäller en modell och kör ingen GPU-optimering.

Filen är privat och ignoreras av Git och distributionspaketen. Exempel med en
syntetisk modellnyckel:

```json
{
  "publisher/model": {
    "conservative": {
      "name": "GPU 25 % · kontext 8192 · reasoning av",
      "config": {"gpu": {"ratio": 0.25}, "contextLength": 8192, "evalBatchSize": 256},
      "generation": {"temperature": 0, "seed": 42, "maxTokens": 4096, "reasoning": "off", "outputMode": "schema"}
    }
  }
}
```

Kvalitetstest v2 och dess separata graderingskategorier beskrivs i [docs/quality-next-version.md](docs/quality-next-version.md).
V2 är en separat testfil; befintliga v1-filer, facit och resultat bevaras.

| Fil i `windows-agent` | Innehåll |
| --- | --- |
| `agent-token.txt` | Agentens autentiseringstoken. |
| `recommended.json` | Senaste godkända GPU-rekommendationen. |
| `recommendations.json` | Senaste godkända profil per modell. |
| `test-history.json` | Senaste 20 avslutade jobb, inklusive kvalitetstest och råa svar. |
| `history/runs/` | Arkiv med avslutade jobb från v2.6, inklusive testdefinitionen för nya kvalitetstest. |
| `test-history.json.bak` | Föregående läsbara historik. |
| `.venv` | Lokal Python-miljö. |

Dessa filer skapas lokalt och ignoreras av Git. Behåll dem vid programuppdatering och gör en separat privat säkerhetskopia om du vill bevara resultat och inställningar. Kvalitetstestet skriver inte över GPU-rekommendationerna. En avbruten kö återupptas inte automatiskt efter agentomstart.

Panelen skickar API-anrop till din konfigurerade lokala server. Vanliga promptresultat och serveradress kan sparas lokalt i webbläsaren; token hålls i minnet. Modellnedladdning och SDK-installation kan behöva internet, men modellen körs lokalt.

Den lokala panelen fungerar direkt. För en separat hostad panel, sätt miljövariabeln `AI_KONTROLL_SITE_ORIGIN` till panelens exakta HTTPS-ursprung före agentstart.

## Mac-hjälp vid anslutningsproblem

Öppna Terminal i `local-help` och kör:

```bash
python3 bridge.py --server http://DIN-IP:8765
```

Panelen öppnas på MacBookens `http://127.0.0.1:8765`. Ange Windows-agentens token i Anslutningshjälp. Mac-hjälpen behöver inga externa Python-paket. Detaljer finns i `local-help/LAS-MIG.txt` och `windows-agent/LAS-MIG.txt`.

## Projektstruktur

| Mapp | Innehåll |
| --- | --- |
| `dist` | Statisk panel: HTML, CSS och JavaScript. Källa för de gemensamma panelresurserna. |
| `windows-agent` | Windows-server, GPU-optimering, kvalitetstest och körbar panelkopia. |
| `local-help` | Mac-brygga och körbar panelkopia. |
| `tests` | API-, panel-, historik-, optimerings-, behörighets- och kvalitetstester. |
| `scripts` | Bygger distributionspaket från källkoden. |

Ändra panelresurserna i `dist` och kör paketeringsskriptet för att synkronisera kopiorna.

## Validera och bygga

Kör från projektets rot med Node.js och en aktiverad virtuell Python-miljö (3.10 eller senare):

```bash
python3 -m pip install -r windows-agent/requirements.txt
node --test tests/api.test.mjs tests/optimizer.test.mjs tests/history.test.mjs tests/panel.test.mjs tests/reasoning.test.mjs
python3 -X utf8 -m unittest discover -s tests -p '*_test.py'
python3 scripts/package.py
```

På Windows kan `python3` ersättas med `py -3`. Testerna använder syntetiska data och SDK-testdubblar; de kräver ingen fysisk GPU eller körande LM Studio-server. Faktisk GPU-prestanda och Windows-start behöver även verifieras på Windows-datorn.

Paketeringsskriptet synkroniserar panelresurserna, säkerställer Windows-radbrytningar i startskriptet och bygger Windows- och Mac-zipfiler i `dist`. Fasta fillistor utesluter token, resultat och personliga testfiler. Genererade zipfiler ignoreras av Git och kan byggas igen.

## Ändrat i v2.4

Modellval, modellkö, historik och öppnade resultat visar unika modellnycklar.
Nya agentresultat sparar även modellfil och kvantisering när API:t anger dem.
Äldre sparade jobb kan identifieras med sin redan sparade modellnyckel.

Om ingen av de tre första JSON-kandidaterna klarar både test och minnesmarginal,
och någon faller bort på minne, provas upp till tre andra tidigare uppmätta
profiler. Agenten stannar vid första godkända reservprofilen. Gränsen på
384 MiB sänks inte. Saknad VRAM-mätning stoppar vidare profiltester.

Validering: 23 Node.js-tester och 39 Python-tester (62 totalt). Regressionen
simulerar minnestillväxt under JSON-prov vid 22–23 % offload och bekräftar
att en godkänd 20 %-profil väljs. Stoppsignal, tappad kontakt och saknad
VRAM-mätning testas också. Faktisk GPU-prestanda måste mätas på Windows.

## Ändrat i v2.5

Kvalitetssvar med `finish_reason=length` visas som **Tokengräns** och får ingen facitpoäng eller kritiska facitfel. Körningen utesluts från modelljämförelsen. Äldre sparade resultat får samma korrigering vid visning; svar, tokenstatistik och faktiskt modellläge bevaras.

Under Testtyp Kvalitet finns en separat tokenbudget: testfilens värde (standard), 2048 eller 4096 token inklusive reasoning. Samma val används för hela kön. Filen ändras inte på disk; den effektiva budgeten ingår i hash och jämförelseprotokoll. Det vanliga promptfältets tokenbudget påverkar inte kvalitetstestet.

Underlag, reasoning och JSON-svar måste rymmas i den sparade kontexten. Optimera först med 8192 kontext-token om den tidigare kontexten är för liten. Reasoning följer modellens standard på OpenAI-endpointen. Högre budget kan ge längre testtider och garanterar inte att alla svar blir färdiga.

Validering: 25 Node.js-tester och 42 Python-tester (67 totalt). Regressioner täcker tomma eller delvis färdiga svar vid tokengränsen, gammal felaktigt poängsatt historik, gemensamt budgetval, oförändrat facit och återställning utan ändrade GPU-rekommendationer. Tester använder en simulerad LM Studio-server och SDK; fysisk GPU-prestanda mäts på Windows.


## Ändrat i v2.6: export och kontextdiagnostik

Klicka **Exportera resultat** efter Kontrollera API i den uppdaterade lokala
Windows-panelen. En JSON-fil innehåller alla arkiverade och senaste Windows-jobb,
modellsvar, facit, testdefinitioner och inställningar. Den synliga listan har fortfarande
20 poster. Äldre resultat som redan försvunnit ur listan kan inte återskapas.

För historik från äldre agentversioner: välj samma kvalitetstestfil före exporten.
Den bifogas bara till matchande hash; saknade testdefinitioner markeras i exporten.
Nya kvalitetstest sparar själva den effektiva testfilen, inklusive vald tokenbudget.
Exporten startar inga AI-anrop och innehåller inga anslutningsinställningar eller
autentiseringstoken. Prompter och svar kan däremot innehålla privata uppgifter.

Använd `ai-kontroll-report-v1` för fortsatt analys. `runs` innehåller råresultat,
`suites` testdefinitioner per hash, `warnings` eventuella luckor. `delivery` och
`diagnostics` beskriver leveransfel separat från de bevarade facitpoängen.
Kontextgränsen identifieras när indata + utdata når den sparade kontexten enligt
API:ts mätvärden. En avbruten körning med VRAM-fel behåller det ursprungliga felet.

Historiken sparas med flush/fsync och atomiskt filbyte samt en föregående kopia.
Om historiken är skadad används en läsbar backup när den finns. Skadade original
bevaras före nästa skrivning och exporten visar en varning. Arkivet och backupen
ligger på samma disk och ersätter inte en extern säkerhetskopia.

Äldre filer kan exporteras utan att starta agenten:

```bash
python3 scripts/export_results.py --history windows-agent/test-history.json --suite private-data/job-quality-v1.json --output private-data/ai-kontroll-report.json
```

Uppdatera programfilerna när inga tester körs och behåll `history/` samt befintliga
privata filer. Bygg Windows-zip med `python3 scripts/package.py`.
Den separat hostade panelen uppdateras inte av denna GitHub-ändring.
Testerna använder syntetiska data; programmet behöver även verifieras på Windows.

Validering för v2.6: 27 Node.js-tester och 49 Python-tester (76 totalt), samt verifierad paketering.

## Reasoning av för kvalitetstest i v2.6

Reasoning-valet gäller uppvärmningen och varje uppgift, för en modell eller en kö.
Uppgifter, schema, facit, tokenbudget och sparade GPU-profiler behålls.
Agenten använder fortfarande `/v1/chat/completions` med JSON-schema och skickar
`reasoning_effort: "none"` för Av. Detta stöds från LM Studio 0.4.8:
https://lmstudio.ai/changelog/lmstudio/lmstudio-v0.4.8
Native-fältet `reasoning: "off"` används inte på denna endpoint.

Modellen måste annonsera stöd för `off` via `/api/v1/models`. Kontrollen sker
före laddningsändringar, och hela kön kontrolleras före första urladdningen.
Varje svar måste dessutom rapportera 0 reasoning-token utan reasoning-text.
Saknad statistik eller genererad reasoning avbryter körningen och gör den
icke jämförbar; reasoning döljs inte som ersättning för avstängning.

Körningarna sparar `generation`, `reasoningCapabilities` och varje anrops
`requestSettings`, inklusive seed, temperatur, tokenbudget, schema och
`reasoning_effort`. Uppvärmningen använder fortsatt 256 token. SDK-bekräftad
laddningskonfiguration finns i `selectedConfig`. Protokollet
`quality-v1-schema-off-reasoning` hålls åtskilt från tidigare
`quality-v1-schema-default-reasoning`; standardläget skickar inget nytt
reasoning-fält. Personliga testfiler och profiler ska ligga kvar lokalt.

Starta om den uppdaterade agenten när den är ledig, ladda om panelen och
tryck Kontrollera API för att aktivera valet. Agentversionen är fortsatt 2.6,
och stödet annonseras separat som `windows_agent.qualityReasoning`.
Panelkällan är `dist/`; paketeringsskriptet synkroniserar till Windows och
Mac-hjälpen. Den separat hostade panelen uppdateras inte automatiskt.

Validering av tillägget: 61 Python-tester och 30 Node.js-tester passerar.
UTF-8-läget i testkommandot behövs även för äldre testfixturer på Windows.

## Kvalitetsfacit v2 i agent 2.6

En separat testfil kan ange `gradingVersion: 2`. Varje facitregel anger
`category: "format"`, `"facts"` eller `"timeAndRules"`. Fria motiveringar
använder `kind: "manual"` och får inga automatiska poäng; deras `passed`
är `null`. V2 tillåter inte nyckelordsregler för att godkänna innebörden.
Panelen visar kategorier och återstående manuella kontroller. Även 100/100
automatiska poäng lämnar fri text för manuell granskning.

V1 graderas som tidigare. V2 får separat protokoll och filhash; privata
testfiler och tidigare resultat skrivs inte om. Exporten bevarar den
exakta testdefinitionen, kategoripoäng och manuella granskningspunkter.
Starta om agenten när den är ledig och ladda om panelen innan en v2-fil
väljs. Panelen kräver att agenten annonserar stöd för facitversion 2.
Syntetiska regressionstester finns i `tests/quality_v2_test.py`.
Förberedelsen kör inga nya modeller.

Validering: 74 Python-tester och 33 Node.js-tester (107 totalt) passerar.
V2-regressionerna använder syntetiska data och inga riktiga modellanrop.

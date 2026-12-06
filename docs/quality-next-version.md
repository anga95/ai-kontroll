# Kvalitetstest v2 och bevarad v1

V1-filer och resultat bevaras. V2 förbereds i en separat lokal testfil med nytt id, kanonisk SHA-256 och `gradingVersion: 2`. Filformatet heter fortfarande `ai-kontroll-quality-v1`; dess namn är inte testets versions-id. Privata annons- och profiluppgifter ingår inte i Git eller distributionspaketen.

## Tre separata kontrollkategorier

- `format`: strikt JSON/schema och exakta formatfält.
- `facts`: dokumenterade uppgifter, belägg och kravtäckning.
- `timeAndRules`: kalenderperioder, kravgränser och statusregler.

V2-regler måste ange kategori. Entydiga strukturerade värden kan kontrolleras automatiskt. Fria motiveringar och semantisk kravtäckning använder `kind: "manual"`, noll poäng och `passed: null`. Nyckelordsreglerna `concepts`, `absent` och flaggan `review` tillåts inte i v2. Automatiska 100 poäng godkänner inte fri text; resultatet redovisar `scoreKind: "automated_only"` och `semanticApproval: "pending_manual_review"` när manuella kontroller återstår.

Teknisk jämförbarhet kräver fortsatt kompletta svar och minnesmarginalen 384 MiB. Den anger inte att manuell granskning har godkänt innebörden. V2 använder protokoll `quality-v2-schema-<reasoning>-reasoning`, åtskilt från v1. Exporten bevarar källfil, hash, kategoripoäng och manuella kontrollpunkter. Agentens stöd annonseras som `qualityGradingVersions: [1, 2]`; panelen vägrar starta en v2-fil med äldre agentkod.

## Kalenderperiod, arbetstidsandel och heltidsmånader

Textkontrollen kan godkänna en motivering som återger kalenderperioden och arbetstidsandelen, men samtidigt gör en felaktig eller obelagd omräkning till heltidsmånader. Att de förväntade orden finns räcker inte för att verifiera slutsatsen.

Det lilla v2-fallet frågar efter kalenderlängd och arbetstidsandel i separata fält. Sex kalendermånader med 50 procent testning ska ge sex månader och 50 procent. Ingen heltidsomräkning efterfrågas. Den fria motiveringen granskas även om båda strukturerade värden är rätt; den får inte samtidigt ersätta yrkeserfarenheten med tre kalendermånader.

## Status för flerårig testerfarenhet

Småfallen har ett uttryckligt krav på minst två år (24 kalendermånader). En uttryckligen känd total på endast sex månader ger `ej uppfyllt`. Sex dokumenterade månader med okänd tidigare erfarenhet ger `okänt`. Yrkesmässig testning härleds inte från arbetsgivare, utbildning eller programmeringsarbete; tre separata fall fångar detta. Noll dokumenterade månader betyder inte att personens verkliga total är noll.

Den fullständiga annonsuppgiften behåller ordet *flerårig* utan att hitta på en exakt tvåårsgräns. Extraktionsfacitet kompletteras med uttryckliga krav i löptexten, med källcitat för manuell kontroll. Teknik som beskriver arbetsmiljön och villkorade anställningskrav görs inte automatiskt till ovillkorliga erfarenhetskrav. Förväntade fria formuleringar är referenssvar, inte exakta strängfacit.

Förberedelsen verifieras med lokala graderings- och paneltester samt referenssvar. Den startar inga modelltester.

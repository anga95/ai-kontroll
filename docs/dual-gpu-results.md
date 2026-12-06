# Modelljämförelse 2026-10-17

Mätning på i5-9600K, 64 GB RAM, RTX 3070 Ti 8 GB och RTX 3060 Ti 8 GB tillsammans. Separata GPU-minnen är inte ett gemensamt 16 GB-minne. Historiken kommer från en annan CPU/RAM-konfiguration och isolerar därför inte effekten av det extra grafikkortet.

## Val och begränsning

Qwen3.8-Flash-Next-GSQ-RCO IQ2_XS via Strata med reasoning high/on valdes för fortsatta experiment med egen faktagranskning. Kontext 16384, gemensam generationsbudget 8192 inklusive reasoning, temperatur 0 och seed 42.

Första kompletta kvalitetsprovet gav 100 automatiska poäng, noll kritiska automatfel och 13/13 kontroller vid Codex-granskning. Båda upprepade kandidatbedömningarna under belastning avslog däremot felaktigt okänd tidigare testerfarenhet. En av dem förnekade även uttryckligt stöd för automatiserade tester. Det första resultatet är därför ingen garanti för tillförlitliga upprepningar. Ingen profil är godkänd för automatisk kandidatbedömning eller bortval av jobb. Granskningen är gjord av Codex, inte ett mänskligt godkännande.

## Utvalda profiler

| Profil och omgång | Automatpoäng | Kritiska automatfel | Codex-kontroller | Sammanlagd API-tid |
| --- | ---: | ---: | ---: | ---: |
| Flash-Next IQ2_XS, reasoning på, första kvalitetsprov | 100 | 0 | 13/13 | 18,4 min |
| Flash-Next IQ3_S, reasoning på, uppföljning | 97,8 | 1 | 12/13 | 22,0 min |
| Gemma 4 26B-A4B Q4, reasoning av, utökad kontext | 97,4 | 2 | 11/13 | 8,0 min |

IQ3_S behöll felet kring okänd erfarenhet och krävde mer RAM. Gemma är ett snabbare utkastalternativ med kvarvarande sakfel. IQ2 med reasoning av i utökad kontext gav endast 7/8 giltiga JSON-svar och räknas inte som ett fullständigt jämförbart prov. Alla misslyckade försök har bevarats privat; inga dolda omkörningar användes.

## Hållbar belastning

IQ2 kördes i 30,52 minuter med 13 giltiga JSON-svar, inga API-/schemafel och inga termiska stopp eller flaggor. Högsta CPU-temperatur var 73 °C, GPU-kärnorna 65 °C respektive 45 °C. Minsta lediga GPU-minne var 1662 respektive 2030 MiB och minsta tillgängliga RAM 20,18 GiB.

Extra temperaturloggning började ungefär fem minuter in: 3070 Ti-hotspot nådde 73,59 °C och minnestemperaturen 76 °C; 3060 Ti-hotspot nådde 55,13 °C, utan tillgänglig minnestemperatur. Dessa extra sensorer täcker bara en del av provet. Hårdvaruprovet godkändes; det innebär inte godkänd semantisk kvalitet. FanControl-inställningarna ändrades inte av agenten.

## Reproducerbarhet

Oförändrat jobbkompassen-quality-v2 med åtta fall. Huvudomgången använde kontext 8192 och generationsbudget 4096, reasoning av. Finalisternas av/på-jämförelse använde 16384/8192 i båda lägena, med separat uppvärmning. Facit och granskningsanvisningar skickades aldrig till modellen. LM Studio använde styrd generering, Strata validering efter generering; skillnaden ingår i begränsningarna.

LM Studio 0.4.26.0 med CUDA 12 llama.cpp 2.60.0; Strata-källkod `477ac13cbe8e582c20484871ce459d20d82df09d`, engine 0.1.45 CUDA 13 sm86. Modell- och runtime-versioner låstes under jämförelsen. Fullständiga modellhashar, anrop, telemetri och granskningsprotokoll ligger i privata experimentfiler utanför Git. Testets kanoniska SHA-256 är `391fb16a7ec5b33133e4569b0cfb6a4513c7d817d0c52c9bea4f04a2ad65053e`.

Åtta fall, ett seed och olika mängd upprepade prov ger begränsad, utforskande evidens. Nästa föreslagna arbete är att validera negativa erfarenhetsbeslut mot faktastöd och bevara okänd erfarenhet som okänd. Detta är inte implementerat i produktionsappen.

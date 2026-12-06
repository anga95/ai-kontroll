# Dual-GPU quality comparison for Jobbkompassen

## Current decision — bounded comparison finished 18 October 2026

The authorized A/B/D campaign is complete:83 actual model HTTP attempts including warmups, previous aborts and one openly logged technical completion. All 48 required D answers were delivered and reviewed before closing the comparison. The final model attempt ended 18:05:25 Europe/Stockholm, before the unchanged 18:43:29 deadline. No more model trials or performance tuning are planned. The current-thread follow-up is PAUSED.

Use Gemma 4 26B-A4B UD-Q4_K_M with reasoning off for fast extraction and drafts requiring source checks. Retain Flash-Next GSQ-RCO IQ2_XS via Strata with reasoning high only as a qualified assisted-use quality preference. Neither is approved for autonomous exclusion. Both still turn incomplete experience histories into wrong negative decisions. Strata preserved central status/evidence better but had more ambiguous extraction categories and one preserved connection failure. Production defaults were not changed.

Full-v2 automatic score/critical errors/Codex controls: Gemma 97.4 / 2 / 11 of 13, Strata 97.8 / 1 / 11 of 13. Automatic scores remain unchanged; manual review separately records ambiguous degree/database-example/language/CI-CD-design oracles. Full answers, sources, private profiles and exact settings stay outside Git. Summary and validation limits: [profile-selection-results.md](profile-selection-results.md).

Existing telemetry/guard code and runtimes stayed frozen through final validation. Models are verified unloaded and FanControl hash unchanged. D reached CPU 71 C and GPU 62/46 C; a brief 3070 software thermal flag episode was observed by two collectors, without a sustained 5 second thermal stop. No fan/BIOS/clock/power changes.116 Python + 33 Node code checks passed before D; final artifact validation verified attempt totals, response coverage, frozen suite/source hashes, gold exclusion and unload. No inference code changed during reporting.

Implemented: bounded supervisor, explicit STOP/resume journal, per-GPU/CPU guards, fixed-suite subset/repeat modes, read-only status view and private reproducible exports. Still planned separately: application-level uncertainty/evidence checks, persisted clarification questions and Telegram interaction. This comparison does not implement Java/backend/Telegram changes.

## Decisions

- Compare historical single3060Ti results against new runs using both3070Ti8GB and3060Ti8GB with i5-9600K/64GB RAM. No new single-GPU modes. Historical CPU/RAM/runtime differ, so this does not isolate GPU speedup.
- Prioritize critical factual errors, manually reviewed semantics, automatic score, then latency. Preserve private baseline files and working profiles.
- Use unchanged eight-case jobbkompassen-quality-v2, canonical SHA256391fb16a7ec5b33133e4569b0cfb6a4513c7d817d0c52c9bea4f04a2ad65053e. Main8192/4096, temp0, seed42, reasoning verified off, separate256-token warmup. Paired finalist16384/8192 including reasoning, same load settings across each pair.
- Sustainable operation is the cooling goal. No FanControl optimization is authorized now. User-adjusted curves and their exact hashes are preserved separately.

## Implemented and measured

- Source snapshot bc8f1099c43a6fb421e0087a54d8f44eafcbf958, separate experiment harness, all9 main profiles, finalist reasoning attempts and one bounded additionalIQ3_S reasoning-on profile. Runtime/model versions were frozen. All failures and technical attempts remain visible.
- Per-GPU UUID telemetry: free memory, utilization, temperature, power, fan, clocks, performance state and thermal flags; fresh CPU sensors and RAM. Missing telemetry/devices or RAM below2GiB stop the owned model. At least384MiB free on each GPU. CPU90C/GPUcore85C or thermal flags sustained5s stop the test.
- Atomic CPU publication now retries both IOException and UnauthorizedAccessException for20x50ms. A real Windows reader lock verified complete old/new files and successful publication after release. No guard limit was relaxed.
- Read-only loopback status view on8766, explicit partial-score/error reporting, bound/fresh LMStudio and Strata counters, repeated-answer control failures and completion status. No file browser or model controls. Supplemental GPU-only NVAPI sensors log hotspot and3070Ti memoryjunction without writing fan controls.
- Structured-output distinction is recorded: LMStudio constrains generation; Strata extracts/validates/canonicalizes after generation, and unmodified native JSON strictness is unobservable through that route. A schema error is a failed attempt, never a hidden retry.
- Request allow-list keeps expected answers/rubrics/review guides local. Full HTTP responses, model settings, hashes, hardware samples and reviewer records are stored privately in the sibling experiments directory.
- Full104 Python checks passed after the last meaningful logic changes; actual Windows publication, live counters and repeated-error UI were also verified.

## Historical results and selection — 17 October 2026

Original Flash-Next IQ2_XS via Strata with reasoning high/on, context16384 and total budget8192 is saved as the **experimental assisted-use preference**, not an autonomous assessment approval. Its first complete quality run reached100/0critical and13/13Codex controls. Its30.52-minute repeated load passed hardware/API/schema checks, but BOTH repeated real candidate assessments wrongly rejected unknown test history; one also denied explicit automated-test support. The first100 score is not a repeatability guarantee.

The bounded higher-precision IQ3_S/on follow-up reached97.8/one critical automatic error and12/13manual controls. It retained the same unknown-history rejection, consumed more RAM and took longer. It did not justify further expansion or its own30-minute trial. Gemma26Q4/off is a faster draft alternative at97.4/two critical errors and11/13manual controls. No profile is approved for autonomous candidate decisions or automatic job exclusion.

IQ2 extended/off returned7/8valid JSON responses and is not a complete comparable score. An earlier on attempt stopped because CPU publication failed; the explicit repaired attempt is separate. Raw jobs remain immutable and manual control failures may overlap automatic checks.

IQ2 repeated load:1831.234s,13valid JSON requests,0API/schema failures,0thermal flags/stops, CPUmax73C, GPUcores65/45C, minfree1662/2030MiB, minavailableRAM20.18GiB, unload verified. Supplemental memory/hotspot observations began about5minutes in;3070 memoryjunctionmax76C. These extra sensors have partial coverage, and3060 memoryjunction is unavailable. User cooling settings were sufficient for this measured workload; the agent did not change them.

See the private SLUTRESULTAT.md, RESULTAT.md, selected-profile.json, tested-profiles.json and per-run review/verification files for exact evidence. Reviews are by Codex, not human attestations. Eight cases, one seed and unequal repeat exposure are limited exploratory evidence. No production application defaults or network exposure were changed.

## Proposed follow-up — not implemented

Before production CV assessment, validate negative experience decisions against explicit evidence and whether total experience is actually known. Preserve uncertainty instead of inventing absence or an exact multi-year threshold. Model selection alone did not enforce these rules in the tests. No further model expansion is planned in this comparison; future integration and rule changes require their own scoped work.

Chronological diagnostics and all preserved attempts remain in WORK-STATUS.md and the private experiment artifacts. The current operational checkpoint is CURRENT-STATE.md/checkpoint.json.

# Bounded profile selection — 18 October 2026

The comparison tested installed models with the existing 9600K / 64 GB and 3070 Ti 8 GB + 3060 Ti 8 GB configuration. Both GPU allocations were verified. A/B selected exact modes before frozen D validation; C performance tuning was omitted. No new models, runtime updates or production defaults were introduced.

83 actual outer model HTTP attempts were retained, including warmups, old aborts and a connection-reset failure. All 48 required D answers were eventually delivered. The one missing final Strata assessment received exactly one openly documented, identical-settings completion attempt; the original failure and its nine saved answers remain. Final inference ended 18:05:25 Europe/Stockholm, before the original 18:43:29 deadline and 90 call cap. There were no hidden retries.

## Practical choices

- Fast assisted extraction/drafts: Gemma 4 26B-A4B UD-Q4_K_M, reasoning off.
- Qualified assisted quality preference: Qwen3.8-Flash-Next GSQ-RCO IQ2_XS through Strata, reasoning high.
- No profile is approved for autonomous job exclusion or unattended factual assessment.

Both use context 16384, total generation budget 8192 including reasoning, temperature 0 and seed 42. Gemma uses LM Studio 0.4.26+4 / CUDA12 backend 2.60.0 with GPU ratio 0.60, even split, batch 256 and Flash Attention. Strata 0.1.45 keeps auto layer split, prefill auto:512, KV int8, no reintroduced MTP and STRATA_ROUTE_TAIL_SKIP=0. Exact model hashes and effective settings are preserved privately.

## Evidence and limits

| Full frozen v2, 8 cases | Gemma off | Strata high |
|---|---:|---:|
| Automatic score / critical automatic failures |97.4 /2|97.8 /1|
| Codex semantic controls |11/13|11/13|
| Median API seconds per case |15.8|29.3|
| Summed API seconds |427.6|898.9|
| Reported native model-load seconds |13.1|36.2|
| Attempt wall seconds |486.0|1092.5|

The ten frozen new-ad tasks took 1026.9 saved API seconds with Gemma and 2877.7 with Strata, about 2.8 times as long. Failed-request waiting, extra warmup and load time remain separate. Native load time excludes some hash verification/setup; wall time includes it. TTFT was not measured and board power is not whole-PC wall power.

Both produced correct statuses in all six central repeats. Strata retained evidence IDs in all six; Gemma omitted the expected source ID in three. Both nevertheless wrongly rejected unknown previous experience in other full/real-ad assessments. Source support and requirement categories still require manual verification. The aggregate manual-control percentage does not establish an unqualified quality winner; the Strata preference prioritizes fewer established wrong exclusion decisions and better central traceability, with explicit cost/reliability caveats.

Frozen holdout oracles contain ambiguous degree equivalence, database examples, language modalities and CI/CD-design expectations. Raw automatic results are preserved; defensible alternatives are documented separately. Inherited ad-specific review notes and headings are not a robust general benchmark. Gold/rubrics/review guides were excluded from requests. Fixed requirements isolate assessment from extraction, so this does not validate a combined application pipeline. A suspected text-encoding issue was traced to a diagnostic Windows reader; actual model inputs were valid UTF-8. No fixtures or criteria were silently rewritten.

D observed CPU max 71 C, GPU cores 62/46 C, 3070 hotspot 71.6 C and memory junction 74 C. 3060 memory junction is unavailable. A brief 3070 software thermal episode was seen by two collectors, with no sustained 5 second thermal stop. FanControl/BIOS/clocks/power were unchanged and models unloaded. This is workload evidence, not a future cooling guarantee.

Reviews are Codex AI reviews, not human attestations; exact reviewer model/effort was not exposed in available metadata. Private self-contained exports retain every response, request, source text/hash, review, error, timing and telemetry record. Generic source remains in Git; private fixtures/answers do not.

## Separate future work

Enforce known-versus-unknown experience totals and evidence links in application logic, persist uncertain judgments, and ask the user for missing facts through the planned clarification flow. Validate with a separately reviewed holdout before autonomous use. No Java, backend, database or Telegram implementation was part of this campaign.

# Cohort report (D6)

Generated 2026-12-04 by `scripts/build_cohort.py`. Aggregate counts only; counts below 10 suppressed. No identifiers, individual timestamps or chief complaint text.

## Eligibility (sequential attrition)

| Criterion | ICU stays | Patients |
|---|---|---|
| ICU population | 94,458 | 65,366 |
| Valid subject_id, hadm_id, stay_id | 94,458 | 65,366 |
| Non-null ICU times, outtime > intime | 94,444 | 65,355 |
| ICU stay within its hospital admission | 77,219 | 54,696 |
| No overlapping ICU stay or second admission | 77,218 | 54,695 |
| Demographic and care-year anchors present | 77,218 | 54,695 |
| Adult at ICU admission | 77,218 | 54,695 |
| Minimum ICU duration | 76,271 | 54,456 |
| ED encounter of the same subject and admission | 28,378 | 20,857 |
| Valid ED chronology, left by ICU admission | 28,378 | 20,857 |
| Usable chief complaint (selected encounter) | 28,366 | 20,848 |
| ED departure equals ICU admission | 17,524 | 14,941 |

Patients excluded solely by the minimum ICU duration: 81.

## Direct ICU admission

Base-eligible ICU stays with a qualifying ED encounter and usable chief complaint.

| ED departure → ICU admission | ICU stays |
|---|---|
| = 0 (direct) | 17,524 (61.8%) |
| ≤ 1 h | 18,265 (64.4%) |
| ≤ 6 h | 20,661 (72.8%) |
| ≤ 24 h | 22,419 (79.0%) |

ED → ICU interval of the excluded (non-direct), h: 35.3 [4.3-125.2] (n=10,842).

## Workload before the draw

Eligible frame before exposure exclusions; no window cap exists, so the check precedes sampling.

| Measure | Value |
|---|---|
| Eligible patients | 14,941 |
| Windows per patient, median / p75 / p95 / p99 / max | 8 / 14 / 42 / 83 / 214 |
| Windows per patient, mean | 13.1 |
| Total windows, 50 random patients, p50 / p95 / p99 | 644 / 855 / 970 |
| Largest patient's share of windows, p50 / p95 | 11% / 20% |

GPU hours per V2 arm at the p99 total (`docs/backends/gpu_budget.md`, slowest model column):

| Topology | GPU-h |
|---|---|
| single LLM | 16 |
| independent | 37 |
| sequential | 37 |
| collaborative | 63 |

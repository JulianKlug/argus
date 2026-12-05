# Cohort report (D6)

Generated 2026-12-05 by `scripts/build_cohort.py`. Aggregate counts only; counts below 10 suppressed. No identifiers, individual timestamps or chief complaint text.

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

## Draw

Manual-inspection attestation: No patient was manually inspected outside the registered exposures (D5, D10, TESTS). GPU budget confirmed for the p99 workload. monsieurwave, 2026-12-05.

Eligible subjects excluded from validation by development exposure: 2,143. Protocol deviations: 0.

## Development cohort

Manifest SHA256 `a937aff06e58cb897c2c2b401ae9f3400a9a24b2118e8c1547538d92c527cc68`.

| Measure | Value |
|---|---|
| Patients / admissions / index stays | 50 / 50 / 50 |
| ICU type | Medical/Surgical Intensive Care Unit (MICU/SICU) 15; Medical Intensive Care Unit (MICU) 12; other 23 |
| Age, y | 73.0 [55.5-82.8] (n=50) |
| Age groups | 18-44: <10; 45-64: 11; 65-79: 17; 80-: 16 |
| Sex | M 28; F 22 |
| Care era (D1 care_years) | 2014-2016 13; 2011-2013 12; 2017-2019 11; other 14 |
| Admission type | EW EMER. 39; other 11 |
| Hospital mortality (aggregate) | 0 (0.0%) |
| ED duration, h | 5.6 [3.9-7.9] (n=50) |
| ICU duration, h (median [IQR]; min-max) | 44.8 [24.7-82.6] (n=50); 8-490 |
| Windows (total) | 726 |
| Windows per patient (median [IQR]) | 8.0 [5.0-14.0] (n=50) |
| Partial windows | 50 (6.9%) |
| Observation time, h | 4,189 |
| GPU-h, single LLM | 12 |
| GPU-h, independent | 27 |
| GPU-h, sequential | 28 |
| GPU-h, collaborative | 47 |

## Validation cohort

Manifest SHA256 `21d6c5122b98fa6567715edbb1b420a53e3b24c917933f6a01e92fd80206a7e0`.

| Measure | Value |
|---|---|
| Patients / admissions / index stays | 50 / 50 / 50 |
| ICU type | Trauma SICU (TSICU) 15; Medical Intensive Care Unit (MICU) 12; other 23 |
| Age, y | 64.5 [54.2-81.0] (n=50) |
| Age groups | 18-44: <10; 45-64: 18; 65-79: 10; 80-: 15 |
| Sex | M 31; F 19 |
| Care era (D1 care_years) | 2014-2016 17; 2017-2019 13; 2011-2013 10; other 10 |
| Admission type | EW EMER. 33; OBSERVATION ADMIT 10; other <10 |
| Hospital mortality (aggregate) | <10 |
| ED duration, h | 4.4 [3.4-5.9] (n=50) |
| ICU duration, h (median [IQR]; min-max) | 43.8 [26.8-78.0] (n=50); 7-616 |
| Windows (total) | 619 |
| Windows per patient (median [IQR]) | 8.0 [5.0-13.8] (n=50) |
| Partial windows | 50 (8.1%) |
| Observation time, h | 3,549 |
| GPU-h, single LLM | 10 |
| GPU-h, independent | 23 |
| GPU-h, sequential | 24 |
| GPU-h, collaborative | 40 |

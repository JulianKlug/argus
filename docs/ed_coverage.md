# MIMIC-IV-ED coverage (D10)

Generated 2026-12-04 by `scripts/measure_ed_coverage.py` on MIMIC-IV 3.1 + MIMIC-IV-ED 2.2. Aggregate counts only; counts below 10 suppressed. No patient was individually inspected.

## Compatibility audit

ED stays: 425,087; ED subjects: 205,504.

| Measure | Count |
|---|---|
| ED subjects in hosp/patients | 205,465 (100.0%) |
| ED stays with non-null hadm_id | 203,016 (47.8%) |
| ... hadm_id found in hosp/admissions | 202,990 (100.0%) |
| ... same subject_id as the admission | 202,990 (100.0%) |
| ... conflicting subject_id | 0 (0.0%) |
| Linked stays: ED intime == admissions.edregtime | 202,409 (99.7%) |
| Linked stays: ED outtime == admissions.edouttime | 159,231 (78.4%) |
| Linked stays with admissions.edregtime | 202,990 (100.0%) |
| |ED intime - edregtime|, minutes (median [IQR]) | 0.0 [0.0-0.0] (n=202,990) |
| |ED outtime - edouttime|, minutes | 0.0 [0.0-0.0] (n=202,990) |
| Linked stays with a transfers ED row at the same intime | 202,990 (100.0%) |
| Admissions with more than one linked ED stay | 573 (0.3%) |
| ED stays missing intime or outtime | 0 (0.0%) |
| ED stays with invalid chronology (missing, or intime >= outtime) | 59 (0.0%) |

### ED child tables

| Table | Rows | Orphan (no edstays) | Other subject | No charttime | Before arrival | After departure |
|---|---|---|---|---|---|---|
| triage | 425,087 | 0 (0.0%) | 0 (0.0%) | n/a | n/a | n/a |
| vitalsign | 1,564,610 | 0 (0.0%) | 0 (0.0%) | 0 (0.0%) | 1,065 (0.1%) | 132,936 (8.5%) |
| medrecon | 2,987,342 | 0 (0.0%) | 0 (0.0%) | 0 (0.0%) | 34 (0.0%) | 33,795 (1.1%) |
| pyxis | 1,586,053 | 0 (0.0%) | 0 (0.0%) | 0 (0.0%) | 734 (0.0%) | 143,858 (9.1%) |
| diagnosis | 899,050 | 0 (0.0%) | 0 (0.0%) | n/a | n/a | n/a |

## ED departure after ICU admission

ICU stays whose latest valid same-admission ED stay leaves after ICU admission. `ED_ICU_OVERLAP_TOLERANCE` = 0 min, fixed 2026-12-03 from this table; not changed after the D6 draw.

| Departure - ICU intime | ICU stays |
|---|---|
| (0 min, 5 min] | 0 (0.0%) |
| (5 min, 15 min] | 0 (0.0%) |
| (15 min, 30 min] | 0 (0.0%) |
| (30 min, 1 h] | 0 (0.0%) |
| (1 h, 2 h] | 0 (0.0%) |
| (2 h, 6 h] | 0 (0.0%) |
| (6 h, 24 h] | 0 (0.0%) |
| > 24 h | 0 (0.0%) |

## Chief complaint placeholders

All triage rows (425,087). Fixed list (2026-12-03, shared with D6): ['?', '___', 'n/a', 'unk', 'unknown']; a complaint made only of these tokens, `-` or `.` is unusable.

| Whole complaint | Rows |
|---|---|
| `___` | 1,252 |
| `unknown` | <10 |
| `unk` | <10 |
| `none` | 0 |
| `n/a` | <10 |
| `na` | 0 |
| `?` | <10 |
| `-` | 15 |
| `.` | <10 |
| `see triage` | 0 |
| `other` | 0 |
| `none given` | 0 |
| null | 22 |
| blank | 0 |
| no letter or digit | 1,302 |
| contains `___` | 2,005 |
| unusable under the fixed list | 1,324 |

## Coverage (base-eligible ICU stays)

| Measure | ICU stays | Patients | Purpose |
|---|---|---|---|
| Total ICU population | 94,458 | 65,366 | Denominator |
| Otherwise eligible ICU population | 76,271 | 54,456 | D6 base eligibility |
| Matching ED encounter (same subject + hadm) | 28,378 (37.2%) | 20,857 (38.3%) | Linkage coverage |
| Qualifying ED chronology | 28,378 (37.2%) | 20,857 (38.3%) | Temporal consistency |
| Usable chief complaint | 28,366 (37.2%) | 20,848 (38.3%) | Admission-context coverage |
| ED departure equals ICU admission | 17,533 (23.0%) | 14,949 (27.5%) | Direct admission |
| Triage acuity present | 25,775 (33.8%) | 18,860 (34.6%) | Additional context |
| Any triage vital sign present | 22,376 (29.3%) | 16,350 (30.0%) | Observation completeness |
| All six triage vital signs present | 20,100 (26.4%) | 14,964 (27.5%) | Observation completeness |
| ED diagnosis present | 28,244 (37.0%) | 20,768 (38.1%) | Exploratory condition (A7 only) |
| Medication reconciliation present | 20,154 (26.4%) | 14,739 (27.1%) | Medication history |
| Dispensing records present | 25,137 (33.0%) | 18,571 (34.1%) | Dispensing evidence |
| ED vital signs present | 26,258 (34.4%) | 19,250 (35.3%) | Observation completeness |
| Multiple qualifying encounters | 44 (0.1%) | 41 (0.1%) | Linkage ambiguity |
| Final eligible population | 17,524 (23.0%) | 14,941 (27.4%) | D6 sampling frame |

## D6 attrition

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

## Characterisation

|  | ED-eligible | Base, excluded by ED criteria |
|---|---|---|
| ICU stays | 17,524 | 58,747 |
| ED length of stay, h | 4.5 [3.1-6.6] (n=17,524) | 5.2 [3.4-7.6] (n=10,854) |
| ED departure to ICU admission, h | 0.0 [0.0-0.0] (n=17,524) | 35.1 [4.3-125.0] (n=10,854) |
| Age, y | 66.0 [53.0-78.0] (n=17,524) | 67.0 [55.0-77.0] (n=58,747) |
| Sex | M 9,591; F 7,933 | M 33,436; F 25,311 |
| ICU type | Medical Intensive Care Unit (MICU) 5,222; Medical/Surgical Intensive Care Unit (MICU/SICU) 3,447; Surgical Intensive Care Unit (SICU) 2,636; Trauma SICU (TSICU) 2,408; Coronary Care Unit (CCU) 1,556; Cardiac Vascular Intensive Care Unit (CVICU) 695; Neuro Intermediate 639; Neuro Stepdown 465; Neuro Surgical Intensive Care Unit (Neuro SICU) 454; other <10 | Cardiac Vascular Intensive Care Unit (CVICU) 12,689; Medical Intensive Care Unit (MICU) 11,233; Medical/Surgical Intensive Care Unit (MICU/SICU) 9,015; Surgical Intensive Care Unit (SICU) 8,441; Coronary Care Unit (CCU) 7,032; Trauma SICU (TSICU) 6,577; Neuro Intermediate 2,225; Neuro Surgical Intensive Care Unit (Neuro SICU) 810; Neuro Stepdown 465; PACU 110; Surgery/Vascular/Intermediate 104; Intensive Care Unit (ICU) 22; other 24 |
| Admission type | EW EMER. 13,299; OBSERVATION ADMIT 2,557; URGENT 1,396; DIRECT EMER. 192; EU OBSERVATION 66; DIRECT OBSERVATION 11; other <10 | EW EMER. 26,147; URGENT 11,078; OBSERVATION ADMIT 8,658; SURGICAL SAME DAY ADMISSION 7,497; ELECTIVE 2,704; DIRECT EMER. 2,536; EU OBSERVATION 78; DIRECT OBSERVATION 41; other <10 |
| Care era (D1 care_years at ICU admission) | 2014-2016 4,410; 2017-2019 4,328; 2011-2013 2,862; 2015-2017 1,245; 2012-2014 1,113; 2016-2018 1,050; 2018-2020 927; 2013-2015 863; 2019-2021 412; 2010-2012 198; 2020-2022 82; 2009-2011 34 | 2020-2022 9,190; 2008-2010 8,979; 2011-2013 8,058; 2014-2016 7,650; 2017-2019 7,612; 2009-2011 2,679; 2018-2020 2,204; 2019-2021 1,907; 2015-2017 1,876; 2012-2014 1,815; 2010-2012 1,771; 2021-2023 1,700; other 3,306 |
| ICU length of stay, h | 44.0 [24.8-80.6] (n=17,524) | 47.2 [27.3-86.8] (n=58,747) |
| Hospital mortality (aggregate) | 860 (4.9%) | 3,013 (5.1%) |

## Excluded ED encounters (base-eligible ICU stays)

| Category | ED stay links |
|---|---|
| Same-admission ED stays not qualifying (chronology or departure after ICU admission) | 0 |
| Unlinked ED stays overlapping or following the current episode start | <10 |
| ICU stays with more than one qualifying ED stay (all but one excluded) | 44 |

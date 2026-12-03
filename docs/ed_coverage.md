# MIMIC-IV-ED coverage (D10)

Generated 2026-12-03 by `scripts/measure_ed_coverage.py` on MIMIC-IV 3.1 + MIMIC-IV-ED 2.2. Aggregate counts only; counts below 10 suppressed. No patient was individually inspected.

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
| Triage acuity present | 25,775 (33.8%) | 18,860 (34.6%) | Additional context |
| Any triage vital sign present | 22,376 (29.3%) | 16,350 (30.0%) | Observation completeness |
| All six triage vital signs present | 20,100 (26.4%) | 14,964 (27.5%) | Observation completeness |
| ED diagnosis present | 28,244 (37.0%) | 20,768 (38.1%) | Exploratory condition (A7 only) |
| Medication reconciliation present | 20,154 (26.4%) | 14,739 (27.1%) | Medication history |
| Dispensing records present | 25,137 (33.0%) | 18,571 (34.1%) | Dispensing evidence |
| ED vital signs present | 26,258 (34.4%) | 19,250 (35.3%) | Observation completeness |
| Multiple qualifying encounters | 44 (0.1%) | 41 (0.1%) | Linkage ambiguity |
| Final eligible population | 28,366 (37.2%) | 20,848 (38.3%) | D6 sampling frame |

## Characterisation

|  | ED-eligible | Base, no qualifying ED context |
|---|---|---|
| ICU stays | 28,366 | 47,905 |
| ED length of stay, h | 4.8 [3.2-7.0] (n=28,366) | 3.9 [2.2-4.9] (n=12) |
| ED departure to ICU admission, h | 0.0 [0.0-10.3] (n=28,366) | 0.0 [0.0-0.2] (n=12) |
| Age, y | 66.0 [54.0-78.0] (n=28,366) | 66.0 [55.0-77.0] (n=47,905) |
| Sex | M 15,498; F 12,868 | M 27,529; F 20,376 |
| ICU type | Medical Intensive Care Unit (MICU) 8,042; Medical/Surgical Intensive Care Unit (MICU/SICU) 5,341; Surgical Intensive Care Unit (SICU) 4,287; Trauma SICU (TSICU) 3,718; Coronary Care Unit (CCU) 2,841; Cardiac Vascular Intensive Care Unit (CVICU) 1,963; Neuro Intermediate 908; Neuro Stepdown 636; Neuro Surgical Intensive Care Unit (Neuro SICU) 627; other <10 | Cardiac Vascular Intensive Care Unit (CVICU) 11,421; Medical Intensive Care Unit (MICU) 8,413; Medical/Surgical Intensive Care Unit (MICU/SICU) 7,121; Surgical Intensive Care Unit (SICU) 6,790; Coronary Care Unit (CCU) 5,747; Trauma SICU (TSICU) 5,267; Neuro Intermediate 1,956; Neuro Surgical Intensive Care Unit (Neuro SICU) 637; Neuro Stepdown 294; PACU 110; Surgery/Vascular/Intermediate 104; Intensive Care Unit (ICU) 22; other 23 |
| Admission type | EW EMER. 20,072; OBSERVATION ADMIT 5,869; URGENT 2,039; DIRECT EMER. 273; EU OBSERVATION 92; DIRECT OBSERVATION 12; other <10 | EW EMER. 19,374; URGENT 10,435; SURGICAL SAME DAY ADMISSION 7,495; OBSERVATION ADMIT 5,346; ELECTIVE 2,700; DIRECT EMER. 2,455; EU OBSERVATION 52; DIRECT OBSERVATION 40; other <10 |
| Care era (anchor_year_group) | 2014 - 2016 7,936; 2011 - 2013 7,614; 2008 - 2010 6,850; 2017 - 2019 5,966 | 2008 - 2010 17,858; 2011 - 2013 8,427; 2020 - 2022 8,320; 2014 - 2016 6,890; 2017 - 2019 6,410 |

## Excluded ED encounters (base-eligible ICU stays)

| Category | ED stay links |
|---|---|
| Same-admission ED stays not qualifying (chronology or departure after ICU admission) | 0 |
| Unlinked ED stays overlapping or following the current episode start | <10 |
| ICU stays with more than one qualifying ED stay (all but one excluded) | 44 |

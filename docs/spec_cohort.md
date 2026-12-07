# Spec: Cohort selection and window scheduling (D6)

## Context

ARGUS evaluates clinical decisions across sequential 6 h windows of ICU patients from MIMIC-IV. The primary study assesses the feasibility of identifying clinical errors through retrospective multiagent review.

Understanding the initial clinical presentation is essential for assessing whether subsequent clinical decisions were appropriate. MIMIC-IV alone provides limited information on the reason for admission. D10 integrates MIMIC-IV-ED to provide structured admission context, including chief complaint, triage acuity and initial vital signs. Retrospectively coded ED diagnoses are excluded from the primary study (see `spec_ed.md`).

D6 therefore selects patients transferred directly from the emergency department to the ICU, with documented admission context. Patients reaching the ICU later in the hospital admission (e.g. ED → ward → ICU) are excluded: their chief complaint may no longer describe the reason for ICU admission.

Two patient populations are required:

- **Development cohort:** system development, prompt optimisation, agent configuration, injected errors, baseline comparison and internal evaluation (A7).
- **Validation cohort:** 50 patients evaluated using the frozen system (V1–V2), followed by independent clinician adjudication (V3–V4).

Separation is enforced at `subject_id` level, not at admission, stay or window level. Information from another admission of a validation patient must not be used for development.

The cohort is not selected according to known clinical errors, adverse outcomes or the ability of ARGUS to generate flags.

### Dependencies

- D1: Leak-free snapshot engine.
- D10: MIMIC-IV-ED integration and admission-context coverage assessment.

D5 provides the mandatory exclusion list of patients used during rendering measurements.

### Roadmap exit criterion

> ED admission-context coverage measured; inclusion criteria defined; seeded draw of 50 validation and disjoint development patients with documented ED admission context; sequential windows per patient; D5 measurement subjects excluded from validation draw (exclusion file consumed, tested).

D6 additionally requires: complete reconstructed development exposures (D5, D10, real-data tests) verified before the draw, and the validation manifest locked at D6.

## Design

```
MIMIC-IV + MIMIC-IV-ED store (D1, D10)
        │
        ▼
Eligibility and ED linkage assessment
        │
        ├── Admission-context coverage report
        ├── Historical exposures (D5, D10, tests)
        ├── Other development exposures
        │
        ▼
Eligible patient population
        │
        ▼
Seeded subject-level sampling
        │
        ├── Development cohort ──► D9, A0–A7
        │
        └── Validation cohort ───► V1–V4
                     │
                     ▼
              Window schedule
                     │
                     ▼
        SnapshotEngine.get_window(...)
                     │
                     ▼
                 A1 harness
```

D6 operates on patient, encounter and ED admission metadata from the D1 store. It does not extract clinical evidence beyond assessing eligibility, classify decisions, render prompts or invoke an LLM.

Cohort selection and scheduling are independent of the agent configuration, backend, rendering budget and collaboration topology.

### Responsibilities

| Component | Responsibility |
|---|---|
| D1 | Store access, patient data visibility and snapshot assembly |
| D2 | Decisions belonging to a given window |
| D5 | Rendering and token budgets |
| D6 | Patient eligibility, cohort separation, sampling, scheduling; locks the cohort |
| D10 | ED integration, admission context and ED visibility rules |
| A1 | Execution of scheduled windows, case state and run logs |
| A7 | Development-window subsampling and experimental conditions |
| V1 | Freeze system and analysis protocol; record the locked cohort digest |
| V2 | Execute the complete validation schedule |
| V3–V4 | Flagged and unflagged-window review |
| R1 | Statistical analysis accounting for patient-level clustering |

D6 may use retrospectively known encounter boundaries for study scheduling. Such information must not enter agent prompts, tools or shared case state before becoming visible under D1.

## Inclusion criteria

The sampling unit is a patient. The evaluation unit is a decision window. Each selected patient contributes one index ICU stay.

### Patient and stay eligibility

| Criterion | Rule |
|---|---|
| Population | MIMIC-IV ICU patients with a linked MIMIC-IV-ED encounter |
| Age | ≥ 18 years at ICU admission |
| ICU duration | ≥ 6 h |
| Encounter identifiers | Valid `subject_id`, `hadm_id` and ICU `stay_id` |
| ICU timestamps | Non-null `intime`, `outtime`; `outtime > intime` |
| Hospital encounter | ICU stay contained within its associated hospital admission |
| Encounter ambiguity | No overlapping ICU stays or hospital admissions intersecting the index stay |
| Demographics | Required D1 demographic and care-year anchors available |
| ED linkage | ED encounter linked to the same patient and hospital admission |
| ED chronology | ED arrival before departure (departure at ICU admission follows from the direct-admission criterion) |
| Direct ICU admission | ICU `intime` equals the departure time of the selected ED encounter |
| Admission context | Non-empty, usable ED chief complaint available before or at ICU admission |
| Prior development exposure | Excluded from validation |

Age is calculated using the D1 convention:

`anchor_age + (intime.year − anchor_year)`

The minimum stay duration ensures that each selected patient contributes at least one nominal 6 h window.

All ICU types and admission types satisfying these criteria are eligible.

### ED linkage and admission context

The ED encounter must:

1. Belong to the same `subject_id` and `hadm_id` as the index ICU stay.
2. Have valid ED admission and departure timestamps, arrival before departure.
3. End before or at the ICU admission time.

Where multiple ED encounters satisfy criteria 1–3, select the encounter with the latest departure time before or at ICU admission. Resolve ties by ascending ED stay identifier. This rule is shared with D10 (`spec_ed.md`); D6 calls it and does not reimplement it.

The selected encounter must then:

4. Have an associated triage record containing a usable chief complaint.
5. Depart exactly at ICU admission (direct transfer).

Selection precedes criteria 4–5. If the selected encounter fails them, the stay is ineligible; D6 never falls back to another encounter with better documentation or timing.

Link ED records through the ED stay identifier. ED and ICU stay identifiers belong to separate namespaces and must not be used interchangeably.

### Direct ICU admission

The study population is ICU patients transferred directly from the ED. Equality of ED departure and ICU `intime` is the definition; it introduces no new threshold and matches `ED_ICU_OVERLAP_TOLERANCE` = 0.

Measured on the first eligible stay per patient, before exposure exclusions (2026-12-04, aggregate counts):

| ED departure → ICU admission | Patients |
|---|---:|
| = 0 (direct) | 14,161 (67.9%) |
| ≤ 1 h | 14,751 (70.8%) |
| ≤ 6 h | 16,622 (79.7%) |
| ≤ 24 h | 17,939 (86.0%) |
| All ED-eligible | 20,848 |

All 14,161 direct patients have an ICU unit as first post-ED location in `hosp/transfers`. Small non-zero gaps are not admitted: any cutoff above zero is arbitrary and adds < 5% of patients.

Patients excluded by this criterion include ward deteriorations, a clinically relevant safety population, outside the scope of the primary study.

Shared implementation: `argus.data.encounters.select_admission_ed` (linkage, `ED_ICU_OVERLAP_TOLERANCE` = 0, fixed 2026-12-03) and `is_usable_chief_complaint` (placeholders `___`, `unknown`, `unk`, `n/a`, `?`; values made only of `-` or `.`). Coverage and the audit behind both values: `docs/ed_coverage.md`. Exposure files of D5 and D10 share one format, read by `argus.exposure.read_exposure`.

A usable chief complaint is a non-null, non-blank value that is not an explicitly defined missing-information placeholder. Placeholder rules are fixed before sampling.

No LLM-based assessment of chief complaint quality is performed. Cases are not selected according to the specificity, complexity or clinical content of the complaint.

### Admission information

The ED encounter serves as a structured substitute for the admission letter.

| Information | Source | Required for eligibility |
|---|---|---|
| ED arrival and departure | `edstays` | Yes |
| Chief complaint | `triage` | Yes |
| Triage acuity | `triage` | No |
| Initial vital signs | `triage`, `vitalsign` | No |
| ED diagnoses | `diagnosis` | No; excluded from primary study |
| Medication reconciliation | `medrecon` | No |
| ED medication dispensing | `pyxis` | No |

Only the chief complaint is mandatory. Requiring complete documentation across all ED tables would introduce additional selection bias.

D10 determines the availability of each clinical record. D6 does not define a separate visibility policy.

ED diagnoses are ICD codes assigned retrospectively after ED discharge for billing. Their coding time is unknown. They do not establish eligibility and are never exposed in the primary study; A7 may use them only as a labelled retrospective sensitivity condition (`spec_ed.md`).

The retrospective discharge-summary extraction fallback described in D10 does not satisfy the inclusion criteria. Such summaries contain information recorded after the evaluation period and are permitted only in the exploratory sensitivity conditions defined by A7.

### No additional clinical exclusions

The following are not exclusion criteria:

- Mortality or discharge destination.
- Diagnosis, comorbidity or disease severity.
- Medication or intervention type.
- ICU speciality.
- Absence of radiology reports or prior discharge summaries.
- Missing non-mandatory ED information.
- Absence of particular clinical measurements.
- Low decision density or absence of agent flags.
- Rendering or inference difficulty.

Missing clinical information remains part of the retrospective evaluation setting.

### Multiple ICU stays

For each patient, select the earliest eligible ICU stay, ordered by `(intime, stay_id)`.

Eligibility includes the ED linkage and admission-context requirements. An earlier ICU stay without qualifying admission context does not prevent selection of a later eligible stay.

Subsequent ICU stays are not evaluated as separate cases in the primary study. Previous encounters remain available through the D1 snapshot interface, subject to its visibility rules.

Using one stay per patient avoids preferentially selecting patients with frequent ICU admissions and simplifies sequential agent memory and patient-level analysis.

The index stay must not be selected according to its duration, number of documented interventions or known outcomes beyond the predefined eligibility criteria.

## ED coverage assessment

Before the cohort draw, D10 and D6 quantify the impact of restricting the population to patients with documented ED admission context.

Report at both ICU-stay and unique-patient level:

| Measure | Description |
|---|---|
| Total ICU population | All ICU stays and patients |
| Base eligibility | Patients satisfying non-ED inclusion criteria |
| ED linkage coverage | Share of the base population with a matching ED encounter |
| Temporal coverage | Share with an ED encounter preceding ICU admission |
| Chief complaint coverage | Share with usable chief complaint |
| Direct admission | Share whose selected ED encounter departs at ICU admission; ED → ICU interval distribution of the excluded |
| Minimum duration | Patients excluded solely by `min_icu_hours` |
| Final eligibility | Patients satisfying all inclusion criteria |
| ED diagnosis coverage | Share of eligible patients with ED diagnoses (A7 exploratory conditions only) |
| Triage coverage | Availability of acuity and initial vital signs |
| Other ED coverage | Availability of medication reconciliation and dispensing records |

Compare the eligible population with patients excluded by the ED restriction across:

- Age and sex.
- ICU type and hospital admission type.
- ICU length of stay.
- Care era, as D1 `care_years` of ICU admission, not `anchor_year_group` alone.
- Hospital mortality, as an aggregate descriptive outcome only.

This assessment characterises selection bias and the resulting study population. No individual clinical outcomes are inspected to decide which patients to include.

`scripts/measure_ed_coverage.py` and D6 call the same eligibility implementation (`argus.cohort.eligibility`). The coverage report and the sampling frame cannot diverge.

The final inclusion criteria are confirmed before the validation draw. The coverage assessment must demonstrate a sufficiently large sampling frame for both cohorts after development-exposure exclusions.

If MIMIC-IV-ED is unavailable or admission-context coverage is insufficient, D6 does not silently relax the criteria. An alternative study population must be explicitly defined and documented before the draw.

The retrospective discharge-summary fallback remains outside the primary leak-free study.

## Cohort selection

### Configuration

`config/cohort.toml`:

```toml
[cohort]
seed = 20261119
validation_size = 50
development_size = 50
min_age = 18
min_icu_hours = 6
window_hours = 6
index_stay = "first_eligible"

[eligibility.ed]
required = true
require_chief_complaint = true
require_departure_before_icu = true
require_direct_icu_admission = true
```

The development cohort size is a configurable initial allocation. The validation cohort size is fixed by the study design.

### Sample size

50 validation patients are a feasibility choice, not a power calculation. Bounds: clinician adjudication workload (V3–V4), GPU budget per arm (`docs/backends/gpu_budget.md`), and the eligible frame after exclusions.

PPV precision depends on adjudicated flags, not patients. Illustration, PPV 50%, independent flags, 95% Wilson interval:

| Flags | Interval |
|---:|---|
| 25 | 31.8–68.2% |
| 50 | 36.6–63.4% |
| 100 | 40.4–59.6% |
| 200 | 43.1–56.9% |

Flags of one patient are correlated; R1 widens intervals by patient clustering. Conclusions are stated with matching modesty (L10).

For the primary study, the ED eligibility requirements cannot be disabled without an explicitly documented protocol revision.

Changing the seed or eligibility criteria after inspecting validation results is prohibited.

### Sampling procedure

1. Read patient, hospital admission, ICU stay and ED encounter metadata.
2. Apply base patient and stay eligibility criteria.
3. Apply ED linkage, chronology and admission-context criteria.
4. Select one index ICU stay and associated ED encounter per eligible subject.
5. Sort the eligible population by `subject_id`.
6. Load and validate the development-exposure exclusion files.
7. Remove previously exposed subjects from the validation sampling frame.
8. Draw 50 unique validation subjects without replacement using the configured seed.
9. Shuffle the remaining eligible population once with an independent deterministic random stream; the development cohort is its first `development_size` subjects.
10. Generate the complete window schedule for both cohorts.
11. Write the cohort manifests and aggregate selection report.

Sampling is uniform at subject level, not stay or window level.

Validation membership depends only on seed, eligible frame and exclusions. Changing `development_size` never changes it.

The development cohort is a prefix of a fixed permutation. Increasing `development_size` from 50 to 80 keeps the first 50 and appends 30; earlier development work stays within the cohort.

### Workload check before the draw

The schedule has no window cap, so the workload is checked on the eligible frame before sampling, not after. Measured 2026-12-04 on direct-admission eligible patients (aggregate, before exposure exclusions):

| Measure | Value |
|---|---:|
| Windows per patient, median / p75 / p95 / p99 / max | 8 / 14 / 43 / 84 / 214 |
| Windows per patient, mean | 13.2 |
| Total windows, 50 random patients, p50 / p95 / p99 | 648 / 862 / 969 |
| Largest patient's share of windows, p50 / p95 | 12% / 20% |

Before the draw, confirm the GPU budget (`docs/backends/gpu_budget.md`) covers the p99 total for every V2 arm. Capping windows or redrawing after the draw is cohort manipulation and prohibited.

The random number generator, sampling algorithm, seed and Python version are recorded. Identical inputs and software versions must produce identical selections, independently of store row order.

Insufficient eligible subjects cause an explicit error. No smaller cohort is returned silently.

### Stratification

The primary cohort uses an unstratified random draw.

At n = 50, stratification across ICU type, age, admission type and care era would create small strata and introduce additional selection decisions.

The distributions of these characteristics are reported after sampling. Imbalances are documented rather than corrected by repeating the draw.

## Validation-cohort hygiene

### Historical exposures (D5, D10, real-data tests)

All exposure files share one format, read by `argus.exposure.read_exposure`:

```json
{"source": "D5", "seed": 20261116, "config_digest": "<digest>",
 "store_manifest_sha256": "<digest>", "subject_ids": [1, 2, 3]}
```

The identifiers above are synthetic.

The exported lists are incomplete. `scripts/measure_rendering.py` calls `get_window` on every heavy-pool candidate (2,000) to rank record volume, but exports only the random pool and the 50 selected heavy windows. Affected:

| Run | Reported | Missing |
|---|---:|---|
| D5 rendering (all stays) | 347 | heavy-pool candidates |
| D10 rendering (`--ed-linked-only`) | 346 | heavy-pool candidates |
| Real-data tests (`test_engine_real`, `test_window_real`, `test_rendering_real`) | none | all seeded samples; failing assertions print `subject_id` |

Before the D6 draw:

1. Reconstruct every candidate pool from its historical seed, sampling parameters and stay ordering, at the code revision of the original run (the D10 pool depends on `select_admission_ed` as it was then). No `get_window` call, no clinical record read.
2. Verify the cohort-defining source checksums (`icu/icustays` and, for D10, `ed/edstays`) match the historical store manifest; otherwise reconstruction fails.
3. Write one exposure file per run, union of the original list and the reconstruction. Sources `D5`, `D10`, `TESTS`.
4. Record provenance: code revision, seed, sampling parameters, store manifest digest.
5. Verify completeness: every original exported subject is in the reconstruction (the reconstruction must reproduce the export as a subset).

Amend `scripts/measure_rendering.py` to export every random and heavy candidate, and to write the exposure file **before** processing starts, so an interrupted run leaves a complete record.

Pre-D6 real-data test samples are reconstructed once (source `TESTS`).

### Real-data runs after D6

`test_engine_real`, `test_window_real`, `test_rendering_real` and `measure_rendering.py` sample stays from the whole store. After D6 they sample only development-cohort subjects (or explicitly registered development-only subjects), read from the development manifest. Without a manifest they fail rather than fall back to the whole store.

### Manual-inspection attestation

Before the draw, the people with store access state in the cohort report either that no patient was manually inspected outside the registered exposures, or the registered exposure file holding those subjects. No draw without this statement.

### Exposure-file validation

`read_exposure` rejects rather than coerces:

- Subject IDs that are not JSON integers (`true`, `1.9`, `"12"`), non-positive or duplicated.
- Unknown `source`, malformed SHA256 digests, unknown or missing keys.
- A `store_manifest_sha256` that is neither the current store digest nor a recorded compatible predecessor. Implemented: the pre-ED predecessor is derived, not listed: the current `manifest.json` without `ed/*` entries, serialised as `build_store.py` writes it, reproduces the D5 digest `bef00cf…` (`argus.cohort.source.CohortSource.compatible_digests`). Reconstruction provenance (revisions, seeds, parameters, counts; no identifiers) is written to `exclusions/provenance.json`.

D6 refuses to generate the validation cohort if a mandatory exposure file (D5, D10, TESTS) is absent, malformed or fails completeness verification.

The addition of ED tables to the store does not invalidate historical exclusions if the cohort-defining source tables remain unchanged.

### D10 development exposure

D10 precedes the final cohort draw.

Patient-specific ED records inspected during integration, debugging, rendering tests or admission-context assessment must be added to the development-exposure registry.

Automated aggregate coverage measurements do not constitute patient-specific inspection.

This prevents D10 development activities from contaminating the subsequent validation cohort.

### Additional development exposure

Maintain a local registry of subjects whose patient-specific data are inspected or used in development, including:

- Manual inspection and debugging.
- D10 ED integration and testing.
- D9 summary fidelity evaluation.
- Agent prompt and configuration development.
- A0 vertical-slice testing.
- A7 injected-error generation and experimental evaluation.
- Rendering or backend measurements using real patient data.

Previously exposed subjects may be used for development but never for validation.

Any automated run that reads patient-level windows of real subjects (tests, measurements) exports its subjects. Only aggregate-only queries over whole tables are exempt. If patient records are inspected or used to tune the system, those subjects enter the exposure registry.

After D6, all patient-dependent development and tuning must use the development cohort or explicitly registered development-only subjects.

### Validation isolation

Once generated, the validation cohort is held out until V2.

Before V1:

- No prompt optimisation on validation records.
- No validation-based selection of models or agent topologies.
- No injected errors in validation patients.
- No inspection of validation cases to improve clinical performance.
- No removal of difficult cases from the validation cohort.

A1 requires an explicit cohort role when starting a run. Development operations reject validation subjects.

The cohort is locked at D6: seed, eligibility criteria, exclusion digests, manifest digest and window schedule.

`docs/cohort_lock.md` (committed; digests only, no identifiers):

```
| Item | SHA256 |
| config/cohort.toml | <digest> |
| store manifest | <digest> |
| exposure files (D5, D10, TESTS, development) | <digest each> |
| development manifest | <digest> |
| validation manifest | <digest> |

## Amendments
| Date | Reason | Item | Old digest | New digest |
```

`build_cohort.py` refuses to write a validation manifest whose inputs or output differ from the lock unless a matching amendment row exists.

V1 freezes the system (code, models, prompts, agent configuration, collaboration policy, statistical protocol) and records the locked cohort digest. It does not reopen the cohort.

Any change to a locked cohort requires an amendment row, not a configuration change.

### Contamination discovered after the lock

If a validation subject is later found exposed (accidental inspection, missed exposure source), the subject stays in the cohort. Record a protocol deviation (date, subject count, nature of exposure; identifiers in the restricted directory only). R1 reports results with and without deviating subjects. Replacement is prohibited: it invites selective swaps.

## Window scheduling

### Schedule

Windows are consecutive, non-overlapping and anchored to the ICU admission time.

Nominal boundaries:

`b_k = intime + k × 6 h`

Continue until ICU discharge. The final window may be shorter than 6 h.

There is no maximum number of windows per patient in the primary study.

ED stays are not evaluated as separate decision sequences. ED information forms the admission context and historical evidence for the ICU evaluation.

### Boundary convention

D1 requires:

`intime <= at < outtime`

D2 assigns decisions to:

`start < known <= at`

where `known = max(event_time, available_time)`.

To cover the complete half-open ICU stay without violating either contract, use a timestamp resolution of one microsecond (`ε`), consistent with the Python `datetime` interface.

Initialise:

```
start = intime - ε
terminal = outtime - ε
```

Generate windows:

```
while start < terminal:
    at = min(start + window_duration, terminal)
    emit WindowSpec(start=start, at=at)
    start = at
```

The store timestamp precision must be compatible with this resolution.

This ensures that:

- Decisions becoming visible exactly at ICU admission are included.
- Every subsequent in-stay visibility timestamp belongs to exactly one window.
- No window ends at or after ICU discharge.
- The last hours of the ICU stay are evaluated.
- Decisions becoming visible exactly at ICU discharge or later are outside the primary evaluation.

The D1 visibility policy and D2 decision extraction rules remain unchanged.

### Examples

| ICU duration | Windows | Window durations |
|---|---:|---|
| 4 h | 0 | Ineligible |
| 6 h | 1 | 6 h |
| 13 h | 3 | 6 h, 6 h, 1 h |
| 24 h | 4 | 6 h each |
| 26 h | 5 | 6 h, 6 h, 6 h, 6 h, 2 h |
| 72 h | 12 | 6 h each |

A partial final window is processed using its actual duration.

The harness obtains clinical data through:

```python
engine.get_window(
    subject_id=window.subject_id,
    at=window.at,
    window=window.at - window.start,
)
```

D5 renders the actual window bounds. Downstream components do not assume that every window is exactly 6 h.

### Clinical scope

The first window may contain decisions taken before ICU admission but first visible during the ICU stay, according to D2.

These retain their original decision timestamps. D6 does not introduce an independent filter on clinical decision time.

Clinical records available before the index stay, including ED records, remain accessible through D1.

The evaluation schedule determines which decisions are reviewed, not the historical evidence accessible to agents.

A pre-ICU decision is not automatically an error within the evaluation scope. D7 defines how earlier decisions, ongoing consequences and missed opportunities for correction are adjudicated.

### Sequential state

Windows are processed in increasing `at` order for each patient.

- Case state is initialised before the first window.
- A2 memory accumulates across consecutive windows.
- Admission context is available from the first window through D1 and D5.
- Case state is isolated between patients.
- Experimental arms maintain separate case state.
- A failed window must not disappear silently from the sequence.

The full schedule is available to the orchestrator only. Agents must not receive total stay duration, total window count, remaining windows or an `is_final_window` indicator.

A partial terminal window may reveal indirectly that observation is ending. A1 must not disclose the reason for the shorter interval.

## Public API

New package: `src/argus/cohort/`.

```python
class CohortRole(Enum):
    DEVELOPMENT = "development"
    VALIDATION = "validation"

@dataclass(frozen=True)
class CohortPatient:
    subject_id: int
    hadm_id: int
    stay_id: int
    ed_stay_id: int
    intime: datetime
    outtime: datetime

@dataclass(frozen=True)
class WindowSpec:
    subject_id: int
    hadm_id: int
    stay_id: int
    index: int
    start: datetime
    at: datetime

@dataclass(frozen=True)
class CohortManifest:
    role: CohortRole
    seed: int
    patients: tuple[CohortPatient, ...]
    windows: tuple[WindowSpec, ...]
    store_manifest_sha256: str
    config_digest: str
    exclusion_digest: str
    schema_version: int
```

Proposed functions:

```python
assess_eligibility(
    store_dir,
    config,
) -> EligibilityReport

select_cohorts(
    store_dir,
    config,
    exclusion_files,
) -> tuple[CohortManifest, CohortManifest]

schedule_windows(
    patient,
    duration=timedelta(hours=6),
) -> tuple[WindowSpec, ...]

load_manifest(path) -> CohortManifest

validate_manifest(manifest, store_dir) -> None
```

All timestamps are naive MIMIC-shifted datetimes.

Window indices start at zero and increase consecutively within each patient.

The combination of `subject_id`, `stay_id` and `at` uniquely identifies a scheduled window. The manifest digest identifies the complete schedule version.

The ED stay identifier is retained for eligibility auditing and reproducibility, not for inclusion in agent prompts.

Manifest and scheduling objects are orchestration metadata and are not part of the public agent-facing clinical data contract.

No additions to `argus.data.__all__` are required by D6.

## Storage and reproducibility

### Local artefacts

```
<restricted directory>/
    exclusions/
        d5_subjects.json
        d10_subjects.json
        test_subjects.json
        development_exposure.json
    eligibility_report.json
    development.json
    validation.json
    cohort_report.json
```

Cohort manifests contain patient identifiers, ED encounter identifiers and encounter timestamps. They are restricted derived data and must remain outside Git and under the same data-access controls as the source store.

Requirements:

- Output directory outside the repository, mode `0700`.
- File permissions restricted to the authorised user (`0600`).
- Atomic writes (temporary file, then rename); no partial manifest on interruption.
- No subject IDs, encounter IDs or individual timestamps in console output.
- No chief complaint text stored in cohort manifests.
- No cohort records sent to external services.
- Explicit overwrite protection.
- Canonical serialisation and SHA256 manifest digests.

A rerun with identical inputs produces the same canonical manifest content.

### Dataset versioning

The source store, including D10 ED tables, is identified by its `manifest.json` digest.

Record the source checksums of the tables used for eligibility:

- `hosp/patients`
- `hosp/admissions`
- `icu/icustays`
- `ed/edstays`
- `ed/triage`

Subsequent changes to the store must not cause an automatic cohort redraw.

Where additional tables are integrated, validate that the cohort-defining sources remain unchanged. Record the new store digest after a controlled compatibility check.

Changes to the cohort-defining sources invalidate compatibility and require an explicit protocol decision before proceeding.

## CLI

`scripts/build_cohort.py`:

### Coverage assessment

```
ARGUS_STORE_DIR=/path/to/store \
uv run python scripts/build_cohort.py \
    --config config/cohort.toml \
    --coverage-only \
    --out /restricted/cohort
```

Measures eligibility and ED admission-context coverage without drawing patients.

### Cohort generation

```
ARGUS_STORE_DIR=/path/to/store \
uv run python scripts/build_cohort.py \
    --config config/cohort.toml \
    --exclusions /restricted/exclusions/ \
    --out /restricted/cohort
```

Performs cohort selection, window generation and manifest validation.

Fails explicitly if the required ED tables are missing or the eligibility configuration cannot be satisfied.

Writes patient-level manifests locally and prints aggregate statistics only.

No model endpoint, GPU, tokenizer or network connection is required.

## Cohort report

The aggregate report documents study coverage, population characteristics and computational workload.

| Measure | Reporting |
|---|---|
| Source population | Unique ICU patients and ICU stays |
| Eligibility | Number excluded per criterion; number excluded solely by minimum ICU duration |
| Direct admission | Patients excluded by the direct-transfer criterion |
| ED linkage | Coverage among otherwise eligible ICU patients |
| Admission context | Chief complaint coverage |
| Additional ED information | Availability of acuity, vitals and medication records; ED diagnoses reported separately for A7 |
| Development exposure | Number excluded from validation |
| Cohort size | Unique patients, admissions and index stays |
| ICU type | Distribution by `first_careunit` |
| Age | Median, IQR and age groups |
| Sex | Aggregate distribution |
| Care era | Distribution of D1 `care_years` at ICU admission |
| Admission type | Aggregate distribution |
| ED duration | Median and IQR |
| ED to ICU interval | Median and IQR among patients excluded by the direct-admission criterion |
| Manual inspection | Attestation statement |
| Protocol deviations | Count of post-lock contaminated validation subjects |
| ICU duration | Median, IQR, minimum and maximum |
| Window count | Total and distribution per patient |
| Partial windows | Number and proportion |
| Observation time | Total scheduled ICU hours |
| Computational workload | Estimated GPU hours per study arm |

GPU requirements are calculated using the performance measurements from D4:

`GPU hours = total windows × estimated seconds per window / 3600`

Update `docs/backends/gpu_budget.md` with the resulting workload estimate. Estimates must account for D5 measured prompt lengths, including ED admission context, and be revised using A7 measurements.

Only disclosure-safe aggregate statistics may be committed to Git.

## Integration with subsequent deliverables

### D5 — Rendering

D10 extends the D5 header with ED admission context.

After D6, repeat rendering measurements on sequential development windows to verify that the additional ED information remains compatible with the fixed token budgets.

All measurement subjects remain excluded from validation.

### D9 — Past-note summaries

Summary fidelity is evaluated exclusively on the development population. Cached summaries belonging to validation patients must not be generated for model selection or fidelity tuning before V1.

### A0–A7 — Development and internal evaluation

All patient-specific development and evaluation arms use development patients.

A7 may select a seeded subset of development windows to respect the GPU budget. Comparisons use the same underlying patients and windows across arms, with separate case state.

For arms requiring longitudinal memory, process the preceding windows using that arm's own configuration. Report whether measurements use complete sequences or isolated windows.

Injected-error cases are derived from development windows. The original and modified cases retain explicit pairing identifiers and never enter the validation manifest.

An exploratory admission-context sensitivity analysis may compare:

- Standard leak-free ED admission context.
- ED admission context withheld.
- Retrospectively coded ED diagnoses, labelled as such.
- Retrospectively extracted admission fields from discharge summaries.

The last two conditions are separate arms, explicitly non-leak-free, and may not inform the primary validation inputs.

### V1–V2 — Frozen retrospective validation

V1 records the D6-locked validation manifest digest, ED eligibility criteria and target study population as part of the frozen study protocol.

V2 processes every scheduled validation window using the frozen primary system.

Execution failures are recorded against the original schedule. No patient replacement, window removal or cohort redraw is permitted in response to inference failures, rendering errors or clinical results.

### V3–V4 — Clinician review

Clinician reviewers receive the admission context available at the evaluated decision time, consistent with D7's hindsight rule.

The validation schedule provides the denominator for the flagged and unflagged-window populations.

Successfully evaluated windows with no flags are distinguished from windows that failed to execute.

V4 draws its unflagged sample from successfully evaluated windows using the preregistered stratification and sampling weights. Failed windows are reported separately.

### R1 — Analysis

Patient identifiers provide the clustering unit for confidence intervals.

Window identifiers support:

- Per-window and per-alert analysis.
- Matching repeated flags to unique clinical events.
- Patient-level contribution analysis.
- Estimation of sensitivity using V4 sampling weights.
- Accounting for execution failures and incomplete coverage.

Because patients contribute different numbers of windows, report both patient-level and window-level cohort characteristics.

Interpret results within the defined population of adult ICU patients transferred directly from the ED with documented admission context, not the entire MIMIC-IV ICU population.

## Acceptance Criteria

1. Exactly 50 unique validation patients and the configured number of development patients are returned.
2. Development and validation `subject_id` sets are disjoint.
3. Every selected patient satisfies all base and ED-specific inclusion criteria.
4. Every selected ICU stay has an ED encounter linked through the same `subject_id` and `hadm_id`.
5. Every selected ED encounter precedes ICU admission and has a usable chief complaint.
6. Missing or invalid ED linkage, incompatible chronology and missing chief complaint result in exclusion.
7. Missing non-mandatory ED information does not result in exclusion.
8. Multiple eligible ED encounters are resolved deterministically.
9. Missing ED tables prevent cohort generation.
10. The ED coverage assessment reports population attrition and differences between included and excluded patients.
11. No validation subject appears in any development-exposure exclusion file, including reconstructed D5 candidate pools and D10 development subjects.
12. Missing, malformed or unverified mandatory exposure files (D5, D10, TESTS) cause explicit failure.
13. Each subject contributes exactly one index stay, selected by the specified deterministic ordering.
14. Identical inputs and software versions produce identical cohort selections and manifest digests.
15. Changing input row order does not change the selected patients, ED linkage or generated schedule.
16. Every scheduled `at` satisfies the D1 ICU and hospital encounter constraints.
17. Every scheduled window has positive duration, at most 6 h.
18. Consecutive windows share a boundary, with no gaps or overlaps under the D2 interval convention.
19. ICU admission-time decisions are included in the first window; decisions becoming visible at or after ICU discharge are excluded.
20. The complete index stay is covered at the supported timestamp resolution, including any partial terminal window.
21. A stay lasting exactly a multiple of 6 h does not generate an empty additional window.
22. Fixture-store integration: scheduled windows produce the expected `hadm_id`, ICU `stay_id` and decision bounds through `SnapshotEngine.get_window`.
23. Fixture-store integration: the expected ED admission context is visible in the first window, subject to D10 availability rules.
24. Fixture-store integration: retrospectively written discharge summaries are not used to satisfy ED admission-context eligibility.
25. Real-data integration: the complete development schedule is structurally valid; a seeded sample passes D1/D2/D10 checks.
26. The validation schedule is structurally verified using encounter metadata without patient-specific clinical inspection.
27. Cohort manifests cannot be written inside the repository or silently overwritten.
28. Patient identifiers, individual timestamps and chief complaint text are absent from public aggregate reports.
29. Compatible store extensions preserve the original cohort and schedule.
30. The report contains total windows, observation hours, ED coverage, patient characteristics and estimated computational workload.
31. Every selected ICU stay has `intime` equal to its selected ED encounter's departure; a non-zero gap excludes the stay.
32. When the D1-selected ED encounter lacks a usable chief complaint or is not direct, the stay is excluded even if another encounter would qualify.
33. Changing `development_size` does not change validation membership.
34. Reconstructed D5, D10 and test candidate pools contain every originally exported subject; validation excludes all of them.
35. `read_exposure` rejects booleans, floats, strings, non-positive and duplicate subject IDs, malformed digests and incompatible store manifests.
36. An interrupted `measure_rendering.py` run leaves an exposure file listing every candidate.
37. `measure_ed_coverage.py` and D6 produce the same eligible population from the same store.
38. The locked validation digest is committed in `docs/cohort_lock.md`; regenerating with a changed input or output fails without a matching amendment row.
39. Increasing `development_size` keeps every previously selected development subject.
40. After D6, real-data tests and `measure_rendering.py` sample only development subjects and fail without a development manifest.
41. The draw fails without the manual-inspection attestation.
42. The workload check reports p99 total windows for 50 patients before sampling.

## Tests

| Level | Coverage |
|---|---|
| Unit | Age calculation, base eligibility, ED linkage, index-stay selection, deterministic sampling |
| ED eligibility | Missing linkage, mismatched admission, missing chief complaint, invalid chronology, multiple ED encounters |
| ED completeness | Missing optional records do not affect eligibility |
| Boundary | Exact 6 h stay, partial window, ICU admission and discharge boundaries |
| Property-based | Arbitrary eligible stay durations; complete coverage without overlap |
| Exclusion | Missing files, malformed IDs, repeated IDs, D5 and D10 exposure exclusion |
| Integration (fixture store) | End-to-end cohort construction and D1/D2/D10 compatibility |
| Integration (real store) | ED coverage, cohort size, disjointness, eligibility, development schedule validation |
| Storage | Round-trip serialisation, digest stability, output-path restrictions |
| Compatibility | Store extension without cohort redraw |

Real-data tests use the existing `real_data` marker and `ARGUS_STORE_DIR` convention.

Synthetic fixtures and configuration may enter Git. Real patient manifests may not.

## Files

| File | Change |
|---|---|
| `config/cohort.toml` | New: sampling, ED eligibility and scheduling configuration |
| `src/argus/cohort/__init__.py` | New: public interface |
| `src/argus/cohort/config.py` | New: configuration validation |
| `src/argus/cohort/eligibility.py` | New: population, ED linkage, direct admission, index-stay selection; moved from `measure_ed_coverage.py` |
| `scripts/measure_ed_coverage.py` | Amend: call `argus.cohort.eligibility`; report direct admission, minimum-duration attrition, `care_years` |
| `src/argus/exposure.py` | Amend: strict schema, `TESTS` source, provenance check |
| `scripts/reconstruct_exposure.py` | New: rebuild historical D5, D10 and test candidate pools |
| `tests/**/test_*_real.py` | Amend: sample only development subjects after D6 |
| `docs/cohort_lock.md` | New: committed cohort digests and amendment log |
| `src/argus/cohort/sampling.py` | New: seeded sampling and exclusions |
| `src/argus/cohort/schedule.py` | New: sequential window generation |
| `src/argus/cohort/manifest.py` | New: types, serialisation and provenance |
| `src/argus/cohort/errors.py` | New: explicit cohort errors |
| `scripts/build_cohort.py` | New: CLI entry point |
| `scripts/measure_rendering.py` | Amend: export every candidate, before processing; development subjects only after D6 |
| `tests/cohort/` | New: unit and integration tests |
| `docs/spec_cohort.md` | This specification |
| `docs/spec_ed.md` | Cross-reference: ED eligibility and exposure registry |
| `docs/roadmap.md` | Amend: D6 depends on D10 |
| `docs/cohort_report.md` | New: disclosure-safe eligibility and cohort results |
| `docs/backends/gpu_budget.md` | Update: study workload |

## Out of scope

- ED data integration and visibility rules (D10).
- Clinical extraction or interpretation of admission information.
- Retrospective evaluation of decisions throughout the ED stay.
- Clinical error definitions and harm assessment (D7).
- Agent collaboration and memory implementation (D8, A1–A5).
- Selection of injected-error scenarios (A7).
- Model and topology selection (A7, V1).
- Unflagged-window sampling methodology (V4).
- Statistical confidence intervals and event matching (V1, R1).
- External validation on other hospitals or datasets.

## Residual Risks

- **Admission-context limitations:** ED chief complaints, triage and initial vital signs provide structured context but do not constitute a complete admission letter. Clinical reasoning, examination findings and differential diagnoses may remain unavailable.
- **ED selection bias:** Restricting eligibility to patients with documented ED encounters excludes direct ICU admissions, many planned postoperative cases and some interhospital transfers.
- **Direct-transfer bias:** Requiring ED departure at ICU admission excludes ward deteriorations and delayed ICU admissions (about one third of ED-eligible patients). Exact timestamp equality depends on administrative recording; some clinically direct transfers with a recorded gap are lost.
- **Temporal selection bias:** MIMIC-IV-ED covers fewer care years than MIMIC-IV ICU; no ED-eligible stay falls in anchor group 2020–2022. Practice and guidelines evolve; results reflect the represented era. Reported with D1 `care_years`.
- **Documentation bias:** Requiring a usable chief complaint preferentially selects patients with better documented initial presentations.
- **Temporal mismatch:** Administrative discrepancies between ED departure and ICU admission timestamps may exclude clinically valid cases.
- **Diagnostic anchoring:** chief complaints may be provisional or misleading. In A7 conditions exposing retrospectively coded ED diagnoses, agents must not treat them as confirmed or as known at admission.
- **Small sample:** 50 patients may yield few true errors in individual taxonomy categories. The study remains a feasibility study (L10).
- **Minimum duration bias:** The 6 h eligibility threshold excludes short stays, including some early deaths and rapid transfers.
- **Index-stay bias:** Selecting the first eligible stay excludes subsequent ICU episodes that may contain different safety threats.
- **Unequal contribution:** Patients with long ICU stays contribute more windows and may dominate alert-level outcomes. R1 accounts for patient clustering.
- **Exposure exclusion:** Reconstructed candidate pools are uniform over stays, so patients with more ICU stays are slightly more likely to be excluded from validation.
- **Post-lock contamination:** Exposed validation subjects are kept and reported as deviations; results are shown with and without them.
- **Endpoint inference:** Partial terminal windows may indirectly suggest that observation is ending.
- **Late documentation:** Decisions becoming visible after ICU discharge are not evaluated, even if taken during the ICU stay.
- **Computational workload:** Long stays can substantially increase GPU requirements. A7 may subsample development windows, but the primary validation schedule must remain complete.
- **Generalisability:** Results apply to adult ICU patients with documented ED admission context within MIMIC-IV. They do not establish performance across all ICU admission pathways or prospective clinical effectiveness.


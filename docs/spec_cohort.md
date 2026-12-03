# Spec: Cohort selection and window scheduling (D6)

## Context

ARGUS evaluates clinical decisions across sequential 6 h windows of ICU patients from MIMIC-IV. The primary study assesses the feasibility of identifying clinical errors through retrospective multiagent review.

Understanding the initial clinical presentation is essential for assessing whether subsequent clinical decisions were appropriate. MIMIC-IV alone provides limited information on the reason for admission. D10 integrates MIMIC-IV-ED to provide structured admission context, including chief complaint, triage acuity and initial vital signs. Retrospectively coded ED diagnoses are excluded from the primary study (see `spec_ed.md`).

D6 therefore selects patients admitted to the ICU through the emergency department with documented admission context.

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

## Design

```
MIMIC-IV + MIMIC-IV-ED store (D1, D10)
        │
        ▼
Eligibility and ED linkage assessment
        │
        ├── Admission-context coverage report
        ├── D5 exposure exclusions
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
| D6 | Patient eligibility, cohort separation, sampling and scheduling |
| D10 | ED integration, admission context and ED visibility rules |
| A1 | Execution of scheduled windows, case state and run logs |
| A7 | Development-window subsampling and experimental conditions |
| V1 | Freeze cohort, system and analysis protocol |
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
| ED chronology | ED arrival and departure precede or coincide with ICU admission |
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
4. Have an associated triage record containing a usable chief complaint.

Link ED records through the ED stay identifier. ED and ICU stay identifiers belong to separate namespaces and must not be used interchangeably.

Where multiple ED encounters satisfy the criteria, select the encounter with the latest departure time before or at ICU admission. Resolve ties by ascending ED stay identifier. This rule is shared with D10 (`spec_ed.md`); D6 calls it and does not reimplement it.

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
| Final eligibility | Patients satisfying all inclusion criteria |
| ED diagnosis coverage | Share of eligible patients with ED diagnoses (A7 exploratory conditions only) |
| Triage coverage | Availability of acuity and initial vital signs |
| Other ED coverage | Availability of medication reconciliation and dispensing records |

Compare the eligible population with patients excluded by the ED restriction across:

- Age and sex.
- ICU type and hospital admission type.
- ICU length of stay.
- Care era.
- Hospital mortality, as an aggregate descriptive outcome only.

This assessment characterises selection bias and the resulting study population. No individual clinical outcomes are inspected to decide which patients to include.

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
```

The development cohort size is a configurable initial allocation. The validation cohort size is fixed by the study design.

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
9. Draw the configured number of development subjects from the remaining eligible population using an independent deterministic random stream.
10. Generate the complete window schedule for both cohorts.
11. Write the cohort manifests and aggregate selection report.

Sampling is uniform at subject level, not stay or window level.

The random number generator, sampling algorithm, seed and Python version are recorded. Identical inputs and software versions must produce identical selections, independently of store row order.

Insufficient eligible subjects cause an explicit error. No smaller cohort is returned silently.

### Stratification

The primary cohort uses an unstratified random draw.

At n = 50, stratification across ICU type, age, admission type and care era would create small strata and introduce additional selection decisions.

The distributions of these characteristics are reported after sampling. Imbalances are documented rather than corrected by repeating the draw.

## Validation-cohort hygiene

### D5 measurement subjects

D5 writes its measurement subjects to a local JSON file outside the repository:

```json
{
  "seed": 20261116,
  "config_digest": "<digest>",
  "subject_ids": [1, 2, 3]
}
```

The identifiers above are synthetic.

D6 consumes this format directly. The exclusion file is mandatory for the initial validation draw.

The D5 report currently documents 347 excluded subjects. However, the measurement script also builds decision windows for the heavy-window candidate pool when calculating visible record counts. Its current exclusion export includes the random candidate pool and selected heavy windows, but not all heavy-window candidates.

Before the D6 draw:

- Amend `scripts/measure_rendering.py` to export the union of all random and heavy candidate subject IDs.
- Reconstruct the original candidate pools using the historical seed, sampling parameters, stay ordering, code revision and matching store manifest.
- Preserve the original exclusion list and include the reconstructed candidate subjects.
- Record the store manifest digest and exclusion provenance.

Reconstruction requires no LLM inference or reinspection of clinical records.

D6 refuses to generate the validation cohort if the mandatory exclusion file is absent, malformed or cannot be reconciled with the source dataset.

The addition of ED tables to the store does not invalidate historical D5 exclusions if the original cohort-defining source tables remain unchanged.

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

Routine automated D1/D2 infrastructure verification is distinguished from patient-specific inspection and optimisation. If patient records are inspected or used to tune the system, those subjects enter the exposure registry.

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

The validation manifest is frozen at V1 together with the code, models, prompts and evaluation protocol.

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
        development_exposure.json
    eligibility_report.json
    development.json
    validation.json
    cohort_report.json
```

Cohort manifests contain patient identifiers, ED encounter identifiers and encounter timestamps. They are restricted derived data and must remain outside Git and under the same data-access controls as the source store.

Requirements:

- Output directory outside the repository.
- File permissions restricted to the authorised user.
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
    --d5-exclusions /restricted/d5_subjects.json \
    --development-exclusions /restricted/development_exposure.json \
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
| Eligibility | Number excluded per criterion |
| ED linkage | Coverage among otherwise eligible ICU patients |
| Admission context | Chief complaint coverage |
| Additional ED information | Availability of acuity, vitals and medication records; ED diagnoses reported separately for A7 |
| Development exposure | Number excluded from validation |
| Cohort size | Unique patients, admissions and index stays |
| ICU type | Distribution by `first_careunit` |
| Age | Median, IQR and age groups |
| Sex | Aggregate distribution |
| Care era | Distribution of D1 `care_years` ranges |
| Admission type | Aggregate distribution |
| ED duration | Median and IQR |
| ED to ICU interval | Median and IQR |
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

V1 records the validation manifest digest, ED eligibility criteria and target study population as part of the frozen study protocol.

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

Interpret results within the defined population of adult ICU patients with documented ED admission context, not the entire MIMIC-IV ICU population.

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
12. Missing, malformed or unverified mandatory D5 exclusions cause explicit failure.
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
| `src/argus/cohort/eligibility.py` | New: population, ED linkage and index-stay selection |
| `src/argus/cohort/sampling.py` | New: seeded sampling and exclusions |
| `src/argus/cohort/schedule.py` | New: sequential window generation |
| `src/argus/cohort/manifest.py` | New: types, serialisation and provenance |
| `src/argus/cohort/errors.py` | New: explicit cohort errors |
| `scripts/build_cohort.py` | New: CLI entry point |
| `scripts/measure_rendering.py` | Amend: complete exposure export |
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
- **Documentation bias:** Requiring a usable chief complaint preferentially selects patients with better documented initial presentations.
- **Temporal mismatch:** Administrative discrepancies between ED departure and ICU admission timestamps may exclude clinically valid cases.
- **Diagnostic anchoring:** chief complaints may be provisional or misleading. In A7 conditions exposing retrospectively coded ED diagnoses, agents must not treat them as confirmed or as known at admission.
- **Small sample:** 50 patients may yield few true errors in individual taxonomy categories. The study remains a feasibility study (L10).
- **Minimum duration bias:** The 6 h eligibility threshold excludes short stays, including some early deaths and rapid transfers.
- **Index-stay bias:** Selecting the first eligible stay excludes subsequent ICU episodes that may contain different safety threats.
- **Unequal contribution:** Patients with long ICU stays contribute more windows and may dominate alert-level outcomes. R1 accounts for patient clustering.
- **Exposure exclusion:** Prior D5 sampling disproportionately selected high-volume cases. Excluding these subjects may slightly change the validation sampling frame.
- **Endpoint inference:** Partial terminal windows may indirectly suggest that observation is ending.
- **Late documentation:** Decisions becoming visible after ICU discharge are not evaluated, even if taken during the ICU stay.
- **Computational workload:** Long stays can substantially increase GPU requirements. A7 may subsample development windows, but the primary validation schedule must remain complete.
- **Generalisability:** Results apply to adult ICU patients with documented ED admission context within MIMIC-IV. They do not establish performance across all ICU admission pathways or prospective clinical effectiveness.


# Spec: MIMIC-IV-ED integration — admission context (D10)

## Context

ARGUS agents assess clinical decisions across sequential 6 h ICU windows. Understanding the patient's initial presentation is necessary to assess whether subsequent investigations, treatments and clinical decisions were appropriate.

MIMIC-IV provides admission metadata, clinical observations and hospital records but no dedicated admission letter. MIMIC-IV-Note provides radiology reports and discharge summaries, the latter being unavailable during the evaluated admission.

MIMIC-IV-ED provides structured information about the initial clinical presentation, including:

- Chief complaint.
- Triage acuity and initial vital signs.
- Observations during the ED stay.
- Medication reconciliation.
- Medication dispensing.
- Retrospectively coded ED diagnoses.

D10 integrates this information into the existing D1 snapshot and D5 rendering pipeline without introducing a separate clinical data access mechanism.

D10 also establishes the admission-context eligibility requirements for D6. Both development and validation cohorts are restricted to patients transferred directly from the ED to the ICU with documented ED admission context (`spec_cohort.md`).

### Dependencies

| Deliverable | Dependency |
|---|---|
| D1 | Store, snapshot engine and availability rules |
| D3 | Note integration; discharge-summary sensitivity condition |
| D5 | Rendering, evidence references and token budgets |

D10 must be completed before the definitive D6 cohort draw.

### Roadmap exit criterion

> Six ED tables integrated; 41 tables in store; cross-version linkage verified; D1 ED visibility and current-admission assignment tested; D5 header includes chief complaint, acuity and initial observations; ED coverage measured for D6; token and latency budgets verified; development-exposure exclusions exported. Retrospectively coded ED diagnoses and current-discharge-summary admission extraction permitted only as exploratory A7 conditions, never in the primary leak-free study.

## Design

```
MIMIC-IV-ED source
        │
        ▼
scripts/build_store.py
        │
        ▼
Parquet store (41 tables)
        │
        ├──────────────────────────► D6 eligibility
        │
        ▼
MimicStore
        │
        ▼
availability.Timeline
        │
        ├── ED encounter linkage
        ├── Row availability
        ├── Future-field redaction
        └── Current/past assignment
        │
        ▼
PatientSnapshot
        │
        ▼
DecisionWindow (D2 unchanged)
        │
        ▼
Renderer (D5)
        │
        ├── Header: admission context
        └── Recent evidence: ED records
        │
        ▼
A1 harness ──► Agents
```

D10 extends existing components. It does not introduce a separate ED snapshot engine, renderer or agent.

### Design principles

1. ED records are accessed through D1.
2. All temporal visibility rules remain in `availability.py`.
3. The renderer consumes visible records only.
4. ED information is historical evidence for ICU decision assessment, not an independent ED error-detection task.
5. Source records retain stable evidence references.
6. Retrospective diagnoses are distinguished from contemporaneously documented clinical observations.
7. Missing ED information is represented explicitly and never reconstructed by inference in the primary study.
8. D10 must not access validation patients for development after D6.

## Data source

Target datasets:

| Dataset | Version |
|---|---|
| MIMIC-IV | 3.1 |
| MIMIC-IV-Note | Existing D3 version |
| MIMIC-IV-ED | 2.2 |

MIMIC-IV-ED covers approximately 425,000 ED stays from 2011 to 2019. It contains six tables organised around the ED stay identifier.

The ED and hospital datasets can be linked through patient and admission identifiers. Their actual compatibility must be verified on the installed dataset versions before use.

The source release, checksums and data-access requirements are recorded in the store provenance.

No source data, patient identifiers, clinical text or per-patient linkage results are committed to Git.

### Source tables

| Table | Content | Rows identify |
|---|---|---|
| `edstays` | ED encounter and arrival metadata | ED stay |
| `triage` | Presenting complaint, acuity, initial observations | Triage record |
| `vitalsign` | Repeated ED physiological observations | Observation |
| `medrecon` | Medication reconciliation | Medication and ontology association |
| `pyxis` | Medication dispensing | Dispensation and ontology association |
| `diagnosis` | Retrospective ICD diagnoses | Coded diagnosis |

All six tables are integrated, including tables whose content is restricted from the primary agent-facing snapshot.

Store inclusion does not imply clinical visibility.

## Store integration

Extend `scripts/build_store.py` to support the ED module.

```
<source>/
    hosp/
    icu/
    note/
    ed/
        edstays.csv.gz
        triage.csv.gz
        vitalsign.csv.gz
        medrecon.csv.gz
        pyxis.csv.gz
        diagnosis.csv.gz
```

Converted files:

```
<store>/
    hosp/
    icu/
    note/
    ed/
        edstays.parquet
        triage.parquet
        vitalsign.parquet
        medrecon.parquet
        pyxis.parquet
        diagnosis.parquet
    manifest.json
```

The existing 35-table store becomes a 41-table store.

### Build command

```
uv run python scripts/build_store.py \
    --source <source> \
    --dest <store> \
    --checksums <note-checksums> \
    --checksums <ed-checksums>
```

The checksum paths must resolve against the combined source directory, independently of the original dataset archive layout.

### Conversion rules

Retain the D1 store conventions:

- Verify source checksums before conversion.
- Assign `_row` from the original source record index.
- Sort Parquet records by `subject_id`.
- Preserve source row counts.
- Preserve null values.
- Skip unchanged tables on repeated builds.
- Record source checksums and row counts per table.

Existing hospital, ICU and note Parquet files must not be rewritten when their source checksums and manifest entries remain valid.

An ED-enabled build requires all six ED source tables. Partial ED installations fail explicitly.

### Source typing

The CSV sniffer must not determine the type of clinically or structurally important ED fields.

| Fields | Type |
|---|---|
| `subject_id`, `hadm_id`, `stay_id` | Integer |
| `seq_num`, `icd_version`, `med_rn`, `gsn_rn`, `etc_rn` | Integer |
| `intime`, `outtime`, `charttime` | Timestamp |
| `temperature`, `heartrate`, `resprate`, `o2sat`, `sbp`, `dbp`, `acuity` | Numeric |
| `chiefcomplaint`, `pain`, `rhythm`, `name`, `icd_title` | String |
| `icd_code`, `gsn`, `ndc`, `etccode`, `etcdescription` | String |
| `arrival_transport`, `disposition` | String |

Preserve leading zeros in medication and diagnosis identifiers.

Pain is free text and must not be coerced into a numeric value.

### Compatibility

Existing 35-table stores remain usable for D1–D5 infrastructure tests and explicit non-ED experimental conditions.

The store must distinguish:

- Complete ED module.
- ED module not installed.
- Incomplete or invalid ED module.

An absent ED module is not equivalent to a patient having no ED record.

`MimicStore` determines the module state once, at construction, from the manifest and the six Parquet files:

```python
class EdModule(Enum):
    COMPLETE = "complete"
    NOT_INSTALLED = "not_installed"  # no ed/ entry in manifest, no ed/ directory
```

An incomplete or invalid module (some ED tables missing, or manifest and Parquet row counts disagreeing) raises at construction. It is never served as partial data.

With `NOT_INSTALLED`, the store never reads ED Parquet files. `Timeline.visible()` returns an empty frame with the common columns and `ed_stay_id` for every ED table, so `Domain.ED_CONTEXT` always exists in both periods.

D6 and the primary V2 study require `EdModule.COMPLETE`.

## Encounter linkage

### Identifiers

ED records use `stay_id` to identify the ED encounter. The existing ARGUS common `stay_id` column refers to the ICU stay.

To avoid collisions and semantic ambiguity, ED identifiers are normalised to `ed_stay_id` when entering the snapshot.

The original source identity is retained through `(source_table, source_row)`.

For ED records:

| Common or additional field | Meaning |
|---|---|
| `subject_id` | Patient |
| `hadm_id` | Associated hospital admission, if available |
| `stay_id` | Null; not an ICU-specific record |
| `ed_stay_id` | ED encounter identifier |
| `source_table` | ED source table name |
| `source_row` | Original source record index |

The five ED child tables inherit `hadm_id` from their parent `edstays` record.

Join using `(subject_id, ed_stay_id)`. A matching ED stay identifier alone is insufficient if patient identifiers disagree.

Normalisation (`stay_id` → `ed_stay_id`) and `hadm_id` inheritance happen in `availability.py` before the common columns are attached, so the ICU `stay_id` column of every ED row is null.

Child tables do not reuse `_inherit()`, which copies the parent's times:

| Child table | `hadm_id` | Event and available time |
|---|---|---|
| `triage` | Parent | Parent `intime` |
| `vitalsign`, `medrecon`, `pyxis` | Parent | Own `charttime` |
| `diagnosis` | Parent | Never visible in the primary condition |

A child row whose parent is missing or belongs to another subject is dropped.

### Current-admission ED encounter

The ED encounter associated with the current ICU admission must satisfy:

- Same `subject_id`.
- Same `hadm_id`.
- Valid ED arrival and departure timestamps.
- ED arrival before departure.
- ED departure at or before ICU admission plus `ED_ICU_OVERLAP_TOLERANCE`.

Administrative ED departure times can trail ICU admission by minutes. `ED_ICU_OVERLAP_TOLERANCE` is a named constant fixed from the compatibility audit (implementation step 3) before linkage is implemented, recorded in `docs/ed_coverage.md`, and never changed after the D6 draw. Until then, its value is 0.

No snapshot cutoff criterion is needed: `at >= icu_intime`, so a qualifying encounter has always started by `at`. Its departure can follow `at` only within the tolerance; departure fields are then redacted (see Temporal availability).

Where multiple encounters qualify, select the one with the latest ED departure time.

Resolve equal departure times by ascending ED stay identifier.

This rule is shared with D6. The cohort selector and snapshot engine must not implement independently evolving linkage heuristics.

### Missing or inconsistent linkage

Do not infer a hospital admission link solely from temporal proximity.

If `hadm_id` is missing, the ED encounter may be retained as historical ED evidence where applicable, but it cannot establish current-admission context or D6 eligibility.

Records with inconsistent patient identifiers, missing parent encounters or invalid chronology are excluded from agent-facing evidence and counted in the integration report.

Do not silently modify source identifiers or timestamps to improve coverage.

### Compatibility audit

Before the cohort draw, measure:

- ED subjects present in `hosp/patients`.
- Non-null ED admission identifiers matching `hosp/admissions`.
- ED encounters matching the hospital transfer timeline.
- Agreement between ED timestamps and hospital admission ED timestamps.
- Unmatched, conflicting and multiple links.
- ED departures occurring after ICU admission.
- Missing and invalid encounter timestamps.

Report cross-version incompatibilities explicitly.

The purpose is to verify linkage and temporal alignment between MIMIC-IV 3.1 and MIMIC-IV-ED 2.2, not to force all ED records into the hospital dataset.

## Snapshot integration

### Domain

Add one dataset-independent domain:

```python
class Domain(Enum):
    # Existing domains unchanged
    ED_CONTEXT = "ed_context"
```

All six ED tables feed this domain, subject to the visibility policy.

A dedicated domain keeps the semantics of ED observations, medication reconciliation and dispensing explicit without introducing them into existing ICU medication administration or decision categories.

The snapshot continues to expose records through:

```python
snapshot.current.get(Domain.ED_CONTEXT)
snapshot.past.get(Domain.ED_CONTEXT)
```

The existing 14 domains gain one additional domain. Their schemas and visibility policies remain unchanged except for the explicit current-admission ED assignment described below.

### Current encounter

Extend `CurrentEncounter` with an optional ED encounter identifier.

```python
@dataclass(frozen=True)
class CurrentEncounter:
    # Existing fields unchanged
    ed_stay_id: int | None = None
```

This field identifies a qualifying, visible ED encounter associated with the current ICU admission.

`ed_stay_id = None` alone cannot distinguish a missing module from a missing encounter. The snapshot therefore also carries the module state:

```python
@dataclass(frozen=True)
class PatientSnapshot:
    # Existing fields unchanged
    ed_module: EdModule = EdModule.NOT_INSTALLED
```

| `ed_module` | `ed_stay_id` | Meaning |
|---|---|---|
| `NOT_INSTALLED` | `None` | No ED data in store |
| `COMPLETE` | `None` | No qualifying ED encounter |
| `COMPLETE` | set | Qualifying ED encounter |

Clinical information remains in the domain frames rather than being duplicated into the encounter object.

No separate public ED data access interface is required.

### Current versus past

D1 currently classifies records as current if:

`event_time >= current.admittime`

This is insufficient for ED records because the ED stay may begin before formal hospital admission.

`Timeline.split()` already implements the required rule (audit I3): a record is current if `event_time >= admittime`, its `hadm_id` is the current admission, or `hadm_id` is null and `event_time >= edregtime`. Once ED child rows inherit `hadm_id` from `edstays`, current-admission ED records preceding `admittime` are current without changing `split()`.

`split()` stays unchanged. ED records are filtered before it, in the ED availability rules (`extra_keep`):

| Condition | Assignment |
|---|---|
| ED encounter is the qualifying encounter of the current admission | Current (via `hadm_id`) |
| ED encounter linked to the current `hadm_id` but not qualifying (e.g. invalid chronology) | Excluded, counted in the integration report |
| Other ED encounter linked to the current `hadm_id` when another one qualifies | Excluded, counted in the integration report |
| ED encounter linked to a previous hospital admission | Past (via `split()`) |
| Unlinked ED encounter with departure before the current `edregtime` | Past (via `split()`) |
| Unlinked ED encounter overlapping or following the current `edregtime` | Excluded: `split()` would otherwise mark it current |
| Inconsistent identifiers or missing parent | Excluded |

Exclusion before `split()` means no ED row reaches the current period unless it belongs to `CurrentEncounter.ed_stay_id`.

The assigned period does not change `event_time` or `available_time`.

For example, a chief complaint recorded on ED arrival 4 h before hospital admission belongs to the current admission's ED context, not to clinical history.

Add D1 current/past acceptance tests for each row of the table above.

## Temporal availability

### General rule

A record may appear in the snapshot only if:

`event_time <= at` and `available_time <= at`

MIMIC-IV-ED does not provide independent storage timestamps for these clinical records. Consequently, availability must be approximated from encounter and charting timestamps.

All such approximations are documented.

### Availability table

| Source | Event time | Available time | Primary-study policy |
|---|---|---|---|
| `edstays` | ED `intime` | ED `intime` | Redact future departure information |
| `triage` | ED `intime` | ED `intime` | Approximation of triage time |
| `vitalsign` | `charttime` | `charttime` | Visible when charted |
| `medrecon` | `charttime` | `charttime` | Visible when reconciliation documented |
| `pyxis` | `charttime` | `charttime` | Visible when dispensing charted |
| `diagnosis` | ED `outtime` as a retrospective episode anchor | Unverified | Excluded |

### ED encounter

An ED encounter becomes visible at its arrival time.

Before ED departure:

- `outtime` is null.
- `disposition` is null.
- The final ED length of stay is unavailable.

For the qualifying encounter this applies only within `ED_ICU_OVERLAP_TOLERANCE` after ICU admission. It remains a safety rule for any other ED encounter open at `at`.

`hadm_id` is not redacted: `current_encounter()` guarantees `at >= admittime` for the current admission, and previous admissions are already established.

At or after ED departure, completed ED encounter metadata may be exposed when consistent with the current snapshot.

ED outcome fields must not be interpreted as hospital or ICU outcomes.

Gender and race from `edstays` are not separately rendered. D1 demographics remain authoritative.

### Triage

The `triage` table contains no independent observation timestamp. The closest available approximation is the parent ED arrival time.

At `at >= ed.intime`, make the triage information available.

The following fields remain associated with the same source record:

- `chiefcomplaint`
- `acuity`
- `temperature`
- `heartrate`
- `resprate`
- `o2sat`
- `sbp`
- `dbp`
- `pain`

The snapshot records that ED arrival is an approximate, rather than observed, triage timestamp.

No triage information is visible before ED arrival.

For D6 patients, ED departure occurs before or at ICU admission. Consequently, triage information belongs to an already completed ED encounter at the beginning of ICU evaluation.

An optional A7 sensitivity condition may release triage information only at ED departure.

### Vital signs

Release each observation at `charttime`.

A future measurement is never included, even if the ED encounter itself is already visible.

Missing charting timestamps result in exclusion of the affected record from time-sensitive evidence.

Do not impute missing observation times using ED arrival or departure.

Records charted after ED departure are not automatically moved backwards. They retain their recorded timestamps and are reported in the temporal-consistency audit.

### Medication reconciliation

Release each record at its documented `charttime`.

Medication reconciliation documents medications reported or established during reconciliation. It does not establish that:

- The patient took the medication before admission.
- The medication was prescribed by the ED team.
- The medication was administered.
- The medication was continued during the admission.

These distinctions are preserved in the representation.

Multiple therapeutic-class associations may exist for the same medication. They must not be rendered as multiple independent medication events.

One rendered medication-history entry = rows sharing `(ed_stay_id, charttime, name, gsn, ndc)`; rows within it differ only in `etc_rn`, `etccode` and `etcdescription`. Therapeutic classes are listed once per entry, in `etc_rn` order.

### Pyxis dispensing

Release each record at `charttime`.

Pyxis records represent medication dispensing information. They do not independently establish that the medication reached the patient or was administered at a particular dose.

Multiple GSN classifications may represent the same dispensation.

One rendered dispensation = rows sharing `(ed_stay_id, charttime, med_rn)`; rows within it differ only in `gsn_rn` and `gsn`. Preserve all contributing source references.

Do not merge records solely because the medication name is identical.

### ED diagnoses

The ED `diagnosis` table contains ICD diagnoses assigned retrospectively after ED discharge for billing purposes.

The exact coding time is unavailable.

The original roadmap proposed release at ED departure. This is not sufficient to establish that the coded diagnosis was available to clinicians at that time.

Therefore:

- Retain all diagnosis records in the restricted store.
- Exclude ED billing diagnoses from primary D1 snapshots.
- Do not render them as admission diagnoses in the primary D5 header.
- Do not expose them through primary agent tools or case state.
- Do not use them to establish D6 eligibility.

A7 may introduce them as an explicitly retrospective sensitivity condition.

Any such condition must label the diagnoses as retrospectively coded and retain their original source references.

This condition does not constitute a leak-free clinical reconstruction.

### Current-admission discharge summaries

D3's prohibition remains unchanged.

Current-admission discharge summaries and their detail records are never exposed through the primary D1 snapshot.

ED coverage or chief complaint quality must not affect this prohibition.

## Decision-window integration

D2 continues to evaluate clinician decisions becoming visible within:

`start < known <= at`

No new decision categories are introduced.

ED tables are not added to `decisions.py`'s `SOURCE_TABLES`.

Specifically:

| ED record | Interpretation |
|---|---|
| Triage | Initial clinical assessment |
| Vital signs | Observed evidence |
| Medication reconciliation | Documented medication history |
| Pyxis dispensing | Dispensing evidence |
| Retrospective diagnosis | Exploratory diagnostic context |

None of these records independently becomes an ICU decision.

An agent may use ED evidence to assess whether an ICU clinician appropriately responded to the initial clinical presentation.

The evaluation of decisions made during the ED stay itself remains outside D10.

D7 determines whether an earlier clinical decision or an ongoing consequence can constitute an error within the evaluated ICU interval.

## Window rendering

Extend D5 without changing its overall section order.

```
=== WINDOW ===
Demographics
Hospital admission
ED admission context
ICU encounter
Services and care units

=== DECISIONS ===
...

=== CURRENT STATE ===
...

=== TRENDS ===
...

=== RECENT EVIDENCE ===
...

=== NOTES ===
...

=== PAST ADMISSIONS ===
...

=== COVERAGE ===
...
```

### Header

The ED admission-context block belongs to the mandatory header.

It contains:

1. ED arrival and departure, where available.
2. Arrival transport.
3. Chief complaint.
4. Triage acuity.
5. Initial triage observations.
6. Medication history: every visible medication-reconciliation entry of the qualifying encounter, one line each
   (classes listed once), labelled as not proof of intake or administration; `NOT RECORDED` when none is visible.

The block is present in every window of the current admission, independently of the recent-evidence lookback.

This ensures that the initial presentation remains accessible even during prolonged ICU stays and across experimental arms without longitudinal agent memory.

Example, synthetic data:

```
ED ADMISSION CONTEXT

[E3FX2D8QK] ED arrival T-1d 00:40; departure T-1d 04:20;
arrival by ambulance.

[E9K4W7P2M] Triage (time approximated by ED arrival):
chief complaint: Shortness of breath, chest discomfort;
acuity 2; HR 112 bpm; RR 28/min; SpO2 91%;
BP 98/65 mmHg; temperature 99.1 °F; pain 7.
```

All information is derived from visible source records.

Every header statement carries a reference: encounter fields reference the `edstays` row; chief complaint, acuity and observations share the single `triage` row reference, so the triage block is rendered as one referenced statement.

The header does not contain an LLM-generated interpretation of the admission reason.

### Missing admission context

| Situation | Rendering |
|---|---|
| `snapshot.ed_module is NOT_INSTALLED` | `ED MODULE NOT AVAILABLE` |
| `COMPLETE` and `current_encounter.ed_stay_id is None` | `NO LINKED ED ENCOUNTER` |
| No visible triage record | `TRIAGE NOT RECORDED` |
| Missing chief complaint | `CHIEF COMPLAINT NOT RECORDED` |
| Missing acuity | `ACUITY NOT RECORDED` |
| Missing individual observation | `NOT RECORDED` |

The renderer must not imply that missing information means a clinical assessment was not performed.

For the primary D6 population, a missing qualifying ED encounter or unusable chief complaint indicates an eligibility or integration inconsistency and must be investigated.

### Additional ED observations

Visible records from the current ED encounter are available through `Domain.ED_CONTEXT`.

Within the existing `RECENT_EVIDENCE` section:

- ED vital signs are presented as historical ED observations.
- Medication reconciliation is presented as documented medication history.
- Pyxis dispensing is explicitly identified as dispensing.
- Records owned by the header are not repeated.

Use the existing D5 24 h recent-evidence lookback and token-budget mechanism.

Once records fall outside the lookback, they remain accessible in the D1 snapshot for authorised evidence tools. They are not automatically included in every subsequent prompt.

The mandatory chief complaint and triage context remain in the header.

Medication reconciliation is the patient's documented home-medication list and stays relevant for the whole stay (e.g. a held anticoagulant). Under the 24 h lookback it would leave the prompt after the first windows following ED departure, and on real windows ED evidence is crowded out of the remaining budget (median 0 rendered ED tokens, `docs/rendering_budget.md`). The primary condition therefore renders it in the header every window (`ed_medication_history = "header"`, revised 2026-12-03). Medication lists are bounded per encounter (MIMIC-IV-ED: median 7, p99 29, max 92 entries). Rendering it as budgeted recent evidence instead (`"recent_evidence"`) is an A7 arm.

Historical ED records from unrelated encounters remain available in the past snapshot. D10 does not expand the default `PAST_ADMISSIONS` rendering to include every previous ED visit.

### Units

Preserve clinical measurement units explicitly.

| Variable | Unit |
|---|---|
| Temperature | °F, as recorded by the ED module |
| Heart rate | bpm |
| Respiratory rate | Breaths/min |
| Oxygen saturation | % |
| Systolic and diastolic pressure | mmHg |
| Pain | Recorded value or text |
| Acuity | ESI scale, 1–5 |

MIMIC-IV-ED documentation notes that some temperature values may have been incorrectly recorded in Celsius.

Do not silently convert or correct suspicious values.

D5 renders the recorded value and documented source unit. Any deterministic physiological plausibility checks belong to the appropriate downstream component.

ED values are not presented as current ICU measurements.

### Evidence ownership

Retain the D5 ownership rules:

- ED encounter, selected triage and medication-reconciliation records belong to the header.
- Additional eligible ED records belong to recent evidence.
- A source record appears in one rendering section only.
- Repeated references may point to the same record.
- Every clinical statement in the ED context has a resolvable source reference.

Where multiple raw rows represent one dispensation or medication-history entry, the displayed item retains references to the contributing records.

Grouping must not destroy traceability.

### Escaping

Chief complaints, medication names, pain descriptions and rhythm descriptions are untrusted source data.

Apply the existing D5 escaping mechanism.

Clinical text cannot introduce:

- New section markers.
- Agent instructions.
- Synthetic evidence references.
- Tool invocations.
- Role delimiters.

The original clinical content remains recoverable through the referenced source record.

## Token budget

D10 retains the existing D5 rendering budget structure.

The total token budget remains 16,000 until remeasurement demonstrates that an adjustment is necessary.

Existing quotas:

| Section | Budget |
|---|---:|
| Header | Mandatory |
| Decisions | Mandatory |
| Current state | 3,000 |
| Trends | 3,600 |
| Notes | 3,000 |
| Past admissions | 1,500 |
| Recent evidence | Remainder |
| Coverage | Mandatory |

ED admission context increases mandatory header size and reduces the space available for optional evidence.

Do not remove the chief complaint solely to satisfy an optional evidence quota.

If mandatory content cannot fit, raise the existing `RenderingBudgetError`.

### Configuration

Extend `config/rendering.toml`:

- Increment `format_version`.
- Add `ed_context` to the recent-domain priority list.
- Define its deterministic position after existing clinical domains.
- Retain the existing tokenizer set and total budget.

Any alternative ED rendering order, availability approximation or context-selection policy constitutes a distinct experimental condition.

Record it through the rendering configuration digest and run provenance.

### Measurement

Repeat D5 token measurements on real ED-linked windows.

Report:

- Additional mandatory header tokens.
- ED records per window.
- ED tokens per configured tokenizer.
- Change in remaining recent-evidence budget.
- Domain-level omissions.
- Mandatory rendering failures.
- Snapshot and rendering latency.

Use only development-exposed patients before D6 or the development cohort after D6.

All candidate subjects inspected during measurement enter the exclusion registry.

## D6 eligibility and coverage

D10 supplies verified ED linkage and structured admission context to D6.

A patient is eligible for the primary cohorts only if the selected ICU stay has:

- A qualifying ED encounter linked to the same hospital admission.
- ED departure before or at ICU admission.
- A usable, documented chief complaint.
- Direct transfer: ICU admission at exactly the ED departure of the selected encounter (D6 criterion, `spec_cohort.md`).

The encounter is selected by `select_admission_ed` first; the chief complaint and direct transfer are then checked on that encounter only, without fallback.

ED diagnoses, medication reconciliation and complete vital signs are not mandatory.

The chief complaint is considered usable if it is non-null, non-blank and not composed entirely of a predefined missing-information or deidentification placeholder.

The exact placeholder list is shared with D6 and fixed before sampling.

Do not use an LLM to determine whether a complaint is clinically informative enough.

### Coverage report

`scripts/measure_ed_coverage.py`

Measure coverage on the installed store without invoking an LLM.

Report both patient-level and ICU-stay-level counts.

| Measure | Purpose |
|---|---|
| Total ICU population | Denominator |
| Otherwise eligible ICU population | D6 base eligibility |
| Matching ED encounter | Linkage coverage |
| Qualifying ED chronology | Temporal consistency |
| Usable chief complaint | Admission-context coverage |
| Direct ICU admission | D6 population (ED departure = ICU admission) |
| Excluded solely by minimum ICU duration | D6 attrition |
| Triage acuity present | Additional context availability |
| Initial vital signs present | Observation completeness |
| ED diagnosis present | Exploratory condition availability |
| Medication reconciliation present | Medication history coverage |
| Dispensing records present | Dispensing evidence coverage |
| Multiple qualifying encounters | Linkage ambiguity |
| Final eligible population | D6 sampling frame |

The coverage report also characterises:

- ED length of stay.
- Interval from ED departure to ICU admission.
- ICU type.
- Admission type.
- Care era, as D1 `care_years` at ICU admission.
- Age and sex.

Compare ED-linked and non-linked populations to identify selection effects.

Eligibility comes from `argus.cohort.eligibility`, shared with D6; the script does not implement its own criteria.

The final sample size and selection remain D6 responsibilities.

No patient is individually selected based on the coverage report.

## Exploratory admission-context conditions

D10 establishes four admission-context variants for A7:

| Condition | Information |
|---|---|
| Primary ED context | Contemporaneous ED information under the specified visibility assumptions |
| ED context withheld | Existing D1/D5 context without ED module information |
| Medication history as recent evidence | Primary ED context, with medication reconciliation in budgeted recent evidence (24 h lookback) instead of the header |
| Retrospective enrichment | ED billing diagnoses or extracted admission fields from discharge summaries |

The conditions use identical development patients and evaluation windows.

Retrospective ED diagnosis enrichment and discharge-summary extraction should be evaluated as separate arms where feasible, rather than combining both sources into one condition.

### Discharge-summary extraction

Design belongs to A7 (`spec_internal_eval.md`), not D10. D10 fixes only the constraints any such arm must meet:

- Separate, restricted preprocessing path; never through `SnapshotEngine`. D1's current-discharge-note prohibition is not relaxed.
- Extracts only chief complaint, presenting reason and admission diagnosis, each supported by a cited passage of the source note; unsupported fields stay null.
- Never extracts hospital or ICU course, later interventions, treatment response, complications, discharge condition or outcomes.
- Never supplies D6 eligibility, primary agent memory or caches shared with primary runs; never runs on validation patients for development.
- Rendered under `RETROSPECTIVELY EXTRACTED ADMISSION CONTEXT — NOT VERIFIED AVAILABLE AT DECISION TIME`.
- A hindsight audit on development patients (unsupported facts, post-admission or outcome information, agreement with ED evidence) precedes any use.

If MIMIC-IV-ED is unobtainable, the primary ED-restricted cohort cannot be constructed. A change to the primary population requires an explicit protocol revision rather than automatic substitution of retrospective summaries.

## Public API

Changes are intentionally limited.

### Data vocabulary

```python
class Table(Enum):
    # Existing tables unchanged
    EDSTAYS = "ed/edstays"
    TRIAGE = "ed/triage"
    VITALSIGN = "ed/vitalsign"
    MEDRECON = "ed/medrecon"
    PYXIS = "ed/pyxis"
    ED_DIAGNOSIS = "ed/diagnosis"
```

```python
class Domain(Enum):
    # Existing domains unchanged
    ED_CONTEXT = "ed_context"
```

Add the normalised ED encounter identifier:

```python
ED_STAY_ID = "ed_stay_id"
```

Extend `CurrentEncounter` with `ed_stay_id` and `PatientSnapshot` with `ed_module: EdModule`.

The common columns retain their existing order. ED-specific fields follow them.

### Snapshot engine

Existing methods remain unchanged:

```python
SnapshotEngine.get_snapshot(subject_id, at)

SnapshotEngine.get_window(
    subject_id,
    at,
    window=timedelta(hours=6),
)
```

The primary snapshot interface has no option to reveal current-admission discharge summaries or retrospectively coded ED diagnoses.

### Shared linkage helper

Add an internal encounter-linkage function:

```python
select_admission_ed(
    edstays,
    subject_id,
    hadm_id,
    icu_intime,
) -> EdEncounter | None
```

D1 and D6 use the same encounter-linkage criteria.

`edstays` is the subject's raw, unredacted rows: D6 has no `at`, and every criterion uses times at or before `icu_intime + ED_ICU_OVERLAP_TOLERANCE`, so D1 gains no future information beyond the tolerance window, whose fields are redacted.

This function performs identity and chronology matching. Temporal visibility and field redaction remain in `availability.py`.

The renderer does not perform encounter linkage itself.

## Data protection and validation hygiene

MIMIC-IV-ED is subject to credentialed data-access requirements.

Apply the same restrictions used for existing MIMIC-IV data:

- Restricted local store and derived artefacts.
- No clinical data or patient identifiers in Git.
- No patient-level examples in public reports.
- No unauthorised external transmission.
- D4 backend and retention policies apply to all ED context.

D10 precedes D6. Therefore, patients exposed during integration and debugging must be registered before the validation sample is drawn.

Maintain a local exposure file in the D5 exclusion-file format, extended with its origin:

```json
{
  "source": "D10",
  "seed": 0,
  "config_digest": "<rendering config digest, or null>",
  "store_manifest_sha256": "<digest>",
  "subject_ids": [1, 2, 3]
}
```

The identifiers above are synthetic. `scripts/measure_rendering.py` adds `source` (`"D5"`) and `store_manifest_sha256` to its existing output, so D6 reads every exposure file with one parser and treats `subject_ids` as the only exclusion key.

Aggregate-only automated coverage measurements do not constitute patient-specific development exposure.

Patient-specific inspection, rendering measurements, debugging or clinical interpretation does.

D6 consumes this exposure registry alongside the D5 exclusion file.

Amendment (D6 review, 2026-12-04): the D10 rendering export (346 subjects) omits heavy-pool candidates whose windows were built to rank record volume. D6 reconstructs the full D10 candidate pool at the original code revision before the draw (`spec_cohort.md`, "Historical exposures").

## Acceptance Criteria

1. The ED-enabled store contains exactly 41 expected tables.
2. All six ED source tables pass checksum and row-count verification.
3. Rebuilding the store does not rewrite unchanged hospital, ICU or note tables.
4. Missing ED data yield `EdModule.NOT_INSTALLED`; partially installed ED data raise at store construction.
5. Existing 35-table stores remain usable for non-ED infrastructure tests.
6. ED identifiers and clinical fields preserve their specified data types.
7. Every exposed ED child record has a valid same-subject parent encounter.
8. ED and ICU identifiers are not conflated.
9. Current-admission ED linkage requires matching patient and hospital admission identifiers and qualifying chronology.
10. Multiple qualifying ED encounters are resolved deterministically.
11. Current-admission ED records preceding formal hospital admission appear in the current ED domain.
12. Unrelated historical ED encounters do not populate the current-admission header.
13. No ED row has `event_time > at` or `available_time > at` in the primary snapshot.
14. ED triage records are invisible before ED arrival.
15. ED departure and disposition are withheld before departure.
16. Future vital signs, medication reconciliation and dispensing records are invisible.
17. Missing charting timestamps are not imputed to earlier encounter times.
18. Retrospectively coded ED diagnoses are absent from primary agent-visible records, including all tool-accessible evidence.
19. Current-admission discharge summaries remain prohibited under D3.
20. D2 decision categories and source-table selection remain unchanged.
21. Pyxis records do not become medication administration decisions.
22. Medication reconciliation does not become a prescription or administration record.
23. The D5 header includes the selected ED encounter, chief complaint, acuity and available initial observations.
24. ED admission context remains in the header across consecutive ICU windows.
25. Every rendered ED clinical statement has a resolvable evidence reference.
26. Source-row ownership prevents duplicate rendering across sections.
27. Ontology multiplicity does not produce duplicate inferred medication events.
28. Missing ED information is explicitly represented without fabricated clinical values.
29. Clinical text containing misleading instructions or section markers is escaped.
30. ED information respects the existing mandatory-content and token-budget rules.
31. Rendering remains deterministic across the configured backend tokenizers.
32. Real-data measurements report ED linkage, chronology, admission context and optional-field coverage.
33. D6 and D1 return the same qualifying ED encounter for selected patients.
34. All patient-specific D10 development exposures are exported for D6 exclusion.
35. Retrospective enrichment cannot enter the primary D1/D5 condition.
36. Existing D1–D5 regression tests remain green.
37. Real-data snapshot and decision-window p95 latency remains within the existing 3 s warm-cache tripwire, or any regression is explicitly resolved before completion.
38. No ED row reaches the current period unless it belongs to `CurrentEncounter.ed_stay_id`; non-qualifying encounters linked to the current admission, and unlinked encounters overlapping it, are excluded and counted.
39. The renderer distinguishes `ED MODULE NOT AVAILABLE` from `NO LINKED ED ENCOUNTER` using `PatientSnapshot.ed_module` alone.
40. `ED_ICU_OVERLAP_TOLERANCE` is fixed and documented in `docs/ed_coverage.md` before the D6 draw.
41. D5 and D10 exposure files share one format and are read by one D6 parser.

## Tests

| Level | Coverage |
|---|---|
| Store | Six ED files, checksums, row counts, typing, idempotency |
| Unit | ED linkage, missing identifiers, chronology, deterministic tie-breaking |
| Availability | Future ED arrival, discharge redaction, future charting, missing timestamps |
| Domain | Current-admission pre-hospital records versus historical ED records |
| Semantics | Dispensing versus administration, reconciliation versus prescription |
| Rendering | Header completeness, persistence, units, missing data, evidence references |
| Security | Untrusted text escaping and retrospective-source isolation |
| Integration (fixture store) | Complete D1–D2–D5 pipeline with ED |
| Integration (real store) | Linkage coverage, visibility invariants, latency and token measurement |
| Cohort integration | Shared eligibility and exclusion contracts with D6 |

### Sentinel fixture

Extend `tests/data/conftest.py` with synthetic ED records containing:

- A valid current-admission ED stay before hospital admission.
- Initial triage observations.
- A historical ED encounter.
- A future ED encounter.
- A child row with inconsistent `subject_id`.
- A record with missing `charttime`.
- A vital sign visible exactly at `at`.
- A vital sign charted after `at`.
- Medication reconciliation with multiple ontology associations.
- Pyxis dispensing with multiple GSN associations.
- Retrospectively coded diagnoses.
- Chief complaint containing misleading instructions.
- A non-qualifying ED stay linked to the current admission (departure after ICU admission beyond the tolerance).
- An unlinked ED stay overlapping the current admission.
- A store without the ED module.

The fixture must demonstrate that valid pre-hospital admission context becomes current evidence while future and retrospective information remain inaccessible.

### Testing convention

Follow the existing D1–D5 testing approach.

Each test documents:

- `protects`: intended property.
- `fails_when`: incorrect behaviour rejected.
- `no_claim`: what passing the test does not establish.

Passing temporal tests establishes consistency with the specified availability assumptions. It does not prove that every ED observation was contemporaneously known to clinicians.

## Implementation sequence

1. Obtain authorised MIMIC-IV-ED 2.2 data and verify release provenance.
2. Extend the store builder and explicit ED schema typing.
3. Measure cross-version linkage and timestamp consistency; fix `ED_ICU_OVERLAP_TOLERANCE`.
4. Implement shared ED encounter linkage.
5. Extend the domain vocabulary and normalised identifiers.
6. Implement ED availability and current/past assignment.
7. Extend the fixture store and temporal sentinel tests.
8. Implement D5 admission-context rendering and ED evidence formatting.
9. Run D1–D5 regression tests.
10. Measure real-data coverage, token budgets and latency.
11. Export D10 development-exposure exclusions.
12. Finalise the D6 eligible sampling population.

The retrospective extraction and diagnosis-enrichment experimentation may be implemented during A7. Neither is required to complete the primary D10 integration.

## Files

| File | Change |
|---|---|
| `scripts/build_store.py` | Add ED conversion, typing and module checks |
| `src/argus/data/domains.py` | Add ED tables, domain and identifier |
| `src/argus/data/store.py` | Extend source labels; `EdModule` detection |
| `src/argus/data/encounters.py` | New: shared ED encounter linkage |
| `src/argus/exposure.py` | New: shared D5/D10 exposure-file format and D6 parser |
| `src/argus/data/availability.py` | ED identifier normalisation, `hadm_id` inheritance, availability, redaction and pre-`split()` exclusion |
| `src/argus/data/snapshot.py` | `CurrentEncounter.ed_stay_id`, `PatientSnapshot.ed_module`; correct the stale `current`/`past` comments to the I3 rule |
| `src/argus/data/engine.py` | Assemble ED context through existing snapshot interface |
| `src/argus/rendering/renderer.py` | Admission-context header and ED evidence |
| `src/argus/rendering/format.py` | ED-specific clinical formatting |
| `src/argus/rendering/config.py` | ED-related configuration validation |
| `config/rendering.toml` | Format version and ED selection priority |
| `scripts/measure_ed_coverage.py` | New: linkage and eligibility coverage |
| `scripts/measure_rendering.py` | ED token measurement; exposure file gains `source` and `store_manifest_sha256` |
| `tests/data/conftest.py` | Synthetic ED tables and sentinel records |
| `tests/data/test_ed.py` | New: ED linkage and visibility tests |
| `tests/data/test_build_store.py` | ED conversion tests |
| `tests/data/test_engine_real.py` | ED visibility and amended current/past invariants |
| `tests/rendering/test_ed_rendering.py` | New: ED rendering and isolation tests (distinct basename: no test packages) |
| `docs/spec_ed.md` | This specification |
| `docs/spec_snapshot_engine.md` | Amend domain and availability contracts |
| `docs/spec_rendering.md` | Amend header, ownership and ED evidence rules |
| `docs/spec_cohort.md` | D10 linkage and admission-context dependency |
| `docs/ed_coverage.md` | New: disclosure-safe real-data coverage report |
| `docs/rendering_budget.md` | Updated token measurement |
| `docs/roadmap.md` | Revised D10 exit criterion and D6 dependency |

## Out of scope

- Development and validation patient sampling (D6).
- Evaluating the entire ED stay for clinical errors.
- Reconstruction of a full admission letter.
- Automated clinical interpretation of chief complaints.
- Diagnosis prediction.
- Inferring medication administration from dispensing.
- Reconstructing unrecorded clinical interventions.
- Physiological plausibility checks beyond representation requirements.
- Clinical error taxonomy and harm grading (D7).
- Agent collaboration and memory (D8, A1–A5).
- Selection of the primary model and experimental conditions (A7, V1).
- Integration of MIMIC-CXR, ECG or other MIMIC modules.

## Residual Risks

- **Incomplete admission narrative.** Structured ED records do not contain the complete clinical history, physical examination, reasoning or differential diagnoses of a conventional admission letter.
- **Triage timing.** ED arrival approximates triage time. The actual assessment may have occurred later.
- **Charting latency.** ED observations lack independent storage timestamps. Recorded charting time is an imperfect proxy for availability.
- **Retrospective coding.** ED billing diagnoses cannot be assumed contemporaneous. They remain excluded from primary inputs.
- **Coverage bias.** MIMIC-IV-ED covers a narrower period than MIMIC-IV. ED eligibility may alter the distribution of care eras and admission types.
- **Admission pathway bias.** Restricting D6 to ED-linked patients excludes some postoperative, direct ICU and transferred patients. Requiring direct ED → ICU transfer further excludes ward deteriorations (about one third of ED-eligible patients).
- **Cross-version compatibility.** Differences between dataset releases may result in unmatched identifiers or encounter boundaries.
- **Administrative chronology.** ED departure and ICU admission timestamps may not precisely reflect clinical transfer times.
- **Medication uncertainty.** Medication reconciliation and dispensing do not establish actual administration.
- **Measurement quality.** Physiological observations may contain missing values, incorrect units or implausible measurements.
- **Diagnostic anchoring.** Even the contemporaneous chief complaint may be incomplete or misleading. It provides context, not ground truth.
- **Historical evidence loss.** Additional ED observations may fall outside the rendering lookback during prolonged ICU stays, although they remain available through D1.
- **Context pressure.** Mandatory admission information reduces optional evidence capacity within the fixed D5 token budget.

## References

- Johnson et al. (2023). MIMIC-IV-ED, version 2.2. PhysioNet. https://doi.org/10.13026/5ntk-km72
- MIMIC-IV-ED documentation: https://mimic.mit.edu/docs/iv/modules/ed/
- Triage: https://mimic.mit.edu/docs/iv/modules/ed/triage.html
- Vital signs: https://mimic.mit.edu/docs/iv/modules/ed/vitalsign.html
- Medication reconciliation: https://mimic.mit.edu/docs/iv/modules/ed/medrecon.html
- Pyxis: https://mimic.mit.edu/docs/iv/modules/ed/pyxis.html
- ED diagnoses: https://mimic.mit.edu/docs/iv/modules/ed/diagnosis.html
- `docs/spec_snapshot_engine.md`
- `docs/spec_decision_window.md`
- `docs/spec_rendering.md`
- `docs/spec_cohort.md`
- `docs/roadmap.md`


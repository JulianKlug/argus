# Audit: project review — 2026-11-21

Scope: `src/argus` (data, rendering, llm), `docs/roadmap.md`, specs. Branch `d6`, commit `0c0cda2`.

Evidence levels:

- **Confirmed**: reproduced on the synthetic fixture store / synthetic windows.
- **Code reading**: derived from code and spec, not reproduced.
- Nothing was measured on the real store. Frequencies are unknown.

Test suite at audit time: 261 passed, 12 skipped (skips not identified).

## Summary

| # | Issue | Severity | Evidence | Where |
|---|---|---|---|---|
| I1 | Late-arriving results vanish from the prompt | High | Confirmed | `rendering/renderer.py:450`, `spec_rendering.md` §5 |
| I2 | Pending rows keep their future result time | High (latent) | Confirmed | `data/availability.py:255-275` |
| I3 | Pre-admission records of the current episode classed as past, then dropped | High | Code reading | `data/availability.py:193`, `spec_ed.md` "Current versus past" |
| I4 | Scheduled-start prescriptions invisible until start | Medium | Code reading | `data/availability.py:277-282` |
| I5 | Current-admission records older than 24 h never rendered | Medium | Code reading | `rendering/renderer.py:444-458` |
| I6 | Celsius-only temperature reads `NOT RECORDED` | Low | Code reading | `config/rendering.toml` |
| I7 | `mistral24` cost per window always `None` | Low | Code reading | `llm/backends/openai_compat.py:_decode` |
| R1 | A0 dependencies incomplete | Low | — | `roadmap.md` P2 |
| R2 | A7 does not depend on D9 | Low | — | `roadmap.md` P2 |
| R3 | D5 marked done but reopened by D9, D10 | Medium | — | `roadmap.md` P1 |
| R4 | P1 schedule tight | Medium | — | `roadmap.md` P1 |
| R5 | ED-only cohort narrows the claim | Medium | — | `roadmap.md` Goal, `spec_cohort.md` |

## Implementation

### I1 — Late-arriving results vanish from the prompt

Recent evidence keeps records with `event_time` in `(at − 24 h, at]`. A result whose specimen was
collected earlier but resulted inside the window is rendered nowhere.

Reproduced on a synthetic window:

| Record | Collected | Resulted | Rendered |
|---|---|---|---|
| Blood culture, organism present | T-30:00 | T-01:00 | No |
| Vancomycin level | T-26:00 | T-00:30 | No |

Coverage then states `Recent evidence: NO RECORDS AVAILABLE`, so the omission is not reported.
While pending, the culture is listed in Current state; once resulted, it disappears.

Consequence: culture results drive antibiotic decisions. Expect false omission flags and missed errors.

The spec prescribes this behaviour (§5: "with `event_time` in `recent_lookback`"), and the residual
risks do not list it.

Fix:

1. Test first: synthetic window as above; assert both records are rendered and ranked in-window.
2. `_recent_evidence`: filter on `known = max(event_time, available_time)` instead of `event_time`.
3. `_with_details`: compute `in_window` from `known`, so a result arriving in the window outranks
   pre-window records.
4. Amend `spec_rendering.md` §5 and ownership rule 5; add acceptance criterion.
5. Re-measure budgets (`scripts/measure_rendering.py`): more records become candidates.

### I2 — Pending rows keep their future result time

`_lab` and `_micro` null the result columns of a pending row but leave `storetime` / `storedate`,
which are later than `at`.

Reproduced on the fixture store at `AT`:

| Domain | Column | Rows with value > `at` |
|---|---|---|
| labs | `storetime` | 1 (pending) |
| microbiology | `storetime`, `storedate` | 1 (pending) |

Consequence: time to result correlates with culture positivity. The renderer whitelists columns, so
the prompt is clean today. D8 tools or agents reading snapshot frames would see it.

No test catches it: criterion 10 checks only `event_time` and `available_time`.

Likely the same on running `inputevents` / `procedureevents` rows (`storetime`,
`continueinnextdept`); not reproduced.

Fix:

1. Test first: fixture test asserting no datetime column of any snapshot frame exceeds `at`
   (generic scan over all domains, current and past); same assertion in the real-data property test.
2. Add `storetime`, `storedate` to the withheld columns of pending lab and micro rows.
3. Withhold `storetime` where `> at` and `continueinnextdept` on running interval rows.
4. Amend the availability table in `spec_snapshot_engine.md`; extend criterion 10 to every
   datetime column.

### I3 — Pre-admission records of the current episode classed as past

`Timeline.split` assigns `event_time >= admittime` to `current`. For ED admissions, hospital labs,
orders, eMAR and radiology charted between ED arrival and `admittime` go to `past`.

The renderer then claims every past non-note record for Past admissions, which renders only
admissions and ICD codes. The records are dropped without an omission count.

`spec_ed.md` fixes the split for ED tables only: "For non-ED records, retain the existing D1
temporal split."

Consequence: D6 restricts the cohort to ED admissions, so every study patient is exposed. The
initial work-up (first lactate, first troponin, first antibiotics) may be missing from the first
windows.

Fix:

1. Measure on the real store: per ED admission, count of hospital records with
   `edregtime <= event_time < admittime`, by table.
2. Test first: fixture lab drawn between `edregtime` and `admittime` must land in `current`.
3. Split on episode start: `coalesce(edregtime, admittime)` once D10 links the ED stay; rows with
   the current `hadm_id` always current.
4. Amend `spec_ed.md` "Current versus past" and snapshot criterion 12.

### I4 — Scheduled-start prescriptions invisible until start

Prescription availability is `max(starttime, poe.ordertime)`. An order placed at 05:00 for an 08:00
start is invisible until 08:00. In between, the agent sees a `Medications` poe row without a drug
name.

Consequence: an antibiotic ordered in the window but starting after it reads as not ordered.

Fix options:

- Visible at `ordertime` when a poe row exists, `starttime` kept as a field (future start rendered
  as `T+..`). Check first that prescription rows are not overwritten after ordering.
- Keep the rule; list it under residual risks and tell agents an unnamed medication order may be
  pending.

Measure `starttime − ordertime` on the real store before choosing.

### I5 — Current-admission records older than 24 h never rendered

Outside core variables, ongoing intervals and pending tests, nothing with `event_time` older than
`recent_lookback` is shown: standing prescriptions from day 1, earlier procedures, earlier culture
results.

Fix options:

- Active-orders block in Current state: prescriptions with `stoptime` null or `> at`.
- Leave to A2 (summary agent memory); state the dependency in `spec_rendering.md` residual risks.

### I6 — Celsius-only temperature

Core variables list only 223761 (Fahrenheit). Add 223762 (Celsius) as a second core variable.
Alters `config_digest`.

### I7 — `mistral24` cost unavailable

`/v1` reports no durations, so `gpu_s` and `cost` are `None`. Roadmap secondary outcome "cost per
window" cannot be computed for this backend.

Fix options: serve it through the native adapter, or derive `gpu_s` from wall time minus load and
record it as an estimate.

## Roadmap

### R1 — A0 dependencies incomplete

A0 lists D2, D7. One model producing one flag end to end also needs D4 and D5. Add both.

### R2 — A7 does not depend on D9

D9 defers note priority and summary fidelity to A7 arms. Add D9 to A7's dependencies.

### R3 — D5 marked done but reopened

D10 changes the header; D9 replaces shortened notes with summaries; I1 changes recent-evidence
candidates. Only D10 mentions re-measuring. Add a budget re-measurement step to D9 and to the I1
fix, or a single re-measurement gate before A0.

### R4 — P1 schedule tight

D6–D10 are open with about five weeks left in P1. D7 needs clinician input. Suggested order:
I1–I3 fixes, D10, D6, D7; move D8 and D9 to early P2 (A0 needs neither).

### R5 — ED-only cohort narrows the claim

D6 excludes elective surgical and transfer patients. `spec_cohort.md` reports the bias; the roadmap
goal still reads "50 MIMIC-IV ICU patients". Reword to "ICU patients admitted through the ED".

## Not checked

- Real store: leak scan across all columns, frequency of I1, I3, I4.
- Identity of the 12 skipped tests.
- `spec_cohort.md`, `spec_ed.md` beyond eligibility, scheduling and the current/past rule.
- LLM contract tests against live Ollama.

## Suggested order

1. I1 (distorts every prompt).
2. I2 (before any agent or tool reads frames).
3. I3 measurement, then fix with D10.
4. I4 measurement and decision.
5. Roadmap edits R1–R5.

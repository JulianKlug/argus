"""D6 schedule through the D1 engine on the fixture store (spec_cohort.md acceptance 22, 23).

Subject 1's ED encounter leaves 15 h before ICU admission (not direct), so the patient is built directly: these
tests cover the schedule/engine contract, eligibility is covered in tests/cohort.
"""

import duckdb
import pytest
from conftest import CURRENT_ED_STAY, CURRENT_HADM, CURRENT_STAY, SUBJECT

from argus.cohort import CohortPatient, schedule_windows
from argus.data import Domain, SnapshotEngine
from argus.data.domains import ED_STAY_ID

WINDOWS_CHECKED = 3


@pytest.fixture(scope="module")
def schedule(fixture_store):
    [(intime, outtime)] = duckdb.sql(
        f"SELECT intime, outtime FROM '{fixture_store.path}/icu/icustays.parquet' WHERE stay_id = {CURRENT_STAY}"
    ).fetchall()
    patient = CohortPatient(SUBJECT, CURRENT_HADM, CURRENT_STAY, CURRENT_ED_STAY, intime, outtime)
    return patient, schedule_windows(patient)


def test_scheduled_windows_resolve_to_index_stay(fixture_store, schedule):
    """protects=acceptance 22: each scheduled `at` is accepted by D1 and lands in the index hadm/stay, with
    decision bounds equal to the schedule; fails_when=ε puts `at` outside the stay or the window length is lost;
    no_claim=decision content (D2 tests)."""
    _, windows = schedule
    engine = SnapshotEngine(fixture_store.path)

    for spec in windows[:WINDOWS_CHECKED]:
        window = engine.get_window(spec.subject_id, spec.at, window=spec.at - spec.start)
        encounter = window.snapshot.current_encounter

        assert (encounter.hadm_id, encounter.stay_id) == (spec.hadm_id, spec.stay_id)
        assert (window.start, window.snapshot.at) == (spec.start, spec.at)


def test_ed_admission_context_in_first_window(fixture_store, schedule):
    """protects=acceptance 23: the selected ED encounter is visible from the first window;
    fails_when=window 0 starts before ED context is reachable or links another encounter;
    no_claim=rendering of the context (D5/D10 tests)."""
    patient, windows = schedule
    first = SnapshotEngine(fixture_store.path).get_window(patient.subject_id, windows[0].at,
                                                         window=windows[0].at - windows[0].start)
    ed = first.snapshot.current.get(Domain.ED_CONTEXT)

    assert first.snapshot.current_encounter.ed_stay_id == patient.ed_stay_id
    assert patient.ed_stay_id in set(ed[ED_STAY_ID])

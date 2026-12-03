"""MIMIC-IV-ED in D1: module state, shared linkage, visibility, current/past assignment (docs/spec_ed.md)."""

import json
import shutil

import pandas as pd
import pytest

import argus.data.encounters as encounters
from argus.data import DecisionCategory, Domain, EdModule, SnapshotEngine
from argus.data.domains import (
    ED_STAY_ID, EVENT_TIME, HADM_ID, SOURCE_ROW, SOURCE_TABLE, STAY_ID, TIME_APPROXIMATED, Table,
)
from argus.data.encounters import is_usable_chief_complaint, select_admission_ed
from argus.data.errors import IncompleteEdModuleError
from argus.data.store import MimicStore
from conftest import (
    AT, CURRENT_ED_STAY, CURRENT_HADM, ED_ARRIVAL, ED_DEPARTURE, FUTURE_ED_STAY, HISTORICAL_ED_STAY, HOUR,
    INVALID_CHRONOLOGY_ED_STAY, MINUTE, NON_QUALIFYING_ED_STAY, ORPHAN_ED_STAY, OTHER_SUBJECT_ED_STAY,
    OVERLAP_ED_STAY, OVERLAP_ICU_INTIME, OVERLAPPING_ED_STAY, PRIOR_ED_STAY, SUBJECT, SUBJECT_ED_OVERLAP,
)

ED_TABLE_NAMES = ("edstays", "triage", "vitalsign", "medrecon", "pyxis", "diagnosis")
OVERLAP_AT = OVERLAP_ICU_INTIME + 15 * MINUTE  # before the subject-4 ED departure (09:00)


@pytest.fixture(scope="module")
def engine(fixture_store) -> SnapshotEngine:
    return SnapshotEngine(fixture_store.path)


@pytest.fixture(scope="module")
def snapshot(engine):
    return engine.get_snapshot(SUBJECT, AT.to_pydatetime())


def _ed(record) -> pd.DataFrame:
    return record.get(Domain.ED_CONTEXT)


def _stays(frame: pd.DataFrame) -> set[int]:
    return set(frame[ED_STAY_ID].dropna().astype(int))


def _source_rows(fixture_store, table: str, **match) -> set[int]:
    """Fixture source rows of `table` whose values equal `match`, e.g. vitalsign rows of one ED stay."""
    rows = fixture_store.data.rows[f"ed/{table}"]
    return {i for i, row in enumerate(rows) if all(row.get(k) == v for k, v in match.items())}


def _keys(frame: pd.DataFrame, table: str) -> set[int]:
    return set(frame.loc[frame[SOURCE_TABLE] == table, SOURCE_ROW])


# ── store module state ───────────────────────────────────────────────────


def test_module_complete_and_not_installed(fixture_store, no_ed_store):
    """protects=acceptance 4, 5, 39: ED module state is explicit; a 35-table store still serves D1;
    fails_when=missing module read as patients without ED records, or a 35-table store fails;
    no_claim=rendering of the states (tests/rendering/test_ed.py)."""
    assert MimicStore(fixture_store.path).ed_module is EdModule.COMPLETE

    snapshot = SnapshotEngine(no_ed_store.path).get_snapshot(SUBJECT, AT.to_pydatetime())

    assert snapshot.ed_module is EdModule.NOT_INSTALLED
    assert snapshot.current_encounter.ed_stay_id is None
    for record in (snapshot.current, snapshot.past):
        assert _ed(record).empty
        assert ED_STAY_ID in _ed(record)


def test_partial_module_raises(fixture_store, tmp_path):
    """protects=acceptance 4: an incomplete ED module is never served as partial data;
    fails_when=store opens with a missing ED file or a manifest/Parquet row-count disagreement;
    no_claim=checksum validity (build_store)."""
    missing = tmp_path / "missing"
    shutil.copytree(fixture_store.path, missing)
    (missing / "ed/pyxis.parquet").unlink()
    with pytest.raises(IncompleteEdModuleError):
        MimicStore(missing)

    miscounted = tmp_path / "miscounted"
    shutil.copytree(fixture_store.path, miscounted)
    manifest = json.loads((miscounted / "manifest.json").read_text())
    manifest["ed/triage"]["parquet_rows"] += 1
    (miscounted / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(IncompleteEdModuleError):
        MimicStore(miscounted)


# ── shared linkage ────────────────────────────────────────────────────────


def _edstays(*rows) -> pd.DataFrame:
    """Raw edstays rows: (stay_id, hadm_id, intime, outtime), subject 1."""
    frame = pd.DataFrame(rows, columns=["stay_id", "hadm_id", "intime", "outtime"])
    frame.insert(0, "subject_id", SUBJECT)
    return frame.astype({"stay_id": "Int64", "hadm_id": "Int64", "intime": "datetime64[ns]", "outtime": "datetime64[ns]"})


ICU = pd.Timestamp("2180-01-02 12:00")


def test_linkage_requires_subject_admission_and_chronology():
    """protects=acceptance 9: linkage on subject + hadm + valid chronology + departure by ICU admission;
    fails_when=a stay of another admission, unlinked, inverted, untimed or leaving after ICU admission links;
    no_claim=temporal visibility (availability tests below)."""
    day = pd.Timestamp("2180-01-02")
    stays = _edstays(
        (1, 9, day, day + HOUR),  # other admission
        (2, None, day, day + HOUR),  # unlinked: no inference from proximity
        (3, 7, day + 2 * HOUR, day + HOUR),  # departure before arrival
        (4, 7, day, None),  # no departure
        (5, 7, day, ICU + MINUTE),  # leaves after ICU admission
    )
    assert select_admission_ed(stays, SUBJECT, 7, ICU) is None
    assert select_admission_ed(stays.assign(subject_id=2), SUBJECT, 9, ICU) is None


def test_linkage_tie_break_is_deterministic():
    """protects=acceptance 10: latest departure wins, equal departures by ascending ED stay id;
    fails_when=row order decides the encounter;
    no_claim=clinical plausibility of multiple stays."""
    day = pd.Timestamp("2180-01-02")
    stays = _edstays((12, 7, day, day + 2 * HOUR), (11, 7, day, day + 2 * HOUR), (10, 7, day, day + HOUR))

    for frame in (stays, stays.iloc[::-1]):
        assert select_admission_ed(frame, SUBJECT, 7, ICU).ed_stay_id == 11


def test_linkage_departure_at_icu_admission_qualifies(monkeypatch):
    """protects=acceptance 9: departure at ICU admission qualifies; later only within ED_ICU_OVERLAP_TOLERANCE;
    fails_when=strict `<` used, or the tolerance ignored;
    no_claim=the tolerance value (docs/ed_coverage.md)."""
    day = pd.Timestamp("2180-01-02")
    assert select_admission_ed(_edstays((1, 7, day, ICU)), SUBJECT, 7, ICU).ed_stay_id == 1

    late = _edstays((2, 7, day, ICU + 10 * MINUTE))
    assert select_admission_ed(late, SUBJECT, 7, ICU) is None
    monkeypatch.setattr(encounters, "ED_ICU_OVERLAP_TOLERANCE", 10 * MINUTE)
    assert select_admission_ed(late, SUBJECT, 7, ICU).ed_stay_id == 2


@pytest.mark.parametrize("text, usable", [
    ("Dyspnea", True), ("Abd pain, ___", True), ("Abd pain, unknown", True), ("N/A? pain", True),
    ("___", False), (" ___, ___ ", False), ("Unknown", False), ("n/a", False), ("?", False), ("-", False),
    ("", False), (None, False),
])
def test_usable_chief_complaint(text, usable):
    """protects=D6 admission-context criterion: blank or placeholder-only complaints are unusable;
    fails_when=a deidentified complaint counts as documented, or a partial one is rejected;
    no_claim=clinical informativeness (never judged)."""
    assert is_usable_chief_complaint(text) is usable


def test_d1_and_linkage_helper_agree(snapshot, fixture_store):
    """protects=acceptance 33: D1 uses the shared helper on raw rows (same answer as D6 will get);
    fails_when=the snapshot applies its own linkage heuristic;
    no_claim=real-data agreement (test_engine_real)."""
    raw = MimicStore(fixture_store.path).rows(Table.EDSTAYS, SUBJECT)
    linked = select_admission_ed(raw, SUBJECT, CURRENT_HADM, pd.Timestamp(snapshot.current_encounter.icu_intime))

    assert snapshot.current_encounter.ed_stay_id == linked.ed_stay_id == CURRENT_ED_STAY


# ── current / past assignment (spec table, one row each) ──────────────────


def test_qualifying_encounter_is_current_including_pre_admission_rows(snapshot):
    """protects=acceptance 11, 38: the qualifying ED stay, which starts before admittime, is current;
    fails_when=pre-admission ED rows fall into the past, or another ED stay reaches the current period;
    no_claim=rendering of the context."""
    current = _ed(snapshot.current)

    assert _stays(current) == {CURRENT_ED_STAY}
    assert (current[HADM_ID] == CURRENT_HADM).all()
    assert (current[EVENT_TIME] < pd.Timestamp(snapshot.current_encounter.admittime)).any()


def test_non_qualifying_same_admission_stay_excluded(snapshot):
    """protects=spec current/past table row 2-3: another ED stay linked to the current hadm is excluded;
    fails_when=it appears in either period (split() would mark it current via hadm_id);
    no_claim=how often MIMIC has such stays (docs/ed_coverage.md)."""
    for record in (snapshot.current, snapshot.past):
        assert NON_QUALIFYING_ED_STAY not in _stays(_ed(record))


def test_earlier_admission_and_unlinked_historical_stays_are_past(snapshot):
    """protects=spec rows 4-5, acceptance 12: earlier ED visits are history, never current admission context;
    fails_when=a historical stay is dropped or reaches the current period;
    no_claim=rendering of past ED visits (not rendered by default)."""
    assert {PRIOR_ED_STAY, HISTORICAL_ED_STAY} <= _stays(_ed(snapshot.past))
    assert not {PRIOR_ED_STAY, HISTORICAL_ED_STAY} & _stays(_ed(snapshot.current))


def test_unlinked_overlapping_and_invalid_stays_excluded(snapshot):
    """protects=spec rows 6-7: unlinked stays overlapping the current episode, invalid chronology excluded;
    fails_when=split() marks an overlapping unlinked stay current, or an inverted stay is shown;
    no_claim=integration-report counts (measure_ed_coverage.py)."""
    excluded = {OVERLAPPING_ED_STAY, INVALID_CHRONOLOGY_ED_STAY}
    for record in (snapshot.current, snapshot.past):
        assert not excluded & _stays(_ed(record))


def test_historical_row_inside_current_episode_excluded(snapshot, fixture_store):
    """protects=acceptance 38: a row of a historical stay charted inside the current episode never becomes current;
    fails_when=split() assigns it by event time;
    no_claim=why MIMIC would chart such a row."""
    late = _source_rows(fixture_store, "vitalsign", stay_id=HISTORICAL_ED_STAY, charttime=ED_ARRIVAL + HOUR)
    for record in (snapshot.current, snapshot.past):
        assert not late & _keys(_ed(record), "vitalsign")


def test_orphan_and_cross_subject_children_excluded(snapshot, fixture_store):
    """protects=acceptance 7: every exposed child row has a same-subject parent stay;
    fails_when=a child joins on ED stay id alone or survives without its parent;
    no_claim=parent rows' own validity."""
    bad = (_source_rows(fixture_store, "vitalsign", stay_id=OTHER_SUBJECT_ED_STAY)
           | _source_rows(fixture_store, "vitalsign", stay_id=ORPHAN_ED_STAY))
    for record in (snapshot.current, snapshot.past):
        assert not bad & _keys(_ed(record), "vitalsign")


def test_ed_and_icu_identifiers_not_conflated(snapshot):
    """protects=acceptance 8: ED stay id lives in ed_stay_id; ICU stay_id is null on every ED row;
    fails_when=ED stay id copied into stay_id (collides with the ICU namespace);
    no_claim=identifier values themselves."""
    for record in (snapshot.current, snapshot.past):
        frame = _ed(record)
        assert frame[STAY_ID].isna().all()
        assert frame[ED_STAY_ID].notna().all()


# ── temporal availability ─────────────────────────────────────────────────


def test_no_future_ed_row(snapshot):
    """protects=acceptance 13, 14, 16: event and available time <= at; future stay, triage, vitals,
    reconciliation and dispensing invisible;
    fails_when=a future ED row leaks;
    no_claim=sentinel coverage of other tables (test_engine_fixture)."""
    for record in (snapshot.current, snapshot.past):
        frame = _ed(record)
        assert (frame[EVENT_TIME] <= AT).all()
        assert (frame["available_time"] <= AT).all()
        assert FUTURE_ED_STAY not in _stays(frame)


def test_triage_at_arrival_flagged_approximate(engine):
    """protects=acceptance 14: triage invisible before ED arrival, visible from it, time flagged approximate;
    fails_when=triage released earlier, or its time presented as observed;
    no_claim=actual triage time (residual risk)."""
    snapshot = engine.get_snapshot(SUBJECT, AT.to_pydatetime())
    triage = _ed(snapshot.current)
    triage = triage[triage[SOURCE_TABLE] == "triage"]

    assert len(triage) == 1
    assert triage.iloc[0][EVENT_TIME] == ED_ARRIVAL
    assert bool(triage.iloc[0][TIME_APPROXIMATED])


def test_departure_withheld_before_departure(engine, monkeypatch):
    """protects=acceptance 15: ED departure and disposition null before departure (inside the tolerance);
    fails_when=future departure or disposition exposed;
    no_claim=the tolerance value."""
    monkeypatch.setattr(encounters, "ED_ICU_OVERLAP_TOLERANCE", HOUR)
    snapshot = engine.get_snapshot(SUBJECT_ED_OVERLAP, OVERLAP_AT.to_pydatetime())

    assert snapshot.current_encounter.ed_stay_id == OVERLAP_ED_STAY
    stays = _ed(snapshot.current)
    stay = stays[stays[SOURCE_TABLE] == "edstays"].iloc[0]
    assert pd.isna(stay["outtime"]) and pd.isna(stay["disposition"])
    assert bool(stay["is_truncated"])

    later = engine.get_snapshot(SUBJECT_ED_OVERLAP, (OVERLAP_AT + HOUR).to_pydatetime())
    stays = _ed(later.current)
    assert stays[stays[SOURCE_TABLE] == "edstays"].iloc[0]["disposition"] == "ADMITTED"


def test_departure_after_icu_admission_not_linked_without_tolerance(engine):
    """protects=spec non-qualifying row: with zero tolerance an ED stay leaving after ICU admission is excluded;
    fails_when=it becomes current context;
    no_claim=fixture tolerance equals the audited value."""
    snapshot = engine.get_snapshot(SUBJECT_ED_OVERLAP, OVERLAP_AT.to_pydatetime())

    assert snapshot.ed_module is EdModule.COMPLETE
    assert snapshot.current_encounter.ed_stay_id is None
    assert _ed(snapshot.current).empty and _ed(snapshot.past).empty


def test_missing_charttime_not_imputed(snapshot, fixture_store):
    """protects=acceptance 17: an untimed vital is excluded, not moved to ED arrival or departure;
    fails_when=charttime imputed from the encounter;
    no_claim=other untimed tables (same rule)."""
    untimed = {i for i in _source_rows(fixture_store, "vitalsign", stay_id=CURRENT_ED_STAY)
               if fixture_store.data.rows["ed/vitalsign"][i].get("charttime") is None}

    assert untimed
    assert not untimed & _keys(_ed(snapshot.current), "vitalsign")


def test_vital_after_departure_keeps_recorded_time(snapshot):
    """protects=spec vital signs: rows charted after ED departure keep their timestamps;
    fails_when=such rows are moved backwards to the encounter;
    no_claim=clinical validity of such rows."""
    current = _ed(snapshot.current)
    vitals = current[current[SOURCE_TABLE] == "vitalsign"]

    assert (vitals[EVENT_TIME] == AT).any()
    assert (vitals[EVENT_TIME] > ED_DEPARTURE).any()


# ── retrospective and semantic isolation ──────────────────────────────────


def test_ed_diagnoses_never_visible(engine):
    """protects=acceptance 18, 35: retrospectively coded ED diagnoses absent from snapshot and window;
    fails_when=any diagnosis row appears in either period or in a decision frame;
    no_claim=A7 retrospective arms (separate path)."""
    window = engine.get_window(SUBJECT, AT.to_pydatetime())

    for record in (window.snapshot.current, window.snapshot.past):
        assert "diagnosis" not in set(_ed(record)[SOURCE_TABLE])
    for category in DecisionCategory:
        assert "diagnosis" not in set(window.get(category)[SOURCE_TABLE])


def test_ed_records_never_become_decisions(engine):
    """protects=acceptance 20-22: pyxis, medrecon and other ED rows are not D2 decisions;
    fails_when=an ED table feeds any decision category;
    no_claim=D2 categories themselves (test_decisions)."""
    window = engine.get_window(SUBJECT, AT.to_pydatetime())

    for category in DecisionCategory:
        assert not set(window.get(category)[SOURCE_TABLE]) & set(ED_TABLE_NAMES)

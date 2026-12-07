"""Real MIMIC-IV store: leak properties, monotonicity, split, latency (criteria 10-13).

Run: ARGUS_STORE_DIR=/mnt/data1/klug/argus/mimiciv_3.1 ARGUS_COHORT_DIR=<restricted>/cohort \
     uv run pytest -m real_data -s tests/data
Samples development-cohort subjects only (D6); fails without the development manifest.
"""

import os
import random
import time
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from argus.cohort import development_subjects
from argus.data import AmbiguousEncounterError, Domain, EdModule, NotInIcuStayError, PatientSnapshot, SnapshotEngine
from argus.data.domains import (
    AVAILABLE_TIME, ED_STAY_ID, EVENT_TIME, HADM_ID, IS_PENDING, IS_TRUNCATED, SOURCE_ROW, SOURCE_TABLE, STAY_ID,
)
from argus.data.encounters import select_admission_ed
from conftest import SCHEDULED_TIMES

STORE_ENV = "ARGUS_STORE_DIR"
COHORT_ENV = "ARGUS_COHORT_DIR"
SEED = 20261023
SAMPLE_SIZE = 200
MONOTONIC_SUBJECTS = 50
MONOTONIC_STEPS = 5
WARMUP_CALLS = 5
LATENCY_P95_SECONDS = 3.0  # regression tripwire; engine is a small share of per-window LLM time
MAX_REJECTED_SHARE = 0.05  # overlapping admissions / ICU outside admission

pytestmark = [
    pytest.mark.real_data,
    pytest.mark.skipif(not os.environ.get(STORE_ENV), reason=f"{STORE_ENV} unset"),
]


@dataclass(frozen=True)
class _Stay:
    subject_id: int
    intime: pd.Timestamp
    outtime: pd.Timestamp


def development() -> frozenset[int]:
    """Development-cohort subjects: the only real subjects tests may sample after D6 (no whole-store fallback)."""
    cohort = os.environ.get(COHORT_ENV)
    if not cohort:
        pytest.fail(f"{COHORT_ENV} unset: real-data tests sample development subjects only (D6)")
    return development_subjects(Path(cohort), Path(os.environ[STORE_ENV]))


def _stays(store_dir: Path) -> list[_Stay]:
    """ICU stays of development subjects, in stay_id order (deterministic sampling)."""
    rows = duckdb.sql(
        f"SELECT subject_id, intime, outtime FROM '{store_dir}/icu/icustays.parquet' "
        f"WHERE outtime > intime ORDER BY stay_id"
    ).fetchall()
    subjects = development()
    return [_Stay(s, pd.Timestamp(i), pd.Timestamp(o)) for s, i, o in rows if s in subjects]


def _instant(stay: _Stay, fraction: float) -> pd.Timestamp:
    """Minute-rounded instant at `fraction` of the stay, kept strictly before outtime."""
    at = (stay.intime + fraction * (stay.outtime - stay.intime)).floor("min")
    return max(at, stay.intime)


def _all_rows(snapshot: PatientSnapshot) -> pd.DataFrame:
    frames = [record.get(d) for record in (snapshot.current, snapshot.past) for d in Domain]
    return pd.concat(frames, ignore_index=True)


@pytest.fixture(scope="module")
def store_dir() -> Path:
    return Path(os.environ[STORE_ENV])


@pytest.fixture(scope="module")
def engine(store_dir) -> SnapshotEngine:
    return SnapshotEngine(store_dir)


@dataclass(frozen=True)
class _Sample:
    snapshots: list[PatientSnapshot]
    seconds: list[float]
    rejected: int


@pytest.fixture(scope="module")
def sample(engine, store_dir) -> _Sample:
    """SAMPLE_SIZE seeded (subject, at) inside ICU stays, timed after warm-up."""
    rng = random.Random(SEED)
    stays = _stays(store_dir)

    for stay in rng.sample(stays, WARMUP_CALLS):
        try:
            engine.get_snapshot(stay.subject_id, _instant(stay, 0.5).to_pydatetime())
        except (AmbiguousEncounterError, NotInIcuStayError):
            pass

    snapshots, seconds, rejected = [], [], 0
    while len(snapshots) < SAMPLE_SIZE:
        stay = rng.choice(stays)
        at = _instant(stay, rng.random()).to_pydatetime()
        start = time.perf_counter()
        try:
            snapshot = engine.get_snapshot(stay.subject_id, at)
        except (AmbiguousEncounterError, NotInIcuStayError):
            rejected += 1
            continue
        seconds.append(time.perf_counter() - start)
        snapshots.append(snapshot)
    return _Sample(snapshots, seconds, rejected)


def test_no_row_after_at(sample):
    """protects=criterion 10 on real data: available_time and event_time never after `at`;
    fails_when=any rule admits a future row for real MIMIC timing patterns;
    no_claim=field-level redaction correctness (fixture tests) or leaks inside text."""
    print(f"\nrejected (ambiguous / ICU outside admission): {sample.rejected}")
    assert sample.rejected <= MAX_REJECTED_SHARE * SAMPLE_SIZE

    for snapshot in sample.snapshots:
        rows = _all_rows(snapshot)
        at = pd.Timestamp(snapshot.at)
        late = rows[(rows[AVAILABLE_TIME] > at) | (rows[EVENT_TIME] > at)]
        assert late.empty, (snapshot.subject_id, snapshot.at, late[[SOURCE_TABLE, SOURCE_ROW]].head())


def test_no_datetime_value_after_at(sample):
    """protects=criterion 10 on every datetime column for real MIMIC timing (audit I2);
    fails_when=any visible row keeps a future time in any field, e.g. a pending culture's storetime;
    no_claim=future facts in non-datetime fields; planned times known at entry (SCHEDULED_TIMES)."""
    late: dict[tuple[str, str], int] = {}
    for snapshot in sample.snapshots:
        at = pd.Timestamp(snapshot.at)
        for frame in (record.get(d) for record in (snapshot.current, snapshot.past) for d in Domain):
            for column in frame.select_dtypes(include="datetime").columns:
                for table in frame.loc[(frame[column] > at).fillna(False), SOURCE_TABLE]:
                    if (table, column) in SCHEDULED_TIMES:
                        continue
                    late[(table, column)] = late.get((table, column), 0) + 1
    assert not late, late


def test_current_past_split(sample):
    """protects=criterion 12 partition on the current episode (ED arrival for unlinked rows, audit I3);
    fails_when=a current row predates the episode or a past row follows admission;
    no_claim=hadm_id consistency of rows."""
    for snapshot in sample.snapshots:
        admittime = pd.Timestamp(snapshot.current_encounter.admittime)
        edregtime = pd.Timestamp(snapshot.current_encounter.edregtime or admittime)
        hadm_id = snapshot.current_encounter.hadm_id
        for domain in Domain:
            current = snapshot.current.get(domain)
            early = current[current[EVENT_TIME] < admittime]
            episode = (early[HADM_ID] == hadm_id) | (early[HADM_ID].isna() & (early[EVENT_TIME] >= edregtime))
            assert episode.all(), (snapshot.subject_id, domain)
            assert (snapshot.past.get(domain)[EVENT_TIME] < admittime).all(), (snapshot.subject_id, domain)


def test_ed_current_rows_belong_to_qualifying_encounter(sample):
    """protects=spec_ed acceptance 13, 18, 38 on real data: current ED rows only from the qualifying encounter,
    no ED diagnosis anywhere, ICU stay_id null on ED rows; fails_when=an unrelated or retrospective ED row leaks;
    no_claim=clinical relevance of the selected encounter."""
    linked = 0
    for snapshot in sample.snapshots:
        assert snapshot.ed_module is EdModule.COMPLETE
        ed_stay_id = snapshot.current_encounter.ed_stay_id
        linked += ed_stay_id is not None
        current = snapshot.current.get(Domain.ED_CONTEXT)
        assert (current[ED_STAY_ID] == ed_stay_id).all(), snapshot.subject_id
        for record in (snapshot.current, snapshot.past):
            frame = record.get(Domain.ED_CONTEXT)
            assert "diagnosis" not in set(frame[SOURCE_TABLE]), snapshot.subject_id
            assert frame[STAY_ID].isna().all(), snapshot.subject_id
    print(f"\nED-linked snapshots: {linked}/{len(sample.snapshots)}")


def test_d1_and_d6_linkage_agree(sample, store_dir):
    """protects=spec_ed acceptance 33: snapshot ED encounter == shared helper on raw store rows (what D6 calls);
    fails_when=D1 applies its own heuristic or a different ICU intime;
    no_claim=D6 stay selection itself."""
    for snapshot in sample.snapshots:
        encounter = snapshot.current_encounter
        edstays = duckdb.sql(
            f"SELECT subject_id, hadm_id, stay_id, intime, outtime FROM '{store_dir}/ed/edstays.parquet' "
            f"WHERE subject_id = {int(snapshot.subject_id)}"
        ).df()
        expected = select_admission_ed(edstays, snapshot.subject_id, encounter.hadm_id, pd.Timestamp(encounter.icu_intime))
        assert encounter.ed_stay_id == (None if expected is None else expected.ed_stay_id), snapshot.subject_id


def test_latency_p95(sample):
    """protects=criterion 13 p95 get_snapshot <= 3 s warm;
    fails_when=per-subject reads stop pruning (unsorted store, full scans);
    no_claim=cold-cache latency or concurrent load."""
    p50, p95, worst = np.percentile(sample.seconds, [50, 95, 100])
    print(f"\nlatency n={len(sample.seconds)} p50={p50:.3f}s p95={p95:.3f}s max={worst:.3f}s")
    assert p95 <= LATENCY_P95_SECONDS


def test_monotonic_in_at(engine, store_dir):
    """protects=criterion 11: advancing `at` never removes rows, settled rows never change;
    fails_when=a row disappears later (non-causal filter) or a settled value changes (unflagged redaction);
    no_claim=correctness of the values themselves."""
    rng = random.Random(SEED + 1)
    stays = _stays(store_dir)
    checked = 0
    while checked < MONOTONIC_SUBJECTS:
        stay = rng.choice(stays)
        fractions = sorted(rng.random() for _ in range(MONOTONIC_STEPS))
        try:
            snapshots = [engine.get_snapshot(stay.subject_id, _instant(stay, f).to_pydatetime()) for f in fractions]
        except (AmbiguousEncounterError, NotInIcuStayError):
            continue

        frames = [_all_rows(s).set_index([SOURCE_TABLE, SOURCE_ROW]) for s in snapshots]
        for earlier, later in zip(frames, frames[1:]):
            assert set(earlier.index) <= set(later.index), stay

            settled = earlier[~earlier[IS_PENDING] & ~earlier[IS_TRUNCATED]]
            columns = [c for c in settled.columns if c in later.columns]
            pd.testing.assert_frame_equal(
                settled[columns].sort_index(), later.loc[settled.index, columns].sort_index(), check_dtype=False,
            )
        checked += 1

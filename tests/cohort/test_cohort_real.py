"""Real store: sampling frame, exposure exclusions, development schedule (spec_cohort.md acceptance 25, 37, 42).

Run: ARGUS_STORE_DIR=/mnt/data1/klug/argus/mimiciv_3.1 [ARGUS_COHORT_DIR=<restricted>/cohort] \\
     ARGUS_EXCLUSIONS_DIR=<restricted>/exclusions uv run pytest -m real_data -s tests/cohort
Aggregates only: assertions compare counts, never print identifiers.
"""

import os
from pathlib import Path

import pytest

from argus.cohort import assess_eligibility, load_config, load_manifest, validate_manifest
from argus.cohort.eligibility import per_stay
from argus.cohort.selection import MANIFEST_NAMES, CohortRole, read_exclusions
from argus.cohort.source import CohortSource

STORE_ENV = "ARGUS_STORE_DIR"
COHORT_ENV = "ARGUS_COHORT_DIR"
EXCLUSIONS_ENV = "ARGUS_EXCLUSIONS_DIR"
EXPOSURE_FILES = ("d5_subjects.json", "d10_subjects.json", "test_subjects.json")

pytestmark = [
    pytest.mark.real_data,
    pytest.mark.skipif(not os.environ.get(STORE_ENV), reason=f"{STORE_ENV} unset"),
]


@pytest.fixture(scope="module")
def store() -> Path:
    return Path(os.environ[STORE_ENV])


@pytest.fixture(scope="module")
def report(store):
    return assess_eligibility(store, load_config())


def test_frame_large_enough_after_exclusions(store, report):
    """protects=acceptance 37, 42: the coverage script's eligible stays (same per_stay) define the frame; enough
    unexposed subjects remain for 50 validation; p99 workload reported; fails_when=frame too small or the two
    paths diverge; no_claim=clinical representativeness."""
    source = CohortSource(store)
    stays = per_stay(source.frames(), load_config(), source.ed_presence())
    frame = {p.subject_id for p in report.patients}

    assert frame == set(stays.loc[stays["eligible"], "subject_id"])
    assert report.workload.total_windows[99] > 0
    print(f"\neligible {len(frame):,}; total windows (50) p99 {report.workload.total_windows[99]:.0f}")

    exclusions = os.environ.get(EXCLUSIONS_ENV)
    if not exclusions:
        pytest.skip(f"{EXCLUSIONS_ENV} unset")
    exposures = read_exclusions(store, tuple(Path(exclusions) / name for name in EXPOSURE_FILES))
    excluded = {s for e in exposures for s in e.subject_ids}
    print(f"exposed eligible {len(frame & excluded):,}")
    assert len(frame - excluded) >= 2 * load_config().validation_size


def test_development_schedule_valid(store):
    """protects=acceptance 25: complete development schedule structurally valid from metadata;
    fails_when=a window violates D1 constraints or the store changed; no_claim=clinical content."""
    cohort = os.environ.get(COHORT_ENV)
    if not cohort:
        pytest.skip(f"{COHORT_ENV} unset (before the D6 draw)")

    manifest = load_manifest(Path(cohort) / MANIFEST_NAMES[CohortRole.DEVELOPMENT])
    validate_manifest(manifest, store, load_config().window_duration)

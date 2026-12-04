"""Window schedule: spec examples, ε boundaries, property-based coverage (spec_cohort.md "Window scheduling")."""

from datetime import datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from argus.cohort import CohortPatient, schedule_windows
from argus.cohort.schedule import EPSILON

INTIME = datetime(2180, 1, 1, 8, 0)
HOUR = timedelta(hours=1)
SIX_HOURS = 6 * HOUR


def _patient(duration: timedelta) -> CohortPatient:
    return CohortPatient(1, 10, 100, 30001, INTIME, INTIME + duration)


@pytest.mark.parametrize("hours, expected", [
    (6, [6]), (13, [6, 6, 1]), (24, [6, 6, 6, 6]), (26, [6, 6, 6, 6, 2]), (72, [6] * 12),
])
def test_spec_examples(hours, expected):
    """protects=acceptance 17, 21 and the spec example table; fails_when=an empty extra window or a missing partial
    one; no_claim=ineligible 4 h stays (eligibility)."""
    windows = schedule_windows(_patient(hours * HOUR))

    assert [w.duration / HOUR for w in windows] == expected


def test_boundaries_follow_d1_and_d2():
    """protects=acceptance 19: decision known exactly at intime falls in window 0 (start < known); `at` stays
    < outtime so a decision known at discharge is outside; fails_when=ε dropped or doubled;
    no_claim=D2 extraction itself (decision window tests)."""
    patient = _patient(13 * HOUR)
    windows = schedule_windows(patient)

    assert windows[0].start < patient.intime <= windows[0].at
    assert windows[-1].at == patient.outtime - EPSILON
    assert [w.index for w in windows] == list(range(len(windows)))


@given(st.integers(min_value=6 * 3600 * 10**6, max_value=60 * 24 * 3600 * 10**6))
def test_complete_coverage_without_overlap(microseconds):
    """protects=acceptance 16-18, 20: contiguous, positive, at most 6 h, `at` inside [intime, outtime), covering
    (intime-ε, outtime-ε]; fails_when=gap, overlap or overrun at any duration; no_claim=store timestamp precision."""
    patient = _patient(timedelta(microseconds=microseconds))
    windows = schedule_windows(patient)

    assert windows[0].start == patient.intime - EPSILON
    assert windows[-1].at == patient.outtime - EPSILON
    assert all(a.at == b.start for a, b in zip(windows, windows[1:]))
    assert all(timedelta(0) < w.duration <= SIX_HOURS for w in windows)
    assert all(patient.intime <= w.at < patient.outtime for w in windows)

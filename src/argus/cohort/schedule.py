"""Sequential window schedule of one index ICU stay (spec_cohort.md, "Window scheduling").

    intime-ε                                                          outtime-ε
       ├──── 6 h ────┼──── 6 h ────┼──── 6 h ────┼── rest ──┤
       start₀      at₀=start₁    at₁=start₂    at₂        at₃

D2 assigns decisions to start < known <= at; D1 requires intime <= at < outtime. Shifting both ends by ε (one
microsecond, the datetime resolution) covers the half-open stay [intime, outtime) exactly once.
"""

import random
from dataclasses import dataclass
from datetime import timedelta

import numpy as np

from argus.cohort.manifest import CohortPatient, WindowSpec

EPSILON = timedelta(microseconds=1)
DEFAULT_WINDOW = timedelta(hours=6)

WORKLOAD_COHORT_SIZE = 50  # validation size: total windows of a random 50-patient draw
WORKLOAD_RESAMPLES = 10_000
WINDOW_PERCENTILES = (50, 75, 95, 99)
TOTAL_PERCENTILES = (50, 95, 99)


def schedule_windows(patient: CohortPatient, duration: timedelta = DEFAULT_WINDOW) -> tuple[WindowSpec, ...]:
    """Consecutive windows anchored at ICU admission, e.g. a 13 h stay -> 6 h, 6 h, 1 h."""
    if duration <= timedelta(0):
        raise ValueError("`duration` must be positive")

    start = patient.intime - EPSILON
    terminal = patient.outtime - EPSILON
    windows = []
    while start < terminal:
        at = min(start + duration, terminal)
        windows.append(WindowSpec(patient.subject_id, patient.hadm_id, patient.stay_id, len(windows), start, at))
        start = at
    return tuple(windows)


@dataclass(frozen=True)
class Workload:
    """Aggregate schedule size over the eligible frame, checked before the draw (no window cap exists)."""

    patients: int
    windows_per_patient: dict[int, float]  # percentile -> windows
    windows_per_patient_max: int
    windows_per_patient_mean: float
    total_windows: dict[int, float]  # percentile -> total windows of WORKLOAD_COHORT_SIZE random patients
    largest_share: dict[int, float]  # percentile -> largest patient's share of those windows


def workload(patients: tuple[CohortPatient, ...], duration: timedelta, seed: int) -> Workload:
    """Seeded resampling of WORKLOAD_COHORT_SIZE patients without replacement; no clinical record read."""
    if not patients:
        raise ValueError("workload of an empty population")

    counts = np.array([len(schedule_windows(p, duration)) for p in patients])
    size = min(WORKLOAD_COHORT_SIZE, len(counts))  # small fixture frames: whole population
    rng = random.Random(f"{seed}:workload")
    totals, shares = [], []
    for _ in range(WORKLOAD_RESAMPLES):
        drawn = counts[rng.sample(range(len(counts)), size)]
        totals.append(drawn.sum())
        shares.append(drawn.max() / drawn.sum())

    return Workload(
        patients=len(counts),
        windows_per_patient={p: float(np.percentile(counts, p)) for p in WINDOW_PERCENTILES},
        windows_per_patient_max=int(counts.max()),
        windows_per_patient_mean=float(counts.mean()),
        total_windows={p: float(np.percentile(totals, p)) for p in TOTAL_PERCENTILES},
        largest_share={p: float(np.percentile(shares, p)) for p in (50, 95)},
    )

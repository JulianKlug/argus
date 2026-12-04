"""Frozen historical samplers reproduce the original exports (spec_cohort.md acceptance 34, 36)."""

import random
import sys
from pathlib import Path

import pandas as pd
from cohort_store import tables, write_store

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import reconstruct_exposure as rx  # noqa: E402


def _historical_candidates(rows, rng: random.Random, n: int) -> list[int]:
    """measure_rendering.candidates() as it ran (1026ff9..e205e3c), instant computed and discarded."""
    result = []
    for _ in range(n):
        subject, _, intime, outtime = rng.choice(rows)
        max((pd.Timestamp(intime) + rng.random() * (pd.Timestamp(outtime) - pd.Timestamp(intime))).floor("min"),
            pd.Timestamp(intime))
        result.append(subject)
    return result


def test_reconstruction_equals_historical_candidates(tmp_path):
    """protects=acceptance 34: the frozen sampler reproduces the historical candidate sequence exactly, so the
    export (random pool + ranked heavy subset) is contained; fails_when=rng call order drifts;
    no_claim=real store (script run)."""
    store = write_store(tmp_path, tables(150))
    rows = rx.icu_stays(store)
    draws = 20  # well below the stay count: a drifting sequence cannot pass by saturation

    random_pool = set(_historical_candidates(rows, random.Random(rx.RENDERING_SEED), draws))
    heavy_pool = set(_historical_candidates(rows, random.Random(rx.RENDERING_SEED + 1), draws))

    assert rx.rendering_pool(rows, rx.RENDERING_SEED, draws) == random_pool
    assert rx.rendering_pool(rows, rx.RENDERING_SEED + 1, draws) == heavy_pool


def test_test_pool_covers_seeded_fixture_samples(tmp_path):
    """protects=TESTS source: the frozen sampler draws exactly what the real-data fixtures drew;
    fails_when=warm-up or per-draw rng consumption differs; no_claim=rejection rate on the real store."""
    store = write_store(tmp_path, tables(150))
    rows = rx.icu_stays(store)
    rng = random.Random(rx.ENGINE_SEED)
    sampled = {row[0] for row in rng.sample(rows, rx.WARMUP_CALLS)}
    draws = 10  # below the stay count: no pass by saturation
    for _ in range(draws):
        sampled.add(rng.choice(rows)[0])
        rng.random()

    assert sampled == rx.warmed_sample(rows, rx.ENGINE_SEED, draws, 1)

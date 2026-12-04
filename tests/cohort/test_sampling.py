"""Seeded draw and full cohort selection with exposure exclusion (spec_cohort.md "Sampling procedure")."""

from dataclasses import replace

import pytest
from cohort_store import FILLER_START

from argus.cohort import InsufficientEligibleError, assess_eligibility, select_cohorts
from argus.cohort.sampling import draw
from argus.cohort.source import CohortSource
from argus.exposure import ExposureFile, ExposureSource

FRAME = frozenset(range(1, 301))


def test_draw_deterministic_disjoint_sized(config):
    """protects=acceptance 1, 2, 14: same inputs -> same draw, 50 unique validation, disjoint development;
    fails_when=unseeded randomness or overlap; no_claim=uniformity (by construction of random.sample)."""
    validation, development = draw(FRAME, frozenset(), config)

    assert (validation, development) == draw(FRAME, frozenset(), config)
    assert len(set(validation)) == config.validation_size
    assert len(set(development)) == config.development_size
    assert not set(validation) & set(development)


def test_exposed_never_validation_but_may_develop(config):
    """protects=acceptance 11: exposed subjects excluded from validation only;
    fails_when=exclusion ignored or applied to development; no_claim=completeness of exposure files."""
    excluded = frozenset(range(1, 200))
    validation, development = draw(FRAME, excluded, replace(config, development_size=240))

    assert not set(validation) & excluded
    assert set(development) & excluded


def test_development_size_keeps_validation_and_prefix(config):
    """protects=acceptance 33, 39: changing development_size never moves validation; growth appends;
    fails_when=one stream feeds both cohorts; no_claim=—."""
    small = draw(FRAME, frozenset(), config)
    large = draw(FRAME, frozenset(), replace(config, development_size=80))

    assert small[0] == large[0]
    assert large[1][:50] == small[1]


def test_shortfall_is_an_error(config):
    """protects=no smaller cohort returned silently; fails_when=draw truncates; no_claim=—."""
    with pytest.raises(InsufficientEligibleError):
        draw(frozenset(range(1, 60)), frozenset(range(1, 20)), config)


def test_select_cohorts_excludes_exposure_files(tmp_path, store, config):
    """protects=acceptance 11, 14 end to end: exposure file subjects absent from validation; reproducible digest;
    fails_when=files are read but not applied, or manifests differ between runs; no_claim=real store."""
    digest = CohortSource(store).manifest_digest()
    exposed = tuple(range(FILLER_START, FILLER_START + 40))
    path = tmp_path / "d5.json"
    ExposureFile(ExposureSource.D5, 1, None, digest, exposed).write(path)
    eligibility = assess_eligibility(store, config)

    development, validation = select_cohorts(store, config, (path,), eligibility)
    again = select_cohorts(store, config, (path,), eligibility)

    assert not validation.subject_ids() & set(exposed)
    assert not validation.subject_ids() & development.subject_ids()
    assert (development.digest(), validation.digest()) == (again[0].digest(), again[1].digest())

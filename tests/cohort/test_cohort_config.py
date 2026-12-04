"""config/cohort.toml: strict parse, primary-study requirements locked."""

import tomllib

import pytest

from argus.cohort import CohortConfigError, load_config
from argus.cohort.config import DEFAULT_CONFIG, parse_config


def _raw() -> dict:
    return tomllib.loads(DEFAULT_CONFIG.read_text())


def test_default_config_loads():
    """protects=committed config matches the spec block; fails_when=config drifts; no_claim=—."""
    config = load_config()

    assert (config.validation_size, config.development_size, config.min_age) == (50, 50, 18)


@pytest.mark.parametrize("edit", [
    lambda r: r["eligibility"]["ed"].update(require_direct_icu_admission=False),
    lambda r: r["cohort"].update(validation_size=40),
    lambda r: r["cohort"].update(development_size=True),
    lambda r: r["cohort"].update(typo=1),
    lambda r: r["cohort"].update(index_stay="last"),
])
def test_invalid_or_relaxed_config_rejected(edit):
    """protects=ED requirements and validation size fixed without a protocol revision; typos never default;
    fails_when=a relaxed criterion is accepted silently; no_claim=—."""
    raw = _raw()
    edit(raw)

    with pytest.raises(CohortConfigError):
        parse_config(raw)

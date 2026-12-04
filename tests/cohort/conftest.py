"""Fixtures over the synthetic cohort store (cohort_store.py)."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cohort_store import tables, write_store  # noqa: E402

from argus.cohort import load_config  # noqa: E402

FILLERS = 150  # enough eligible subjects for 50 validation + 50 development after exclusions
SEED = 7


@pytest.fixture(scope="session")
def config():
    return replace(load_config(), seed=SEED)


@pytest.fixture(scope="session")
def store(tmp_path_factory) -> Path:
    return write_store(tmp_path_factory.mktemp("cohort_store"), tables(FILLERS))

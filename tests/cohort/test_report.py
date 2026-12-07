"""Disclosure control of the public cohort report: no count below MIN_CELL published or recoverable by subtraction."""

import re

import pandas as pd
import pytest

from argus.cohort.report import MIN_CELL, categories, groups


@pytest.mark.parametrize("counts", [
    {"A": 43, "B": 7},
    {"A": 15, "B": 12, "C": 11, "D": 4, "E": 3},
    {"A": 30, "B": 10, "C": 5, "D": 5},
])
def test_category_remainder_not_recoverable(counts):
    """protects=disclosure policy (review P2): the 'other' cell never hides a count below MIN_CELL that the total
    reveals; fails_when=total minus published categories is in 1..MIN_CELL-1; no_claim=attribute disclosure."""
    values = pd.Series([name for name, count in counts.items() for _ in range(count)])
    rendered = categories(values)

    assert not 0 < len(values) - _published(rendered.replace(f"<{MIN_CELL}", "")) < MIN_CELL


@pytest.mark.parametrize("counts", [
    {"18-44": 6, "45-64": 11, "65-79": 17, "80-": 16},
    {"18-44": 7, "45-64": 18, "65-79": 10, "80-": 15},
    {"18-44": 3, "45-64": 4, "65-79": 30, "80-": 13},
    {"18-44": 0, "45-64": 20, "65-79": 30, "80-": 0},
])
def test_group_complement_not_recoverable(counts):
    """protects=disclosure policy (review P2): suppressed bins hide a total of 0 or at least MIN_CELL, so no small
    count follows by subtraction; fails_when=a single small bin is suppressed next to published exact bins;
    no_claim=—."""
    rendered = groups(counts)
    hidden = sum(counts.values()) - _published(rendered)

    assert hidden == 0 or hidden >= MIN_CELL
    assert all(f"{label}: {count}" not in rendered for label, count in counts.items() if 0 < count < MIN_CELL)


def _published(rendered: str) -> int:
    """Sum of exact counts after each ': ' or category name (labels like '18-44' excluded)."""
    return sum(int(m.replace(",", "")) for m in re.findall(r"(?:: | )(\d[\d,]*)(?=;|$)", rendered))

"""Eligibility, ED linkage and index-stay selection on the synthetic cohort store (spec_cohort.md criteria)."""

import pytest
from cohort_store import ELIGIBLE_VARIANTS, FILLER_START, Variant, subject_of, tables, write_store

from argus.cohort import MissingEdTablesError, assess_eligibility


@pytest.fixture(scope="module")
def report(store, config):
    return assess_eligibility(store, config)


@pytest.mark.parametrize("variant", list(Variant))
def test_each_variant_eligibility(report, variant):
    """protects=acceptance 3-8, 24, 31, 32: each criterion excludes alone, optional ED data never excludes;
    fails_when=a criterion is dropped, inverted or falls back to another ED encounter;
    no_claim=real-data prevalence of each case (coverage report)."""
    selected = {p.subject_id for p in report.patients}

    assert (subject_of(variant) in selected) == (variant in ELIGIBLE_VARIANTS)


def test_selected_encounter_and_index_stay(report):
    """protects=acceptance 8, 13: latest-departure ED encounter (ties by lowest id), earliest eligible stay;
    fails_when=selection picks another encounter or a later stay; no_claim=real ties frequency."""
    by_subject = {p.subject_id: p for p in report.patients}
    s = subject_of

    assert by_subject[s(Variant.TWO_ENCOUNTERS)].ed_stay_id == 30000 + s(Variant.TWO_ENCOUNTERS)
    assert by_subject[s(Variant.TIED_ENCOUNTERS)].ed_stay_id == 30000 + s(Variant.TIED_ENCOUNTERS)
    assert by_subject[s(Variant.LATER_STAY)].stay_id == 100 * s(Variant.LATER_STAY)
    assert by_subject[s(Variant.TWO_ELIGIBLE)].stay_id == 100 * s(Variant.TWO_ELIGIBLE) - 1


def test_every_selected_stay_is_direct_and_linked(report):
    """protects=acceptance 4, 5, 31: same subject and hadm, ED departure equals ICU intime;
    fails_when=a non-direct or cross-admission encounter enters; no_claim=clinical directness."""
    stays = report.stays.set_index("stay_id")

    for patient in report.patients:
        row = stays.loc[patient.stay_id]
        assert row["direct"] and row["linked"] and row["usable_complaint"]
        assert row["ed_to_icu"].total_seconds() == 0


def test_row_order_does_not_change_selection(tmp_path, config, report):
    """protects=acceptance 15: shuffled Parquet rows give the same patients and ED linkage;
    fails_when=selection depends on storage order (drop_duplicates, iloc[0]); no_claim=duckdb version changes."""
    shuffled = write_store(tmp_path, tables(150, shuffle_seed=3))

    assert assess_eligibility(shuffled, config).patients == report.patients


def test_missing_ed_tables_fail(tmp_path, config):
    """protects=acceptance 9: no ED module -> explicit failure, no relaxed cohort;
    fails_when=eligibility silently treats every stay as unlinked; no_claim=partial ED module (D1 check)."""
    store = write_store(tmp_path, tables(5), skip=("ed/edstays", "ed/triage"))

    with pytest.raises(MissingEdTablesError):
        assess_eligibility(store, config)


def test_attrition_and_duration_only(report):
    """protects=coverage report: attrition is monotone and the 4 h stay counts as duration-only exclusion;
    fails_when=attrition rows reorder or the sole-duration count includes other failures; no_claim=real counts."""
    patients = [a.patients for a in report.attrition]

    assert patients == sorted(patients, reverse=True)
    assert report.attrition[-1].patients == len(report.patients)
    assert report.excluded_by_duration_only == 1
    assert report.workload.patients == len(report.patients)
    assert FILLER_START in {p.subject_id for p in report.patients}

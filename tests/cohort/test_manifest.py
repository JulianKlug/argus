"""Manifest serialisation, restricted storage, validation and the cohort lock."""

import stat
from dataclasses import replace

import pytest

from argus.cohort import (
    LockMismatchError, ManifestError, OutputPathError, assess_eligibility, load_manifest, select_cohorts,
    validate_manifest,
)
from argus.cohort.lock import LockState, check_lock, render_lock
from argus.cohort.storage import REPO_ROOT, Overwrite, write_restricted


@pytest.fixture(scope="module")
def cohorts(store, config):
    return select_cohorts(store, config, (), assess_eligibility(store, config))


def test_round_trip_and_permissions(tmp_path, cohorts):
    """protects=storage requirements: canonical round trip, 0700 dir, 0600 file, stable digest;
    fails_when=timestamps lose microseconds or files are world-readable; no_claim=filesystem ACLs."""
    development, _ = cohorts
    path = tmp_path / "cohort" / "development.json"

    write_restricted(path, development.canonical(), Overwrite.REFUSE)

    assert load_manifest(path) == development
    assert load_manifest(path).digest() == development.digest()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_repository_and_overwrite_refused(tmp_path, cohorts):
    """protects=acceptance 27: no manifest inside the repo, no silent overwrite;
    fails_when=a typo in --out writes patient data into Git; no_claim=—."""
    content = cohorts[0].canonical()
    path = tmp_path / "out" / "validation.json"
    write_restricted(path, content, Overwrite.REFUSE)

    with pytest.raises(OutputPathError):
        write_restricted(path, content, Overwrite.REFUSE)
    with pytest.raises(OutputPathError):
        write_restricted(REPO_ROOT / "tmp_cohort" / "validation.json", content, Overwrite.REFUSE)
    assert not (REPO_ROOT / "tmp_cohort").exists()


def test_validate_manifest_accepts_and_rejects(store, config, cohorts):
    """protects=acceptance 16, 26: schedule and identity verified from metadata;
    fails_when=a tampered window or stay passes; no_claim=clinical content (no record read)."""
    _, validation = cohorts
    validate_manifest(validation, store, config.window_duration)

    tampered = replace(validation, windows=validation.windows[:-1])
    with pytest.raises(ManifestError):
        validate_manifest(tampered, store, config.window_duration)

    moved = replace(validation.patients[0], outtime=validation.patients[0].outtime.replace(year=2181))
    with pytest.raises(ManifestError):
        validate_manifest(replace(validation, patients=(moved, *validation.patients[1:])), store,
                          config.window_duration)


def test_lock_requires_amendment(tmp_path):
    """protects=acceptance 38: a changed digest fails until an amendment row chains old to new;
    fails_when=lock silently accepts a regenerated cohort; no_claim=who may amend (protocol)."""
    path = tmp_path / "cohort_lock.md"
    items = {"config/cohort.toml": "a" * 64, "validation manifest": "b" * 64}
    assert check_lock(path, items) is LockState.ABSENT

    path.write_text(render_lock(items))
    assert check_lock(path, items) is LockState.MATCHED

    changed = items | {"validation manifest": "c" * 64}
    with pytest.raises(LockMismatchError):
        check_lock(path, changed)

    path.write_text(path.read_text() + f"| 2026-12-05 | test | validation manifest | {'b' * 64} | {'c' * 64} |\n")
    assert check_lock(path, changed) is LockState.MATCHED

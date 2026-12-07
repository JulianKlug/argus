"""scripts/build_cohort.py end to end on the synthetic store: gates, lock, disclosure (spec_cohort.md "CLI")."""

import argparse
import hashlib
import json
import re
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from cohort_store import FILLER_START, tables, write_store

from argus.cohort import (
    AttestationError, CohortError, IncompatibleStoreError, LockMismatchError, assess_eligibility, development_subjects,
    select_cohorts,
)
from argus.cohort.source import CohortSource
from argus.exposure import ExposureFile, ExposureSource

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import build_cohort  # noqa: E402

PROVENANCE = "provenance.json"  # written by scripts/reconstruct_exposure.py
FILLER_ID = re.compile(rf"\b1[0-9]{{3}}\b")  # filler subject ids 1000-1149
CONFIG_TOML = """[cohort]
seed = {seed}
validation_size = 50
development_size = 50
min_age = 18
min_icu_hours = 6
window_hours = 6
index_stay = "first_eligible"

[eligibility.ed]
required = true
require_chief_complaint = true
require_departure_before_icu = true
require_direct_icu_admission = true
"""


@pytest.fixture
def paths(tmp_path, store):
    """Config, exposures (one exposed filler each), attestation, restricted output, lock, report."""
    digest = CohortSource(store).manifest_digest()
    exposures = tmp_path / "exposure"
    for offset, (source, name) in enumerate(build_cohort.MANDATORY_EXPOSURES.items()):
        ExposureFile(source, 1, None, digest, (FILLER_START + offset,)).write(exposures / name)
    _record_provenance(exposures)
    (tmp_path / "attestation.txt").write_text("No patient inspected outside registered exposures.")
    (tmp_path / "cohort.toml").write_text(CONFIG_TOML.format(seed=7))
    return tmp_path


def _record_provenance(exposures: Path) -> None:
    """Reconstruction provenance binding each mandatory file to its SHA256, as reconstruct_exposure.py writes it."""
    record = {
        source.value: {"sha256": hashlib.sha256((exposures / name).read_bytes()).hexdigest()}
        for source, name in build_cohort.MANDATORY_EXPOSURES.items()
    }
    (exposures / PROVENANCE).write_text(json.dumps(record))


def _args(paths: Path, **changes) -> argparse.Namespace:
    values = dict(
        config=paths / "cohort.toml", out=paths / "restricted", coverage_only=False, exclusions=paths / "exposure",
        attestation=paths / "attestation.txt", lock=paths / "cohort_lock.md", report=paths / "cohort_report.md",
        overwrite=False,
    )
    return argparse.Namespace(**(values | changes))


def test_draw_writes_manifests_lock_and_safe_report(paths, store, capsys):
    """protects=acceptance 28, 38, 42: manifests restricted, lock written, report and console free of identifiers,
    workload p99 printed before the draw; fails_when=ids leak or the lock is skipped; no_claim=real-store output."""
    build_cohort.run(store, _args(paths))

    out = paths / "restricted"
    assert {p.name for p in out.iterdir()} >= {"development.json", "validation.json", "cohort_report.json"}
    assert "validation manifest" in (paths / "cohort_lock.md").read_text()
    console = capsys.readouterr().err
    assert "p99" in console
    assert not FILLER_ID.search(console)
    assert not FILLER_ID.search((paths / "cohort_report.md").read_text())
    assert "Dyspnea" not in (out / "validation.json").read_text()


def test_rerun_matches_lock_and_changed_input_fails(paths, store):
    """protects=acceptance 38: identical rerun passes the lock; a changed seed fails before writing;
    fails_when=lock is advisory; no_claim=amendment workflow (test_manifest)."""
    build_cohort.run(store, _args(paths))
    build_cohort.run(store, _args(paths, overwrite=True))
    before = (paths / "restricted" / "validation.json").read_bytes()

    (paths / "cohort.toml").write_text(CONFIG_TOML.format(seed=8))
    with pytest.raises(LockMismatchError):
        build_cohort.run(store, _args(paths, overwrite=True))
    assert (paths / "restricted" / "validation.json").read_bytes() == before


def test_no_attestation_no_draw(paths, store):
    """protects=acceptance 41; fails_when=draw proceeds without the statement; no_claim=truth of the statement."""
    (paths / "attestation.txt").write_text("  \n")

    with pytest.raises(AttestationError):
        build_cohort.run(store, _args(paths))
    assert not (paths / "restricted" / "validation.json").exists()


def test_missing_or_malformed_exposure_fails(paths, store):
    """protects=acceptance 12: absent or malformed mandatory exposure file stops the draw;
    fails_when=a missing file means 'nobody exposed'; no_claim=—."""
    tests_file = paths / "exposure" / build_cohort.MANDATORY_EXPOSURES[ExposureSource.TESTS]
    tests_file.write_text('{"source": "TESTS"}')
    with pytest.raises(ValueError):
        build_cohort.run(store, _args(paths))

    tests_file.unlink()
    with pytest.raises(CohortError):
        build_cohort.run(store, _args(paths))


def test_compatible_store_extension_keeps_cohort(tmp_path, config):
    """protects=acceptance 29: adding a non-cohort table leaves patients and schedule unchanged;
    fails_when=selection reads tables outside the cohort-defining set; no_claim=digest bookkeeping (lock)."""
    base = write_store(tmp_path / "base", tables(150))
    extended = write_store(tmp_path / "ext", tables(150), extra={"hosp/omr": [{"subject_id": 1, "seq_num": 1}]})

    first = select_cohorts(base, config, (), assess_eligibility(base, config))
    second = select_cohorts(extended, config, (), assess_eligibility(extended, config))

    assert [(m.patients, m.windows) for m in first] == [(m.patients, m.windows) for m in second]
    assert first[1].store_manifest_sha256 != second[1].store_manifest_sha256


def test_coverage_only_needs_no_exposure(paths, store):
    """protects=coverage before the draw: --coverage-only writes the report without exposures or attestation;
    fails_when=coverage requires draw inputs; no_claim=—."""
    build_cohort.run(store, _args(paths, coverage_only=True, exclusions=None, attestation=None))

    assert "Workload before the draw" in (paths / "cohort_report.md").read_text()
    assert not (paths / "restricted" / "validation.json").exists()


def test_development_size_change_keeps_validation(tmp_path, store, config):
    """protects=acceptance 33 end to end; fails_when=development size shifts the validation stream; no_claim=—."""
    eligibility = assess_eligibility(store, config)
    _, small = select_cohorts(store, config, (), eligibility)
    _, large = select_cohorts(store, replace(config, development_size=90), (), eligibility)

    assert small.patients == large.patients


def test_unverified_or_mislabelled_exposure_fails(paths, store):
    """protects=acceptance 12 (review P1): a mandatory file without reconstruction provenance, changed after it,
    or declaring another source stops the draw; fails_when=a structurally valid but empty or wrong file excludes
    nobody; no_claim=correctness of the reconstruction itself (test_reconstruct)."""
    exposures = paths / "exposure"
    digest = CohortSource(store).manifest_digest()
    d5 = exposures / build_cohort.MANDATORY_EXPOSURES[ExposureSource.D5]

    (exposures / PROVENANCE).unlink()
    with pytest.raises(CohortError):
        build_cohort.run(store, _args(paths))

    d5.unlink()
    ExposureFile(ExposureSource.D5, 1, None, digest, ()).write(d5)
    with pytest.raises(CohortError):
        build_cohort.run(store, _args(paths))

    d5.unlink()
    ExposureFile(ExposureSource.TESTS, 1, None, digest, (FILLER_START,)).write(d5)
    _record_provenance(exposures)
    with pytest.raises(CohortError):
        build_cohort.run(store, _args(paths))
    assert not (paths / "restricted" / "validation.json").exists()


def test_development_subjects_require_locked_manifest(paths, store, tmp_path_factory):
    """protects=validation isolation after the draw (review P1): patient-level runs get development subjects only
    from the locked manifest of a compatible store; fails_when=a stale or foreign development manifest, or another
    store, is accepted; no_claim=—."""
    build_cohort.run(store, _args(paths))
    out, lock = paths / "restricted", paths / "cohort_lock.md"
    assert len(development_subjects(out, store, lock)) == 50

    other = tmp_path_factory.mktemp("other_store")
    with pytest.raises(IncompatibleStoreError):
        development_subjects(out, write_store(other, tables(151)), lock)

    (paths / "cohort.toml").write_text(CONFIG_TOML.format(seed=8))
    build_cohort.run(store, _args(paths, out=paths / "seed8", lock=paths / "lock8.md"))
    shutil.copy(paths / "seed8" / "development.json", out / "development.json")
    with pytest.raises(LockMismatchError):
        development_subjects(out, store, lock)

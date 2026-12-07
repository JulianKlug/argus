"""Development-exposure files: one format for every producer, one strict parser for D6 (docs/spec_cohort.md)."""

import json
import stat

import pytest

from argus.exposure import ExposureError, ExposureFile, ExposureSource, read_exposure

MANIFEST_SHA = "0" * 64
OTHER_SHA = "1" * 64
CONFIG_SHA = "a" * 64
ACCEPTED = frozenset({MANIFEST_SHA})


def _record(**changes) -> dict:
    return {"source": "D5", "seed": 1, "config_digest": None, "store_manifest_sha256": MANIFEST_SHA,
            "subject_ids": [1, 2]} | changes


@pytest.mark.parametrize("source, digest", [
    (ExposureSource.D5, CONFIG_SHA), (ExposureSource.D10, None), (ExposureSource.TESTS, None),
])
def test_round_trip_shared_format(tmp_path, source, digest):
    """protects=acceptance 34, 41: every producer written and read by the same code;
    fails_when=a producer writes keys the D6 parser cannot read, or identifiers are lost or duplicated;
    no_claim=completeness of what each producer registers."""
    path = tmp_path / "exposure.json"
    ExposureFile(source, 7, digest, MANIFEST_SHA, (3, 1, 3)).write(path)

    exposure = read_exposure(path, ACCEPTED)

    assert exposure == ExposureFile(source, 7, digest, MANIFEST_SHA, (1, 3))
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_legacy_or_partial_file_rejected(tmp_path):
    """protects=no silent partial exclusion: a file missing a key (e.g. pre-D10 D5 output) fails loudly;
    fails_when=D6 reads it and excludes nobody or the wrong subjects;
    no_claim=migration of existing files (scripts/reconstruct_exposure.py)."""
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"seed": 1, "config_digest": "x", "subject_ids": [1]}))

    with pytest.raises(ValueError):
        read_exposure(path, ACCEPTED)


@pytest.mark.parametrize("changes", [
    {"subject_ids": [1, True]},
    {"subject_ids": [1, 1.9]},
    {"subject_ids": [1, "12"]},
    {"subject_ids": [0]},
    {"subject_ids": [-3]},
    {"subject_ids": [4, 4]},
    {"subject_ids": "1,2"},
    {"source": "D7"},
    {"seed": True},
    {"config_digest": "abc"},
    {"store_manifest_sha256": "XYZ"},
    {"store_manifest_sha256": OTHER_SHA},
    {"extra": 1},
])
def test_malformed_values_rejected(tmp_path, changes):
    """protects=acceptance 35: booleans, floats, strings, non-positive and duplicate ids, malformed digests,
    unknown sources and incompatible store manifests raise; fails_when=any value is coerced;
    no_claim=semantic correctness of the listed subjects."""
    path = tmp_path / "exposure.json"
    path.write_text(json.dumps(_record(**changes)))

    with pytest.raises(ExposureError):
        read_exposure(path, ACCEPTED)


def test_existing_file_never_replaced(tmp_path):
    """protects=historical exposure registry (review P2): a second producer writing the same path fails and the
    first file survives; fails_when=a rerun silently replaces a locked exposure file; no_claim=—."""
    path = tmp_path / "exposure.json"
    ExposureFile(ExposureSource.D5, 1, None, MANIFEST_SHA, (1, 2)).write(path)
    before = path.read_bytes()

    with pytest.raises(ExposureError):
        ExposureFile(ExposureSource.D5, 2, None, MANIFEST_SHA, (3,)).write(path)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == [path.name]

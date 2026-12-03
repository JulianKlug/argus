"""Development-exposure files: one format for D5 and D10, one parser for D6 (docs/spec_ed.md)."""

import json
import stat

import pytest

from argus.exposure import ExposureFile, ExposureSource, read_exposure

MANIFEST_SHA = "0" * 64


@pytest.mark.parametrize("source, digest", [(ExposureSource.D5, "abc"), (ExposureSource.D10, None)])
def test_round_trip_shared_format(tmp_path, source, digest):
    """protects=acceptance 34, 41: D5 and D10 exposures written and read by the same code;
    fails_when=a producer writes keys the D6 parser cannot read, or identifiers are lost or duplicated;
    no_claim=completeness of what each producer registers."""
    path = tmp_path / "exposure.json"
    ExposureFile(source, 7, digest, MANIFEST_SHA, (3, 1, 3)).write(path)

    exposure = read_exposure(path)

    assert exposure == ExposureFile(source, 7, digest, MANIFEST_SHA, (1, 3))
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_legacy_or_partial_file_rejected(tmp_path):
    """protects=no silent partial exclusion: a file missing a key (e.g. pre-D10 D5 output) fails loudly;
    fails_when=D6 reads it and excludes nobody or the wrong subjects;
    no_claim=migration of existing files (re-run the producer)."""
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"seed": 1, "config_digest": "x", "subject_ids": [1]}))

    with pytest.raises(ValueError):
        read_exposure(path)

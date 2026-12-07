"""Development-exposure registry: subjects seen patient-specifically before the D6 validation draw.

One format for every producer (D5 rendering measurement, D10 integration, real-data tests, development work)
and one strict parser for D6, which excludes `subject_ids` from the validation sample:

    {"source": "D10", "seed": 0, "config_digest": "<digest or null>",
     "store_manifest_sha256": "<digest>", "subject_ids": [1, 2, 3]}

Files hold patient identifiers: written outside the repository, owner-readable only.
"""

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path

OWNER_ONLY = 0o600
_KEYS = frozenset({"source", "seed", "config_digest", "store_manifest_sha256", "subject_ids"})
_SHA256 = re.compile(r"[0-9a-f]{64}")


class ExposureError(ValueError):
    """Exposure file malformed or tied to an incompatible store: never coerced, never partially read."""


class ExposureSource(Enum):
    """Deliverable whose development work exposed the subjects."""

    D5 = "D5"
    D10 = "D10"
    TESTS = "TESTS"  # real-data test samples
    DEVELOPMENT = "DEVELOPMENT"  # manual inspection, debugging, tuning


@dataclass(frozen=True)
class ExposureFile:
    source: ExposureSource
    seed: int | None
    config_digest: str | None
    store_manifest_sha256: str
    subject_ids: tuple[int, ...]

    def write(self, path: Path) -> None:
        """Atomic and never replacing: an interrupted producer leaves no file or a complete one, and an existing
        file (a historical registry the cohort lock pins) raises instead of being overwritten."""
        path.parent.mkdir(parents=True, exist_ok=True)
        record = asdict(self) | {"source": self.source.value, "subject_ids": sorted(set(self.subject_ids))}
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(json.dumps(record))
            os.chmod(temporary, OWNER_ONLY)
            os.link(temporary, path)  # fails if `path` exists, unlike os.replace
        except FileExistsError:
            raise ExposureError(f"{path}: exists; exposure files are never replaced") from None
        finally:
            os.unlink(temporary)


def read_exposure(path: Path, accepted_manifests: frozenset[str]) -> ExposureFile:
    """Parse one exposure file; rejects rather than coerces (spec_cohort.md, "Exposure-file validation").

    `accepted_manifests`: current store digest and its compatible predecessors (argus.cohort.source).
    """
    try:
        record = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise ExposureError(f"{path}: {e}") from None
    if not isinstance(record, dict) or set(record) != _KEYS:
        found = sorted(record) if isinstance(record, dict) else type(record).__name__
        raise ExposureError(f"{path}: keys {found}, expected {sorted(_KEYS)}")

    try:
        source = ExposureSource(record["source"])
    except ValueError:
        raise ExposureError(f"{path}: unknown source {record['source']!r}") from None

    seed = record["seed"]
    if seed is not None and not _is_integer(seed):
        raise ExposureError(f"{path}: seed must be an integer or null")

    config_digest = record["config_digest"]
    if config_digest is not None and not _is_sha256(config_digest):
        raise ExposureError(f"{path}: malformed config_digest")

    manifest = record["store_manifest_sha256"]
    if not _is_sha256(manifest):
        raise ExposureError(f"{path}: malformed store_manifest_sha256")
    if manifest not in accepted_manifests:
        raise ExposureError(f"{path}: store manifest {manifest} incompatible with the current store")

    return ExposureFile(source, seed, config_digest, manifest, _subject_ids(record["subject_ids"], path))


def _subject_ids(values, path: Path) -> tuple[int, ...]:
    """JSON integers > 0, unique: `true`, `1.9`, `"12"`, 0 and repeats all raise."""
    if not isinstance(values, list):
        raise ExposureError(f"{path}: subject_ids must be a list")
    if not all(_is_integer(v) and v > 0 for v in values):
        raise ExposureError(f"{path}: subject_ids must be positive JSON integers")
    if len(set(values)) != len(values):
        raise ExposureError(f"{path}: duplicate subject_ids")
    return tuple(values)


def _is_integer(value) -> bool:
    # bool is an int subclass: `true` must not pass as 1.
    return isinstance(value, int) and not isinstance(value, bool)


def _is_sha256(value) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None

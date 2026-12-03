"""Development-exposure registry: subjects seen patient-specifically before the D6 validation draw.

One format for every producer (D5 rendering measurement, D10 integration) and one parser for D6, which
excludes `subject_ids` from the validation sample:

    {"source": "D10", "seed": 0, "config_digest": "<digest or null>",
     "store_manifest_sha256": "<digest>", "subject_ids": [1, 2, 3]}

Files hold patient identifiers: written outside the repository, owner-readable only.
"""

import json
import os
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path

OWNER_ONLY = 0o600
_KEYS = frozenset({"source", "seed", "config_digest", "store_manifest_sha256", "subject_ids"})


class ExposureSource(Enum):
    """Deliverable whose development work exposed the subjects."""

    D5 = "D5"
    D10 = "D10"


@dataclass(frozen=True)
class ExposureFile:
    source: ExposureSource
    seed: int | None
    config_digest: str | None
    store_manifest_sha256: str
    subject_ids: tuple[int, ...]

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        record = asdict(self) | {"source": self.source.value, "subject_ids": sorted(set(self.subject_ids))}
        path.write_text(json.dumps(record))
        os.chmod(path, OWNER_ONLY)


def read_exposure(path: Path) -> ExposureFile:
    """Parse one exposure file; unknown or missing keys raise (no silent partial exclusion)."""
    record = json.loads(path.read_text())
    if set(record) != _KEYS:
        raise ValueError(f"{path}: keys {sorted(record)}, expected {sorted(_KEYS)}")

    return ExposureFile(
        source=ExposureSource(record["source"]),
        seed=record["seed"],
        config_digest=record["config_digest"],
        store_manifest_sha256=record["store_manifest_sha256"],
        subject_ids=tuple(int(s) for s in record["subject_ids"]),
    )

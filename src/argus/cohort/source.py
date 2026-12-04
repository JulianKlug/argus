"""Driver over the store for cohort selection: whole-table encounter metadata and manifest provenance only.

    store/ ─► hosp/patients, hosp/admissions, icu/icustays, ed/edstays, ed/triage  (cohort-defining)
           ─► ed/{vitalsign, medrecon, pyxis, diagnosis}: ED stay ids present       (coverage reporting)
           ─► manifest.json: digest, source checksums, compatible predecessors

No clinical record beyond eligibility metadata is read; every frame is sorted by its key so the result never
depends on Parquet row order.
"""

import hashlib
import json
from pathlib import Path

import duckdb
import pandas as pd

from argus.cohort.errors import IncompatibleStoreError, MissingEdTablesError

MANIFEST_FILE = "manifest.json"
PARQUET_SUFFIX = ".parquet"
ED_PREFIX = "ed/"
SHA256_KEY = "sha256"

# Tables whose content defines eligibility: a change invalidates the cohort (spec "Dataset versioning").
COHORT_SOURCES = ("hosp/patients", "hosp/admissions", "icu/icustays", "ed/edstays", "ed/triage")
ED_SOURCES = ("ed/edstays", "ed/triage")
ED_PRESENCE_TABLES = ("vitalsign", "medrecon", "pyxis", "diagnosis")
TRIAGE_VITALS = ("temperature", "heartrate", "resprate", "o2sat", "sbp", "dbp")

_COLUMNS = {
    "hosp/patients": ("subject_id, gender, anchor_age, anchor_year, anchor_year_group", ("subject_id",)),
    "hosp/admissions": (
        "subject_id, hadm_id, admittime, dischtime, admission_type, edregtime, hospital_expire_flag", ("hadm_id",),
    ),
    "icu/icustays": ("subject_id, hadm_id, stay_id, first_careunit, intime, outtime", ("stay_id",)),
    "ed/edstays": ("subject_id, hadm_id, stay_id, intime, outtime", ("stay_id",)),
    "ed/triage": (f"subject_id, stay_id, acuity, chiefcomplaint, {', '.join(TRIAGE_VITALS)}", ("stay_id",)),
}


def manifest_text_digest(manifest: dict) -> str:
    """SHA256 of a manifest serialised as scripts/build_store.py writes it."""
    return hashlib.sha256(json.dumps(manifest, indent=2, sort_keys=True).encode()).hexdigest()


class CohortSource:
    """Cohort-defining metadata of one store."""

    def __init__(self, store_dir: Path) -> None:
        self._dir = store_dir
        self._manifest_bytes = (store_dir / MANIFEST_FILE).read_bytes()
        self._manifest = json.loads(self._manifest_bytes)

    # ── provenance ────────────────────────────────────────────────────────

    def manifest_digest(self) -> str:
        return hashlib.sha256(self._manifest_bytes).hexdigest()

    def source_checksums(self) -> dict[str, str]:
        """Source SHA256 of each cohort-defining table, e.g. {'icu/icustays': '3c59…'}."""
        self.require_ed()
        return {table: self._manifest[table][SHA256_KEY] for table in COHORT_SOURCES}

    def compatible_digests(self) -> frozenset[str]:
        """Current digest, plus the digest of this manifest without the ED module.

        The ED module was added to an unchanged MIMIC-IV store (D10): the pre-ED manifest is exactly the current
        one minus `ed/*` entries, so a historical digest equal to it proves the non-ED tables are unchanged.
        """
        without_ed = {key: value for key, value in self._manifest.items() if not key.startswith(ED_PREFIX)}
        return frozenset({self.manifest_digest(), manifest_text_digest(without_ed)})

    def require_ed(self) -> None:
        missing = [t for t in ED_SOURCES if t not in self._manifest or not self._parquet(t).exists()]
        if missing:
            raise MissingEdTablesError(f"ED tables required for eligibility missing: {missing}")

    def require_compatible(self, digest: str) -> None:
        if digest not in self.compatible_digests():
            raise IncompatibleStoreError(f"store manifest {digest} is neither current nor a compatible predecessor")

    # ── metadata ──────────────────────────────────────────────────────────

    def frames(self) -> dict[str, pd.DataFrame]:
        """Cohort-defining tables, keyed by short name ('patients', 'admissions', 'icustays', 'edstays', 'triage')."""
        self.require_ed()
        return {table.split("/")[1]: self._read(table, *_COLUMNS[table]) for table in COHORT_SOURCES}

    def ed_presence(self) -> dict[str, frozenset[int]]:
        """ED stay ids with at least one row per optional ED table, e.g. {'pyxis': {30001}}; reporting only."""
        result = {}
        for name in ED_PRESENCE_TABLES:
            path = self._parquet(f"{ED_PREFIX}{name}")
            rows = duckdb.sql(f"SELECT DISTINCT stay_id FROM '{path}' WHERE stay_id IS NOT NULL").fetchall()
            result[name] = frozenset(int(row[0]) for row in rows)
        return result

    def _read(self, table: str, columns: str, key: tuple[str, ...]) -> pd.DataFrame:
        frame = duckdb.sql(f"SELECT {columns} FROM '{self._parquet(table)}'").df()
        return frame.sort_values(list(key), kind="mergesort").reset_index(drop=True)

    def _parquet(self, table: str) -> Path:
        return self._dir / f"{table}{PARQUET_SUFFIX}"

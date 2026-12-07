"""Cohort manifest: patients, window schedule and provenance; canonical JSON with a SHA256 digest.

Orchestration metadata only, never part of the agent-facing clinical contract. Holds patient identifiers and
encounter timestamps: restricted data, written through argus.cohort.storage only.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

from argus.cohort.errors import ManifestError

SCHEMA_VERSION = 1
TIMESPEC = "microseconds"  # schedule resolution ε is one microsecond

_TOP_KEYS = frozenset({
    "schema_version", "role", "seed", "store_manifest_sha256", "config_digest", "exclusion_digest", "patients",
    "windows",
})
_PATIENT_KEYS = frozenset({"subject_id", "hadm_id", "stay_id", "ed_stay_id", "intime", "outtime"})
_WINDOW_KEYS = frozenset({"subject_id", "hadm_id", "stay_id", "index", "start", "at"})


class CohortRole(Enum):
    DEVELOPMENT = "development"
    VALIDATION = "validation"


@dataclass(frozen=True)
class CohortPatient:
    subject_id: int
    hadm_id: int
    stay_id: int  # ICU stay
    ed_stay_id: int  # separate namespace from ICU stay_id; audit only, never prompted
    intime: datetime
    outtime: datetime


@dataclass(frozen=True)
class WindowSpec:
    subject_id: int
    hadm_id: int
    stay_id: int
    index: int
    start: datetime
    at: datetime

    @property
    def duration(self) -> timedelta:
        return self.at - self.start


@dataclass(frozen=True)
class CohortManifest:
    role: CohortRole
    seed: int
    patients: tuple[CohortPatient, ...]
    windows: tuple[WindowSpec, ...]
    store_manifest_sha256: str
    config_digest: str
    exclusion_digest: str
    schema_version: int = SCHEMA_VERSION

    def canonical(self) -> bytes:
        """Sorted keys, no whitespace, ISO timestamps to the microsecond: identical inputs -> identical bytes."""
        record = {
            "schema_version": self.schema_version,
            "role": self.role.value,
            "seed": self.seed,
            "store_manifest_sha256": self.store_manifest_sha256,
            "config_digest": self.config_digest,
            "exclusion_digest": self.exclusion_digest,
            "patients": [_patient_record(p) for p in self.patients],
            "windows": [_window_record(w) for w in self.windows],
        }
        return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()

    def digest(self) -> str:
        return hashlib.sha256(self.canonical()).hexdigest()

    def subject_ids(self) -> frozenset[int]:
        return frozenset(p.subject_id for p in self.patients)


def parse_manifest(raw: bytes) -> CohortManifest:
    try:
        record = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ManifestError(f"manifest: {e}") from None
    _require_keys(record, _TOP_KEYS, "manifest")
    if record["schema_version"] != SCHEMA_VERSION:
        raise ManifestError(f"manifest schema_version {record['schema_version']}, expected {SCHEMA_VERSION}")

    try:
        role = CohortRole(record["role"])
    except ValueError:
        raise ManifestError(f"manifest: unknown role {record['role']!r}") from None

    return CohortManifest(
        role=role,
        seed=_integer(record["seed"], "seed"),
        patients=tuple(_patient(p) for p in record["patients"]),
        windows=tuple(_window(w) for w in record["windows"]),
        store_manifest_sha256=record["store_manifest_sha256"],
        config_digest=record["config_digest"],
        exclusion_digest=record["exclusion_digest"],
    )


def load_manifest(path: Path) -> CohortManifest:
    manifest = parse_manifest(path.read_bytes())
    if manifest.canonical() != path.read_bytes():
        raise ManifestError(f"{path}: not in canonical form (edited by hand?)")
    return manifest


# ── records ───────────────────────────────────────────────────────────────


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec=TIMESPEC)


def _patient_record(p: CohortPatient) -> dict:
    return {
        "subject_id": p.subject_id, "hadm_id": p.hadm_id, "stay_id": p.stay_id, "ed_stay_id": p.ed_stay_id,
        "intime": _timestamp(p.intime), "outtime": _timestamp(p.outtime),
    }


def _window_record(w: WindowSpec) -> dict:
    return {
        "subject_id": w.subject_id, "hadm_id": w.hadm_id, "stay_id": w.stay_id, "index": w.index,
        "start": _timestamp(w.start), "at": _timestamp(w.at),
    }


def _patient(record: dict) -> CohortPatient:
    _require_keys(record, _PATIENT_KEYS, "patient")
    return CohortPatient(
        subject_id=_integer(record["subject_id"], "subject_id"),
        hadm_id=_integer(record["hadm_id"], "hadm_id"),
        stay_id=_integer(record["stay_id"], "stay_id"),
        ed_stay_id=_integer(record["ed_stay_id"], "ed_stay_id"),
        intime=_datetime(record["intime"]),
        outtime=_datetime(record["outtime"]),
    )


def _window(record: dict) -> WindowSpec:
    _require_keys(record, _WINDOW_KEYS, "window")
    return WindowSpec(
        subject_id=_integer(record["subject_id"], "subject_id"),
        hadm_id=_integer(record["hadm_id"], "hadm_id"),
        stay_id=_integer(record["stay_id"], "stay_id"),
        index=_integer(record["index"], "index"),
        start=_datetime(record["start"]),
        at=_datetime(record["at"]),
    )


def _require_keys(record, keys: frozenset[str], where: str) -> None:
    if not isinstance(record, dict) or set(record) != keys:
        found = sorted(record) if isinstance(record, dict) else type(record).__name__
        raise ManifestError(f"{where}: keys {found}, expected {sorted(keys)}")


def _integer(value, where: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ManifestError(f"{where}: integer required")
    return value


def _datetime(value) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ManifestError(f"timestamp {value!r} not ISO 8601") from None

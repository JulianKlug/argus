"""Cohort construction and verification: eligibility ─► exposure exclusion ─► draw ─► schedule ─► manifests."""

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pandas as pd

from argus.cohort.config import CohortConfig
from argus.cohort.eligibility import EligibilityReport, assess_eligibility
from argus.cohort.errors import LockMismatchError, ManifestError, UnverifiedExposureError
from argus.cohort.lock import LOCK_PATH, manifest_item, parse_lock
from argus.cohort.manifest import CohortManifest, CohortPatient, CohortRole, load_manifest
from argus.cohort.sampling import draw
from argus.cohort.schedule import schedule_windows
from argus.cohort.source import CohortSource
from argus.exposure import ExposureFile, ExposureSource, read_exposure

MANIFEST_NAMES = {CohortRole.DEVELOPMENT: "development.json", CohortRole.VALIDATION: "validation.json"}
PROVENANCE_NAME = "provenance.json"  # scripts/reconstruct_exposure.py: {source: {"sha256": <verified file>, ...}}


def exclusion_digest(exclusion_files: tuple[Path, ...]) -> str:
    """SHA256 over the sorted SHA256s of the exposure files' bytes: order of the argument list is irrelevant."""
    digests = sorted(hashlib.sha256(path.read_bytes()).hexdigest() for path in exclusion_files)
    return hashlib.sha256(json.dumps(digests).encode()).hexdigest()


def verify_exposures(
    store_dir: Path, files: dict[ExposureSource, Path], reconstructed: frozenset[ExposureSource], provenance: Path,
) -> None:
    """Every file declares the source it is registered under; every reconstructed source is byte-identical to the
    file whose completeness (original export ⊆ reconstruction) scripts/reconstruct_exposure.py verified.

    Catches an empty, truncated or swapped file that parses cleanly (acceptance 12).
    """
    accepted = CohortSource(store_dir).compatible_digests()
    for source, path in files.items():
        if read_exposure(path, accepted).source is not source:
            raise UnverifiedExposureError(f"{path.name}: declares another source than {source.value}")

    if not provenance.is_file():
        raise UnverifiedExposureError(f"{provenance} absent: mandatory exposures unverified")
    recorded = json.loads(provenance.read_text())
    for source in sorted(reconstructed, key=lambda s: s.value):
        digest = hashlib.sha256(files[source].read_bytes()).hexdigest()
        if recorded.get(source.value, {}).get("sha256") != digest:
            raise UnverifiedExposureError(f"{files[source].name}: not the file verified by the reconstruction")


def read_exclusions(store_dir: Path, exclusion_files: tuple[Path, ...]) -> tuple[ExposureFile, ...]:
    accepted = CohortSource(store_dir).compatible_digests()
    return tuple(read_exposure(path, accepted) for path in exclusion_files)


def select_cohorts(
    store_dir: Path, config: CohortConfig, exclusion_files: tuple[Path, ...],
    eligibility: EligibilityReport | None = None,
) -> tuple[CohortManifest, CohortManifest]:
    """(development, validation); `eligibility` reuses an assessment of the same store and config."""
    report = eligibility or assess_eligibility(store_dir, config)
    exposures = read_exclusions(store_dir, exclusion_files)
    excluded = frozenset(s for exposure in exposures for s in exposure.subject_ids)

    by_subject = {p.subject_id: p for p in report.patients}
    validation_ids, development_ids = draw(frozenset(by_subject), excluded, config)

    def manifest(role: CohortRole, ids: tuple[int, ...]) -> CohortManifest:
        patients = tuple(by_subject[s] for s in sorted(ids))
        return CohortManifest(
            role=role,
            seed=config.seed,
            patients=patients,
            windows=tuple(w for p in patients for w in schedule_windows(p, config.window_duration)),
            store_manifest_sha256=report.store_manifest_sha256,
            config_digest=config.digest(),
            exclusion_digest=exclusion_digest(exclusion_files),
        )

    return manifest(CohortRole.DEVELOPMENT, development_ids), manifest(CohortRole.VALIDATION, validation_ids)


def validate_manifest(manifest: CohortManifest, store_dir: Path, window_duration: timedelta) -> None:
    """Structural check from encounter metadata only (no clinical record): schedule, identity, D1 constraints."""
    check_schedule(manifest, window_duration)

    source = CohortSource(store_dir)
    source.require_compatible(manifest.store_manifest_sha256)
    frames = source.frames()
    icustays = frames["icustays"].set_index("stay_id")
    edstays = frames["edstays"].set_index("stay_id")
    admissions = frames["admissions"].set_index("hadm_id")

    for position, patient in enumerate(manifest.patients):
        _check_patient(position, patient, icustays, edstays)
    for position, window in enumerate(manifest.windows):
        admission = admissions.loc[window.hadm_id]
        stay = icustays.loc[window.stay_id]
        at = pd.Timestamp(window.at)
        if not (stay["intime"] <= at < stay["outtime"] and admission["admittime"] <= at < admission["dischtime"]):
            raise ManifestError(f"window at position {position}: `at` outside ICU stay or admission")


def check_schedule(manifest: CohortManifest, window_duration: timedelta) -> None:
    """One patient per subject; windows exactly the schedule of each index stay, in patient order."""
    subjects = [p.subject_id for p in manifest.patients]
    if len(set(subjects)) != len(subjects) or subjects != sorted(subjects):
        raise ManifestError("patients must be unique and sorted by subject_id")

    expected = tuple(w for p in manifest.patients for w in schedule_windows(p, window_duration))
    if manifest.windows != expected:
        raise ManifestError("window schedule differs from the index stays")


def development_subjects(cohort_dir: Path, store_dir: Path, lock: Path = LOCK_PATH) -> frozenset[int]:
    """Subjects of the development manifest; the only real subjects patient-level runs may use after D6.

    The manifest must be the locked one (amendments applied) and belong to a compatible store: a stale or foreign
    file could otherwise route validation subjects into tests or measurements.
    """
    manifest = load_manifest(cohort_dir / MANIFEST_NAMES[CohortRole.DEVELOPMENT])
    if manifest.role is not CohortRole.DEVELOPMENT:
        raise ManifestError("development manifest holds another role")

    if not lock.is_file():
        raise LockMismatchError(f"{lock} absent: development subjects come from the locked draw only")
    item = manifest_item(CohortRole.DEVELOPMENT)
    locked = parse_lock(lock.read_text())
    if item not in locked.items or locked.effective(item) != manifest.digest():
        raise LockMismatchError(f"development manifest differs from {lock}")

    CohortSource(store_dir).require_compatible(manifest.store_manifest_sha256)
    return manifest.subject_ids()


def _check_patient(position: int, patient: CohortPatient, icustays: pd.DataFrame, edstays: pd.DataFrame) -> None:
    """Index stay and ED encounter still match the store, and the transfer is direct; errors name no identifier."""
    if patient.stay_id not in icustays.index or patient.ed_stay_id not in edstays.index:
        raise ManifestError(f"patient at position {position}: stay not in store")

    stay = icustays.loc[patient.stay_id]
    ed = edstays.loc[patient.ed_stay_id]
    same_stay = (stay["subject_id"], stay["hadm_id"], stay["intime"], stay["outtime"]) == (
        patient.subject_id, patient.hadm_id, pd.Timestamp(patient.intime), pd.Timestamp(patient.outtime),
    )
    same_ed = (ed["subject_id"], ed["hadm_id"]) == (patient.subject_id, patient.hadm_id)
    if not (same_stay and same_ed and ed["outtime"] == stay["intime"]):
        raise ManifestError(f"patient at position {position}: index stay or ED encounter differs from the store")

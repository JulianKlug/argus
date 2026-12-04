"""Cohort construction and verification: eligibility ─► exposure exclusion ─► draw ─► schedule ─► manifests."""

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pandas as pd

from argus.cohort.config import CohortConfig
from argus.cohort.eligibility import EligibilityReport, assess_eligibility
from argus.cohort.errors import ManifestError
from argus.cohort.manifest import CohortManifest, CohortPatient, CohortRole, load_manifest
from argus.cohort.sampling import draw
from argus.cohort.schedule import schedule_windows
from argus.cohort.source import CohortSource
from argus.exposure import ExposureFile, read_exposure

MANIFEST_NAMES = {CohortRole.DEVELOPMENT: "development.json", CohortRole.VALIDATION: "validation.json"}


def exclusion_digest(exclusion_files: tuple[Path, ...]) -> str:
    """SHA256 over the sorted SHA256s of the exposure files' bytes: order of the argument list is irrelevant."""
    digests = sorted(hashlib.sha256(path.read_bytes()).hexdigest() for path in exclusion_files)
    return hashlib.sha256(json.dumps(digests).encode()).hexdigest()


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


def development_subjects(cohort_dir: Path) -> frozenset[int]:
    """Subjects of the development manifest; the only real subjects patient-level runs may use after D6."""
    manifest = load_manifest(cohort_dir / MANIFEST_NAMES[CohortRole.DEVELOPMENT])
    if manifest.role is not CohortRole.DEVELOPMENT:
        raise ManifestError("development manifest holds another role")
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

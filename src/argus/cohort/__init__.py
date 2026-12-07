"""D6 cohort selection and window scheduling (docs/spec_cohort.md).

Orchestration metadata only: nothing here enters agent prompts, tools or case state.
"""

from argus.cohort.config import CohortConfig, IndexStay, load_config
from argus.cohort.eligibility import EligibilityReport, assess_eligibility
from argus.cohort.errors import (
    AttestationError, CohortConfigError, CohortError, IncompatibleStoreError, InsufficientEligibleError,
    LockMismatchError, ManifestError, MissingEdTablesError, OutputPathError, UnverifiedExposureError,
)
from argus.cohort.manifest import CohortManifest, CohortPatient, CohortRole, WindowSpec, load_manifest
from argus.cohort.schedule import schedule_windows
from argus.cohort.selection import development_subjects, select_cohorts, validate_manifest

__all__ = [
    "AttestationError",
    "CohortConfig",
    "CohortConfigError",
    "CohortError",
    "CohortManifest",
    "CohortPatient",
    "CohortRole",
    "EligibilityReport",
    "IncompatibleStoreError",
    "IndexStay",
    "InsufficientEligibleError",
    "LockMismatchError",
    "ManifestError",
    "MissingEdTablesError",
    "OutputPathError",
    "UnverifiedExposureError",
    "WindowSpec",
    "assess_eligibility",
    "development_subjects",
    "load_config",
    "load_manifest",
    "schedule_windows",
    "select_cohorts",
    "validate_manifest",
]

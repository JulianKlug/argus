"""Cohort errors: every failure is explicit, never a smaller or silently relaxed cohort."""


class CohortError(Exception):
    """Base for every cohort failure."""


class CohortConfigError(CohortError):
    """config/cohort.toml invalid, or a primary-study requirement disabled."""


class MissingEdTablesError(CohortError):
    """ED tables needed for eligibility absent from the store."""


class IncompatibleStoreError(CohortError):
    """Store manifest neither current nor a derived compatible predecessor, or cohort sources changed."""


class InsufficientEligibleError(CohortError):
    """Fewer eligible subjects than the configured cohort sizes."""


class ManifestError(CohortError):
    """Cohort manifest malformed or structurally invalid."""


class LockMismatchError(CohortError):
    """Inputs or output differ from docs/cohort_lock.md without a matching amendment row."""


class OutputPathError(CohortError):
    """Restricted output inside the repository, or an existing file without explicit overwrite."""


class AttestationError(CohortError):
    """Draw requested without the manual-inspection attestation."""


class UnverifiedExposureError(CohortError):
    """Mandatory exposure file mislabelled, or not the file whose reconstruction completeness was verified."""

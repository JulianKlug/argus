"""Load and validate config/cohort.toml. Strict: unknown keys, bad values or disabled ED requirements raise."""

import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass
from datetime import timedelta
from enum import Enum
from pathlib import Path

from argus.cohort.errors import CohortConfigError

DEFAULT_CONFIG = Path(__file__).resolve().parents[3] / "config" / "cohort.toml"
VALIDATION_SIZE = 50  # fixed by the study design (V1-V4)

_TOP_KEYS = {"cohort", "eligibility"}
_COHORT_KEYS = {
    "seed", "validation_size", "development_size", "min_age", "min_icu_hours", "window_hours", "index_stay",
}
_ELIGIBILITY_KEYS = {"ed"}
_ED_KEYS = {"required", "require_chief_complaint", "require_departure_before_icu", "require_direct_icu_admission"}


class IndexStay(Enum):
    FIRST_ELIGIBLE = "first_eligible"  # earliest eligible ICU stay per subject, by (intime, stay_id)


@dataclass(frozen=True)
class CohortConfig:
    seed: int
    validation_size: int
    development_size: int
    min_age: int
    min_icu_duration: timedelta
    window_duration: timedelta
    index_stay: IndexStay

    def digest(self) -> str:
        """SHA256 of the canonical JSON form; recorded in manifests and the cohort lock."""
        canonical = json.dumps(asdict(self), sort_keys=True, default=_canonical, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


def load_config(path: Path | None = None) -> CohortConfig:
    try:
        raw = tomllib.loads((path or DEFAULT_CONFIG).read_text())
    except tomllib.TOMLDecodeError as e:
        raise CohortConfigError(f"cohort config: {e}") from None
    return parse_config(raw)


def parse_config(raw: dict) -> CohortConfig:
    _reject_unknown(raw, _TOP_KEYS, "cohort config")
    cohort = _table(raw, "cohort", "cohort")
    eligibility = _table(raw, "eligibility", "eligibility")
    _reject_unknown(cohort, _COHORT_KEYS, "cohort")
    _reject_unknown(eligibility, _ELIGIBILITY_KEYS, "eligibility")
    ed = _table(eligibility, "ed", "eligibility.ed")
    _reject_unknown(ed, _ED_KEYS, "eligibility.ed")

    # Primary study: ED requirements cannot be disabled without a documented protocol revision.
    for key in sorted(_ED_KEYS):
        if ed.get(key) is not True:
            raise CohortConfigError(f"eligibility.ed.{key} must be true (protocol revision required to change)")

    validation_size = _positive(cohort.get("validation_size"), "cohort.validation_size")
    if validation_size != VALIDATION_SIZE:
        raise CohortConfigError(f"cohort.validation_size must be {VALIDATION_SIZE} (study design)")

    seed = cohort.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise CohortConfigError("cohort.seed must be an integer")

    return CohortConfig(
        seed=seed,
        validation_size=validation_size,
        development_size=_positive(cohort.get("development_size"), "cohort.development_size"),
        min_age=_positive(cohort.get("min_age"), "cohort.min_age"),
        min_icu_duration=timedelta(hours=_positive(cohort.get("min_icu_hours"), "cohort.min_icu_hours")),
        window_duration=timedelta(hours=_positive(cohort.get("window_hours"), "cohort.window_hours")),
        index_stay=_enum(IndexStay, cohort.get("index_stay"), "cohort.index_stay"),
    )


# ── validation helpers ────────────────────────────────────────────────────


def _table(raw: dict, key: str, where: str) -> dict:
    value = raw.get(key)
    if not isinstance(value, dict):
        raise CohortConfigError(f"[{where}] table required")
    return value


def _enum(kind: type[Enum], value, where: str):
    try:
        return kind(value)
    except ValueError:
        raise CohortConfigError(f"{where}: unknown value {value!r}") from None


def _positive(value, where: str) -> int:
    # bool is an int subclass: `true` must not pass as 1.
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise CohortConfigError(f"{where} must be a positive integer")
    return value


def _reject_unknown(entry: dict, allowed: set[str], where: str) -> None:
    """A typo must not silently fall back to a default."""
    unknown = set(entry) - allowed
    if unknown:
        raise CohortConfigError(f"{where}: unknown keys {sorted(unknown)}")


def _canonical(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, timedelta):
        return value.total_seconds()
    raise TypeError(type(value).__name__)

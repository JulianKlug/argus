"""Seeded subject-level draw (spec_cohort.md, "Sampling procedure").

    eligible frame (sorted subject_id)
        ├── minus exposed ──► Random(seed).sample(·, 50) ──────────────► validation
        └── minus validation ──► one shuffle, independent stream ──► prefix ► development

Validation depends only on seed, frame and exclusions; changing `development_size` only extends or shortens
the development prefix.
"""

import random

from argus.cohort.config import CohortConfig
from argus.cohort.errors import InsufficientEligibleError

DEVELOPMENT_STREAM = "development"  # string seed: independent of the validation stream, stable across runs


def draw(
    frame: frozenset[int], excluded: frozenset[int], config: CohortConfig,
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """(validation, development) subject ids; validation in draw order, development in permutation order."""
    candidates = sorted(frame - excluded)
    if len(candidates) < config.validation_size:
        raise InsufficientEligibleError(
            f"{len(candidates)} unexposed eligible subjects, validation needs {config.validation_size}",
        )
    validation = tuple(random.Random(config.seed).sample(candidates, config.validation_size))

    # Exposed subjects may serve development, never validation.
    remaining = sorted(frame - set(validation))
    random.Random(f"{config.seed}:{DEVELOPMENT_STREAM}").shuffle(remaining)
    if len(remaining) < config.development_size:
        raise InsufficientEligibleError(
            f"{len(remaining)} eligible subjects left, development needs {config.development_size}",
        )
    return validation, tuple(remaining[: config.development_size])

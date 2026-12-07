"""Rebuild every historical real-data candidate pool before the D6 draw (spec_cohort.md, "Historical exposures").

    store metadata (icu/icustays, ed/edstays) ─► frozen historical samplers ─► candidate subjects
        ∪ original export ─► <out>/{d5,d10,test}_subjects.json + provenance.json (no identifiers)

The exported lists of D5/D10 omit heavy-pool candidates; real-data tests exported nothing. Samplers below are
frozen copies of the code that ran (identical across revisions 1026ff9..e205e3c of measure_rendering.py and
bac5908..e6c61a0 of the tests): no get_window call, no clinical record read. Completeness: every originally
exported subject must be reproduced, else nothing is written.

Usage:
    ARGUS_STORE_DIR=<store> uv run python scripts/reconstruct_exposure.py \\
        --d5-original <restricted>/d5_measurement_subjects.json \\
        --d10-original <restricted>/exposure/d10_subjects.json --out <restricted>/exclusions
"""

import argparse
import hashlib
import json
import os
import random
import sys
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pandas as pd

from argus.cohort.selection import PROVENANCE_NAME
from argus.cohort.source import CohortSource
from argus.cohort.storage import Overwrite, restricted_dir, write_restricted
from argus.data.encounters import select_admission_ed
from argus.exposure import ExposureFile, ExposureSource, read_exposure

STORE_ENV = "ARGUS_STORE_DIR"

# measure_rendering.py (D5 2026-11-16, D10 2026-12-03): random pool seed, heavy pool seed + 1.
RENDERING_SEED = 20261116
RENDERING_RANDOM_CANDIDATES = 300  # max(RANDOM_CANDIDATES, --random 200)
RENDERING_HEAVY_CANDIDATES = 2000
D5_MANIFEST = "bef00cf1f4256863abd8bb9a68c1a61ba49d3904edbbe6f5eb73719eca0593bb"  # docs/rendering_budget.md
D10_MANIFEST = "4c7b28fd0df9e62f91ecd6a51befdfd0ad1edbfc904ff73b905b02530a3fb52f"
RENDERING_REVISIONS = "1026ff9..e205e3c"

# Real-data tests: test_engine_real (SEED, SEED + 1), test_window_real (SEED + 2), test_rendering_real.
ENGINE_SEED = 20261023
ENGINE_SAMPLE = 200
MONOTONIC_SUBJECTS = 50
MONOTONIC_STEPS = 5
WARMUP_CALLS = 5
RENDERING_TEST_SEED = 20261117
RENDERING_TEST_WINDOWS = 20
TEST_REVISIONS = "bac5908..e6c61a0 (tests/data), 1026ff9..06c9a08 (tests/rendering)"
# Rejected draws (ambiguous encounter) cannot be known without get_window: draw twice the target so the pool is a
# superset (the engine test asserted <= 5% rejections).
OVERDRAW = 2

OUTPUT_NAMES = {
    ExposureSource.D5: "d5_subjects.json",
    ExposureSource.D10: "d10_subjects.json",
    ExposureSource.TESTS: "test_subjects.json",
}


@dataclass(frozen=True)
class Reconstruction:
    exposure: ExposureFile
    original: int  # subjects in the original export
    reconstructed: int  # subjects in the rebuilt candidate pool
    provenance: dict


# ── frozen historical samplers ────────────────────────────────────────────


def icu_stays(store: Path) -> list[tuple]:
    """(subject_id, hadm_id, intime, outtime) of every ICU stay, in stay_id order, outtime > intime."""
    return duckdb.sql(
        f"SELECT subject_id, hadm_id, intime, outtime FROM '{store}/icu/icustays.parquet' "
        f"WHERE outtime > intime ORDER BY stay_id"
    ).fetchall()


def ed_linked(store: Path, rows: list[tuple]) -> list[tuple]:
    """measure_rendering.stays(Sampling.ED_LINKED): stays with a qualifying ED encounter (shared D1/D6 rule)."""
    edstays = duckdb.sql(f"SELECT subject_id, hadm_id, stay_id, intime, outtime FROM '{store}/ed/edstays.parquet'").df()
    by_hadm = {hadm: group for hadm, group in edstays.dropna(subset=["hadm_id"]).groupby("hadm_id")}
    return [
        (s, h, i, o) for s, h, i, o in rows
        if h in by_hadm and select_admission_ed(by_hadm[h], s, h, pd.Timestamp(i)) is not None
    ]


def rendering_pool(rows: list[tuple], seed: int, n: int) -> set[int]:
    """measure_rendering.candidates(): rng.choice of a stay, then rng.random() for the instant."""
    rng, subjects = random.Random(seed), set()
    for _ in range(n):
        subject, _, _, _ = rng.choice(rows)
        rng.random()
        subjects.add(subject)
    return subjects


def warmed_sample(rows: list[tuple], seed: int, draws: int, randoms: int) -> set[int]:
    """test_engine_real / test_window_real fixtures: rng.sample warm-up, then choice + `randoms` per draw."""
    rng = random.Random(seed)
    subjects = {row[0] for row in rng.sample(rows, WARMUP_CALLS)}
    return subjects | _draws(rng, rows, draws, randoms)


def _draws(rng: random.Random, rows: list[tuple], draws: int, randoms: int) -> set[int]:
    subjects = set()
    for _ in range(draws):
        subjects.add(rng.choice(rows)[0])
        for _ in range(randoms):
            rng.random()
    return subjects


def test_pool(rows: list[tuple]) -> set[int]:
    """Union of every seeded real-data test sample, each overdrawn."""
    engine = warmed_sample(rows, ENGINE_SEED, OVERDRAW * ENGINE_SAMPLE, 1)
    monotonic = _draws(random.Random(ENGINE_SEED + 1), rows, OVERDRAW * MONOTONIC_SUBJECTS, MONOTONIC_STEPS)
    window = warmed_sample(rows, ENGINE_SEED + 2, OVERDRAW * ENGINE_SAMPLE, 1)
    rendering = _draws(random.Random(RENDERING_TEST_SEED), rows, OVERDRAW * RENDERING_TEST_WINDOWS, 1)
    return engine | monotonic | window | rendering


# ── reconstruction ────────────────────────────────────────────────────────


def reconstruct_rendering(
    source: ExposureSource, rows: list[tuple], original: ExposureFile, manifest: str,
) -> Reconstruction:
    pool = rendering_pool(rows, RENDERING_SEED, RENDERING_RANDOM_CANDIDATES)
    pool |= rendering_pool(rows, RENDERING_SEED + 1, RENDERING_HEAVY_CANDIDATES)
    missing = set(original.subject_ids) - pool
    if missing:
        raise SystemExit(f"{source.value}: {len(missing)} exported subjects not reproduced; nothing written")

    exposure = ExposureFile(source, original.seed, original.config_digest, manifest,
                            tuple(sorted(pool | set(original.subject_ids))))
    provenance = {
        "revisions": RENDERING_REVISIONS, "seed": RENDERING_SEED,
        "parameters": {"random_candidates": RENDERING_RANDOM_CANDIDATES, "heavy_candidates": RENDERING_HEAVY_CANDIDATES,
                       "heavy_seed": RENDERING_SEED + 1, "ed_linked_only": source is ExposureSource.D10},
        "store_manifest_sha256": manifest,
    }
    return Reconstruction(exposure, len(set(original.subject_ids)), len(pool), provenance)


def reconstruct_tests(rows: list[tuple], manifest: str) -> Reconstruction:
    pool = test_pool(rows)
    provenance = {
        "revisions": TEST_REVISIONS, "seed": None,
        "parameters": {"engine_seed": ENGINE_SEED, "engine_sample": ENGINE_SAMPLE, "monotonic": MONOTONIC_SUBJECTS,
                       "window_seed": ENGINE_SEED + 2, "rendering_seed": RENDERING_TEST_SEED,
                       "rendering_windows": RENDERING_TEST_WINDOWS, "overdraw": OVERDRAW},
        "store_manifest_sha256": manifest,
        "note": "historical test-store digests unrecorded; icu/icustays checksum identical in every compatible store",
    }
    return Reconstruction(ExposureFile(ExposureSource.TESTS, None, None, manifest, tuple(sorted(pool))), 0, len(pool),
                          provenance)


def read_legacy_d5(path: Path) -> ExposureFile:
    """Pre-D10 D5 export {seed, config_digest, subject_ids}: the only place the legacy format is accepted."""
    record = json.loads(path.read_text())
    if set(record) != {"seed", "config_digest", "subject_ids"}:
        raise SystemExit(f"{path}: not a legacy D5 export")
    return ExposureFile(ExposureSource.D5, record["seed"], record["config_digest"], D5_MANIFEST,
                        tuple(record["subject_ids"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--d5-original", type=Path, required=True)
    parser.add_argument("--d10-original", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="restricted exclusions directory")
    args = parser.parse_args()

    store = os.environ.get(STORE_ENV)
    if not store:
        sys.exit(f"{STORE_ENV} unset")

    store = Path(store)
    source = CohortSource(store)
    for manifest in (D5_MANIFEST, D10_MANIFEST):
        source.require_compatible(manifest)  # cohort-defining sources unchanged since the run

    out = restricted_dir(args.out)
    targets = [out / name for name in OUTPUT_NAMES.values()] + [out / PROVENANCE_NAME]
    existing = [path.name for path in targets if path.exists()]
    if existing:
        sys.exit(f"refusing to overwrite {existing}")

    rows = icu_stays(store)
    d10_original = read_exposure(args.d10_original, source.compatible_digests())
    results = [
        reconstruct_rendering(ExposureSource.D5, rows, read_legacy_d5(args.d5_original), D5_MANIFEST),
        reconstruct_rendering(ExposureSource.D10, ed_linked(store, rows), d10_original, D10_MANIFEST),
        reconstruct_tests(rows, source.manifest_digest()),
    ]

    provenance = {}
    for result in results:
        name = result.exposure.source.value
        path = out / OUTPUT_NAMES[result.exposure.source]
        result.exposure.write(path)
        provenance[name] = result.provenance | {
            "original_subjects": result.original, "reconstructed_subjects": result.reconstructed,
            "written_subjects": len(result.exposure.subject_ids),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),  # binds the verified file (build_cohort.py)
        }
        print(f"{name}: original {result.original}, reconstructed {result.reconstructed}, "
              f"written {len(result.exposure.subject_ids)}", file=sys.stderr)
    write_restricted(out / PROVENANCE_NAME, json.dumps(provenance, indent=1, sort_keys=True).encode(), Overwrite.REFUSE)


if __name__ == "__main__":
    main()

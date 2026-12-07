"""D6 cohort build (docs/spec_cohort.md): eligibility, workload check, exposure exclusion, seeded draw, schedule.

    store ─► eligibility + workload ─► eligibility_report.json, docs/cohort_report.md      (--coverage-only stops)
          ─► exposures (D5, D10, TESTS [, DEVELOPMENT]), verified by provenance.json, + attestation
          ─► draw ─► schedule ─► validate
          ─► docs/cohort_lock.md check ─► development.json, validation.json, cohort_report.json

Patient-level files go to --out (outside the repository, 0700/0600); the console and docs get aggregates only.
No model endpoint, GPU, tokenizer or network.

Usage:
    ARGUS_STORE_DIR=<store> uv run python scripts/build_cohort.py --config config/cohort.toml \\
        --coverage-only --out <restricted>/cohort
    ARGUS_STORE_DIR=<store> uv run python scripts/build_cohort.py --config config/cohort.toml \\
        --exclusions <restricted>/exposure --attestation <statement.txt> --out <restricted>/cohort
"""

import argparse
import hashlib
import json
import os
import sys
from datetime import date
from pathlib import Path

from argus.cohort import (
    AttestationError, CohortError, CohortRole, assess_eligibility, load_config, select_cohorts, validate_manifest,
)
from argus.cohort.eligibility import EligibilityReport
from argus.cohort.lock import LockState, check_lock, manifest_item, render_lock
from argus.cohort.report import (
    MIN_CELL, cell, cohort_markdown, cohort_summary, eligibility_markdown, eligibility_summary, reproducibility,
)
from argus.cohort.selection import MANIFEST_NAMES, PROVENANCE_NAME, read_exclusions, verify_exposures
from argus.cohort.storage import Overwrite, restricted_dir, write_restricted
from argus.exposure import ExposureError, ExposureSource

STORE_ENV = "ARGUS_STORE_DIR"
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "config" / "cohort.toml"
DEFAULT_LOCK = REPO_ROOT / "docs" / "cohort_lock.md"
DEFAULT_REPORT = REPO_ROOT / "docs" / "cohort_report.md"

ELIGIBILITY_REPORT = "eligibility_report.json"
COHORT_REPORT = "cohort_report.json"
MANDATORY_EXPOSURES = {
    ExposureSource.D5: "d5_subjects.json",
    ExposureSource.D10: "d10_subjects.json",
    ExposureSource.TESTS: "test_subjects.json",
}
OPTIONAL_EXPOSURES = {ExposureSource.DEVELOPMENT: "development_exposure.json"}
PROTOCOL_DEVIATIONS = 0  # post-lock contamination is recorded by amendment, never at the draw


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--out", type=Path, required=True, help="restricted output directory, outside the repo")
    parser.add_argument("--coverage-only", action="store_true", help="eligibility and workload, no draw")
    parser.add_argument("--exclusions", type=Path, help="directory of exposure files")
    parser.add_argument("--attestation", type=Path, help="manual-inspection attestation statement (text)")
    parser.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="disclosure-safe markdown report")
    parser.add_argument("--overwrite", action="store_true", help="replace existing restricted files")
    args = parser.parse_args()

    store = os.environ.get(STORE_ENV)
    if not store:
        sys.exit(f"{STORE_ENV} unset")

    try:
        run(Path(store), args)
    except (CohortError, ExposureError) as e:
        sys.exit(f"{type(e).__name__}: {e}")


def run(store: Path, args: argparse.Namespace) -> None:
    overwrite = Overwrite.REPLACE if args.overwrite else Overwrite.REFUSE
    out = restricted_dir(args.out)
    config = load_config(args.config)

    eligibility = assess_eligibility(store, config)
    write_restricted(out / ELIGIBILITY_REPORT, _json(eligibility_summary(eligibility)), overwrite)
    _print_eligibility(eligibility)
    if args.coverage_only:
        args.report.write_text("\n".join(_header() + eligibility_markdown(eligibility)))
        print(f"-> {args.report}", file=sys.stderr)
        return

    exclusions = _exclusion_files(args.exclusions)
    verify_exposures(store, exclusions, frozenset(MANDATORY_EXPOSURES), args.exclusions / PROVENANCE_NAME)
    attestation = _attestation(args.attestation)
    development, validation = select_cohorts(store, config, tuple(exclusions.values()), eligibility)
    for manifest in (development, validation):
        validate_manifest(manifest, store, config.window_duration)

    items = _lock_items(config.digest(), eligibility.store_manifest_sha256, exclusions, development, validation)
    state = check_lock(args.lock, items)

    for manifest in (development, validation):
        write_restricted(out / MANIFEST_NAMES[manifest.role], manifest.canonical(), overwrite)

    excluded = {s for e in read_exclusions(store, tuple(exclusions.values())) for s in e.subject_ids}
    frame = {p.subject_id for p in eligibility.patients}
    summary = {
        "date": date.today().isoformat(),
        "attestation": attestation,
        "protocol_deviations": PROTOCOL_DEVIATIONS,
        "exposed_eligible_excluded_from_validation": len(frame & excluded),
        "reproducibility": reproducibility(),
        "lock": items,
        "cohorts": [cohort_summary(m, eligibility.stays, config.window_duration) for m in (development, validation)],
    }
    write_restricted(out / COHORT_REPORT, _json(summary), overwrite)

    lines = _header() + eligibility_markdown(eligibility) + [
        "## Draw",
        "",
        f"Manual-inspection attestation: {attestation}",
        "",
        f"Eligible subjects excluded from validation by development exposure: {cell(len(frame & excluded))}. "
        f"Protocol deviations: {PROTOCOL_DEVIATIONS}.",
        "",
    ]
    for manifest in (development, validation):
        lines += cohort_markdown(manifest, eligibility.stays, config.window_duration)
    args.report.write_text("\n".join(lines))

    if state is LockState.ABSENT:
        args.lock.write_text(render_lock(items))
        print(f"lock written -> {args.lock} (commit it)", file=sys.stderr)
    for manifest in (development, validation):
        print(f"{manifest.role.value}: {len(manifest.patients)} patients, {len(manifest.windows)} windows, "
              f"digest {manifest.digest()}", file=sys.stderr)


# ── inputs ────────────────────────────────────────────────────────────────


def _exclusion_files(directory: Path | None) -> dict[ExposureSource, Path]:
    """Mandatory D5, D10, TESTS files; DEVELOPMENT when present. Absent mandatory file -> no draw."""
    if directory is None:
        raise CohortError("--exclusions required for a draw")

    files = {source: directory / name for source, name in MANDATORY_EXPOSURES.items()}
    missing = [path.name for path in files.values() if not path.is_file()]
    if missing:
        raise CohortError(f"mandatory exposure files missing: {missing}")

    for source, name in OPTIONAL_EXPOSURES.items():
        if (directory / name).is_file():
            files[source] = directory / name
    return files


def _attestation(path: Path | None) -> str:
    """Statement by the people with store access (spec "Manual-inspection attestation"); no draw without it."""
    if path is None or not path.is_file():
        raise AttestationError("--attestation statement required for a draw")
    text = " ".join(path.read_text().split())
    if not text:
        raise AttestationError("attestation statement empty")
    return text


def _lock_items(config_digest: str, store_digest: str, exclusions: dict, development, validation) -> dict[str, str]:
    items = {"config/cohort.toml": config_digest, "store manifest": store_digest}
    for source, path in exclusions.items():
        items[f"exposure {source.value}"] = hashlib.sha256(path.read_bytes()).hexdigest()
    items[manifest_item(CohortRole.DEVELOPMENT)] = development.digest()
    items[manifest_item(CohortRole.VALIDATION)] = validation.digest()
    return items


# ── output ────────────────────────────────────────────────────────────────


def _header() -> list[str]:
    return [
        "# Cohort report (D6)",
        "",
        f"Generated {date.today().isoformat()} by `scripts/build_cohort.py`. Aggregate counts only; counts below "
        f"{MIN_CELL} suppressed. No identifiers, individual timestamps or chief complaint text.",
        "",
    ]


def _print_eligibility(report: EligibilityReport) -> None:
    w = report.workload
    p99 = w.total_windows[max(w.total_windows)]
    print(f"eligible patients: {cell(len(report.patients))}; windows per patient median "
          f"{w.windows_per_patient[50]:.0f}; total windows (50 patients) p99 {p99:.0f}", file=sys.stderr)


def _json(record: dict) -> bytes:
    return json.dumps(record, indent=1, sort_keys=True, default=str).encode()


if __name__ == "__main__":
    main()

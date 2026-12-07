"""Disclosure-safe aggregates of eligibility and cohorts: counts below MIN_CELL suppressed, no identifiers,
no individual timestamps, no chief complaint text. Shared with scripts/measure_ed_coverage.py.
"""

import platform
import random
from datetime import timedelta

import numpy as np
import pandas as pd

from argus.cohort.eligibility import CRITERIA, OPTIONAL_ED, EligibilityReport
from argus.cohort.manifest import CohortManifest

MIN_CELL = 10  # disclosure control: smaller counts reported as "<10"
TOP_CATEGORIES = 12
HOUR = pd.Timedelta(hours=1)
AGE_GROUPS = ((18, 44), (45, 64), (65, 79), (80, 200))
ED_TO_ICU_BOUNDS = (pd.Timedelta(hours=1), pd.Timedelta(hours=6), pd.Timedelta(hours=24))

# GPU seconds per window by topology, slowest model column of docs/backends/gpu_budget.md ("Sequence cost per
# window"); revised by A7 measurements.
GPU_SECONDS_PER_WINDOW = {
    "single LLM": 61,
    "independent": 136,
    "sequential": 139,
    "collaborative": 232,
}
SECONDS_PER_HOUR = 3600


# ── formatting ────────────────────────────────────────────────────────────


def cell(count: int) -> str:
    return f"<{MIN_CELL}" if 0 < count < MIN_CELL else f"{count:,}"


def share(count: int, total: int) -> str:
    if total == 0:
        return "n/a"
    if 0 < count < MIN_CELL:
        return f"<{MIN_CELL}"
    return f"{count:,} ({100 * count / total:.1f}%)"


def quantiles(values: pd.Series, unit: pd.Timedelta | None = None) -> str:
    """'median [IQR]' over at least MIN_CELL values."""
    values = values.dropna()
    if len(values) < MIN_CELL:
        return f"n<{MIN_CELL}"
    if unit is not None:
        values = values / unit
    q1, median, q3 = np.percentile(values.astype(float), [25, 50, 75])
    return f"{median:.1f} [{q1:.1f}-{q3:.1f}] (n={len(values):,})"


def table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def categories(values: pd.Series) -> str:
    """Top categories, small cells merged into 'other', e.g. 'MICU 4,512; SICU 2,001; other 300'.

    The smallest published categories also join 'other' until it holds 0 or at least MIN_CELL: a small 'other'
    would follow from the total by subtraction ('M 43; other <10' of 50 reveals 7).
    """
    counts = values.fillna("missing").value_counts()  # descending
    shown = counts.head(TOP_CATEGORIES)
    shown = shown[shown >= MIN_CELL]
    rest = int(counts.sum() - shown.sum())
    while 0 < rest < MIN_CELL and len(shown):
        rest += int(shown.iloc[-1])
        shown = shown.iloc[:-1]

    parts = [f"{name} {count:,}" for name, count in shown.items()]
    return "; ".join(parts + ([f"other {cell(rest)}"] if rest else []))


def groups(counts: dict[str, int]) -> str:
    """Bins with complementary suppression, e.g. '18-44: <10; 45-64: ≥10; 65-79: 17; 80-: 16'.

    Small bins ('<10') and then the smallest published bins ('≥10') are hidden until the hidden total is 0 or at
    least MIN_CELL, so no small count follows from the total by subtraction.
    """
    hidden = {label for label, count in counts.items() if 0 < count < MIN_CELL}
    candidates = sorted((count, label) for label, count in counts.items() if label not in hidden and count > 0)
    while 0 < sum(counts[label] for label in hidden) < MIN_CELL and candidates:
        hidden.add(candidates.pop(0)[1])

    return "; ".join(
        f"{label}: {_hidden(count) if label in hidden else f'{count:,}'}" for label, count in counts.items()
    )


def _hidden(count: int) -> str:
    return f"<{MIN_CELL}" if count < MIN_CELL else f"≥{MIN_CELL}"


# ── eligibility ───────────────────────────────────────────────────────────


def eligibility_summary(report: EligibilityReport) -> dict:
    """Exact aggregates (restricted JSON) of attrition, coverage and workload."""
    stays = report.stays
    base = stays[stays["base"]]
    not_direct = base[base["qualifying"] & base["usable_complaint"] & ~base["direct"]]
    w = report.workload
    return {
        "store_manifest_sha256": report.store_manifest_sha256,
        "source_checksums": report.source_checksums,
        "attrition": [{"criterion": a.label, "stays": a.stays, "patients": a.patients} for a in report.attrition],
        "excluded_by_duration_only_patients": report.excluded_by_duration_only,
        "eligible_patients": len(report.patients),
        "base_coverage_patients": {
            column: int(base.loc[base[column], "subject_id"].nunique())
            for column in [c for c, _ in CRITERIA[-4:]] + list(OPTIONAL_ED)
        },
        "base_patients": int(base["subject_id"].nunique()),
        "not_direct_ed_to_icu_hours": _hours(not_direct["ed_to_icu"]),
        "workload": {
            "patients": w.patients,
            "windows_per_patient": {f"p{p}": v for p, v in w.windows_per_patient.items()},
            "windows_per_patient_max": w.windows_per_patient_max,
            "windows_per_patient_mean": w.windows_per_patient_mean,
            "total_windows_50": {f"p{p}": v for p, v in w.total_windows.items()},
            "largest_patient_share": {f"p{p}": v for p, v in w.largest_share.items()},
        },
    }


def eligibility_markdown(report: EligibilityReport) -> list[str]:
    stays = report.stays
    base = stays[stays["base"]]
    rows = [[a.label, cell(a.stays), cell(a.patients)] for a in report.attrition]
    lines = ["## Eligibility (sequential attrition)", ""] + table(["Criterion", "ICU stays", "Patients"], rows)
    lines += ["", f"Patients excluded solely by the minimum ICU duration: {cell(report.excluded_by_duration_only)}.", ""]
    lines += direct_admission_markdown(base)
    lines += workload_markdown(report)
    return lines


def direct_admission_markdown(base: pd.DataFrame) -> list[str]:
    """ED departure -> ICU admission among base-eligible stays with a qualifying, documented ED encounter."""
    documented = base[base["qualifying"] & base["usable_complaint"]]
    gap = documented["ed_to_icu"]
    rows = [["= 0 (direct)", share(int((gap == pd.Timedelta(0)).sum()), len(documented))]]
    rows += [[f"≤ {int(b / HOUR)} h", share(int((gap <= b).sum()), len(documented))] for b in ED_TO_ICU_BOUNDS]
    excluded = gap[gap > pd.Timedelta(0)]
    return [
        "## Direct ICU admission",
        "",
        "Base-eligible ICU stays with a qualifying ED encounter and usable chief complaint.",
        "",
        *table(["ED departure → ICU admission", "ICU stays"], rows),
        "",
        f"ED → ICU interval of the excluded (non-direct), h: {quantiles(excluded, HOUR)}.",
        "",
    ]


def workload_markdown(report: EligibilityReport) -> list[str]:
    w = report.workload
    per = w.windows_per_patient
    rows = [
        ["Eligible patients", cell(w.patients)],
        ["Windows per patient, median / p75 / p95 / p99 / max",
         " / ".join(f"{per[p]:.0f}" for p in sorted(per)) + f" / {w.windows_per_patient_max}"],
        ["Windows per patient, mean", f"{w.windows_per_patient_mean:.1f}"],
        ["Total windows, 50 random patients, p50 / p95 / p99",
         " / ".join(f"{v:.0f}" for v in w.total_windows.values())],
        ["Largest patient's share of windows, p50 / p95",
         " / ".join(f"{100 * v:.0f}%" for v in w.largest_share.values())],
    ]
    p99 = w.total_windows[max(w.total_windows)]
    gpu = [[topology, f"{p99 * seconds / SECONDS_PER_HOUR:.0f}"] for topology, seconds in GPU_SECONDS_PER_WINDOW.items()]
    return [
        "## Workload before the draw",
        "",
        "Eligible frame before exposure exclusions; no window cap exists, so the check precedes sampling.",
        "",
        *table(["Measure", "Value"], rows),
        "",
        "GPU hours per V2 arm at the p99 total (`docs/backends/gpu_budget.md`, slowest model column):",
        "",
        *table(["Topology", "GPU-h"], gpu),
        "",
    ]


# ── cohorts ───────────────────────────────────────────────────────────────


def cohort_summary(manifest: CohortManifest, stays: pd.DataFrame, window_duration: timedelta) -> dict:
    """Exact aggregates of one cohort (restricted JSON)."""
    index = stays.set_index("stay_id").loc[[p.stay_id for p in manifest.patients]]
    windows = pd.Series([w.duration for w in manifest.windows])
    per_patient = pd.Series([w.subject_id for w in manifest.windows]).value_counts()
    return {
        "role": manifest.role.value,
        "digest": manifest.digest(),
        "patients": len(manifest.patients),
        "admissions": len({p.hadm_id for p in manifest.patients}),
        "index_stays": len({p.stay_id for p in manifest.patients}),
        "windows": len(manifest.windows),
        "partial_windows": int((windows < window_duration).sum()),
        "observation_hours": float(windows.sum() / HOUR) if len(windows) else 0.0,
        "windows_per_patient": _describe(per_patient),
        "icu_hours": _describe((index["outtime"] - index["intime"]) / HOUR),
        "ed_hours": _describe(index["ed_los"] / HOUR),
        "age": _describe(index["age"]),
        "gpu_hours": {t: len(manifest.windows) * s / SECONDS_PER_HOUR for t, s in GPU_SECONDS_PER_WINDOW.items()},
    }


def cohort_markdown(manifest: CohortManifest, stays: pd.DataFrame, window_duration: timedelta) -> list[str]:
    index = stays.set_index("stay_id").loc[[p.stay_id for p in manifest.patients]]
    summary = cohort_summary(manifest, stays, window_duration)
    windows = summary["windows"]
    icu = summary["icu_hours"]
    rows = [
        ["Patients / admissions / index stays",
         f"{cell(summary['patients'])} / {cell(summary['admissions'])} / {cell(summary['index_stays'])}"],
        ["ICU type", categories(index["first_careunit"])],
        ["Age, y", quantiles(index["age"])],
        ["Age groups", groups({f"{lo}-{hi if hi < 200 else ''}": int(index["age"].between(lo, hi).sum())
                               for lo, hi in AGE_GROUPS})],
        ["Sex", categories(index["gender"])],
        ["Care era (D1 care_years)", categories(index["care_era"])],
        ["Admission type", categories(index["admission_type"])],
        ["Hospital mortality (aggregate)", share(int((index["hospital_expire_flag"] == 1).sum()), len(index))],
        ["ED duration, h", quantiles(index["ed_los"], HOUR)],
        ["ICU duration, h (median [IQR]; min-max)",
         f"{quantiles(index['outtime'] - index['intime'], HOUR)}; {icu['min']:.0f}-{icu['max']:.0f}"],
        ["Windows (total)", f"{windows:,}"],
        ["Windows per patient (median [IQR])", quantiles(pd.Series([w.subject_id for w in manifest.windows])
                                                         .value_counts())],
        ["Partial windows", share(summary["partial_windows"], windows)],
        ["Observation time, h", f"{summary['observation_hours']:,.0f}"],
        *[[f"GPU-h, {t}", f"{h:.0f}"] for t, h in summary["gpu_hours"].items()],
    ]
    return [f"## {manifest.role.value.capitalize()} cohort", "", f"Manifest SHA256 `{manifest.digest()}`.", "",
            *table(["Measure", "Value"], rows), ""]


def reproducibility() -> dict:
    """Generator, algorithm and interpreter recorded with every draw."""
    return {
        "python": platform.python_version(),
        "generator": f"{random.Random.__module__}.Random (Mersenne Twister)",
        "validation": "random.Random(seed).sample(sorted unexposed frame, validation_size)",
        "development": "random.Random(f'{seed}:development').shuffle(sorted frame minus validation), prefix",
    }


def _describe(values: pd.Series) -> dict:
    values = pd.Series(values).dropna().astype(float)
    if values.empty:
        return {"n": 0}
    q1, median, q3 = np.percentile(values, [25, 50, 75])
    return {"n": len(values), "median": median, "q1": q1, "q3": q3, "min": values.min(), "max": values.max()}


def _hours(values: pd.Series) -> dict:
    return _describe(values.dropna() / HOUR)

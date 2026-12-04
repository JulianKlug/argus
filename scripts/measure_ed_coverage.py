"""MIMIC-IV-ED compatibility audit and D6 coverage (docs/spec_ed.md), aggregate counts only, no LLM.

    store ─► ED/hospital linkage audit ─► per ICU stay: argus.cohort.eligibility (the D6 sampling frame itself)
          ─► docs/ed_coverage.md (counts < 10 suppressed; no patient-level output)

Eligibility and formatting come from argus.cohort, so this report and the D6 frame cannot diverge.

Usage:
    ARGUS_STORE_DIR=<store> uv run python scripts/measure_ed_coverage.py [--out docs/ed_coverage.md]
"""

import argparse
import os
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from argus.cohort import load_config
from argus.cohort.eligibility import attrition, excluded_by_duration_only, per_stay
from argus.cohort.report import MIN_CELL, cell, categories, direct_admission_markdown, quantiles, share, table
from argus.cohort.source import CohortSource
from argus.data.encounters import (
    CHIEF_COMPLAINT_PLACEHOLDERS, ED_ICU_OVERLAP_TOLERANCE, LINKAGE_RULES_FIXED_ON, is_usable_chief_complaint,
    valid_chronology,
)

STORE_ENV = "ARGUS_STORE_DIR"
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / "docs" / "ed_coverage.md"

TRIAGE_VITALS = ("temperature", "heartrate", "resprate", "o2sat", "sbp", "dbp")
ED_CHILD_TABLES = ("triage", "vitalsign", "medrecon", "pyxis", "diagnosis")
TIMED_CHILD_TABLES = ("vitalsign", "medrecon", "pyxis")

# ED departure minus ICU admission, for linked same-admission stays leaving after ICU admission.
OVERLAP_BUCKETS = (
    pd.Timedelta(minutes=5), pd.Timedelta(minutes=15), pd.Timedelta(minutes=30), pd.Timedelta(hours=1),
    pd.Timedelta(hours=2), pd.Timedelta(hours=6), pd.Timedelta(hours=24),
)
# Candidate placeholders counted in the audit; the fixed list lives in encounters.CHIEF_COMPLAINT_PLACEHOLDERS.
PLACEHOLDER_CANDIDATES = ("___", "unknown", "unk", "none", "n/a", "na", "?", "-", ".", "see triage", "other", "none given")


# ── loading ───────────────────────────────────────────────────────────────


def _read(store: Path, table: str, columns: str) -> pd.DataFrame:
    return duckdb.sql(f"SELECT {columns} FROM '{store / table}.parquet'").df()


def load(store: Path) -> dict[str, pd.DataFrame]:
    """Only the columns the audit needs; ED child tables as per-ED-stay aggregates."""
    frames = {
        "patients": _read(store, "hosp/patients", "subject_id, gender, anchor_age, anchor_year, anchor_year_group"),
        "admissions": _read(
            store, "hosp/admissions",
            "subject_id, hadm_id, admittime, dischtime, admission_type, edregtime, edouttime",
        ),
        "icustays": _read(store, "icu/icustays", "subject_id, hadm_id, stay_id, first_careunit, intime, outtime"),
        "transfers": _read(store, "hosp/transfers", "subject_id, hadm_id, eventtype, intime"),
        "edstays": _read(store, "ed/edstays", "subject_id, hadm_id, stay_id, intime, outtime"),
        "triage": _read(store, "ed/triage", f"subject_id, stay_id, acuity, chiefcomplaint, {', '.join(TRIAGE_VITALS)}"),
    }
    for table in ED_CHILD_TABLES:
        timed = "charttime" if table in TIMED_CHILD_TABLES else "NULL::TIMESTAMP AS charttime"
        frames[f"{table}_rows"] = _read(store, f"ed/{table}", f"subject_id, stay_id, {timed}")
    return frames


# ── audit ─────────────────────────────────────────────────────────────────


def audit(f: dict[str, pd.DataFrame]) -> list[str]:
    """Cross-version linkage and timestamp consistency of MIMIC-IV-ED 2.2 against MIMIC-IV 3.1."""
    ed, admissions, patients = f["edstays"], f["admissions"], f["patients"]
    n = len(ed)
    lines = ["## Compatibility audit", "", f"ED stays: {cell(n)}; ED subjects: {cell(ed['subject_id'].nunique())}.", ""]

    ed_subjects = ed["subject_id"].drop_duplicates()
    in_patients = ed_subjects.isin(patients["subject_id"]).sum()
    linked = ed[ed["hadm_id"].notna()]
    by_hadm = linked.merge(admissions, on="hadm_id", how="left", suffixes=("", "_adm"))
    hadm_found = by_hadm["subject_id_adm"].notna()
    subject_agrees = hadm_found & (by_hadm["subject_id_adm"] == by_hadm["subject_id"])
    matched = by_hadm[subject_agrees]

    exact_in = (matched["intime"] == matched["edregtime"]).sum()
    exact_out = (matched["outtime"] == matched["edouttime"]).sum()
    has_reg = matched["edregtime"].notna().sum()
    in_delta = (matched["intime"] - matched["edregtime"]).abs()
    out_delta = (matched["outtime"] - matched["edouttime"]).abs()

    ed_transfers = f["transfers"][f["transfers"]["eventtype"] == "ED"]
    transfer_match = matched.merge(ed_transfers, on=["subject_id", "hadm_id"], how="left", suffixes=("", "_tr"))
    transfer_match = transfer_match[transfer_match["intime_tr"] == transfer_match["intime"]]
    stays_in_transfers = transfer_match["stay_id"].nunique()

    per_hadm = matched.groupby("hadm_id").size()
    invalid = ~valid_chronology(ed)

    rows = [
        ["ED subjects in hosp/patients", share(int(in_patients), len(ed_subjects))],
        ["ED stays with non-null hadm_id", share(len(linked), n)],
        ["... hadm_id found in hosp/admissions", share(int(hadm_found.sum()), len(linked))],
        ["... same subject_id as the admission", share(int(subject_agrees.sum()), len(linked))],
        ["... conflicting subject_id", share(int((hadm_found & ~subject_agrees).sum()), len(linked))],
        ["Linked stays: ED intime == admissions.edregtime", share(int(exact_in), len(matched))],
        ["Linked stays: ED outtime == admissions.edouttime", share(int(exact_out), len(matched))],
        ["Linked stays with admissions.edregtime", share(int(has_reg), len(matched))],
        ["|ED intime - edregtime|, minutes (median [IQR])", quantiles(in_delta, pd.Timedelta(minutes=1))],
        ["|ED outtime - edouttime|, minutes", quantiles(out_delta, pd.Timedelta(minutes=1))],
        ["Linked stays with a transfers ED row at the same intime", share(stays_in_transfers, len(matched))],
        ["Admissions with more than one linked ED stay", share(int((per_hadm > 1).sum()), len(per_hadm))],
        ["ED stays missing intime or outtime", share(int((ed["intime"].isna() | ed["outtime"].isna()).sum()), n)],
        ["ED stays with invalid chronology (missing, or intime >= outtime)", share(int(invalid.sum()), n)],
    ]
    lines += table(["Measure", "Count"], rows) + [""]
    lines += child_audit(f) + [""]
    return lines


def child_audit(f: dict[str, pd.DataFrame]) -> list[str]:
    """Orphan and cross-subject child rows; untimed rows; rows charted outside their ED stay."""
    stays = f["edstays"].set_index("stay_id")
    rows = []
    for name in ED_CHILD_TABLES:
        child = f[f"{name}_rows"]
        parent_subject = child["stay_id"].map(stays["subject_id"])
        orphan = parent_subject.isna()
        cross = ~orphan & (parent_subject != child["subject_id"])
        untimed = after = before = "n/a"
        if name in TIMED_CHILD_TABLES:
            outtime = child["stay_id"].map(stays["outtime"])
            intime = child["stay_id"].map(stays["intime"])
            untimed = share(int(child["charttime"].isna().sum()), len(child))
            after = share(int((child["charttime"] > outtime).sum()), len(child))
            before = share(int((child["charttime"] < intime).sum()), len(child))
        rows.append([name, cell(len(child)), share(int(orphan.sum()), len(child)), share(int(cross.sum()), len(child)),
                     untimed, before, after])
    header = ["Table", "Rows", "Orphan (no edstays)", "Other subject", "No charttime", "Before arrival", "After departure"]
    return ["### ED child tables", ""] + table(header, rows)


def overlap_distribution(stays: pd.DataFrame) -> list[str]:
    """Same-admission ED stays leaving after ICU admission: how far after (fixes ED_ICU_OVERLAP_TOLERANCE)."""
    late = stays["late_departure"].dropna()
    late = late[late > pd.Timedelta(0)]
    lines = [
        "## ED departure after ICU admission",
        "",
        "ICU stays whose latest valid same-admission ED stay leaves after ICU admission. "
        f"`ED_ICU_OVERLAP_TOLERANCE` = {_span(ED_ICU_OVERLAP_TOLERANCE)}, fixed {LINKAGE_RULES_FIXED_ON} "
        "from this table; not changed after the D6 draw.",
        "",
    ]
    rows, lower = [], pd.Timedelta(0)
    for upper in OVERLAP_BUCKETS:
        rows.append([f"({_span(lower)}, {_span(upper)}]", share(int(((late > lower) & (late <= upper)).sum()), len(stays))])
        lower = upper
    rows.append([f"> {_span(lower)}", share(int((late > lower).sum()), len(stays))])
    return lines + table(["Departure - ICU intime", "ICU stays"], rows) + [""]


def _span(span: pd.Timedelta) -> str:
    minutes = int(span / pd.Timedelta(minutes=1))
    return f"{minutes // 60} h" if minutes >= 60 else f"{minutes} min"


def placeholder_audit(triage: pd.DataFrame) -> list[str]:
    """Frequency of candidate placeholder complaints (whole value, case-insensitive) and unusable shares."""
    complaints = triage["chiefcomplaint"]
    normalized = complaints.dropna().str.strip().str.lower()
    counts = Counter(normalized[normalized.isin(PLACEHOLDER_CANDIDATES)])
    no_letters = normalized[~normalized.str.contains(r"[a-z0-9]", regex=True)]
    rows = [[f"`{c}`", cell(counts.get(c, 0))] for c in PLACEHOLDER_CANDIDATES]
    rows += [
        ["null", cell(int(complaints.isna().sum()))],
        ["blank", cell(int((normalized == "").sum()))],
        ["no letter or digit", cell(len(no_letters))],
        ["contains `___`", cell(int(normalized.str.contains("___", regex=False).sum()))],
        ["unusable under the fixed list", cell(int((~complaints.map(is_usable_chief_complaint)).sum()))],
    ]
    return [
        "## Chief complaint placeholders",
        "",
        f"All triage rows ({cell(len(triage))}). Fixed list ({LINKAGE_RULES_FIXED_ON}, shared with D6): "
        f"{sorted(CHIEF_COMPLAINT_PLACEHOLDERS)}; a complaint made only of these tokens, `-` or `.` is unusable.",
        "",
    ] + table(["Whole complaint", "Rows"], rows) + [""]


def excluded_encounters(f: dict[str, pd.DataFrame], stays: pd.DataFrame) -> list[str]:
    """Integration report: ED stays D1 keeps out of every snapshot of an eligible-base ICU stay (spec table)."""
    base = stays[stays["base"]]
    ed = f["edstays"]
    joined = base[["subject_id", "hadm_id", "stay_id", "intime", "outtime", "admittime", "edregtime"]].merge(
        ed, on="subject_id", suffixes=("_icu", ""),
    )
    episode = joined[["admittime", "edregtime"]].min(axis=1)
    same_hadm = (joined["hadm_id"] == joined["hadm_id_icu"]).fillna(False)
    unlinked = joined["hadm_id"].isna()
    overlapping = unlinked & (joined["outtime"] >= episode) & (joined["intime"] < joined["outtime_icu"])
    non_qualifying = same_hadm & ~(valid_chronology(joined) & (joined["outtime"] <= joined["intime_icu"] + ED_ICU_OVERLAP_TOLERANCE))
    rows = [
        ["Same-admission ED stays not qualifying (chronology or departure after ICU admission)",
         cell(int(non_qualifying.sum()))],
        ["Unlinked ED stays overlapping or following the current episode start", cell(int(overlapping.sum()))],
        ["ICU stays with more than one qualifying ED stay (all but one excluded)", cell(int(base["multiple"].sum()))],
    ]
    return ["## Excluded ED encounters (base-eligible ICU stays)", ""] + table(["Category", "ED stay links"], rows) + [""]


# ── coverage ──────────────────────────────────────────────────────────────

# (label, column, purpose); each row counted among base-eligible ICU stays and their patients.
COVERAGE_ROWS = (
    ("Matching ED encounter (same subject + hadm)", "linked", "Linkage coverage"),
    ("Qualifying ED chronology", "qualifying", "Temporal consistency"),
    ("Usable chief complaint", "usable_complaint", "Admission-context coverage"),
    ("ED departure equals ICU admission", "direct", "Direct admission"),
    ("Triage acuity present", "acuity", "Additional context"),
    ("Any triage vital sign present", "any_vital", "Observation completeness"),
    ("All six triage vital signs present", "all_vitals", "Observation completeness"),
    ("ED diagnosis present", "diagnosis", "Exploratory condition (A7 only)"),
    ("Medication reconciliation present", "medrecon", "Medication history"),
    ("Dispensing records present", "pyxis", "Dispensing evidence"),
    ("ED vital signs present", "vitalsign", "Observation completeness"),
    ("Multiple qualifying encounters", "multiple", "Linkage ambiguity"),
    ("Final eligible population", "eligible", "D6 sampling frame"),
)


def coverage(stays: pd.DataFrame) -> list[str]:
    base = stays[stays["base"]]
    patients = lambda frame: frame["subject_id"].nunique()  # noqa: E731
    rows = [
        ["Total ICU population", cell(len(stays)), cell(patients(stays)), "Denominator"],
        ["Otherwise eligible ICU population", cell(len(base)), cell(patients(base)), "D6 base eligibility"],
    ]
    for label, column, purpose in COVERAGE_ROWS:
        subset = base[base[column]]
        rows.append([label, share(len(subset), len(base)), share(patients(subset), patients(base)), purpose])
    lines = ["## Coverage (base-eligible ICU stays)", ""]
    return lines + table(["Measure", "ICU stays", "Patients", "Purpose"], rows) + [""]


def attrition_table(stays: pd.DataFrame) -> list[str]:
    """Sequential D6 attrition, and patients lost to the minimum ICU duration alone."""
    rows = [[a.label, cell(a.stays), cell(a.patients)] for a in attrition(stays)]
    return ["## D6 attrition", ""] + table(["Criterion", "ICU stays", "Patients"], rows) + [
        "", f"Patients excluded solely by the minimum ICU duration: {cell(excluded_by_duration_only(stays))}.", "",
    ]


def characterisation(stays: pd.DataFrame) -> list[str]:
    """Selection effects: eligible vs base-eligible without a qualifying ED encounter."""
    base = stays[stays["base"]]
    groups = {"ED-eligible": base[base["eligible"]], "Base, excluded by ED criteria": base[~base["eligible"]]}
    hour = pd.Timedelta(hours=1)
    rows = [
        ["ICU stays", *(cell(len(g)) for g in groups.values())],
        ["ED length of stay, h", *(quantiles(g["ed_los"], hour) for g in groups.values())],
        ["ED departure to ICU admission, h", *(quantiles(g["ed_to_icu"], hour) for g in groups.values())],
        ["Age, y", *(quantiles(g["age"]) for g in groups.values())],
        ["Sex", *(categories(g["gender"]) for g in groups.values())],
        ["ICU type", *(categories(g["first_careunit"]) for g in groups.values())],
        ["Admission type", *(categories(g["admission_type"]) for g in groups.values())],
        ["Care era (D1 care_years at ICU admission)", *(categories(g["care_era"]) for g in groups.values())],
        ["ICU length of stay, h", *(quantiles(g["outtime"] - g["intime"], hour) for g in groups.values())],
        ["Hospital mortality (aggregate)",
         *(share(int((g["hospital_expire_flag"] == 1).sum()), len(g)) for g in groups.values())],
    ]
    return ["## Characterisation", ""] + table(["", *groups], rows) + [""]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    store = os.environ.get(STORE_ENV)
    if not store:
        sys.exit(f"{STORE_ENV} unset")

    frames = load(Path(store))
    source = CohortSource(Path(store))
    stays = per_stay(source.frames(), load_config(), source.ed_presence())
    lines = [
        "# MIMIC-IV-ED coverage (D10)",
        "",
        f"Generated {date.today().isoformat()} by `scripts/measure_ed_coverage.py` on MIMIC-IV 3.1 + MIMIC-IV-ED 2.2. "
        f"Aggregate counts only; counts below {MIN_CELL} suppressed. No patient was individually inspected.",
        "",
        *audit(frames),
        *overlap_distribution(stays[stays["base"]]),
        *placeholder_audit(frames["triage"]),
        *coverage(stays),
        *attrition_table(stays),
        *direct_admission_markdown(stays[stays["base"]]),
        *characterisation(stays),
        *excluded_encounters(frames, stays),
    ]
    args.out.write_text("\n".join(lines))
    print(f"-> {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()

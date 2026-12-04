"""Patient and stay eligibility (spec_cohort.md, "Inclusion criteria"); one implementation for D6 and
scripts/measure_ed_coverage.py, so the coverage report and the sampling frame cannot diverge.

    per ICU stay:  base criteria ──► shared ED linkage (argus.data.encounters) ──► admission context ──► direct
    per subject:   earliest eligible stay by (intime, stay_id) ──► CohortPatient

ED linkage selects first, then judges: if the selected encounter lacks a usable complaint or is not direct, the
stay is ineligible; no fallback to another encounter.
"""

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from argus.cohort.config import CohortConfig
from argus.cohort.errors import InsufficientEligibleError
from argus.cohort.manifest import CohortPatient
from argus.cohort.schedule import Workload, workload
from argus.cohort.source import TRIAGE_VITALS, CohortSource
from argus.data.availability import care_years
from argus.data.encounters import is_usable_chief_complaint, qualifying_encounters, select_admission_ed

# (column, label): one boolean column per criterion, in attrition order.
BASE_CRITERIA = (
    ("ids", "Valid subject_id, hadm_id, stay_id"),
    ("times", "Non-null ICU times, outtime > intime"),
    ("contained", "ICU stay within its hospital admission"),
    ("unambiguous", "No overlapping ICU stay or second admission"),
    ("demographics", "Demographic and care-year anchors present"),
    ("adult", "Adult at ICU admission"),
    ("duration", "Minimum ICU duration"),
)
ED_CRITERIA = (
    ("linked", "ED encounter of the same subject and admission"),
    ("qualifying", "Valid ED chronology, left by ICU admission"),
    ("usable_complaint", "Usable chief complaint (selected encounter)"),
    ("direct", "ED departure equals ICU admission"),
)
CRITERIA = BASE_CRITERIA + ED_CRITERIA
OPTIONAL_ED = ("triage", "acuity", "any_vital", "all_vitals", "vitalsign", "medrecon", "pyxis", "diagnosis")
_DURATIONS = ("ed_los", "ed_to_icu", "late_departure")


@dataclass(frozen=True)
class Attrition:
    label: str
    stays: int  # remaining after this criterion and all before it
    patients: int


@dataclass(frozen=True)
class EligibilityReport:
    """Per-stay flags stay in memory (restricted); everything else is aggregate."""

    stays: pd.DataFrame
    patients: tuple[CohortPatient, ...]  # one index stay per eligible subject, by subject_id
    attrition: tuple[Attrition, ...]
    excluded_by_duration_only: int  # patients eligible but for the minimum ICU duration
    workload: Workload
    store_manifest_sha256: str
    source_checksums: dict[str, str]


def assess_eligibility(store_dir: Path, config: CohortConfig) -> EligibilityReport:
    source = CohortSource(store_dir)
    stays = per_stay(source.frames(), config, source.ed_presence())
    patients = index_stays(stays)
    if not patients:
        raise InsufficientEligibleError("no eligible patient")

    return EligibilityReport(
        stays=stays,
        patients=patients,
        attrition=attrition(stays),
        excluded_by_duration_only=excluded_by_duration_only(stays),
        workload=workload(patients, config.window_duration, config.seed),
        store_manifest_sha256=source.manifest_digest(),
        source_checksums=source.source_checksums(),
    )


# ── per ICU stay ──────────────────────────────────────────────────────────


def per_stay(
    frames: dict[str, pd.DataFrame], config: CohortConfig, presence: dict[str, frozenset[int]],
) -> pd.DataFrame:
    """One row per ICU stay: every criterion as a boolean column, ED context of the selected encounter, `eligible`."""
    icu = frames["icustays"].merge(frames["patients"], on="subject_id", how="left")
    admissions = frames["admissions"][
        ["hadm_id", "admittime", "dischtime", "admission_type", "edregtime", "hospital_expire_flag"]
    ]
    icu = icu.merge(admissions, on="hadm_id", how="left")
    icu["age"] = icu["anchor_age"] + (icu["intime"].dt.year - icu["anchor_year"])
    icu["care_era"] = icu.apply(_care_era, axis=1)
    icu = pd.concat([icu, base_criteria(icu, frames, config)], axis=1)
    icu["base"] = icu[[c for c, _ in BASE_CRITERIA]].all(axis=1)

    boolean = [c for c, _ in ED_CRITERIA] + ["multiple", *OPTIONAL_ED]
    records = [_ed_record(item, frames, presence) for item in _ed_inputs(icu, frames)]
    flags = pd.DataFrame(records, index=icu.index, columns=["ed_stay_id", *_DURATIONS, *boolean])
    flags["ed_stay_id"] = flags["ed_stay_id"].astype("Int64")
    flags[boolean] = flags[boolean].astype("boolean").fillna(False).astype(bool)
    result = pd.concat([icu, flags], axis=1)
    result["eligible"] = result[[c for c, _ in CRITERIA]].all(axis=1)
    return result


def base_criteria(icu: pd.DataFrame, frames: dict[str, pd.DataFrame], config: CohortConfig) -> pd.DataFrame:
    """D6 criteria other than ED, one column each; NaN comparisons count as failure."""
    columns = {
        "ids": icu["subject_id"].notna() & icu["hadm_id"].notna() & icu["stay_id"].notna(),
        "times": icu["intime"].notna() & icu["outtime"].notna() & (icu["outtime"] > icu["intime"]),
        "contained": (icu["admittime"] <= icu["intime"]) & (icu["outtime"] <= icu["dischtime"]),
        "unambiguous": ~ambiguous(icu, frames),
        "demographics": icu["anchor_age"].notna() & icu["anchor_year"].notna() & icu["anchor_year_group"].notna(),
        "adult": icu["age"] >= config.min_age,
        "duration": (icu["outtime"] - icu["intime"]) >= config.min_icu_duration,
    }
    return pd.DataFrame({k: v.astype("boolean").fillna(False).astype(bool) for k, v in columns.items()})


def ambiguous(icu: pd.DataFrame, frames: dict[str, pd.DataFrame]) -> pd.Series:
    """ICU stay overlapping another ICU stay, or intersecting more than one admission of the subject."""
    stays = icu[["subject_id", "stay_id", "intime", "outtime"]]
    pairs = stays.merge(stays, on="subject_id", suffixes=("", "_o"))
    pairs = pairs[(pairs["stay_id"] != pairs["stay_id_o"]) & (pairs["intime"] < pairs["outtime_o"])
                  & (pairs["intime_o"] < pairs["outtime"])]
    overlapping = icu["stay_id"].isin(pairs["stay_id"])

    admissions = frames["admissions"][["subject_id", "hadm_id", "admittime", "dischtime"]]
    joined = stays.merge(admissions, on="subject_id")
    joined = joined[(joined["admittime"] < joined["outtime"]) & (joined["intime"] < joined["dischtime"])]
    multiple = joined.groupby("stay_id")["hadm_id"].nunique()
    return overlapping | icu["stay_id"].isin(multiple[multiple > 1].index)


def _care_era(stay) -> str | None:
    """D1 care_years of ICU admission, e.g. '2016-2018'."""
    if pd.isna(stay["anchor_year_group"]) or pd.isna(stay["anchor_year"]) or pd.isna(stay["intime"]):
        return None
    first, last = care_years(stay["anchor_year_group"], int(stay["anchor_year"]), stay["intime"].year)
    return f"{first}-{last}"


def _ed_inputs(icu: pd.DataFrame, frames: dict[str, pd.DataFrame]):
    """(stay, same-admission ED rows or None) per ICU stay."""
    by_hadm = {hadm: rows for hadm, rows in frames["edstays"].dropna(subset=["hadm_id"]).groupby("hadm_id")}
    for stay in icu.itertuples():
        yield stay, by_hadm.get(stay.hadm_id)


def _ed_record(item, frames: dict[str, pd.DataFrame], presence: dict[str, frozenset[int]]) -> dict:
    """ED criteria and admission context of one ICU stay."""
    stay, candidates = item
    record = {"ed_stay_id": pd.NA, "late_departure": pd.NaT, "ed_los": pd.NaT, "ed_to_icu": pd.NaT}
    if candidates is None or pd.isna(stay.intime):
        return record

    same_subject = candidates[(candidates["subject_id"] == stay.subject_id).fillna(False)]
    record["linked"] = not same_subject.empty
    if same_subject.empty:
        return record

    valid = same_subject[same_subject["intime"].notna() & same_subject["outtime"].notna()
                         & (same_subject["intime"] < same_subject["outtime"])]
    if not valid.empty:
        record["late_departure"] = valid["outtime"].max() - stay.intime
    record["multiple"] = len(qualifying_encounters(candidates, stay.subject_id, stay.hadm_id, stay.intime)) > 1

    chosen = select_admission_ed(candidates, stay.subject_id, stay.hadm_id, stay.intime)
    if chosen is None:
        return record

    record |= {
        "qualifying": True,
        "ed_stay_id": chosen.ed_stay_id,
        "ed_los": chosen.outtime - chosen.intime,
        "ed_to_icu": stay.intime - chosen.outtime,
        "direct": chosen.outtime == stay.intime,
    }
    record |= _triage_context(frames["triage"], chosen.ed_stay_id)
    for name, stay_ids in presence.items():
        record[name] = chosen.ed_stay_id in stay_ids
    return record


def _triage_context(triage: pd.DataFrame, ed_stay_id: int) -> dict:
    """Any triage row of the encounter counts (order independent when a stay has several rows)."""
    rows = triage[triage["stay_id"] == ed_stay_id]
    if rows.empty:
        return {}

    vitals = rows[list(TRIAGE_VITALS)].notna()
    return {
        "triage": True,
        "usable_complaint": bool(rows["chiefcomplaint"].map(is_usable_chief_complaint).any()),
        "acuity": bool(rows["acuity"].notna().any()),
        "any_vital": bool(vitals.any(axis=1).any()),
        "all_vitals": bool(vitals.all(axis=1).any()),
    }


# ── per subject ───────────────────────────────────────────────────────────


def index_stays(stays: pd.DataFrame) -> tuple[CohortPatient, ...]:
    """Earliest eligible ICU stay per subject, ordered by (intime, stay_id); result sorted by subject_id."""
    eligible = stays[stays["eligible"]].sort_values(["subject_id", "intime", "stay_id"], kind="mergesort")
    first = eligible.drop_duplicates("subject_id", keep="first")
    return tuple(
        CohortPatient(
            subject_id=int(row.subject_id), hadm_id=int(row.hadm_id), stay_id=int(row.stay_id),
            ed_stay_id=int(row.ed_stay_id), intime=pd.Timestamp(row.intime).to_pydatetime(),
            outtime=pd.Timestamp(row.outtime).to_pydatetime(),
        )
        for row in first.itertuples()
    )


def attrition(stays: pd.DataFrame) -> tuple[Attrition, ...]:
    """Remaining stays and patients after each criterion in turn, starting from the whole ICU population."""
    rows = [Attrition("ICU population", len(stays), stays["subject_id"].nunique())]
    remaining = pd.Series(True, index=stays.index)
    for column, label in CRITERIA:
        remaining &= stays[column]
        rows.append(Attrition(label, int(remaining.sum()), stays.loc[remaining, "subject_id"].nunique()))
    return tuple(rows)


def excluded_by_duration_only(stays: pd.DataFrame) -> int:
    """Patients with a stay passing every criterion but the minimum duration, and no eligible stay."""
    others = [c for c, _ in CRITERIA if c != "duration"]
    almost = stays[stays[others].all(axis=1) & ~stays["duration"]]["subject_id"]
    eligible = stays[stays["eligible"]]["subject_id"]
    return len(set(almost) - set(eligible))

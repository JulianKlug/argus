"""ED encounter linkage shared by D1 (snapshot) and D6 (cohort): identity and chronology only, no `at`.

    raw edstays ─► same subject + hadm ─► valid chronology ─► left ED by ICU admission (+ tolerance)
                ─► latest departure, ties by lowest ED stay id ─► EdEncounter | None

Temporal visibility and field redaction stay in availability.py.
"""

import re
from dataclasses import dataclass

import pandas as pd

# Administrative ED departure may trail ICU admission by minutes. Fixed from the compatibility audit
# (docs/ed_coverage.md) before the D6 draw; never changed afterwards. Audit: no same-admission ED stay of a
# base-eligible ICU stay departs after ICU admission, so no tolerance is needed.
ED_ICU_OVERLAP_TOLERANCE = pd.Timedelta(0)
LINKAGE_RULES_FIXED_ON = "2026-12-03"  # tolerance and placeholder list, from docs/ed_coverage.md

# Raw MIMIC-IV-ED columns.
_SUBJECT = "subject_id"
_HADM = "hadm_id"
_STAY = "stay_id"
_INTIME = "intime"
_OUTTIME = "outtime"

# Chief complaint made only of these tokens is unusable, e.g. "___" (deidentified), "___, ___", "Unknown", "-".
# Shared with D6; fixed before sampling from the audit's placeholder frequencies.
CHIEF_COMPLAINT_PLACEHOLDERS = frozenset({"___", "unknown", "unk", "n/a", "?"})
_COMPLAINT_SEPARATORS = re.compile(r"[\s,;]+")
_TOKEN_PUNCTUATION = ".-"  # stripped from token edges: "-" and "." alone carry nothing


@dataclass(frozen=True)
class EdEncounter:
    ed_stay_id: int
    intime: pd.Timestamp
    outtime: pd.Timestamp


def valid_chronology(edstays: pd.DataFrame) -> pd.Series:
    """True where arrival and departure are both recorded and arrival precedes departure."""
    valid = edstays[_INTIME].notna() & edstays[_OUTTIME].notna() & (edstays[_INTIME] < edstays[_OUTTIME])
    return valid.fillna(False).astype(bool)


def qualifying_encounters(
    edstays: pd.DataFrame, subject_id: int, hadm_id: int, icu_intime: pd.Timestamp,
) -> pd.DataFrame:
    """Raw edstays rows meeting every criterion: same subject and hadm, valid chronology, left by ICU admission."""
    candidates = edstays[
        (edstays[_SUBJECT] == subject_id).fillna(False)
        & (edstays[_HADM] == hadm_id).fillna(False)
        & valid_chronology(edstays)
    ]
    return candidates[(candidates[_OUTTIME] <= icu_intime + ED_ICU_OVERLAP_TOLERANCE).fillna(False)]


def select_admission_ed(
    edstays: pd.DataFrame, subject_id: int, hadm_id: int, icu_intime: pd.Timestamp,
) -> EdEncounter | None:
    """ED encounter of the admission containing the ICU stay; `edstays` = raw rows (source `stay_id`).

    e.g. stays leaving 06:00 and 07:00 before ICU admission 08:00 -> the 07:00 one.
    """
    candidates = qualifying_encounters(edstays, subject_id, hadm_id, icu_intime)
    if candidates.empty:
        return None

    # Latest departure first; equal departures by ascending ED stay id.
    chosen = candidates.sort_values([_OUTTIME, _STAY], ascending=[False, True], kind="mergesort").iloc[0]
    return EdEncounter(
        ed_stay_id=int(chosen[_STAY]), intime=pd.Timestamp(chosen[_INTIME]), outtime=pd.Timestamp(chosen[_OUTTIME]),
    )


def is_usable_chief_complaint(text) -> bool:
    """Non-null, non-blank, not only placeholders; no judgement of clinical content (no LLM)."""
    if text is None or pd.isna(text):
        return False

    tokens = (t.strip(_TOKEN_PUNCTUATION).lower() for t in _COMPLAINT_SEPARATORS.split(str(text)))
    return any(t and t not in CHIEF_COMPLAINT_PLACEHOLDERS for t in tokens)

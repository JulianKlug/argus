"""Synthetic cohort store: only the tables D6 reads (+ a discharge note table it must ignore) and manifest.json.

Every subject starts as the canonical eligible case, then one named variant breaks exactly one criterion:

    ED 30000+s  T0-4h ──────────── T0 (departure == ICU intime: direct)
    ICU 100·s                      T0 ─────────── T0+26h
    hadm 10·s   T0-2h ─────────────────────────────────────── T0+10d
"""

import hashlib
import json
import random
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import pandas as pd

T0 = pd.Timestamp("2180-01-01 08:00")
HOUR = pd.Timedelta(hours=1)
DAY = pd.Timedelta(days=1)
DEFAULT_ICU = 26 * HOUR
FILLER_START = 1000  # filler eligible subjects: 1000, 1001, ...
VITALS = dict(temperature=98.6, heartrate=90.0, resprate=18.0, o2sat=97.0, sbp=120.0, dbp=70.0)


class Variant(Enum):
    """One subject per variant, subject_id = position + 1."""

    ELIGIBLE = "eligible"
    MINOR = "minor"
    SHORT = "short"  # 4 h ICU stay
    EXACT_6H = "exact_6h"
    OVERLAPPING_ICU = "overlapping_icu"
    NO_ED = "no_ed"  # discharge summary only: never admission context
    ED_OTHER_ADMISSION = "ed_other_admission"
    ED_OTHER_SUBJECT = "ed_other_subject"  # ED row on the admission but another subject_id
    ED_AFTER_ICU = "ed_after_icu"
    ED_INVALID_CHRONOLOGY = "ed_invalid_chronology"
    GAP = "gap"  # ED departure 30 min before ICU admission
    PLACEHOLDER = "placeholder"
    NO_TRIAGE = "no_triage"
    SELECTED_UNUSABLE = "selected_unusable"  # latest encounter direct but "unknown"; earlier one usable
    TWO_ENCOUNTERS = "two_encounters"  # earlier non-direct, latest direct and usable -> latest selected
    TIED_ENCOUNTERS = "tied_encounters"  # same departure: lowest ED stay id selected
    LATER_STAY = "later_stay"  # first ICU stay without ED, second eligible
    TWO_ELIGIBLE = "two_eligible"  # two eligible stays: earliest selected
    NO_OPTIONAL = "no_optional"  # no acuity, vitals, child tables: still eligible
    NOT_CONTAINED = "not_contained"  # ICU outtime after discharge


ELIGIBLE_VARIANTS = frozenset({
    Variant.ELIGIBLE, Variant.EXACT_6H, Variant.TWO_ENCOUNTERS, Variant.TIED_ENCOUNTERS, Variant.LATER_STAY,
    Variant.TWO_ELIGIBLE, Variant.NO_OPTIONAL,
})


def subject_of(variant: Variant) -> int:
    return list(Variant).index(variant) + 1


@dataclass
class Tables:
    rows: dict[str, list[dict]] = field(default_factory=lambda: {
        name: [] for name in (
            "hosp/patients", "hosp/admissions", "icu/icustays", "ed/edstays", "ed/triage", "ed/vitalsign",
            "ed/medrecon", "ed/pyxis", "ed/diagnosis", "note/discharge",
        )
    })

    def add(self, table: str, **values) -> None:
        self.rows[table].append(values)


def _patient(t: Tables, s: int, age: int = 60) -> None:
    t.add("hosp/patients", subject_id=s, gender="F" if s % 2 else "M", anchor_age=age, anchor_year=2180,
          anchor_year_group="2014 - 2016")


def _admission(t: Tables, s: int, hadm: int, admit: pd.Timestamp, discharge: pd.Timestamp) -> None:
    t.add("hosp/admissions", subject_id=s, hadm_id=hadm, admittime=admit, dischtime=discharge,
          admission_type="EW EMER.", edregtime=admit - 2 * HOUR, hospital_expire_flag=0)


def _icu(t: Tables, s: int, hadm: int, stay: int, intime: pd.Timestamp, duration: pd.Timedelta) -> None:
    t.add("icu/icustays", subject_id=s, hadm_id=hadm, stay_id=stay, first_careunit="MICU", intime=intime,
          outtime=intime + duration)


def _ed(t: Tables, s: int, hadm, ed_stay: int, intime: pd.Timestamp, outtime: pd.Timestamp,
        complaint: str | None = "Dyspnea", optional: bool = True) -> None:
    t.add("ed/edstays", subject_id=s, hadm_id=hadm, stay_id=ed_stay, intime=intime, outtime=outtime)
    if complaint is None:
        return

    vitals = VITALS if optional else {k: None for k in VITALS}
    t.add("ed/triage", subject_id=s, stay_id=ed_stay, acuity=2.0 if optional else None, chiefcomplaint=complaint,
          **vitals)
    if optional:
        for table in ("ed/vitalsign", "ed/medrecon", "ed/pyxis", "ed/diagnosis"):
            t.add(table, subject_id=s, stay_id=ed_stay)


def add_subject(t: Tables, s: int, variant: Variant = Variant.ELIGIBLE) -> None:
    """Canonical eligible subject `s`, modified by `variant`."""
    hadm, stay, ed_stay = 10 * s, 100 * s, 30000 + s
    duration = {Variant.SHORT: 4 * HOUR, Variant.EXACT_6H: 6 * HOUR}.get(variant, DEFAULT_ICU)
    _patient(t, s, age=17 if variant is Variant.MINOR else 60)
    discharge = T0 + 20 * HOUR if variant is Variant.NOT_CONTAINED else T0 + 10 * DAY
    _admission(t, s, hadm, T0 - 2 * HOUR, discharge)

    if variant in (Variant.LATER_STAY, Variant.TWO_ELIGIBLE):
        # Earlier admission with its own ICU stay; eligible only for TWO_ELIGIBLE.
        early = T0 - 30 * DAY
        _admission(t, s, hadm + 1, early - 2 * HOUR, early + 5 * DAY)
        _icu(t, s, hadm + 1, stay - 1, early, DEFAULT_ICU)
        if variant is Variant.TWO_ELIGIBLE:
            _ed(t, s, hadm + 1, ed_stay + 5000, early - 4 * HOUR, early)

    _icu(t, s, hadm, stay, T0, duration)
    if variant is Variant.OVERLAPPING_ICU:
        _icu(t, s, hadm, stay + 1, T0 + HOUR, DEFAULT_ICU)

    arrival = T0 - 4 * HOUR
    match variant:
        case Variant.NO_ED:
            t.add("note/discharge", subject_id=s, hadm_id=hadm, note_id=f"{s}-DS-1", charttime=T0 + 9 * DAY,
                  text="Chief Complaint: dyspnea")
        case Variant.ED_OTHER_ADMISSION:
            _ed(t, s, hadm + 1, ed_stay, arrival, T0)
        case Variant.ED_OTHER_SUBJECT:
            _ed(t, s + 900_000, hadm, ed_stay, arrival, T0)
        case Variant.ED_AFTER_ICU:
            _ed(t, s, hadm, ed_stay, arrival, T0 + HOUR)
        case Variant.ED_INVALID_CHRONOLOGY:
            _ed(t, s, hadm, ed_stay, T0, arrival)
        case Variant.GAP:
            _ed(t, s, hadm, ed_stay, arrival, T0 - HOUR / 2)
        case Variant.PLACEHOLDER:
            _ed(t, s, hadm, ed_stay, arrival, T0, complaint="___")
        case Variant.NO_TRIAGE:
            _ed(t, s, hadm, ed_stay, arrival, T0, complaint=None)
        case Variant.SELECTED_UNUSABLE:
            _ed(t, s, hadm, ed_stay + 9000, arrival - 4 * HOUR, arrival - HOUR)
            _ed(t, s, hadm, ed_stay, arrival, T0, complaint="unknown")
        case Variant.TWO_ENCOUNTERS:
            _ed(t, s, hadm, ed_stay + 9000, arrival - 4 * HOUR, arrival - HOUR, complaint="___")
            _ed(t, s, hadm, ed_stay, arrival, T0)
        case Variant.TIED_ENCOUNTERS:
            _ed(t, s, hadm, ed_stay + 9000, arrival, T0, complaint="___")
            _ed(t, s, hadm, ed_stay, arrival - HOUR, T0)
        case Variant.NO_OPTIONAL:
            _ed(t, s, hadm, ed_stay, arrival, T0, optional=False)
        case _:
            _ed(t, s, hadm, ed_stay, arrival, T0)


def tables(fillers: int = 0, shuffle_seed: int | None = None, hours: dict[int, int] | None = None) -> Tables:
    """Every variant plus `fillers` eligible subjects (ICU duration `hours[s]` if given); rows optionally shuffled."""
    t = Tables()
    for variant in Variant:
        add_subject(t, subject_of(variant), variant)
    for s in range(FILLER_START, FILLER_START + fillers):
        add_subject(t, s)
        if hours and s in hours:
            t.rows["icu/icustays"][-1]["outtime"] = T0 + hours[s] * HOUR
    if shuffle_seed is not None:
        rng = random.Random(shuffle_seed)
        for rows in t.rows.values():
            rng.shuffle(rows)
    return t


def write_store(root: Path, t: Tables, skip: tuple[str, ...] = (), extra: dict[str, list[dict]] | None = None) -> Path:
    """Parquet per table + manifest.json (as scripts/build_store.py writes it); `skip` omits tables."""
    manifest = {}
    for table, rows in (t.rows | (extra or {})).items():
        if table in skip:
            continue
        path = root / f"{table}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        frame = pd.DataFrame(rows) if rows else pd.DataFrame({"subject_id": [], "stay_id": []}, dtype="Int64")
        frame.to_parquet(path, index=False)
        content = json.dumps(rows, sort_keys=True, default=str).encode()
        manifest[table] = {"sha256": hashlib.sha256(content).hexdigest(), "parquet_rows": len(rows),
                           "source_rows": len(rows)}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    return root

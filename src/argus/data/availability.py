"""Leak policy: the single module that compares record times with `at` (spec rule 6).

Per snapshot, a `Timeline` fetches one subject's raw rows from the store and,
per table, decides which rows clinicians could see at `at` and which fields
must be withheld:

    raw rows ──► rule (event_time, available_time, redactions) ──► keep available_time <= at

Times: `ct` clinical time, `st` storetime, `EOD(d)` = d + 24h for date-only columns.
"""

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from argus.data.domains import (
    AVAILABLE_TIME, COMMON_COLUMNS, ED_STAY_ID, ED_TABLES, EVENT_TIME, HADM_ID, IS_PENDING, IS_TRUNCATED,
    SOURCE_ROW, SOURCE_TABLE, STAY_ID, TIME_APPROXIMATED, EdModule, Table,
)
from argus.data.encounters import select_admission_ed, valid_chronology
from argus.data.errors import AmbiguousEncounterError, NotInIcuStayError, SubjectNotFoundError
from argus.data.store import ROW_COLUMN, MimicStore

_DAY = pd.Timedelta(hours=24)

_LAB_RESULT_COLUMNS = ("value", "valuenum", "valueuom", "ref_range_lower", "ref_range_upper", "flag", "comments")
_MICRO_RESULT_COLUMNS = (
    "org_itemid", "org_name", "isolate_num", "quantity", "ab_itemid", "ab_name",
    "dilution_text", "dilution_comparison", "dilution_value", "interpretation", "comments",
)
_MICRO_PENDING_KEY = ["micro_specimen_id", "test_itemid"]
# Result times of a pending row: when (and so whether) it will result, e.g. culture positivity (audit I2).
_LAB_RESULT_TIME_COLUMNS = ("storetime",)
_MICRO_RESULT_TIME_COLUMNS = ("storetime", "storedate")
_ADMISSION_OUTCOME_COLUMNS = ("dischtime", "deathtime", "discharge_location", "hospital_expire_flag")
_ICUSTAY_END_COLUMNS = ("outtime", "los", "last_careunit")
_INTERVAL_END_COLUMNS = ("endtime", "statusdescription", "continueinnextdept")
_POE_HIDDEN_COLUMNS = ["order_status"]
_YEAR_GROUP_SEPARATOR = "-"  # anchor_year_group, e.g. "2014 - 2016"

# ED encounter outcome, known only at departure.
_ED_DEPARTURE_COLUMNS = ("outtime", "disposition")
_ED_SOURCE_STAY = "stay_id"  # MIMIC-IV-ED encounter id, renamed ED_STAY_ID on entry
_ED_PARENT_KEEP = "_keep"

# Detail table -> (parent table, join key). Detail rows inherit the parent's visibility.
_DETAIL_PARENTS = {
    Table.EMAR_DETAIL: (Table.EMAR, "emar_id"),
    Table.POE_DETAIL: (Table.POE, "poe_id"),
    Table.RADIOLOGY_DETAIL: (Table.RADIOLOGY, "note_id"),
    Table.DISCHARGE_DETAIL: (Table.DISCHARGE, "note_id"),
}


@dataclass(frozen=True)
class Encounter:
    """Current admission and ICU stay rows, already redacted at `at`."""

    admission: pd.Series
    icustay: pd.Series
    ed_stay_id: int | None  # qualifying ED encounter of the current admission (spec_ed.md)


def care_years(anchor_year_group: str, anchor_year: int, year: int) -> tuple[int, int]:
    """Real calendar years of shifted `year`: anchor_year_group moved by (year - anchor_year).

    e.g. group "2014 - 2016", anchor_year 2178, year 2180 -> (2016, 2018). Shared with D6 cohort reporting.
    """
    shift = year - anchor_year
    first, last = (int(y) for y in anchor_year_group.split(_YEAR_GROUP_SEPARATOR))
    return first + shift, last + shift


def _latest(clinical: pd.Series, stored: pd.Series) -> pd.Series:
    """D1: max(ct, st); st null -> ct."""
    stored = stored.fillna(clinical)
    return clinical.where(clinical >= stored, stored)


def _eod(date: pd.Series) -> pd.Series:
    """Date-only column becomes available at the end of that day."""
    return date + _DAY


def _prorate(quantity: pd.Series, start: pd.Series, end: pd.Series, at: pd.Timestamp) -> pd.Series:
    """Linear share of `quantity` delivered by `at`, e.g. 600 over 10:00-16:00 at 12:00 -> 200."""
    fraction = (at - start) / (end - start)
    return quantity * fraction.astype("Float64")


def _withhold(rows: pd.DataFrame, mask: pd.Series, columns) -> pd.Series:
    """Null `columns` where `mask`; return rows where a known value was actually hidden."""
    mask = mask.fillna(False).astype(bool)
    columns = list(columns)
    hidden = mask & rows[columns].notna().any(axis=1)
    rows.loc[mask, columns] = None
    return hidden


def _lookup(keys: pd.Series, table: pd.Series) -> pd.Series:
    """`keys.map(table)` that keeps table's dtype; pandas 3 map fails on an empty datetime table."""
    return pd.Series(table.reindex(keys.to_numpy()).to_numpy(), index=keys.index, dtype=table.dtype)


def _is_after(times: pd.Series, at: pd.Timestamp) -> pd.Series:
    """True where time > at; null -> False."""
    return (times > at).fillna(False).astype(bool)


class Timeline:
    """One subject's records as visible at one instant `at`."""

    def __init__(self, store: MimicStore, subject_id: int, at: pd.Timestamp) -> None:
        self._store = store
        self._subject_id = subject_id
        self._at = at
        self._raw_cache: dict[Table, pd.DataFrame] = {}
        self._visible_cache: dict[Table, pd.DataFrame] = {}
        self._current_hadm_id: int | None = None
        self._ed_stay_id: int | None = None
        self._episode_start: pd.Timestamp | None = None
        self._ed_parent_cache: pd.DataFrame | None = None

        self._rules: dict[Table, Callable[[Table, pd.DataFrame], pd.DataFrame]] = {
            Table.CHARTEVENTS: self._charted,
            Table.DATETIMEEVENTS: self._charted,
            Table.OUTPUTEVENTS: self._charted,
            Table.EMAR: self._charted,
            Table.RADIOLOGY: self._charted,
            Table.DISCHARGE: self._discharge_note,
            Table.LABEVENTS: self._lab,
            Table.MICROBIOLOGYEVENTS: self._micro,
            Table.PRESCRIPTIONS: self._prescription,
            Table.PHARMACY: self._pharmacy,
            Table.POE: self._order,
            Table.INPUTEVENTS: self._input,
            Table.INGREDIENTEVENTS: self._input,
            Table.PROCEDUREEVENTS: self._procedure_event,
            Table.OMR: self._outpatient,
            Table.DIAGNOSES_ICD: self._coded_at_discharge,
            Table.DRGCODES: self._coded_at_discharge,
            Table.PROCEDURES_ICD: self._coded_procedure,
            Table.HCPCSEVENTS: self._coded_procedure,
            Table.ADMISSIONS: self._admission,
            Table.ICUSTAYS: self._icustay,
            Table.TRANSFERS: self._transfer,
            Table.SERVICES: self._service,
            Table.EDSTAYS: self._ed_stay,
            Table.TRIAGE: self._ed_triage,
            Table.VITALSIGN: self._ed_charted,
            Table.MEDRECON: self._ed_charted,
            Table.PYXIS: self._ed_charted,
            Table.ED_DIAGNOSIS: self._ed_diagnosis,
        }

    # ── public API ────────────────────────────────────────────────────────

    def patient(self) -> pd.Series:
        """Patient row without `dod`; raises if subject unknown."""
        patients = self._raw(Table.PATIENTS)
        if patients.empty:
            raise SubjectNotFoundError(f"subject_id {self._subject_id} not in store")

        return patients.iloc[0].drop(["dod"])

    def age_at(self, patient: pd.Series) -> int:
        """anchor_age + (at.year - anchor_year)."""
        return int(patient["anchor_age"] + (self._at.year - patient["anchor_year"]))

    def care_years_at(self, patient: pd.Series) -> tuple[int, int]:
        """Real calendar years `at` may fall in: anchor_year_group shifted by (at.year - anchor_year).

        e.g. group "2014 - 2016", anchor_year 2178, at 2180 -> (2016, 2018). Picks the guidelines in force.
        """
        return care_years(patient["anchor_year_group"], int(patient["anchor_year"]), self._at.year)

    def current_encounter(self) -> Encounter:
        """D7 ICU check, then D2 admission containing `at`."""
        icustays = self._raw(Table.ICUSTAYS)
        in_icu = icustays[(icustays["intime"] <= self._at) & (self._at < icustays["outtime"])]
        if in_icu.empty:
            raise NotInIcuStayError(f"{self._at} outside every ICU stay of subject {self._subject_id}")

        admissions = self._raw(Table.ADMISSIONS)
        containing = admissions[(admissions["admittime"] <= self._at) & (self._at < admissions["dischtime"])]
        if len(containing) > 1:
            raise AmbiguousEncounterError(f"{len(containing)} admissions contain {self._at}")
        if containing.empty:
            raise NotInIcuStayError(f"ICU stay contains {self._at} but no admission does")

        self._current_hadm_id = int(containing.iloc[0][HADM_ID])

        # Prefer the stay belonging to the current admission.
        same_admission = in_icu[in_icu[HADM_ID] == self._current_hadm_id]
        stay = (same_admission if not same_admission.empty else in_icu).iloc[0]

        # Current episode starts at ED registration or admission, whichever is first (audit I3).
        current = containing.iloc[0]
        self._episode_start = current["admittime"]
        if not pd.isna(current["edregtime"]):
            self._episode_start = min(current["admittime"], current["edregtime"])

        if self._store.ed_module is EdModule.COMPLETE:
            ed = select_admission_ed(self._raw(Table.EDSTAYS), self._subject_id, self._current_hadm_id, stay["intime"])
            self._ed_stay_id = None if ed is None else ed.ed_stay_id

        admission = self.visible(Table.ADMISSIONS)
        icustay = self.visible(Table.ICUSTAYS)
        return Encounter(
            admission=admission[admission[HADM_ID] == self._current_hadm_id].iloc[0],
            icustay=icustay[icustay[STAY_ID] == stay[STAY_ID]].iloc[0],
            ed_stay_id=self._ed_stay_id,
        )

    def visible(self, table: Table) -> pd.DataFrame:
        """Rows of `table` available at `at`, redacted, with common columns first.

        Requires current_encounter() first: some rules depend on the current admission.
        """
        if table in self._visible_cache:
            return self._visible_cache[table]

        # No ED module: empty frame with the ED schema, so Domain.ED_CONTEXT exists in both periods.
        if table in ED_TABLES and self._store.ed_module is EdModule.NOT_INSTALLED:
            self._visible_cache[table] = pd.DataFrame({c: pd.Series(dtype=object) for c in (*COMMON_COLUMNS, ED_STAY_ID)})
            return self._visible_cache[table]

        rows = self._raw(table).copy()
        result = self._inherit(table, rows) if table in _DETAIL_PARENTS else self._rules[table](table, rows)
        self._visible_cache[table] = result
        return result

    def split(
        self, frame: pd.DataFrame, admittime: pd.Timestamp, edregtime: pd.Timestamp | None,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """(current, past). Current episode starts at ED arrival (audit I3): current if event_time >= admittime,
        linked to the current admission, or unlinked (null hadm_id) and at or after edregtime.
        e.g. ED lactate drawn 06:30, hadm_id null, ED arrival 06:00, admittime 08:00 -> current."""
        linked = (frame[HADM_ID] == self._current_hadm_id).fillna(False).astype(bool)
        is_current = (frame[EVENT_TIME] >= admittime) | linked
        if edregtime is not None and not pd.isna(edregtime):
            is_current |= frame[HADM_ID].isna() & (frame[EVENT_TIME] >= edregtime)
        return frame[is_current].reset_index(drop=True), frame[~is_current].reset_index(drop=True)

    # ── shared mechanics ──────────────────────────────────────────────────

    def _raw(self, table: Table) -> pd.DataFrame:
        if table not in self._raw_cache:
            self._raw_cache[table] = self._store.rows(table, self._subject_id)
        return self._raw_cache[table]

    def _finish(
        self,
        table: Table,
        rows: pd.DataFrame,
        event_time: pd.Series,
        available_time: pd.Series,
        is_pending: pd.Series | None = None,
        is_truncated: pd.Series | None = None,
        extra_keep: pd.Series | None = None,
    ) -> pd.DataFrame:
        """Attach common columns, keep rows with event_time and available_time <= at."""
        false = pd.Series(False, index=rows.index)
        rows[SOURCE_TABLE] = table.source_name
        rows[SOURCE_ROW] = rows[ROW_COLUMN].astype("int64")
        rows[EVENT_TIME] = event_time
        rows[AVAILABLE_TIME] = available_time
        rows[IS_PENDING] = false if is_pending is None else is_pending.astype(bool)
        rows[IS_TRUNCATED] = false if is_truncated is None else is_truncated.astype(bool)
        for column in (HADM_ID, STAY_ID):
            if column not in rows:
                rows[column] = pd.Series(pd.NA, index=rows.index, dtype="Int64")

        keep = (rows[AVAILABLE_TIME] <= self._at) & (rows[EVENT_TIME] <= self._at)
        if extra_keep is not None:
            keep &= extra_keep
        keep = keep.fillna(False).astype(bool)

        ordered = list(COMMON_COLUMNS) + [c for c in rows.columns if c not in COMMON_COLUMNS and c != ROW_COLUMN]
        return rows.loc[keep, ordered].reset_index(drop=True)

    def _inherit(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """Detail rows visible iff their parent row is; times and ids from the parent."""
        parent_table, key = _DETAIL_PARENTS[table]
        parent = self.visible(parent_table)
        parent = parent[[key, HADM_ID, STAY_ID, EVENT_TIME, AVAILABLE_TIME]].drop_duplicates(key)

        rows = rows.drop(columns=[c for c in (HADM_ID, STAY_ID) if c in rows]).merge(parent, on=key, how="inner")
        return self._finish(table, rows, rows.pop(EVENT_TIME), rows.pop(AVAILABLE_TIME))

    # ── rules, one per row of the spec availability table ────────────────

    def _charted(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """chartevents, datetimeevents, outputevents, emar, radiology: max(charttime, st) <= at."""
        available = _latest(rows["charttime"], rows["storetime"])
        return self._finish(table, rows, rows["charttime"], available)

    def _discharge_note(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """Prior admissions only (D3); null hadm_id excluded (cannot prove not current)."""
        available = _latest(rows["charttime"], rows["storetime"])
        not_current = (rows[HADM_ID] != self._current_hadm_id).fillna(False)
        return self._finish(table, rows, rows["charttime"], available, extra_keep=not_current)

    def _lab(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """D12: drawn -> visible; result fields withheld until stored."""
        drawn = rows["charttime"]
        resulted = _latest(drawn, rows["storetime"])
        pending = _is_after(resulted, self._at)
        _withhold(rows, pending, _LAB_RESULT_COLUMNS + _LAB_RESULT_TIME_COLUMNS)
        available = resulted.where(~pending, drawn)
        return self._finish(table, rows, drawn, available, is_pending=pending)

    def _micro(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """Collected -> visible; results withheld until stored; one pending row per specimen test."""
        collected = rows["charttime"].fillna(_eod(rows["chartdate"]))
        stored = rows["storetime"].fillna(_eod(rows["storedate"]))
        resulted = _latest(collected, stored)
        pending = stored.isna() | _is_after(resulted, self._at)
        _withhold(rows, pending, _MICRO_RESULT_COLUMNS + _MICRO_RESULT_TIME_COLUMNS)
        available = resulted.where(~pending, collected)

        visible = self._finish(table, rows, collected, available, is_pending=pending)
        duplicate = visible[IS_PENDING] & visible.duplicated(_MICRO_PENDING_KEY + [IS_PENDING])
        return visible[~duplicate].reset_index(drop=True)

    def _prescription(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """max(coalesce(poe.ordertime, starttime), pharmacy.entertime) <= at; future stoptime withheld.
        Known when ordered (audit I4): an antibiotic ordered 05:00 to start 08:00 is visible at 05:00, starttime
        kept as a planned time. Same event time as the D2 MEDICATION ORDER decision.
        A row added to the order later (pharmacy re-issue, e.g. new dose entered 12:00) is visible when entered."""
        ordertime = _lookup(rows["poe_id"], self._poe_ordertimes())
        ordered = ordertime.astype(rows["starttime"].dtype).fillna(rows["starttime"])
        entered = _lookup(rows["pharmacy_id"], self._pharmacy_entertimes()).astype(ordered.dtype)
        truncated = _withhold(rows, _is_after(rows["stoptime"], self._at), ["stoptime"])
        return self._finish(table, rows, ordered, _latest(ordered, entered), is_truncated=truncated)

    def _pharmacy(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """coalesce(entertime, starttime) <= at; future times and unsettled status withheld."""
        entered = rows["entertime"].fillna(rows["starttime"])
        stopped = (rows["stoptime"] <= self._at).fillna(False).astype(bool)

        truncated = _withhold(rows, ~stopped, ["status"])
        for column in ("stoptime", "expirationdate", "verifiedtime"):
            truncated |= _withhold(rows, _is_after(rows[column], self._at), [column])
        return self._finish(table, rows, entered, entered, is_truncated=truncated)

    def _order(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """ordertime <= at; status dropped; future discontinuation withheld."""
        rows = rows.drop(columns=_POE_HIDDEN_COLUMNS)
        discontinued_at = _lookup(rows["discontinued_by_poe_id"], self._poe_ordertimes())
        not_yet = rows["discontinued_by_poe_id"].notna() & ~(discontinued_at <= self._at).fillna(False).astype(bool)
        truncated = _withhold(rows, not_yet, ["discontinued_by_poe_id"])
        return self._finish(table, rows, rows["ordertime"], rows["ordertime"], is_truncated=truncated)

    def _input(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """inputevents, ingredientevents: D5 interval clipped at `at`, amount prorated."""
        return self._interval(table, rows, "amount")

    def _procedure_event(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """procedureevents: D5 interval clipped at `at`, value prorated."""
        return self._interval(table, rows, "value")

    def _interval(self, table: Table, rows: pd.DataFrame, quantity: str) -> pd.DataFrame:
        running = _is_after(rows["endtime"], self._at)
        rows.loc[running, quantity] = _prorate(
            rows.loc[running, quantity], rows.loc[running, "starttime"], rows.loc[running, "endtime"], self._at
        )
        _withhold(rows, running, [c for c in _INTERVAL_END_COLUMNS if c in rows])

        # Rows are rewritten when the interval ends: storetime dates that edit, possibly after `at`. Always withheld,
        # so a settled row never changes when its storage time passes (criterion 11); no clinical content.
        _withhold(rows, pd.Series(True, index=rows.index), ["storetime"])
        return self._finish(table, rows, rows["starttime"], rows["starttime"], is_truncated=running)

    def _outpatient(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """omr: EOD(chartdate) <= at."""
        return self._finish(table, rows, rows["chartdate"], _eod(rows["chartdate"]))

    def _coded_at_discharge(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """diagnoses_icd, drgcodes: coded at owning admission's dischtime."""
        dischtime = self._dischtime_of(rows)
        return self._finish(table, rows, dischtime, dischtime, extra_keep=self._not_current(rows))

    def _coded_procedure(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """procedures_icd, hcpcsevents: event at chartdate, coded at dischtime."""
        dischtime = self._dischtime_of(rows)
        event_time = rows["chartdate"].fillna(dischtime)
        return self._finish(table, rows, event_time, dischtime, extra_keep=self._not_current(rows))

    def _admission(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """admittime <= at; outcome of the current (or any unfinished) admission withheld."""
        unfinished = _is_after(rows["dischtime"], self._at) | (rows[HADM_ID] == self._current_hadm_id).fillna(False)
        truncated = _withhold(rows, unfinished, _ADMISSION_OUTCOME_COLUMNS)
        truncated |= _withhold(rows, _is_after(rows["edouttime"], self._at), ["edouttime"])
        return self._finish(table, rows, rows["admittime"], rows["admittime"], is_truncated=truncated)

    def _icustay(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        truncated = _withhold(rows, _is_after(rows["outtime"], self._at), _ICUSTAY_END_COLUMNS)
        return self._finish(table, rows, rows["intime"], rows["intime"], is_truncated=truncated)

    def _transfer(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        truncated = _withhold(rows, _is_after(rows["outtime"], self._at), ["outtime"])
        return self._finish(table, rows, rows["intime"], rows["intime"], is_truncated=truncated)

    def _service(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        return self._finish(table, rows, rows["transfertime"], rows["transfertime"])

    # ── MIMIC-IV-ED (spec_ed.md) ──────────────────────────────────────────
    # No ED row reaches the current period unless it belongs to the qualifying encounter: other encounters
    # are kept only if they ended before the current episode, not linked to it, and every row predates it.
    #
    #   qualifying (same hadm, left by ICU admission)     -> kept, current via hadm_id
    #   same hadm, not qualifying                         -> excluded
    #   earlier admission, or unlinked and ended before   -> kept, past
    #   unlinked, overlapping or after the episode start  -> excluded
    #   invalid chronology, orphan or other subject       -> excluded

    def _ed_stay(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """edstays: visible at arrival; departure and disposition withheld until departure."""
        rows = rows.rename(columns={_ED_SOURCE_STAY: ED_STAY_ID})
        keep = self._ed_keep(rows[ED_STAY_ID], rows["intime"])
        truncated = _withhold(rows, _is_after(rows["outtime"], self._at), _ED_DEPARTURE_COLUMNS)
        return self._finish(table, rows, rows["intime"], rows["intime"], is_truncated=truncated, extra_keep=keep)

    def _ed_triage(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """triage has no time of its own: ED arrival approximates it (flagged)."""
        rows = self._ed_child(rows)
        rows[TIME_APPROXIMATED] = True
        keep = self._ed_keep(rows[ED_STAY_ID], rows["intime"])
        arrival = rows.pop("intime")
        return self._finish(table, rows, arrival, arrival, extra_keep=keep)

    def _ed_charted(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """vitalsign, medrecon, pyxis: own charttime; a null charttime is never imputed (row dropped)."""
        rows = self._ed_child(rows).drop(columns=["intime"])
        keep = self._ed_keep(rows[ED_STAY_ID], rows["charttime"])
        return self._finish(table, rows, rows["charttime"], rows["charttime"], extra_keep=keep)

    def _ed_diagnosis(self, table: Table, rows: pd.DataFrame) -> pd.DataFrame:
        """Retrospective billing codes, coding time unknown: never visible in the primary condition."""
        rows = self._ed_child(rows).drop(columns=["intime"])
        never = pd.Series(False, index=rows.index)
        departure = _lookup(rows[ED_STAY_ID], self._ed_parents()["outtime"])
        return self._finish(table, rows, departure, pd.Series(pd.NaT, index=rows.index), extra_keep=never)

    def _ed_child(self, rows: pd.DataFrame) -> pd.DataFrame:
        """Rename the ED id, inner-join the subject's own parent stay: hadm_id and arrival from the parent.
        A child whose stay is missing or belongs to another subject is dropped."""
        rows = rows.rename(columns={_ED_SOURCE_STAY: ED_STAY_ID})
        parents = self._ed_parents()[[HADM_ID, "intime"]]
        merged = rows.merge(parents, left_on=ED_STAY_ID, right_index=True, how="inner", sort=False)
        return merged.sort_values(ROW_COLUMN, kind="mergesort").reset_index(drop=True)

    def _ed_parents(self) -> pd.DataFrame:
        """ed_stay_id -> hadm_id, intime, outtime, keep (eligible for the snapshot at all), unredacted."""
        if self._ed_parent_cache is not None:
            return self._ed_parent_cache

        stays = self._raw(Table.EDSTAYS)
        qualifying = (stays[_ED_SOURCE_STAY] == self._ed_stay_id).fillna(False).astype(bool)
        other_admission = (stays[HADM_ID] != self._current_hadm_id).fillna(True).astype(bool)
        ended_before = (stays["outtime"] < self._episode_start).fillna(False).astype(bool)
        keep = qualifying | (valid_chronology(stays) & other_admission & ended_before)

        parents = stays.assign(**{_ED_PARENT_KEEP: keep, "_qualifying": qualifying})
        parents = parents.drop_duplicates(_ED_SOURCE_STAY).set_index(_ED_SOURCE_STAY)
        self._ed_parent_cache = parents[[HADM_ID, "intime", "outtime", _ED_PARENT_KEEP, "_qualifying"]]
        return self._ed_parent_cache

    def _ed_keep(self, ed_stay_ids: pd.Series, event_time: pd.Series) -> pd.Series:
        """Rows of the qualifying encounter, or of an eligible earlier encounter recorded before the episode."""
        parents = self._ed_parents()
        # map, not _lookup: an unknown id must give False, never NaN cast to True.
        qualifying = ed_stay_ids.map(parents["_qualifying"]).fillna(False).astype(bool)
        eligible = ed_stay_ids.map(parents[_ED_PARENT_KEEP]).fillna(False).astype(bool)
        before_episode = (event_time < self._episode_start).fillna(False).astype(bool)
        return qualifying | (eligible & before_episode)

    # ── lookups ───────────────────────────────────────────────────────────

    def _poe_ordertimes(self) -> pd.Series:
        """poe_id -> ordertime over all the subject's orders."""
        poe = self._raw(Table.POE)
        return poe.drop_duplicates("poe_id").set_index("poe_id")["ordertime"]

    def _pharmacy_entertimes(self) -> pd.Series:
        """pharmacy_id -> entertime over all the subject's pharmacy rows."""
        pharmacy = self._raw(Table.PHARMACY)
        return pharmacy.drop_duplicates("pharmacy_id").set_index("pharmacy_id")["entertime"]

    def _dischtime_of(self, rows: pd.DataFrame) -> pd.Series:
        """Owning admission's dischtime per row; unknown admission -> NaT (never visible)."""
        admissions = self._raw(Table.ADMISSIONS).drop_duplicates(HADM_ID).set_index(HADM_ID)["dischtime"]
        return rows[HADM_ID].map(admissions).astype(admissions.dtype)

    def _not_current(self, rows: pd.DataFrame) -> pd.Series:
        return (rows[HADM_ID] != self._current_hadm_id).fillna(False).astype(bool)

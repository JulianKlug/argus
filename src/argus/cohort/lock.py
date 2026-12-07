"""docs/cohort_lock.md: digests of every D6 input and output, committed; no identifiers.

A rerun must reproduce every locked digest, or each difference must be covered by amendment rows chaining
the locked digest to the current one:

    locked a1 ──amend──► b2 ──amend──► c3 == current  ✓
"""

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from argus.cohort.errors import LockMismatchError
from argus.cohort.manifest import CohortRole

LOCK_PATH = Path(__file__).resolve().parents[3] / "docs" / "cohort_lock.md"
ITEMS_HEADER = ("Item", "SHA256")
AMENDMENTS_HEADING = "## Amendments"
AMENDMENTS_HEADER = ("Date", "Reason", "Item", "Old digest", "New digest")
_ROW = re.compile(r"^\|(.+)\|\s*$")
_SEPARATOR = re.compile(r"^\|(\s*-+\s*\|)+\s*$")


class LockState(Enum):
    ABSENT = "absent"  # first draw: the lock is written
    MATCHED = "matched"


@dataclass(frozen=True)
class Amendment:
    date: str
    reason: str
    item: str
    old: str
    new: str


@dataclass(frozen=True)
class CohortLock:
    items: dict[str, str]  # item -> SHA256, e.g. {"config/cohort.toml": "ab12…"}
    amendments: tuple[Amendment, ...]

    def effective(self, item: str) -> str:
        """Locked digest after applying the item's amendments in order."""
        digest = self.items[item]
        for amendment in self.amendments:
            if amendment.item == item and amendment.old == digest:
                digest = amendment.new
        return digest


def manifest_item(role: CohortRole) -> str:
    """Lock item of a cohort manifest, e.g. 'validation manifest'."""
    return f"{role.value} manifest"


def render_lock(items: dict[str, str]) -> str:
    lines = [
        "# Cohort lock (D6)",
        "",
        "Digests only, no identifiers. Written by `scripts/build_cohort.py` at the D6 draw. A rerun whose inputs "
        "or output differ fails unless an amendment row chains the locked digest to the new one "
        "(`docs/spec_cohort.md`, \"Validation isolation\").",
        "",
        _row(ITEMS_HEADER),
        _separator(len(ITEMS_HEADER)),
        *(_row((item, digest)) for item, digest in items.items()),
        "",
        AMENDMENTS_HEADING,
        "",
        _row(AMENDMENTS_HEADER),
        _separator(len(AMENDMENTS_HEADER)),
    ]
    return "\n".join(lines) + "\n"


def parse_lock(text: str) -> CohortLock:
    """Items table before the amendments heading, amendment rows after it; header rows skipped."""
    items, amendments, in_amendments = {}, [], False
    for line in text.splitlines():
        if line.strip() == AMENDMENTS_HEADING:
            in_amendments = True
            continue

        match = _ROW.match(line)
        if match is None or _SEPARATOR.match(line):
            continue

        cells = tuple(cell.strip() for cell in match.group(1).split("|"))
        if cells in (ITEMS_HEADER, AMENDMENTS_HEADER):
            continue
        if in_amendments:
            if len(cells) != len(AMENDMENTS_HEADER):
                raise LockMismatchError(f"malformed amendment row: {line}")
            amendments.append(Amendment(*cells))
        else:
            if len(cells) != len(ITEMS_HEADER):
                raise LockMismatchError(f"malformed lock row: {line}")
            items[cells[0]] = cells[1]
    return CohortLock(items, tuple(amendments))


def check_lock(path: Path, current: dict[str, str]) -> LockState:
    """Raises LockMismatchError on any unamended difference, missing or extra item."""
    if not path.exists():
        return LockState.ABSENT

    lock = parse_lock(path.read_text())
    if set(lock.items) != set(current):
        raise LockMismatchError(f"lock items {sorted(lock.items)}, run items {sorted(current)}")

    changed = sorted(item for item, digest in current.items() if lock.effective(item) != digest)
    if changed:
        raise LockMismatchError(f"differs from {path} without a matching amendment row: {changed}")
    return LockState.MATCHED


def _row(cells) -> str:
    return "| " + " | ".join(cells) + " |"


def _separator(count: int) -> str:
    return "|" + "---|" * count

"""Restricted local artefacts: outside the repository, owner-only, atomic, never silently overwritten."""

import os
import tempfile
from enum import Enum
from pathlib import Path

from argus.cohort.errors import OutputPathError

REPO_ROOT = Path(__file__).resolve().parents[3]
OWNER_ONLY_DIR = 0o700
OWNER_ONLY_FILE = 0o600


class Overwrite(Enum):
    REFUSE = "refuse"
    REPLACE = "replace"


def restricted_dir(path: Path) -> Path:
    """Create (0700) or check a directory for patient-level output; refuses anything inside the repository."""
    resolved = path.resolve()
    if resolved.is_relative_to(REPO_ROOT):
        raise OutputPathError(f"{path}: restricted output must be outside the repository")

    resolved.mkdir(parents=True, exist_ok=True, mode=OWNER_ONLY_DIR)
    os.chmod(resolved, OWNER_ONLY_DIR)
    return resolved


def write_restricted(path: Path, content: bytes, overwrite: Overwrite) -> None:
    """Temporary file in the same directory, then rename: no partial file on interruption."""
    directory = restricted_dir(path.parent)
    target = directory / path.name
    if target.exists() and overwrite is Overwrite.REFUSE:
        raise OutputPathError(f"{target} exists; pass explicit overwrite")

    fd, temporary = tempfile.mkstemp(dir=directory, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, OWNER_ONLY_FILE)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

"""Small file helpers."""
import os
import tempfile
from pathlib import Path


def write_atomic(path: Path, data: bytes) -> None:
    """All or nothing, and readable by the current user only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    os.replace(temporary, path)

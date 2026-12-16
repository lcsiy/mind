"""Read a short response from an isolated, write-only agent turn."""

import json
from pathlib import Path


def read_result(path: Path) -> dict | None:
    if path.is_symlink():
        return {}
    try:
        with path.open("rb") as stream:
            data = stream.read(8193)
        if len(data) > 8192:
            return {}
        result = json.loads(data)
        return result if isinstance(result, dict) else {}
    except FileNotFoundError, ValueError:
        # A writer may still be completing a JSON document. Both consumers have deadlines.
        return None
    except OSError, RecursionError:
        return {}

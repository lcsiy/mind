"""Single-pass prompt template renderer."""
from __future__ import annotations

import re
from collections.abc import Mapping

_PLACEHOLDER_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def render_template(template: str, variables: Mapping[str, str]) -> str:
    """Substitute {{KEY}} placeholders in a single pass without nested re-expansion."""

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return str(variables[key]) if key in variables else match.group(0)

    return _PLACEHOLDER_RE.sub(_replace, template)

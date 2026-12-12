"""JSON that keeps money exact.

The query functions return money as Decimal. The spec says the server must send it
with two decimals and never round-trip it through a float, so Decimals are written
as JSON numbers using their exact text (Decimal('1240.00') -> 1240.00).
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

_MARK = "\u0000dec:"
_MARKED = re.compile(r'"\\u0000dec:([-0-9.Ee+]+)"')


def _prepare(value: Any) -> Any:
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        return f"{_MARK}{value}"
    if isinstance(value, dict):
        return {str(k): _prepare(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_prepare(v) for v in value]
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def dumps(value: Any, **kwargs: Any) -> str:
    return _MARKED.sub(lambda m: m.group(1), json.dumps(_prepare(value), **kwargs))


def plain(value: Any) -> Any:
    """Same value with Decimals turned into floats and dates into strings, for pydantic models.

    Only used for the UI response; Claude always sees the exact dumps() text.
    """
    return json.loads(dumps(value))

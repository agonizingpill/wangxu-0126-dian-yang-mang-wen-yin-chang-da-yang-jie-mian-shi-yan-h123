"""Validate scalar transport fields at the command boundary."""
import unicodedata
from runtime.errors import BusinessError

_MISSING = object()


def require_text(body, name, *, limit=400, default=_MISSING, allow_empty=False):
    value = body.get(name, default)
    if isinstance(value, str):
        normalized = unicodedata.normalize("NFC", value).strip()
        if (allow_empty or normalized) and len(normalized) <= limit and not any(
            unicodedata.category(ch) in {"Cc", "Cs"} for ch in normalized
        ):
            return normalized
    raise BusinessError(f"{name} expects text of at most {limit} characters", 400, code="invalid_field")


def require_int(body, name, lower, upper, *, default=_MISSING):
    value = body.get(name, default)
    if type(value) is int and lower <= value <= upper:
        return value
    raise BusinessError(f"{name} expects an integer from {lower} to {upper}", 400, code="invalid_field")


def require_bool(body, name):
    value = body.get(name, _MISSING)
    if type(value) is bool:
        return int(value)
    raise BusinessError(f"{name} expects a boolean", 400, code="invalid_field")

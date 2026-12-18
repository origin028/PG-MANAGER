"""Stops spreadsheet programs from running text in our CSV exports as a formula."""

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value):
    """Text that a spreadsheet would treat as a formula gets a leading apostrophe. Other values are unchanged."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value

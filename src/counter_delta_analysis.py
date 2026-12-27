"""Helpers for analyzing recorded FragTune counter deltas."""


def summarize_deltas(rows, column):
    """Summarize integer deltas, counting blank or malformed values as missing."""
    values = []
    missing = 0

    for row in rows:
        raw = row.get(column, "")
        if raw is None or not str(raw).strip():
            missing += 1
            continue

        try:
            values.append(int(str(raw).strip()))
        except (ValueError, TypeError):
            missing += 1

    return {
        "recorded": len(values),
        "positive": sum(value > 0 for value in values),
        "zero": sum(value == 0 for value in values),
        "negative": sum(value < 0 for value in values),
        "missing": missing,
        "recorded_delta_sum": sum(values),
    }


def find_counter_delta_columns(rows):
    """Return sorted compact/THP delta column names found in rows."""
    return sorted({
        key
        for row in rows
        for key in row
        if key.startswith(("compact_", "thp_"))
        and key.endswith("_delta")
    })

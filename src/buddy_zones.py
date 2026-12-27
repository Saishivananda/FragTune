"""Strict parsing and aggregation for Linux /proc/buddyinfo zone rows."""


def parse_buddy_zones(text):
    """Return {(node, zone): order_counts}; malformed input fails closed."""
    if not isinstance(text, str) or not text.strip():
        return None

    zones = {}
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0] != "Node":
            continue
        if len(parts) < 5 or parts[2] != "zone":
            return None
        try:
            node = int(parts[1].rstrip(","))
            counts = [int(value) for value in parts[4:]]
        except ValueError:
            return None
        key = (node, parts[3])
        if key in zones or not counts or any(value < 0 for value in counts):
            return None
        zones[key] = counts

    if not zones or len({len(counts) for counts in zones.values()}) != 1:
        return None
    return zones


def aggregate_buddy_zones(zones):
    """Sum matching buddy orders across nodes/zones as a global indicator."""
    if not isinstance(zones, dict) or not zones:
        return None
    if any(not isinstance(counts, (list, tuple)) for counts in zones.values()):
        return None
    lengths = {len(counts) for counts in zones.values()}
    if len(lengths) != 1 or any(
        not isinstance(value, int) or isinstance(value, bool) or value < 0
        for counts in zones.values() for value in counts
    ):
        return None
    order_count = next(iter(lengths))
    return [
        sum(counts[order] for counts in zones.values())
        for order in range(order_count)
    ]


def aggregate_buddyinfo(text):
    """Parse and sum /proc/buddyinfo; None means unavailable or invalid."""
    zones = parse_buddy_zones(text)
    return aggregate_buddy_zones(zones) if zones is not None else None

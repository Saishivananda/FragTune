"""Validated buddy-order metrics for FragTune."""


def _validate_blocks(blocks):
    if not blocks:
        raise ValueError("blocks must not be empty")

    for count in blocks:
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError("block counts must be non-negative integers")


def low_order_free_pages_pct(blocks, target_order=9):
    """
    Percentage of represented free pages in orders below target_order.

    Each order-i block contains 2**i base pages.
    This is an indicator, not a universal fragmentation percentage.
    """
    _validate_blocks(blocks)

    if not isinstance(target_order, int) or not 0 <= target_order < len(blocks):
        raise ValueError("target_order must identify an available order")

    page_counts = [count * (2 ** order)
                   for order, count in enumerate(blocks)]
    total_pages = sum(page_counts)

    if total_pages == 0:
        return 0.0

    low_pages = sum(page_counts[:target_order])
    return round(low_pages / total_pages * 100, 2)


def blocks_at_or_above_order(blocks, target_order=9):
    """Count free buddy blocks at target_order and higher."""
    _validate_blocks(blocks)

    if not isinstance(target_order, int) or not 0 <= target_order < len(blocks):
        raise ValueError("target_order must identify an available order")

    return sum(blocks[target_order:])

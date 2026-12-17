"""Where an item goes in its list.

Weelist keeps a fractional position per item, so moving one item changes one row only.
These are the same rules the Weelist apps follow.
"""

STEP = 1024.0
SMALLEST_GAP = 1e-9


def position_at_top(positions: list[float]) -> float:
    """Return the position of a new item: above everything that is pending."""
    return min(positions) - STEP if positions else STEP


def position_between(above: float | None, below: float | None) -> float | None:
    """Return a position between two neighbours, or None when there is no room left."""
    if above is None and below is None:
        return STEP
    if above is None:
        return below - STEP  # type: ignore[operator]
    if below is None:
        return above + STEP
    if below - above < SMALLEST_GAP:
        return None
    return above + (below - above) / 2


def moves(
    pending: list[tuple[str, float]], item_id: str, previous_id: str | None
) -> dict[str, float]:
    """Return the positions to write so `item_id` ends up right below `previous_id`.

    `pending` is the list as people see it. Without `previous_id` the item goes to the top.
    Usually one change is enough. When two neighbours leave no room, the list is numbered again.
    """
    current = dict(pending)
    if item_id not in current or item_id == previous_id:
        return {}
    rest = [(uid, position) for uid, position in pending if uid != item_id]
    where = 0
    if previous_id is not None:
        where = next((i + 1 for i, (uid, _) in enumerate(rest) if uid == previous_id), len(rest))
    above = rest[where - 1][1] if where else None
    below = rest[where][1] if where < len(rest) else None
    if (position := position_between(above, below)) is not None:
        return {} if position == current[item_id] else {item_id: position}

    rest.insert(where, (item_id, current[item_id]))
    renumbered = {uid: (i + 1) * STEP for i, (uid, _) in enumerate(rest)}
    return {uid: pos for uid, pos in renumbered.items() if pos != current[uid]}

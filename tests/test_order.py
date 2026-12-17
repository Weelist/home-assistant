"""Where items go."""

import pytest

from custom_components.weelist.order import moves, position_at_top, position_between


def test_new_items_go_to_the_top() -> None:
    """The last thing added is the first one, as in the app."""
    assert position_at_top([]) == 1024
    assert position_at_top([2048, 1024]) == 0


@pytest.mark.parametrize(
    ("previous", "expected"),
    [(None, {"c": 0.0}), ("a", {"c": 1536.0}), ("b", {}), ("gone", {})],
)
def test_one_move_is_one_change(previous: str | None, expected: dict[str, float]) -> None:
    """Moving an item does not touch the others."""
    pending = [("a", 1024.0), ("b", 2048.0), ("c", 3072.0)]
    assert moves(pending, "c", previous) == expected


def test_no_room_left_numbers_the_list_again() -> None:
    """Items of old versions can share the same position."""
    assert position_between(5.0, 5.0) is None
    pending = [("a", 1024.0), ("b", 1024.0), ("c", 4096.0)]
    assert moves(pending, "c", "a") == {"c": 2048.0, "b": 3072.0}


def test_unknown_items_stay() -> None:
    """Somebody may delete the item while it is being moved."""
    assert moves([("a", 1024.0)], "z", None) == {}
    assert moves([("a", 1024.0)], "a", "a") == {}

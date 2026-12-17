"""Every language says the same things, with the same gaps to fill in."""

import json
from pathlib import Path
import re
from typing import Any

import pytest

FOLDER = Path(__file__).parent.parent / "custom_components" / "weelist" / "translations"


def _texts(node: Any, path: str = "") -> dict[str, list[str]]:
    """Return what has to be filled in, text by text."""
    if isinstance(node, dict):
        return {k: v for key in node for k, v in _texts(node[key], f"{path}.{key}").items()}
    assert node.strip()
    return {path: sorted(re.findall(r"\{\w+\}|`my:`", node))}


@pytest.mark.parametrize("file", sorted(FOLDER.glob("*.json")), ids=lambda file: file.stem)
def test_same_texts_as_in_english(file: Path) -> None:
    """Nothing missing, nothing left over."""
    english = json.loads((FOLDER / "en.json").read_text(encoding="utf-8"))
    assert _texts(json.loads(file.read_text(encoding="utf-8"))) == _texts(english)

"""Validate and persist the local palette and banner artwork."""

import json
from pathlib import Path
import re


THEMES = json.loads(Path(__file__).with_name("appearance-themes.json").read_text(encoding="utf-8"))
PALETTES = {theme["id"] for theme in THEMES}
ARTWORK_FILES = {
    "woodland": "moonlit-woodland.jpg",
    "redrock": "redrock-dusk.jpg",
    "aurora-fjord": "aurora-fjord.jpg",
    "cloud-harbor": "cloud-harbor.jpg",
    "ember-coast": "ember-coast.jpg",
    "jade-falls": "jade-falls.jpg",
    "starfall": "starfall.jpg",
    "lantern-bend": "lantern-bend.jpg",
}
ARTWORK = {*ARTWORK_FILES, "none"}
DEFAULT = {"palette": "woodland", "artwork": "woodland", "accent": None, "backdrop": None}
COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def validate(selection):
    palette = selection.get("palette")
    artwork = selection.get("artwork")
    if not isinstance(palette, str) or palette not in PALETTES:
        raise ValueError("Choose a palette.")
    if not isinstance(artwork, str) or artwork not in ARTWORK:
        raise ValueError("Choose banner artwork.")
    validated = {"palette": palette, "artwork": artwork}
    for key in ("accent", "backdrop"):
        color = selection.get(key)
        if color is not None and (not isinstance(color, str) or not COLOR.fullmatch(color)):
            raise ValueError(f"Choose a valid {key} color.")
        validated[key] = color
    return validated


def current(db):
    setting = db.execute("SELECT value FROM workspace_settings WHERE key='appearance'").fetchone()
    if setting is not None:
        try:
            return validate(json.loads(setting["value"]))
        except (AttributeError, ValueError):
            pass
    return DEFAULT.copy()


def save(db, selection):
    validated = validate(selection)
    db.execute(
        "INSERT INTO workspace_settings(key,value) VALUES ('appearance',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (json.dumps(validated),),
    )
    return validated

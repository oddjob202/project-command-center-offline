"""Validate and persist the local palette and banner artwork."""

import json
from pathlib import Path
import re


THEMES = json.loads(Path(__file__).with_name("appearance-themes.json").read_text(encoding="utf-8"))
PALETTES = {theme["id"] for theme in THEMES}
ARTWORK = {"woodland", "redrock", "none"}
DEFAULT = {"palette": "woodland", "artwork": "woodland", "accent": None}
COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def validate(selection):
    palette = selection.get("palette")
    artwork = selection.get("artwork")
    accent = selection.get("accent")
    if not isinstance(palette, str) or palette not in PALETTES:
        raise ValueError("Choose a palette.")
    if not isinstance(artwork, str) or artwork not in ARTWORK:
        raise ValueError("Choose banner artwork.")
    if accent is not None and (not isinstance(accent, str) or not COLOR.fullmatch(accent)):
        raise ValueError("Choose a valid accent color.")
    return {"palette": palette, "artwork": artwork, "accent": accent}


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

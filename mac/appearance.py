"""Validate and persist the local palette, banner artwork and daylight settings."""

import json
from pathlib import Path
import re
from uuid import uuid4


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
CITY = re.compile(r"[a-z][a-z0-9-]{0,39}")
PERCENTAGES = {"accentSaturation": "accent saturation", "backdropSaturation": "backdrop saturation",
               "backdropBrightness": "backdrop brightness"}
FAVORITE_PREFIX = "appearance.favorite."


def _daylight(value):
    if not isinstance(value, dict) or value.keys() != {"mode", "city", "minutes", "duration", "anchor", "motion"}:
        raise ValueError("Choose valid daylight settings.")
    if value["mode"] not in ("real", "cycle", "manual", "original"):
        raise ValueError("Choose a daylight mode.")
    if not isinstance(value["city"], str) or not CITY.fullmatch(value["city"]):
        raise ValueError("Choose a daylight city.")
    for field, low, high in (("minutes", 0, 1439), ("duration", 15, 86400), ("anchor", 0, 4102444800000)):
        if type(value[field]) is not int or not low <= value[field] <= high:
            raise ValueError("Choose a valid daylight time.")
    if type(value["motion"]) is not bool:
        raise ValueError("Choose whether to animate the banner.")
    return value.copy()


def validate(selection):
    if not isinstance(selection, dict):
        raise ValueError("Choose appearance settings.")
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
    for key, label in PERCENTAGES.items():
        if key in selection:
            percent = selection[key]
            if type(percent) is not int or not 0 <= percent <= 200:
                raise ValueError(f"Choose a whole number from 0% to 200% for {label}.")
            validated[key] = percent
    if selection.get("daylight") is not None:
        validated["daylight"] = _daylight(selection["daylight"])
    return validated


def current(db):
    setting = db.execute("SELECT value FROM workspace_settings WHERE key='appearance'").fetchone()
    if setting is not None:
        try:
            return validate(json.loads(setting["value"]))
        except (TypeError, ValueError):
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


def _favorite_name(value):
    name = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(name) <= 48 or re.search(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", name):
        raise ValueError("Enter a favorite name with 1 to 48 characters on one line.")
    return name


def _comparable(selection):
    # An untouched slider and a slider returned to 100% describe the same look.
    normalized = {key: 100 for key in PERCENTAGES}
    normalized.update(selection)
    for key in ("backdrop", "accent"):
        if normalized[key]:
            normalized[key] = normalized[key].lower()
    return normalized


def favorites(db):
    rows = db.execute("SELECT key,value FROM workspace_settings WHERE key GLOB ? ORDER BY rowid DESC",
                      (FAVORITE_PREFIX + "*",))
    result = []
    for key, value in rows:
        identifier = key[len(FAVORITE_PREFIX):]
        if not re.fullmatch(r"[0-9a-f]{32}", identifier):
            continue
        try:
            item = json.loads(value)
            result.append(dict(id=identifier, name=_favorite_name(item["name"]),
                               selection=validate(item["selection"])))
        except (KeyError, TypeError, ValueError, RecursionError):
            # A damaged entry must not prevent loading the workspace or other favorites.
            continue
    return result


def change_favorites(db, payload):
    if payload.get("action") == "add" and set(payload) == {"action", "name", "selection"}:
        name = _favorite_name(payload["name"])
        selection = validate(payload["selection"])
        # Serialize duplicate checks and insertion across tabs. The request owns the transaction.
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        saved = favorites(db)
        if any(item["name"].casefold() == name.casefold() for item in saved):
            raise ValueError("That favorite name is already in use. Choose a different name.")
        look = _comparable(selection)
        for item in saved:
            if _comparable(item["selection"]) == look:
                raise ValueError(f'Already saved as “{item["name"]}”.')
        identifier = uuid4().hex
        entry = dict(name=name, selection=selection)
        db.execute("INSERT INTO workspace_settings(key,value) VALUES (?,?)",
                   (FAVORITE_PREFIX + identifier, json.dumps(entry)))
        return [dict(id=identifier, **entry), *saved]
    if payload.get("action") == "remove" and set(payload) == {"action", "id"}:
        identifier = payload["id"]
        if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier):
            raise ValueError("Choose a saved favorite.")
        deleted = db.execute("DELETE FROM workspace_settings WHERE key=?", (FAVORITE_PREFIX + identifier,))
        if not deleted.rowcount:
            raise ValueError("That favorite is no longer available. Reload your favorites.")
        return favorites(db)
    raise ValueError("Choose a favorite to save or remove.")

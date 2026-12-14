"""One passive reading position in the selected library, shared by its local clients."""

import json
import re
from urllib.parse import parse_qsl


# Never replay a command, review prompt, folder picker, draft or discovery scan.
ROUTES = re.compile(
    r"#(?:overview|storage|recovery|scan|inbox|search|images|codex-folders|thread/[0-9]{1,19}|"
    r"conversations(?:/codex|/chatgpt)?|(?:projects|chatgpt)(?:/[A-Za-z0-9_-]{1,80})?|"
    r"(?:project|assigned|codex-folder)/[A-Za-z0-9_-]{1,80})"
)
FILTERS = {
    "#search": {"page": 5, "q": 150},
    "#assigned": {"page": 5},
    "#inbox": {"page": 5},
    "#images": {"project": 80, "album": 86, "q": 150},
    "#conversations": {"sort": 20, "q": 150, "layout": 5, "from": 10, "through": 10},
}
LIMITS = {"y": (0, 40_000_000), "navigation": (0, 100_000), "folders": (0, 1_000_000),
          "pages": (1, 100), "offset": (-40_000_000, 40_000_000)}


def check_hash(value):
    if not isinstance(value, str) or len(value) > 4096 or not value.isascii():
        raise ValueError
    path, _, query = value.partition("?")
    if not ROUTES.fullmatch(path) or path in {"#projects/new", "#codex-folder/new"}:
        raise ValueError
    if not query:
        return
    if not re.fullmatch(r"[A-Za-z0-9._~*%+&=-]+", query):
        raise ValueError
    allowed = FILTERS.get(path.split("/")[0], {})
    seen = set()
    for name, data in parse_qsl(query, strict_parsing=True, keep_blank_values=True, max_num_fields=5):
        if name not in allowed or name in seen or len(data) > allowed[name] or "\x00" in data:
            raise ValueError
        seen.add(name)


def checked(view):
    if not isinstance(view, dict) or not view.keys() <= LIMITS.keys() | {"hash", "back", "anchor"}:
        raise ValueError
    check_hash(view.get("hash"))
    if "back" in view:
        check_hash(view["back"])
        if not view["hash"].startswith("#thread/") or not view["back"].startswith("#conversations"):
            raise ValueError
    if "anchor" in view and (not isinstance(view["anchor"], str)
                             or not re.fullmatch("[a-f0-9]{1,64}", view["anchor"])):
        raise ValueError
    for name, (low, high) in LIMITS.items():
        if name in view and (type(view[name]) is not int or not low <= view[name] <= high):
            raise ValueError
    return view


def current(db):
    row = db.execute("SELECT value FROM workspace_settings WHERE key='last_view'").fetchone()
    if row:
        try:
            return checked(json.loads(row[0]))
        except (ValueError, TypeError, RecursionError):
            # Obsolete preferences must never stop the library from opening.
            return None
    return None


def save(db, view):
    db.execute("INSERT OR REPLACE INTO workspace_settings(key,value) VALUES('last_view',?)",
               (json.dumps(checked(view), separators=(",", ":")),))
    return {"saved": True}

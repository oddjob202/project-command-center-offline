"""Normalize selected ChatGPT JSON files into searchable local records."""

import hashlib
import json
import math
import re
from datetime import datetime

MAX_IMPORT = 64 * 1024 * 1024
MASK = "[redacted]"
SECRET_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"-----BEGIN [^-\r\n]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-\r\n]*PRIVATE KEY-----|\Z)",
        r"\b(?:sk-(?:proj-|ant-)?[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{15,}|github_pat_[a-z0-9_]{15,}|xox[baprs]-[a-z0-9-]{12,}|(?:AKIA|ASIA)[0-9A-Z]{16})\b",
        r"\beyJ[a-z0-9_-]+\.eyJ[a-z0-9_-]+\.[a-z0-9_-]+\b",
        r"\bbearer[ \t]+[a-z0-9_.+/=-]{8,}",
        r"\b(?:https?|ssh|postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s/@:]+:[^\s/@]+@",
        r"""\b(?:[a-z0-9]+[-_])*(?:api[-_ ]?key|access[-_ ]?token|refresh[-_ ]?token|client[-_ ]?secret|password|passwd|secret|token)["']?[ \t]*[:=][ \t]*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)""",
    )
)


def redact(value):
    for pattern in SECRET_PATTERNS:
        value = pattern.sub(MASK, value)
    return value.encode("utf-8", errors="replace").decode("utf-8").replace("\x00", "")


def timestamp(value):
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            try:
                value = datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except (ValueError, OverflowError, OSError):
                return 0
    if type(value) not in (int, float) or not 0 < value < 253402300800000 or not math.isfinite(value):
        return 0
    if value > 253402300800:
        value /= 1000
    return int(value)


def visible_message(message):
    if not isinstance(message, dict):
        return None
    author = message.get("author")
    role = author.get("role") if isinstance(author, dict) else message.get("role")
    if role not in ("user", "assistant") or message.get("recipient") not in (None, "all"):
        return None
    metadata = message.get("metadata")
    if isinstance(metadata, dict) and (
        metadata.get("is_visually_hidden_from_conversation") or metadata.get("is_user_system_message")
    ):
        return None

    content = message.get("content")
    if isinstance(content, dict):
        if content.get("content_type") not in (None, "text", "multimodal_text"):
            return None
        parts = content.get("parts")
        if isinstance(parts, list):
            content = "\n".join(part for part in parts if isinstance(part, str))
        else:
            content = content.get("text")

    if not isinstance(content, str) or not content.strip():
        return None
    return {"role": role, "text": redact(content).strip()}


def active_messages(conversation):
    mapping = conversation.get("mapping")
    if not isinstance(mapping, dict):
        messages = conversation.get("messages")
        if not isinstance(messages, list):
            return []
        return [visible for item in messages if (visible := visible_message(item))]

    current = conversation.get("current_node")
    if not isinstance(current, str) or not isinstance(mapping.get(current), dict):
        nodes = {key: node for key, node in mapping.items() if isinstance(node, dict)}
        parents = {
            node["parent"] for node in nodes.values() if isinstance(node.get("parent"), str)
        }
        leaves = nodes.keys() - parents

        def leaf_order(key):
            message = nodes[key].get("message")
            created = timestamp(message.get("create_time")) if isinstance(message, dict) else 0
            return created, key

        current = max(leaves, key=leaf_order, default=None)

    result = []
    visited = set()
    while isinstance(current, str) and current not in visited:
        node = mapping.get(current)
        if not isinstance(node, dict):
            break
        visited.add(current)
        message = visible_message(node.get("message"))
        if message:
            result.append(message)
        current = node.get("parent")
    if isinstance(current, str) and current in visited:
        raise ValueError("Cyclic conversation mapping.")
    return result[::-1]


def normalize(conversation):
    if not isinstance(conversation, dict) or not any(
        isinstance(conversation.get(field), kind)
        for field, kind in (("mapping", dict), ("messages", list))
    ):
        raise ValueError("Missing conversation messages or mapping.")

    title = conversation.get("title")
    title = redact(title).strip()[:500] if isinstance(title, str) else ""
    messages = active_messages(conversation)
    external_id = conversation.get("conversation_id") or conversation.get("id")
    if not isinstance(external_id, str) or not external_id.strip() or len(external_id) > 200:
        first = next((message["text"] for message in messages if message["role"] == "user"), "")
        data = json.dumps([title, timestamp(conversation.get("create_time")), first], ensure_ascii=True)
        external_id = "derived-" + hashlib.sha256(data.encode("ascii")).hexdigest()
    elif redact(external_id) != external_id:
        external_id = "derived-" + hashlib.sha256(external_id.encode("utf-8", errors="replace")).hexdigest()
    return {
        "external_id": external_id,
        "title": title or "Untitled conversation",
        "updated": timestamp(conversation.get("update_time")) or timestamp(conversation.get("create_time")),
        "created": timestamp(conversation.get("create_time")),
        "archived": int(conversation.get("is_archived") is True),
        "messages": messages,
    }


def parse_export(raw):
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ValueError("Choose a valid conversation JSON file.") from error
    if isinstance(payload, dict) and "conversations" not in payload and (
            isinstance(payload.get("mapping"), dict) or isinstance(payload.get("messages"), list)):
        payload = [payload]
    elif isinstance(payload, dict):
        payload = payload.get("conversations")
    if not isinstance(payload, list):
        raise ValueError("Select a ChatGPT conversation or conversation list in JSON format.")

    rows = {}
    skipped = 0
    duplicates = 0
    for entry in payload:
        try:
            row = normalize(entry)
        except (ValueError, TypeError):
            skipped += 1
            continue
        key = row["external_id"]
        existing = rows.get(key)
        if existing:
            duplicates += 1
        if not existing or row["updated"] >= existing["updated"]:
            rows[key] = row
    return rows.values(), skipped, duplicates

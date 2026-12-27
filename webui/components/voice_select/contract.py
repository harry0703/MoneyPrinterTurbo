"""Pure validation for the browser event contract."""
import hashlib
import json


def event_revision(data):
    payload = [data["controlId"], data["value"], sorted(
        item["value"] for item in data["options"]
    ), bool(data["allowCustom"])]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=True).encode()).hexdigest()


def resolve_event(data, event, normalize_custom=None):
    current = data["value"]
    if not isinstance(event, dict) or event.get("revision") != data["revision"]:
        return current, False
    action = event.get("action")
    if action == "native":
        return current, True
    value = event.get("value")
    if not isinstance(value, str) or not value.strip():
        return current, False
    if action == "select" and any(item["value"] == value for item in data["options"]):
        return value, False
    if action == "custom" and data["allowCustom"] and normalize_custom is not None:
        normalized = normalize_custom(value)
        if isinstance(normalized, str) and normalized.strip():
            return normalized, False
    return current, False

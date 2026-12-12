"""JSON Schema based property validation and unknown-field pruning.

Rules (order 2608):
* a property that the dictionary schema does not declare is dropped, the event
  itself is still accepted and the dropped paths are reported;
* a declared property whose value does not match its schema rejects the whole
  event (reason invalid_prop_type);
* a required property that is absent rejects the whole event
  (reason missing_required_prop).
"""
from __future__ import annotations

from typing import Any

import jsonschema

from app.track.redact import will_be_redacted


class PropValidationError(Exception):
    """Raised when props violate the dictionary schema in a fatal way."""

    def __init__(self, reason: str, detail: str, field: str | None = None) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.field = field


def _properties(schema: dict[str, Any]) -> dict[str, Any]:
    props = schema.get("properties")
    return props if isinstance(props, dict) else {}


def prune_unknown(props: dict[str, Any], schema: dict[str, Any], prefix: str = "") -> tuple[dict[str, Any], list[str]]:
    """Return a copy of props without undeclared fields plus the dotted paths dropped."""
    properties = _properties(schema)
    additional = schema.get("additionalProperties", True)
    pruned: dict[str, Any] = {}
    dropped: list[str] = []
    for key, value in props.items():
        path = prefix + str(key)
        if key not in properties:
            if additional is not True:
                dropped.append(path)
                continue
            pruned[key] = value
            continue
        subschema = properties[key] or {}
        if isinstance(value, dict) and "properties" in subschema:
            pruned[key], nested = prune_unknown(value, subschema, path + ".")
            dropped.extend(nested)
        elif isinstance(value, list) and isinstance(subschema.get("items"), dict):
            item_schema = subschema["items"]
            items: list[Any] = []
            for index, item in enumerate(value):
                if isinstance(item, dict) and "properties" in item_schema:
                    clean_item, nested = prune_unknown(item, item_schema, path + "[" + str(index) + "].")
                    dropped.extend(nested)
                    items.append(clean_item)
                else:
                    items.append(item)
            pruned[key] = items
        else:
            pruned[key] = value
    return pruned, dropped


def _accepts_string(subschema: dict[str, Any]) -> bool:
    declared = subschema.get("type")
    if declared == "string":
        return True
    return isinstance(declared, list) and "string" in declared


def validate_props(props: dict[str, Any], schema: dict[str, Any]) -> None:
    """Validate props against the event schema; raise PropValidationError on failure."""
    properties = _properties(schema)
    for name in schema.get("required") or []:
        if name not in props:
            raise PropValidationError("missing_required_prop", "required property is missing: " + str(name), str(name))
    for name, value in props.items():
        if name not in properties:
            continue
        subschema = properties[name]
        try:
            jsonschema.Draft202012Validator(subschema).validate(value)
        except jsonschema.ValidationError as exc:
            if will_be_redacted(value) and _accepts_string(subschema):
                # a phone / identity-card number sent as an integer is rewritten
                # to a string mark before storage, so it is not a type error
                continue
            raise PropValidationError(
                "invalid_prop_type",
                "property " + str(name) + " does not match schema: " + exc.message,
                str(name),
            ) from exc

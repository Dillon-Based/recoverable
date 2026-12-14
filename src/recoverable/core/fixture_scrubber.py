"""Scrub Terraform JSON without depending on Terraform, AWS, or file I/O."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"
_ACCOUNT = re.compile(r"(?<!\d)\d{12}(?!\d)")


def sensitive_locations(document: Any) -> list[tuple[tuple[str | int, ...], Any, str]]:
    """Find values identified by Terraform sensitivity metadata or password type."""
    found: dict[tuple[str | int, ...], tuple[Any, str]] = {}

    def mark(value: Any, mask: Any, path: tuple[str | int, ...], kind: str) -> None:
        if mask is True:
            found[path] = (value, kind)
        elif isinstance(mask, dict) and isinstance(value, dict):
            for key, child in mask.items():
                if key in value:
                    mark(value[key], child, (*path, key), kind)
        elif isinstance(mask, list) and isinstance(value, list):
            for index, child in enumerate(mask[: len(value)]):
                mark(value[index], child, (*path, index), kind)

    def walk(node: Any, path: tuple[str | int, ...]) -> None:
        if isinstance(node, dict):
            for value_key, mask_key in (
                ("values", "sensitive_values"),
                ("value", "sensitive"),
                ("before", "before_sensitive"),
                ("after", "after_sensitive"),
            ):
                if value_key in node and mask_key in node:
                    mark(node[value_key], node[mask_key], (*path, value_key), "terraform-sensitive")
            if node.get("type") == "random_password":
                for container in ("values", "attributes"):
                    value = node.get(container)
                    if isinstance(value, dict) and "result" in value:
                        mark(value["result"], True, (*path, container, "result"), "password-result")
                instances = node.get("instances")
                if isinstance(instances, list):
                    for index, instance in enumerate(instances):
                        if isinstance(instance, dict) and isinstance(instance.get("attributes"), dict):
                            attrs = instance["attributes"]
                            if "result" in attrs:
                                mark(
                                    attrs["result"],
                                    True,
                                    (*path, "instances", index, "attributes", "result"),
                                    "password-result",
                                )
                change = node.get("change")
                if isinstance(change, dict):
                    for side in ("before", "after"):
                        value = change.get(side)
                        if isinstance(value, dict) and "result" in value:
                            mark(value["result"], True, (*path, "change", side, "result"), "password-result")
            attributes = node.get("attributes")
            paths = node.get("sensitive_attributes")
            if isinstance(attributes, (dict, list)) and isinstance(paths, list):
                for parts in paths:
                    if not isinstance(parts, list):
                        continue
                    value = attributes
                    actual: tuple[str | int, ...] = (*path, "attributes")
                    for raw in parts:
                        step = (
                            raw.get("value")
                            if isinstance(raw, dict) and raw.get("type") in ("get_attr", "index")
                            else raw
                        )
                        if (isinstance(value, dict) and isinstance(step, str) and step in value) or (
                            isinstance(value, list) and isinstance(step, int) and 0 <= step < len(value)
                        ):
                            value = value[step]
                        else:
                            break
                        actual = (*actual, step)
                    else:
                        found[actual] = (value, "terraform-sensitive")
            for key, value in node.items():
                walk(value, (*path, key))
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, (*path, index))

    walk(document, ())
    return [(path, value, kind) for path, (value, kind) in found.items()]


def sensitive_secrets(locations: list[tuple[tuple[str | int, ...], Any, str]]) -> set[str]:
    """Collect scalar values and object keys inside sensitive values."""
    secrets: set[str] = set()

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                collect(key)
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)
        elif isinstance(value, str) and value and value != REDACTED:
            secrets.add(value)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            secrets.add(str(value))

    for _, value, _ in locations:
        collect(value)
    return secrets


def scrub_terraform_json(document: Any) -> Any:
    """Return a scrubbed copy of a Terraform plan/show or state JSON value."""
    locations = sensitive_locations(document)
    paths = {path for path, _, _ in locations}
    secrets = sensitive_secrets(locations)
    ordered = sorted(secrets, key=lambda secret: (-len(secret), secret))

    def clean_string(value: str) -> str:
        for secret in ordered:
            value = value.replace(secret, REDACTED)
        return _ACCOUNT.sub("000000000000", value)

    def clean(value: Any, path: tuple[str | int, ...]) -> Any:
        if path in paths:
            return REDACTED
        if isinstance(value, dict):
            result: dict[str, Any] = {}
            for key, child in value.items():
                new_key = clean_string(key)
                base = new_key
                suffix = 2
                while new_key in result:
                    new_key = f"{base}#{suffix}"
                    suffix += 1
                result[new_key] = clean(child, (*path, key))
            return result
        if isinstance(value, list):
            return [clean(child, (*path, index)) for index, child in enumerate(value)]
        if isinstance(value, str):
            return clean_string(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if str(value) in secrets:
                return REDACTED
            if isinstance(value, int) and _ACCOUNT.fullmatch(str(value)):
                return "000000000000"
        return value

    return clean(document, ())

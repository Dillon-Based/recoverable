"""Pure validation of parsed Business Service catalogs."""

import math
import re

_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def validate_catalog(data: object) -> list[str]:
    """Return deterministic, field-specific errors; an empty list means valid."""
    errors: list[str] = []

    def error(path: str, message: str) -> None:
        errors.append(f"{path}: {message}")

    def mapping(value: object, path: str, fields: set[str]) -> dict:
        if not isinstance(value, dict):
            error(path, "must be a mapping")
            return {}
        for key in value:
            if not isinstance(key, str) or key not in fields:
                error(f"{path}.{key}", "unknown field")
        return value

    def string(value: object, path: str) -> bool:
        if not isinstance(value, str) or not value.strip():
            error(path, "must be a non-empty string")
            return False
        return True

    def positive(value: object, path: str) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and not math.isfinite(value)) or value <= 0:
            error(path, "must be a finite positive number")

    root = mapping(data, "catalog", {"components", "services"})
    components = root.get("components")
    known: set[str] = set()
    if not isinstance(components, list) or not components:
        error("components", "must be a non-empty list")
    else:
        for index, component in enumerate(components):
            path = f"components[{index}]"
            if string(component, path):
                if not _SLUG.fullmatch(component):
                    error(path, "must be a kebab-case id")
                if component in known:
                    error(path, f"duplicate Component id {component!r}")
                known.add(component)

    services = root.get("services")
    if not isinstance(services, dict) or not services:
        error("services", "must be a non-empty mapping")
        return errors
    for service_id, raw in services.items():
        path = f"services.{service_id}"
        if not isinstance(service_id, str) or not _SLUG.fullmatch(service_id):
            error(path, "Business Service id must be a kebab-case string")
        service = mapping(raw, path, {"name", "entry_point", "probe", "impact_tolerance", "dependencies"})
        string(service.get("name"), f"{path}.name")
        entry = service.get("entry_point")
        if string(entry, f"{path}.entry_point") and entry not in known:
            error(f"{path}.entry_point", f"unknown Component {entry!r}")
        probe = mapping(service.get("probe"), f"{path}.probe", {"method", "path", "timeout_s", "expect_status"})
        if probe.get("method") not in ("GET", "POST"):
            error(f"{path}.probe.method", "must be GET or POST")
        probe_path = probe.get("path")
        if string(probe_path, f"{path}.probe.path") and not probe_path.startswith("/"):
            error(f"{path}.probe.path", "must start with /")
        positive(probe.get("timeout_s"), f"{path}.probe.timeout_s")
        statuses = probe.get("expect_status")
        if not isinstance(statuses, list) or not statuses or any(type(s) is not int or not 100 <= s <= 599 for s in statuses):
            error(f"{path}.probe.expect_status", "must be a non-empty list of HTTP status codes")
        tolerance = mapping(service.get("impact_tolerance"), f"{path}.impact_tolerance", {"seconds", "label"})
        positive(tolerance.get("seconds"), f"{path}.impact_tolerance.seconds")
        string(tolerance.get("label"), f"{path}.impact_tolerance.label")
        dependencies = service.get("dependencies")
        if not isinstance(dependencies, dict) or not dependencies:
            error(f"{path}.dependencies", "must be a non-empty mapping")
            continue
        for component, raw_dependency in dependencies.items():
            dep_path = f"{path}.dependencies.{component}"
            if not isinstance(component, str) or component not in known:
                error(dep_path, "unknown Component")
            dependency = mapping(raw_dependency, dep_path, {"critical", "noncritical_reason"})
            critical = dependency.get("critical", True)
            if type(critical) is not bool:
                error(f"{dep_path}.critical", "must be a boolean")
            if critical is False:
                string(dependency.get("noncritical_reason"), f"{dep_path}.noncritical_reason")
            elif "noncritical_reason" in dependency:
                string(dependency["noncritical_reason"], f"{dep_path}.noncritical_reason")
        if isinstance(entry, str) and entry not in dependencies:
            error(f"{path}.entry_point", "must also be a dependency")
    return errors

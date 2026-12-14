"""Parse a Business Service Catalog: field-specific errors, or the Catalog model (`core.model.catalog`)."""

import math
import re
from typing import Literal, TypeGuard, overload

from recoverable.core.model.catalog import Catalog, CompleteCatalog

_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class CatalogInvalid(ValueError):
    """The parsed `services.yaml` is not a usable Catalog; `errors` says where, one field each."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = tuple(errors)


@overload
def parse_catalog(data: object) -> CompleteCatalog: ...
@overload
def parse_catalog(data: object, *, complete: Literal[True]) -> CompleteCatalog: ...
@overload
def parse_catalog(data: object, *, complete: Literal[False]) -> Catalog: ...
@overload
def parse_catalog(data: object, *, complete: bool) -> Catalog: ...
def parse_catalog(data: object, *, complete: bool = True) -> Catalog:
    """The Catalog in `data` (parsed YAML), its Business Services in id order; raise CatalogInvalid listing every error.

    With `complete=False` a Business Service may lack its Probe or Impact Tolerance, as only the Resilience Check allows.
    """
    errors = _errors(data) if complete else _incomplete_errors(data)
    if errors or not isinstance(data, dict):  # every non-mapping has an error
        raise CatalogInvalid(errors or ["catalog: must be a mapping"])
    model = CompleteCatalog if complete else Catalog
    return model.model_validate(
        {
            "components": tuple(data["components"]),
            "services": {
                service_id: {"id": service_id, **data["services"][service_id]}
                for service_id in sorted(data["services"])
            },
        }
    )


def _errors(data: object) -> list[str]:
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

    def string(value: object, path: str) -> TypeGuard[str]:
        if not isinstance(value, str) or not value.strip():
            error(path, "must be a non-empty string")
            return False
        return True

    def positive(value: object, path: str) -> None:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value))
            or value <= 0
        ):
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
        service = mapping(
            raw, path, {"name", "entry_point", "probe", "impact_tolerance", "dependencies", "does_not_call"}
        )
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
        if (
            not isinstance(statuses, list)
            or not statuses
            or any(type(s) is not int or not 100 <= s <= 599 for s in statuses)
        ):
            error(f"{path}.probe.expect_status", "must be a non-empty list of HTTP status codes")
        tolerance = mapping(service.get("impact_tolerance"), f"{path}.impact_tolerance", {"seconds", "label"})
        positive(tolerance.get("seconds"), f"{path}.impact_tolerance.seconds")
        string(tolerance.get("label"), f"{path}.impact_tolerance.label")
        dependencies = service.get("dependencies", {})
        if not isinstance(dependencies, dict):
            error(f"{path}.dependencies", "must be a mapping")
            dependencies = {}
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
        does_not_call = service.get("does_not_call", {})
        if not isinstance(does_not_call, dict):
            error(f"{path}.does_not_call", "must be a mapping")
            continue
        for component, reason in does_not_call.items():
            opt_out_path = f"{path}.does_not_call.{component}"
            if not isinstance(component, str) or component not in known:
                error(opt_out_path, "unknown Component")
            if component == entry:
                error(opt_out_path, "is the entry point, which is always called")
            if component in dependencies:
                error(opt_out_path, "is also in dependencies")
            string(reason, opt_out_path)
    return errors


def _incomplete_errors(data: object) -> list[str]:
    """`_errors`, less those about a Business Service's absent Probe or Impact Tolerance."""
    services = data.get("services") if isinstance(data, dict) else None
    absent = tuple(
        f"services.{service_id}.{field}"
        for service_id, service in (services.items() if isinstance(services, dict) else ())
        if isinstance(service, dict)
        for field in ("probe", "impact_tolerance")
        if field not in service
    )
    return [e for e in _errors(data) if not any(e.startswith(prefix) for prefix in absent)]

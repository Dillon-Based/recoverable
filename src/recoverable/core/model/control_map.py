"""The Control Map: which record kinds evidence which Controls, and why."""

import datetime
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Strict,
    StrictBool,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

Text = Annotated[str, StringConstraints(pattern=r"\S")]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class LinkCondition(_Frozen):
    """When a link applies; strict, so a quoted "false" cannot pass for a boolean."""

    third_party_target: StrictBool


class Verification(_Frozen):
    """The primary source a link was checked against, and when it was signed off."""

    source: Text
    # Strict, so a number cannot pass for a date as a timestamp.
    date: Annotated[datetime.date, Strict()]


class ControlLink(_Frozen):
    # A closed set: a misspelt kind would match nothing and leave records unstamped.
    record_kind: Literal["discovery", "experiment", "forecast"]
    control: Text
    rationale: Text
    citation: Text
    verified_against: Verification
    when: LinkCondition | None = None  # None: the link always applies

    # Runs only when `when` is written, so a bare `when:` is refused, not ignored.
    @field_validator("when", mode="before")
    @classmethod
    def _only_a_condition_on_an_experiment(cls, when: object, info: ValidationInfo) -> object:
        if when is None:
            raise ValueError("must not be empty")
        if info.data.get("record_kind") != "experiment":
            raise ValueError("allowed only on experiment links")
        return when


class Framework(_Frozen):
    framework_id: Text
    allowlist: tuple[Text, ...]
    links: tuple[ControlLink, ...]

    # Records are immutable, so a bad id must be refused before it can be stamped.
    @model_validator(mode="after")
    def _control_ids_are_qualified_and_allowlisted(self) -> Self:
        prefix = f"{self.framework_id}:"
        for control in self.allowlist:
            if not (control.startswith(prefix) and control.removeprefix(prefix).strip()):
                raise ValueError(f"allowlist: {control!r} is not '{prefix}<local id>'")
        for link in self.links:
            if link.control not in self.allowlist:
                raise ValueError(f"links: control {link.control!r} is not in the allowlist")
        return self


class ControlMap(_Frozen):
    version: Text
    frameworks: tuple[Framework, ...]

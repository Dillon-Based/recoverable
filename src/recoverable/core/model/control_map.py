"""The Control Map: which record kinds evidence which Controls, and why."""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    StrictBool,
    StringConstraints,
    ValidationInfo,
    field_validator,
)

Text = Annotated[str, StringConstraints(pattern=r"\S")]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class LinkCondition(_Frozen):
    """When a link applies; strict, so a quoted "false" cannot pass for a boolean."""

    third_party_target: StrictBool


class ControlLink(_Frozen):
    # A closed set: a misspelt kind would match nothing and leave records unstamped.
    record_kind: Literal["discovery", "experiment"]
    control: Text
    rationale: Text
    citation: Text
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


class ControlMap(_Frozen):
    version: Text
    frameworks: tuple[Framework, ...]

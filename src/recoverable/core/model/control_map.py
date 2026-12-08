"""The Control Map: which record kinds evidence which Controls, and why."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

Text = Annotated[str, StringConstraints(pattern=r"\S")]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ControlLink(_Frozen):
    # A closed set: a misspelt kind would match nothing and leave records unstamped.
    record_kind: Literal["discovery", "experiment"]
    control: Text
    rationale: Text
    citation: Text


class Framework(_Frozen):
    framework_id: Text
    allowlist: tuple[Text, ...]
    links: tuple[ControlLink, ...]


class ControlMap(_Frozen):
    version: Text
    frameworks: tuple[Framework, ...]

"""The Change Cost Forecast of one proposed change (AD-6, AD-11), and the tier data the `change-risk-tier` Policy reads.

`Forecast`'s canonical JSON is the one contract the comment renders from and the Change Forecast Record carries.
"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, Strict, StrictStr, model_validator
from pydantic.json_schema import GenerateJsonSchema

from recoverable.core.model.types import VersionOne

Tier = Literal["low", "medium", "high"]
_NonEmpty = Annotated[StrictStr, Field(min_length=1)]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Signal(_Frozen):
    """One reason the `change-risk-tier` Policy gave for the tier, such as a replace of a stateful resource."""

    id: _NonEmpty
    message: _NonEmpty


class Forecast(_Frozen):
    """The Change Risk Tier of the planned change, the signals that set it, and the Policy version that scored it."""

    change_risk_tier_version: _NonEmpty
    tier: Tier
    signals: tuple[Signal, ...]


class TierData(BaseModel):
    """`policies/change-risk-tier.yaml`: the stateful resource types and, per type, the attributes that force a replace."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Annotated[VersionOne, Strict()]  # so `true` is refused
    stateful_types: tuple[_NonEmpty, ...]
    force_replace: dict[_NonEmpty, tuple[_NonEmpty, ...]]

    @model_validator(mode="after")
    def _force_replace_types_are_stateful(self) -> Self:
        unknown = sorted(set(self.force_replace) - set(self.stateful_types))
        if unknown:
            raise ValueError(f"force_replace: {', '.join(unknown)} not in stateful_types")
        return self


def forecast_schema() -> dict[str, object]:
    """The JSON Schema of the Forecast's canonical JSON."""
    return {"$schema": GenerateJsonSchema.schema_dialect, **Forecast.model_json_schema()}

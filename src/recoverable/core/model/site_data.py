"""The `site-data.json` document: the one export the report page and the dashboard share."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from recoverable.core.model.graph import Basis
from recoverable.core.model.types import KebabId, UtcDatetime, VersionOne

Status = Literal["Untested", "Passing", "Failing", "Stale"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class GraphStamp(_Frozen):
    basis: Basis
    as_of: UtcDatetime


class Coverage(_Frozen):
    """Passing Critical Dependencies out of all of them; `text` is the display form, such as `8/9`."""

    passing: int
    total: int
    text: str


class Evidence(_Frozen):
    record_id: str
    recorded_at: UtcDatetime


class DependencyView(_Frozen):
    component: KebabId
    status: Status
    evidence: Evidence | None


class BusinessServiceView(_Frozen):
    id: KebabId
    name: str
    coverage: Coverage
    dependencies: tuple[DependencyView, ...]


class SiteData(_Frozen):
    schema_version: VersionOne
    as_of: UtcDatetime
    graph: GraphStamp
    coverage: Coverage
    business_services: tuple[BusinessServiceView, ...]

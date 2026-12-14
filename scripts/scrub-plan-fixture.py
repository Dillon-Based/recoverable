"""Scrub `terraform show -json` plan output into a committed fixture.

scrub-plan-fixture.py RAW_PLAN FIXTURE
"""

import json
import sys
from pathlib import Path

from recoverable.core.canonical import canonical_json_bytes
from recoverable.core.fixture_scrubber import REDACTED, scrub_terraform_json

plan = json.loads(Path(sys.argv[1]).read_bytes())
# Holds the data sources read during the plan, the caller identity among them.
plan.pop("prior_state", None)
# The provider marks every SSM parameter value sensitive, and the scrubber redacts
# each copy of a sensitive string. A plain `String` parameter holds a setting such
# as "ok", which is also part of ordinary words, so redact it in place beforehand.
planned = [
    resource.get("values")
    for resource in plan["planned_values"]["root_module"]["resources"]
    if resource["type"] == "aws_ssm_parameter"
]
changed = [
    resource["change"].get("after")
    for resource in plan.get("resource_changes", [])
    if resource["type"] == "aws_ssm_parameter"
]
for values in planned + changed:
    if values and values.get("type") == "String" and values.get("value") is not None:
        values["value"] = REDACTED
Path(sys.argv[2]).write_bytes(canonical_json_bytes(scrub_terraform_json(plan)))

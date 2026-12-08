"""Extract and scrub the plan emitted by terraform test -json -verbose.

    scrub-estate-plan.py TEST_OUTPUT FIXTURE [LAYER]

LAYER is the directory under infra/ that the test ran in; it defaults to `estate`.
"""
import hashlib
import json
import sys
from pathlib import Path

from recoverable.core.fixture_scrubber import scrub_terraform_json

root = Path(__file__).resolve().parents[1]
layer = root / "infra" / (sys.argv[3] if len(sys.argv) > 3 else "estate")
with Path(sys.argv[1]).open() as source:
    plan = next(item["test_plan"] for item in map(json.loads, source) if item["type"] == "test_plan")
schemas = plan.pop("provider_schemas")
used_types = {resource["type"] for resource in plan["resource_changes"] if resource["mode"] == "managed"}
aws_schemas = schemas["registry.terraform.io/hashicorp/aws"]["resource_schemas"]
plan["taggable_types"] = sorted(name for name in used_types if name in aws_schemas
                                and "tags" in aws_schemas[name]["block"]["attributes"])
# A set holding one sensitive value is marked sensitive as a whole. Left like
# that, the scrubber would treat the budget's thresholds and types as secrets and
# redact every copy of "80" or "100". Narrow the mask to the addresses.
for resource in plan["resource_changes"]:
    change = resource["change"]
    if resource["type"] == "aws_budgets_budget" and change["after_sensitive"].get("notification") is True:
        change["after_sensitive"]["notification"] = [
            {"subscriber_email_addresses": True} for _ in change["after"]["notification"]
        ]
plan = scrub_terraform_json(plan)
# The shell script is the one non-Terraform file a plan reads (estate only).
extra = [path for path in [layer / "fis-ssm-sidecar.sh"] if path.exists()]
files = sorted(layer.glob("*.tf")) + extra + [layer / "tests/fixture.tftest.hcl", layer / ".terraform.lock.hcl"]
# Added after scrubbing, which could otherwise rewrite digits inside a hash.
plan["source_sha256"] = {str(path.relative_to(layer)): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
Path(sys.argv[2]).write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n")

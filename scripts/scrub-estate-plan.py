"""Extract and scrub the plan emitted by terraform test -json -verbose."""
import hashlib
import json
import sys
from pathlib import Path

from recoverable.core.fixture_scrubber import scrub_terraform_json

root = Path(__file__).resolve().parents[1]
estate = root / "infra/estate"
with Path(sys.argv[1]).open() as source:
    plan = next(item["test_plan"] for item in map(json.loads, source) if item["type"] == "test_plan")
schemas = plan.pop("provider_schemas")
used_types = {resource["type"] for resource in plan["resource_changes"] if resource["mode"] == "managed"}
aws_schemas = schemas["registry.terraform.io/hashicorp/aws"]["resource_schemas"]
plan["taggable_types"] = sorted(name for name in used_types if name in aws_schemas
                                and "tags" in aws_schemas[name]["block"]["attributes"])
files = sorted(estate.glob("*.tf")) + [estate / "fis-ssm-sidecar.sh", estate / "tests/fixture.tftest.hcl", estate / ".terraform.lock.hcl"]
plan["source_sha256"] = {str(path.relative_to(estate)): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
Path(sys.argv[2]).write_text(json.dumps(scrub_terraform_json(plan), indent=2, sort_keys=True) + "\n")

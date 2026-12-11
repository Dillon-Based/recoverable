# Runbook: View balance

- Business Service: `view-balance`
- As of: 2026-12-10T23:56:15Z
- Graph: state, as of 2026-12-10T23:45:02Z

## Impact Tolerance

50 seconds (scaled for the demo)

## Coverage

3/3 Critical Dependencies are Passing.

## Critical Dependencies

- `api`
  - Dependency Status: Passing
  - Latest Result: 2026-12-10, Disruption Duration 0.0 s, record `01M9H5Q8HS52A6NQZ3S6KB3YE9`
  - Recovery steps:
    1. Check the `recoverable-api` ECS service: it runs two tasks, so one failed task leaves the other serving while ECS replaces it.
    2. If both tasks are down, find the stopped-task reason in the `/recoverable/api` log group and force a new deployment of the service.
    3. The `api` holds no state and only forwards to `payments-svc` and `ledger-svc`; when it answers 502 naming a peer, recover that peer instead.
- `ledger-svc`
  - Dependency Status: Passing
  - Latest Result: 2026-12-10, Disruption Duration 0.0 s, record `01M9H5XQWYTNBBBB372NHSJ5M2`
  - Recovery steps:
    1. Check the `ledger-svc` ECS service: it runs two tasks, so one failed task leaves the other serving while ECS replaces it.
    2. If both tasks are down, read the `/recoverable/ledger-svc` log group and force a new deployment of the service.
    3. A 503 `postgres unavailable` means `ledger-svc` cannot reach `postgres`; recover `postgres`.
- `postgres`
  - Dependency Status: Passing
  - Latest Result: 2026-12-10, Disruption Duration 14.3 s, record `01M9H61BZJ4DDFYYY7H9X1927M`
  - Recovery steps:
    1. `postgres` is a Multi-AZ RDS instance: if the primary fails, RDS fails over to the standby in the other Availability Zone, which takes a few minutes.
    2. While it fails over, `ledger-svc` answers 503 `postgres unavailable`; no action is needed on the services, which reconnect on their own.
    3. If the instance stays unavailable after failover, check its events in the RDS console and escalate to the database owner.

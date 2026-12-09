# Runbook: Make a payment

- Business Service: `make-a-payment`
- As of: 2026-12-09T22:12:35Z
- Graph: state, as of 2026-12-09T16:43:09Z

## Impact Tolerance

50 seconds (scaled for the demo)

## Coverage

5/6 Critical Dependencies are Passing.

## Critical Dependencies

- `api`
  - Dependency Status: Passing
  - Latest Result: 2026-12-09, Disruption Duration 0.0 s, record `01M9EB833E2B9SVXRGS3V9ZF38`
  - Recovery steps:
    1. Check the `recoverable-api` ECS service: it runs two tasks, so one failed task leaves the other serving while ECS replaces it.
    2. If both tasks are down, find the stopped-task reason in the `/recoverable/api` log group and force a new deployment of the service.
    3. The `api` holds no state and only forwards to `payments-svc` and `ledger-svc`; when it answers 502 naming a peer, recover that peer instead.
- `card-network`
  - Dependency Status: Passing
  - Latest Result: 2026-12-09, Disruption Duration 0.0 s, record `01M9EDR050CK16GA9R08MR45P1`
  - Recovery steps:
    1. `card-network` is a third-party dependency, reached through the `card-network` stub service and its availability switch; there is nothing to fail over to.
    2. While it is unavailable, `payments-svc` accepts payments as `pending_authorization` (HTTP 202) instead of settling them.
    3. When the switch reads `ok` again, `payments-svc` settles the pending payments itself; confirm none remain pending through `ledger-svc`.
- `ledger-svc`
  - Dependency Status: Passing
  - Latest Result: 2026-12-09, Disruption Duration 0.0 s, record `01M9EBK7ZTV4BB7V5C3W8P7DAH`
  - Recovery steps:
    1. Check the `ledger-svc` ECS service: it runs two tasks, so one failed task leaves the other serving while ECS replaces it.
    2. If both tasks are down, read the `/recoverable/ledger-svc` log group and force a new deployment of the service.
    3. A 503 `postgres unavailable` means `ledger-svc` cannot reach `postgres`; recover `postgres`.
- `payments-svc`
  - Dependency Status: Passing
  - Latest Result: 2026-12-09, Disruption Duration 0.0 s, record `01M9EBD62EVFNHR101BT1CJRWZ`
  - Recovery steps:
    1. Check the `payments-svc` ECS service: it runs two tasks, so one failed task leaves the other serving while ECS replaces it.
    2. If both tasks are down, read the `/recoverable/payments-svc` log group and force a new deployment of the service.
    3. A 503 `redis unavailable` means `payments-svc` cannot reach `redis`; it has no fallback, so recover `redis`.
    4. Payments recorded as `pending_authorization` while `card-network` was down are settled by `payments-svc`'s retry worker once `card-network` answers again.
- `postgres`
  - Dependency Status: Passing
  - Latest Result: 2026-12-09, Disruption Duration 17.0 s, record `01M9EC5K2KPB3ED56WB1FV585D`
  - Recovery steps:
    1. `postgres` is a Multi-AZ RDS instance: if the primary fails, RDS fails over to the standby in the other Availability Zone, which takes a few minutes.
    2. While it fails over, `ledger-svc` answers 503 `postgres unavailable`; no action is needed on the services, which reconnect on their own.
    3. If the instance stays unavailable after failover, check its events in the RDS console and escalate to the database owner.
- `redis`
  - Dependency Status: Failing
  - Latest Result: 2026-12-09, Disruption Duration 63.4 s, record `01M9EBZ07V75HQYGWSXPMAGHT2`
  - Recovery steps:
    1. `redis` is a single ElastiCache node; there is no replica and `payments-svc` has no fallback, so new payments fail with 503 `redis unavailable` until it is back.
    2. Check the node's status and events in ElastiCache; a failed node is replaced by ElastiCache.
    3. Nothing needs restarting on the services: `payments-svc` accepts payments again once `redis` answers.

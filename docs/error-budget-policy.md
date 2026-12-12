# Error budget policy

This policy says what the builder does when a Pipeline SLO runs out of error budget. The Resilience Check comment links here when it does.

## Scope

The three Pipeline SLOs in [`slo/slos.yaml`](../slo/slos.yaml): `check-latency`, `check-success` and `evidence-freshness`. Each has a target and a rolling window. Its error budget is the share of bad events the target allows over that window. The figures come from `core.slo.evaluate` over the SLI points in `slo/sli/`. Nothing else computes them.

## Trigger

The policy applies while any of the three SLOs has a remaining error budget of 0 at the check's `as_of`, which is the head commit time of the pull request. One exhausted SLO is enough.

SLI points are harvested once a day, so the budget the check sees can lag the latest runs by up to a day.

Seeded points count like any other point. When an exhausted SLO's window includes seeded points, the comment labels it seeded, so a reader can tell a demonstration history from a measured one.

## Response

While the budget is exhausted:

- Changes to `policies/` and to `slo/slos.yaml` are frozen. A pull request must not loosen the Policies or the SLO targets that judge the pipeline while the pipeline is failing them.
- Reliability work on the Resilience Check comes first: the latency, failures or stale evidence that spent the budget are fixed before new features.

## Lift

The freeze lifts as soon as every remaining budget is above 0 again. There is no recovery threshold above 0.

## Enforcement

The policy is advisory. The comment's Error budget section never changes the check's exit code and never blocks a merge. The builder follows the policy by choice and the comment keeps it visible.

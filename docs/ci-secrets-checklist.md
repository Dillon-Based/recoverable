# CI secrets checklist

## `test.yml` (PR quality gate)

| Name | Kind | Needed? | Notes |
| --- | --- | --- | --- |
| `GITHUB_TOKEN` | automatic | yes | Provided by Actions; scoped to `contents: read` (+ `pull-requests: read` for gitleaks) |
| `GITLEAKS_LICENSE` | secret | **no** | Only for organisation-owned repos. If the repo moves to an org, add it as a repo secret |
| AWS credentials | — | **never** | The PR gate is testable without AWS by design (PRD §7). Do not add AWS keys or role ARNs to this workflow |

There is nothing to configure before the first run.

## Repository settings to check once

- [ ] Settings → Actions → General → Workflow permissions: **Read repository contents** (the workflow asks for no more)
- [ ] Branch protection on `main`: require `import contract (AD-1)`, `pytest (non-live)` and `secret scan (AD-15)`
- [ ] Optional: Dependabot for `github-actions` to bump the pinned SHAs

## AWS identity

Workflows that reach AWS use short-lived OIDC credentials only (AD-12,
epic-sample-estate R4/R11). Their inputs are role ARNs stored as repository
**variables**, not secrets, and the bootstrap layer creates the roles:

- `recoverable-forecast` trusts only the repository subject on `ref:refs/heads/main` and shares the check role’s plan reads
- `recoverable-check`: read-only, trusted for `pull_request`; used by `resilience-check.yml`
- `recoverable-experiment`: trusted only for the `experiments` environment

Set up once, for `aws-oidc.yml`:

- [ ] Settings → Environments → New environment `experiments`. Under **Deployment branches and tags** choose **Selected branches and tags** and add only `main`. Do this before applying bootstrap: a workflow that names a missing environment creates it with no restriction
- [ ] Apply bootstrap (see `docs/operator-guide.md`)
- [ ] Settings → Secrets and variables → Actions → Variables: add `AWS_EXPERIMENT_ROLE_ARN` with the output of `terraform -chdir=infra/bootstrap output -state="$STATE" -raw experiment_role_arn`
- [ ] After merge: Actions → `aws-oidc` → **Run workflow** on `main`. It prints the assumed `recoverable-experiment` role

Set up once more, for `experiment.yml` (it reuses the environment and the variable above):

- [ ] `main` must let `github-actions[bot]` push directly. If `main` is branch-protected, add the bot to the bypass list, or the workflow cannot commit the record
- [ ] After merge, with the estate up: Actions → `experiment` → **Run workflow** on `main` with `component` = `card-network`. One `evidence/ledger/*-experiment-*.jsonl` and the affected Runbooks appear on `main`

Set up once, for `sli.yml` (it uses no AWS role, variable or secret, only the run's own `github.token`):

- [ ] `main` must let `github-actions[bot]` push directly (the same bypass as for `experiment.yml`), or the workflow cannot commit the day's file
- [ ] Settings → Actions → General → Workflow permissions: the workflow asks for `actions: read` and `contents: write` itself, so the repository default can stay read-only
- [ ] After merge: Actions → `sli` → **Run workflow** on `main`. One `slo/sli/<yesterday>.jsonl` appears on `main` and Pages rebuilds; a second run makes no commit

The ARN contains the account id. It is not a credential, but a variable is not
masked, so it can show in this public repository's run logs.

Set up once, for `resilience-check.yml` (it runs on every non-fork pull request, assumes `recoverable-check` and posts one comment with the run's own `github.token`; it uses no secret):

- [ ] Apply bootstrap (see `docs/operator-guide.md`)
- [ ] Settings → Secrets and variables → Actions → Variables: add `AWS_CHECK_ROLE_ARN` with the output of `terraform -chdir=infra/bootstrap output -state="$STATE" -raw check_role_arn`
- [ ] Settings → Actions → General → Workflow permissions: the workflow asks for `pull-requests: write` itself, so the repository default can stay read-only
- [ ] Create the three tier-control labels, so a pull request can show the controls its Change Risk Tier expects (the check reads them from the API with the same `github.token`; adding or removing one re-runs it). The names are matched exactly, so create them lowercase as written: `gh label create rollback-tested --description "The rollback has been tested"`, `gh label create canary --description "Ships behind a canary"`, `gh label create deploy-window --description "Deploys in a staffed deploy window"`

## Forecast

- [ ] Apply bootstrap from the checkout containing the forecast role using the existing local state as in the [operator guide](operator-guide.md). Keep `STATE` set to that file.
- [ ] Run `aws iam get-role --role-name recoverable-forecast`. Check the audience is `sts.amazonaws.com` and the only subject is `repo:Dillon-Based@111303439/recoverable@1487421023:ref:refs/heads/main`. The compute job uses OIDC without an environment.
- [ ] Run `gh variable set AWS_FORECAST_ROLE_ARN --body "$(terraform -chdir=infra/bootstrap output -state="$STATE" -raw forecast_role_arn)"`. Compare `gh variable get AWS_FORECAST_ROLE_ARN` with the applied role ARN.
- [ ] Disable **Allow rebase merging** in Settings → General → Pull Requests. Verify `gh api repos/{owner}/{repo} --jq .allow_rebase_merge` prints `false`. Use squash or merge commits.
- [ ] Allow the Actions bot to push to main as for SLI. For missed runs and displaced writers follow [automatic forecast backfill](operator-guide.md#automatic-forecast-backfill).

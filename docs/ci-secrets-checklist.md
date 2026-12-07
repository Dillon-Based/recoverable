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

## Later workflows (not part of this setup)

Workflows that reach AWS use short-lived OIDC credentials only (AD-12,
epic-sample-estate R4/R11). Their inputs are role ARNs stored as repository
**variables**, not secrets, and the bootstrap layer creates the roles:

- `recoverable-check`: read-only, trusted for `pull_request`
- `recoverable-experiment`: trusted only for the `experiments` environment

# Agent notes

Gotchas this repo has hit. Commands, layout and conventions live in `README.md`, `tests/README.md`, `Makefile` and `GLOSSARY.md`.

## Live AWS runs

The operator runs `make demo-up`, `make test-live` and `make demo-down`, because they need an interactive `aws login` and the estate is billable. Hand over the exact commands, starting with the `cd` into the checkout that holds the branch under test.

- **Checkout:** every checkout and worktree shares one Terraform state (`recoverable/estate.tfstate` in the bootstrap bucket). `make demo-up` deploys whatever code is in the current directory and replaces the estate from any other checkout. A live run that selects 0 tests ran in a checkout without the branch's live tests.
- **Credentials for Terraform:** the pinned AWS provider (5.100) cannot read `aws login` credentials. It falls through to EC2 instance metadata (IMDS) and fails with `No valid credential sources found`. Export the login session into the shell first:

  ```sh
  aws login
  eval "$(aws configure export-credentials --format env)"
  aws sts get-caller-identity   # must print the role ARN before any make target
  ```

- **Expired exports:** exported keys outlive their session and override `aws login`, so every call fails with `Credentials were refreshed, but the refreshed credentials are still expired`. Recover with:

  ```sh
  unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_CREDENTIAL_EXPIRATION
  ```

  Then repeat the login block above. If keys expire mid-apply (the first `demo-up` waits 15-20 min on Multi-AZ RDS), refresh and run `make demo-up` again. Terraform resumes from state.

## Planning artifacts and worktrees

- **Planning files:** `_bmad/` and `_bmad-output/` are gitignored and exist only in the main checkout (`~/Code/recoverable`). A worktree has no copy. Ticket plans belong at their `_bmad-output/...` path in the main checkout. A session that cannot write there writes the plan to the same relative path in its worktree and gives the user the `cp` command to move it back.
- **Story branches:** start each story from `main`, then confirm with `git log main` that the stories in its `after` list are merged. A worktree created for one task can predate stories merged since.

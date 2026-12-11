"""Map pytest phase reports to the live verification statuses."""

def status_of(phases: dict[str, str]) -> str:
    """One test's status from its pytest phase outcomes (`setup`, `call`, `teardown`).

    A setup that fails (no estate, no credentials) never reached a verdict: blocked.
    A failed call or teardown is a fail; a skip at any phase is skipped.
    """
    if phases.get("setup") == "failed":
        return "blocked"
    if "skipped" in phases.values():
        return "skipped"
    if "failed" in phases.values():
        return "fail"
    return "pass" if phases.get("call") == "passed" else "blocked"

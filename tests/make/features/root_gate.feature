Feature: Never-test-twice root gate
  The repo-root make check and make quality-gates run each registered
  tool's gate only when it is affected, never re-run a gate that already
  passed for the same tree and toolchain, and fail closed when unsure.

  Scenario: A one-tool change runs only that tool
    Given a feature branch that changes only tool A
    When the root check gate runs
    Then tool A runs and tool B is reported as not affected

  Scenario: A workflow change selects its tool
    Given a feature branch that changes only tool B's workflow file
    When the root check gate runs
    Then only tool B runs

  Scenario: A toolchain change selects every tool
    Given a feature branch that changes the root Makefile
    When the root check gate runs
    Then every registered tool runs

  Scenario: An unchanged branch runs nothing
    Given a feature branch with no changes against the base
    When the root check gate runs
    Then no tool runs and the gate exits 0

  Scenario: Main and release branches run the full registered set
    Given the main branch, a release branch, or MAKE_FULL=1
    When the root check gate runs
    Then every registered tool is selected

  Scenario: An unresolvable base fails closed to the full set
    Given a base ref that does not exist
    When the root check gate runs
    Then every registered tool is selected

  Scenario: A second run on an unchanged tree is a pass-cache hit
    Given a clean tree whose check gate already passed
    When the root check gate runs again
    Then it prints pass-cache hit and does not run the tool

  Scenario: quality-gates reuses a check pass when it is an alias
    Given a clean tree whose check gate already passed
    When the root quality-gates gate runs
    Then tools whose quality-gates is check are pass-cache hits

  Scenario: The pass cache fails closed
    Given a missing, wrong, corrupt, or dirty-tree cache entry
    When the root check gate runs
    Then the tool gate runs

  Scenario: A failed gate writes no marker
    Given a tool whose gate fails
    When the root check gate runs twice
    Then the gate runs both times and the root gate exits non-zero

  Scenario: A missing required toolchain fails loudly
    Given an affected tool whose required command is not installed
    When the root check gate runs
    Then the gate exits non-zero and names the missing command

  Scenario: The flaky quarantine list is report-only
    Given a quarantine entry for a registered tool
    When the root check gate runs
    Then the entry is reported and the tool still runs

  Scenario: The decide workflow uses the approved concurrency pattern
    Given the decide workflow file
    When its concurrency block is read
    Then it groups by pull request number or run id and cancels only pull requests

  Scenario: The decide path filter is unchanged
    Given lists of changed paths
    When the decide path filter evaluates them
    Then only decide tool or decide workflow changes select the decide job

  Scenario: The pass-cache key covers the environment and tool versions
    Given a unit that passed on a clean tree
    When TZ, LANG, a PYTHON variable, or the git or make version changes
    Then the old pass is a miss and the gate runs

  Scenario: Hidden index bits count as a dirty tree
    Given a unit that passed on a clean tree
    When a file under it is marked skip-worktree or assume-unchanged and edited
    Then the gate runs and records no marker

  Scenario: Full mode ignores stored markers
    Given a stored pass marker for a unit
    When main, a release branch, or MAKE_FULL runs the gate
    Then the unit runs and the marker is not read

  Scenario: A quarantined failing unit still fails and records nothing
    Given a quarantine entry for a unit whose gate fails
    When the root check gate runs twice
    Then it exits non-zero both times and writes no marker

  Scenario: Workflows are read-only and secret-free
    Given the decide and make workflow files
    When their permissions and triggers are read
    Then permissions are contents read, with no pull_request_target and no secrets

  Scenario: A symlinked marker directory is not a hit
    Given a stored marker whose parent directory is a symlink outside the cache
    When the root check gate runs
    Then the unit runs

  Scenario: MAKE_FULL accepts the usual truthy values
    Given MAKE_FULL set to true, yes, on, or 1
    When the root check gate runs on a feature branch
    Then every registered unit is selected

  Scenario: The environment allowlist is documented
    Given the key's environment allowlist
    When scripts/make/README.md is read
    Then every allowlisted name and the excluded knobs are listed

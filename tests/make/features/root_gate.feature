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

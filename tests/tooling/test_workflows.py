# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
# SPDX-License-Identifier: Apache-2.0
"""What the workflows may do: the weekly run only reads, and CI proves the eval sandbox starts.

The workflow files are read as text (no YAML library in the test environment): a job is the
indented block under its name, a step the block that starts with `- `.
"""

import re

import pytest
from conftest import ROOT

WORKFLOWS = ROOT / ".github" / "workflows"


def read(name: str) -> str:
    return (WORKFLOWS / name).read_text()


def job_block(text: str, job: str) -> str:
    """The lines of one job (two-space indented key under `jobs:`)."""
    m = re.search(rf"^  {re.escape(job)}:\n((?:    .*\n|\n)+)", text, re.M)
    assert m, f"no job {job}"
    return m.group(0)


def step_blocks(text: str) -> list[str]:
    """Every step of every job, as its own text."""
    return re.findall(r"^      - .*\n(?:        .*\n|\n)*", text, re.M)


def step_named(text: str, fragment: str) -> str:
    found = [s for s in step_blocks(text) if fragment in s]
    assert len(found) == 1, f"{len(found)} steps contain {fragment!r}"
    return found[0]


def position(text: str, fragment: str) -> int:
    found = [i for i, s in enumerate(step_blocks(text)) if fragment in s]
    assert found, f"no step contains {fragment!r}"
    return found[0]


# --- weekly: read-only -------------------------------------------------------------------------


def test_weekly_has_no_write_permission_and_opens_no_pull_request():
    text = read("weekly.yml")
    assert not re.search(r"^\s*[\w-]+:\s*write\s*$", text, re.M), "a write permission is left"
    assert "create-pull-request" not in text and "gh pr " not in text
    assert "permissions:\n  contents: read" in text
    # no job takes a wider token than the workflow
    assert len(re.findall(r"^\s*permissions:", text, re.M)) == 1


def test_weekly_checks_the_references_for_drift_without_changing_anything():
    text = read("weekly.yml")
    assert re.search(r"^\s+- run: make references-check$", text, re.M)
    assert not re.search(r"run: make references$", text, re.M)
    assert "bump_version" not in text


def test_weekly_keeps_the_live_tests_the_links_and_the_endpoint_check():
    text = read("weekly.yml")
    assert 'pytest -q -m live -k "not ptpoint and not mars"' in text
    assert "run: make links" in text
    assert "run: make check-endpoints" in text


# --- tests: the eval sandbox starts on the hosted runner ---------------------------------------


def test_ci_installs_bubblewrap_and_allows_unprivileged_user_namespaces():
    text = read("tests.yml")
    setup = step_named(text, "apt-get install")
    assert "bubblewrap" in setup
    assert "kernel.apparmor_restrict_unprivileged_userns=0" in setup


def test_ci_runs_the_sandbox_self_test_and_lets_its_failure_fail_the_job():
    text = read("tests.yml")
    step = step_named(text, "scripts/run_evals.py --self-test")
    assert "continue-on-error" not in step and "|| true" not in step
    assert position(text, "apt-get install") < position(text, "scripts/run_evals.py --self-test")


def test_ci_does_not_let_the_real_sandbox_tests_skip():
    text = read("tests.yml")
    gate = step_named(text, "run: make all")
    assert re.search(r'^\s+REQUIRE_BWRAP: "1"$', gate, re.M)
    assert position(text, "scripts/run_evals.py --self-test") < position(text, "run: make all")


def test_the_self_test_and_make_all_run_in_the_same_job():
    text = read("tests.yml")
    job = next(
        j for j in re.findall(r"^  [a-z-]+:\n(?:    .*\n|\n)+", text, re.M) if "run: make all" in j
    )
    assert "scripts/run_evals.py --self-test" in job and "apt-get install" in job


@pytest.mark.parametrize("name", ["tests.yml", "evals.yml", "weekly.yml"])
def test_these_workflows_use_no_pull_request_target_and_no_write_permission(name):
    text = read(name)
    assert "pull_request_target" not in text
    # the one write the evals job asks for is the right to request an identity token (it writes
    # nothing to the repository or to GitHub); see the tests below
    text = (
        re.sub(r"^[ \t]*id-token: write[ \t]*\n", "", text, flags=re.M)
        if name == "evals.yml"
        else text
    )
    assert not re.search(r"^[ \t]*[\w-]+:[ \t]*write[ \t]*$", text, re.M)


# --- evals: the identity token ------------------------------------------------------------------


def test_only_the_eval_job_may_request_an_identity_token():
    holders = {
        w.name: re.findall(r"^[ \t]*id-token:.*$", w.read_text(), re.M)
        for w in sorted(WORKFLOWS.glob("*.yml"))
    }
    assert {n: h for n, h in holders.items() if h} == {"evals.yml": ["      id-token: write"]}
    # and inside evals.yml it is a job permission, never a workflow-wide one
    text = read("evals.yml")
    top = text[: text.index("\njobs:")]
    assert "id-token" not in top
    assert "id-token: write" in job_block(text, "claude")


def test_the_eval_job_asks_for_nothing_else_than_reading_the_repository_and_the_token():
    block = job_block(read("evals.yml"), "claude")
    perms = re.search(r"^    permissions:\n((?:      .*\n)+)", block, re.M)
    assert perms and perms.group(1).splitlines() == [
        "      contents: read",
        "      id-token: write",
    ]

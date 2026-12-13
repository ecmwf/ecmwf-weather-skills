# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
# SPDX-License-Identifier: Apache-2.0
"""Every pull request must carry the CLA declaration; the `cla` check fails without it."""

import re

import ensure_cla
import pytest
from conftest import ROOT

TEMPLATE = (ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text()
WORKFLOW = (ROOT / ".github" / "workflows" / "cla.yml").read_text()


def test_section_is_read_from_the_template():
    s = ensure_cla.cla_section(TEMPLATE)
    assert (
        s.startswith("## Contributor Licence Agreement") and "Contributor-License-Agreement.md" in s
    )
    assert "## Checklist" not in s


def run_check(tmp_path, body, capsys):
    f = tmp_path / "body.md"
    f.write_text(body)
    rc = ensure_cla.main(["ensure_cla.py", "--check", str(f)])
    return rc, capsys.readouterr()


def test_check_passes_for_the_template(tmp_path, capsys):
    rc, out = run_check(tmp_path, TEMPLATE, capsys)
    assert rc == 0 and out.err == ""


def test_check_passes_with_text_before_the_declaration(tmp_path, capsys):
    body = "Fixes the meteogram axis.\n\n" + ensure_cla.cla_section(TEMPLATE)
    assert run_check(tmp_path, body, capsys)[0] == 0


def test_check_accepts_windows_line_endings(tmp_path, capsys):
    f = tmp_path / "body.md"
    f.write_bytes(TEMPLATE.replace("\n", "\r\n").encode())
    assert ensure_cla.main(["ensure_cla.py", "--check", str(f)]) == 0


def test_check_ignores_trailing_whitespace_and_blank_lines(tmp_path, capsys):
    section = ensure_cla.cla_section(TEMPLATE).replace("\n", "  \n")
    body = "Fixes the axis.\n\n" + section + "\n\n  \n"
    assert run_check(tmp_path, body, capsys)[0] == 0


@pytest.mark.parametrize(
    "after",
    [
        "Notes added later.",
        "I withdraw my agreement to the terms above.",
        "## Checklist\n\n- [ ] done",
    ],
)
def test_check_fails_when_text_follows_the_declaration(tmp_path, capsys, after):
    body = "Fixes the axis.\n\n" + ensure_cla.cla_section(TEMPLATE) + "\n" + after + "\n"
    rc, out = run_check(tmp_path, body, capsys)
    assert rc != 0
    assert "last" in out.err and "after" in out.err
    assert "Edit the pull request description" in out.err
    assert out.out == ""


@pytest.mark.parametrize("body", ["", "Fixes the meteogram axis.\n"])
def test_check_fails_when_the_declaration_is_missing(tmp_path, capsys, body):
    rc, out = run_check(tmp_path, body, capsys)
    assert rc != 0
    assert "missing" in out.err
    assert ensure_cla.HEADING in out.err
    assert ".github/PULL_REQUEST_TEMPLATE.md" in out.err
    assert "Edit the pull request description" in out.err
    assert out.out == ""


def test_check_fails_when_the_declaration_is_altered(tmp_path, capsys):
    body = TEMPLATE.replace("I agree to the terms", "I do not agree to the terms")
    rc, out = run_check(tmp_path, body, capsys)
    assert rc != 0
    assert "altered" in out.err
    assert "Edit the pull request description" in out.err


def test_usage_error_without_check_flag(tmp_path, capsys):
    f = tmp_path / "body.md"
    f.write_text(TEMPLATE)
    assert ensure_cla.main(["ensure_cla.py", str(f)]) == 2
    assert ensure_cla.main(["ensure_cla.py"]) == 2


def test_workflow_is_a_read_only_pull_request_check():
    assert "pull_request_target" not in WORKFLOW
    assert re.search(
        r"^on:\n  pull_request:\n    types: \[opened, edited, reopened, synchronize\]$",
        WORKFLOW,
        re.M,
    )
    assert re.search(r"^permissions:\n  contents: read\n(?!\s+\S)", WORKFLOW, re.M)
    assert WORKFLOW.count("permissions:") == 1
    assert re.search(r"^  declaration:$", WORKFLOW, re.M)


def test_workflow_reads_the_body_from_the_event_file_and_writes_nothing():
    assert "$GITHUB_EVENT_PATH" in WORKFLOW
    assert "python3 scripts/ensure_cla.py --check" in WORKFLOW
    run_blocks = re.findall(r"run: \|\n((?:      .*\n?)+)", WORKFLOW)
    assert run_blocks
    assert not any("${{" in block for block in run_blocks)
    assert "github.event.pull_request.body" not in WORKFLOW
    assert "gh " not in re.sub(r"#.*", "", WORKFLOW)
    assert "GH_TOKEN" not in WORKFLOW and "github.token" not in WORKFLOW
    assert "secrets." not in WORKFLOW
    assert "persist-credentials: false" in WORKFLOW


def test_workflow_checks_out_the_base_commit_never_the_pull_request():
    steps = re.findall(
        r"uses: actions/checkout@\S+.*\n((?:          .*\n|        with:\n)+)", WORKFLOW
    )
    assert len(steps) == 1, "exactly one checkout step with a with: block"
    with_block = steps[0]
    refs = re.findall(r"^\s+ref: (.*)$", with_block, re.M)
    assert refs == ["${{ github.event.pull_request.base.sha }}"]
    assert "persist-credentials: false" in with_block
    code = re.sub(r"(?m)^\s*#.*$", "", WORKFLOW)
    assert "head.sha" not in code and "head.ref" not in code and "head.repo" not in code
    assert "github.sha" not in code and "refs/pull" not in code


def test_actions_are_pinned_to_full_commit_shas():
    uses = re.findall(r"uses: (\S+)", WORKFLOW)
    assert uses
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", u) for u in uses)


@pytest.mark.parametrize(
    "heading_line",
    [
        "### Contributor Licence Agreement",
        "Not agreed: ## Contributor Licence Agreement",
        " ## Contributor Licence Agreement",
    ],
)
def test_check_fails_when_the_heading_line_is_altered(tmp_path, capsys, heading_line):
    section = ensure_cla.cla_section(TEMPLATE)
    body = "Fixes the axis.\n\n" + section.replace(ensure_cla.HEADING, heading_line, 1)
    rc, out = run_check(tmp_path, body, capsys)
    assert rc != 0
    assert "altered" in out.err
    assert "Edit the pull request description" in out.err
    assert run_check(tmp_path, section.replace(ensure_cla.HEADING, heading_line, 1), capsys)[0] != 0


def test_check_passes_with_several_lines_before_the_declaration(tmp_path, capsys):
    body = "Line one.\nLine two, ends with a colon:\n" + ensure_cla.cla_section(TEMPLATE)
    assert run_check(tmp_path, body, capsys)[0] == 0

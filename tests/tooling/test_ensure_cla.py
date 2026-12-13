# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
# SPDX-License-Identifier: Apache-2.0
"""Every pull request must carry the CLA declaration, even when opened without the template."""

import ensure_cla
import pytest
from conftest import ROOT

TEMPLATE = (ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text()


def test_section_is_read_from_the_template():
    s = ensure_cla.cla_section(TEMPLATE)
    assert (
        s.startswith("## Contributor Licence Agreement") and "Contributor-License-Agreement.md" in s
    )
    assert "## Checklist" not in s


def test_appended_when_missing():
    out = ensure_cla.with_cla("Fixes the meteogram axis.", TEMPLATE)
    assert out.startswith("Fixes the meteogram axis.")
    assert out.rstrip().endswith(ensure_cla.cla_section(TEMPLATE).rstrip())


def test_empty_body_gets_the_declaration():
    assert ensure_cla.with_cla("", TEMPLATE).strip() == ensure_cla.cla_section(TEMPLATE).strip()
    assert ensure_cla.with_cla(None, TEMPLATE).strip() == ensure_cla.cla_section(TEMPLATE).strip()


def test_unchanged_when_present_so_edits_do_not_loop():
    body = ensure_cla.with_cla("text", TEMPLATE)
    assert ensure_cla.with_cla(body, TEMPLATE) == body
    assert ensure_cla.with_cla(TEMPLATE, TEMPLATE) == TEMPLATE


def test_altered_declaration_is_restored():
    body = TEMPLATE.replace("I agree to the terms", "I do not agree to the terms")
    assert ensure_cla.cla_section(TEMPLATE).strip() in ensure_cla.with_cla(body, TEMPLATE)


def test_workflow_never_runs_pull_request_code():
    wf = (ROOT / ".github" / "workflows" / "cla.yml").read_text()
    assert "pull_request_target:" in wf and "opened, edited, reopened" in wf
    assert "github.event.pull_request.base.sha" in wf
    assert "head.sha" not in wf and "head.ref" not in wf
    assert "python3 scripts/ensure_cla.py" in wf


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


def test_check_without_a_file_is_a_usage_error(capsys):
    assert ensure_cla.main(["ensure_cla.py", "--check"]) == 2
    assert ensure_cla.main(["ensure_cla.py", "--check", "a", "b"]) == 2


def test_append_mode_is_unchanged(tmp_path, capsys):
    f = tmp_path / "body.md"
    f.write_text("Fixes the axis.\n")
    assert ensure_cla.main(["ensure_cla.py", str(f)]) == ensure_cla.CHANGED
    assert capsys.readouterr().out.rstrip().endswith(ensure_cla.cla_section(TEMPLATE).rstrip())
    f.write_text(TEMPLATE)
    assert ensure_cla.main(["ensure_cla.py", str(f)]) == 0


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

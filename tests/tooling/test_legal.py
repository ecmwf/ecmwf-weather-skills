# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
# SPDX-License-Identifier: Apache-2.0
"""ECMWF open-sourcing rules (ecmwf/codex Legal/): licence files, notices, CLA in PRs."""

import re

import pytest
from conftest import ROOT

INTERGOV = (
    "In applying this licence, ECMWF does not waive the privileges and immunities\n"
    "granted to it by virtue of its status as an intergovernmental organisation\n"
    "nor does it submit to any jurisdiction."
)
CLA_URL = "https://github.com/ecmwf/codex/blob/main/Legal/Contributor-License-Agreement.md"
# Built at runtime so this file does not match its own scan.
LEGACY = ("GNU " + "General Public", "L" + "GPL", "ECMWF " + "licence agreement")
HOLDER = "European Centre for Medium-Range Weather Forecasts (ECMWF)"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def test_license_is_unmodified_apache_plus_intergovernmental_tail():
    apache = (ROOT / "LICENSES" / "Apache-2.0.txt").read_text()
    lic = (ROOT / "LICENSE").read_text()
    assert "Apache License" in apache and "Version 2.0, January 2004" in apache
    assert lic.rstrip().endswith(INTERGOV)
    body = lic[
        : lic.rindex(
            "-------------------------------------------------------------------------------"
        )
    ]
    assert _norm(body) == _norm(apache), "Apache text in LICENSE must be unmodified"


def test_notice_carries_copyright_and_intergovernmental_notice():
    notice = (ROOT / "NOTICE").read_text()
    assert f"Copyright 2026 {HOLDER}" in notice
    assert "https://www.ecmwf.int" in notice and INTERGOV in notice


def test_contributors_file_lists_people():
    text = (ROOT / "CONTRIBUTORS").read_text()
    assert "Tiago Quintino" in text


def test_reuse_toml_covers_uncommentable_files():
    t = (ROOT / "REUSE.toml").read_text()
    assert '"LICENSE"' in t and '"NOTICE"' in t and "tests/fixtures/**" in t
    assert HOLDER in t and "Apache-2.0" in t


def test_no_legacy_licences_mentioned():
    for p in ROOT.rglob("*"):
        if (
            p.is_file()
            and p.suffix in (".py", ".md", ".js", ".html", ".css", ".yml", ".toml")
            and ".venv" not in p.parts
            and "evals" not in p.parts
        ):
            text = p.read_text(errors="replace")
            assert not any(b in text for b in LEGACY), p


DECLARATION = (
    "By submitting this pull request, I confirm that my contribution is made under\n"
    "the terms of the [Apache License 2.0](LICENSE) and that I have the right to\n"
    "submit it under this licence. I agree to the terms of the\n"
    f"[ECMWF Contributor Licence Agreement]({CLA_URL})."
)


def test_pr_template_ends_with_the_ecmwf_cla_declaration():
    t = (ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text()
    assert t.rstrip().endswith("## Contributor Licence Agreement\n\n" + DECLARATION)
    assert "make all" in t


def test_cla_link_points_at_the_existing_codex_file():
    # Other ECMWF repos link a lowercase file name that does not exist in ecmwf/codex.
    assert CLA_URL.endswith("/Legal/Contributor-License-Agreement.md")


def test_contributing_security_and_conduct_exist():
    assert CLA_URL in (ROOT / "CONTRIBUTING.md").read_text()
    assert "support.ecmwf.int" in (ROOT / "SECURITY.md").read_text()
    assert (ROOT / "CODE_OF_CONDUCT.md").exists()


def test_claude_md_is_a_symlink_to_agents_md():
    c = ROOT / "CLAUDE.md"
    assert c.is_symlink() and c.resolve() == (ROOT / "AGENTS.md").resolve()


def test_readme_has_maturity_badge_support_and_licence():
    r = (ROOT / "README.md").read_text()
    assert "Project%20Maturity/emerging_badge.svg" in r
    assert "This software is **Emerging**" in r
    assert "support.ecmwf.int" in r and "best-effort" in r.lower()
    assert INTERGOV.replace("\n", " ") in r.replace("\n", " ")


def test_github_actions_are_pinned_to_commit_shas():
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        for ref in re.findall(r"uses:\s*(\S+)", wf.read_text()):
            pinned = re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref)
            assert pinned, f"{wf.name}: {ref} is not pinned to a commit SHA"


def test_codeowners_assigns_the_maintainer():
    text = (ROOT / ".github" / "CODEOWNERS").read_text()
    rules = [ln.split() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert ["*", "@tlmquintino"] in rules


EVALS = (ROOT / ".github" / "workflows" / "evals.yml").read_text()


def _steps(text: str) -> list[str]:
    """Each step of the workflow as its own text."""
    return re.findall(r"^      - .*\n(?:        .*\n|\n)*", text, re.M)


def _step(fragment: str) -> str:
    found = [s for s in _steps(EVALS) if fragment in s]
    assert len(found) == 1, f"{len(found)} steps contain {fragment!r}"
    return found[0]


def _index(fragment: str) -> int:
    return next(i for i, s in enumerate(_steps(EVALS)) if fragment in s)


FEDERATION_IDS = (
    "ANTHROPIC_FEDERATION_RULE_ID",
    "ANTHROPIC_ORGANIZATION_ID",
    "ANTHROPIC_SERVICE_ACCOUNT_ID",
    "ANTHROPIC_WORKSPACE_ID",
)
EVAL_STEP = "make evals"


def test_evals_workflow_runs_only_on_main_in_the_evals_environment():
    job = EVALS[EVALS.index("\njobs:") :]
    assert re.search(r"^    if: github\.ref == 'refs/heads/main'$", job, re.M)
    assert re.search(r"^    environment: evals$", job, re.M)
    # the workflow as a whole only reads; the one job asks for an identity token on top of that
    assert re.search(r"^permissions:\n  contents: read\n", EVALS, re.M)
    assert re.search(
        r"^    permissions:\n      contents: read\n      id-token: write\n(?!      )", job, re.M
    )
    assert re.findall(r"^[ \t]*([\w-]+: write)[ \t]*$", EVALS, re.M) == ["id-token: write"]


def test_evals_workflow_holds_no_stored_secret_and_no_api_key():
    assert "secrets." not in EVALS
    assert "ANTHROPIC_API_KEY" not in EVALS and "ANTHROPIC_AUTH_TOKEN" not in EVALS
    assert "EVAL_BARE" not in EVALS and "--bare" not in EVALS


def test_evals_federation_ids_come_from_environment_variables_to_the_eval_step_only():
    step = _step(EVAL_STEP)
    for name in FEDERATION_IDS:
        assert f"{name}: ${{{{ vars.{name} }}}}" in step, name
        # no other step is given an ID except the one that checks them are set
        users = [s for s in _steps(EVALS) if f"vars.{name}" in s]
        assert users == [_step("Check the federation settings"), step], name
    assert EVALS.count("vars.") == 2 * len(FEDERATION_IDS)


def test_evals_federation_settings_are_checked_before_anything_runs():
    check = _step("Check the federation settings")
    assert _index("Check the federation settings") < _index("npm install")
    assert _index("Check the federation settings") < _index("apt-get install")
    assert _index("Check the federation settings") < _index(EVAL_STEP)
    assert "environment `evals`" in check and "Variables" in check


def test_evals_workflow_never_interpolates_inputs_into_shell():
    for n, line in enumerate(EVALS.splitlines(), 1):
        if "${{" in line and "inputs" in line:
            assert re.fullmatch(r"\s+IN_[A-Z]+: \$\{\{ inputs\.[a-z]+ \}\}", line), (n, line)
    assert "github.event.inputs" not in EVALS
    # an input reaches only steps through `env:`: no run line holds an expression
    run_blocks = re.findall(r"^\s+run: .*\n(?:\s{10,}.*\n)*", EVALS, re.M)
    assert run_blocks and not any("${{" in b for b in run_blocks)
    assert re.search(r"@anthropic-ai/claude-code@\d+\.\d+\.\d+", EVALS)


def test_evals_inputs_are_validated_before_anything_else_runs():
    validate = _step("Validate inputs")
    for fragment in ("IN_MODEL", "IN_REPEAT", "IN_CASES", "evals/cases/"):
        assert fragment in validate
    assert _index("Validate inputs") < _index("npm install")
    assert _index("Validate inputs") < _index("apt-get install")
    assert _index("Validate inputs") < _index("make evals")
    assert _index("Validate inputs") < _index("Check the federation settings")


def test_evals_run_and_the_scan_share_one_step():
    step = _step(EVAL_STEP)
    assert "python3 scripts/scan_artifacts.py evals/runs" in step
    assert step.index("make evals") < step.index("scripts/scan_artifacts.py")
    assert "always()" not in step and "continue-on-error" not in step and "|| true" not in step
    # the old literal grep (which skipped when the key was empty) is gone
    assert "grep" not in EVALS


def test_evals_upload_runs_only_after_a_clean_scan():
    assert "always()" not in EVALS and "failure()" not in EVALS
    step = _step("actions/upload-artifact")
    assert re.search(r"^        if: success\(\)$", step, re.M)
    assert _index(EVAL_STEP) < _index("actions/upload-artifact")
    days = re.search(r"retention-days: (\d+)", step)
    assert days and 1 <= int(days.group(1)) <= 7
    assert "path: evals/runs/" in step


def test_evals_check_the_sandbox_before_the_evals_run():
    assert _index("apt-get install") < _index("scripts/run_evals.py --self-test")
    assert _index("scripts/run_evals.py --self-test") < _index(EVAL_STEP)
    assert "kernel.apparmor_restrict_unprivileged_userns=0" in _step("apt-get install")
    assert "bubblewrap" in _step("apt-get install")


def test_evals_install_claude_code_pinned_and_finish_its_install_explicitly():
    # `--ignore-scripts` keeps every lifecycle script off, which also skips the pinned package's
    # own postinstall (it puts the native binary in place): without the explicit step `claude`
    # would not start. The step runs that one script, then proves the binary answers.
    install = _step("npm install -g")
    assert re.search(
        r"npm install -g --ignore-scripts @anthropic-ai/claude-code@\d+\.\d+\.\d+$", install, re.M
    ), "the install is pinned to an exact version and skips lifecycle scripts"
    finish = _step("install.cjs")
    assert "claude-code/install.cjs" in finish and "claude --version" in finish
    assert finish.index("install.cjs") < finish.index("claude --version")
    assert (
        _index("npm install -g")
        < _index("install.cjs")
        < _index("scripts/run_evals.py --self-test")
    )


def test_evals_keep_the_identity_token_request_out_of_the_install_steps():
    # the request variables exist in every step of a job with `id-token: write`; the steps that
    # run third-party install code get none of them
    # The unset comes first, in the shell of the step itself: `env -u … node "$(npm root -g)/…"`
    # would run the command substitution before `env` took anything away.
    unset = "unset ACTIONS_ID_TOKEN_REQUEST_URL ACTIONS_ID_TOKEN_REQUEST_TOKEN"
    for fragment in ("npm install -g", "install.cjs"):
        step = _step(fragment)
        script = re.search(r"run: \|\n((?:          .*\n)+)", step)
        assert script, f"{fragment}: a multi-line script"
        assert script.group(1).splitlines()[0].strip() == unset, fragment
        assert "env -u" not in step, fragment
    # and the shell really keeps them from a command substitution run after the unset
    import os
    import subprocess

    probe = (
        f'{unset}\necho "[$(printenv ACTIONS_ID_TOKEN_REQUEST_TOKEN)][$(env | grep -c ACTIONS_ID)]"'
    )
    p = subprocess.run(
        ["bash", "-e", "-c", probe],
        env={
            "PATH": os.environ["PATH"],
            "ACTIONS_ID_TOKEN_REQUEST_URL": "u",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "t",
        },
        capture_output=True,
        text=True,
    )
    assert p.stdout.strip() == "[][0]"


def _check_script() -> str:
    step = _step("Check the federation settings")
    return re.search(r"run: \|\n((?:          .*\n)+)", step).group(1)


def _run_check(env: dict[str, str]):
    import os
    import subprocess

    return subprocess.run(
        ["bash", "-e", "-c", _check_script()],
        cwd=ROOT,
        env={"PATH": os.environ["PATH"], **env},
        capture_output=True,
        text=True,
    )


FEDERATION_ENV = {
    **{name: f"value-of-{name}" for name in FEDERATION_IDS},
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://pipelines.example/idtoken",
}


def test_the_federation_check_passes_when_every_setting_is_there():
    assert _run_check(FEDERATION_ENV).returncode == 0


@pytest.mark.parametrize("missing", [*FEDERATION_IDS, "ACTIONS_ID_TOKEN_REQUEST_URL"])
def test_the_federation_check_names_what_is_missing_and_where_to_set_it(missing):
    for blank in (None, ""):
        env = {k: v for k, v in FEDERATION_ENV.items() if k != missing}
        if blank is not None:
            env[missing] = blank
        p = _run_check(env)
        assert p.returncode != 0, (missing, blank)
        assert missing in p.stdout + p.stderr
        assert "Variables" in p.stdout + p.stderr and "evals" in p.stdout + p.stderr
        for present in FEDERATION_ENV.keys() - {missing}:
            assert present not in p.stdout + p.stderr, present


def _validation_script() -> str:
    step = _step("Validate inputs")
    return re.search(r"run: \|\n((?:          .*\n)+)", step).group(1)


def _validate(env: dict[str, str]):
    import os
    import subprocess

    full = {"PATH": os.environ["PATH"], **env}
    return subprocess.run(
        ["bash", "-e", "-c", _validation_script()],
        cwd=ROOT,
        env=full,
        capture_output=True,
        text=True,
    )


GOOD = {"IN_MODEL": "haiku", "IN_REPEAT": "1", "IN_CASES": "od-latest-run"}


def test_evals_validation_accepts_good_inputs():
    assert _validate(GOOD).returncode == 0
    assert _validate({**GOOD, "IN_MODEL": "opus", "IN_REPEAT": "3"}).returncode == 0
    assert _validate({**GOOD, "IN_CASES": "od-latest-run ek-humidity"}).returncode == 0


def test_evals_validation_refuses_bad_inputs():
    bad = [
        {"IN_MODEL": "gpt-6"},
        {"IN_MODEL": ""},
        {"IN_MODEL": "haiku; id"},
        {"IN_REPEAT": "0"},
        {"IN_REPEAT": "4"},
        {"IN_REPEAT": "1x"},
        {"IN_REPEAT": "1\n2"},
        {"IN_REPEAT": ""},
        {"IN_CASES": ""},
        {"IN_CASES": "   "},
        {"IN_CASES": "no-such-case"},
        {"IN_CASES": "od-latest-run;id"},
        {"IN_CASES": "od-latest-run $(id)"},
        {"IN_CASES": "OD-latest-run"},
        {"IN_CASES": "../evals/cases/od-latest-run"},
        {"IN_CASES": "*"},
        {"IN_CASES": "od-latest-run\nek-humidity"},
        {"IN_CASES": "-od-latest-run"},
    ]
    for change in bad:
        p = _validate({**GOOD, **change})
        assert p.returncode != 0, change


def test_plugin_icon_present_and_licensed():
    icon = ROOT / "plugins/ecmwf-weather/assets/ecmwf-logo.svg"
    assert icon.read_text().lstrip().startswith("<?xml") and "<svg" in icon.read_text()
    codex = __import__("json").loads(
        (ROOT / "plugins/ecmwf-weather/.codex-plugin/plugin.json").read_text()
    )
    assert codex["interface"]["logo"] == "./assets/ecmwf-icon.png"  # square, for directories
    assert "LicenseRef-ECMWF-Logo" in (ROOT / "REUSE.toml").read_text()
    assert (ROOT / "LICENSES/LicenseRef-ECMWF-Logo.txt").exists()

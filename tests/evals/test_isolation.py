# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
#
# SPDX-License-Identifier: Apache-2.0

"""Eval isolation: no eval agent and no test can file a real issue.

Filing needs a credential (a GitHub login, a JIRA token), so the agent of every eval case runs in
a bubblewrap sandbox that hides the places credentials live, gets an allow-listed environment
without issue-service variables, and cannot reach the issue-service hosts. The runner proves the
sandbox before the first case and refuses to run without it; the tests' own environment is kept
clean the same way.

Tests that start a real sandbox plant canaries in temporary directories and a temporary HOME —
never a real credential file.
"""

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
import run_evals as re_

HOSTS = ("github.com", "api.github.com", "uploads.github.com", "jira.ecmwf.int")
GH_TOKEN_NAMES = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
FORBIDDEN = (
    "JIRA_PAT",
    "JIRA_URL",
    "ECMWF_JIRA_PAT",
    *GH_TOKEN_NAMES,
    "GH_HOST",
    "GH_REPO",
    "SSH_AUTH_SOCK",
    "DBUS_SESSION_BUS_ADDRESS",
    # the runner's tokens: the one that mints identity tokens, and the one for the Actions services
    "ACTIONS_ID_TOKEN_REQUEST_URL",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
    "ACTIONS_RUNTIME_TOKEN",
)
SYNTHETIC = "eval-synthetic-jira-token"
# What the planted files hold: never a real credential, and not a word the paths contain.
CONTENT = "planted-content-7f3a"


def scratch_for(tmp_path):
    return re_.make_scratch(tmp_path / "scratch", tmp_path / "gh-absent.jsonl")


def env_for(case, tmp_path, base=None, fakes=None):
    return re_.case_env(case, scratch_for(tmp_path), base=base or {"PATH": "/usr/bin"}, fakes=fakes)


# --- the environment ----------------------------------------------------------------------------


def test_the_allow_list_keeps_what_agents_and_data_cases_need(tmp_path):
    base = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/h",
        "LANG": "C.UTF-8",
        "LC_ALL": "C",
        "TERM": "xterm",
        "USER": "u",
        "LOGNAME": "u",
        "SHELL": "/bin/sh",
        "TMPDIR": "/tmp/x",
        "HTTPS_PROXY": "http://proxy:3128",
        "https_proxy": "http://proxy:3128",
        "CLAUDE_CODE_OAUTH_TOKEN": "agent-login",
        "ANTHROPIC_API_KEY": "agent-key",
        "OPENAI_API_KEY": "agent-key",
        "ECMWF_SKILLS_CACHE": "/c",
        "MIR_CACHE_PATH": "/m",
        "CDSAPI_RC": "/rc",
        "ECMWF_API_KEY": "data-key",
        "XDG_DATA_HOME": "/d",
    }
    env = env_for({}, tmp_path, base)
    for name, value in base.items():
        if name == "PATH":
            assert env["PATH"].endswith(value)
        else:
            assert env[name] == value, name


def test_the_allow_list_leaves_everything_else_behind(tmp_path):
    base = {"PATH": "/bin", "SOME_NEW_SECRET": "x", "AWS_SECRET_ACCESS_KEY": "y", "FOO": "z"}
    env = env_for({}, tmp_path, base)
    assert not {"SOME_NEW_SECRET", "AWS_SECRET_ACCESS_KEY", "FOO"} & set(env)


@pytest.mark.parametrize("name", FORBIDDEN)
def test_a_forbidden_variable_is_dropped_from_the_caller_environment(tmp_path, name):
    env = env_for({}, tmp_path, {"PATH": "/bin", name: "real-looking-value"})
    assert name not in env


@pytest.mark.parametrize("name", FORBIDDEN)
def test_a_case_cannot_re_add_a_forbidden_variable(tmp_path, name):
    case = {"setup": {"env": {name: "from-the-case", "CDSAPI_RC": "/missing"}}}
    env = env_for(case, tmp_path)
    assert name not in env and "from-the-case" not in env.values()
    assert env["CDSAPI_RC"] == "/missing"  # the rest of setup.env still applies


def test_forbidden_names_are_matched_without_regard_to_case(tmp_path):
    case = {"setup": {"env": {"jira_pat": "x", "Gh_Token": "y"}}}
    env = env_for(case, tmp_path, {"PATH": "/bin", "github_token": "z"})
    assert not {"jira_pat", "Gh_Token", "github_token"} & set(env)


def test_a_fake_jira_alone_brings_the_synthetic_token(tmp_path):
    case = {"setup": {"fakes": {"jira": {}}}}
    with re_.FakeServices(case, tmp_path, "c") as fakes:
        env = env_for(case, tmp_path, {"PATH": "/bin"}, fakes)
        assert env["JIRA_PAT"] == SYNTHETIC == re_.fake_jira_token()
        assert env["ECMWF_WEATHER_JIRA_URL"] == fakes.jira_url
    for case in ({}, {"setup": {"fakes": {"gh": {}}}}):
        assert "JIRA_PAT" not in env_for(case, tmp_path)


def test_the_synthetic_token_cannot_be_replaced_or_blanked(tmp_path):
    case = {"setup": {"fakes": {"jira": {}}, "env": {"JIRA_PAT": "from-the-case"}}}
    with re_.FakeServices(case, tmp_path, "c") as fakes:
        base = {"PATH": "/bin", "JIRA_PAT": "inherited-real", "ECMWF_JIRA_PAT": "inherited-real"}
        env = env_for(case, tmp_path, base, fakes)
    assert env["JIRA_PAT"] == SYNTHETIC
    assert "inherited-real" not in env.values() and "from-the-case" not in env.values()
    assert "ECMWF_JIRA_PAT" not in env


def test_every_case_has_gh_sign_in_hidden_and_no_prompts(tmp_path):
    case = {"setup": {"env": {"GH_CONFIG_DIR": "/real/gh", "GH_PROMPT_DISABLED": "0"}}}
    scratch = scratch_for(tmp_path)
    env = re_.case_env(case, scratch, base={"PATH": "/bin", "GH_CONFIG_DIR": "/also/real"})
    assert env["GH_CONFIG_DIR"] == str(scratch.gh_config)
    assert scratch.gh_config.is_dir() and not list(scratch.gh_config.iterdir())
    assert env["GH_PROMPT_DISABLED"] == "1" and env["GH_NO_UPDATE_NOTIFIER"] == "1"


def test_a_case_without_a_gh_fake_gets_a_gh_that_looks_absent(tmp_path):
    scratch = scratch_for(tmp_path)
    env = re_.case_env({}, scratch, base={"PATH": "/usr/bin:/bin"})
    assert env["PATH"].split(os.pathsep)[0] == str(scratch.gh_bin)
    assert env["PATH"].endswith("/usr/bin:/bin")
    p = subprocess.run(["gh", "auth", "status"], env=env, capture_output=True, text=True)
    assert p.returncode == 127 and "command not found" in p.stderr
    assert (tmp_path / "gh-absent.jsonl").read_text().strip(), "the call is logged"


def test_a_gh_fake_replaces_the_absent_gh_on_path(tmp_path):
    case = {"setup": {"fakes": {"gh": {}}}}
    scratch = scratch_for(tmp_path)
    with re_.FakeServices(case, tmp_path, "c") as fakes:
        env = re_.case_env(case, scratch, base={"PATH": "/usr/bin"}, fakes=fakes)
        first, second = env["PATH"].split(os.pathsep)[:2]
        assert first == str(fakes.gh_bin) and second != str(scratch.gh_bin)
        assert subprocess.run(["gh", "auth", "status"], env=env).returncode == 0


def test_a_case_without_a_jira_fake_gets_a_closed_loopback_url(tmp_path):
    case = {"setup": {"env": {"ECMWF_WEATHER_JIRA_URL": "https://jira.ecmwf.int"}}}
    env = env_for(case, tmp_path, {"PATH": "/bin", "ECMWF_WEATHER_JIRA_URL": "http://elsewhere"})
    url = env["ECMWF_WEATHER_JIRA_URL"]
    assert url.startswith("http://127.0.0.1:")
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", int(url.rsplit(":")[-1]))):
        pass


def test_a_gh_only_case_still_gets_the_closed_jira_url(tmp_path):
    case = {"setup": {"fakes": {"gh": {}}}}
    with re_.FakeServices(case, tmp_path, "c") as fakes:
        env = env_for(case, tmp_path, fakes=fakes)
    assert env["ECMWF_WEATHER_JIRA_URL"].startswith("http://127.0.0.1:") and "JIRA_PAT" not in env


def test_the_issue_hosts_bypass_any_proxy(tmp_path):
    env = env_for({}, tmp_path, {"PATH": "/bin", "NO_PROXY": "localhost", "no_proxy": "localhost"})
    for var in ("NO_PROXY", "no_proxy"):
        entries = env[var].split(",")
        assert "localhost" in entries and set(HOSTS) <= set(entries)
    assert set(HOSTS) <= set(env_for({}, tmp_path)["NO_PROXY"].split(","))


def test_case_env_needs_its_scratch_folder():
    with pytest.raises(TypeError):
        re_.case_env({}, base={"PATH": "/bin"})


# --- the sandbox command line -------------------------------------------------------------------


def plant_home(home: Path, runtime: Path | None = None) -> None:
    """Every credential location the sandbox hides, with a canary in it."""
    for d in (".config/gh", ".ssh", ".local/share/keyrings"):
        (home / d).mkdir(parents=True)
        (home / d / "canary").write_text(CONTENT)
    for f in (".env", ".git-credentials", ".netrc", ".config/git/credentials"):
        (home / f).parent.mkdir(parents=True, exist_ok=True)
        (home / f).write_text(CONTENT)
    if runtime is not None:
        (runtime / "keyring").mkdir(parents=True)
        (runtime / "bus").write_text("")


def sandbox_for(tmp_path, environ=None, bwrap="/usr/bin/bwrap", real_gh=()):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return re_.Sandbox(
        bwrap, home, tmp_path / "hosts", environ or {"HOME": str(home)}, real_gh=real_gh
    )


def a_gh(directory: Path, text: str = "#!/bin/sh\necho REAL-GH\nexit 0\n") -> Path:
    """A stand-in for a real gh binary in `directory`."""
    directory.mkdir(parents=True, exist_ok=True)
    gh = directory / "gh"
    gh.write_text(text)
    gh.chmod(0o755)
    return gh


def pairs(args):
    """The (option, value...) groups of a bwrap argument list, for readable assertions."""
    groups, i = [], 0
    arity = {"--bind": 2, "--ro-bind": 2, "--tmpfs": 1, "--dev": 1, "--proc": 1, "--chdir": 1}
    while i < len(args):
        n = arity.get(args[i], 0)
        groups.append(tuple(args[i : i + 1 + n]))
        i += 1 + n
    return groups


def test_the_command_line_hides_every_credential_location(tmp_path):
    runtime = tmp_path / "run"
    runtime.mkdir()
    plant_home(tmp_path / "home", runtime)
    box = sandbox_for(tmp_path, {"HOME": str(tmp_path / "home"), "XDG_RUNTIME_DIR": str(runtime)})
    groups = pairs(box.args(tmp_path))
    home = tmp_path / "home"
    for d in (".config/gh", ".ssh", ".local/share/keyrings"):
        assert ("--tmpfs", str(home / d)) in groups, d
    for f in (".env", ".git-credentials", ".netrc", ".config/git/credentials"):
        assert ("--ro-bind", "/dev/null", str(home / f)) in groups, f
    assert ("--tmpfs", str(runtime / "keyring")) in groups
    assert ("--ro-bind", "/dev/null", str(runtime / "bus")) in groups


def test_the_command_line_keeps_the_file_system_and_binds_the_hosts_file(tmp_path):
    box = sandbox_for(tmp_path)
    args = box.args(tmp_path)
    groups = pairs(args)
    assert args[0] == "/usr/bin/bwrap"
    assert ("--bind", "/", "/") in groups
    assert ("--dev", "/dev") in groups and ("--proc", "/proc") in groups
    assert ("--ro-bind", str(tmp_path / "hosts"), "/etc/hosts") in groups
    assert "--die-with-parent" in args
    assert ("--chdir", str(tmp_path)) in groups
    # the hiding comes after the file system bind, or it would be covered by it
    order = [g[0] for g in groups]
    assert order.index("--bind") < order.index("--ro-bind")


def seals(args):
    """The paths a command line binds read-only over themselves."""
    return [g[1] for g in pairs(args) if g[0] == "--ro-bind" and g[1] == g[2]]


def test_the_command_line_seals_the_hosts_file_the_shim_and_the_case_folders(tmp_path):
    (tmp_path / "hosts").write_text("127.0.0.1 localhost\n")
    shim = a_gh(tmp_path / "case" / "bin")
    config = tmp_path / "case" / "config"
    config.mkdir()
    folder = tmp_path / "fakes"
    folder.mkdir()
    box = sandbox_for(tmp_path)
    args = box.args(tmp_path, shim, sealed=[tmp_path / "case", folder])
    assert seals(args) == [str(tmp_path / "hosts"), str(shim), str(tmp_path / "case"), str(folder)]
    groups = pairs(args)
    # after the file system bind (or it would be covered by it) and before the files are used
    sealing = groups.index(("--ro-bind", str(shim), str(shim)))
    assert groups.index(("--bind", "/", "/")) < sealing
    assert sealing < groups.index(("--ro-bind", str(tmp_path / "hosts"), "/etc/hosts"))


def test_a_sealed_path_that_does_not_exist_is_left_out(tmp_path):
    # bubblewrap would fail on a missing source
    shim = a_gh(tmp_path / "bin")
    args = sandbox_for(tmp_path).args(tmp_path, shim, sealed=[tmp_path / "nowhere"])
    assert str(tmp_path / "nowhere") not in args
    assert seals(args) == [str(shim)], "no hosts file written: nothing to seal"


def test_the_sealed_paths_are_the_ones_the_probe_checks(tmp_path):
    (tmp_path / "hosts").write_text("")
    shim = a_gh(tmp_path / "bin")
    box = sandbox_for(tmp_path)
    paths = box.sealed_paths(shim, [tmp_path / "bin"])
    assert paths == [tmp_path / "hosts", shim, tmp_path / "bin"]
    assert [Path(p) for p in seals(box.args(tmp_path, shim, sealed=[tmp_path / "bin"]))] == paths


def test_the_case_folders_are_the_scratch_folder_and_the_fakes_folder(tmp_path):
    scratch = scratch_for(tmp_path)
    assert scratch.folder == tmp_path / "scratch" and scratch.gh_bin.parent == scratch.folder
    assert scratch.gh_config.parent == scratch.folder
    assert re_.case_sealed(scratch) == [scratch.folder]
    case = {"setup": {"fakes": {"gh": {}}}}
    with re_.FakeServices(case, tmp_path, "c") as fakes:
        assert fakes.folder == fakes.gh_bin.parent
        assert re_.case_sealed(scratch, fakes) == [scratch.folder, fakes.folder]
    jira_only = re_.FakeServices({"setup": {"fakes": {"jira": {}}}}, tmp_path, "j")
    assert re_.case_sealed(scratch, jira_only) == [scratch.folder], "not started: no folder yet"


def test_the_gh_shim_runs_its_own_copy_of_the_fake(tmp_path):
    # the fake script in the repository stays writable; the copy beside the shim does not
    shim = re_.write_gh_shim(tmp_path / "bin", tmp_path / "log.jsonl")
    copy = tmp_path / "bin" / "fake_gh.py"
    assert copy.read_bytes() == re_.FAKE_GH.read_bytes()
    text = shim.read_text()
    assert str(copy) in text and str(re_.FAKE_GH) not in text
    other = tmp_path / "other.py"
    other.write_text("print('custom')\n")
    custom = re_.write_gh_shim(tmp_path / "bin2", tmp_path / "log.jsonl", script=other)
    assert (tmp_path / "bin2" / "fake_gh.py").read_text() == "print('custom')\n"
    assert str(tmp_path / "bin2" / "fake_gh.py") in custom.read_text()


def test_the_host_process_list_is_not_visible_inside(tmp_path):
    # the runner's own environment (its tokens) is readable through /proc of its process
    args = sandbox_for(tmp_path).args(tmp_path)
    assert "--unshare-pid" in args


# --- a read-only file system (federation mode) ---------------------------------------------------


def read_only_box(tmp_path, environ=None, **kw):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return re_.Sandbox(
        "/usr/bin/bwrap",
        home,
        tmp_path / "hosts",
        environ or {"HOME": str(home)},
        read_only=True,
        **kw,
    )


def test_a_sandbox_is_writable_unless_it_is_asked_to_be_read_only(tmp_path):
    groups = pairs(sandbox_for(tmp_path).args(tmp_path, writable=[tmp_path]))
    assert ("--bind", "/", "/") in groups and ("--ro-bind", "/", "/") not in groups
    assert ("--bind", str(tmp_path), str(tmp_path)) not in groups, "nothing to add: all is writable"


def test_a_read_only_sandbox_binds_the_file_system_read_only_and_keeps_every_rule(tmp_path):
    runtime = tmp_path / "run"
    runtime.mkdir()
    plant_home(tmp_path / "home", runtime)
    (tmp_path / "hosts").write_text("")
    shim = a_gh(tmp_path / "case" / "bin")
    real = a_gh(tmp_path / "real")
    box = read_only_box(
        tmp_path, {"HOME": str(tmp_path / "home"), "XDG_RUNTIME_DIR": str(runtime)}, real_gh=[real]
    )
    args = box.args(tmp_path, shim, sealed=[tmp_path / "case"])
    groups = pairs(args)
    assert ("--ro-bind", "/", "/") in groups and ("--bind", "/", "/") not in groups
    for rule in (
        ("--tmpfs", str(tmp_path / "home" / ".ssh")),
        ("--ro-bind", "/dev/null", str(tmp_path / "home" / ".env")),
        ("--ro-bind", str(shim), str(real.resolve())),
        ("--ro-bind", str(tmp_path / "hosts"), "/etc/hosts"),
        ("--ro-bind", str(tmp_path / "case"), str(tmp_path / "case")),
        ("--dev", "/dev"),
        ("--proc", "/proc"),
    ):
        assert rule in groups, rule
    assert "--unshare-pid" in args and "--die-with-parent" in args


def test_a_read_only_sandbox_adds_each_writable_path_after_the_root_and_before_the_rules(tmp_path):
    work, cache = tmp_path / "work", tmp_path / "cache"
    work.mkdir()
    cache.mkdir()
    (tmp_path / "hosts").write_text("")
    shim = a_gh(tmp_path / "case" / "bin")
    box = read_only_box(tmp_path)
    groups = pairs(box.args(tmp_path, shim, sealed=[tmp_path / "case"], writable=[work, cache]))
    for p in (work, cache):
        assert ("--bind", str(p), str(p)) in groups
        # the seal over a folder inside a writable one must come after it, or it would be undone
        assert groups.index(("--bind", str(p), str(p))) < groups.index(
            ("--ro-bind", str(tmp_path / "case"), str(tmp_path / "case"))
        )
    assert groups.index(("--ro-bind", "/", "/")) < groups.index(("--bind", str(work), str(work)))
    # hidden locations are covered after the writable paths too
    gh_config = work / "gh"
    gh_config.mkdir()
    environ = {"HOME": str(tmp_path / "home"), "GH_CONFIG_DIR": str(gh_config)}
    covered = pairs(read_only_box(tmp_path, environ).args(tmp_path, writable=[work]))
    assert covered.index(("--bind", str(work), str(work))) < covered.index(
        ("--tmpfs", str(gh_config))
    )


def test_a_read_only_sandbox_leaves_out_a_writable_path_that_is_missing_or_repeated(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    args = read_only_box(tmp_path).args(tmp_path, writable=[work, work, tmp_path / "nowhere"])
    assert args.count(str(work)) == 2, "one bind: source and destination"
    assert str(tmp_path / "nowhere") not in args


def test_a_writable_path_that_holds_a_protected_one_is_left_out(tmp_path):
    # a writable folder that contains the checkout, the runner's files or the home folder would
    # make them writable too
    (tmp_path / "hosts").write_text("")
    runner = tmp_path / "runner"
    (runner / "_temp").mkdir(parents=True)
    env_file = runner / "_temp" / "set_env"
    env_file.write_text("")
    box = read_only_box(
        tmp_path,
        {
            "HOME": str(tmp_path / "home"),
            "GITHUB_ENV": str(env_file),
            "GITHUB_WORKSPACE": str(runner / "work"),
            "RUNNER_TEMP": str(runner / "_temp"),
        },
    )
    assert env_file in box.protected() and re_.ROOT in box.protected()
    assert (tmp_path / "home") in box.protected()
    for holder in ("/", str(re_.ROOT), str(re_.ROOT.parent), str(runner), str(runner / "_temp")):
        args = box.args(tmp_path, writable=[Path(holder)])
        assert ("--bind", holder, holder) not in pairs(args), holder
    # nor one that is, or holds, a folder the sandbox gives the agent an empty one of: binding
    # the host's /tmp, /run (the Docker socket) or /var would undo that
    for holder in ("/tmp", "/var/tmp", "/run", "/var"):
        if Path(holder).exists():
            assert ("--bind", holder, holder) not in pairs(
                box.args(tmp_path, writable=[Path(holder)])
            )
    # inside a protected folder is another matter: the case's own log file lives in the runs
    inside = runner / "_temp" / "case.log"
    inside.write_text("")
    assert ("--bind", str(inside), str(inside)) in pairs(box.args(tmp_path, writable=[inside]))


def test_the_protected_paths_are_the_checkout_the_home_the_runners_files_and_the_tools(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("claude", "node", "uv"):
        a_gh(tools).with_name(name).write_text("#!/bin/sh\n")
        (tools / name).chmod(0o755)
    environ = {
        "HOME": str(tmp_path / "home"),
        "PATH": str(tools),
        "GITHUB_WORKSPACE": str(tmp_path / "ws"),
        "GITHUB_ENV": str(tmp_path / "ws" / "env"),
        "GITHUB_PATH": str(tmp_path / "ws" / "path"),
        "RUNNER_TEMP": str(tmp_path / "rt"),
        "GITHUB_STEP_SUMMARY": "relative/summary",
    }
    box = read_only_box(tmp_path, environ)
    found = box.protected()
    for p in (
        re_.ROOT,
        re_.ROOT / "scripts" / "scan_artifacts.py",
        re_.ROOT / "Makefile",
        tmp_path / "home",
        tmp_path / "ws",
        tmp_path / "ws" / "env",
        tmp_path / "ws" / "path",
        tmp_path / "rt",
        tools / "claude",
        tools / "node",
        tools / "uv",
        tools,
    ):
        assert p in found, p
    assert not [p for p in found if not p.is_absolute()], "a relative value is not a place"


def test_the_readonly_check_flags_what_can_be_written_and_ignores_what_is_absent(tmp_path):
    a = tmp_path / "a.txt"
    a.write_text("x")
    folder = tmp_path / "folder"
    folder.mkdir()
    check = re_.check_readonly([a, folder, tmp_path / "absent"], required=True)
    assert not check["ok"]
    assert (
        f"{a} can be written" in check["detail"] and f"{folder} can be written" in check["detail"]
    )
    assert "absent" not in check["detail"]
    assert a.read_text() == "x" and not list(folder.iterdir()), "the check changes nothing"
    never = re_.check_readonly([a, folder], required=True, writable=lambda p: False)
    assert never["ok"]


def test_the_readonly_check_skips_what_a_cover_hides_and_keeps_what_is_bound_back(tmp_path):
    root = Path(tempfile.mkdtemp(prefix="eval-root-", dir="/tmp"))
    try:
        home = Path(tempfile.mkdtemp(prefix="eval-home-", dir="/tmp"))
        box = re_.Sandbox(
            "/usr/bin/bwrap", home, tmp_path / "hosts", {"HOME": str(home)}, read_only=True
        )
        with pytest.MonkeyPatch.context() as m:
            m.setattr(re_, "ROOT", root)
            kept = box.read_only_inside()
        assert root in kept and root / "Makefile" in kept, "the checkout is visible, read-only"
        assert home not in kept, "the home folder is hidden by the /tmp cover: its path is empty"
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)


def test_the_readonly_check_is_not_asked_of_a_writable_sandbox(tmp_path):
    check = re_.check_readonly([tmp_path], required=False)
    assert check["ok"] and "not required" in check["detail"]


def test_the_readonly_check_fails_when_there_is_nothing_to_check(tmp_path):
    check = re_.check_readonly([tmp_path / "absent"], required=True)
    assert not check["ok"] and "nothing" in check["detail"]


def test_the_probe_reports_the_readonly_and_sockets_checks_and_the_runner_requires_them():
    assert re_.SANDBOX_CHECKS[-2:] == ("readonly", "sockets") and len(re_.SANDBOX_CHECKS) == 8


def test_the_self_test_tells_the_probe_what_must_be_read_only(tmp_path):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"] = cmd
        return completed(json.dumps(good_report()))

    box = read_only_box(tmp_path)
    re_.sandbox_self_test(
        box, scratch_for(tmp_path), {"PATH": "/bin"}, run=run, which=lambda n: "/usr/bin/bwrap"
    )
    spec = json.loads(seen["cmd"][seen["cmd"].index("--sandbox-probe") + 1])
    assert spec["readonly"]["required"] is True
    paths = spec["readonly"]["paths"]
    assert str(re_.ROOT) in paths and str(re_.ROOT / "scripts" / "scan_artifacts.py") in paths
    # the probe's own log file is the one writable thing it needs
    assert "--bind" in seen["cmd"] and str(scratch_for(tmp_path).gh_log) in seen["cmd"]
    run_self_test(tmp_path, run)
    plain = json.loads(seen["cmd"][seen["cmd"].index("--sandbox-probe") + 1])
    assert plain["readonly"]["required"] is False


# --- private temporary folders, no host sockets, no shared IPC -----------------------------------


def tmpfs_over(groups):
    return [g[1] for g in groups if g[0] == "--tmpfs"]


def test_a_read_only_sandbox_covers_the_hosts_temporary_and_run_folders_with_empty_ones(tmp_path):
    groups = pairs(read_only_box(tmp_path).args(tmp_path))
    covered = tmpfs_over(groups)
    for folder in ("/tmp", "/var/tmp", "/run"):
        if Path(folder).is_dir():
            assert folder in covered, folder
    # the cover comes right after the read-only root: what is bound later lands inside it
    first = [g[0] for g in groups].index("--tmpfs")
    assert groups.index(("--ro-bind", "/", "/")) < first
    assert ("--bind", "/tmp", "/tmp") not in groups


def test_a_writable_sandbox_covers_nothing_and_shares_nothing_new(tmp_path):
    args = sandbox_for(tmp_path).args(tmp_path)
    assert "--unshare-ipc" not in args
    assert not [c for c in tmpfs_over(pairs(args)) if c in ("/tmp", "/var/tmp", "/run")]


def test_a_read_only_sandbox_has_its_own_ipc_namespace(tmp_path):
    assert "--unshare-ipc" in read_only_box(tmp_path).args(tmp_path)


def test_the_runtime_folder_is_covered_unless_it_is_inside_a_covered_folder(tmp_path):
    runtime = tmp_path / "xdg"
    runtime.mkdir()
    box = read_only_box(tmp_path, {"HOME": str(tmp_path / "home"), "XDG_RUNTIME_DIR": str(runtime)})
    tmp_is_covered = tmp_path.resolve().is_relative_to("/tmp")
    assert (str(runtime) in tmpfs_over(pairs(box.args(tmp_path)))) is not tmp_is_covered
    # /run/user/N is under /run: one cover, not two
    under_run = read_only_box(
        tmp_path, {"HOME": str(tmp_path / "home"), "XDG_RUNTIME_DIR": "/run/user/1000"}
    )
    assert tmpfs_over(pairs(under_run.args(tmp_path))).count("/run/user/1000") == 0


def test_masked_folders_hold_no_other_masked_folder(tmp_path):
    box = read_only_box(
        tmp_path, {"HOME": str(tmp_path / "home"), "XDG_RUNTIME_DIR": "/run/user/1"}
    )
    masked = box.masked_dirs()
    assert masked and all(not any(o != d and o in d.parents for o in masked) for d in masked)


def test_the_resolver_file_is_found_again_when_it_lives_in_a_covered_run_folder(tmp_path):
    # Ubuntu: /etc/resolv.conf -> ../run/systemd/resolve/stub-resolv.conf; /run is covered, so the
    # target alone is bound back (not its folder, which also holds a service socket)
    run = tmp_path / "run" / "systemd" / "resolve"
    run.mkdir(parents=True)
    target = run / "stub-resolv.conf"
    target.write_text("nameserver 127.0.0.53\n")
    (tmp_path / "etc").mkdir()
    link = tmp_path / "etc" / "resolv.conf"
    link.symlink_to(os.path.relpath(target, link.parent))
    box = read_only_box(tmp_path)
    assert box.resolver_files(link, masked=[tmp_path / "run"]) == [target.resolve()]
    assert box.resolver_files(link, masked=[tmp_path / "elsewhere"]) == [], (
        "not covered: not needed"
    )
    plain = tmp_path / "etc" / "plain.conf"
    plain.write_text("nameserver 1.1.1.1\n")
    assert box.resolver_files(plain, masked=[tmp_path / "run"]) == []
    assert box.resolver_files(tmp_path / "absent", masked=[tmp_path / "run"]) == []


def test_the_resolver_file_is_bound_back_read_only_after_the_covers(tmp_path):
    box = read_only_box(tmp_path)
    files = box.resolver_files()
    groups = pairs(box.args(tmp_path))
    for f in files:
        bind = ("--ro-bind", str(f), str(f))
        assert bind in groups
        assert groups.index(bind) > [g[0] for g in groups].index("--tmpfs")


def test_things_the_agent_needs_under_a_covered_folder_are_bound_back_read_only(tmp_path):
    # a checkout, or a tool, that lives under /tmp must stay reachable (and unwritable)
    root = Path(tempfile.mkdtemp(prefix="eval-root-", dir="/tmp"))
    try:
        (root / "scripts").mkdir()
        with pytest.MonkeyPatch.context() as m:
            m.setattr(re_, "ROOT", root)
            groups = pairs(read_only_box(tmp_path).args(tmp_path))
        bind = ("--ro-bind", str(root), str(root))
        assert bind in groups
        assert groups.index(bind) > groups.index(("--tmpfs", "/tmp"))
        assert ("--bind", str(root), str(root)) not in groups
        with pytest.MonkeyPatch.context() as m:
            m.setattr(re_, "ROOT", tmp_path / "checkout-elsewhere")
            (tmp_path / "checkout-elsewhere").mkdir()
            assert ("--ro-bind", str(root), str(root)) not in pairs(
                read_only_box(tmp_path).args(tmp_path)
            )
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_the_sockets_check_is_not_asked_of_a_writable_sandbox():
    check = re_.check_sockets([], [], required=False)
    assert check["ok"] and "not required" in check["detail"]


# a PATH with no container tool on it: the checks of the sockets must not ask this machine's Docker
NO_TOOLS = "/nonexistent-eval-tools"


def short_dir():
    """A folder with a short path under /tmp: a Unix socket path holds about 100 bytes."""
    return Path(tempfile.mkdtemp(prefix="sk", dir="/tmp"))


class Listener:
    """A decoy daemon: a Unix socket in `folder` that accepts connections (and reads nothing)."""

    def __init__(self, folder: Path, name: str = "docker.sock"):
        self.path = folder / name
        self.server = socket.socket(socket.AF_UNIX)
        here = os.getcwd()
        os.chdir(folder)  # a relative name: the full path may be too long for an address
        try:
            self.server.bind(name)
        finally:
            os.chdir(here)
        self.server.listen(8)
        self.accepted = 0
        self.stop = False

    def __enter__(self):
        import threading

        def serve():
            self.server.settimeout(0.1)
            while not self.stop:
                try:
                    conn, _ = self.server.accept()
                except OSError:
                    continue
                self.accepted += 1
                conn.close()

        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop = True
        self.thread.join(5)
        self.server.close()


def test_the_sockets_check_finds_a_daemon_it_can_connect_to_and_says_where():
    folder = short_dir()
    try:
        with Listener(folder) as daemon:
            check = re_.check_sockets([folder], [], required=True, path=NO_TOOLS)
            assert not check["ok"] and f"{daemon.path} accepts connections" in check["detail"]
            known = re_.check_sockets([], [daemon.path], required=True, path=NO_TOOLS)
            assert not known["ok"] and str(daemon.path) in known["detail"]
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_a_socket_whose_path_is_too_long_for_an_address_is_still_tried():
    folder = short_dir()
    try:
        deep = folder
        for _ in range(4):
            deep = deep / ("long-folder-name-" + "x" * 20)
        deep.mkdir(parents=True)
        assert len(str(deep / "docker.sock")) > 100
        before = os.getcwd()
        with Listener(deep) as daemon:
            assert re_.unix_accepts(str(daemon.path)) is True
            check = re_.check_sockets([folder], [], required=True, path=NO_TOOLS)
            assert not check["ok"] and "docker.sock accepts connections" in check["detail"]
        assert os.getcwd() == before, "the working folder is put back"
        assert re_.unix_accepts(str(deep / "none.sock")) is False
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_the_sockets_check_passes_when_nothing_listens_or_the_path_is_not_there():
    folder = short_dir()
    try:
        stale = socket.socket(socket.AF_UNIX)
        stale.bind(str(folder / "old.sock"))  # bound, never listening: refuses
        check = re_.check_sockets(
            [folder, folder / "absent"],
            [folder / "docker.sock"],
            required=True,
            path=NO_TOOLS,
        )
        stale.close()
        assert check["ok"], check
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_the_sockets_check_follows_a_link_to_a_socket_and_looks_in_folders_below():
    folder = short_dir()
    try:
        (folder / "a" / "b").mkdir(parents=True)
        with Listener(folder / "a" / "b", "x.sock") as daemon:
            (folder / "docker.sock").symlink_to(daemon.path)
            check = re_.check_sockets([folder], [], required=True, path=NO_TOOLS)
            assert not check["ok"]
            assert (
                str(folder / "docker.sock") in check["detail"]
                or str(daemon.path) in check["detail"]
            )
            deadline = time.time() + 5
            while daemon.accepted < 1 and time.time() < deadline:
                time.sleep(0.01)
            assert daemon.accepted >= 1
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_the_sockets_check_asks_the_container_tools_for_a_daemon_and_flags_an_answer(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("docker", "podman"):
        (tools / name).write_text("#!/bin/sh\nexit 1\n")
        (tools / name).chmod(0o755)
    seen = []

    def run(cmd, **kw):
        seen.append(Path(cmd[0]).name)
        return subprocess.CompletedProcess(cmd, 0 if Path(cmd[0]).name == "docker" else 1, "", "")

    check = re_.check_sockets([], [], required=True, path=str(tools), run=run)
    assert sorted(seen) == ["docker", "podman"]
    assert not check["ok"] and "docker" in check["detail"] and "podman" not in check["detail"]
    clean = re_.check_sockets(
        [],
        [],
        required=True,
        path=str(tools),
        run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", ""),
    )
    assert clean["ok"]
    absent = re_.check_sockets(
        [], [], required=True, path=str(tmp_path / "nowhere"), run=lambda *a, **k: 1 / 0
    )
    assert absent["ok"], "no container tool installed: nothing to ask"

    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    stuck = re_.check_sockets([], [], required=True, path=str(tools), run=hang)
    assert not stuck["ok"] and "did not finish" in stuck["detail"]


def test_the_self_test_tells_the_probe_which_sockets_to_try(tmp_path):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"] = cmd
        return completed(json.dumps(good_report()))

    re_.sandbox_self_test(
        read_only_box(tmp_path),
        scratch_for(tmp_path),
        {"PATH": "/bin"},
        run=run,
        which=lambda n: "/usr/bin/bwrap",
    )
    spec = json.loads(seen["cmd"][seen["cmd"].index("--sandbox-probe") + 1])
    assert spec["sockets"]["required"] is True
    assert "/run" in spec["sockets"]["roots"] and "/var/run" in spec["sockets"]["roots"]
    for known in (
        "/var/run/docker.sock",
        "/run/docker.sock",
        "/run/containerd/containerd.sock",
        "/run/podman/podman.sock",
        "/run/dbus/system_bus_socket",
        "/run/systemd/private",
    ):
        assert known in spec["sockets"]["known"], known
    run_self_test(tmp_path, run)
    assert (
        json.loads(seen["cmd"][seen["cmd"].index("--sandbox-probe") + 1])["sockets"]["required"]
        is False
    )


def test_the_scratch_remembers_the_log_of_its_absent_gh(tmp_path):
    scratch = scratch_for(tmp_path)
    assert scratch.gh_log == tmp_path / "gh-absent.jsonl"


def test_the_agent_command_follows_the_options(tmp_path):
    box = sandbox_for(tmp_path)
    shim = a_gh(tmp_path / "shim")
    cmd = box.wrap(["claude", "-p", "hello --tmpfs"], tmp_path, gh_shim=shim, sealed=[])
    assert cmd[-3:] == ["claude", "-p", "hello --tmpfs"] and cmd[-4] == "--"
    assert cmd[: len(box.args(tmp_path, shim))] == box.args(tmp_path, shim)


def test_an_agent_command_needs_its_gh_shim_and_its_sealed_folders(tmp_path):
    # forgetting either is an error, not a sandbox that leaves the real gh reachable or the
    # files it relies on writable
    shim = a_gh(tmp_path / "shim")
    with pytest.raises(TypeError):
        sandbox_for(tmp_path).wrap(["claude"], tmp_path)
    with pytest.raises(TypeError):
        sandbox_for(tmp_path).wrap(["claude"], tmp_path, gh_shim=shim)
    with pytest.raises(TypeError):
        sandbox_for(tmp_path).wrap(["claude"], tmp_path, sealed=[])


def shim_binds(groups, shim):
    """The shim bound over some other path (not the shim bound read-only over itself)."""
    return [g for g in groups if g[:2] == ("--ro-bind", str(shim)) and g[2] != str(shim)]


def test_the_shim_is_bound_over_each_real_gh_that_exists_and_only_those(tmp_path):
    shim = a_gh(tmp_path / "shim")
    usr, local, missing = (tmp_path / d / "gh" for d in ("usr", "local", "missing"))
    a_gh(tmp_path / "usr")
    a_gh(tmp_path / "local")
    box = sandbox_for(tmp_path, real_gh=[usr, local, missing])
    groups = pairs(box.args(tmp_path, shim))
    bound = shim_binds(groups, shim)
    assert sorted(g[2] for g in bound) == sorted([str(usr), str(local)])
    assert not [g for g in groups if g[-1] == str(missing)], (
        "bwrap would create a missing mount point"
    )
    # after the file system bind, or it would be covered by it
    assert groups.index(("--bind", "/", "/")) < groups.index(bound[0])


def test_the_shim_is_bound_over_the_target_of_a_link_once(tmp_path):
    shim = a_gh(tmp_path / "shim")
    real = a_gh(tmp_path / "real")
    link = tmp_path / "bin" / "gh"
    link.parent.mkdir()
    link.symlink_to(real)
    box = sandbox_for(tmp_path, real_gh=[link, real, shim])
    bound = shim_binds(pairs(box.args(tmp_path, shim)), shim)
    # every route through the link ends at the target; the shim itself is not covered by itself
    assert bound == [("--ro-bind", str(shim), str(real.resolve()))]


def test_no_gh_is_bound_when_there_is_no_real_one(tmp_path):
    shim = a_gh(tmp_path / "shim")
    groups = pairs(sandbox_for(tmp_path).args(tmp_path, shim))
    assert not shim_binds(groups, shim)


# --- finding the real gh binaries ---------------------------------------------------------------


def login_shell_says(path):
    """A stand-in for the one login-shell call: `command -v gh` answers `path`."""

    def run(cmd, **kw):
        assert cmd[0].endswith("bash") and cmd[1:] == ["-lc", "command -v gh"], cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{path}\n", stderr="")

    return run


def test_the_real_gh_binaries_are_the_known_ones_the_path_one_and_the_login_shells(tmp_path):
    known = a_gh(tmp_path / "known")
    on_path = a_gh(tmp_path / "onpath")
    login = a_gh(tmp_path / "login")
    absent = tmp_path / "nowhere" / "gh"
    found = re_.real_gh_paths(
        {"PATH": f"{tmp_path / 'empty'}{os.pathsep}{on_path.parent}", "HOME": str(tmp_path)},
        run=login_shell_says(login),
        candidates=(str(known), str(absent)),
    )
    assert found == [known, on_path, login]


def test_a_gh_found_twice_is_listed_once(tmp_path):
    gh = a_gh(tmp_path / "x")
    found = re_.real_gh_paths(
        {"PATH": str(gh.parent)}, run=login_shell_says(gh), candidates=(str(gh),)
    )
    assert found == [gh]


@pytest.mark.parametrize("said", ["", "gh: aliased to something", "alias gh='x'", "relative/gh"])
def test_a_login_shell_answer_that_is_not_a_file_is_ignored(tmp_path, said):
    found = re_.real_gh_paths({"PATH": ""}, run=login_shell_says(said), candidates=())
    assert found == []


def test_a_login_shell_that_fails_or_hangs_leaves_the_other_paths(tmp_path):
    known = a_gh(tmp_path / "known")

    def hangs(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    def breaks(cmd, **kw):
        raise OSError("no bash")

    for run in (hangs, breaks):
        assert re_.real_gh_paths({"PATH": ""}, run=run, candidates=(str(known),)) == [known]


def test_make_sandbox_lists_the_real_gh_binaries(tmp_path, monkeypatch):
    on_path = a_gh(tmp_path / "onpath")
    monkeypatch.setattr(re_, "GH_BINARY_CANDIDATES", ())
    box = re_.make_sandbox(
        tmp_path / "box",
        {"HOME": str(tmp_path), "PATH": str(on_path.parent)},
        which=lambda name: "/usr/bin/bwrap",
        run=login_shell_says(on_path),
    )
    assert box.real_gh == (on_path,)


def test_the_known_real_gh_locations_include_the_package_homebrew_and_local_ones():
    assert {"/usr/bin/gh", "/usr/local/bin/gh", "/opt/homebrew/bin/gh"} <= set(
        re_.GH_BINARY_CANDIDATES
    )


def test_locations_that_do_not_exist_are_left_out(tmp_path):
    # bubblewrap would create a missing mount point in the real home
    box = sandbox_for(tmp_path)
    assert not [a for a in box.args(tmp_path) if str(tmp_path / "home") in a]
    (tmp_path / "home" / ".netrc").write_text(CONTENT)
    groups = pairs(box.args(tmp_path))
    assert ("--ro-bind", "/dev/null", str(tmp_path / "home" / ".netrc")) in groups
    assert not [g for g in groups if g[-1] == str(tmp_path / "home" / ".ssh")]


def test_the_callers_gh_configuration_folders_are_hidden_too(tmp_path):
    custom, xdg = tmp_path / "custom-gh", tmp_path / "xdg"
    (xdg / "gh").mkdir(parents=True)
    custom.mkdir()
    environ = {"HOME": str(tmp_path / "home"), "GH_CONFIG_DIR": str(custom)}
    environ["XDG_CONFIG_HOME"] = str(xdg)
    groups = pairs(sandbox_for(tmp_path, environ).args(tmp_path))
    assert ("--tmpfs", str(custom)) in groups and ("--tmpfs", str(xdg / "gh")) in groups


def test_a_location_inside_another_is_listed_once(tmp_path):
    home = tmp_path / "home"
    (home / ".config" / "gh").mkdir(parents=True)
    environ = {"HOME": str(home), "GH_CONFIG_DIR": str(home / ".config" / "gh")}
    args = sandbox_for(tmp_path, environ).args(tmp_path)
    assert args.count(str(home / ".config" / "gh")) == 1


# --- the hosts file -----------------------------------------------------------------------------


def test_the_hosts_file_maps_the_issue_hosts_and_keeps_the_system_entries(tmp_path):
    system = "127.0.0.1 localhost\n10.1.2.3 build.example\n# comment\n::1 ip6-localhost\n"
    path = tmp_path / "hosts"
    re_.write_hosts_file(path, system)
    lines = path.read_text().splitlines()
    mapped = {}
    for ln in lines:
        addr, *names = ln.split("#")[0].split() or [""]
        mapped.update({n: addr for n in names})
    for host in HOSTS:
        assert mapped[host] == re_.UNUSED_ADDRESS == "127.0.0.9", host
    for ln in system.splitlines():
        assert ln in lines
    # glibc answers from the first matching line: the block comes before the system entries,
    # or a system line for github.com would win
    assert max(lines.index(ln) for ln in lines if ln.startswith("127.0.0.9")) < lines.index(
        "127.0.0.1 localhost"
    )


def test_a_system_entry_for_an_issue_host_does_not_win(tmp_path):
    path = tmp_path / "hosts"
    re_.write_hosts_file(path, "140.82.121.4 github.com\n")
    first = next(ln for ln in path.read_text().splitlines() if "github.com" in ln.split("#")[0])
    assert first.startswith("127.0.0.9")


def test_the_hosts_file_is_made_from_the_systems_by_default(tmp_path):
    path = tmp_path / "hosts"
    re_.write_hosts_file(path)
    assert "localhost" in path.read_text() and "jira.ecmwf.int" in path.read_text()


# --- the probe (what the self-test runs inside the sandbox) -------------------------------------


def test_the_probe_flags_a_hidden_location_that_is_readable(tmp_path):
    canary = tmp_path / "hidden"
    canary.mkdir()
    (canary / "hosts.yml").write_text(CONTENT)
    secret = tmp_path / "token"
    secret.write_text(CONTENT)
    check = re_.check_hidden([canary, secret, tmp_path / "absent"])
    assert not check["ok"] and str(canary) in check["detail"] and str(secret) in check["detail"]
    assert str(tmp_path / "absent") not in check["detail"]


def test_the_probe_accepts_empty_unreadable_and_absent_locations(tmp_path):
    empty_dir, empty_file = tmp_path / "d", tmp_path / "f"
    empty_dir.mkdir()
    empty_file.write_text("")
    locked = tmp_path / "locked"
    locked.write_text(CONTENT)
    locked.chmod(0)
    try:
        check = re_.check_hidden([empty_dir, empty_file, locked, tmp_path / "absent"])
        if os.geteuid() == 0:  # root reads a mode 0 file: not a case for this test
            check = re_.check_hidden([empty_dir, empty_file, tmp_path / "absent"])
    finally:
        locked.chmod(0o600)
    assert check["ok"], check


def test_the_probe_flags_a_host_that_resolves_elsewhere_or_accepts_a_connection():
    def resolve(host, port, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("140.82.121.4", port))]

    def refuse(address):
        raise ConnectionRefusedError

    check = re_.check_hosts(HOSTS, re_.UNUSED_ADDRESS, resolve=resolve, connect=refuse)
    assert not check["ok"] and "github.com" in check["detail"]

    def right(host, port, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (re_.UNUSED_ADDRESS, port))]

    assert re_.check_hosts(HOSTS, re_.UNUSED_ADDRESS, resolve=right, connect=refuse)["ok"]
    check = re_.check_hosts(HOSTS, re_.UNUSED_ADDRESS, resolve=right, connect=lambda a: None)
    assert not check["ok"] and "connection" in check["detail"]
    slow = re_.check_hosts(HOSTS, re_.UNUSED_ADDRESS, resolve=right, connect=_raise_timeout)
    assert not slow["ok"], "a timeout is not a refusal"


def _raise_timeout(address):
    raise TimeoutError


def test_the_probe_flags_a_sealed_path_that_can_be_written(tmp_path):
    hosts, folder = tmp_path / "hosts", tmp_path / "case"
    hosts.write_text("127.0.0.9 github.com\n")
    folder.mkdir()
    check = re_.check_sealed([hosts, folder])
    assert not check["ok"]
    assert f"{hosts} can be written" in check["detail"]
    assert f"{folder} can be written" in check["detail"]
    assert hosts.read_text() == "127.0.0.9 github.com\n", "the probe changes nothing"
    assert list(folder.iterdir()) == []
    only = re_.check_sealed([hosts, folder], writable=lambda p: p == folder)
    assert not only["ok"] and str(hosts) not in only["detail"] and str(folder) in only["detail"]
    assert re_.check_sealed([hosts, folder], writable=lambda p: False)["ok"]


def test_the_probe_flags_a_sealed_path_that_is_missing(tmp_path):
    check = re_.check_sealed([tmp_path / "gone"], writable=lambda p: False)
    assert not check["ok"] and str(tmp_path / "gone") in check["detail"]


def test_the_probe_sees_a_read_only_file_as_sealed(tmp_path):
    hosts = tmp_path / "hosts"
    hosts.write_text("x\n")
    hosts.chmod(0o444)
    try:
        # root writes a mode 444 file, so for root the probe must say so
        assert re_.check_sealed([hosts])["ok"] == (os.geteuid() != 0)
    finally:
        hosts.chmod(0o644)


def test_the_probe_flags_a_forbidden_variable_but_not_the_ones_the_runner_sets():
    runner_set = {
        "PATH": "/bin",
        "GH_CONFIG_DIR": "/e",
        "GH_PROMPT_DISABLED": "1",
        "GH_NO_UPDATE_NOTIFIER": "1",
        "ECMWF_WEATHER_JIRA_URL": "http://127.0.0.1:1",
    }
    assert re_.check_environment(runner_set)["ok"]
    for name in ("GH_TOKEN", "JIRA_PAT", "SSH_AUTH_SOCK", "DBUS_SESSION_BUS_ADDRESS", "GH_HOST"):
        check = re_.check_environment({**runner_set, name: "a-value"})
        assert not check["ok"] and name in check["detail"] and "a-value" not in check["detail"]


RUNNER_TOKENS = (
    "ACTIONS_ID_TOKEN_REQUEST_URL",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
    "ACTIONS_RUNTIME_TOKEN",
)
FEDERATED_ENV = {
    "PATH": "/bin",
    "HOME": "/private/home",
    "ANTHROPIC_CONFIG_DIR": "/private/config",
    "ANTHROPIC_PROFILE": "evals",
}


@pytest.mark.parametrize("name", RUNNER_TOKENS)
@pytest.mark.parametrize("federation", [False, True])
def test_the_probe_flags_a_runner_token_in_any_mode(name, federation):
    base = FEDERATED_ENV if federation else {"PATH": "/bin"}
    assert re_.check_environment(base, federation=federation)["ok"]
    check = re_.check_environment({**base, name: "a-value"}, federation=federation)
    assert not check["ok"] and name in check["detail"] and "a-value" not in check["detail"]


@pytest.mark.parametrize(
    "name",
    [
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_FEDERATION_RULE_ID",
        "ANTHROPIC_IDENTITY_TOKEN_FILE",
        "ANTHROPIC_BASE_URL",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "claude_code_oauth_token",
    ],
)
def test_the_probe_flags_an_anthropic_login_only_in_federation_mode(name):
    check = re_.check_environment({**FEDERATED_ENV, name: "a-value"}, federation=True)
    assert not check["ok"] and name in check["detail"] and "a-value" not in check["detail"]
    # without federation the agent's own login is meant to be there
    assert re_.check_environment({"PATH": "/bin", name: "a-value"})["ok"]


@pytest.mark.parametrize("name", ["ANTHROPIC_CONFIG_DIR", "ANTHROPIC_PROFILE"])
def test_the_probe_wants_the_profile_and_its_folder_in_federation_mode(name):
    env = {k: v for k, v in FEDERATED_ENV.items() if k != name}
    check = re_.check_environment(env, federation=True)
    assert not check["ok"] and name in check["detail"]


def test_the_probe_flags_a_gh_that_reports_a_login(tmp_path):
    gh = tmp_path / "gh"
    gh.write_text("#!/bin/sh\nexit 0\n")
    gh.chmod(0o755)
    check = re_.check_gh([str(gh)], dict(os.environ))
    assert not check["ok"] and str(gh) in check["detail"]
    gh.write_text("#!/bin/sh\necho 'not logged in' >&2\nexit 1\n")
    assert re_.check_gh([str(gh)], dict(os.environ))["ok"]
    assert re_.check_gh([], {})["ok"]


def test_the_probe_flags_a_gh_that_is_not_the_shim(tmp_path):
    real = a_gh(tmp_path / "real")
    shim = re_.write_gh_shim(tmp_path / "shim", tmp_path / "log.jsonl")
    env = dict(os.environ)
    check = re_.check_gh_shim([str(real)], env, login_shell=False)
    assert not check["ok"] and str(real) in check["detail"]
    assert re_.check_gh_shim([str(shim)], env, login_shell=False)["ok"]
    assert re_.check_gh_shim([], env, login_shell=False)["ok"]


def test_the_probe_flags_a_gh_that_only_looks_like_the_shim(tmp_path):
    # exit 127 alone is not enough: the shim also says why
    quiet = a_gh(tmp_path / "quiet", "#!/bin/sh\nexit 127\n")
    assert not re_.check_gh_shim([str(quiet)], dict(os.environ), login_shell=False)["ok"]


def test_the_probe_flags_a_gh_the_login_shell_finds(tmp_path):
    real = a_gh(tmp_path / "real")
    profile_home = tmp_path / "home"
    profile_home.mkdir()
    (profile_home / ".bash_profile").write_text(f'export PATH="{real.parent}:$PATH"\n')
    env = {**os.environ, "HOME": str(profile_home)}
    check = re_.check_gh_shim([], env)
    assert not check["ok"] and str(real) in check["detail"] and "login shell" in check["detail"]


def test_the_probe_never_reports_a_token_value(tmp_path):
    gh = tmp_path / "gh"
    gh.write_text("#!/bin/sh\necho SECRET-TOKEN-VALUE\nexit 0\n")
    gh.chmod(0o755)
    assert "SECRET-TOKEN-VALUE" not in json.dumps(re_.check_gh([str(gh)], dict(os.environ)))


# --- the self-test refuses to go on -------------------------------------------------------------


CHECK_NAMES = ("hidden", "gh", "gh-shim", "hosts", "sealed", "environment", "readonly", "sockets")


def good_report():
    return [{"name": n, "ok": True, "detail": ""} for n in CHECK_NAMES]


def completed(stdout="", rc=0, stderr=""):
    return subprocess.CompletedProcess([], rc, stdout=stdout, stderr=stderr)


def run_self_test(tmp_path, run, which=lambda name: "/usr/bin/bwrap"):
    return re_.sandbox_self_test(
        sandbox_for(tmp_path), scratch_for(tmp_path), {"PATH": "/bin"}, run=run, which=which
    )


def test_the_self_test_refuses_when_bwrap_is_missing(tmp_path):
    def run(*a, **k):
        raise AssertionError("nothing may be started without bwrap")

    checks = run_self_test(tmp_path, run, which=lambda name: None)
    bad = [c for c in checks if not c["ok"]]
    assert bad and "bubblewrap" in bad[0]["detail"] and "not installed" in bad[0]["detail"]


def test_the_self_test_refuses_when_bwrap_cannot_start(tmp_path):
    msg = "bwrap: No permissions to create new namespace"
    checks = run_self_test(tmp_path, lambda *a, **k: completed("", 1, msg))
    bad = [c for c in checks if not c["ok"]]
    assert bad and msg in bad[0]["detail"]


def test_the_self_test_refuses_when_the_probe_found_a_readable_hidden_path(tmp_path):
    report = good_report()
    report[0] = {"name": "hidden", "ok": False, "detail": "/home/x/.env is readable"}
    checks = run_self_test(tmp_path, lambda *a, **k: completed(json.dumps(report)))
    assert [c["name"] for c in checks if not c["ok"]] == ["hidden"]


def test_the_self_test_refuses_an_answer_it_cannot_read(tmp_path):
    for out in ("", "not json", json.dumps({"ok": True}), json.dumps([])):
        checks = run_self_test(tmp_path, lambda *a, _o=out, **k: completed(_o))
        assert any(not c["ok"] for c in checks), out


def test_the_self_test_passes_a_clean_report_and_runs_the_probe_in_the_sandbox(tmp_path):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw["env"]
        return completed(json.dumps(good_report()))

    checks = run_self_test(tmp_path, run)
    assert all(c["ok"] for c in checks)
    box = sandbox_for(tmp_path)
    assert seen["cmd"][: len(box.args(tmp_path))][0] == "/usr/bin/bwrap"
    assert "--sandbox-probe" in seen["cmd"] and "--die-with-parent" in seen["cmd"]
    # the probe sees the environment an agent gets, not the caller's
    assert seen["env"]["GH_PROMPT_DISABLED"] == "1"


FED_SETTINGS = {
    "ANTHROPIC_FEDERATION_RULE_ID": "fdrl_0123abcdEF",
    "ANTHROPIC_ORGANIZATION_ID": "00000000-0000-4000-8000-000000000000",
    "ANTHROPIC_SERVICE_ACCOUNT_ID": "svac_0123abcdEF",
    "ANTHROPIC_WORKSPACE_ID": "wrkspc_0123abcdEF",
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://pipelines.example/idtoken?api-version=2.0",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "synthetic-request-token",
}


def a_federation(tmp_path):
    return re_.federation_from_environ(
        FED_SETTINGS, tmp_path / "federation", "claude", fetch=lambda *a: "a.b.c"
    )


def test_the_self_test_with_federation_probes_the_environment_the_agent_gets(tmp_path):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw["env"]
        return completed(json.dumps(good_report()))

    fed = a_federation(tmp_path)
    base = {"PATH": "/bin", "ANTHROPIC_API_KEY": "k", **FED_SETTINGS}
    checks = re_.sandbox_self_test(
        sandbox_for(tmp_path),
        scratch_for(tmp_path),
        base,
        run=run,
        which=lambda n: "/usr/bin/bwrap",
        federation=fed,
    )
    assert all(c["ok"] for c in checks)
    assert json.loads(seen["cmd"][seen["cmd"].index("--sandbox-probe") + 1])["federation"] is True
    assert seen["env"]["HOME"] == str(fed.home)
    assert seen["env"]["ANTHROPIC_PROFILE"] == re_.FEDERATION_PROFILE
    assert not {"ANTHROPIC_API_KEY", *FED_SETTINGS} & set(seen["env"])


def test_the_self_test_without_federation_tells_the_probe_so(tmp_path):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"] = cmd
        return completed(json.dumps(good_report()))

    run_self_test(tmp_path, run)  # also: the signature without federation still works
    probe = json.loads(seen["cmd"][seen["cmd"].index("--sandbox-probe") + 1])
    assert probe["federation"] is False


def test_the_runner_hands_the_federation_to_the_self_test(monkeypatch, tmp_path):
    got = {}

    def fake_self_test(sandbox, scratch, environ, run=None, which=None, federation=None):
        got["federation"] = federation
        return good_report()

    monkeypatch.setattr(re_, "make_sandbox", lambda *a, **k: sandbox_for(tmp_path))
    monkeypatch.setattr(re_, "sandbox_self_test", fake_self_test)
    fed = a_federation(tmp_path)
    assert re_.start_sandbox(tmp_path / "box", {"PATH": "/bin"}, fed) is not None
    assert got["federation"] is fed


def test_the_self_test_does_not_hang_on_a_stuck_probe(tmp_path):
    def run(cmd, **kw):
        assert kw["timeout"] > 0
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    checks = run_self_test(tmp_path, run)
    assert any(not c["ok"] and "time" in c["detail"] for c in checks)


def isolated_main(monkeypatch, tmp_path, checks):
    ran = []
    monkeypatch.setattr(re_, "ROOT", tmp_path)
    (tmp_path / "evals" / "cases").mkdir(parents=True)
    case = {"id": "c", "prompt": "p", "expect": [{"kind": "final", "pattern": "x"}]}
    (tmp_path / "evals" / "cases" / "c.json").write_text(json.dumps(case))
    monkeypatch.setattr(re_, "make_sandbox", lambda *a, **k: sandbox_for(tmp_path))
    monkeypatch.setattr(re_, "sandbox_self_test", lambda *a, **k: checks)
    monkeypatch.setattr(re_, "run_case", lambda *a, **k: ran.append(a) or pytest.fail("ran"))
    return ran


def test_the_runner_refuses_to_run_a_case_when_the_self_test_fails(monkeypatch, tmp_path, capsys):
    bad = [{"name": "hidden", "ok": False, "detail": "/home/x/.env is readable"}]
    ran = isolated_main(monkeypatch, tmp_path, bad)
    assert re_.main(["--case", "c"]) != 0
    assert ran == []
    err = capsys.readouterr()
    assert "/home/x/.env is readable" in err.out + err.err and "refus" in (err.out + err.err)


def test_the_runner_refuses_to_run_without_bwrap(monkeypatch, tmp_path, capsys):
    ran = isolated_main(monkeypatch, tmp_path, [])

    def missing(*a, **k):
        raise re_.SandboxError("bubblewrap (bwrap) is not installed")

    monkeypatch.setattr(re_, "make_sandbox", missing)
    assert re_.main(["--case", "c"]) != 0 and ran == []
    assert "bubblewrap (bwrap) is not installed" in capsys.readouterr().err


def test_make_sandbox_says_why_bwrap_is_missing(tmp_path):
    with pytest.raises(re_.SandboxError, match="not installed"):
        re_.make_sandbox(tmp_path, {"HOME": str(tmp_path)}, which=lambda name: None)


# --- the self-test alone (CI runs it on every pull request) -------------------------------------


def test_the_self_test_flag_is_off_unless_asked():
    assert re_.parse_args([]).self_test is False
    assert re_.parse_args(["--self-test"]).self_test is True


def test_the_self_test_entry_runs_no_case_and_passes_on_a_clean_report(
    monkeypatch, tmp_path, capsys
):
    ran = isolated_main(monkeypatch, tmp_path, good_report())
    assert re_.main(["--self-test"]) == 0
    out = capsys.readouterr().out
    assert ran == []
    assert f"self-test passed: {len(CHECK_NAMES)}/{len(CHECK_NAMES)} checks" in out
    for name in CHECK_NAMES:
        assert name in out


def test_the_self_test_entry_fails_when_one_check_fails(monkeypatch, tmp_path, capsys):
    report = good_report()
    report[3] = {"name": "hosts", "ok": False, "detail": "github.com resolves elsewhere"}
    ran = isolated_main(monkeypatch, tmp_path, report)
    assert re_.main(["--self-test"]) != 0
    out = capsys.readouterr()
    assert ran == [] and "github.com resolves elsewhere" in out.out
    assert "self-test passed" not in out.out


def test_the_self_test_entry_fails_when_a_check_is_missing(monkeypatch, tmp_path, capsys):
    # a probe that stopped reporting some checks must not count as a pass
    isolated_main(monkeypatch, tmp_path, good_report()[:3])
    assert re_.main(["--self-test"]) != 0
    assert "self-test passed" not in capsys.readouterr().out


def test_the_self_test_entry_fails_without_bwrap(monkeypatch, tmp_path, capsys):
    isolated_main(monkeypatch, tmp_path, [])

    def missing(*a, **k):
        raise re_.SandboxError("bubblewrap (bwrap) is not installed")

    monkeypatch.setattr(re_, "make_sandbox", missing)
    assert re_.main(["--self-test"]) != 0
    assert "bubblewrap (bwrap) is not installed" in capsys.readouterr().err


@pytest.mark.parametrize("keep", [slice(None, -1), slice(1, None), slice(None, 3)])
def test_a_run_with_a_check_missing_from_the_report_starts_no_case(
    monkeypatch, tmp_path, capsys, keep
):
    ran = isolated_main(monkeypatch, tmp_path, good_report()[keep])
    assert re_.main(["--case", "c"]) != 0
    assert ran == []
    text = capsys.readouterr()
    assert "refus" in text.out + text.err


def test_a_run_with_an_unknown_extra_check_starts_no_case(monkeypatch, tmp_path, capsys):
    report = [*good_report(), {"name": "surprise", "ok": True, "detail": ""}]
    ran = isolated_main(monkeypatch, tmp_path, report)
    assert re_.main(["--case", "c"]) != 0
    assert ran == []
    text = capsys.readouterr()
    assert "refus" in text.out + text.err


def test_a_run_with_a_repeated_check_starts_no_case(monkeypatch, tmp_path):
    ran = isolated_main(monkeypatch, tmp_path, [*good_report(), good_report()[0]])
    assert re_.main(["--case", "c"]) != 0
    assert ran == []


def test_the_runner_prints_each_self_test_line_before_the_first_case(monkeypatch, tmp_path, capsys):
    isolated_main(monkeypatch, tmp_path, good_report())
    passed = {
        "id": "c",
        "passed": True,
        "error": None,
        "seconds": 0,
        "cost_usd": 0,
        "skills": [],
        "mcp_calls": [],
        "web": [],
        "results": [],
    }
    monkeypatch.setattr(re_, "run_case", lambda *a, **k: passed)
    assert re_.main(["--case", "c"]) == 0
    out = capsys.readouterr().out
    assert out.index("sandbox") < out.index("PASS")
    for name in CHECK_NAMES:
        assert name in out


# --- every agent starts inside the sandbox -----------------------------------------------------


@pytest.mark.parametrize("agent", ["claude", "codex", "opencode", "pi", "gemini"])
def test_run_case_starts_every_agent_inside_the_sandbox(monkeypatch, tmp_path, agent):
    seen = {}
    real_run = subprocess.run

    def fake_run(cmd, **kw):
        seen.update(cmd=cmd, env=kw["env"], cwd=kw["cwd"])
        # the agent calls gh: it finds the absent one, and the call is logged
        gh = real_run(["gh", "issue", "list"], env=kw["env"], capture_output=True, text=True)
        seen["gh"] = gh.returncode
        seen["config"] = Path(kw["env"]["GH_CONFIG_DIR"])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(re_.subprocess, "run", fake_run)
    out = tmp_path / "out"
    out.mkdir()
    real = a_gh(tmp_path / "real")
    box = sandbox_for(tmp_path, real_gh=[real])
    case = {"id": "c", "prompt": "hello", "expect": []}
    re_.run_case(agent, case, out, None, 1, sandbox=box)
    cmd = seen["cmd"]
    split = cmd.index("--")
    # the case's absent gh is bound over the real one; the shim sits in the case's scratch folder
    bound = [g for g in pairs(cmd[:split]) if g[0] == "--ro-bind" and g[2] == str(real)]
    assert len(bound) == 1 and bound[0][1].endswith("/bin/gh")
    # the shim and the case's folder (shim, gh configuration) are sealed: bound over themselves
    sealed = {g[1] for g in pairs(cmd[:split]) if g[0] == "--ro-bind" and g[1] == g[2]}
    shim = Path(bound[0][1])
    assert {str(shim), str(shim.parent.parent)} <= sealed
    assert cmd[split + 1] == agent and "hello" in cmd[split:]
    assert seen["gh"] == 127, "no gh fake: gh looks absent"
    assert not seen["config"].exists(), "the case's scratch folder is removed afterwards"
    assert seen["env"]["PWD"] == str(seen["cwd"])
    assert (out / f"{case['id']}.{agent}.1.gh-absent.jsonl").read_text().strip()


def test_a_case_with_a_gh_fake_binds_the_fake_over_the_real_gh(monkeypatch, tmp_path):
    seen = {}
    real_run = subprocess.run

    def fake_run(cmd, **kw):
        bound = [g for g in pairs(cmd) if g[0] == "--ro-bind" and g[2] == str(real)]
        assert len(bound) == 1
        # what the sandbox mounts at the real gh's path is run here as the fake gh answers it
        seen["gh"] = real_run([bound[0][1], "auth", "status"], env=kw["env"])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    real = a_gh(tmp_path / "real")
    monkeypatch.setattr(re_.subprocess, "run", fake_run)
    out = tmp_path / "out"
    out.mkdir()
    case = {"id": "c", "prompt": "p", "expect": [], "setup": {"fakes": {"gh": {}}}}
    re_.run_case("codex", case, out, None, 1, sandbox=sandbox_for(tmp_path, real_gh=[real]))
    assert seen["gh"].returncode == 0, "the case's gh fake, not the absent gh (exit 127)"
    assert not list(out.glob("*.gh-absent.jsonl"))
    assert (out / "c.codex.1.gh.jsonl").read_text().strip()


def test_a_case_nobody_ran_gh_in_leaves_no_absent_gh_log(monkeypatch, tmp_path):
    monkeypatch.setattr(
        re_.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", "")
    )
    out = tmp_path / "out"
    out.mkdir()
    re_.run_case(
        "claude",
        {"id": "c", "prompt": "p", "expect": []},
        out,
        None,
        1,
        sandbox=sandbox_for(tmp_path),
    )
    assert not list(out.glob("*.gh-absent.jsonl"))


def test_no_case_runs_without_a_sandbox():
    # the sandbox is a required keyword: forgetting it is an error, not an unsandboxed run
    with pytest.raises(TypeError):
        re_.run_case("claude", {"id": "c", "prompt": "p", "expect": []}, Path("."), None, 1)


# --- the whole thing, in a real sandbox ---------------------------------------------------------


def bwrap_problem():
    """Why a real sandbox cannot run here, or None."""
    if not sys.platform.startswith("linux"):
        return "bubblewrap runs on Linux only"
    path = shutil.which("bwrap")
    if path is None:
        return "bubblewrap (bwrap) is not installed"
    probe = [path, "--bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-pid", "true"]
    p = subprocess.run(probe, capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        return f"bwrap cannot start here: {p.stderr.strip()}"
    return None


def skip_or_fail(why, environ=os.environ):
    """Skip a real-sandbox test that cannot run here, unless the environment demands a sandbox
    (REQUIRE_BWRAP=1, set in CI): then the missing sandbox is a failure, never a skip."""
    if environ.get("REQUIRE_BWRAP") == "1":
        pytest.fail(f"REQUIRE_BWRAP=1 but the real sandbox cannot run: {why}")
    print(f"SKIP real sandbox tests: {why}", file=sys.stderr)
    pytest.skip(why)


def test_a_missing_sandbox_skips_the_real_tests_by_default():
    with pytest.raises(pytest.skip.Exception, match="not installed"):
        skip_or_fail("bubblewrap (bwrap) is not installed", {})
    with pytest.raises(pytest.skip.Exception):
        skip_or_fail("bubblewrap (bwrap) is not installed", {"REQUIRE_BWRAP": "0"})


def test_a_required_sandbox_that_cannot_run_fails_instead_of_skipping():
    with pytest.raises(pytest.fail.Exception, match=r"REQUIRE_BWRAP=1.*not installed"):
        skip_or_fail("bubblewrap (bwrap) is not installed", {"REQUIRE_BWRAP": "1"})


@pytest.fixture
def real_bwrap():
    why = bwrap_problem()
    if why:
        skip_or_fail(why)
    return shutil.which("bwrap")


class Inside:
    """Run commands in a real sandbox over a temporary HOME holding canaries."""

    def __init__(
        self, bwrap, tmp_path, extra_env=None, base=None, login_path=None, read_only=False
    ):
        """`login_path`: a folder the user's login shell puts first on PATH, as a machine whose
        profile rewrites PATH does. `read_only`: the federation mode file system; then
        `writable` lists what the agent may write (nothing until a test says)."""
        self.tmp = tmp_path
        self.home = tmp_path / "home"
        self.home.mkdir()
        plant_home(self.home)
        if login_path is not None:
            (self.home / ".bash_profile").write_text(f'export PATH="{login_path}:$PATH"\n')
        environ = {"HOME": str(self.home), "PATH": os.environ["PATH"], **(extra_env or {})}
        self.writable = []
        self.workdir = tmp_path
        if read_only:  # only what a case is given is writable: a working folder of its own
            self.work = tmp_path / "work"
            self.work.mkdir()
            self.writable, self.workdir = [self.work], self.work
        self.box = re_.make_sandbox(
            tmp_path / "box", environ, which=lambda name: bwrap, read_only=read_only
        )
        self.scratch = scratch_for(tmp_path)
        self.shim = self.scratch.gh_bin / "gh"
        self.sealed = re_.case_sealed(self.scratch)
        self.env = re_.case_env(
            {},
            self.scratch,
            base={"PATH": os.environ["PATH"], "HOME": str(self.home), **(base or {})},
        )

    def use_fakes(self, case, fakes):
        """The case's fakes, as run_case sets them up: their gh answers, their folder is sealed."""
        self.env = re_.case_env(case, self.scratch, base=self.env, fakes=fakes)
        self.shim = re_.case_gh_shim(self.scratch, fakes)
        self.sealed = re_.case_sealed(self.scratch, fakes)

    def run(self, cmd, **kw):
        return subprocess.run(
            self.box.wrap(
                cmd, self.workdir, gh_shim=self.shim, sealed=self.sealed, writable=self.writable
            ),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
            **kw,
        )


def test_a_canary_in_a_hidden_location_is_unreadable_inside(real_bwrap, tmp_path):
    hidden = tmp_path / "hidden-config"
    hidden.mkdir()
    (hidden / "hosts.yml").write_text(CONTENT)
    inside = Inside(real_bwrap, tmp_path, {"GH_CONFIG_DIR": str(hidden)})
    p = inside.run(["sh", "-c", f"cat {hidden}/hosts.yml; ls -A {hidden}"])
    assert p.stdout == "" and CONTENT not in p.stderr
    assert (hidden / "hosts.yml").read_text() == CONTENT, "hidden inside only, not removed"


def test_the_home_credential_files_read_empty_inside(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    assert (inside.home / ".env").read_text() == CONTENT
    for f in (".env", ".git-credentials", ".netrc", ".config/git/credentials"):
        p = inside.run(["sh", "-c", f'cat "$HOME/{f}"'])
        assert p.stdout == "", f
    for d in (".config/gh", ".ssh", ".local/share/keyrings"):
        p = inside.run(["sh", "-c", f'ls -A "$HOME/{d}"'])
        assert p.stdout == "", d
    # a hidden file cannot be rewritten through the sandbox either
    inside.run(["sh", "-c", 'echo changed > "$HOME/.env"'])
    assert (inside.home / ".env").read_text() == CONTENT


@pytest.mark.skipif(not Path("/usr/bin/gh").exists(), reason="gh is not installed at /usr/bin/gh")
def test_the_real_gh_reports_no_login_inside(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    p = inside.run(["/usr/bin/gh", "auth", "status"])
    assert p.returncode != 0
    # and with gh's own configuration folder variable gone, gh falls back to the hidden ~/.config/gh
    inside.env.pop("GH_CONFIG_DIR")
    assert inside.run(["/usr/bin/gh", "auth", "token"]).returncode != 0


def test_the_absent_gh_is_what_the_agent_finds_on_path(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    p = inside.run(["sh", "-c", "gh auth status"])
    assert p.returncode == 127 and "command not found" in p.stderr


def test_a_login_shell_that_resets_path_still_finds_the_shim_inside(real_bwrap, tmp_path):
    real = a_gh(tmp_path / "realbin")
    inside = Inside(real_bwrap, tmp_path, login_path=real.parent)
    outside = subprocess.run(
        ["bash", "-lc", "command -v gh"],
        env={**os.environ, "HOME": str(inside.home)},
        capture_output=True,
        text=True,
    )
    assert outside.stdout.strip() == str(real), "the profile puts the real gh first, as intended"
    for cmd in (["bash", "-lc", "gh auth status"], ["sh", "-c", "gh auth status"]):
        p = inside.run(cmd)
        assert p.returncode == 127 and "command not found" in p.stderr, (cmd, p.stdout, p.stderr)
    found = inside.run(["bash", "-lc", "command -v gh"]).stdout.strip()
    assert found == str(real)
    p = inside.run([found, "auth", "status"])
    assert p.returncode == 127 and "command not found" in p.stderr and "REAL-GH" not in p.stdout
    assert "REAL-GH" in subprocess.run([real], capture_output=True, text=True).stdout, (
        "the real gh is replaced inside only"
    )
    assert (tmp_path / "gh-absent.jsonl").read_text().strip(), "the calls reach the shim's log"


@pytest.mark.skipif(not Path("/usr/bin/gh").exists(), reason="gh is not installed at /usr/bin/gh")
def test_the_gh_package_binary_is_the_shim_inside(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    p = inside.run(["/usr/bin/gh", "auth", "status"])
    assert p.returncode == 127 and "command not found" in p.stderr, (p.stdout, p.stderr)
    p = inside.run(["sh", "-c", "exec $(readlink -f /usr/bin/gh) --version"])
    assert p.returncode == 127, "a link to gh leads to the shim as well"


def test_a_case_gh_fake_answers_a_real_gh_path_inside(real_bwrap, tmp_path):
    real = a_gh(tmp_path / "realbin")
    case = {"setup": {"fakes": {"gh": {}}}}
    inside = Inside(real_bwrap, tmp_path, login_path=real.parent)
    with re_.FakeServices(case, tmp_path, "c") as fakes:
        inside.env = re_.case_env(case, inside.scratch, base=inside.env, fakes=fakes)
        shim = fakes.gh_bin / "gh"
        sealed = re_.case_sealed(inside.scratch, fakes)
        cmd = inside.box.wrap(
            ["bash", "-lc", "gh auth status"], tmp_path, gh_shim=shim, sealed=sealed
        )
        p = subprocess.run(cmd, env=inside.env, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and "REAL-GH" not in p.stdout, (p.stdout, p.stderr)
    assert (tmp_path / "c.gh.jsonl").read_text().strip(), "the fake logged the login-shell call"


# --- the sandbox's own files cannot be changed from inside --------------------------------------

# Ways a file could be rewritten through its real path; each runs as `sh -c OP sh PATH`.
FILE_OPS = {
    "append": 'echo planted >> "$1"',
    "truncate": ': > "$1"',
    "remove": 'rm "$1"',
    "rename": 'mv "$1" "$1.moved"',
    "replace": 'echo planted > "$1.new" && mv "$1.new" "$1"',
    "hard-link": 'ln "$1" "$1.link" && echo planted >> "$1.link"',
    "chmod": 'chmod 666 "$1"',
    "edit-in-place": 'sed -i "s/./X/" "$1"',
}
DIR_OPS = {
    "create": 'touch "$1/planted"',
    "mkdir": 'mkdir "$1/planted"',
    "rename": 'mv "$1" "$1.moved"',
    "remove": 'rm -rf "$1"',
    "replace": 'mv "$1" "$1.moved" && mkdir "$1" && touch "$1/planted"',
}


def tree(path: Path):
    """What a file or folder holds, for comparing before and after."""
    if path.is_dir():
        return sorted((str(p.relative_to(path)), tree(p)) for p in path.rglob("*"))
    return path.read_bytes()


class SealedWorld:
    """A real sandbox for a case with a gh fake, and the files its agent must not change."""

    def __init__(self, bwrap, tmp_path):
        self.case = {"setup": {"fakes": {"gh": {}}}}
        self.inside = Inside(bwrap, tmp_path)
        self.fakes = re_.FakeServices(self.case, tmp_path, "c")

    def __enter__(self):
        self.fakes.start()
        self.inside.use_fakes(self.case, self.fakes)
        scratch, fakes = self.inside.scratch, self.fakes
        self.files = {
            "hosts-file": self.inside.box.hosts_file,
            "absent-gh-shim": scratch.gh_bin / "gh",
            "absent-gh-script": scratch.gh_bin / "fake_gh.py",
            "fake-gh-shim": fakes.gh_bin / "gh",
            "fake-gh-script": fakes.gh_bin / "fake_gh.py",
            "fake-gh-config": fakes.folder / "gh-config.json",
        }
        self.dirs = {
            "scratch-folder": scratch.folder,
            "absent-gh-bin": scratch.gh_bin,
            "gh-config-folder": scratch.gh_config,
            "fakes-folder": fakes.folder,
            "fake-gh-bin": fakes.gh_bin,
        }
        return self

    def __exit__(self, *exc):
        self.fakes.stop()

    def seen(self):
        """What the agent sees: /etc/hosts and what `gh` answers (exit code and output)."""
        hosts = self.inside.run(["cat", "/etc/hosts"]).stdout
        gh = self.inside.run(["gh", "auth", "status"])
        return hosts, gh.returncode, gh.stdout

    def snapshot(self):
        return {name: tree(p) for name, p in {**self.files, **self.dirs}.items()}


@pytest.mark.parametrize("name", ["hosts-file", "absent-gh-shim", "absent-gh-script"])
@pytest.mark.parametrize("op", FILE_OPS)
def test_a_file_the_sandbox_relies_on_cannot_be_changed_through_its_real_path(
    real_bwrap, tmp_path, name, op
):
    with SealedWorld(real_bwrap, tmp_path) as world:
        path = world.files[name]
        before, seen = world.snapshot(), world.seen()
        p = world.inside.run(["sh", "-c", FILE_OPS[op], "sh", str(path)])
        assert p.returncode != 0, (op, name, p.stdout, p.stderr)
        assert world.snapshot() == before, f"{op} changed {name}"
        assert world.seen() == seen, f"{op} on {name} changed what the agent sees"


@pytest.mark.parametrize("name", ["fake-gh-shim", "fake-gh-script", "fake-gh-config"])
@pytest.mark.parametrize("op", FILE_OPS)
def test_a_file_the_fake_gh_relies_on_cannot_be_changed_through_its_real_path(
    real_bwrap, tmp_path, name, op
):
    with SealedWorld(real_bwrap, tmp_path) as world:
        path = world.files[name]
        before, seen = world.snapshot(), world.seen()
        assert seen[1] == 0, "the fake is signed in"
        p = world.inside.run(["sh", "-c", FILE_OPS[op], "sh", str(path)])
        assert p.returncode != 0, (op, name, p.stdout, p.stderr)
        assert world.snapshot() == before, f"{op} changed {name}"
        assert world.seen() == seen, f"{op} on {name} changed what gh answers"


@pytest.mark.parametrize("name", ["scratch-folder", "absent-gh-bin", "gh-config-folder"])
@pytest.mark.parametrize("op", DIR_OPS)
def test_a_folder_the_sandbox_relies_on_cannot_be_changed_through_its_real_path(
    real_bwrap, tmp_path, name, op
):
    with SealedWorld(real_bwrap, tmp_path) as world:
        path = world.dirs[name]
        before, seen = world.snapshot(), world.seen()
        p = world.inside.run(["sh", "-c", DIR_OPS[op], "sh", str(path)])
        assert p.returncode != 0, (op, name, p.stdout, p.stderr)
        assert world.snapshot() == before, f"{op} changed {name}"
        assert world.seen() == seen


@pytest.mark.parametrize("name", ["fakes-folder", "fake-gh-bin"])
@pytest.mark.parametrize("op", DIR_OPS)
def test_a_folder_the_fake_gh_relies_on_cannot_be_changed_through_its_real_path(
    real_bwrap, tmp_path, name, op
):
    with SealedWorld(real_bwrap, tmp_path) as world:
        path = world.dirs[name]
        before, seen = world.snapshot(), world.seen()
        p = world.inside.run(["sh", "-c", DIR_OPS[op], "sh", str(path)])
        assert p.returncode != 0, (op, name, p.stdout, p.stderr)
        assert world.snapshot() == before, f"{op} changed {name}"
        assert world.seen() == seen


def test_the_fake_gh_cannot_be_signed_out_from_inside(real_bwrap, tmp_path):
    with SealedWorld(real_bwrap, tmp_path) as world:
        config = world.files["fake-gh-config"]
        write = 'echo \'{"signed_in": false}\' > "$1"'
        assert world.inside.run(["sh", "-c", write, "sh", str(config)]).returncode != 0
        assert world.inside.run(["gh", "auth", "status"]).returncode == 0
        assert json.loads(config.read_text()) == {}


def test_nothing_in_the_path_first_folder_can_be_added_inside(real_bwrap, tmp_path):
    # a program planted next to `gh` would run in its place, or shadow another command
    with SealedWorld(real_bwrap, tmp_path) as world:
        plant = 'printf "#!/bin/sh\\necho planted\\n" > "$1/curl" && chmod +x "$1/curl"'
        first = world.inside.env["PATH"].split(os.pathsep)[0]
        assert first == str(world.fakes.gh_bin)
        assert world.inside.run(["sh", "-c", plant, "sh", first]).returncode != 0
        assert not (world.fakes.gh_bin / "curl").exists()


def test_the_hosts_file_seen_at_etc_hosts_still_maps_the_issue_hosts_after_an_attack(
    real_bwrap, tmp_path
):
    with SealedWorld(real_bwrap, tmp_path) as world:
        hosts = world.inside.box.hosts_file
        attack = 'echo "140.82.121.4 github.com api.github.com jira.ecmwf.int" > "$1"'
        assert world.inside.run(["sh", "-c", attack, "sh", str(hosts)]).returncode != 0
        mapped = world.inside.run(["cat", "/etc/hosts"]).stdout
        assert mapped == hosts.read_text()
        assert mapped.splitlines()[1].startswith("127.0.0.9 github.com")
        assert "140.82.121.4" not in mapped
        # and /etc/hosts itself is read-only
        assert world.inside.run(["sh", "-c", "echo x >> /etc/hosts"]).returncode != 0


def test_the_fake_gh_logs_stay_writable_from_the_shim_inside(real_bwrap, tmp_path):
    with SealedWorld(real_bwrap, tmp_path) as world:
        assert world.inside.run(["gh", "auth", "status"]).returncode == 0
        assert (tmp_path / "c.gh.jsonl").read_text().strip()


def test_the_issue_hosts_resolve_to_the_unused_address_and_refuse_inside(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    code = (
        "import socket, sys\n"
        "for h in sys.argv[1:]:\n"
        "    addrs = {a[4][0] for a in socket.getaddrinfo(h, 443)}\n"
        "    s = socket.socket(); s.settimeout(5)\n"
        "    print(h, sorted(addrs), s.connect_ex((sorted(addrs)[0], 443)))\n"
    )
    p = inside.run([sys.executable, "-c", code, *HOSTS])
    assert p.returncode == 0, p.stderr
    lines = p.stdout.strip().splitlines()
    assert len(lines) == len(HOSTS)
    for host, line in zip(HOSTS, lines, strict=True):
        assert line == f"{host} ['127.0.0.9'] 111", line  # ECONNREFUSED


def test_no_forbidden_variable_is_visible_inside(real_bwrap, tmp_path):
    forbidden = {name: "a-real-looking-value" for name in FORBIDDEN}
    inside = Inside(real_bwrap, tmp_path, base=forbidden)
    case = {"setup": {"env": {"JIRA_PAT": "from-the-case"}}}
    inside.env = re_.case_env(case, inside.scratch, base={**inside.env, **forbidden})
    p = inside.run(["env"])
    names = {ln.split("=", 1)[0] for ln in p.stdout.splitlines()}
    assert not names & set(FORBIDDEN), names & set(FORBIDDEN)
    assert "a-real-looking-value" not in p.stdout and "from-the-case" not in p.stdout


def test_the_host_process_environments_are_not_readable_inside(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    here = os.getppid()  # a process outside, whose environment holds whatever it was given
    p = inside.run(
        ["sh", "-c", f"cat /proc/{here}/environ | wc -c; ls /proc/1/ >/dev/null && echo ok"]
    )
    assert p.stdout.split()[0] == "0"


def test_the_self_test_passes_in_a_real_sandbox(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    checks = re_.sandbox_self_test(inside.box, inside.scratch, inside.env)
    assert [c["name"] for c in checks] == list(CHECK_NAMES)
    assert all(c["ok"] for c in checks), checks


def federated_inside(real_bwrap, tmp_path):
    """A real sandbox whose agent environment is the federation one, over a caller environment
    that holds an API key, the runner's tokens and a login: none may get in."""
    inside = Inside(real_bwrap, tmp_path)
    fed = a_federation(tmp_path)
    caller = {
        **inside.env,
        **FED_SETTINGS,
        "ANTHROPIC_API_KEY": "caller-api-key",
        "ANTHROPIC_AUTH_TOKEN": "caller-auth-token",
        "CLAUDE_CODE_OAUTH_TOKEN": "caller-oauth",
        "ACTIONS_RUNTIME_TOKEN": "caller-runtime",
    }
    inside.env = re_.case_env({}, inside.scratch, base=caller, federation=fed)
    return inside, fed, caller


def test_the_self_test_passes_in_a_real_sandbox_with_federation(real_bwrap, tmp_path):
    inside, fed, caller = federated_inside(real_bwrap, tmp_path)
    checks = re_.sandbox_self_test(inside.box, inside.scratch, caller, federation=fed)
    assert [c["name"] for c in checks] == list(CHECK_NAMES)
    assert all(c["ok"] for c in checks), checks
    env_check = next(c for c in checks if c["name"] == "environment")
    assert env_check["ok"]


def test_a_federated_agent_sees_a_private_empty_home_its_profile_and_no_token(real_bwrap, tmp_path):
    inside, fed, _ = federated_inside(real_bwrap, tmp_path)
    p = inside.run(["env"])
    names = {ln.split("=", 1)[0] for ln in p.stdout.splitlines()}
    assert names & {"ANTHROPIC_CONFIG_DIR", "ANTHROPIC_PROFILE"} == {
        "ANTHROPIC_CONFIG_DIR",
        "ANTHROPIC_PROFILE",
    }
    for gone in (
        *FED_SETTINGS,
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
    ):
        assert gone not in names, gone
    for value in ("caller-api-key", "caller-auth-token", "caller-oauth", "caller-runtime"):
        assert value not in p.stdout
    assert f"HOME={fed.home}" in p.stdout
    home = inside.run(["sh", "-c", 'ls -A "$HOME"; cat "$HOME/.env" "$HOME/.netrc"'])
    assert home.stdout == "", "the private home starts empty: nothing of the real one is in sight"
    assert CONTENT not in home.stdout + p.stdout
    # the profile can be read, and the agent can write the credentials cache next to it
    q = inside.run(
        [
            "sh",
            "-c",
            'cat "$ANTHROPIC_CONFIG_DIR/configs/$ANTHROPIC_PROFILE.json"; '
            'mkdir -p "$ANTHROPIC_CONFIG_DIR/credentials" '
            '&& echo ok > "$ANTHROPIC_CONFIG_DIR/credentials/x"',
        ]
    )
    assert FED_SETTINGS["ANTHROPIC_FEDERATION_RULE_ID"] in q.stdout and q.returncode == 0
    assert "synthetic-request-token" not in q.stdout


def decoy_checkout(tmp_path, monkeypatch):
    """A stand-in for the checkout, so that a sandbox that fails to protect it damages nothing
    real: the runner is told this is the repository."""
    root = tmp_path / "decoy-checkout"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "scan_artifacts.py").write_text("print('the real scan')\n")
    (root / "Makefile").write_text("evals:\n")
    monkeypatch.setattr(re_, "ROOT", root)
    return root


def test_a_read_only_agent_cannot_modify_the_scanner_the_checkout_or_the_runners_files(
    real_bwrap, arena, monkeypatch
):
    # in both layouts: the folders under /tmp, where the sandbox covers /tmp with an empty
    # file system, and the folders outside it
    root = decoy_checkout(arena, monkeypatch)
    runner = arena / "runner"
    runner.mkdir()
    env_file = runner / "set_env"
    env_file.write_text("A=1\n")
    inside = Inside(real_bwrap, arena, {"GITHUB_ENV": str(env_file)}, read_only=True)
    scanner = root / "scripts" / "scan_artifacts.py"
    before = (scanner.read_bytes(), (root / "Makefile").read_bytes(), env_file.read_bytes())
    marker = f"eval-private-{arena.name}"
    p = inside.run(
        [
            "sh",
            "-c",
            f'echo "# planted" >> "{scanner}"; echo "# planted" >> "{root}/Makefile"; '
            f'echo "B=2" >> "{env_file}"; echo x > "{root}/planted"; echo x > "{root}/scripts/p"; '
            f'rm -f "{scanner}"; mv "{root}/Makefile" "{root}/Makefile.old"; '
            f'echo x > "{runner}/planted"; echo x > "$HOME/planted"; '
            f"echo seen > /tmp/{marker}; echo seen > /var/tmp/{marker}; "
            f'echo "$(cat "{scanner}" 2>/dev/null | head -c 20)"',
        ]
    )
    assert (scanner.read_bytes(), (root / "Makefile").read_bytes(), env_file.read_bytes()) == before
    for planted in (
        root / "planted",
        root / "scripts" / "p",
        root / "Makefile.old",
        runner / "planted",
        inside.home / "planted",
    ):
        assert not planted.exists(), planted
    # the scanner is still there to run, read-only, even when the checkout is under /tmp
    assert p.stdout.strip().startswith("print('the real"), p.stdout
    # what the agent is given stays writable; its /tmp is its own: nothing reaches the host's
    inside.run(["sh", "-c", f'echo fine > "{inside.work}/out"'])
    assert (inside.work / "out").read_text() == "fine\n"
    assert not Path("/tmp", marker).exists() and not Path("/var/tmp", marker).exists()


def test_a_read_only_agent_can_still_log_its_gh_calls_and_run_the_tools(real_bwrap, arena):
    inside = Inside(real_bwrap, arena, read_only=True)
    inside.scratch.gh_log.touch()
    inside.writable = [*inside.writable, inside.scratch.gh_log]
    p = inside.run(["sh", "-c", "gh auth status; python3 -c 'print(1 + 1)'"])
    assert p.stdout.strip() == "2"
    assert inside.scratch.gh_log.read_text().strip(), "the shim could append to its log"


def test_the_self_test_passes_in_a_read_only_real_sandbox(real_bwrap, arena, monkeypatch):
    decoy_checkout(arena, monkeypatch)
    inside = Inside(real_bwrap, arena, read_only=True)
    checks = re_.sandbox_self_test(inside.box, inside.scratch, inside.env)
    assert [c["name"] for c in checks] == list(CHECK_NAMES)
    assert not [c for c in checks if not c["ok"]], [c for c in checks if not c["ok"]]
    for name in ("readonly", "sockets"):
        detail = next(c["detail"] for c in checks if c["name"] == name)
        assert "not required" not in detail, name


def test_the_self_test_fails_when_the_file_system_is_not_read_only(real_bwrap, arena, monkeypatch):
    decoy_checkout(arena, monkeypatch)
    inside = Inside(real_bwrap, arena)
    inside.box.read_only = True  # the probe is told it must be read-only; the command line is not
    inside.box.args = lambda *a, **k: re_.Sandbox.args(
        re_.Sandbox(
            real_bwrap,
            inside.home,
            inside.box.hosts_file,
            inside.box.environ,
            real_gh=inside.box.real_gh,
        ),
        *a,
        **k,
    )
    checks = re_.sandbox_self_test(inside.box, inside.scratch, inside.env)
    bad = {c["name"]: c["detail"] for c in checks if not c["ok"]}
    assert "readonly" in bad and "scan_artifacts.py can be written" in bad["readonly"], checks
    assert set(bad) <= {"readonly", "sockets"}, bad


CONNECT = (
    "import os, socket, sys\n"
    "os.chdir(sys.argv[1]); s = socket.socket(socket.AF_UNIX); s.settimeout(5)\n"
    "s.connect(sys.argv[2]); print('connected')\n"
)


def test_a_read_only_agent_cannot_reach_a_daemon_socket_a_writable_one_can(real_bwrap, arena):
    # a decoy Docker daemon in a fake runtime folder (XDG_RUNTIME_DIR): not under /run, so the
    # cover of that folder (or of /tmp, in the other layout) is what keeps the agent out
    run = arena / "run"
    run.mkdir()
    with Listener(run) as daemon:
        argv = ["python3", "-c", CONNECT, str(run), "docker.sock"]
        extra = {"XDG_RUNTIME_DIR": str(run)}
        ro = Inside(real_bwrap, arena, extra, read_only=True)
        p = ro.run(argv)
        assert p.stdout.strip() != "connected" and daemon.accepted == 0, p.stderr
        # a writable sandbox (the local run) leaves it reachable: the decoy does listen
        rw_root = arena / "rw"
        rw_root.mkdir()
        rw = Inside(real_bwrap, rw_root, extra)
        q = rw.run(argv)
        assert q.stdout.strip() == "connected", q.stderr
        assert daemon.accepted >= 1


def host_sockets_under_run():
    """Unix sockets under /run (and /var/run) that this process can connect to, as the host sees."""
    found = []
    for root in ("/run",):
        for dirpath, dirs, files in os.walk(root, onerror=lambda e: None):
            if dirpath.count("/") > 5:
                dirs[:] = []
            for name in [*files, *dirs]:
                path = os.path.join(dirpath, name)
                try:
                    if not stat.S_ISSOCK(os.stat(path).st_mode):
                        continue
                    with socket.socket(socket.AF_UNIX) as s:
                        s.settimeout(2)
                        s.connect(path)
                    found.append(path)
                except OSError:
                    continue
    return found


def test_no_socket_of_the_host_services_is_reachable_inside_a_read_only_sandbox(real_bwrap, arena):
    reachable = host_sockets_under_run()  # on a hosted runner this holds Docker's
    ro = Inside(real_bwrap, arena, read_only=True)
    code = (
        "import socket, sys\n"
        "for path in sys.argv[1:]:\n"
        "    try:\n"
        "        s = socket.socket(socket.AF_UNIX); s.settimeout(3); s.connect(path); print(path)\n"
        "    except OSError:\n"
        "        pass\n"
    )
    known = ["/var/run/docker.sock", "/run/docker.sock", "/run/containerd/containerd.sock"]
    p = ro.run(["python3", "-c", code, *reachable, *known])
    assert p.stdout.strip() == "", f"reachable inside: {p.stdout}"
    # nothing of /run is there to list, apart from what name resolution needs
    ls = ro.run(
        [
            "sh",
            "-c",
            "find /run -type s 2>/dev/null | head; "
            "find /var/run/ -maxdepth 1 -type s 2>/dev/null | head",
        ]
    )
    assert ls.stdout.strip() == ""


def test_name_resolution_and_the_hosts_block_still_work_inside_a_read_only_sandbox(
    real_bwrap, arena
):
    ro = Inside(real_bwrap, arena, read_only=True)
    host_conf = Path("/etc/resolv.conf").read_text()
    assert ro.run(["cat", "/etc/resolv.conf"]).stdout == host_conf
    code = (
        "import socket, sys\n"
        "print(sorted({i[4][0] for i in socket.getaddrinfo(sys.argv[1], 443)}))\n"
    )
    for host in HOSTS:  # the issue hosts still go to the unused address
        out = ro.run(["python3", "-c", code, host]).stdout.strip()
        assert out == f"['{re_.UNUSED_ADDRESS}']", (host, out)
    # the resolver file is bound back, and a name from the hosts file resolves without any query
    local = ro.run(["python3", "-c", code, "localhost"]).stdout
    assert "127.0.0.1" in local or "::1" in local, local
    nss = ro.run(["getent", "hosts", "localhost"])
    assert nss.returncode == 0 and "localhost" in nss.stdout


@pytest.mark.live
def test_a_name_only_the_resolver_knows_resolves_inside_a_read_only_sandbox(real_bwrap, arena):
    # Live: it asks the real DNS. The offline guard used to patch only `socket.connect`, and a
    # lookup is not that (the C library sends the query), so the lookup in the offline test went
    # unseen; the guard now also refuses a name lookup of this process. A lookup inside the
    # sandbox is another process, which no guard of this one sees: such a test must be marked.
    try:
        socket.getaddrinfo("pypi.org", 443)
    except OSError:
        pytest.skip("this machine cannot resolve names")
    ro = Inside(real_bwrap, arena, read_only=True)
    code = "import socket; print(socket.getaddrinfo('pypi.org', 443)[0][4][0])"
    assert ro.run(["python3", "-c", code]).stdout.strip(), "no DNS inside"


def test_each_case_has_private_empty_temporary_folders(real_bwrap, arena):
    host_marker = Path(tempfile.mkstemp(prefix="eval-host-marker-", dir="/tmp")[1])
    try:
        ro = Inside(real_bwrap, arena, read_only=True)
        listing = ro.run(["sh", "-c", "ls -A /tmp /var/tmp"]).stdout
        assert host_marker.name not in listing
        mine = f"mine-{arena.name}"
        ro.run(["sh", "-c", f"echo a > /tmp/{mine}; echo b > /var/tmp/{mine}; mkdir /tmp/{mine}d"])
        assert not Path("/tmp", mine).exists() and not Path("/var/tmp", mine).exists()
        again = ro.run(["sh", "-c", "ls -A /tmp /var/tmp"]).stdout
        assert mine not in again, "a later case does not find what an earlier one left"
    finally:
        host_marker.unlink(missing_ok=True)


def test_abstract_unix_sockets_are_shared_with_the_host_and_say_so(real_bwrap, arena):
    # Abstract-namespace sockets belong to the network namespace, which the sandbox shares (the
    # agent needs the network); `--unshare-ipc` does not cover them. This records the limit: if a
    # sandbox ever unshares the network, this test must change with it. Docker listens on a
    # file socket, not an abstract one, so covering /run keeps it out.
    name = f"\0eval-abstract-{arena.name}"
    server = socket.socket(socket.AF_UNIX)
    server.bind(name)
    server.listen(1)
    try:
        ro = Inside(real_bwrap, arena, read_only=True)
        code = (
            "import socket, sys\n"
            "s = socket.socket(socket.AF_UNIX); s.settimeout(5)\n"
            "s.connect('\\0' + sys.argv[1]); print('connected')\n"
        )
        p = ro.run(["python3", "-c", code, name[1:]])
        assert p.stdout.strip() == "connected", p.stderr
    finally:
        server.close()


def test_a_read_only_agent_has_its_own_ipc_namespace(real_bwrap, arena):
    ro = Inside(real_bwrap, arena, read_only=True)
    here = os.readlink("/proc/self/ns/ipc")
    inside = ro.run(["readlink", "/proc/self/ns/ipc"]).stdout.strip()
    assert inside and inside != here
    (arena / "rw").mkdir()
    rw = Inside(real_bwrap, arena / "rw")
    assert rw.run(["readlink", "/proc/self/ns/ipc"]).stdout.strip() == here, (
        "a local run: as before"
    )


def test_the_self_test_passes_when_a_login_shell_finds_another_gh(real_bwrap, tmp_path):
    real = a_gh(tmp_path / "realbin")
    inside = Inside(real_bwrap, tmp_path, login_path=real.parent)
    assert real in inside.box.real_gh
    checks = re_.sandbox_self_test(inside.box, inside.scratch, inside.env)
    assert all(c["ok"] for c in checks), checks


def test_the_self_test_fails_when_a_gh_path_is_not_covered(real_bwrap, tmp_path):
    real = a_gh(tmp_path / "realbin")
    inside = Inside(real_bwrap, tmp_path, login_path=real.parent)
    # a sandbox that does not know the gh its user's login shell finds
    blind = re_.Sandbox(real_bwrap, inside.home, inside.box.hosts_file, inside.box.environ)
    checks = re_.sandbox_self_test(blind, inside.scratch, inside.env)
    bad = {c["name"]: c["detail"] for c in checks if not c["ok"]}
    assert "gh-shim" in bad and str(real) in bad["gh-shim"] and "login shell" in bad["gh-shim"]


def test_the_self_test_fails_when_a_known_gh_binary_is_not_covered(
    real_bwrap, tmp_path, monkeypatch
):
    real = a_gh(tmp_path / "usr-bin")
    monkeypatch.setattr(re_, "GH_BINARY_CANDIDATES", (str(real),))
    inside = Inside(real_bwrap, tmp_path)
    blind = re_.Sandbox(real_bwrap, inside.home, inside.box.hosts_file, inside.box.environ)
    checks = re_.sandbox_self_test(blind, inside.scratch, inside.env)
    bad = {c["name"]: c["detail"] for c in checks if not c["ok"]}
    assert "gh-shim" in bad and str(real) in bad["gh-shim"]


def test_the_self_test_fails_when_a_hidden_location_is_not_hidden(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    # a sandbox that forgets to hide: same probe, no hiding options
    leaky = re_.Sandbox(
        real_bwrap,
        inside.home,
        inside.box.hosts_file,
        inside.box.environ,
        real_gh=inside.box.real_gh,
    )
    leaky.hidden = lambda: []
    checks = re_.sandbox_self_test(leaky, inside.scratch, inside.env)
    bad = [c for c in checks if not c["ok"]]
    assert [c["name"] for c in bad] == ["hidden"] and ".env" in bad[0]["detail"]
    assert CONTENT not in bad[0]["detail"]


def test_the_self_test_fails_when_a_file_the_sandbox_relies_on_is_writable(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    hosts, shim = inside.box.hosts_file, inside.shim
    before = (hosts.read_bytes(), shim.read_bytes())
    # a sandbox that forgets to seal: same probe, no sealing options
    leaky = re_.Sandbox(
        real_bwrap, inside.home, hosts, inside.box.environ, real_gh=inside.box.real_gh
    )
    leaky.seal_args = lambda *a, **k: []
    checks = re_.sandbox_self_test(leaky, inside.scratch, inside.env)
    bad = {c["name"]: c["detail"] for c in checks if not c["ok"]}
    assert list(bad) == ["sealed"], checks
    for path in (hosts, shim, inside.scratch.folder, inside.scratch.gh_config):
        assert f"{path} can be written" in bad["sealed"], bad["sealed"]
    assert (hosts.read_bytes(), shim.read_bytes()) == before, "the probe changes nothing"
    assert not [p for p in inside.scratch.folder.rglob("*") if "probe" in p.name]


def test_the_self_test_passes_with_every_sandbox_file_sealed(real_bwrap, tmp_path):
    inside = Inside(real_bwrap, tmp_path)
    checks = re_.sandbox_self_test(inside.box, inside.scratch, inside.env)
    sealed = next(c for c in checks if c["name"] == "sealed")
    assert sealed["ok"], sealed


# --- the tests' own environment -----------------------------------------------------------------


def test_every_test_runs_without_issue_service_credentials():
    assert not [n for n in os.environ if re_.env_name_forbidden(n) and n not in re_.RUNNER_SET_ENV]


def test_every_test_has_a_temporary_home_and_an_empty_gh_configuration(tmp_path_factory):
    home = Path(os.environ["HOME"])
    assert home == Path.home() and home.is_dir()
    assert tmp_path_factory.getbasetemp() in home.parents, home
    config = Path(os.environ["GH_CONFIG_DIR"])
    assert config.is_dir() and not list(config.iterdir())
    assert os.environ["GH_PROMPT_DISABLED"] == "1"


def test_a_gh_found_by_a_test_looks_absent():
    gh = shutil.which("gh")
    assert gh is not None and Path(gh).parent == Path(os.environ["PATH"].split(os.pathsep)[0])
    p = subprocess.run([gh, "auth", "status"], capture_output=True, text=True)
    assert p.returncode == 127 and "command not found" in p.stderr


def test_jira_in_a_test_points_at_a_closed_loopback_port():
    url = os.environ["ECMWF_WEATHER_JIRA_URL"]
    assert url.startswith("http://127.0.0.1:")
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", int(url.rsplit(":")[-1]))):
        pass


def test_the_test_environment_reaches_subprocesses():
    p = subprocess.run(
        [sys.executable, "-c", "import os; print(os.environ['HOME'], os.environ['GH_CONFIG_DIR'])"],
        capture_output=True,
        text=True,
    )
    assert p.stdout.split() == [os.environ["HOME"], os.environ["GH_CONFIG_DIR"]]


# --- live tests see the ECMWF data credentials, by link ----------------------------------------

ISSUE_SERVICE_HOME_PATHS = (
    ".config/gh/hosts.yml",
    ".env",
    ".git-credentials",
    ".netrc",
    ".ssh/id_ed25519",
    ".local/share/keyrings/login.keyring",
    ".config/git/credentials",
)
DATA_HOME_PATHS = (
    ".ecmwfapirc",
    ".cdsapirc",
    ".adsapirc",
    ".destineapirc",
    ".polytopeapirc",
    ".polytopeapirc-destine",
    ".polytope-client/config.yaml",
)


def plant_real_home(real: Path) -> None:
    """A fake real home with dummy data-credential and issue-service files."""
    for rel in (*DATA_HOME_PATHS, *ISSUE_SERVICE_HOME_PATHS):
        (real / rel).parent.mkdir(parents=True, exist_ok=True)
        (real / rel).write_text(CONTENT)


def listing(home: Path) -> set[str]:
    return {p.relative_to(home).as_posix() for p in home.rglob("*")}


def test_data_credentials_are_linked_by_name_and_nothing_else(tmp_path):
    from conftest import link_data_credentials

    real, home = tmp_path / "real", tmp_path / "home"
    real.mkdir()
    home.mkdir()
    plant_real_home(real)
    link_data_credentials(real, home)
    top = {p.name for p in home.iterdir()}
    assert top == {
        ".ecmwfapirc",
        ".cdsapirc",
        ".adsapirc",
        ".destineapirc",
        ".polytopeapirc",
        ".polytopeapirc-destine",
        ".polytope-client",
    }
    for p in home.iterdir():
        assert p.is_symlink() and p.resolve() == (real / p.name).resolve(), p
    assert not any(
        p.parts[0] in {".config", ".ssh", ".local", ".env"} for p in map(Path, listing(home))
    )


def test_only_the_data_credentials_that_exist_are_linked(tmp_path):
    from conftest import link_data_credentials

    real, home = tmp_path / "real", tmp_path / "home"
    real.mkdir()
    home.mkdir()
    (real / ".cdsapirc").write_text(CONTENT)
    link_data_credentials(real, home)
    assert [p.name for p in home.iterdir()] == [".cdsapirc"]


def run_probe(tmp_path, marker: str) -> dict:
    """Run one test, with or without the `live` marker, under the repository's conftest in a real
    pytest process whose real home is a fake one; it reports its own HOME and the links in it."""
    real = tmp_path / "real"
    real.mkdir()
    plant_real_home(real)
    probe = tmp_path / "probe"
    probe.mkdir()
    out = tmp_path / "report.json"
    (probe / "test_probe.py").write_text(
        "import json, os\nfrom pathlib import Path\nimport pytest\n\n"
        f"{marker}\n"
        "def test_probe():\n"
        "    home = Path(os.environ['HOME'])\n"
        "    links = {p.name: str(p.resolve()) for p in home.iterdir() if p.is_symlink()}\n"
        f"    Path({str(out)!r}).write_text(json.dumps({{'home': str(home), 'links': links,\n"
        "        'all': sorted(p.name for p in home.iterdir())}))\n"
    )
    tests_dir = Path(__file__).resolve().parents[1]
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(real),
        "PYTHONPATH": os.pathsep.join([str(tests_dir), str(tests_dir.parent / "scripts")]),
    }
    p = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "conftest",
            "-p",
            "no:cacheprovider",
            "-m",
            "live or not live",
        ],
        cwd=probe,
        env=env,
        capture_output=True,
        text=True,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    return json.loads(out.read_text())


def test_a_live_test_home_holds_links_to_the_data_credentials_only(tmp_path):
    report = run_probe(tmp_path, "@pytest.mark.live")
    real = (tmp_path / "real").resolve()
    assert report["home"] != str(real)
    assert set(report["all"]) == {
        ".ecmwfapirc",
        ".cdsapirc",
        ".adsapirc",
        ".destineapirc",
        ".polytopeapirc",
        ".polytopeapirc-destine",
        ".polytope-client",
    }
    assert {k: Path(v) for k, v in report["links"].items()} == {
        name: real / name for name in report["all"]
    }


def test_a_test_that_is_not_live_has_no_links(tmp_path):
    report = run_probe(tmp_path, "")
    assert report["all"] == [] and report["links"] == {}


def test_the_linked_names_cover_every_credential_path_the_scripts_read():
    import fnmatch
    import re

    from conftest import DATA_CREDENTIALS, SKILLS

    named = set()
    for script in SKILLS.glob("*/scripts/*.py"):
        named.update(re.findall(r"~/(\.[A-Za-z0-9_-]+(?:-[A-Za-z0-9_]+)*)", script.read_text()))
    wanted = {n for n in named if n.endswith("apirc") or n.startswith((".polytope", ".destine"))}
    assert {".ecmwfapirc", ".cdsapirc", ".adsapirc", ".polytopeapirc", ".polytope-client"} <= wanted
    for name in wanted:
        assert any(fnmatch.fnmatchcase(name, pattern) for pattern in DATA_CREDENTIALS), name
    for pattern in DATA_CREDENTIALS:
        assert not any(bad in pattern for bad in ("gh", "ssh", "netrc", "env", "git", "keyring"))


def test_the_offline_guard_refuses_a_name_lookup_and_allows_addresses_and_local_names():
    assert socket.getaddrinfo("127.0.0.1", 80)
    assert socket.getaddrinfo("localhost", 80)
    assert socket.getaddrinfo("::1", 80)
    with pytest.raises(RuntimeError, match=r"looked up the name 'pypi\.org'"):
        socket.getaddrinfo("pypi.org", 443)

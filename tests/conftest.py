# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
#
# SPDX-License-Identifier: Apache-2.0

import contextlib
import fnmatch
import importlib.util
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "plugins" / "ecmwf-weather" / "skills"
FIXTURES = Path(__file__).parent / "fixtures"


def load_script(skill: str, name: str):
    """Import plugins/ecmwf-weather/skills/<skill>/scripts/<name>.py as a module."""
    path = SKILLS / skill / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader, path
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def strict_script_env() -> dict[str, str]:
    """Environment for running a skill script or recipe as a subprocess: a deprecated API
    called by that code is an error.

    Libraries warn with stacklevel=2, so the warning is attributed to the calling module — the
    script's `__main__`. Deprecations raised inside third-party modules are left alone."""
    env = dict(os.environ)
    rule = "error::DeprecationWarning:__main__"
    env["PYTHONWARNINGS"] = f"{env['PYTHONWARNINGS']},{rule}" if env.get("PYTHONWARNINGS") else rule
    return env


_POLL_S = 0.1  # how often a stopping group is checked; also how long each pipe drain waits
_KILL_REAP_S = 5  # how long to wait for SIGKILLed processes to disappear


def _group_exists(pgid: int) -> bool:
    """Some process of the group is left (a zombie counts until its parent reaps it)."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # members exist, but none of ours
        return True
    return True


def _stop_process_group(proc: subprocess.Popen, grace: float):
    """SIGTERM the process group of `proc` and wait until `grace` seconds have passed or the whole
    group is gone, whichever comes first; then SIGKILL what is left. Returns the captured
    (stdout, stderr).

    The wait is on the group, not on the pipes: a descendant that closed its streams and ignores
    SIGTERM ends the output but not the group. The pipes are drained meanwhile, so a cleanup that
    prints a lot cannot block on a full pipe. `proc` is reaped first (a zombie leader would keep
    the group visible)."""
    pgid = proc.pid  # the group leader: the process started with start_new_session
    captured = None

    def wait_until_gone(seconds: float) -> bool:
        nonlocal captured
        end = time.monotonic() + seconds
        while True:
            if captured is None:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    captured = proc.communicate(timeout=_POLL_S)
            else:
                time.sleep(_POLL_S)
            if captured is not None and not _group_exists(pgid):
                return True
            if time.monotonic() >= end:
                return False

    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGTERM)
    if not wait_until_gone(grace):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGKILL)
        wait_until_gone(_KILL_REAP_S)
    return captured if captured is not None else proc.communicate()


def run_with_graceful_timeout(cmd, timeout: float, grace: float = 60, **kwargs):
    """`subprocess.run(cmd, capture_output=True, timeout=timeout)` that stops a timed-out command
    like Ctrl-C would instead of SIGKILLing only its first process.

    `subprocess.run` kills just the child it started. For `uv run script.py` that is `uv`, so the
    script's SIGTERM handler never runs (obs.py and mars.py delete their queued Web API job in
    it) and the script can outlive the test. Here the command runs in its own process group; on
    timeout the whole group gets SIGTERM, has `grace` seconds to finish its cleanup (a wrapper
    such as `uv run` forwards the signal too, so a script may get it twice and must ignore the
    repeat while it cleans up), and is then SIGKILLed. Raises `subprocess.TimeoutExpired` carrying
    the output captured so far. The same cleanup runs if the test is interrupted. `kwargs` go to
    `subprocess.Popen` (`text=True`, `env`, `cwd`, …); stdout and stderr are always captured."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        **kwargs,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except BaseException as exc:
        stdout, stderr = _stop_process_group(proc, grace)
        if isinstance(exc, subprocess.TimeoutExpired):
            raise subprocess.TimeoutExpired(cmd, timeout, output=stdout, stderr=stderr) from None
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


# The user's home, read before any test replaces HOME.
REAL_HOME = Path.home()

# The ECMWF data credential files and folders (names in the home folder; `*` matches any suffix)
# that the skills' scripts read: MARS and the Web API (~/.ecmwfapirc), CDS and ADS, Polytope
# (~/.polytopeapirc and its DestinE sibling ~/.polytopeapirc-destine, ~/.polytope-client) and
# DestinE (~/.destineapirc). Live tests need them; issue-service locations (gh configuration,
# ~/.env, ~/.git-credentials, ~/.netrc, ~/.ssh, keyrings) are deliberately absent.
# tests/evals/test_isolation.py checks this list against the paths named in the scripts.
DATA_CREDENTIALS = (
    ".ecmwfapirc",
    ".cdsapirc",
    ".adsapirc",
    ".destineapirc",
    ".polytopeapirc*",
    ".polytope-client",
)


def link_data_credentials(real_home: Path, home: Path) -> None:
    """Symlink each ECMWF data credential of `real_home` into `home` at the same relative path.

    Links only: the files are never opened, read or copied."""
    with os.scandir(real_home) as entries:
        names = sorted(e.name for e in entries)
    for name in names:
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in DATA_CREDENTIALS):
            (home / name).symlink_to(real_home / name)


@pytest.fixture(autouse=True)
def _no_issue_service_access(request, monkeypatch, tmp_path_factory):
    """No test, and no subprocess it starts, can file a real issue or find a login to do it.

    Filing needs a credential, so every test gets the eval agents' hygiene (the eval runner's
    own functions): the issue-service variables removed, a temporary HOME and an empty gh
    configuration folder (a real `gh` finds no login), a `gh` that looks absent first on PATH,
    and the JIRA host variable on a port nothing listens on. Tests marked `live` also find the
    ECMWF data credentials in that HOME, as links to the user's own files (like the eval agents,
    which keep their data credentials). A test that needs a fake gh or JIRA
    starts one from tests/fakes and sets these itself, after this fixture. Tests run outside
    bubblewrap (CI runners may not allow it); this is their whole isolation."""
    import run_evals

    for name in [n for n in os.environ if run_evals.env_name_forbidden(n)]:
        monkeypatch.delenv(name)
    scratch = tmp_path_factory.mktemp("isolation")
    home = scratch / "home"
    home.mkdir()
    if request.node.get_closest_marker("live"):
        link_data_credentials(REAL_HOME, home)
    gh_config = scratch / "gh-config"
    gh_config.mkdir()
    gh_bin = scratch / "bin"
    run_evals.write_gh_shim(gh_bin, scratch / "gh-absent.jsonl")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GH_CONFIG_DIR", str(gh_config))
    monkeypatch.setenv("GH_PROMPT_DISABLED", "1")
    monkeypatch.setenv("GH_NO_UPDATE_NOTIFIER", "1")
    monkeypatch.setenv("PATH", os.pathsep.join([str(gh_bin), os.environ.get("PATH", "")]))
    monkeypatch.setenv("ECMWF_WEATHER_JIRA_URL", run_evals.closed_loopback_url())


ARENA_LAYOUTS = ("under-slash-tmp", "outside-slash-tmp")


@pytest.fixture(params=ARENA_LAYOUTS)
def arena(request):
    """A directory a test allocates itself, in each of the two layouts the eval sandbox meets:
    under /tmp (where pytest puts temporary folders by default, and where the sandbox gives every
    case a private empty temporary file system), and outside it (a TMPDIR elsewhere, a checkout
    in the home folder). A test that builds a sandbox around its own folders uses this, not
    `tmp_path`, so it proves both."""
    if request.param == "under-slash-tmp":
        base = Path(tempfile.mkdtemp(prefix="eval-arena-", dir="/tmp"))
        parent = None
    else:
        parent = REAL_HOME / ".cache" / "ecmwf-eval-tests"
        if str(parent).startswith(("/tmp/", "/var/tmp/")):
            pytest.skip("the home folder is itself under /tmp: no layout outside it here")
        parent.mkdir(parents=True, exist_ok=True)
        base = Path(tempfile.mkdtemp(prefix="arena-", dir=parent))
    yield base.resolve()
    shutil.rmtree(base, ignore_errors=True)
    if parent is not None:
        with contextlib.suppress(OSError):
            parent.rmdir()


@pytest.fixture
def fixtures() -> Path:
    return FIXTURES


@pytest.fixture(autouse=True)
def _no_network_unless_live(request, monkeypatch):
    """Offline tests must not touch the network (loopback is allowed for local servers).

    Tests marked `live` may. This keeps `make test` fast and deterministic and catches code
    paths that silently go online (AGENTS.md -> Testing)."""
    if request.node.get_closest_marker("live"):
        return
    import socket

    real = socket.socket.connect

    def guarded(self, address):
        if self.family == socket.AF_UNIX:  # a file on this machine, not the network
            return real(self, address)
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost") and not str(host).startswith("/"):
            raise RuntimeError(
                f"offline test tried to connect to {host!r}; mark it live or "
                "inject the network call"
            )
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)

    # A name lookup is not a `connect` (the C library sends the query itself), so it needs its own
    # guard: only addresses and the local names resolve offline.
    import ipaddress

    real_lookup = socket.getaddrinfo

    def guarded_lookup(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        local = name in (None, "", "localhost") or str(name).endswith(".localhost")
        if not local:
            try:
                ipaddress.ip_address(name)
            except ValueError:
                raise RuntimeError(
                    f"offline test looked up the name {name!r}; mark it live or inject the lookup"
                ) from None
        return real_lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", guarded_lookup)

# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
# SPDX-License-Identifier: Apache-2.0
"""run_with_graceful_timeout: a timeout stops the whole process tree the way a user's Ctrl-C
would, so a script's SIGTERM handler (obs.py and mars.py delete their queued server-side job)
runs before the process is killed."""

import shutil
import subprocess
import sys
import time

import conftest
import pytest

# The fake child installs its SIGTERM handler, announces "ready", then waits. Modes:
#   term    - on SIGTERM write the marker file and exit
#   slow    - on SIGTERM take a second to "delete the job", write the marker, then exit
#   ignore  - on SIGTERM write the marker and carry on (only SIGKILL stops it)
#   chatty  - on SIGTERM print far more than a pipe holds, write the marker, then exit
CHILD = """
import os, signal, sys, time
mode, marker, pidfile = sys.argv[1:4]
open(pidfile, "w").write(str(os.getpid()))

def on_term(signum, frame):
    if mode == "slow":
        time.sleep(1)
    if mode == "chatty":
        sys.stdout.write("x" * 600_000)
        sys.stdout.flush()
    open(marker, "w").write(mode)
    if mode != "ignore":
        sys.exit(0)

signal.signal(signal.SIGTERM, on_term)
print("ready", flush=True)
print("warning", file=sys.stderr, flush=True)
while True:
    time.sleep(0.1)
"""


@pytest.fixture
def fake(tmp_path):
    """Command that runs the fake child behind a shell wrapper (as `uv run` wraps a script)
    and where it leaves its marker and process id."""
    script = tmp_path / "child.py"
    script.write_text(CHILD)
    marker, pidfile = tmp_path / "marker", tmp_path / "pid"

    def command(mode):
        wrapper = '"$0" "$@"; status=$?; exit $status'  # the shell stays alive above the child
        return ["sh", "-c", wrapper, sys.executable, str(script), mode, str(marker), str(pidfile)]

    return command, marker, pidfile


def alive(pid: int) -> bool:
    """The process exists and is not exiting: a zombie (Z) or dead (X) process, or one whose
    /proc entry disappears while it is read (ProcessLookupError), counts as gone."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rpartition(")")[2].split()[0] not in ("Z", "X")
    except (FileNotFoundError, ProcessLookupError):
        return False


def test_finished_command_returns_its_result():
    out = conftest.run_with_graceful_timeout(
        [
            sys.executable,
            "-c",
            "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)",
        ],
        timeout=30,
        text=True,
    )
    assert (out.returncode, out.stdout.strip(), out.stderr.strip()) == (3, "out", "err")


def test_timeout_term_reaches_the_grandchild_through_a_wrapper(fake):
    command, marker, _ = fake
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        conftest.run_with_graceful_timeout(command("term"), timeout=2, grace=20, text=True)
    assert marker.read_text() == "term"
    assert time.monotonic() - start < 15  # the child exited on SIGTERM, nothing waited the grace
    assert "ready" in caught.value.output and "warning" in caught.value.stderr
    assert caught.value.timeout == 2


def test_grace_lets_a_slow_cleanup_finish(fake):
    command, marker, pidfile = fake
    with pytest.raises(subprocess.TimeoutExpired):
        conftest.run_with_graceful_timeout(command("slow"), timeout=2, grace=20, text=True)
    assert marker.read_text() == "slow"  # the handler ran to its end before anything was killed
    assert not alive(int(pidfile.read_text()))


def test_child_that_ignores_sigterm_is_killed_after_the_grace(fake):
    command, marker, pidfile = fake
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        conftest.run_with_graceful_timeout(command("ignore"), timeout=2, grace=2, text=True)
    elapsed = time.monotonic() - start
    assert marker.read_text() == "ignore"  # it did get the SIGTERM
    assert 3.5 < elapsed < 20  # timeout + grace were honoured, then SIGKILL ended it
    assert "ready" in caught.value.output
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not alive(pid)


def test_output_written_during_the_grace_is_drained(fake):
    # a cleanup that logs more than a pipe holds must not block on a full pipe
    command, marker, _ = fake
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        conftest.run_with_graceful_timeout(command("chatty"), timeout=2, grace=20, text=True)
    assert marker.read_text() == "chatty"
    assert len(caught.value.output) > 500_000


# A wrapper that starts a grandchild which closes its standard streams and ignores SIGTERM, then
# exits on SIGTERM: the pipes reach end of file, but the process group is not gone.
DETACHED_WRAPPER = """
import subprocess, sys, time
pidfile = sys.argv[1]
grandchild = subprocess.Popen(
    [sys.executable, "-c",
     "import os, signal, sys, time\\n"
     "signal.signal(signal.SIGTERM, signal.SIG_IGN)\\n"
     "open(sys.argv[1], 'w').write(str(os.getpid()))\\n"
     "while True: time.sleep(0.1)",
     pidfile],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
print("ready", flush=True)
while True:
    time.sleep(0.1)
"""


def test_grandchild_that_closed_its_streams_and_ignores_sigterm_is_gone_afterwards(tmp_path):
    wrapper, pidfile = tmp_path / "wrapper.py", tmp_path / "pid"
    wrapper.write_text(DETACHED_WRAPPER)
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        conftest.run_with_graceful_timeout(
            [sys.executable, str(wrapper), str(pidfile)], timeout=2, grace=2, text=True
        )
    assert time.monotonic() - start > 3.5  # the grace was waited out, then SIGKILL
    assert not alive(int(pidfile.read_text()))  # no polling here: gone when the helper returns


# The script a stopped retrieval runs: obs.py's own handler and job cleanup around a fake
# Web API client whose job deletion takes a while and writes a marker only when it completes.
UV_SCRIPT = """
import importlib.util, os, sys, time, types
obs_path, marker = sys.argv[1:3]
sys.path.insert(0, os.path.dirname(obs_path))  # obs.py imports its sibling scripts

class Connection:
    def __init__(self, *a, **k):
        pass

    def cleanup(self):
        time.sleep(2)  # the DELETE request to the Web API
        open(marker, "w").write("deleted")

api = types.ModuleType("ecmwfapi.api")
api.Connection = Connection
pkg = types.ModuleType("ecmwfapi")
pkg.api = api
sys.modules["ecmwfapi"], sys.modules["ecmwfapi.api"] = pkg, api
spec = importlib.util.spec_from_file_location("obs", obs_path)
obs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(obs)

with obs._webapi_jobs_cancelled_on_interrupt():
    Connection()
    print("ready", flush=True)
    while True:
        time.sleep(0.1)
"""


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not on PATH")
def test_uv_run_script_finishes_its_job_cleanup_when_stopped(tmp_path):
    # `uv run` forwards SIGTERM to the script on top of the group signal: the script gets it twice
    script, marker = tmp_path / "retrieve.py", tmp_path / "marker"
    script.write_text(UV_SCRIPT)
    obs_py = conftest.SKILLS / "ecmwf-observations" / "scripts" / "obs.py"
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        conftest.run_with_graceful_timeout(
            ["uv", "run", "--no-project", "--quiet", str(script), str(obs_py), str(marker)],
            timeout=8,
            grace=30,
            text=True,
        )
    assert "ready" in caught.value.output  # the handler was installed when the signal came
    assert marker.read_text() == "deleted"


def test_bytes_output_when_not_text(fake):
    command, _, _ = fake
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        conftest.run_with_graceful_timeout(command("term"), timeout=2, grace=20)
    assert caught.value.output.startswith(b"ready")

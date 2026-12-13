# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
# SPDX-License-Identifier: Apache-2.0
"""The scan that runs before eval transcripts are uploaded: any credential stops it.

The workflow holds no stored key, so the scan needs none: it looks for Anthropic credentials
(`sk-ant-`: API keys and access tokens) and for GitHub identity tokens, and, when the variable
named by --env is set (local use), for that value too.
"""

import base64
import json
import os
import subprocess
import sys

import pytest
import scan_artifacts
from conftest import ROOT

# Synthetic values, never real credentials.
KEY = "sk-test-0123456789abcdefghijklmnopqrstuvwxyz-ABCDEFG"
VAR = "SCAN_TEST_KEY"
API_KEY = "sk-ant-api03-" + "AbCd0123" * 6
ACCESS_TOKEN = "sk-ant-oat01-" + "ZyXw9876" * 6
GITHUB_ISSUER = "https://token.actions.githubusercontent.com"


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def jwt(iss: str = GITHUB_ISSUER, **claims) -> str:
    """An unsigned, GitHub-shaped identity token."""
    header = b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    payload = b64url(
        json.dumps({"iss": iss, "aud": "https://api.anthropic.com", **claims}).encode()
    )
    return f"{header}.{payload}.{b64url(b'not-a-real-signature')}"


def scan(monkeypatch, capsys, paths, key=KEY, argv=()):
    if key is None:
        monkeypatch.delenv(VAR, raising=False)
    else:
        monkeypatch.setenv(VAR, key)
    rc = scan_artifacts.main(["--env", VAR, *argv, *map(str, paths)])
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_a_clean_tree_passes_and_prints_counts_only(tmp_path, monkeypatch, capsys):
    (tmp_path / "a.jsonl").write_text('{"final": "all good"}\n')
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "summary.json").write_text("[]")
    rc, out, err = scan(monkeypatch, capsys, [tmp_path])
    assert rc == 0, err
    assert "2 files" in out and "0 with a credential" in out and "0 read errors" in out
    assert "a.jsonl" not in out + err and KEY not in out + err


def test_a_file_holding_the_key_fails_and_the_key_is_never_printed(tmp_path, monkeypatch, capsys):
    (tmp_path / "ok.json").write_text("{}")
    (tmp_path / "t.jsonl").write_text(f'{{"cmd": "echo {KEY}"}}\n')
    rc, out, err = scan(monkeypatch, capsys, [tmp_path])
    assert rc == 1
    assert "1 with a credential" in out + err
    assert KEY not in out + err
    assert KEY[:12] not in out + err


def test_the_key_is_found_in_a_binary_file(tmp_path, monkeypatch, capsys):
    (tmp_path / "shot.png").write_bytes(b"\x89PNG\x00\xff" + KEY.encode() + b"\x00\x01")
    assert scan(monkeypatch, capsys, [tmp_path])[0] == 1


def test_the_key_is_found_across_a_read_chunk_boundary(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(scan_artifacts, "CHUNK", 16)
    for offset in range(len(KEY) + 16):
        f = tmp_path / "t.txt"
        f.write_bytes(b"x" * offset + KEY.encode() + b"y" * 5)
        assert scan(monkeypatch, capsys, [tmp_path])[0] == 1, offset


def test_the_key_in_a_file_name_fails(tmp_path, monkeypatch, capsys):
    (tmp_path / f"{KEY}.txt").write_text("nothing inside")
    rc, out, err = scan(monkeypatch, capsys, [tmp_path])
    assert rc == 1 and KEY not in out + err


def test_the_json_escaped_form_of_the_key_is_found(tmp_path, monkeypatch, capsys):
    key = 'sk-test-"quote"\\back/slash-0123456789abcdef'
    (tmp_path / "t.jsonl").write_text('{"x": "sk-test-\\"quote\\"\\\\back/slash-0123456789abcdef"}')
    assert scan(monkeypatch, capsys, [tmp_path], key=key)[0] == 1


@pytest.mark.parametrize("key", [None, "", "   ", "\n"])
def test_the_scan_needs_no_key_and_a_blank_one_matches_nothing(tmp_path, monkeypatch, capsys, key):
    # an empty value would match every file: it is not a thing to look for
    (tmp_path / "a.json").write_text('{"final": "fine"}')
    rc, out, err = scan(monkeypatch, capsys, [tmp_path], key=key)
    assert rc == 0, err
    assert "1 files" in out and "0 with a credential" in out


@pytest.mark.parametrize("secret", [API_KEY, ACCESS_TOKEN])
def test_an_anthropic_credential_fails_without_any_key_variable(
    tmp_path, monkeypatch, capsys, secret
):
    (tmp_path / "ok.json").write_text("{}")
    (tmp_path / "t.jsonl").write_text(f'{{"cmd": "echo {secret}"}}\n')
    rc, out, err = scan(monkeypatch, capsys, [tmp_path], key=None)
    assert rc == 1
    assert "1 with a credential" in out
    assert secret not in out + err and secret[:12] not in out + err


@pytest.mark.parametrize("secret", [API_KEY, ACCESS_TOKEN])
def test_an_anthropic_credential_in_a_binary_file_or_a_file_name_fails(
    tmp_path, monkeypatch, capsys, secret
):
    (tmp_path / "shot.png").write_bytes(b"\x89PNG\x00\xff" + secret.encode() + b"\x00\x01")
    assert scan(monkeypatch, capsys, [tmp_path], key=None)[0] == 1
    (tmp_path / "shot.png").unlink()
    (tmp_path / f"{secret}.txt").write_text("nothing inside")
    rc, out, err = scan(monkeypatch, capsys, [tmp_path], key=None)
    assert rc == 1 and secret not in out + err


def test_an_anthropic_credential_is_found_across_a_read_chunk_boundary(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(scan_artifacts, "CHUNK", 16)
    for offset in range(len(API_KEY) + 16):
        (tmp_path / "t.txt").write_bytes(b"x" * offset + API_KEY.encode() + b"y" * 5)
        assert scan(monkeypatch, capsys, [tmp_path], key=None)[0] == 1, offset


def test_a_github_identity_token_fails_and_is_never_printed(tmp_path, monkeypatch, capsys):
    token = jwt(sub="repo:ecmwf/ecmwf-weather-skills:environment:evals", jti="abc")
    (tmp_path / "ok.json").write_text("{}")
    (tmp_path / "t.jsonl").write_text(f'{{"cmd": "echo {token}"}}\n')
    rc, out, err = scan(monkeypatch, capsys, [tmp_path], key=None)
    assert rc == 1 and "1 with a credential" in out
    assert token not in out + err and token[:20] not in out + err


def test_a_github_identity_token_in_a_binary_file_or_a_file_name_fails(
    tmp_path, monkeypatch, capsys
):
    token = jwt()
    (tmp_path / "x.bin").write_bytes(b"\x00\xff" + token.encode() + b"\x00")
    assert scan(monkeypatch, capsys, [tmp_path], key=None)[0] == 1
    (tmp_path / "x.bin").unlink()
    (tmp_path / f"{token}.txt").write_text("nothing inside")
    assert scan(monkeypatch, capsys, [tmp_path], key=None)[0] == 1


def test_a_github_identity_token_is_found_across_a_read_chunk_boundary(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(scan_artifacts, "CHUNK", 64)
    token = jwt(sub="s" * 80)
    for offset in range(0, len(token) + 64, 7):
        (tmp_path / "t.txt").write_bytes(b"x" * offset + token.encode() + b"y" * 5)
        assert scan(monkeypatch, capsys, [tmp_path], key=None)[0] == 1, offset


def test_a_token_from_another_issuer_and_other_dotted_text_pass(tmp_path, monkeypatch, capsys):
    (tmp_path / "other.txt").write_text(jwt(iss="https://accounts.example.com"))
    # looks like a JWT but its payload is not JSON, or has no issuer, or is not base64
    (tmp_path / "bad1.txt").write_text(f"eyJhbGciOiJub25lIn0.{b64url(b'not json')}.sig")
    (tmp_path / "bad2.txt").write_text(f"eyJhbGciOiJub25lIn0.{b64url(b'{}')}.sig")
    (tmp_path / "bad3.txt").write_text("eyJhbGciOiJub25lIn0.eyJ!!!!.sig")
    (tmp_path / "bad4.txt").write_text(f"eyJhbGciOiJub25lIn0.{b64url(b'[1, 2]')}.sig")
    rc, out, err = scan(monkeypatch, capsys, [tmp_path], key=None)
    assert rc == 0, err
    assert "5 files" in out and "0 with a credential" in out


def test_the_key_variable_is_still_checked_when_it_is_set(tmp_path, monkeypatch, capsys):
    (tmp_path / "t.txt").write_text(f"leak {KEY}")
    assert scan(monkeypatch, capsys, [tmp_path], key=KEY)[0] == 1
    assert scan(monkeypatch, capsys, [tmp_path], key=None)[0] == 0, "not a credential shape"


def test_an_unreadable_file_fails(tmp_path, monkeypatch, capsys):
    (tmp_path / "a.json").write_text("{}")
    locked = tmp_path / "locked.json"
    locked.write_text("{}")
    real_open = open

    def refuse(path, *a, **k):
        if str(path) == str(locked):
            raise PermissionError(13, "denied")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", refuse)
    rc, out, err = scan(monkeypatch, capsys, [tmp_path])
    assert rc == 1 and "1 read errors" in out + err


def test_a_missing_folder_fails(tmp_path, monkeypatch, capsys):
    rc, out, err = scan(monkeypatch, capsys, [tmp_path / "absent"])
    assert rc == 1 and "not found" in (out + err).lower()


def test_a_folder_without_files_fails(tmp_path, monkeypatch, capsys):
    (tmp_path / "empty").mkdir()
    rc, out, err = scan(monkeypatch, capsys, [tmp_path])
    assert rc == 1 and "no files" in (out + err).lower()


def test_a_symbolic_link_fails(tmp_path, monkeypatch, capsys):
    (tmp_path / "real.txt").write_text("fine")
    (tmp_path / "link.txt").symlink_to(tmp_path / "real.txt")
    rc, out, err = scan(monkeypatch, capsys, [tmp_path])
    assert rc == 1 and "1 read errors" in out + err


def test_a_symbolic_link_as_the_root_is_refused_even_when_the_target_holds_the_key(
    tmp_path, monkeypatch, capsys
):
    real = tmp_path / "real"
    real.mkdir()
    (real / "t.txt").write_text(KEY)
    link = tmp_path / "runs"
    link.symlink_to(real, target_is_directory=True)
    rc, out, err = scan(monkeypatch, capsys, [link])
    assert rc == 1
    assert "link" in (out + err).lower() and "1 folders that are links" in out
    assert KEY not in out + err


def test_a_symbolic_link_as_the_root_is_refused_even_when_the_target_is_clean(
    tmp_path, monkeypatch, capsys
):
    real = tmp_path / "real"
    real.mkdir()
    (real / "t.txt").write_text("clean")
    link = tmp_path / "runs"
    link.symlink_to(real, target_is_directory=True)
    rc, out, _ = scan(monkeypatch, capsys, [link])
    assert rc == 1 and "1 folders that are links" in out
    assert "0 files" in out, "a refused root is not scanned"


def test_a_symbolic_link_inside_a_relative_root_path_is_refused(tmp_path, monkeypatch, capsys):
    real = tmp_path / "real"
    (real / "runs").mkdir(parents=True)
    (real / "runs" / "t.txt").write_text("clean")
    (tmp_path / "evals").symlink_to(real, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    rc, out, _ = scan(monkeypatch, capsys, ["evals/runs"])
    assert rc == 1 and "1 folders that are links" in out


def test_a_linked_folder_among_several_fails_the_scan(tmp_path, monkeypatch, capsys):
    good, real = tmp_path / "good", tmp_path / "real"
    good.mkdir()
    real.mkdir()
    (good / "x.txt").write_text("clean")
    (real / "y.txt").write_text("clean")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert scan(monkeypatch, capsys, [good, link])[0] == 1


def test_a_normal_root_still_passes_when_its_parents_are_real(tmp_path, monkeypatch, capsys):
    (tmp_path / "evals" / "runs").mkdir(parents=True)
    (tmp_path / "evals" / "runs" / "t.txt").write_text("clean")
    monkeypatch.chdir(tmp_path)
    rc, out, err = scan(monkeypatch, capsys, ["evals/runs"])
    assert rc == 0, err
    assert "1 files" in out and "0 folders that are links" in out


def test_several_folders_are_all_scanned(tmp_path, monkeypatch, capsys):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "x.txt").write_text("clean")
    (b / "y.txt").write_text(KEY)
    assert scan(monkeypatch, capsys, [a, b])[0] == 1
    assert scan(monkeypatch, capsys, [a])[0] == 0


def test_no_folder_is_a_usage_error(monkeypatch, capsys):
    assert scan(monkeypatch, capsys, [])[0] == 2


def test_the_script_runs_as_a_program_and_reads_the_key_from_the_environment(tmp_path):
    (tmp_path / "t.txt").write_text(f"leak {KEY}")
    env = {**os.environ, "ANTHROPIC_API_KEY": KEY}
    p = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "scan_artifacts.py"), str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert p.returncode == 1 and KEY not in p.stdout + p.stderr
    (tmp_path / "t.txt").write_text("clean")
    p = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "scan_artifacts.py"), str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert p.returncode == 0, p.stderr


def test_the_script_runs_as_a_program_with_no_key_in_the_environment(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    command = [sys.executable, str(ROOT / "scripts" / "scan_artifacts.py"), str(tmp_path)]
    (tmp_path / "t.txt").write_text(f"token {jwt()} and {ACCESS_TOKEN}")
    p = subprocess.run(command, env=env, capture_output=True, text=True)
    assert p.returncode == 1 and ACCESS_TOKEN not in p.stdout + p.stderr
    (tmp_path / "t.txt").write_text("clean")
    p = subprocess.run(command, env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


def test_a_github_identity_token_right_after_another_jwt_header_and_a_dot_is_found(
    tmp_path, monkeypatch, capsys
):
    # the first candidate swallows the other header and the token's own header, and judges the
    # token's header to be its payload: matching must go on from every possible start
    other_header = b64url(json.dumps({"alg": "none"}).encode())
    token = jwt(sub="repo:ecmwf/ecmwf-weather-skills:environment:evals")
    for text in (
        f"{other_header}.{token}",
        f"x {other_header}.{token} y",
        f'{{"a": "{other_header}.{other_header}.{token}"}}',
        f"{jwt(iss='https://accounts.example.com')}.{token}",
        f"{other_header}.{other_header}.{other_header}.{token}",
    ):
        (tmp_path / "t.txt").write_text(text)
        rc, out, err = scan(monkeypatch, capsys, [tmp_path], key=None)
        assert rc == 1 and "1 with a credential" in out, text
        assert token not in out + err


def test_a_token_behind_another_jwt_header_is_found_across_a_read_chunk_boundary(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(scan_artifacts, "CHUNK", 64)
    other_header = b64url(json.dumps({"alg": "none"}).encode())
    token = jwt(sub="s" * 80)
    data = f"{other_header}.{token}".encode()
    for offset in range(0, len(data) + 64, 5):
        (tmp_path / "t.txt").write_bytes(b"x" * offset + data + b"y" * 5)
        assert scan(monkeypatch, capsys, [tmp_path], key=None)[0] == 1, offset


def test_a_long_run_of_token_starts_does_not_slow_the_scan_down():
    import time

    start = time.time()
    assert scan_artifacts.holds_credential(b"eyJ" * 700_000, []) is False
    assert scan_artifacts.holds_credential(b"eyJ.eyJ." * 300_000, []) is False
    assert time.time() - start < 20

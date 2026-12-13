# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
# SPDX-License-Identifier: Apache-2.0
"""The scan that runs before eval transcripts are uploaded: any copy of the key stops it."""

import os
import subprocess
import sys

import pytest
import scan_artifacts
from conftest import ROOT

# A synthetic value, never a real key.
KEY = "sk-test-0123456789abcdefghijklmnopqrstuvwxyz-ABCDEFG"
VAR = "SCAN_TEST_KEY"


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
    assert "2 files" in out and "0 with the key" in out and "0 read errors" in out
    assert "a.jsonl" not in out + err and KEY not in out + err


def test_a_file_holding_the_key_fails_and_the_key_is_never_printed(tmp_path, monkeypatch, capsys):
    (tmp_path / "ok.json").write_text("{}")
    (tmp_path / "t.jsonl").write_text(f'{{"cmd": "echo {KEY}"}}\n')
    rc, out, err = scan(monkeypatch, capsys, [tmp_path])
    assert rc == 1
    assert "1 with the key" in out + err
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
def test_a_missing_or_empty_key_fails(tmp_path, monkeypatch, capsys, key):
    (tmp_path / "a.json").write_text("{}")
    rc, _, err = scan(monkeypatch, capsys, [tmp_path], key=key)
    assert rc != 0
    assert "key" in err.lower()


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

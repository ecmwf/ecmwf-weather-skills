# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
#
# SPDX-License-Identifier: Apache-2.0

import json
import subprocess
import sys
from datetime import date, datetime, timezone

import pytest
from conftest import SKILLS, load_script

od = load_script("ecmwf-open-data", "odcatalog")
UTC = timezone.utc


# --- run schedule -----------------------------------------------------------------------------


def test_ifs_00z_steps_3h_to_144_then_6h_to_360():
    steps = od.steps_for("ifs", "oper", 0)
    assert steps[:3] == [0, 3, 6]
    assert 144 in steps and 147 not in steps and 150 in steps
    assert steps[-1] == 360


def test_ifs_06z_post_50r1_goes_to_144_in_oper():
    steps = od.steps_for("ifs", "oper", 6, run_date=date(2026, 10, 1))
    assert steps[-1] == 144 and steps[1] == 3
    assert od.stream_for("ifs", "oper", 6, date(2026, 10, 1)) == "oper"


def test_ifs_06z_scda_runs_stop_on_the_day_before_the_first_oper_run():
    # AWS archive: 06z/18z scda up to 2026-05-11 18z, oper from 2026-05-12 (06z and 18z included).
    assert od.stream_for("ifs", "oper", 6, date(2026, 5, 11)) == "scda"
    assert od.stream_for("ifs", "oper", 18, date(2026, 5, 11)) == "scda"
    assert od.stream_for("ifs", "wave", 6, date(2026, 5, 11)) == "scwv"
    assert od.stream_for("ifs", "oper", 6, date(2026, 5, 12)) == "oper"
    assert od.stream_for("ifs", "oper", 18, date(2026, 5, 12)) == "oper"
    assert od.stream_for("ifs", "wave", 6, date(2026, 5, 12)) == "wave"
    # 00z and 12z were never renamed.
    assert od.stream_for("ifs", "oper", 0, date(2026, 5, 1)) == "oper"


def test_ifs_06z_scda_runs_reach_144_before_the_rename():
    # AWS archive: the 06z scda run of 2025-06-01 and the last ones in May 2026 carry steps to 144.
    for day in (date(2025, 6, 1), date(2026, 5, 1), date(2026, 5, 11)):
        for stream in ("oper", "wave"):
            assert od.steps_for("ifs", stream, 6, run_date=day)[-1] == 144


def test_ifs_06z_scda_runs_stop_at_90_before_they_gained_144():
    # AWS archive: 2024-11-11 06z scda has -90h but no -93h; 2024-11-12 has -93h and -144h.
    for stream in ("oper", "wave"):
        for hour in (6, 18):
            assert od.steps_for("ifs", stream, hour, run_date=date(2024, 11, 11))[-1] == 90
            assert od.steps_for("ifs", stream, hour, run_date=date(2024, 11, 12))[-1] == 144
    assert od.steps_for("ifs", "oper", 6, run_date=date(2024, 6, 1))[-1] == 90
    # 00z and 12z kept their 360 h range throughout.
    assert od.steps_for("ifs", "oper", 0, run_date=date(2024, 6, 1))[-1] == 360


def test_aifs_single_6h_to_360_every_run():
    for hour in (0, 6, 12, 18):
        steps = od.steps_for("aifs-single", "oper", hour)
        assert steps[0] == 0 and steps[1] == 6 and steps[-1] == 360


def test_unknown_model_rejected():
    with pytest.raises(ValueError):
        od.steps_for("gfs", "oper", 0)


# --- URLs ---------------------------------------------------------------------------------------


def test_file_url_ifs_oper():
    run = datetime(2026, 10, 1, 0, tzinfo=UTC)
    assert od.file_url(run, "ifs", "oper", 24) == (
        "https://data.ecmwf.int/forecasts/20261001/00z/ifs/0p25/oper/"
        "20261001000000-24h-oper-fc.grib2"
    )


def test_file_url_index_and_mirror_and_types():
    run = datetime(2026, 10, 1, 12, tzinfo=UTC)
    url = od.file_url(run, "ifs", "enfo", 6, source="aws", ext="index")
    assert url == (
        "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/20261001/12z/ifs/0p25/enfo/"
        "20261001120000-6h-enfo-ef.index"
    )
    assert od.file_url(run, "aifs-ens", "enfo", 6).endswith("-6h-enfo-pf.grib2")
    assert "/aifs-single/0p25/oper/" in od.file_url(run, "aifs-single", "oper", 6)


def test_file_url_scda_06z_rewrites_stream():
    run = datetime(2026, 5, 1, 6, tzinfo=UTC)
    assert "/06z/ifs/0p25/scda/20260501060000-3h-scda-fc.grib2" in od.file_url(
        run, "ifs", "oper", 3
    )


# --- index files ------------------------------------------------------------------------------


def test_parse_index_and_select(fixtures):
    entries = od.parse_index((fixtures / "ifs-oper-24h.index").read_text())
    assert entries and isinstance(entries[0]["_offset"], int)
    sel = od.select(entries, params=["2t", "tp"])
    assert {e["param"] for e in sel} == {"2t", "tp"}
    assert all(e["levtype"] == "sfc" for e in sel)


def test_select_pressure_levels(fixtures):
    entries = od.parse_index((fixtures / "ifs-oper-24h.index").read_text())
    sel = od.select(entries, params=["t"], levtype="pl", levelist=[850, 500])
    assert sorted(int(e["levelist"]) for e in sel) == [500, 850]


def test_summarise_fields_separates_pressure_and_soil_levels(fixtures):
    entries = od.parse_index((fixtures / "ifs-oper-24h.index").read_text())
    s = od.summarise_fields(entries)
    assert "2t" in s["params"]["sfc"]
    assert 850 in s["pressure_levels"] and 1 not in s["pressure_levels"]
    assert s["soil_levels"] and max(s["soil_levels"]) < 10


def test_estimate_bytes_and_merged_ranges(fixtures):
    entries = od.parse_index((fixtures / "ifs-oper-24h.index").read_text())
    first_two = sorted(entries, key=lambda e: e["_offset"])[:2]  # contiguous
    assert od.estimate_bytes(first_two) == sum(e["_length"] for e in first_two)
    ranges = od.byte_ranges(first_two)
    assert ranges == [
        (first_two[0]["_offset"], first_two[1]["_offset"] + first_two[1]["_length"] - 1)
    ]


def test_parallel_download_preserves_order_and_uses_workers(tmp_path):
    import threading

    seen = set()

    def fake_fetch(url, start, end):
        seen.add(threading.get_ident())
        return f"{url}:{start}-{end};".encode()

    jobs = [("u1", 0, 9), ("u1", 20, 29), ("u2", 0, 4), ("u3", 5, 9)]
    out = tmp_path / "x.grib2"
    n = od.download_ranges(jobs, out, workers=4, fetch=fake_fetch)
    assert out.read_bytes() == b"u1:0-9;u1:20-29;u2:0-4;u3:5-9;"
    assert n == len(out.read_bytes())


def test_parallel_download_caps_workers():
    assert od.clamp_workers(100) == 16 and od.clamp_workers(0) == 1


def test_human_size():
    assert od.human_size(1536) == "1.5 KB"
    assert od.human_size(147 * 1024 * 1024) == "147.0 MB"


# --- listings & latest run --------------------------------------------------------------------


def test_available_dates_from_listing(fixtures):
    dates = od.available_dates((fixtures / "listing-root.html").read_text())
    assert dates == ["20260929", "20260930", "20261001", "20261002"]


def test_steps_from_listing(fixtures):
    html = (fixtures / "listing-ifs-06z-oper.html").read_text()
    assert od.steps_in_listing(html, stream="oper", type_="fc")[-1] == 144


def test_latest_run_walks_back_until_last_step_exists():
    now = datetime(2026, 10, 2, 16, 30, tzinfo=UTC)
    published = {"20261002060000-144h-oper-fc"}  # 12z not complete yet, 06z complete

    def exists(url):
        return any(p in url for p in published)

    run = od.latest_run("ifs", "oper", now=now, exists=exists)
    assert run == datetime(2026, 10, 2, 6, tzinfo=UTC)


def test_latest_run_with_explicit_step_accepts_partial_run():
    now = datetime(2026, 10, 2, 16, 30, tzinfo=UTC)
    run = od.latest_run(
        "ifs", "oper", now=now, step=0, exists=lambda url: "20261002120000-0h" in url
    )
    assert run == datetime(2026, 10, 2, 12, tzinfo=UTC)


def test_latest_run_none_when_nothing_found():
    now = datetime(2026, 10, 2, 16, tzinfo=UTC)
    assert od.latest_run("ifs", "oper", now=now, exists=lambda u: False) is None


def test_step_range_beyond_run_length_is_an_error_not_truncated():
    with pytest.raises(ValueError, match="144"):
        od._parse_steps("0-240", od.steps_for("ifs", "oper", 6))


def test_latest_run_for_long_range_skips_short_06z_run():
    now = datetime(2026, 10, 2, 16, 30, tzinfo=UTC)
    published = {"20261002060000-0h", "20261002000000-240h"}
    run = od.latest_run(
        "ifs",
        "oper",
        now=now,
        step=240,
        exists=lambda url: any(p in url for p in published),
    )
    assert run == datetime(2026, 10, 2, 0, tzinfo=UTC)


def test_max_step_in_spec():
    assert od.max_step("0-240") == 240
    assert od.max_step("24,6") == 24


# --- freshness & attribution -----------------------------------------------------------------


def test_freshness():
    run = datetime(2026, 10, 2, 6, tzinfo=UTC)
    f = od.freshness(run, "ifs", now=datetime(2026, 10, 2, 16, tzinfo=UTC))
    assert f["run"] == "2026-10-02T06:00Z"
    assert f["age_hours"] == 10.0
    assert f["next_run"] == "2026-10-02T12:00Z"
    assert "approx" in f["next_run_available"]


def test_attribution_contains_required_parts():
    a = od.attribution(2026)
    assert a["licence"] == "CC-BY-4.0"
    assert "© 2026 ECMWF" in a["short"]
    full = a["full"]
    assert "European Centre for Medium-Range Weather Forecasts (ECMWF)" in full
    assert "creativecommons.org/licenses/by/4.0" in full
    assert "does not accept any liability" in full


# --- CLI ----------------------------------------------------------------------------------------


def run_cli(*args):
    script = SKILLS / "ecmwf-open-data" / "scripts" / "odcatalog.py"
    out = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True)
    return out


def test_cli_url_offline_json():
    out = run_cli(
        "url",
        "--date",
        "20261001",
        "--time",
        "0",
        "--model",
        "ifs",
        "--stream",
        "oper",
        "--step",
        "24",
        "--source",  # a named source with a given run is never probed: no network
        "ecmwf",
        "--json",
    )
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout)
    assert data["grib2"].endswith("20261001000000-24h-oper-fc.grib2")
    assert data["index"].endswith(".index")
    assert data["attribution"]["licence"] == "CC-BY-4.0"


def test_cli_steps_offline():
    out = run_cli("steps", "--model", "aifs-single", "--time", "12", "--json")
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout)["steps"][-1] == 360


def test_cli_rejects_bad_model():
    out = run_cli("steps", "--model", "gfs", "--time", "0")
    assert out.returncode != 0
    assert "model" in out.stderr.lower()


# --- live ---------------------------------------------------------------------------------------


@pytest.mark.live
def test_live_latest_and_estimate():
    out = run_cli("latest", "--model", "ifs", "--json")
    assert out.returncode == 0, out.stderr
    run = json.loads(out.stdout)["run"]
    d, t = run[:10].replace("-", ""), run[11:13]
    out = run_cli(
        "estimate",
        "--date",
        d,
        "--time",
        t,
        "--step",
        "24",
        "--param",
        "2t,tp",
        "--json",
    )
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout)
    assert data["fields"] == 2 and data["bytes"] > 100_000


def test_no_run_barrier():
    b = od.no_run_barrier("ecmwf", reachable=lambda url: True)  # server reachable, no run
    assert "--source aws" in "\n".join(b["user_steps"]) + b["agent"]


def test_download_ranges_cache_avoids_refetching(tmp_path):
    calls = []

    def fetch(url, start, end):
        calls.append((url, start, end))
        return f"{url}:{start}-{end};".encode()

    jobs = [("u1", 0, 9), ("u2", 0, 4)]
    cache = tmp_path / "cache"
    od.download_ranges(jobs, tmp_path / "a.grib2", fetch=fetch, cache=cache)
    od.download_ranges(jobs, tmp_path / "b.grib2", fetch=fetch, cache=cache)
    assert len(calls) == 2
    assert (tmp_path / "a.grib2").read_bytes() == (tmp_path / "b.grib2").read_bytes()


def test_cache_dir_from_environment(tmp_path):
    assert od.cache_dir(env={}) is None
    assert od.cache_dir(env={"ECMWF_SKILLS_CACHE": str(tmp_path)}) == tmp_path / "open-data"


def test_cache_prunes_old_entries(tmp_path):
    import os
    import time

    d = tmp_path / "open-data"
    d.mkdir()
    old, new = d / "old", d / "new"
    old.write_bytes(b"x")
    new.write_bytes(b"y")
    os.utime(old, (time.time() - 5 * 86400,) * 2)
    od.prune_cache(d)
    assert not old.exists() and new.exists()


# --- source selection: auto falls back to ECMWF's mirrors when data.ecmwf.int refuses ----------

ECMWF_HOST, GOOGLE_HOST, AWS_HOST = (
    "data.ecmwf.int",
    "storage.googleapis.com",
    "ecmwf-forecasts.s3",
)
NOW = datetime(2026, 12, 14, 16, 30, tzinfo=UTC)


def answers(**by_host):
    """A fake `status=` callable: HTTP status per host, 404 for a host not named.

    A value may be an int, None (connection failure) or a callable taking the URL."""
    calls = []

    def status(url):
        calls.append(url)
        for host, value in by_host.items():
            if host in url:
                return value(url) if callable(value) else value
        return 404

    status.calls = calls
    return status


def resolve(source="auto", status=None, **kw):
    kw.setdefault("now", NOW)
    return od.resolve_source(source, "ifs", "oper", status=status, **kw)


def test_default_source_is_auto_and_choices_name_every_source():
    assert od.AUTO == "auto"
    assert od.SOURCE_CHOICES == ["auto", "ecmwf", "aws", "google"]
    assert od.SOURCE_ORDER == ("ecmwf", "google", "aws")


def test_auto_serves_from_data_ecmwf_int_while_it_answers():
    r = resolve(status=answers(**{ECMWF_HOST: 200}))
    assert (r.source, r.reason) == ("ecmwf", None)
    assert r.run == datetime(2026, 12, 14, 12, tzinfo=UTC)


@pytest.mark.parametrize("code", [401, 403])
def test_auto_falls_back_to_google_when_data_ecmwf_int_refuses(code):
    r = resolve(status=answers(**{ECMWF_HOST: code, GOOGLE_HOST: 200, AWS_HOST: 200}))
    assert r.source == "google"
    assert r.reason == f"data.ecmwf.int refused access: HTTP {code}"
    assert r.run == datetime(2026, 12, 14, 12, tzinfo=UTC)


def test_auto_stops_asking_a_server_that_refuses_after_the_first_answer():
    status = answers(**{ECMWF_HOST: 401, GOOGLE_HOST: 200})
    resolve(status=status)
    assert sum(ECMWF_HOST in u for u in status.calls) == 1


def test_auto_falls_back_to_aws_when_google_has_no_run_either():
    r = resolve(status=answers(**{ECMWF_HOST: 401, GOOGLE_HOST: 404, AWS_HOST: 200}))
    assert r.source == "aws"
    assert "data.ecmwf.int refused access: HTTP 401" in r.reason
    assert "google: no run found" in r.reason


def test_auto_falls_back_when_data_ecmwf_int_has_no_run():
    r = resolve(status=answers(**{ECMWF_HOST: 404, GOOGLE_HOST: 200}))
    assert r.source == "google" and r.reason == "no run found on data.ecmwf.int"


def test_auto_falls_back_when_data_ecmwf_int_is_unreachable():
    status = answers(**{ECMWF_HOST: None, GOOGLE_HOST: 200})
    r = resolve(status=status)
    assert r.source == "google" and r.reason == "data.ecmwf.int is unreachable"
    assert sum(ECMWF_HOST in u for u in status.calls) == 1  # no 12 timeouts in a row


def test_a_source_that_stops_answering_midway_is_dropped_at_once():
    # 404, then connection failures: the second failure must not be waited for (30 s each).
    seen = []

    def ecmwf(url):
        seen.append(url)
        return 404 if len(seen) == 1 else None

    status = answers(**{ECMWF_HOST: ecmwf, GOOGLE_HOST: 200})
    r = resolve(status=status)
    assert r.source == "google" and r.reason == "data.ecmwf.int is unreachable"
    assert len(seen) == 2


def test_total_probes_are_bounded_when_every_source_goes_silent_after_a_404():
    calls = []

    def flaky(url):
        calls.append(url)
        return 404 if sum(u.split("/")[2] == url.split("/")[2] for u in calls) == 1 else None

    r = resolve(status=flaky)
    assert r.source is None
    assert len(calls) <= 2 * len(od.SOURCE_ORDER)


def test_an_explicit_run_probes_each_source_only_until_it_stops_answering():
    status = answers(**{ECMWF_HOST: None, GOOGLE_HOST: 200})
    run = datetime(2026, 12, 14, 0, tzinfo=UTC)
    r = resolve(status=status, run=run, step=[0, 24, 48])
    assert r.source == "google"
    assert sum(ECMWF_HOST in u for u in status.calls) == 1


def test_latest_run_is_found_per_source_because_mirrors_may_lag():
    def google(url):  # google only has the 06z run, data.ecmwf.int refuses
        return 200 if "20261214060000-144h" in url else 404

    r = resolve(status=answers(**{ECMWF_HOST: 401, GOOGLE_HOST: google, AWS_HOST: 200}))
    assert r.source == "google" and r.run == datetime(2026, 12, 14, 6, tzinfo=UTC)


def test_auto_reports_nothing_found_when_every_source_fails():
    r = resolve(status=answers(**{ECMWF_HOST: 401, GOOGLE_HOST: None, AWS_HOST: 404}))
    assert r.source is None and r.run is None
    assert "data.ecmwf.int refused access" in r.reason
    assert "google is unreachable" in r.reason and "aws: no run found" in r.reason


def test_explicit_ecmwf_does_not_fall_back_on_401():
    status = answers(**{ECMWF_HOST: 401, GOOGLE_HOST: 200})
    with pytest.raises(od.AccessRefused) as e:
        resolve("ecmwf", status=status)
    assert e.value.status == 401
    assert not any(GOOGLE_HOST in u for u in status.calls)


@pytest.mark.parametrize("source", ["google", "aws"])
def test_explicit_mirror_keeps_todays_behaviour_and_never_falls_back(source):
    status = answers(**{ECMWF_HOST: 200, GOOGLE_HOST: 404, AWS_HOST: 404})
    r = resolve(source, status=status)
    assert r.source is None and r.run is None
    assert not any(ECMWF_HOST in u for u in status.calls)


def test_a_403_from_a_mirror_means_missing_not_refused():
    # S3 answers 403 for a key that does not exist; only data.ecmwf.int's 401/403 is a refusal.
    r = resolve("aws", status=answers(**{AWS_HOST: 403}))
    assert r.source is None


def test_explicit_run_on_auto_picks_the_source_that_holds_it():
    run = datetime(2026, 12, 10, 0, tzinfo=UTC)
    status = answers(**{ECMWF_HOST: 404, GOOGLE_HOST: 404, AWS_HOST: 200})
    r = resolve(status=status, run=run, step=24)
    assert r.source == "aws" and r.run == run
    assert any("-24h-oper-fc.index" in u for u in status.calls)


def test_explicit_run_with_explicit_source_is_not_probed():
    status = answers()
    r = resolve("ecmwf", status=status, run=datetime(2026, 12, 10, 0, tzinfo=UTC))
    assert r.source == "ecmwf" and status.calls == []


def test_http_status_reads_the_answer_code_of_a_real_server():
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(int(self.path.strip("/")))
            if self.path == "/401":
                self.send_header("WWW-Authenticate", 'Basic realm="Data User Credentials"')
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        assert [od.http_status(f"{base}/{c}") for c in (200, 401, 404)] == [200, 401, 404]
    finally:
        srv.shutdown()
        srv.server_close()
    assert od.http_status(f"{base}/200") is None  # connection refused


# --- the command line names the source and why ----------------------------------------------


def cli(capsys, *args, status, fetch=None):
    rc = od.main(list(args), status=status, fetch=fetch or (lambda url: ""))
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_cli_latest_names_the_mirror_and_why(capsys):
    status = answers(**{ECMWF_HOST: 401, GOOGLE_HOST: 200})
    rc, out, _ = cli(capsys, "latest", status=status)
    assert rc == 0
    assert "source: google (data.ecmwf.int refused access: HTTP 401)" in out


def test_cli_latest_json_has_the_source_fields(capsys):
    status = answers(**{ECMWF_HOST: 403, GOOGLE_HOST: 200})
    rc, out, _ = cli(capsys, "latest", "--json", status=status)
    data = json.loads(out)
    assert rc == 0
    assert data["source"] == "google"
    assert data["source_reason"] == "data.ecmwf.int refused access: HTTP 403"


def test_cli_latest_json_without_fallback_has_source_and_no_reason(capsys):
    _, out, _ = cli(capsys, "latest", "--json", status=answers(**{ECMWF_HOST: 200}))
    data = json.loads(out)
    assert (data["source"], data["source_reason"]) == ("ecmwf", None)
    assert "source: ecmwf" in cli(capsys, "latest", status=answers(**{ECMWF_HOST: 200}))[1]


def test_cli_explicit_ecmwf_refused_is_a_blocked_report_with_exit_4(capsys):
    rc, _, err = cli(capsys, "latest", "--source", "ecmwf", status=answers(**{ECMWF_HOST: 401}))
    assert rc == 4
    assert err.startswith("BLOCKED:") and "HTTP 401" in err and "data.ecmwf.int" in err
    for option in ("--source auto", "--source google", "--source aws"):
        assert option in err
    assert "credential" in err.lower()  # says none are needed, never asks for them
    assert "paste" not in err.lower() and "enter your" not in err.lower()


def test_cli_explicit_ecmwf_refused_json_carries_the_report(capsys):
    rc, out, _ = cli(
        capsys, "latest", "--source", "ecmwf", "--json", status=answers(**{ECMWF_HOST: 403})
    )
    assert rc == 4 and "--source auto" in json.dumps(json.loads(out)["blocked"])


def test_cli_download_error_401_from_data_ecmwf_int_is_blocked_not_a_traceback(capsys):
    import io
    import urllib.error

    def fetch(url):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO())

    rc, _, err = cli(
        capsys,
        "estimate",
        "--source",
        "ecmwf",
        "--date",
        "20261214",
        "--time",
        "0",
        "--param",
        "2t",
        status=answers(),
        fetch=fetch,
    )
    assert rc == 4 and err.startswith("BLOCKED:")


def test_cli_estimate_reads_the_index_from_the_mirror_that_served_the_run(capsys, fixtures):
    fetched = []

    def fetch(url):
        fetched.append(url)
        return (fixtures / "ifs-oper-24h.index").read_text()

    status = answers(**{ECMWF_HOST: 401, GOOGLE_HOST: 200})
    rc, out, _ = cli(
        capsys, "estimate", "--step", "24", "--param", "2t,tp", "--json", status=status, fetch=fetch
    )
    data = json.loads(out)
    assert rc == 0 and data["fields"] == 2
    assert data["source"] == "google"
    assert fetched and all(u.startswith(od.ROOTS["google"]) for u in fetched)


def test_cli_url_prints_the_mirror_url_for_auto(capsys):
    status = answers(**{ECMWF_HOST: 401, GOOGLE_HOST: 200})
    rc, out, _ = cli(
        capsys, "url", "--date", "20261214", "--time", "0", "--step", "24", "--json", status=status
    )
    data = json.loads(out)
    assert rc == 0 and data["grib2"].startswith(od.ROOTS["google"] + "/20261214/00z/")
    assert data["source"] == "google"


def test_cli_nothing_found_anywhere_is_a_blocked_report_naming_every_source(capsys):
    status = answers(**{ECMWF_HOST: 401, GOOGLE_HOST: 404, AWS_HOST: 404})
    rc, _, err = cli(capsys, "latest", status=status)
    assert rc == 2 and err.startswith("BLOCKED:")
    assert "data.ecmwf.int refused access: HTTP 401" in err


def test_blocked_report_for_a_refusal_never_asks_for_credentials():
    b = od.refused_barrier(401)
    text = json.dumps(b)
    assert "--source auto" in text and "no account" in text.lower()
    assert "https://status.ecmwf.int" in text


def test_cli_end_to_end_with_loopback_servers_standing_in_for_the_three_hosts(monkeypatch, capsys):
    """Real HTTP: data.ecmwf.int answers 401 with Basic realm, the Google mirror serves."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            if self.path.startswith("/ecmwf"):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="Data User Credentials"')
            else:
                self.send_response(200 if self.path.startswith("/google") else 404)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for name in ("ecmwf", "google", "aws"):
            monkeypatch.setitem(od.ROOTS, name, f"http://127.0.0.1:{srv.server_port}/{name}")
        rc = od.main(["latest", "--json"])
        data = json.loads(capsys.readouterr().out)
    finally:
        srv.shutdown()
    assert rc == 0 and data["source"] == "google"
    assert data["source_reason"] == "data.ecmwf.int refused access: HTTP 401"


@pytest.mark.live
def test_live_auto_reads_a_real_mirror_when_data_ecmwf_int_refuses(monkeypatch, capsys):
    """A loopback server stands in for data.ecmwf.int and answers 401; the buckets are real."""
    import http.server
    import threading

    class Refusing(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Data User Credentials"')
            self.end_headers()

        do_GET = do_HEAD

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Refusing)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setitem(od.ROOTS, "ecmwf", f"http://127.0.0.1:{srv.server_port}/forecasts")
        rc = od.main(["estimate", "--step", "24", "--param", "2t,tp", "--json"])
        data = json.loads(capsys.readouterr().out)
    finally:
        srv.shutdown()
        srv.server_close()
    assert rc == 0 and data["fields"] == 2 and data["bytes"] > 100_000
    assert data["source"] == "google"
    assert data["source_reason"] == "data.ecmwf.int refused access: HTTP 401"


# --- an explicit run: the requested steps decide which source serves ---------------------------


def only_steps(*hours):
    """A mirror that holds the run but only these step files."""
    return lambda url: 200 if any(f"-{h}h-" in url for h in hours) else 404


def test_explicit_run_needs_every_probed_step_on_the_same_source():
    run = datetime(2026, 12, 14, 0, tzinfo=UTC)
    status = answers(**{ECMWF_HOST: 404, GOOGLE_HOST: only_steps(0), AWS_HOST: only_steps(0, 24)})
    r = resolve(status=status, run=run, step=[0, 24])
    assert r.source == "aws" and "google: no run found" in r.reason


def test_cli_date_and_step_pick_a_source_that_has_the_requested_file(capsys, fixtures):
    fetched = []

    def fetch(url):
        fetched.append(url)
        return (fixtures / "ifs-oper-24h.index").read_text()

    status = answers(**{ECMWF_HOST: 401, GOOGLE_HOST: only_steps(0), AWS_HOST: 200})
    rc, out, _ = cli(
        capsys,
        "estimate",
        "--date",
        "20261214",
        "--time",
        "0",
        "--step",
        "0-24",
        "--param",
        "2t",
        "--json",
        status=status,
        fetch=fetch,
    )
    data = json.loads(out)
    assert rc == 0 and data["source"] == "aws"
    assert fetched and all(u.startswith(od.ROOTS["aws"]) for u in fetched)


def test_cli_date_with_a_step_the_run_does_not_have_is_a_plain_error(capsys):
    rc, _, err = cli(
        capsys,
        "estimate",
        "--date",
        "20261214",
        "--time",
        "6",
        "--step",
        "240",
        "--param",
        "2t",
        status=answers(),
    )
    assert rc == 2 and "144" in err


# --- a refusal during retrieval ------------------------------------------------------------


def refusing_fetch(fixtures, fetched):
    import io
    import urllib.error

    def fetch(url):
        fetched.append(url)
        if url.startswith(od.ROOTS["ecmwf"]):
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO())
        return (fixtures / "ifs-oper-24h.index").read_text()

    return fetch


def test_auto_moves_to_a_mirror_when_data_ecmwf_int_refuses_during_retrieval(capsys, fixtures):
    fetched: list[str] = []
    status = answers(**{ECMWF_HOST: 200, GOOGLE_HOST: 200})  # a HEAD passes, the GET is refused
    rc, out, _ = cli(
        capsys,
        "estimate",
        "--step",
        "24",
        "--param",
        "2t",
        "--json",
        status=status,
        fetch=refusing_fetch(fixtures, fetched),
    )
    data = json.loads(out)
    assert rc == 0 and data["source"] == "google"
    assert data["source_reason"] == "data.ecmwf.int refused access: HTTP 401"
    assert fetched[-1].startswith(od.ROOTS["google"])


def test_explicit_ecmwf_stays_strict_when_refused_during_retrieval(capsys, fixtures):
    status = answers(**{ECMWF_HOST: 200, GOOGLE_HOST: 200})
    rc, _, err = cli(
        capsys,
        "estimate",
        "--source",
        "ecmwf",
        "--step",
        "24",
        "--param",
        "2t",
        status=status,
        fetch=refusing_fetch(fixtures, []),
    )
    assert rc == 4 and err.startswith("BLOCKED:")


def fake_request(calls):
    """Stands in for odcatalog._request: data.ecmwf.int refuses a Range GET, the mirror serves."""
    import io
    import urllib.error

    class Response:
        status = 206

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"GRIB"

    def request(url, method="GET", headers=None, timeout=30):
        calls.append(url)
        if url.startswith(od.ROOTS["ecmwf"]):
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO())
        return Response()

    return request


def test_auto_download_moves_to_a_mirror_when_a_range_request_is_refused(
    capsys, fixtures, tmp_path, monkeypatch
):
    calls: list[str] = []
    monkeypatch.setattr(od, "_request", fake_request(calls))
    # The shared download cache (set by the Makefile) must neither answer for these made-up
    # bytes nor store them under real URLs.
    monkeypatch.setenv("ECMWF_SKILLS_CACHE", str(tmp_path / "cache"))
    out_file = tmp_path / "x.grib2"
    status = answers(**{ECMWF_HOST: 200, GOOGLE_HOST: 200})
    rc, _, err = cli(
        capsys,
        "download",
        "--step",
        "24",
        "--param",
        "2t",
        "-o",
        str(out_file),
        "--json",
        status=status,
        fetch=lambda url: (fixtures / "ifs-oper-24h.index").read_text(),
    )
    # the index fetch above is injected; the range request below goes through fake_request
    assert rc == 0, err
    assert out_file.read_bytes().startswith(b"GRIB")
    assert any(u.startswith(od.ROOTS["google"]) for u in calls)


def test_a_refusal_is_not_retried_after_waiting(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(od, "_request", fake_request(calls))
    monkeypatch.setattr(od.time, "sleep", lambda s: pytest.fail("slept before giving up"))
    with pytest.raises(Exception) as e:
        od.fetch_range(od.ROOTS["ecmwf"] + "/x.grib2", 0, 9)
    assert od.refusal(e.value) is not None and len(calls) == 1


# --- the catalogue table lists the sources in the order auto asks them ---------------------------


def test_catalog_table_lists_sources_in_the_order_auto_asks_them():
    import re

    text = (SKILLS / "ecmwf-open-data" / "references" / "catalog.md").read_text()
    names = re.findall(r"^\| `(auto|ecmwf|aws|google)`", text, re.M)
    assert names == ["auto", *od.SOURCE_ORDER]


# --- errors raised by requests (earthkit-data's downloads) count like urllib's ---------------


class RequestsStyleHTTPError(OSError):
    """What requests.HTTPError looks like to the scripts: an OSError with .response."""

    def __init__(self, status, url):
        super().__init__(f"{status} Client Error for url: {url}")
        self.response = type("Response", (), {"status_code": status, "url": url})()


def test_error_status_reads_urllib_and_requests_style_errors():
    import io
    import urllib.error

    assert od.error_status(urllib.error.HTTPError("u", 403, "x", {}, io.BytesIO())) == 403
    assert od.error_status(RequestsStyleHTTPError(401, "u")) == 401
    assert od.error_status(OSError("connection reset")) is None
    assert od.error_status(ValueError("x")) is None


def test_refusal_recognises_a_requests_style_401_from_data_ecmwf_int():
    url = od.ROOTS["ecmwf"] + "/20261214/00z/x.index"
    assert od.refusal(RequestsStyleHTTPError(401, url)).status == 401
    assert od.refusal(RequestsStyleHTTPError(401, od.ROOTS["google"] + "/x")) is None
    assert od.refusal(RequestsStyleHTTPError(404, url)) is None


def requests_style_refusing_fetch(fixtures):
    def fetch(url):
        if url.startswith(od.ROOTS["ecmwf"]):
            raise RequestsStyleHTTPError(401, url)
        return (fixtures / "ifs-oper-24h.index").read_text()

    return fetch


def test_auto_moves_to_a_mirror_on_a_requests_style_refusal(capsys, fixtures):
    status = answers(**{ECMWF_HOST: 200, GOOGLE_HOST: 200})
    rc, out, _ = cli(
        capsys,
        "estimate",
        "--step",
        "24",
        "--param",
        "2t",
        "--json",
        status=status,
        fetch=requests_style_refusing_fetch(fixtures),
    )
    data = json.loads(out)
    assert rc == 0 and data["source"] == "google"
    assert data["source_reason"] == "data.ecmwf.int refused access: HTTP 401"


def test_explicit_ecmwf_requests_style_refusal_is_blocked_exit_4(capsys, fixtures):
    status = answers(**{ECMWF_HOST: 200})
    rc, _, err = cli(
        capsys,
        "estimate",
        "--source",
        "ecmwf",
        "--step",
        "24",
        "--param",
        "2t",
        status=status,
        fetch=requests_style_refusing_fetch(fixtures),
    )
    assert rc == 4 and err.startswith("BLOCKED:") and "--source auto" in err


def test_a_requests_style_error_without_a_url_is_judged_by_the_source_that_served():
    e = RequestsStyleHTTPError(403, "")
    e.response.url = None
    assert od.refusal(e) is None
    assert od.refusal(e, "ecmwf").status == 403
    assert od.refusal(e, "google") is None


# --- a step selection that matches nothing is an error, not an IndexError ---------------------


def test_parse_steps_rejects_a_range_without_published_steps():
    available = od.steps_for("ifs", "oper", 0)
    with pytest.raises(ValueError, match=r"1-2") as e:
        od._parse_steps("1-2", available)
    assert "published" in str(e.value) and "0" in str(e.value)


def test_parse_steps_rejects_a_backwards_range():
    with pytest.raises(ValueError, match=r"24-6"):
        od._parse_steps("24-6", od.steps_for("ifs", "oper", 0))


def test_cli_dated_range_with_no_published_steps_is_exit_2(capsys):
    rc, _, err = cli(
        capsys,
        "estimate",
        "--date",
        "20261214",
        "--time",
        "0",
        "--step",
        "1-2",
        "--param",
        "2t",
        status=answers(),
    )
    assert rc == 2 and "1-2" in err and "Traceback" not in err


# --- the requested stream and type decide which file a source must hold -----------------------


def test_latest_run_probe_asks_for_the_requested_type():
    status = answers(**{ECMWF_HOST: 200})
    od.resolve_source("ecmwf", "ifs", "enfo", step=240, type_="ep", status=status, now=NOW)
    assert status.calls and all("-240h-enfo-ep.index" in u for u in status.calls)


def test_dated_probe_asks_for_the_requested_type():
    status = answers(**{ECMWF_HOST: 404, GOOGLE_HOST: 200})
    run = datetime(2026, 12, 14, 0, tzinfo=UTC)
    r = od.resolve_source("auto", "ifs", "enfo", step=[240], type_="ep", run=run, status=status)
    assert r.source == "google"
    assert all("-240h-enfo-ep.index" in u for u in status.calls)


def test_cli_type_and_stream_reach_the_probes(capsys, fixtures):
    def holds_only_ep(url):
        return 200 if "-enfo-ep." in url else 404

    status = answers(**{ECMWF_HOST: 404, GOOGLE_HOST: 404, AWS_HOST: holds_only_ep})
    rc, out, _ = cli(
        capsys,
        "estimate",
        "--stream",
        "enfo",
        "--type",
        "ep",
        "--step",
        "240",
        "--param",
        "2t",
        "--json",
        "--date",
        "20261214",
        "--time",
        "0",
        status=status,
        fetch=lambda url: (fixtures / "ifs-oper-24h.index").read_text(),
    )
    assert rc == 0 and json.loads(out)["source"] == "aws"


def test_cli_latest_run_probe_uses_the_requested_type(capsys, fixtures):
    status = answers(**{ECMWF_HOST: 200})
    cli(
        capsys,
        "estimate",
        "--stream",
        "enfo",
        "--type",
        "ep",
        "--step",
        "240",
        "--param",
        "2t",
        status=status,
        fetch=lambda url: (fixtures / "ifs-oper-24h.index").read_text(),
    )
    assert status.calls and all("-240h-enfo-ep.index" in u for u in status.calls)

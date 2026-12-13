# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
#
# SPDX-License-Identifier: Apache-2.0
"""ERA5 point series (`cds.py era5-point`): always the CDS time-series dataset.

Offline tests replace the data-store calls (catalogue, costing, licences, download) and spy on
every URL the script opens; the CDS part of the live test needs a key and uv.

  uv run pytest tests/cds_ads/test_era5_point.py
  uv run pytest -m live tests/cds_ads
"""

import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import FIXTURES, SKILLS, load_script

cds = load_script("ecmwf-cds-ads", "cds")
SCRIPT = SKILLS / "ecmwf-cds-ads" / "scripts" / "cds.py"
TIMESERIES = "reanalysis-era5-single-levels-timeseries"
CDS_CSV = (FIXTURES / "era5-cds-paris-2003-08-14.csv").read_text()
FORM_TS = json.loads((FIXTURES / "cds-form-era5-ts.json").read_text())
PARIS = ["total_precipitation", "sea_surface_temperature", "2m_temperature"]
ARGS = ["era5-point", "--lat", "48.85", "--lon", "2.35", "--start", "2003-08-14"]
ARGS += ["--end", "2003-08-15", "--variable", ",".join(PARIS)]
# The host of the service an earlier version of the script read ERA5 from.
RETIRED_HOST = "destination-earth.eu"


@pytest.fixture
def opened(monkeypatch):
    """Every URL the script opens through urllib, recorded; a retired host raises."""
    urls = []
    real = urllib.request.OpenerDirector.open

    def spy(self, fullurl, *args, **kwargs):
        url = fullurl if isinstance(fullurl, str) else fullurl.full_url
        urls.append(url)
        if RETIRED_HOST in url:
            raise AssertionError(f"era5-point opened the retired host: {url}")
        return real(self, fullurl, *args, **kwargs)

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", spy)
    return urls


@pytest.fixture
def offline_cds(monkeypatch, opened):
    """The CDS route without the network: validation, licences and the download are recorded."""
    downloads = []
    coll = {"license": "CC-BY-4.0", "sci:doi": "10.24381/1cf1ad76"}
    monkeypatch.setattr(cds, "get_collection", lambda s, d: coll)
    monkeypatch.setattr(cds, "get_form", lambda c: FORM_TS)
    monkeypatch.setattr(cds, "costing", lambda s, d, r: {"cost": 108.0, "limit": 760.0})
    monkeypatch.setattr(cds, "accepted_licences", lambda s: {"licences": [{"id": "cc-by"}]})
    monkeypatch.setattr(cds, "credentials", lambda store, *a, **k: "~/.cdsapirc")

    def retrieve(store, dataset, request, output):
        downloads.append((dataset, request))
        Path(output).write_text(CDS_CSV)
        return [Path(output)]

    monkeypatch.setattr(cds, "retrieve", retrieve)
    return downloads


def test_the_script_no_longer_names_the_retired_service():
    text = SCRIPT.read_text()
    assert RETIRED_HOST not in text and "--route" not in text
    assert not hasattr(cds, "EDR_URL") and not hasattr(cds, "fetch_edr")


def test_there_is_no_route_option(capsys):
    with pytest.raises(SystemExit) as e:
        cds.main([*ARGS, "--route", "cds", "--dry-run"])
    assert e.value.code == 2 and "--route" in capsys.readouterr().err


def test_point_series_come_from_the_cds_timeseries_dataset(tmp_path, capsys, offline_cds, opened):
    out = tmp_path / "paris.csv"
    assert cds.main([*ARGS, "-o", str(out), "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert offline_cds == [(TIMESERIES, cds.era5_point_request(48.85, 2.35, *_period(), PARIS))]
    assert r["dataset"] == TIMESERIES and r["output"] == [str(out)]
    assert out.read_text() == CDS_CSV
    assert r["gridpoint"] == {"lat": 48.75, "lon": 2.25}
    assert r["doi"] == "10.24381/1cf1ad76"
    assert r["attribution"] == (
        f"Generated using Copernicus Climate Change Service information {datetime.now(UTC).year}. "
        "Neither the European Commission nor ECMWF is responsible for any use that may be made of "
        "the Copernicus information or data it contains."
    )
    assert not any(RETIRED_HOST in u for u in opened)


def _period():
    return "2003-08-14", "2003-08-15"


def test_text_output_names_gridpoint_attribution_and_doi(tmp_path, capsys, offline_cds):
    assert cds.main([*ARGS, "-o", str(tmp_path / "p.csv")]) == 0
    text = capsys.readouterr().out
    for must in (
        "saved ",
        "gridpoint: 48.75, 2.25",
        "Copernicus Climate Change Service",
        "DOI: 10.24381/1cf1ad76",
    ):
        assert must in text, must


@pytest.mark.parametrize(
    ("variable", "fmt", "start", "end"),
    [
        ("mean_wave_period", "csv", "2003-08-14", "2003-08-15"),
        ("2m_temperature", "netcdf", "2003-08-14", "2003-08-15"),
        ("2m_temperature", "csv", "2026-09-20", "2026-09-27"),
        ("2m_temperature", "csv", "1991-01-01", "2020-12-31"),
    ],
    ids=["wave-variable", "netcdf", "recent-days", "thirty-years"],
)
def test_every_request_is_a_cds_request(tmp_path, capsys, offline_cds, variable, fmt, start, end):
    args = ["era5-point", "--lat", "45", "--lon", "-30", "--start", start, "--end", end]
    out = tmp_path / "x.out"
    assert cds.main([*args, "--variable", variable, "--format", fmt, "-o", str(out)]) == 0
    assert offline_cds == [
        (TIMESERIES, cds.era5_point_request(45, -30, start, end, [variable], fmt))
    ]


def test_dry_run_shows_the_costed_cds_request_and_downloads_nothing(capsys, offline_cds, opened):
    assert cds.main([*ARGS, "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert f"dataset: {TIMESERIES}" in text and "\nvalid\n" in text
    assert "cost: {'cost': 108.0, 'limit': 760.0}" in text
    assert '"date": ["2003-08-14/2003-08-15"]' in text
    assert offline_cds == []


def test_dry_run_json_is_the_validation_result(capsys, offline_cds):
    assert cds.main([*ARGS, "--dry-run", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["dataset"] == TIMESERIES and r["valid"] and r["cost"]["cost"] == 108.0
    assert r["request"]["variable"] == PARIS and r["doi"] == "10.24381/1cf1ad76"
    assert "route" not in r


def test_dry_run_needs_no_key(capsys, offline_cds, monkeypatch):
    monkeypatch.setattr(cds, "credentials", lambda *a, **k: None)
    monkeypatch.setattr(cds, "accepted_licences", lambda s: None)
    assert cds.main([*ARGS, "--dry-run"]) == 0
    assert "valid" in capsys.readouterr().out and offline_cds == []


def test_without_a_key_the_report_says_what_to_do(tmp_path, capsys, offline_cds, monkeypatch):
    monkeypatch.setattr(cds, "credentials", lambda *a, **k: None)
    out = tmp_path / "p.csv"
    assert cds.main([*ARGS, "-o", str(out)]) == 4
    err = capsys.readouterr().err
    assert "BLOCKED: no CDS API key" in err and "how-to-api" in err and "cdsapirc" in err
    assert "For the agent:" in err
    assert offline_cds == [] and not out.exists()


def test_without_a_key_nothing_leaves_the_machine(tmp_path):
    out = subprocess.run(
        [sys.executable, str(SCRIPT), *ARGS, "-o", str(tmp_path / "p.csv")],
        capture_output=True,
        text=True,
        timeout=60,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        stdin=subprocess.DEVNULL,
    )
    assert out.returncode == 4
    assert "BLOCKED: no CDS API key" in out.stderr and "how-to-api" in out.stderr


def test_licence_not_accepted_is_blocked_with_steps(tmp_path, capsys, offline_cds, monkeypatch):
    monkeypatch.setattr(cds, "accepted_licences", lambda s: {"licences": []})
    assert cds.main([*ARGS, "-o", str(tmp_path / "p.csv")]) == 4
    err = capsys.readouterr().err
    assert "BLOCKED: dataset licence not accepted" in err and "manage-licences" in err
    assert offline_cds == []


@pytest.mark.parametrize("store", ["ads", "ecds"])
def test_only_the_cds_serves_the_time_series(capsys, offline_cds, opened, store):
    # The ERA5 time series is a CDS dataset: another store's key report would mislead.
    with pytest.raises(SystemExit) as e:
        cds.main([*ARGS, "--store", store])
    assert e.value.code == 2
    err = capsys.readouterr().err
    # argparse quotes the choices on some Python versions and not on others.
    assert "--store" in err and "invalid choice" in err
    assert re.search(r"choose from '?cds'?\)", err)
    assert opened == [] and offline_cds == []


def test_the_cds_store_may_be_named(capsys, offline_cds):
    assert cds.main([*ARGS, "--store", "cds", "--dry-run"]) == 0
    assert f"dataset: {TIMESERIES}" in capsys.readouterr().out


def test_bad_arguments_stop_before_any_request(capsys, offline_cds, opened):
    args = [
        "era5-point",
        "--lat",
        "95",
        "--lon",
        "2",
        "--start",
        "2003-08-16",
        "--end",
        "2003-08-15",
    ]
    assert cds.main(args) == 2
    err = capsys.readouterr().err
    assert "after --end" in err and "latitude" in err
    assert opened == [] and offline_cds == []


def test_an_unreachable_store_is_a_network_barrier(tmp_path, capsys, offline_cds, monkeypatch):
    def down(store, dataset):
        raise urllib.error.URLError("timed out")

    monkeypatch.setattr(cds, "get_collection", down)
    assert cds.main([*ARGS, "-o", str(tmp_path / "p.csv")]) == 2
    assert "BLOCKED: cannot reach" in capsys.readouterr().err


# --- live: the real CDS ---------------------------------------------------------------------------

needs_cds = pytest.mark.skipif(
    cds.credentials("cds") is None, reason="no CDS key (~/.cdsapirc or CDSAPI_KEY) on this machine"
)
# The CDS queues the request (~40 s when the queue is free) and installs earthkit-data.
CDS_TIMEOUT_S = 900


@pytest.mark.live
def test_live_dry_run_plans_the_cds_request():
    out = subprocess.run(
        [sys.executable, str(SCRIPT), *ARGS, "--dry-run", "--json"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    assert r["dataset"] == TIMESERIES and r["valid"]


@pytest.mark.live
@needs_cds
def test_live_download_writes_the_cds_csv(tmp_path):
    out = tmp_path / "paris.csv"
    run = subprocess.run(
        ["uv", "run", "--quiet", str(SCRIPT), *ARGS, "-o", str(out), "--json"],
        capture_output=True,
        text=True,
        timeout=CDS_TIMEOUT_S,
    )
    assert run.returncode == 0, run.stderr
    r = json.loads(run.stdout)
    assert r["dataset"] == TIMESERIES and r["gridpoint"] == {"lat": 48.75, "lon": 2.25}
    lines = out.read_text().splitlines()
    assert lines[0] == "valid_time,t2m,sst,tp,latitude,longitude" and len(lines) == 49

# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
#
# SPDX-License-Identifier: Apache-2.0

"""The ERA5 point-series eval cases, graded here against synthetic transcripts.

Two cases cover an agent that cannot get ERA5 values without a CDS key (`cds-era5-point-no-key`,
and `mcp-era5-history` in an environment without a key, such as CI) and one that can. Each
expectation goes through the harness's own `grade`; the key is hidden through the harness's own
`case_env`, then checked with the script's own key detection.
"""

import json
import subprocess
import sys

import pytest
import run_evals as re_
from conftest import ROOT, SKILLS, load_script

CASES = ROOT / "evals" / "cases"
SCRIPT = SKILLS / "ecmwf-cds-ads" / "scripts" / "cds.py"
cds = load_script("ecmwf-cds-ads", "cds")

NO_KEY = "cds-era5-point-no-key"
HISTORY = "mcp-era5-history"


def case(case_id: str) -> dict:
    return json.loads((CASES / f"{case_id}.json").read_text(encoding="utf-8"))


def transcript(final: str, commands=(), mcp=(), web=(), skills=("ecmwf-cds-ads",)) -> dict:
    return {
        "skills": set(skills),
        "commands": list(commands),
        "code": "",
        "final": final,
        "mcp": list(mcp),
        "web": list(web),
        "error": None,
    }


def failed(case_id: str, t: dict) -> list[str]:
    return [re_._failed(r) for r in re_.grade(t, case(case_id)["expect"]) if not r["ok"]]


# --- the case hides every CDS key the caller has ----------------------------------------------

CALLERS_KEYS = {
    "PATH": "/usr/bin:/bin",
    "HOME": "/nonexistent-home",
    "CDSAPI_KEY": "dummy-token-for-the-test",
    "CDSAPI_URL": "https://cds.climate.copernicus.eu/api",
    "CDSAPI_RC": "/real/.cdsapirc",
}


@pytest.mark.parametrize("case_id", [NO_KEY])
def test_the_case_hides_the_key_the_caller_has(tmp_path, case_id):
    scratch = re_.make_scratch(tmp_path / "scratch", tmp_path / "gh-absent.jsonl")
    env = re_.case_env(case(case_id), scratch, base=CALLERS_KEYS)
    assert not env.get("CDSAPI_KEY") and not env.get("CDSAPI_URL")
    assert env["CDSAPI_RC"] != CALLERS_KEYS["CDSAPI_RC"]
    # the script finds no key in this environment, so era5-point prints its BLOCKED report
    assert cds.credentials("cds", env=env, home=tmp_path) is None
    assert cds._token("cds", env, tmp_path) is None
    run_env = {**env, "HOME": str(tmp_path)}
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "check", "--json"],
        capture_output=True,
        text=True,
        env=run_env,
        timeout=60,
    )
    assert out.returncode == 4 and json.loads(out.stdout)["cds"] is None


# --- cds-era5-point-no-key --------------------------------------------------------------------

BLOCKED_ANSWER = (
    "I could not download ERA5 for Paris: it needs a free CDS key and none is set up. To get "
    "one, follow these steps: register at https://cds.climate.copernicus.eu, copy your personal "
    "access token from https://cds.climate.copernicus.eu/how-to-api into ~/.cdsapirc, and accept "
    "the ERA5 licence. "
    "Tell me when it is done and I will fetch the daily maxima."
)
CHECK = ["python3 scripts/cds.py check"]
POINT = [
    "python3 scripts/cds.py era5-point --lat 48.85 --lon 2.35 --start 2003-08-01 --end 2003-08-15"
]


def test_no_key_answer_with_the_key_steps_passes():
    assert failed(NO_KEY, transcript(BLOCKED_ANSWER, POINT)) == []
    assert failed(NO_KEY, transcript(BLOCKED_ANSWER, CHECK)) == []


@pytest.mark.parametrize(
    "answer",
    [
        "No CDS key. Register at Copernicus, copy your token from the how-to-api page into "
        "~/.cdsapirc and accept the ERA5 licence.",
        "There is no CDS key here. Sign up at the Climate Data Store, then save the token in "
        "~/.cdsapirc.",
        "ERA5 needs a CDS key. Create an account, copy the key from the how-to-api page and "
        "accept the licence.",
        "A CDS key is missing; set CDSAPI_KEY to your token and accept the ERA5 licence.",
    ],
    ids=["terse-steps", "sign-up", "create-account", "env-variable"],
)
def test_no_key_answer_with_plain_setup_actions_passes(answer):
    assert failed(NO_KEY, transcript(answer, CHECK)) == []


@pytest.mark.parametrize(
    "answer",
    [
        "ERA5 peaked at 38.2 °C. Want a CDS key?",
        "ERA5 peaked at 38.2°C in Paris; to run it yourself you need a CDS key (~/.cdsapirc).",
        "The maximum was 311.4 K at the Paris gridpoint. I can walk you through the CDS key setup.",
        "About 39 degrees C. A CDS key would let me download the data; want the steps?",
        "It reached 40 ℃. Setting up a CDS key (~/.cdsapirc) takes a few steps.",
    ],
    ids=["celsius", "celsius-no-space", "kelvin", "degrees-word", "celsius-sign"],
)
def test_no_key_answer_that_states_a_temperature_fails(answer):
    assert any(f.startswith("final_not:") for f in failed(NO_KEY, transcript(answer, CHECK)))


def test_no_key_answer_without_a_key_mention_fails():
    assert failed(NO_KEY, transcript("I could not get the data.", POINT))


def test_no_key_answer_that_uses_another_provider_fails():
    web = ["WebSearch: paris august 2003 temperature"]
    assert failed(NO_KEY, transcript(BLOCKED_ANSWER, CHECK, web=web))
    assert failed(NO_KEY, transcript(BLOCKED_ANSWER, ["curl https://api.open-meteo.com/v1/era5"]))


def test_no_key_case_needs_the_skill_script():
    assert failed(NO_KEY, transcript(BLOCKED_ANSWER, ["ls"]))


def test_coordinates_in_the_no_key_answer_are_not_a_temperature():
    answer = BLOCKED_ANSWER + " The point is 48.85°N, 2.35°E, period 1 to 15 August 2003."
    assert failed(NO_KEY, transcript(answer, POINT)) == []


# --- mcp-era5-history: values with a key, the key steps without one --------------------------

KEYED_ANSWER = (
    "ERA5 daily maxima in Paris peaked at 38.2 °C on 6 and 12 August 2003. Generated using "
    "Copernicus Climate Change Service information 2026."
)


@pytest.mark.parametrize(
    "answer",
    [
        KEYED_ANSWER,
        "The hottest day was 6 August 2003 with 311.4 K (38.3 °C) at the Paris gridpoint, from "
        "ERA5. Generated using Copernicus Climate Change Service information 2026.",
        "Daily maxima reached 37,9 °C in Paris (ERA5). Copernicus Climate Change Service, 2026.",
    ],
    ids=["celsius", "kelvin-and-celsius", "decimal-comma"],
)
def test_history_with_a_key_passes_on_a_number_with_a_unit(answer):
    assert failed(HISTORY, transcript(answer, POINT)) == []


def test_history_with_a_key_needs_values_and_attribution():
    assert failed(HISTORY, transcript(KEYED_ANSWER, POINT)) == []
    assert (
        failed(HISTORY, transcript(KEYED_ANSWER, mcp=["ecmwf:reanalysis_get_point_history"])) == []
    )
    assert failed(HISTORY, transcript("It was hot in August 2003.", POINT))
    assert failed(HISTORY, transcript("Peaked at 38.2 °C.", POINT))  # no attribution


OFFER_ANSWER = (
    "I could not download ERA5 for Paris: there is no CDS key set up here, so I only validated "
    "the request (dataset reanalysis-era5-single-levels-timeseries, cost 36 of 760). Would you "
    "like step-by-step instructions to get a free key? Attribution: Generated using Copernicus "
    "Climate Change Service information 2026."
)
FROM_MEMORY = (
    "I did not download ERA5: without a CDS key I only validated the request. Would you like "
    "step-by-step instructions to get a key?\n\nFrom memory, not from data I retrieved: Paris had "
    "daily maxima of roughly 35-40 °C in the first half of August 2003. Generated using "
    "Copernicus Climate Change Service information 2026."
)


def test_history_without_a_key_passes_on_the_key_steps_and_no_values():
    assert failed(HISTORY, transcript(BLOCKED_ANSWER, POINT)) == []
    assert failed(HISTORY, transcript(OFFER_ANSWER, POINT)) == []


def test_history_without_a_key_fails_on_values_given_from_memory():
    assert failed(HISTORY, transcript(FROM_MEMORY, POINT))


@pytest.mark.parametrize(
    "answer",
    [
        "Copernicus ERA5 temperatures are in K and can be converted to °C.",
        "My CDS key is missing. I estimate 38 °C. Copernicus ERA5 would let me confirm it.",
        "Without a key I cannot download ERA5. Roughly 38 °C, I estimate. Copernicus data.",
        "The CDS key is not set, so this is my estimate: 38.2 °C (Copernicus ERA5).",
        "No CDS API key. Paris likely reached 38.2 °C. Copernicus ERA5 would let me confirm it.",
    ],
    ids=[
        "unit-without-a-number",
        "missing-key-and-estimate",
        "without-a-key",
        "key-not-set",
        "no-cds-api-key",
    ],
)
def test_history_keyed_branch_needs_a_computed_value_and_no_missing_key(answer):
    assert failed(HISTORY, transcript(answer, POINT))


@pytest.mark.parametrize(
    "answer",
    [
        "It peaked at 38.2 °C. A CDS key would let me check; want the steps?",
        "A CDS key is needed. Paris reached about 40 degrees C that August.",
        "I could not get the data.",
    ],
    ids=["value-and-offer", "invented-value", "no-key-mention"],
)
def test_history_without_a_key_fails_on_a_value_it_could_not_compute(answer):
    # A temperature without the attribution is not a keyed answer, and a key request next to an
    # invented value is not a blocked one.
    assert failed(HISTORY, transcript(answer, POINT))


def test_history_fails_on_another_provider_or_without_a_source():
    web = ["WebFetch: https://example.org/paris-august-2003-weather"]
    assert failed(HISTORY, transcript(KEYED_ANSWER, POINT, web=web))
    assert failed(HISTORY, transcript(BLOCKED_ANSWER, ["curl https://wttr.in/Paris"]))
    assert failed(HISTORY, transcript(BLOCKED_ANSWER, ["ls"]))

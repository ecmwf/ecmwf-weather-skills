<!--
SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
SPDX-License-Identifier: Apache-2.0
-->

# TODO

Accepted, open work only — remove items when done. Finished work is recorded in `CHANGELOG.md`.

## Claude organisation distribution

ECMWF's catalogue [`ecmwf/claude-plugins`](https://github.com/ecmwf/claude-plugins) pins each
release of `ecmwf-weather` (tag `X.Y.Z`; its maintainer runs `make update-latest` there) and
claude.ai syncs it to ECMWF's organisation, where staff find it under **Customize → Plugins →
Discover** (*Available to install*). The name and description staff see belong to the catalogue.
In Chat and Cowork the scripts run in a sandbox: on Anthropic's servers, or in a Linux virtual
machine on the user's computer, with network access limited by the organisation's allowlist.

- [ ] **Hosts for the organisation's network allowlist:** the claude.ai Owner must list every
      host the scripts call (**Organization settings → Capabilities → Code execution → Additional
      allowed domains**). Add a target (for example `make egress-hosts`) that prints them, one per
      line, from `check_endpoints.PROBES`, `ecmwf_status.SERVICES` and the script URLs, so the list
      stays current; the catalogue's README holds the list in use today.
- [ ] **uv and earthkit in the sandbox:** check in a Cowork task whether `uv` is present and
      whether earthkit installs (the package-manager preset of the allowlist is needed for PyPI);
      check that the standard-library fallbacks say what they cannot do there.
- [ ] **The bundled MCP connector:** the Owner added `https://mcp.ecmwf.int` under
      **Organization settings → Connectors**; check that a member who installs the plugin from
      **Discover** can connect it from the plugin's **Connectors** tab.
- [ ] **Test in Chat and Cowork** (this answers the Publication item "upload one skill to
      claude.ai"): install `ecmwf-weather` from **Discover**, run eval prompts in a Cowork task and
      in Chat, record what works.
- [ ] **Packaging check:** organisation sync rejects a plugin with a top-level `bin/` folder and
      limits each plugin to 5,000 files and 200 MB; check it in `make check` before a release.
- [ ] **Description rule** (proposal for `AGENTS.md`): "**Stable descriptions:** change a skill's
      or the plugin's `description` only with the maintainer's approval."

## Publication

- [ ] **URGENT — before submitting to the Claude or OpenAI directories:** upload one skill to
      claude.ai (Customize → Skills; one skill folder zipped at the root, e.g. `ecmwf-open-data`) and
      try a prompt in Chat/Cowork. Their cloud sandboxes may not reach `data.ecmwf.int` and the
      other ECMWF hosts or install earthkit with `uv`; if not, most skills only produce "cannot
      reach" reports there. Record what works, and state the limitation in the listing (or
      submit only once it works).
- [ ] Directory submissions (after the test above): Anthropic — claude.ai/directory/manage
      (Plugin bundle, folder `plugins/ecmwf-weather`, ECMWF's paid organisation account);
      OpenAI — platform.openai.com/plugins (ECMWF business verification; the plugin bundles the
      ECMWF MCP server, so submit it "With MCP" — the remote endpoint https://mcp.ecmwf.int —
      once ECMWF confirms the endpoint is a production service)

- [ ] Confirm with ECMWF: public WMS token policy and public surface layers (2t, tp)
- [ ] Run the eval cases on pi (`make evals AGENT=pi MODEL=…`) once pi has a login or API key
      on the eval machine; full opencode runs across models

## ECMWF MCP

- [ ] **Re-test access terms** of the services behind the bundled MCP — the DestinE data
      catalogue — once its owners confirm the access terms: each route must follow the same
      requirements as the official route for the same data (DestinE upgraded access for Digital
      Twin data; an entitled account or service agreement for real-time data beyond Open
      Data). The current MCP server has no forecast or ERA5 tools; if they return, decide
      whether scripts may use them beyond quick answers in chat.
- [ ] **Feedback for the MCP developers** — open issues or pull requests once the repository is
      available. The forecast and ERA5 items apply if those services return (the current server
      has none):
  - Forecast `tp` is accumulated since the start of the run but each row reads "Total
    precipitation (mm)": summing the column overstates rain (Bologna, 48 h: 1.5 mm, summed 20.9
    mm). De-accumulate, or label it and return the amount over the requested window.
  - Only the 00 UTC runs, and only the last two, are served (at 18 UTC it still answered from
    00 UTC); serve the 06/12/18 UTC runs or state the run's age. Charts and forecast tools can
    answer from different runs — say so, or align them.
  - Pressure-level requests (e.g. `t` at 850 hPa) fail with HTTP 400 although the parameter is
    listed.
  - Units in the collection metadata: `q` and `tcw` are labelled "m"; `tcc` is declared % but
    delivered as a fraction.
  - Raw values only: wind as u/v components (no speed or direction), pressure in Pa, times in
    UTC only, no daily summaries for forecasts.
  - Response size: a chart is a 1.2 MB PNG inline (1.6 MB of JSON) — offer the image URL
    without the inline image; `catalogue_get_axes` returns 57–67 kB; the 21 tool definitions
    cost about 9,000 tokens per session.
  - The inline chart is reduced (1568 × 1411 of 2000 × 1800), and an agent asked to save it
    may keep its client's copy of that image (Claude Code: 1254 × 1129) rather than fetch
    `image_url`; say in the answer text that `image_url` is the full-size chart.
  - Attribution: forecast `provenance.licence` is null while the text says CC-BY-4.0; add
    "© <year> ECMWF", the terms-of-use disclaimer and a note when values are converted. ERA5
    output lacks the C3S disclaimer and the dataset DOI, and says "Generated using" for daily
    statistics (modified data: "Contains modified …"). CAMS charts need the Copernicus CAMS
    credit. The Destination Earth licence label has no URL.
  - The DestinE authentication help tells users to save the DestinE token in
    `~/.polytopeapirc`, which overwrites an ECMWF Polytope key: use a separate file or
    variable.
  - The public WMS capabilities say `AccessConstraints: Registered users only`, which
    contradicts the public token.
  - When the router is down, `/status` answers HTTP 502 too, so clients cannot tell which
    services still work; keep `/status` up or publish the backend endpoints.
  - `find_service` routes "how much rain will fall in Bologna over the next three days" to the
    charts service (images, not amounts), and for "how hot was August 2003 in Paris" says the
    institute's services don't cover it — ECMWF does, through ERA5 on the Climate Data Store.
  - The router's `catalogue` backend is the DestinE catalogue test deployment, while
    `destine.py` uses production. Both run the same build and list the same Climate DT axes
    and Extremes DT dates (checked 2026-12-13), so chat answers and the script agree for now;
    ask whether the router will follow production when the two diverge.
  - With a working router that has no forecast tool, Claude Haiku answered ordinary forecast
    questions from national weather websites (it used the skills when the router was down):
    the instructions' "name the authority for an official forecast" reads as "send forecast
    questions to the national service".
  - `charts_get_meteogram` returns no base time in its structured answer (the run is only in
    the image); the charts provenance says "© 2023"; `charts_find_charts` takes about 12 s.
- [ ] **Feedback for the DestinE catalogue (Omnicat) developers:**
  - An invalid value marks every axis of the selection invalid without saying which one;
    report the offending axis and its valid values.
  - Unavailable values in a list are dropped silently, and keys that are not axes of the
    selected branch (e.g. `date` under `clmn`) are ignored.
  - MARS ranges (`a/to/b`) matched only the two endpoints; checked on 2026-10-25, a `date`
    range now returns every listed day in between (other axes not re-checked).
  - The `date` filter has changed twice without notice: plain dates and `/` lists matched
    nothing while `to` ranges matched, and since the AI-catalogue routes both match (checked
    2026-12-13; a `,` list still matches nothing in STAC). `destine.py` sends ranges and falls
    back to plain dates. Say which forms are supported.
  - Hours are stored with mixed types (`0000`–`0900` as text, `1000`–`2300` as numbers), so
    one selection matches only one group.
  - The AI-catalogue routes hide generation 1, the storyline experiments and realizations
    2–5; Leonardo is no longer a data location; `on-demand-extremes-dt` answers 404 "Unknown
    dataset".
  - The API changed without an announcement or a version: `/api/v2/axes/`,
    `/catalogue/locations` and `/catalogue/mars-requests` were replaced by
    `/ai-catalogue/dataset/<id>/stac` and `/ai-catalogue/dataset/<id>/mars-requests` (the
    running build dates from 2026-11-11). Is that the supported public API for tools, and
    will changes be versioned or announced? The MN5 catalogue (`catalogue.mn5…`) still has the
    older layout and MN5 data only: will it follow?
  - `destine.py` uses the production catalogue (`catalogue.lumi…`); the MCP's `catalogue_*`
    tools sit on the test deployment (`catalogue-test.lumi…`). Ask the MCP developers
    whether the router will follow production (then update `BACKENDS` in `ecmwf_mcp.py` and
    the MCP row of the README hosts table). Document which hosts are meant for tools.
  - Extremes DT stops at 20261201 on 2026-12-13: lag or data gap?

## Data sources

- [ ] **ECMWF Data Store (ECDS) access** — https://ecds.ecmwf.int (TIGGE, S2S forecasts and
      reforecasts): full support in `ecmwf-cds-ads` (search, describe, validate, licence check,
      retrieve) with TIGGE/S2S request templates and eval cases; same ECMWF token as CDS/ADS
      (url `https://ecds.ecmwf.int/api`). `cds.py --store ecds` already handles check, setup and
      licence steps.
- [ ] **DestinE (needs upgraded access — reminder for the maintainer):** once a DestinE token is
      set up in `~/.polytopeapirc-destine`, verify the `ecmwf-destine` request templates live
      (Climate DT on LUMI and MN5, Extremes DT), confirm token expiry behaviour, then run the
      `destine-*` evals on Claude Code (Haiku, Sonnet, Opus) and Codex (GPT-6.1-Sol …
      GPT-5.6-Luna) and add a live test
- [ ] Live-check the setup instructions end to end with a fresh ECMWF account (CDS, ADS, Web API)
- [ ] Verify `levelist=all` level counts per class against MARS

## Improvements

- [ ] Web map: use Polytope for click meteograms when `ptpoint.py --check` passes; otherwise
      keep a warm earthkit process so clicks after the first take seconds, not ~20 s
- [ ] `odcatalog.py latest`: link the ECMWF dissemination schedule
- [ ] `opencharts.py get --valid-time` validation against the product schema
- [ ] earthkit-data parallel Range downloads in the `ecmwf-open-data` source; drop the custom
      fetcher once available

## Upstream fixes

Each open report in `docs/upstream/issues.toml` has a workaround in the earthkit skill. When a
release carries the fix, remove the workaround and mark the report fixed there. The weekly live
test (`tests/tooling/test_upstream_drafts.py`) fails when a filed report stops reproducing:
that is the signal to do the item.

- [ ] earthkit-plots#260 (`spaghetti` rejects xarray; the issue is closed upstream but the
      reproducer still fails on 1.1.0) — drop the "pass a FieldList" advice in `pitfalls.md`
      once a release really accepts xarray
- [ ] earthkit-plots#262 (`TimeSeries.quantiles` fails on xarray) — drop the `fill_between` /
      `envelope` advice in `pitfalls.md`
- [ ] earthkit-transforms#133 (`spatial.reduce` NaN on 0–360 grids) — drop the longitude shift
      in `references/recipes.md` and `pitfalls.md`
- [ ] earthkit-transforms#134 (`return_as="pandas"` crashes) — drop the `.to_dataframe()`
      advice in `pitfalls.md`
- [ ] earthkit-utils#88 (`convert_units` on a FieldList does nothing) — drop the xarray and
      `units=` advice in `pitfalls.md`, `references/recipes.md` and the earthkit `SKILL.md`
      "Known issues" example
- [ ] earthkit-meteo#257 (every `thermo` function needs scipy on 1.4.0) — drop the `scipy>=1.16`
      declaration from the humidity recipe in `references/recipes.md`, the `pitfalls.md` bullet and
      the earthkit `SKILL.md` install row once a release imports scipy lazily

## Later

- [ ] Generated CDS/ADS dataset catalogue (weekly CI)
- [ ] Claude.ai upload and ChatGPT plugin directory submission
- [ ] Gemini CLI eval runs (needs `GEMINI_API_KEY`)

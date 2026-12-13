# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
#
# SPDX-License-Identifier: Apache-2.0
"""PEP 723 metadata of the skill scripts: one Python floor, SciPy pinned where it is pulled in,
and source that still parses on the oldest system Python (macOS ships 3.9)."""

import ast
import re

import pytest
import tomllib
from conftest import ROOT, SKILLS

SCRIPTS = sorted(SKILLS.glob("*/scripts/*.py"))
BLOCK = re.compile(r"(?m)^# /// script\s*$\n(?P<body>(?:^#(?: .*)?$\n)+?)^# ///\s*$")
# earthkit-geo and earthkit-transforms depend on SciPy; SciPy 1.15 (the newest for Python 3.10)
# fails to load on macOS 27 ("__DATA/__thread_bss has a zero-fill section type").
SCIPY_PULLERS = ("earthkit-geo", "earthkit-transforms")
SCIPY_PIN = "scipy>=1.16"


def _parse_block(text):
    m = BLOCK.search(text)
    if not m:
        return None
    toml = "\n".join(line[2:] if line.startswith("# ") else "" for line in m["body"].splitlines())
    return tomllib.loads(toml)


def _metadata(path):
    return _parse_block(path.read_text())


def _pyproject():
    return tomllib.loads((ROOT / "pyproject.toml").read_text())


WITH_METADATA = [p for p in SCRIPTS if _metadata(p)]


def test_scripts_are_found():
    assert len(WITH_METADATA) >= 8


@pytest.mark.parametrize("path", WITH_METADATA, ids=lambda p: p.name)
def test_requires_python_matches_pyproject(path):
    assert _metadata(path)["requires-python"] == _pyproject()["project"]["requires-python"]


def test_python_floor_is_3_12():
    assert _pyproject()["project"]["requires-python"] == ">=3.12"


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_scipy_is_pinned_where_earthkit_pulls_it_in(path):
    meta = _metadata(path) or {}
    deps = meta.get("dependencies", [])
    if any(d.startswith(SCIPY_PULLERS) for d in deps):
        assert SCIPY_PIN in deps, f"{path.name} needs {SCIPY_PIN!r}"


def test_earthkit_group_mirrors_the_scipy_pin():
    assert SCIPY_PIN in _pyproject()["dependency-groups"]["earthkit"]


# earthkit-meteo's `thermo` functions import SciPy (the CAPE/CIN code) on every call but the
# package does not declare it, so each script and recipe that calls `thermo` declares it.
USES_THERMO = re.compile(
    r"(?m)^\s*(?:from earthkit\.meteo import [^\n]*\bthermo\b|from earthkit\.meteo\.thermo\b"
    r"|import earthkit\.meteo\.thermo\b)"
)
RECIPE_BLOCKS = re.compile(r"```python\n(# /// script\n.*?)```", re.S)
REFERENCES = sorted(SKILLS.glob("*/references/*.md"))


def _thermo_users():
    users = [
        pytest.param(p.read_text(), id=p.name) for p in SCRIPTS if USES_THERMO.search(p.read_text())
    ]
    for ref in REFERENCES:
        for n, code in enumerate(RECIPE_BLOCKS.findall(ref.read_text()), 1):
            if USES_THERMO.search(code):
                users.append(pytest.param(code, id=f"{ref.parent.parent.name}/{ref.name}#{n}"))
    return users


def test_thermo_users_are_found():
    ids = {p.id for p in _thermo_users()}
    assert "obs.py" in ids
    assert any(i.startswith("ecmwf-earthkit/recipes.md") for i in ids)


@pytest.mark.parametrize("source", _thermo_users())
def test_scipy_is_pinned_where_earthkit_meteo_thermo_is_called(source):
    deps = (_parse_block(source) or {}).get("dependencies", [])
    assert SCIPY_PIN in deps, f"calls earthkit.meteo.thermo; add {SCIPY_PIN!r}: {deps}"


def test_ruff_target_stays_below_the_floor():
    # Standard-library scripts are the fallback for machines whose only Python is the system
    # one (macOS: 3.9); ruff must not rewrite them into newer-only syntax.
    assert _pyproject()["tool"]["ruff"]["target-version"] == "py310"


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_scripts_parse_with_the_python_3_9_grammar(path):
    ast.parse(path.read_text(), filename=str(path), feature_version=(3, 9))

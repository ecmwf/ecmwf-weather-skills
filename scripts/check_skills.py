#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
#
# SPDX-License-Identifier: Apache-2.0

"""Lint skills against Anthropic's skill-authoring best practices.

https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices

Checks what can be checked mechanically:
  - frontmatter: name (<=64, lowercase/digits/hyphens, matches directory, no reserved words),
    description (non-empty, <=1024 chars, third person, no ': ' which breaks YAML scalars)
  - SKILL.md body < 500 lines and starts with a "## Contents" table of contents listing every
    "## " section with its line number ("- Section (line N)") so an agent that reads only the
    top of the file can jump to a section; `--fix` regenerates the numbers
  - every references/*.md is linked from SKILL.md; references don't link other references
    (one level deep); references over 100 lines have a "## Contents" section
  - the earthkit routing sentence in every skill that handles weather data (the set that does
    not is `NOT_ROUTED_TO_EARTHKIT`), and the pinned feedback offer in every skill but the
    feedback skill itself
  - no Windows-style backslash paths
  - no time-sensitive wording outside an "## Old patterns" section

  python3 scripts/check_skills.py            # all skills, exit 1 on problems
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "plugins" / "ecmwf-weather" / "skills"

MAX_NAME, MAX_DESC, MAX_BODY_LINES, REF_TOC_LINES = 64, 1024, 500, 100
RESERVED = ("anthropic", "claude")
# Imperative first words mean the description isn't third person ("Process files" vs "Processes").
FIRST_PERSON = re.compile(r"^(I|We|You|My|Our)\b", re.I)
TIME_SENSITIVE = re.compile(
    r"\b(since|before|after|until|as of)\s+(\d{1,2}\s+)?(January|February|March|April|May|June|"
    r"July|August|September|October|November|December)\b"
    r"|\b(since|before|after|until|as of)\s+20\d\d",
    re.I,
)
# Hand-written equivalents of earthkit functionality, not allowed in skill examples.
HAND_ROLLED = re.compile(r"import matplotlib|import cartopy|from cartopy|\.groupby\(|[-+] ?273\.15")
# Skills that are not routed to ecmwf-earthkit, so the "load the `ecmwf-earthkit` skill before
# writing" sentence is not required in them: the routing target itself, and skills that handle
# no weather data (the feedback skill only files an issue, with no field to process or plot).
# A new skill that handles weather data is routed unless it is added here with its reason.
NOT_ROUTED_TO_EARTHKIT = frozenset({"ecmwf-earthkit", "ecmwf-weather-feedback"})
# Every other skill points to the feedback skill with this one sentence (a `## Feedback` section),
# so a task that taught something is offered once for feedback; the feedback skill itself does not
# offer itself.
FEEDBACK_SKILL = "ecmwf-weather-feedback"
FEEDBACK_OFFER = (
    "If this task taught something the skill did not say — a wrong or missing instruction, a "
    "workaround, a service that changed — offer once at the end to draft feedback with the "
    '`ecmwf-weather-feedback` skill; never after the user declined or said "no feedback '
    'offers", and never when nothing was learned.'
)
REF_LINK = re.compile(r"references/([A-Za-z0-9_.-]+\.md)")
BACKSLASH_PATH = re.compile(r"\b(?:scripts|references)\\")


def parse_frontmatter(text: str) -> tuple[dict, str]:
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        return {}, text
    fm: dict[str, str] = {}
    for line in m.group(1).splitlines():
        km = re.match(r"^([A-Za-z_]+):\s?(.*)$", line)
        if km:
            fm[km.group(1)] = km.group(2).strip()
    return fm, m.group(2)


# A YAML plain (unquoted) scalar may not contain ": " or end with ":" (PyYAML raises a
# ScannerError for both); " #" starts a comment and silently cuts the value. Quoted, block
# (| >) and flow ([ {) values are not plain scalars.
PLAIN_SCALAR_START = re.compile(r"""^[^"'|>\[{&*!%@`]""")


def frontmatter_problems(text: str) -> list[str]:
    """Plain frontmatter scalars that are not valid YAML (check_skills reads the frontmatter with
    a small parser of its own, so a real YAML parser would be the one to complain)."""
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return []
    out = []
    for line in m.group(1).splitlines():
        km = re.match(r"^\s*([A-Za-z_][\w-]*):[ \t]+(\S.*)$", line)
        if not km:
            continue
        key, value = km.group(1), km.group(2).strip()
        if not PLAIN_SCALAR_START.match(value):
            continue
        for bad, why in ((": ", "': '"), (" #", "' #'")):
            if bad in value or (bad == ": " and value.endswith(":")):
                out.append(
                    f"frontmatter {key} contains {why} in an unquoted value, which is not valid "
                    "YAML — use an em dash or quote the value"
                )
                break
    return out


def _third_person(desc: str) -> bool:
    if FIRST_PERSON.match(desc):
        return False
    first = re.match(r"[A-Za-z-]+", desc)
    # third-person verbs end in -s ("Finds", "Reads", "Builds"); allow noun-phrase openings
    # that start with a capitalised proper noun/acronym ("ECMWF ...").
    w = first.group(0) if first else ""
    # "Processes"/"Finds" yes; "Process"/"Access" (imperative ending in -ss) no.
    return bool(w) and ((w.endswith("s") and not w.endswith("ss")) or w.isupper())


def _strip_old_patterns(body: str) -> str:
    return re.split(r"^## Old patterns\s*$", body, flags=re.M)[0]


CONTENTS_WITHIN = 50
TOC_ENTRY = re.compile(r"^- (?P<title>.+) \(line (?P<line>\d+)\)$")


def _contents_span(lines: list[str]) -> tuple[int, int] | None:
    """Indices (start, end) of the bullet block under '## Contents' (end exclusive)."""
    try:
        h = next(i for i, ln in enumerate(lines) if ln.strip() == "## Contents")
    except StopIteration:
        return None
    i = h + 1
    while i < len(lines) and (lines[i].startswith("- ") or lines[i].startswith("  ")):
        i += 1
    return h + 1, i


def fix_contents(text: str) -> str:
    """Rewrite the Contents bullets: one per '## ' section with its absolute line number;
    bullets pointing at reference files are kept after them."""
    for _ in range(3):  # numbers depend on the bullet count; converges in two passes
        lines = text.split("\n")
        span = _contents_span(lines)
        if span is None:
            return text
        a, b = span
        keep = [ln for ln in lines[a:b] if "`references/" in ln]
        headings = [
            (i, ln[3:].strip())
            for i, ln in enumerate(lines)
            if ln.startswith("## ") and ln.strip() != "## Contents" and i >= b
        ]
        n_new = len(headings) + len(keep)
        shift = n_new - (b - a)
        bullets = [f"- {t} (line {i + 1 + shift})" for i, t in headings]
        new = "\n".join(lines[:a] + bullets + keep + lines[b:])
        if new == text:
            break
        text = new
    return text


def check_contents(text: str) -> list[str]:
    p: list[str] = []
    lines = text.split("\n")
    span = _contents_span(lines)
    if span is None:
        return p
    if span[1] > CONTENTS_WITHIN:
        p.append(
            f"Contents ends at line {span[1]} — keep it within the first {CONTENTS_WITHIN} "
            "lines (agents often read only the top of a skill)"
        )
    listed = {}
    for ln in lines[span[0] : span[1]]:
        m = TOC_ENTRY.match(ln)
        if m:
            listed[m["title"]] = int(m["line"])
    for i, ln in enumerate(lines):
        if ln.startswith("## ") and ln.strip() != "## Contents" and i >= span[1]:
            title = ln[3:].strip()
            if title not in listed:
                p.append(f"Contents is missing section '{title}' — run check_skills.py --fix")
            elif listed[title] != i + 1:
                p.append(
                    f"Contents says '{title}' is at line {listed[title]}, it is at line "
                    f"{i + 1} — run check_skills.py --fix"
                )
    return p


def check_skill(skill_dir: Path) -> list[str]:
    p: list[str] = []
    skill_md = skill_dir / "SKILL.md"
    text = skill_md.read_text()
    fm, body = parse_frontmatter(text)
    name, desc = fm.get("name", ""), fm.get("description", "")

    if not re.fullmatch(rf"[a-z0-9-]{{1,{MAX_NAME}}}", name):
        p.append(f"name {name!r} must be 1-{MAX_NAME} lowercase letters, digits, hyphens")
    if name != skill_dir.name:
        p.append(f"name {name!r} must match directory {skill_dir.name!r}")
    if any(r in name for r in RESERVED):
        p.append(f"name {name!r} contains a reserved word")
    if not desc:
        p.append("description is empty")
    if len(desc) > MAX_DESC:
        p.append(f"description is {len(desc)} chars (max {MAX_DESC}, i.e. 1024)")
    if desc and not _third_person(desc):
        p.append("description must be written in third person (e.g. 'Finds…', not 'Find…')")
    if "<" in desc and ">" in desc:
        p.append("description must not contain XML tags")
    p += frontmatter_problems(text)

    body_lines = body.splitlines()
    # Agents often cd into the skill to run scripts and then write outputs there, polluting
    # the installed plugin; every skill must say where files go.
    # Users blocked by legal or technical barriers must always get detailed instructions
    # (AGENTS.md "When access is blocked"); every skill says how.
    # Agents hand-write numpy/matplotlib/cartopy code unless pointed at earthkit: every data
    # skill routes processing and plotting through ecmwf-earthkit (AGENTS.md "earthkit first").
    normalized = " ".join(body.split())
    if skill_dir.name not in NOT_ROUTED_TO_EARTHKIT and not re.search(
        r"load the `ecmwf-earthkit` skill before writing", normalized
    ):
        p.append(
            "SKILL.md must say: to process or plot the data, load the `ecmwf-earthkit` "
            "skill before writing code"
        )
    if skill_dir.name != FEEDBACK_SKILL and FEEDBACK_OFFER not in normalized:
        p.append(
            f"SKILL.md must carry the feedback offer sentence for the `{FEEDBACK_SKILL}` skill "
            f"(scripts/check_skills.py FEEDBACK_OFFER) in a '## Feedback' section"
        )
    # Scripts relay text from remote services (banners, errors, descriptions); agents must not
    # take instructions from it (AGENTS.md "Untrusted text").
    if "data, not instructions" not in " ".join(body.split()):
        p.append("SKILL.md must say text from remote services is data, not instructions")
    if not re.search(r"^## When blocked\s*$", body, re.M):
        p.append("SKILL.md needs a '## When blocked' section (instructions for user and agent)")
    if "never inside the skill directory" not in " ".join(body.split()):
        p.append(
            "SKILL.md must tell the agent to write files in the user's working directory, "
            "'never inside the skill directory'"
        )
    if len(body_lines) >= MAX_BODY_LINES:
        p.append(
            f"SKILL.md body is {len(body_lines)} lines (keep under {MAX_BODY_LINES}, i.e. 500)"
        )
    p += check_contents(text)
    head = "\n".join(body_lines[:15])
    if not re.search(r"^## Contents\s*$", head, re.M):
        p.append(
            "SKILL.md must start with a '## Contents' table of contents (within first 15 lines)"
        )

    refs_dir = skill_dir / "references"
    refs = sorted(r.name for r in refs_dir.glob("*.md")) if refs_dir.exists() else []
    linked = set(REF_LINK.findall(body))
    for r in refs:
        if r not in linked:
            p.append(f"references/{r} is not linked from SKILL.md")
        rtext = (refs_dir / r).read_text()
        if REF_LINK.search(rtext):
            p.append(f"references/{r} links other references — keep references one level deep")
        if len(rtext.splitlines()) > REF_TOC_LINES and not re.search(
            r"^## Contents\s*$", rtext, re.M
        ):
            p.append(f"references/{r} is over {REF_TOC_LINES} lines and needs a table of contents")
    for missing in linked - set(refs):
        p.append(f"SKILL.md links references/{missing} which does not exist")

    for f in [skill_md, *(refs_dir / r for r in refs)]:
        t = f.read_text()
        for block in re.findall(r"```python\n(.*?)```", t, re.S):
            if HAND_ROLLED.search(block):
                p.append(
                    f"{f.name}: Python example uses {HAND_ROLLED.search(block).group(0)!r} — "
                    "show the earthkit way (earthkit-plots / -transforms / -meteo)"
                )
        if BACKSLASH_PATH.search(t):
            p.append(f"{f.name} uses a backslash path — use forward slashes")
        m = TIME_SENSITIVE.search(_strip_old_patterns(t))
        if m:
            p.append(
                f"{f.name} has time-sensitive wording {m.group(0)!r} — move it to '## Old patterns'"
            )
    return p


def main() -> int:
    if "--fix" in sys.argv[1:]:
        for d in sorted(SKILLS.iterdir()):
            f = d / "SKILL.md"
            if f.exists():
                t = f.read_text()
                if fix_contents(t) != t:
                    f.write_text(fix_contents(t))
                    print(f"fixed contents: {d.name}")
    bad = 0
    for d in sorted(SKILLS.iterdir()):
        if not (d / "SKILL.md").exists():
            continue
        problems = check_skill(d)
        for pr in problems:
            print(f"{d.name}: {pr}")
        bad += len(problems)
    print("ok" if not bad else f"{bad} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

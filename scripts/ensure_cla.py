# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
# SPDX-License-Identifier: Apache-2.0
"""Make sure a pull-request description carries the ECMWF CLA declaration.

The declaration's single source of truth is the "## Contributor Licence Agreement" section of
.github/PULL_REQUEST_TEMPLATE.md. GitHub only prefills the template for PRs opened in the web
UI; PRs created through the API or `gh pr create --body` skip it. The `cla` workflow runs this
script on every opened/edited PR and appends the declaration when it is missing or altered.
`--check` only reports: it fails unless the description ends with the declaration, unaltered.

  python3 scripts/ensure_cla.py body.md      # prints the description with the declaration
                                             # exit 0 = unchanged, 10 = declaration appended
  python3 scripts/ensure_cla.py --check body.md   # exit 0 = declaration last and unaltered
                                                  # exit 1 = missing, altered or not last (stderr)
                                                  # exit 2 = wrong usage
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md"
HEADING = "## Contributor Licence Agreement"
CLA_NAME = "Contributor Licence Agreement"
CHANGED = 10


def cla_section(template: str) -> str:
    """The heading and declaration, up to the next heading or the end of the template."""
    start = template.index(HEADING)
    nxt = template.find("\n## ", start + len(HEADING))
    return (template[start:] if nxt == -1 else template[start:nxt]).strip() + "\n"


def with_cla(body: str | None, template: str) -> str:
    body = (body or "").replace("\r\n", "\n")
    section = cla_section(template)
    if section.strip() in body:
        return body
    return (body.rstrip() + "\n\n" if body.strip() else "") + section


def _normal(text: str | None) -> str:
    """Line endings and trailing whitespace made equal; leading and trailing blank lines cut.

    Spaces at the start of the first line stay: they would change the heading line.
    """
    lines = (text or "").replace("\r\n", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip("\n")


def has_declaration(body: str | None, template: str) -> bool:
    """True when the description ends with the template's declaration, unaltered.

    The declaration must start at the beginning of a line, so `### Contributor ...` or
    `Not agreed: ## Contributor ...` do not count.
    """
    body, section = _normal(body), _normal(cla_section(template))
    return body == section or body.endswith("\n" + section)


def problem_report(body: str | None, template: str) -> str:
    """Why the check failed, and how to fix it."""
    section = cla_section(template)
    if re.search(rf"(?m)^{re.escape(_normal(section))}", _normal(body)):
        title = "CLA declaration not last"
        what = (
            f"The description has the '{HEADING}' section, but text comes after it. "
            "The declaration must be the last section."
        )
    elif CLA_NAME in (body or ""):
        title = "CLA declaration altered"
        what = (
            "The Contributor Licence Agreement text in the description differs from the PR "
            f"template. The heading line must be exactly '{HEADING}', at the start of a line, "
            "and the text under it unchanged."
        )
    else:
        title = "CLA declaration missing"
        what = f"The description has no '{HEADING}' section."
    return (
        f"{title}.\n{what}\n"
        "Every pull request description must end with this section, copied unchanged from\n"
        ".github/PULL_REQUEST_TEMPLATE.md (the web form prefills it; `gh pr create --body` and\n"
        "the API do not):\n\n"
        f"{section}\n"
        "To fix it: Edit the pull request description on GitHub, remove the old section and any\n"
        "text after it, paste the text above as the last thing in the description, and save.\n"
        "This check runs again when the description changes.\n"
    )


def check(path: str) -> int:
    body = Path(path).read_text()
    template = TEMPLATE.read_text()
    if has_declaration(body, template):
        print("CLA declaration present.")
        return 0
    print(problem_report(body, template), file=sys.stderr)
    return 1


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "--check":
        return check(argv[2])
    if len(argv) != 2 or argv[1] == "--check":
        print(__doc__, file=sys.stderr)
        return 2
    body = Path(argv[1]).read_text()
    out = with_cla(body, TEMPLATE.read_text())
    sys.stdout.write(out)
    return 0 if out == body.replace("\r\n", "\n") else CHANGED


if __name__ == "__main__":
    sys.exit(main(sys.argv))

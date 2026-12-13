#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
#
# SPDX-License-Identifier: Apache-2.0

"""Stop an upload that would publish a credential.

Reads every file under the folders given (the files a workflow is about to upload) and looks,
in the file names and in the file contents, for:

  - an Anthropic credential: anything starting `sk-ant-` (API keys, and the access tokens
    that workload identity federation hands out, `sk-ant-oat01-`);
  - a GitHub identity token: a JWT whose payload names GitHub Actions as its issuer
    (`https://token.actions.githubusercontent.com`), the token the workflow trades for
    the access token;
  - the value of an environment variable, when it is set (local use with a key):
    `ANTHROPIC_API_KEY` unless --env names another.

No key is needed: the first two are found by their shape. It prints counts only, never a
name of a file or any part of a credential.

  python3 scripts/scan_artifacts.py evals/runs
  ANTHROPIC_API_KEY=... python3 scripts/scan_artifacts.py evals/runs
  python3 scripts/scan_artifacts.py --env OTHER_KEY_VARIABLE folder...

Exit status: 0 = every file read and none holds a credential;
             1 = a file holds a credential, a file could not be read, a folder is missing, is a
                 symbolic link (or below one, in a relative path) or has no files (nothing
                 is safe to upload);
             2 = no folder was given.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
from pathlib import Path

# Files are read in pieces so a large transcript does not fill the memory; a match across two
# pieces is still found because the end of one piece is kept for the next.
CHUNK = 1 << 20
GITHUB_ISSUER = "https://token.actions.githubusercontent.com"
ANTHROPIC_PREFIX = b"sk-ant-"
# A JWT is three base64url parts; the first two are JSON, so each starts with `eyJ` (`{"`).
# Each part has a length limit, far above a real identity token (a header of about 40
# characters, a payload of about 1 KB, a signature of about 350): the limits keep a long run of
# base64url text from making the search slow, because every `eyJ` is tried as a start.
JWT = re.compile(rb"eyJ[A-Za-z0-9_-]{2,512}\.eyJ[A-Za-z0-9_-]{2,8192}\.[A-Za-z0-9_-]{0,4096}")
JWT_START = b"eyJ"
# Longer than the longest match above; the end of a piece this long is kept, so a token that
# straddles two pieces is whole in the next look.
LONGEST_TOKEN = 16 * 1024


def key_forms(key: str) -> list[bytes]:
    """The bytes a copy of the key can have: as it is, and as JSON text holds it."""
    forms = [key, json.dumps(key)[1:-1]]
    return [f.encode() for f in dict.fromkeys(forms)]


def is_github_token(candidate: bytes) -> bool:
    """Whether a JWT-shaped string has GitHub Actions as its issuer. The token is not
    verified (nothing here needs its signature): a payload that says it came from GitHub is
    treated as one, and a payload that cannot be read is not."""
    payload = candidate.split(b".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + b"=" * (-len(payload) % 4)))
    except ValueError:  # not base64, not UTF-8, not JSON
        return False
    return isinstance(claims, dict) and claims.get("iss") == GITHUB_ISSUER


def holds_credential(data: bytes, forms: list[bytes]) -> bool:
    """Whether the bytes hold an Anthropic credential, a GitHub identity token or a key form."""
    if ANTHROPIC_PREFIX in data or any(f in data for f in forms):
        return True
    # Every `eyJ` is a possible start, including the ones inside an earlier candidate: a token
    # that follows another JWT's header and a dot would otherwise be read as that header's
    # payload and skipped.
    start = data.find(JWT_START)
    while start != -1:
        found = JWT.match(data, start)
        if found and is_github_token(found.group()):
            return True
        start = data.find(JWT_START, start + 1)
    return False


def contains_credential(stream, forms: list[bytes]) -> bool:
    """Whether the binary stream holds a credential."""
    keep = max([LONGEST_TOKEN, *map(len, forms)]) - 1
    tail = b""
    while True:
        piece = stream.read(CHUNK)
        if not piece:
            return False
        data = tail + piece
        if holds_credential(data, forms):
            return True
        tail = data[-keep:]


def files_under(folder: Path) -> tuple[list[Path], int]:
    """Every entry below `folder` that is not a folder, and how many entries could not be listed."""
    errors: list[OSError] = []
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(folder, onerror=errors.append, followlinks=False):
        # a link to a folder is listed as a folder name and never entered
        links = [d for d in dirnames if (Path(dirpath) / d).is_symlink()]
        dirnames[:] = [d for d in dirnames if d not in links]
        found += [Path(dirpath) / n for n in [*filenames, *links]]
    return found, len(errors)


def is_linked(folder: Path) -> bool:
    """Whether the folder, as given, is a symbolic link or sits below one. A relative path is
    checked part by part (`evals/runs`: `evals` and `evals/runs`); an absolute one only at its
    last part, since links above it (a linked /tmp or home) are the system's own."""
    return folder.is_symlink() or any(p.is_symlink() for p in folder.parents if not p.is_absolute())


def scan(folders: list[Path], key: str | None = None) -> dict:
    """Counts for every file below the folders. `key`: a value to look for as well (blank: none)."""
    forms = key_forms(key) if key and key.strip() else []
    counts = {"files": 0, "with_credential": 0, "read_errors": 0, "missing_folders": 0, "links": 0}
    for folder in folders:
        if is_linked(folder):
            # what an upload of this path would send is not what the scan can vouch for
            counts["links"] += 1
            continue
        if not folder.is_dir():
            counts["missing_folders"] += 1
            continue
        files, list_errors = files_under(folder)
        counts["read_errors"] += list_errors
        for path in files:
            counts["files"] += 1
            hit = holds_credential(str(path.relative_to(folder)).encode(), forms)
            if path.is_symlink():
                # an upload could follow the link to a file outside the folder
                counts["read_errors"] += 1
            else:
                try:
                    with open(path, "rb") as stream:
                        hit = contains_credential(stream, forms) or hit
                except OSError:
                    counts["read_errors"] += 1
            counts["with_credential"] += hit
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folders", nargs="*", type=Path, help="folders whose files will be uploaded")
    ap.add_argument(
        "--env",
        default="ANTHROPIC_API_KEY",
        help="a variable whose value is also looked for, when it is set",
    )
    a = ap.parse_args(argv)
    if not a.folders:
        print("ERROR give at least one folder to scan", file=sys.stderr)
        return 2
    c = scan(a.folders, os.environ.get(a.env, "").strip())
    print(
        f"scan: {c['files']} files, {c['with_credential']} with a credential, "
        f"{c['read_errors']} read errors, {c['missing_folders']} folders not found, "
        f"{c['links']} folders that are links"
    )
    if c["with_credential"]:
        print("ERROR a file holds a credential: nothing may be uploaded", file=sys.stderr)
    if c["links"]:
        print("ERROR a folder is, or sits below, a symbolic link: not scanned", file=sys.stderr)
    if c["missing_folders"]:
        print("ERROR a folder was not found: nothing to upload", file=sys.stderr)
    if c["files"] == 0:
        print("ERROR no files found: nothing to upload", file=sys.stderr)
    clean = c["files"] > 0 and not (
        c["with_credential"] or c["read_errors"] or c["missing_folders"] or c["links"]
    )
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())

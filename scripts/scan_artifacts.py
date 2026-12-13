#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 European Centre for Medium-Range Weather Forecasts (ECMWF)
#
# SPDX-License-Identifier: Apache-2.0

"""Stop an upload that would publish an API key.

Reads every file under the folders given (the files a workflow is about to upload) and looks
for the key held in an environment variable, in the file names and in the file contents.
It prints counts only, never a name of a file or any part of the key.

  ANTHROPIC_API_KEY=... python3 scripts/scan_artifacts.py evals/runs
  python3 scripts/scan_artifacts.py --env OTHER_KEY_VARIABLE folder...

Exit status: 0 = every file read and none holds the key;
             1 = a file holds the key, a file could not be read, a folder is missing, is a
                 symbolic link (or below one, in a relative path) or has no files (nothing
                 is safe to upload);
             2 = the key variable is missing or empty, or no folder was given.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# Files are read in pieces so a large transcript does not fill the memory; a match across two
# pieces is still found because the end of one piece is kept for the next.
CHUNK = 1 << 20


def key_forms(key: str) -> list[bytes]:
    """The bytes a copy of the key can have: as it is, and as JSON text holds it."""
    forms = [key, json.dumps(key)[1:-1]]
    return [f.encode() for f in dict.fromkeys(forms)]


def contains_key(stream, forms: list[bytes]) -> bool:
    """Whether the binary stream holds any of the forms."""
    keep = max(len(f) for f in forms) - 1
    tail = b""
    while True:
        piece = stream.read(CHUNK)
        if not piece:
            return False
        data = tail + piece
        if any(f in data for f in forms):
            return True
        tail = data[-keep:] if keep else b""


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


def scan(folders: list[Path], key: str) -> dict:
    forms = key_forms(key)
    counts = {"files": 0, "with_key": 0, "read_errors": 0, "missing_folders": 0, "links": 0}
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
            name = str(path.relative_to(folder)).encode()
            hit = any(f in name for f in forms)
            if path.is_symlink():
                # an upload could follow the link to a file outside the folder
                counts["read_errors"] += 1
            else:
                try:
                    with open(path, "rb") as stream:
                        hit = contains_key(stream, forms) or hit
                except OSError:
                    counts["read_errors"] += 1
            counts["with_key"] += hit
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folders", nargs="*", type=Path, help="folders whose files will be uploaded")
    ap.add_argument(
        "--env", default="ANTHROPIC_API_KEY", help="the variable that holds the key to look for"
    )
    a = ap.parse_args(argv)
    key = os.environ.get(a.env, "")
    if not key.strip():
        print(
            f"ERROR the key variable {a.env} is missing or empty: without it the scan proves "
            "nothing, so nothing may be uploaded",
            file=sys.stderr,
        )
        return 2
    if not a.folders:
        print("ERROR give at least one folder to scan", file=sys.stderr)
        return 2
    c = scan(a.folders, key.strip())
    print(
        f"scan: {c['files']} files, {c['with_key']} with the key, "
        f"{c['read_errors']} read errors, {c['missing_folders']} folders not found, "
        f"{c['links']} folders that are links"
    )
    if c["links"]:
        print("ERROR a folder is, or sits below, a symbolic link: not scanned", file=sys.stderr)
    if c["missing_folders"]:
        print("ERROR a folder was not found: nothing to upload", file=sys.stderr)
    if c["files"] == 0:
        print("ERROR no files found: nothing to upload", file=sys.stderr)
    clean = c["files"] > 0 and not (
        c["with_key"] or c["read_errors"] or c["missing_folders"] or c["links"]
    )
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())

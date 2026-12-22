#!/usr/bin/env python3
"""Check this branch's migrations against main as it is NOW, right before a merge.

Two PRs that each add the next migration pass CI alone, because each runs against the
main it saw; merged minutes apart they leave two files claiming one revision, or two
heads, and every Ops -> Update fails at `alembic upgrade head` until a renumber lands.
The window is CI's length (about 15 minutes), so a check in CI can't close it; this one
takes a second, so run it as the last step before merging:

    python3 scripts/premerge-migrations.py            # check only
    python3 scripts/premerge-migrations.py --merge N  # check, then squash-merge PR N

It fetches origin/main, lays this branch's added or changed migration files over main's
(what the merge would hold), and fails on a revision two files claim or on more than one
head. A branch that touches no migration passes at once. `--merge` merges through
`gh api` pinned to the head it checked, so the gap left for another merge is the second
between the check and the call. Stdlib and git only: it runs from any session.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

VERSIONS = "backend/migrations/versions/"
_REV = re.compile(r'^revision(?::\s*str)?\s*=\s*"([^"]+)"', re.M)
_DOWN = re.compile(r"^down_revision(?::\s*[^=]+)?\s*=\s*(.+)$", re.M)
_ID = re.compile(r'"([^"]+)"')


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def problems(files: dict[str, str]) -> list[str]:
    """What is wrong with a migrations folder given as {path: source}: a revision two
    files claim, a file with no revision, or a head count other than one."""
    owners: dict[str, list[str]] = {}
    downs: set[str] = set()
    out: list[str] = []
    for path, src in sorted(files.items()):
        rev = _REV.search(src)
        if rev is None:
            out.append(f'{path} has no `revision = "..."` line')
            continue
        owners.setdefault(rev.group(1), []).append(path)
        down = _DOWN.search(src)
        if down is not None:
            downs.update(_ID.findall(down.group(1)))
    for rev, paths in sorted(owners.items()):
        if len(paths) > 1:
            out.append(f"revision {rev} is claimed by {', '.join(paths)}")
    heads = sorted(set(owners) - downs)
    if len(heads) != 1:
        out.append(f"{len(heads)} heads: {', '.join(heads) or 'none'}")
    return out


def merged_folder(base: str) -> tuple[dict[str, str], list[str]]:
    """Main's migration files with this branch's changes laid over them (added and
    changed files from HEAD, deleted ones gone, a rename as both), and the paths this
    branch touched."""
    fork = _git("merge-base", base, "HEAD").strip()
    files = {
        p: _git("show", f"{base}:{p}")
        for p in _git("ls-tree", "--name-only", base, VERSIONS).split()
        if p.endswith(".py")
    }
    ours: list[str] = []
    changes = _git(
        "diff",
        "--no-renames",
        "--name-status",
        "--diff-filter=AMD",
        fork,
        "HEAD",
        "--",
        VERSIONS,
    )
    for line in changes.splitlines():
        status, _, path = line.partition("\t")
        if not path.endswith(".py"):
            continue
        ours.append(path)
        if status == "D":
            files.pop(path, None)
        else:
            files[path] = _git("show", f"HEAD:{path}")
    return files, ours


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--merge", type=int, metavar="PR", help="then squash-merge this PR")
    ap.add_argument("--repo", default="jeffmhopkins/JBrain2")
    args = ap.parse_args()
    # The paths are the repo's, whatever folder this runs from.
    os.chdir(_git("rev-parse", "--show-toplevel").strip())
    _git("fetch", "-q", "origin", "main")
    files, ours = merged_folder("origin/main")
    found = problems(files) if ours else []
    if found:
        print("Not safe to merge: with main as it is now, the migrations would have")
        for p in found:
            print(f"  - {p}")
        main_only = {
            p: _git("show", f"origin/main:{p}")
            for p in _git("ls-tree", "--name-only", "origin/main", VERSIONS).split()
            if p.endswith(".py")
        }
        if problems(main_only):
            print("Main itself is already broken this way: wait for its fix to land.")
        print(
            "Renumber this branch's migration onto main's head: change its `revision`"
            " and `down_revision` but keep its filename (CI refuses a deleted revision"
            " file), push, and let CI run again."
        )
        return 1
    print(f"Migrations OK against origin/main ({len(ours)} touched by this branch).")
    if args.merge is None:
        return 0
    head = _git("rev-parse", "HEAD").strip()
    done = subprocess.run(
        [
            "gh",
            "api",
            "-X",
            "PUT",
            f"repos/{args.repo}/pulls/{args.merge}/merge",
            "-f",
            "merge_method=squash",
            "-f",
            f"sha={head}",
            "--jq",
            ".merged",
        ],
        capture_output=True,
        text=True,
    )
    print(done.stdout.strip() or done.stderr.strip())
    return done.returncode


if __name__ == "__main__":
    sys.exit(main())

"""`scripts/premerge-migrations.py`: the check a session runs the second before it merges.

What is pinned: with main as it is now, a revision two files claim and a second head both
fail (each is how a pair of PRs, green alone, broke Ops -> Update once merged minutes apart);
a chain, and a merge migration naming both parents, pass; a typed `revision: str` line is
read like the bare one; and the merged folder is what the merge would hold, a branch's
renamed, changed and deleted files included.
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
import subprocess

_SCRIPT = pathlib.Path(__file__).resolve().parents[3] / "scripts" / "premerge-migrations.py"
_spec = importlib.util.spec_from_file_location("premerge_migrations", _SCRIPT)
assert _spec is not None and _spec.loader is not None
premerge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(premerge)


def _mig(rev: str, down: str | None, typed: bool = False) -> str:
    ann = ": str" if typed else ""
    down_src = "None" if down is None else f'"{down}"'
    return f'revision{ann} = "{rev}"\ndown_revision = {down_src}\n'


CHAIN = {
    "0001_a.py": _mig("0001", None),
    "0002_b.py": _mig("0002", "0001"),
    "0003_c.py": _mig("0003", "0002", typed=True),
}


def test_a_chain_passes() -> None:
    assert premerge.problems(CHAIN) == []


def test_two_files_claiming_one_revision_fail() -> None:
    # The 0344 pair: both took the next number on the same parent, so the graph still shows
    # one head and only the claim gives it away.
    found = premerge.problems({**CHAIN, "0003_other.py": _mig("0003", "0002")})
    assert any("revision 0003 is claimed by" in p for p in found)


def test_a_second_head_fails() -> None:
    found = premerge.problems({**CHAIN, "0004_d.py": _mig("0004", "0002")})
    assert found == ["2 heads: 0003, 0004"]


def test_a_merge_migration_joining_both_heads_passes() -> None:
    files = {
        **CHAIN,
        "0004_d.py": _mig("0004", "0002"),
        "0005_merge.py": 'revision = "0005"\ndown_revision = ("0003", "0004")\n',
    }
    assert premerge.problems(files) == []


def test_a_file_with_no_revision_is_named() -> None:
    found = premerge.problems({**CHAIN, "0004_broken.py": "down_revision = '0003'\n"})
    assert "0004_broken.py has no" in found[0]


def _repo(tmp: pathlib.Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp, check=True, capture_output=True)

    def write(name: str, src: str) -> None:
        (tmp / premerge.VERSIONS / name).write_text(src)

    (tmp / premerge.VERSIONS).mkdir(parents=True)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    for name, src in CHAIN.items():
        write(name, src)
    git("add", "-A")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "pr")
    # Renumbered by a rename, one changed in place, one deleted, one added.
    git("mv", f"{premerge.VERSIONS}0003_c.py", f"{premerge.VERSIONS}0003_renamed.py")
    write("0003_renamed.py", _mig("0003", "0002") + "# moved\n")
    write("0002_b.py", _mig("0002", "0001") + "# changed\n")
    git("rm", "-q", f"{premerge.VERSIONS}0001_a.py")
    write("0004_d.py", _mig("0004", "0003"))
    git("add", "-A")
    git("commit", "-qm", "pr")


def test_the_merged_folder_holds_what_the_merge_would(tmp_path: pathlib.Path) -> None:
    _repo(tmp_path)
    here = os.getcwd()
    os.chdir(tmp_path)
    try:
        files, ours = premerge.merged_folder("main")
    finally:
        os.chdir(here)
    v = premerge.VERSIONS
    assert sorted(files) == [f"{v}0002_b.py", f"{v}0003_renamed.py", f"{v}0004_d.py"]
    assert "# changed" in files[f"{v}0002_b.py"]
    assert sorted(ours) == sorted(
        f"{v}{n}" for n in ("0001_a.py", "0002_b.py", "0003_c.py", "0003_renamed.py", "0004_d.py")
    )

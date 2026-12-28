"""CI cannot be allowed to run long, and this is what enforces it.

Two runs on main burned SIX HOURS each before GitHub's 360-minute default killed them --
`backend-unit (2)` on 2026-08-18 sat on `apt-get install ffmpeg` from 20:37 to 02:37. A
third took 21m10s on the same step (`Fetched 62.8 MB in 20min 54s (50.1 kB/s)`) for a job
whose tests take 2m36s.

The install itself is hardened in .github/actions/setup-ffmpeg, but hardening one step
only fixes the step we already know about. What makes "CI is never long" true regardless
of cause is a declared ceiling on every job, and a test that refuses to let a new job ship
without one -- a policy nobody has to remember.
"""

import re
import subprocess
from pathlib import Path

import yaml

_WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"

# GitHub's default when a job declares nothing. Six hours of runner time, spent silently.
_GITHUB_DEFAULT_MINUTES = 360
# Nothing this repo does legitimately takes an hour; the slowest job observed is ~6m.
_MAX_SANE_MINUTES = 60
# The Gufo image with both engines (GUFO_ENGINE_PLAN G8) compiles two large C++/HIP programs on a
# 4-core runner, where one takes about 45. It runs only when Gufo's inputs change.
_LONGER = {"ci.yml:gufo-next-image": 120}


def _workflows() -> dict[str, dict]:
    return {f.name: yaml.safe_load(f.read_text()) for f in sorted(_WORKFLOWS.glob("*.yml"))}


def test_every_job_declares_a_ceiling() -> None:
    """The whole point. A job with no `timeout-minutes` inherits 360, which is not a
    timeout so much as an invitation."""
    missing = [
        f"{name}:{job}"
        for name, wf in _workflows().items()
        for job, spec in (wf.get("jobs") or {}).items()
        if "timeout-minutes" not in spec
    ]
    assert not missing, (
        f"these jobs inherit GitHub's {_GITHUB_DEFAULT_MINUTES}-minute default: {missing}. "
        "Add `timeout-minutes:` sized from the job's observed duration."
    )


def test_no_ceiling_is_so_loose_it_stops_being_one() -> None:
    """A 300-minute 'timeout' satisfies the check above while changing nothing."""
    for name, wf in _workflows().items():
        for job, spec in (wf.get("jobs") or {}).items():
            budget = spec["timeout-minutes"]
            assert isinstance(budget, int), f"{name}:{job} budget is not a number: {budget!r}"
            most = _LONGER.get(f"{name}:{job}", _MAX_SANE_MINUTES)
            assert 0 < budget <= most, (
                f"{name}:{job} allows {budget}m; it needs no more than "
                f"{most}m, so this is a hang waiting to be billed"
            )


def test_superseded_runs_are_cancelled_on_pull_requests() -> None:
    """Pushing twice to a PR should not leave the first run grinding against a commit
    nobody will merge. Scoped to pull_request deliberately: a push to main publishes
    images and must be allowed to finish."""
    for name, wf in _workflows().items():
        concurrency = wf.get("concurrency")
        assert concurrency, f"{name} has no concurrency group, so superseded runs keep going"
        assert "github.ref" in concurrency["group"], concurrency["group"]
        cancel = str(concurrency["cancel-in-progress"])
        assert "pull_request" in cancel, (
            f"{name} cancels on {cancel!r}; canceling a main/tag run can abort an "
            "image publish midway"
        )


def test_ffmpeg_is_installed_from_one_shared_action() -> None:
    """It used to be two identical inline blocks kept in step by a comment -- the exact
    arrangement behind every drift this repo has hit. A composite action cannot drift
    from itself, so this pins that it stays one copy rather than testing two for
    equality."""
    ci = _workflows()["ci.yml"]
    users = {
        job
        for job, spec in ci["jobs"].items()
        for step in spec.get("steps") or []
        if "setup-ffmpeg" in str(step.get("uses", ""))
    }
    assert users == {"backend-unit", "backend-integration"}, sorted(users)
    body = (_WORKFLOWS.parent / "actions" / "setup-ffmpeg" / "action.yml").read_text()
    assert "apt-get" not in "".join(
        line
        for line in _WORKFLOWS.joinpath("ci.yml").read_text().splitlines()
        if not line.strip().startswith("#")
    ), "an inline apt-get has reappeared in ci.yml; it belongs in the shared action"
    assert "sudo timeout" in body, "the download cap is gone"
    assert "--download-only" in body, (
        "the cap must apply to the download only -- killing apt during unpack leaves a "
        "broken dpkg database"
    )
    assert "actions/cache" in body, "the .deb cache is gone; every run pays the mirror again"


def test_an_unchanged_areas_job_is_skipped_not_started_to_do_nothing() -> None:
    """A started job holds a runner slot even if every step is gated off. Nine of those per
    pull request is what kept the jobs with real work queueing."""
    jobs = _workflows()["ci.yml"]["jobs"]
    waits = {name for name, spec in jobs.items() if spec.get("needs") == "changes"}
    assert "backend-integration" in waits and "supervisor" in waits
    for name in waits:
        assert "needs.changes.outputs.full == 'true'" in str(jobs[name].get("if")), name


def _backend_gate(**results: str) -> int:
    gate = _workflows()["ci.yml"]["jobs"]["backend"]["steps"][0]
    env = {"PATH": "/usr/bin:/bin", "CHANGES": "success", "WANTED": "true"}
    env |= {"CHECKS": "success", "UNIT": "success", "INTEGRATION": "success"} | results
    assert set(gate["env"]) <= set(env)
    return subprocess.run(["bash", "-e", "-c", gate["run"]], env=env, check=False).returncode


def test_the_backend_gate_runs_whatever_happened_and_fails_on_anything_missing() -> None:
    """A skipped job reads as passed, so `backend` must run when a job it needs failed, and
    must tell a skip the path filter meant from one it did not."""
    backend = _workflows()["ci.yml"]["jobs"]["backend"]
    assert backend["if"] == "${{ !cancelled() }}"
    needed = {f"needs.{job}.result" for job in backend["needs"]}
    assert needed == {
        found
        for value in backend["steps"][0]["env"].values()
        for found in re.findall(r"needs\.[a-z-]+\.result", value)
    }

    assert _backend_gate() == 0
    skipped = {"CHECKS": "skipped", "UNIT": "skipped", "INTEGRATION": "skipped"}
    assert _backend_gate(WANTED="false", **skipped) == 0
    for job in skipped:
        for bad in ("failure", "skipped", "cancelled", ""):
            assert _backend_gate(**{job: bad}) != 0, (job, bad)
    assert _backend_gate(WANTED="false", CHANGES="failure", **skipped) != 0
    assert _backend_gate(WANTED="", CHANGES="failure", **skipped) != 0


def test_the_shards_between_them_run_every_test_file() -> None:
    """The backend's two test jobs each list one folder and deal its files out. A test file
    anywhere else, or a shard count that disagrees with the matrix, would run nowhere and
    say nothing."""
    tests = Path(__file__).resolve().parents[1]
    stray = [
        str(f.relative_to(tests))
        for f in tests.rglob("test_*.py")
        if f.parent not in (tests / "unit", tests / "integration")
    ]
    assert not stray, f"no CI shard lists these: {stray}"
    misplaced = [
        f.name
        for f in (tests / "unit").glob("test_*.py")
        if re.search(r"^\s*(pytestmark.*|@)?pytest\.mark\.integration", f.read_text(), re.M)
    ]
    assert not misplaced, f"integration tests backend-unit would deselect: {misplaced}"
    unmarked = [
        f.name
        for f in (tests / "integration").glob("test_*.py")
        if "pytest.mark.integration" not in f.read_text()
    ]
    assert not unmarked, f"backend-integration would deselect these: {unmarked}"

    jobs = _workflows()["ci.yml"]["jobs"]
    for name, folder in (("backend-unit", "unit"), ("backend-integration", "integration")):
        spec = jobs[name]
        shards = spec["strategy"]["matrix"]["shard"]
        assert shards == list(range(int(spec["env"]["SHARDS"]))), name
        (run,) = [
            s["run"] for s in spec["steps"] if "pytest" in s.get("run", "") and "SHARD" in s["run"]
        ]
        assert f"ls tests/{folder}/test_*.py" in run, name
        # Dealt out for real, by the workflow's own loop, with pytest swapped for a listing.
        loop = run[: run.index("echo ")] + 'printf "%s\\n" "${shard[@]}"\n'
        dealt: list[str] = []
        for shard in shards:
            env = {"PATH": "/usr/bin:/bin", "SHARD": str(shard), "SHARDS": str(len(shards))}
            done = subprocess.run(
                ["bash", "-e", "-c", loop],
                env=env,
                cwd=tests.parent,
                capture_output=True,
                text=True,
                check=True,
            )
            dealt += done.stdout.split()
        assert spec["env"].get("JBRAIN_REQUIRE_DOCKER") == (
            "1" if folder == "integration" else None
        )
        assert sorted(dealt) == sorted(
            str(f.relative_to(tests.parent)) for f in (tests / folder).glob("test_*.py")
        ), name

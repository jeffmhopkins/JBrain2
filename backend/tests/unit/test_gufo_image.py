"""The Gufo engine image (deploy/Dockerfile.gufo) and its carried patches.

The image builds on the box from Ops -> Update, which the owner runs with no terminal
(CLAUDE.md #10), so a broken pin or a patch script that half-applies surfaces as "the engine
will not build" hours later with nothing to read. These pin the inputs that make the build
reproducible and prove the apply script's refusals on a throwaway git repo; CI's
`gufo-patches` job applies the real patches to a real Gufo clone at the pin.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from jbrain.llm import retry

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_DOCKERFILE = _DEPLOY / "Dockerfile.gufo"
_PATCHES = _DEPLOY / "patches" / "gufo"
_NEXT = _DEPLOY / "patches" / "gufo-next"
_SCRIPT = _PATCHES / "apply-gufo-patches.sh"


def _arg(name: str, dockerfile: Path = _DOCKERFILE) -> str:
    m = re.search(rf"^ARG {name}=(\S*)", dockerfile.read_text(), re.M)
    assert m, f"{dockerfile.name} no longer declares ARG {name}"
    return m.group(1)


def test_the_patches_name_a_full_commit() -> None:
    pin = (_PATCHES / "PIN").read_text().strip()
    assert re.fullmatch(r"[0-9a-f]{40}", pin), f"PIN {pin!r} is not a 40-char commit SHA"
    # Empty means "the PIN": one place to bump, so the image and the patches cannot disagree.
    assert _arg("GUFO_COMMIT") == ""


def test_the_next_build_carries_the_same_patches_against_its_own_pin() -> None:
    """The two builds are compared on the same weights and requests (G8), which means nothing
    if one of them lacks a patch the launch line or a request relies on."""
    pin = (_NEXT / "PIN").read_text().strip()
    assert re.fullmatch(r"[0-9a-f]{40}", pin)
    assert pin != (_PATCHES / "PIN").read_text().strip()
    assert sorted(p.name for p in _NEXT.glob("*.patch")) == sorted(
        p.name for p in _PATCHES.glob("*.patch")
    )


def _steps() -> str:
    lines = _DOCKERFILE.read_text().splitlines(keepends=True)
    return "".join(ln for ln in lines if not ln.lstrip().startswith("#"))


def _stage(name: str) -> str:
    return _steps().split(f" AS {name}\n", 1)[1].split("\nFROM ", 1)[0]


def test_the_current_engine_does_not_depend_on_the_next_one() -> None:
    """Its stages must build, and stay cached, whatever the next build's files do."""
    text = _steps()
    current = text.split(" AS runtime\n", 1)[0] + _stage("runtime")
    assert "gufo-next" not in current and "build-next" not in current
    assert "FROM runtime AS with-next" in text


def test_both_builds_get_the_same_settings() -> None:
    """The next build repeats these because a shared stage would rebuild the current engine."""
    build, following = _stage("build"), _stage("build-next")
    for name in ("GUFO_EXTENSIONS", "GUFO_REPO"):
        value = re.search(rf"^ARG {name}=.*$", build, re.M)
        assert value and value.group(0) in following, name
    for setting in re.findall(r"GUFO_CACHE(?:_KEY)?=\S+", build):
        assert setting in following


def test_patches_are_numbered_and_carry_their_plan_names() -> None:
    names = sorted(p.name for p in _PATCHES.glob("*.patch"))
    assert names[:8] == [
        "0001-shared-state-cap.patch",
        "0002-pooled-keys-and-vision-reservation.patch",
        "0003-ngram-table.patch",
        "0004-kv-q8.patch",
        "0005-kv-q8-fit-mix.patch",
        "0006-flash-next-options.patch",
        "0008-video-frames.patch",
        "0009-stream-list-arguments.patch",
    ]
    assert all(re.fullmatch(r"\d{4}-[a-z0-9-]+\.patch", n) for n in names), names


def test_the_image_builds_both_served_extensions() -> None:
    """Flash-Next's Gufo entries (G7) need its extension in the binary, and the package's install
    check must fail a build that dropped either one."""
    assert _arg("GUFO_EXTENSIONS").strip('"').split(";") == ["qwen4_35b_a3b", "qwen38_flash_next"]
    package = (_DEPLOY / "gufo" / "package.nix").read_text()
    assert 'extensions ? "qwen4_35b_a3b;qwen38_flash_next"' in package
    for name in ("qwen4_35b_a3b", "qwen38_flash_next"):
        assert f"grep -Fq '\"{name}\"' extensions.json" in package


def test_flash_next_declares_the_pool_and_engram_options() -> None:
    """Patch 0006 only declares, for Flash-Next's provider, the two options the shared qwen4exp
    runner already reads (0001, 0003); without it Gufo refuses them as unknown."""
    text = (_PATCHES / "0006-flash-next-options.patch").read_text()
    assert "src/models/qwen38_flash_next/extension.json" in text
    for option in ("--shared-state-tokens", "--ngram-table"):
        assert f'+      "name": "{option}",' in text


def _tests_nix() -> str:
    return (_DEPLOY / "gufo" / "tests.nix").read_text()


def _image_runs(target: str, pattern: str | None = None) -> bool:
    """Whether the image's test step builds `target` and runs the CTest names `pattern`."""
    tests = _tests_nix()
    loop = re.search(r"for suite in (.*?); do", tests, re.S)
    assert loop is not None
    suites = [name.strip("'") for name in loop[1].replace("\\\n", " ").split()]
    return f'"{target}"' in tests and (pattern or target) in suites


def test_video_frames_reach_the_vision_tower_and_the_image_tests_the_parser() -> None:
    """Patch 0008 is what `local_catalog.video_as_frames` relies on: the chat parser takes an
    `input_video` part, and the frame pair reaches the encoder's second temporal slot. Its
    parser test runs in the image's test step. The refusal an image without the patch gives
    is the wording the adapter falls back on, so the patch must change it."""
    text = (_PATCHES / "0008-video-frames.patch").read_text()
    assert '+        if kind == "input_video" {' in text
    assert "+        upload.Copy(memory + pixels_at + items[i].second_pixels," in text
    assert f'-            return invalid("{retry._GUFO_NO_VIDEO}");' in text
    added = [line for line in text.splitlines() if line.startswith("+")]
    assert not any(f'"{retry._GUFO_NO_VIDEO}"' in line for line in added)
    assert _image_runs("chat_request_test")


def test_list_arguments_stream_and_the_image_tests_the_parser_corpus() -> None:
    """Patch 0009 is why a `canvas` call's page shows as it is written on Gufo: an `ops` list
    had streamed "{" and then nothing until the whole list closed. Its expected stream lives
    in the generation parser's corpus, which the image's test step must run."""
    text = (_PATCHES / "0009-stream-list-arguments.patch").read_text()
    assert "+pub fn partial_json(" in text
    # Only under a grammar: without one an unclosed list arrives as text (gufo #2456).
    assert "if !unenforced && container_only(root, property)? =>" in text
    # A value the list's schema rejects streams nothing, not even its name.
    assert "+        || !value.trim_start().starts_with(['[', '{'])" in text
    assert _image_runs("generation_parse_test", "generation_parse_.*_test")
    assert _image_runs("openai_chat_test")


def test_sacrificial_sessions_go_first_and_the_image_tests_the_cold_pick() -> None:
    """Patch 0010 is how the owner's chats keep their Gufo sessions ahead of automated work
    (`llm/gufo_cache.py` sends `cache_sacrificial`): an empty or sacrificial session leads the
    cold pick and the reclaim order. The session cache's test, which checks that order, must run
    in the image's test step."""
    text = (_PATCHES / "0010-sacrificial-sessions.patch").read_text()
    assert "+    return Rank{!e.sacrificial && bool(e.live)," in text
    assert '"invalid_cache_sacrificial"' in text
    assert _image_runs("component_text_cache_test")


def test_a_request_can_leave_the_ram_cache_alone_and_the_image_tests_it() -> None:
    """Patch 0011 keeps automated work from pushing out the checkpoints of the chats the owner
    replied in (`llm/gufo_cache.py` sends `cache_ram`)."""
    text = (_PATCHES / "0011-ram-cache-opt-out.patch").read_text()
    assert '"invalid_cache_ram"' in text
    assert "DeclinedRequestsLeaveRamCheckpointsAlone" in text
    # A prime staged on its way to disk takes no chat's last checkpoint.
    assert "+    if (r.covered_only && Priority(i, nullptr) > 2)" in text
    assert _image_runs("component_text_cache_test") and _image_runs("chat_request_test")


def test_a_long_chats_pictures_stay_decoded() -> None:
    """Patch 0013: a conversation with more pictures than Gufo's 128 MiB of decoded ones holds
    decoded every one again before every step. Qwen4's runner takes the larger budget, and
    the test of it sits in a suite the image's label run covers."""
    text = (_PATCHES / "0013-long-chat-pictures.patch").read_text()
    assert "+      models::qwen::vision::ImageCache::kLongContextCapacityBytes};" in text
    assert "+    RequireLongConversationReuse();" in text


def test_a_suite_the_image_names_must_match_a_test() -> None:
    """Upstream splits suites into one CTest test per case, which renames them: a name that no
    longer matches must fail the image build, not pass with nothing run."""
    runs = re.findall(r"^\s*ctest .*", _tests_nix(), re.M)
    assert len(runs) == 2 and all("--no-tests=error" in run for run in runs)


def test_base_images_are_pinned_by_digest() -> None:
    for arg in ("GUFO_NIX_IMAGE", "GUFO_RUNTIME_IMAGE"):
        assert re.fullmatch(r"\S+@sha256:[0-9a-f]{64}", _arg(arg)), arg


def test_the_binary_cache_is_gufos_own_and_checked_against_the_flake() -> None:
    """Trusting a binary cache is the one trust decision the Nix build adds (§2). The cache and
    key are constants, never build args: they are written into nix.conf, where an arg carrying
    a newline could add `require-sigs = false`. The build refuses a flake that no longer names
    the key, matched as a whole line."""
    text = _DOCKERFILE.read_text()
    assert not re.search(r"^ARG GUFO_CACHE", text, re.M)
    assert "GUFO_CACHE=https://gufo.cachix.org " in text
    assert re.search(r"GUFO_CACHE_KEY=gufo\.cachix\.org-1:[A-Za-z0-9+/]{43}=$", text, re.M)
    assert 'grep -Fqx "      \\"${GUFO_CACHE_KEY}\\"" /src/gufo/flake.nix' in text


def test_the_image_runs_the_hip_free_tests_and_checks_the_patched_rocm() -> None:
    text = _DOCKERFILE.read_text()
    assert "-f /jbrain/nix/tests.nix" in text
    assert "rocmRuntime.outPath" in text
    # The tests build before the engine: a failing test stops the image early.
    assert text.index("tests.nix") < text.index("--out-link /gufo;")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def upstream(tmp_path: Path) -> tuple[Path, Path]:
    """A one-commit repo and a patch dir whose PIN is that commit, with two patches: one
    edits a file, the next adds one."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = tmp_path / "gufo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.txt").write_text("one\n")
    _git(repo, "add", "a.txt")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    patches = tmp_path / "patches"
    patches.mkdir()
    (patches / "PIN").write_text(_git(repo, "rev-parse", "HEAD") + "\n")

    (repo / "a.txt").write_text("two\n")
    (patches / "0001-edit.patch").write_text(_git(repo, "diff") + "\n")
    _git(repo, "checkout", "-q", "a.txt")
    (repo / "a.txt").write_text("two\n")
    (repo / "b.txt").write_text("new\n")
    _git(repo, "add", "-N", "b.txt")
    full = _git(repo, "diff")
    _git(repo, "reset", "-q")
    (repo / "b.txt").unlink()
    _git(repo, "checkout", "-q", "a.txt")
    # 0002 is only the new file, so it applies after 0001.
    added = full[full.index("diff --git a/b.txt") :]
    (patches / "0002-add.patch").write_text(added + "\n")
    return repo, patches


def _apply(repo: Path, patches: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_SCRIPT), str(repo), str(patches)], capture_output=True, text=True
    )


def test_applies_in_order_commits_and_tracks_added_files(upstream: tuple[Path, Path]) -> None:
    repo, patches = upstream
    pin = (patches / "PIN").read_text().strip()
    run = _apply(repo, patches)
    assert run.returncode == 0, run.stderr
    assert (repo / "a.txt").read_text() == "two\n"
    assert _git(repo, "rev-parse", "HEAD~1") == pin
    assert _git(repo, "log", "-1", "--format=%s") == "jbrain: Gufo patches"
    # The flake builds only tracked files, so an added file must be in the commit.
    assert _git(repo, "ls-files", "b.txt") == "b.txt"
    assert _git(repo, "status", "--porcelain") == ""


def test_a_second_run_changes_nothing(upstream: tuple[Path, Path]) -> None:
    repo, patches = upstream
    assert _apply(repo, patches).returncode == 0
    head = _git(repo, "rev-parse", "HEAD")
    again = _apply(repo, patches)
    assert again.returncode == 0, again.stderr
    assert "already applied" in again.stdout
    assert _git(repo, "rev-parse", "HEAD") == head


def test_refuses_a_checkout_off_the_pin(upstream: tuple[Path, Path]) -> None:
    repo, patches = upstream
    (repo / "a.txt").write_text("moved\n")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "upstream moved")
    run = _apply(repo, patches)
    assert run.returncode == 1
    assert "not the pin" in run.stderr


def test_refuses_local_changes(upstream: tuple[Path, Path]) -> None:
    repo, patches = upstream
    (repo / "a.txt").write_text("dirty\n")
    run = _apply(repo, patches)
    assert run.returncode == 1
    assert "local changes" in run.stderr


def test_a_patch_that_no_longer_applies_fails_the_build(upstream: tuple[Path, Path]) -> None:
    repo, patches = upstream
    (patches / "0003-stale.patch").write_text(
        (patches / "0001-edit.patch").read_text()  # edits a line 0001 already changed
    )
    run = _apply(repo, patches)
    assert run.returncode == 1
    assert "0003-stale.patch does not apply" in run.stderr
    # Nothing is committed on a failure, so the build never sees half the series.
    assert _git(repo, "log", "-1", "--format=%s") == "base"


def test_refuses_a_short_pin(upstream: tuple[Path, Path]) -> None:
    repo, patches = upstream
    (patches / "PIN").write_text("f3ed1488\n")
    run = _apply(repo, patches)
    assert run.returncode == 1
    assert "40-char" in run.stderr

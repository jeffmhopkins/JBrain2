"""Task-profile routing: defaults, override merging, and config parsing."""

import pytest

from jbrain.config import Settings
from jbrain.llm import LlmError, resolve_tasks
from jbrain.llm.router import TASK_DEFAULTS

# `note.extract` and `integrate.note` were here until R4 deleted their prompts with the
# producer that called them; a routed task nothing calls is a lever in the owner's
# Settings screen that does nothing.
EXPECTED_TASKS = {
    "entity.disambiguate",
    "fact.adjudicate",
    "correction_note.extract",
    "vision.ocr",
    "vision.caption",
    "vision.meal",
    "vision.cards",
    "agent.turn",
    "agent.voice_turn",
    "agent.minecraft_bot",
    "agent.vision",
    "video.summarize",
    "research.title",
    "session.title",
    "tasks.rule",
    "theme.ideas",
    "widget.research_fill",
    "puppet.draw",
    "music.title",
    "music.lyrics",
    "agent.script_repair",
    "browse.step",
    "door.reply",
    "keyboard.rewrite",
    "voice.describe",
    "agent.tool_review",
    "intake.materialize",
    "wiki.rewrite",
    "wiki.ground",
    "wiki.lint.contradiction",
    "wiki.lint.stale",
    "triage.classify",
    "pet.turn",
    "pet.thought",
    "pet.statue",
}


def test_every_task_defaults_to_the_box() -> None:
    # Every model runs on the box: each task's static route is the local gateway.
    assert set(TASK_DEFAULTS) == EXPECTED_TASKS
    assert resolve_tasks({}) == {task: ("local", "local") for task in EXPECTED_TASKS}


def test_the_default_runs_as_the_configured_served_name() -> None:
    tasks = resolve_tasks({}, default_model="gpt-oss-120b")
    assert set(tasks.values()) == {("local", "gpt-oss-120b")}


def test_override_replaces_only_named_task() -> None:
    tasks = resolve_tasks({"correction_note.extract": "local:gpt-oss-120b"})
    assert tasks["correction_note.extract"] == ("local", "gpt-oss-120b")
    assert tasks["fact.adjudicate"] == ("local", "local")


@pytest.mark.parametrize("spec", ["anthropic:claude-sonnet-4-6", "xai:grok-4.3", "xai:"])
def test_a_removed_cloud_provider_pinned_in_the_env_is_dropped_not_fatal(spec: str) -> None:
    """The cloud providers are gone, and a box whose `.env` still pins one must come back
    from Ops -> Update booting: the owner has no terminal to edit /opt/jbrain2/.env."""
    tasks = resolve_tasks({"correction_note.extract": spec, "vision.ocr": "local:llava"})
    assert tasks["correction_note.extract"] == ("local", "local")
    assert tasks["vision.ocr"] == ("local", "llava")


def test_local_provider_is_routable() -> None:
    tasks = resolve_tasks({"vision.ocr": "local:llava"})
    assert tasks["vision.ocr"] == ("local", "llava")


def test_unknown_task_in_overrides_raises() -> None:
    with pytest.raises(LlmError, match="unknown LLM task"):
        resolve_tasks({"note.extrct": "local:test-model"})


def test_a_retired_task_pinned_in_the_env_is_dropped_not_fatal() -> None:
    """The owner's deployed `.env` pins `note.extract` at a local model
    (docs/runbooks/STRIX_HALO_SETUP.md). R4 deleted the task; `build_router` runs in
    both the API lifespan and the worker, so raising on that pin would bring the box
    back from Ops -> Update dead, with no terminal to edit /opt/jbrain2/.env."""
    tasks = resolve_tasks(
        {"note.extract": "local:gpt-oss-120b", "integrate.note": "local:gpt-oss-120b"}
    )
    assert set(tasks) == EXPECTED_TASKS  # dropped, and nothing else moved
    assert tasks["fact.adjudicate"] == ("local", "local")


def test_a_retired_task_is_dropped_before_its_spec_is_validated() -> None:
    """A pin left behind by a deleted task must not be held to today's provider list
    either — the point is that nothing about the stale entry can stop a boot."""
    assert set(resolve_tasks({"integrate.note": "nonsense"})) == EXPECTED_TASKS


def test_unknown_provider_raises() -> None:
    with pytest.raises(LlmError, match="unknown LLM provider"):
        resolve_tasks({"correction_note.extract": "openai:gpt-4o"})


def test_malformed_spec_raises() -> None:
    with pytest.raises(LlmError, match="malformed"):
        resolve_tasks({"correction_note.extract": "test-model"})
    with pytest.raises(LlmError, match="malformed"):
        resolve_tasks({"correction_note.extract": "local:"})


def test_settings_parse_llm_tasks_env_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JBRAIN_LLM_TASKS", '{"correction_note.extract": "local:gpt-oss-120b"}')
    settings = Settings()
    assert settings.llm_tasks == {"correction_note.extract": "local:gpt-oss-120b"}
    assert resolve_tasks(settings.llm_tasks)["correction_note.extract"] == (
        "local",
        "gpt-oss-120b",
    )


def test_settings_default_local_llm_url() -> None:
    assert Settings().local_llm_url == "http://localhost:11434/v1"

import json

from jbrain.agent.runaway_args import TaskListWatch
from jbrain.llm import ToolCallChunk


def _feed(name: str, args: object, slice_chars: int = 40) -> bool:
    watch = TaskListWatch()
    text = json.dumps(args)
    hit = False
    for i in range(0, len(text), slice_chars):
        hit = watch.feed(
            ToolCallChunk(index=0, name=name if i == 0 else "", text=text[i : i + slice_chars])
        )
    return hit


def test_empty_subtasks_counting_up_are_a_runaway() -> None:
    """The owner's plan, 2026-12-16: empty sub-tasks t1.19, t1.20, t1.21, ..."""
    padding = [{"title": "", "id": f"t1.{n}", "status": "todo", "result": ""} for n in range(30)]
    assert _feed("plan", {"tasks": [{"id": "t1", "title": "a", "subtasks": padding}]})


def test_titled_tasks_that_differ_only_in_a_number_are_a_runaway() -> None:
    tasks = [{"id": f"t{n}", "title": f"Photo {n}", "status": "todo"} for n in range(10, 99)]
    assert _feed("update_task", {"add_subtasks": tasks})


def test_a_real_plan_passes() -> None:
    tasks: list[dict[str, object]] = [
        {"id": f"t{n}", "title": title, "status": "todo"}
        for n, title in enumerate(
            [
                "Get the three photos and the title text",
                "Write the title card",
                "Lay out the photos with crossfades",
                "Add the fade to black",
                "Render the 30-second cut",
                "Check the timing",
            ]
            * 3
        )
    ]
    tasks[0]["subtasks"] = [{"id": "t0.1", "title": "Photo 1"}, {"id": "t0.2", "title": "Photo 2"}]
    assert not _feed("plan", {"title": "30-second video", "tasks": tasks})


def test_other_tools_may_repeat_with_changing_numbers() -> None:
    """An SVG's shapes differ only in their coordinates on purpose."""
    shapes = "".join(f'<rect x="{n}" y="{n}" width="10" height="10"/>' for n in range(10, 99))
    assert not _feed("canvas", {"html": shapes})


def test_one_empty_title_is_left_to_the_tool() -> None:
    assert not _feed("plan", {"tasks": [{"id": "t1", "title": ""}, {"id": "t2", "title": "b"}]})


def test_a_note_holding_a_table_of_figures_is_not_a_runaway() -> None:
    """An `update_task` note (T1 folded task_note in) is what a task found; a table of figures
    repeats once its digits are masked, and dropping it would lose the finding."""
    rows = "\n".join(f"| 2026-0{m % 9 + 1}-1{m % 9} | {m * 17} | {m * 3}.{m} |" for m in range(200))
    assert not _feed("update_task", {"task_id": "t1", "note": rows})

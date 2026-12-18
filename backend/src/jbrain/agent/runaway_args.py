"""Spot a task-list tool call whose arguments have run away into numbered padding.

The router's argument watch (`llm/repetition.py`) stops a call whose arguments became one block
repeated character for character. A local model writing a plan once kept appending empty
sub-tasks, `{"title": "", "id": "t1.19", ...}`, then `t1.20`, `t1.21` (owner, 2026-12-16): the
counter in each block defeats an exact match, so the call ran on until the owner gave up. The
router can't mask digits for every tool, since an SVG's shapes or a data table differ only in
their numbers on purpose; a task list never does, so only the task-list tools get this watch.
"""

from __future__ import annotations

import re
from typing import Final

from jbrain.llm import ToolCallChunk
from jbrain.llm.repetition import periodic

# The tools whose arguments are a task list, where neither empty titles nor blocks that
# differ only in their numbers are ever real work.
TASK_LIST_TOOLS: Final = frozenset({"plan", "update_task"})
# Empty titles before the call is called a runaway. One is a slip the tool refuses on its own;
# a few in a row is the padding loop.
MAX_EMPTY_TITLES: Final = 3
# Digit-masked tail that must be one block repeated: about thirty short tasks' worth, more
# than any plan of distinct work repeats.
WINDOW_CHARS: Final = 2_000
CHECK_EVERY: Final = 250

_EMPTY_TITLE = re.compile(r'"title"\s*:\s*""')
_DIGIT = re.compile(r"[0-9]")
_NOTE = re.compile(r'"note"\s*:')


class TaskListWatch:
    """Feed it a round's tool-call chunks; `runaway` turns True once a task-list call's
    arguments are padding. Other tools' arguments pass untouched."""

    def __init__(self) -> None:
        self._index: int | None = None
        self._name = ""
        self._args = ""
        self._since = 0
        self.runaway = False

    def feed(self, chunk: ToolCallChunk) -> bool:
        if self.runaway:
            return True
        if chunk.index != self._index:
            self._index, self._name, self._args, self._since = chunk.index, "", "", 0
        # Only a call's first chunk is sure to carry its name.
        self._name = chunk.name or self._name
        if self._name not in TASK_LIST_TOOLS or not chunk.text:
            return False
        self._args += chunk.text
        self._since += len(chunk.text)
        if self._since >= CHECK_EVERY:
            self._since = 0
            masked = _DIGIT.sub("0", self._args[-(WINDOW_CHARS * 2) :])
            # An `update_task` note is prose a task found (T1 folded task_note in), and a
            # table of figures in one repeats once its digits are masked: only titles count.
            noted = self._name == "update_task" and _NOTE.search(self._args) is not None
            self.runaway = len(_EMPTY_TITLE.findall(self._args)) >= MAX_EMPTY_TITLES or (
                not noted and len(masked) > WINDOW_CHARS and periodic(masked, WINDOW_CHARS)
            )
        return self.runaway

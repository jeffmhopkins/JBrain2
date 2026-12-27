"""Load an LLM prompt from a co-located `.prompt` file (YAML frontmatter + body).

A prompt is ONE artifact: its prose, the output JSON schema it expects, the
capability tier it needs (model strength — never a concrete model id), a token
budget, and a `version` stamped onto every record the prompt produces. Bumping
the version makes a corpus re-run a budgeted migration instead of silent drift
(docs/reference/ANALYSIS.md "Reprocessing"), so the version travels WITH the prose.

The body is a template with `{{ name }}` variables. A deliberately tiny
renderer (not Jinja) substitutes only those tokens and leaves every other brace
alone, so the literal `{` of a JSON example in the prose is never mistaken for a
variable. Validation runs at load time: a missing field, an unknown tier, or an
undeclared template variable fails startup, never a live call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jbrain import fastyaml
from jbrain.llm.types import Sampling

# Capability tiers a prompt may request; jbrain.llm.router maps each to a
# concrete provider:model, so a prompt file never names a model.
STRENGTHS = frozenset({"high", "low", "vision", "embedding"})

_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)
_VAR = re.compile(r"\{\{\s*(\w+)\s*\}\}")


class PromptError(ValueError):
    """A prompt file is missing, malformed, references an unknown tier, or uses
    an undeclared template variable — raised at load time so a bad prompt fails
    fast at startup, never mid-call."""


@dataclass(frozen=True)
class PromptFile:
    name: str
    version: str
    strength: str
    body: str
    description: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    # Per-task sampling override (the `config: sampling:` block), or None to run at the
    # resolved model's recommended defaults. Merged OVER those defaults by the router, so a
    # prompt pins only the knobs it wants to deviate (e.g. vision.ocr → near-greedy). Parsed
    # and validated at load time so a bad key/value fails at startup, never mid-call.
    sampling: Sampling | None = None
    inputs: tuple[str, ...] = ()
    output_format: str | None = None
    output_schema: dict[str, Any] | None = None
    domain_guidance: dict[str, str] = field(default_factory=dict)
    # Loop 4 governance flag (Loop 4 was removed; see docs/reference/ASSISTANT.md): opt-in, default
    # False — only an explicitly-marked prompt is eligible for prompt/tool self-edit,
    # and even then the SELF_EDIT_LOCKED deny-set wins (non-neg #12). Not part of the
    # prompt's behavior, so it never enters the version-bump content digest.
    self_editable: bool = False

    def render(self, **variables: Any) -> str:
        """The body with every declared `{{ var }}` substituted. Every input the
        file declares must be supplied (StrictUndefined semantics) — a missing
        value is an error, never a silently blank prompt."""
        missing = [name for name in self.inputs if name not in variables]
        if missing:
            raise PromptError(f"{self.name}: missing template vars {missing}")
        return _VAR.sub(lambda m: str(variables[m.group(1)]), self.body)


def _optional_properties(schema: Any, where: str = "") -> list[str]:
    """Every object property the schema leaves out of its `required`, by JSON path."""
    found: list[str] = []
    if isinstance(schema, dict):
        props = schema.get("properties")
        if isinstance(props, dict):
            required = set(schema.get("required") or [])
            found += [f"{where}/{name}" for name in props if name not in required]
        for key, sub in schema.items():
            found += _optional_properties(sub, f"{where}/{key}")
    elif isinstance(schema, list):
        for i, sub in enumerate(schema):
            found += _optional_properties(sub, f"{where}[{i}]")
    return found


def load_prompt(path: Path) -> PromptFile:
    """Parse and validate a `.prompt` file. Fails (PromptError) on a malformed
    frontmatter, a missing required field, an unknown strength tier, or a body
    variable the frontmatter never declared."""
    raw = path.read_text(encoding="utf-8")
    match = _FRONTMATTER.match(raw)
    if match is None:
        raise PromptError(f"{path}: missing '---' YAML frontmatter block")
    meta = fastyaml.safe_load(match.group(1)) or {}
    # The single trailing newline is file hygiene (every editor adds one), not
    # part of the prompt; a prompt that truly needs a final blank line adds two.
    body = match.group(2)
    if body.endswith("\n"):
        body = body[:-1]
    if not isinstance(meta, dict):
        raise PromptError(f"{path}: frontmatter is not a mapping")

    for required in ("name", "version", "strength"):
        if not meta.get(required):
            raise PromptError(f"{path}: frontmatter missing required field {required!r}")
    strength = str(meta["strength"])
    if strength not in STRENGTHS:
        raise PromptError(
            f"{path}: unknown strength {strength!r}; expected one of {sorted(STRENGTHS)}"
        )

    inputs = tuple(meta.get("input") or ())
    used = {m.group(1) for m in _VAR.finditer(body)}
    undeclared = used - set(inputs)
    if undeclared:
        raise PromptError(f"{path}: body uses undeclared template vars {sorted(undeclared)}")

    output = meta.get("output") or {}
    schema = output.get("schema")
    if schema is not None and not isinstance(schema, dict):
        raise PromptError(f"{path}: output.schema must be a mapping (JSON Schema)")
    if schema is not None:
        optional = _optional_properties(schema)
        if optional:
            raise PromptError(
                f"{path}: output.schema leaves {optional} out of `required`; the schema is sent"
                " strict, which the local engine refuses (HTTP 400) unless every property is"
                " required. Make a field that may be absent nullable instead."
            )

    config = dict(meta.get("config") or {})
    raw_sampling = config.get("sampling")
    sampling: Sampling | None = None
    if raw_sampling is not None:
        if not isinstance(raw_sampling, dict):
            raise PromptError(f"{path}: config.sampling must be a mapping")
        try:
            sampling = Sampling.from_mapping(raw_sampling)
        except ValueError as exc:
            raise PromptError(f"{path}: {exc}") from exc

    return PromptFile(
        name=str(meta["name"]),
        version=str(meta["version"]),
        strength=strength,
        body=body,
        description=str(meta.get("description", "")),
        config=config,
        sampling=sampling,
        inputs=inputs,
        output_format=output.get("format"),
        output_schema=schema,
        domain_guidance=dict(meta.get("domain_guidance") or {}),
        self_editable=bool(meta.get("self_editable", False)),
    )

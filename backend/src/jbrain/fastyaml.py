"""`yaml.safe_load` on libyaml's C parser, for the files the app reads at every start.

The pure-Python parser spent over half of an app's start-up on the `.tool` sidecars alone, and
the API tests start an app each. Same safe constructor and the same errors (`yaml.YAMLError`);
a build of PyYAML without libyaml falls back to the Python parser.
"""

from typing import Any

import yaml

_LOADER: Any = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load(text: str) -> Any:
    return yaml.load(text, Loader=_LOADER)  # noqa: S506 - a SafeLoader either way

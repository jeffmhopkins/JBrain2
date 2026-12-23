"""Keeps credentials out of uvicorn's request log.

The calendar feed's token has to ride its URL, because a calendar app can't sign in
(`api/feed.py`), and uvicorn logs each request's whole path. Container logs are readable
from the debug console, and the feed's link goes on working long after a debug token ends.
"""

import logging
import re

_SECRET_PARAM = re.compile(
    r"(?i)([?&][^=&?\s]*(?:token|ticket|secret|password|api_?key)=)[^&\s\"]+"
)
# Requests, and the websocket handshakes uvicorn logs through its other logger.
_LOGGERS = ("uvicorn.access", "uvicorn.error")


class HideSecretParams(logging.Filter):
    """Blanks secret query values in a record's arguments. Rewrites the record itself, so
    every handler downstream sees the clean one; never drops a line."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _SECRET_PARAM.sub(r"\1[hidden]", a) if isinstance(a, str) else a
                for a in record.args
            )
        return True


def hide_secret_params() -> None:
    """Install the filter once. uvicorn sets its logging up before it imports the app."""
    for name in _LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, HideSecretParams) for f in logger.filters):
            logger.addFilter(HideSecretParams())

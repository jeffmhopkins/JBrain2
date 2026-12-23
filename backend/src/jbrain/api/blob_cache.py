"""Cache headers for a stored blob served to the owner's PWA (docs/plans/MEDIA_CACHE_PLAN.md C1).

Starlette's FileResponse never answers a conditional request with a 304, so without these a
revalidating phone downloads the whole file again. The ETag is the blob's sha, not
Starlette's mtime hash, so the same bytes keep one tag across a restore or a moved blob root.
"""

from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse, Response

# For a URL whose id names one set of bytes forever. `private` keeps owner-only bytes out of
# any shared cache between the phone and the box.
IMMUTABLE = "private, max-age=31536000, immutable"
# For a URL whose bytes can change under the same id (a new cover, a re-encoded video): the
# phone keeps its copy and asks once per open, and the 304 costs no body.
REVALIDATE = "private, no-cache"


def _matches(if_none_match: str, etag: str) -> bool:
    if if_none_match.strip() == "*":
        return True
    # A weak validator compares equal to the strong one for a GET (RFC 9110 §13.1.2).
    return any(t.strip().removeprefix("W/") == etag for t in if_none_match.split(","))


def blob_file(
    request: Request,
    path: Path,
    sha: str,
    *,
    media_type: str,
    immutable: bool,
    filename: str | None = None,
) -> Response:
    etag = f'"{sha[:32]}"'
    headers = {
        "X-Content-Type-Options": "nosniff",
        "ETag": etag,
        "Cache-Control": IMMUTABLE if immutable else REVALIDATE,
    }
    if _matches(request.headers.get("if-none-match", ""), etag):
        return Response(status_code=304, headers=headers)
    return FileResponse(path, media_type=media_type, filename=filename, headers=headers)

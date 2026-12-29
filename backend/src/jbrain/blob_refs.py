"""Every place in this repo that stores a blob digest — the list a delete must consult.

There is ONE content-addressed store on the box (`jbrain.storage`), and it holds
everything: note attachments, chat attachments, generated images, tool artifacts,
jlaunch build outputs, entity portraits, and now SDR recordings. Identical bytes are
ONE file with one digest, so "whose file is this" is never answerable from the row you
happen to be holding — it is answerable only by asking every table.

**Why this module exists.** `SDR_RECORDING_PLAN.md` §7 argued that no other table could
share a recording's blob "by accident", and checked only `app.sdr_recordings` before
unlinking. That is false today, not hypothetically: the PWA offers Download (.mp3),
`agent/attachments.py` allow-lists `audio/mpeg` so the owner can attach audio to a chat,
and `api/chat_attachments.py` stores it with `blobs.put(data)`. Download a recording,
attach it, delete the recording — identical bytes, identical digest, one file, and the
attachment's download 500s. The same holds for a portrait, an image, a note attachment.

**What happens if you add a blob-holding table and do not add it here.** Nothing, until
something deletes a blob — and then that feature's files start disappearing under it,
silently, with a 200 on the delete that caused it and a 500 on the read that finds out.
So: a migration that adds a column holding a `blobs.put(...)` digest adds a row to
`BLOB_REFERENCES` in the same PR.

This paragraph used to end "there is no test that can catch the omission from the other
side, because the omission is an absence", and that was wrong twice over. It was wrong in
fact — `app.jpanel_message.blob_sha256` arrived with migration 0208 and sat unregistered,
so a digest shared with a chat attachment would have unlinked a four-year-old's voice
message — and it was wrong in principle: an absence is catchable from THIS side, by asking
the schema which columns look like digests and requiring each to be registered or named as
something else. `test_sdr_recordings_rls.py` does exactly that now, alongside running every
clause against the real schema; `test_blob_refs.py` guards the shape of the list. So a
table added and forgotten, or one renamed out from under this, fails CI rather than the
owner's disk.

**This is a guard, not a refcount.** The right fix is for the store itself to count
references, so that no caller can forget; that is a bigger change than a bug fix and is
noted as such. Until then, every `blobs.delete(...)` in the repo must run through
`blob_referenced` first — this module is the whole of that contract.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from jbrain.storage import BlobStore

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class BlobRef:
    """One table that stores blob digests, and the SQL that matches one.

    `where` is a predicate over the table's own columns binding `:sha`, rather than a
    bare column name, because a table may hold digests in more than one column and some
    hold them inside jsonb (see `_frames`).
    """

    table: str
    where: str
    #: Whose file it is, for the log line when a delete is refused. The owner never sees
    #: this; the next person reading the box's logs does.
    holds: str


def _frames(column: str, *paths: str) -> str:
    """Match a digest inside a `[{t_ms, caption, thumb_id}, ...]` frame list.

    A video's frame thumbnails are ordinary blobs whose ONLY reference is a `thumb_id`
    inside a cached analysis, so a delete that looked only at columns would empty a
    chat's filmstrip. `jsonb_path_exists` with a bound variable rather than string-built
    json: the digest arrives as a parameter either way, and this keeps it one.
    """
    return " OR ".join(
        f"jsonb_path_exists({column},"
        f" '{path} ? (@ == $sha)',"
        " jsonb_build_object('sha', CAST(:sha AS text)))"
        for path in paths
    )


#: Every blob-digest column in the schema, enumerated from `information_schema` rather
#: than from memory. Deliberately NOT included, because they are hashes of something
#: other than a stored blob: `app.note_conversations.note_body_sha` (a note's text),
#: `app.research_reports.question_hash` (a dedup key), `app.deploy_history.git_sha`.
BLOB_REFERENCES: tuple[BlobRef, ...] = (
    BlobRef("app.sdr_recordings", "blob_sha256 = :sha", "a radio recording"),
    BlobRef("app.attachments", "sha256 = :sha", "a note attachment"),
    BlobRef(
        "app.turn_attachments",
        f"sha256 = :sha OR {_frames('analysis', '$.frames[*].thumb_id')}",
        "a chat attachment",
    ),
    BlobRef("app.turn_tool_artifacts", "sha256 = :sha", "a saved tool artifact"),
    BlobRef("app.kept_artifacts", "sha256 = :sha", "a kept file from a deleted chat"),
    BlobRef("app.task_attachments", "sha256 = :sha", "a file attached to a task"),
    BlobRef(
        "app.attachment_extracts",
        _frames("analysis", "$.frames[*].thumb_id"),
        "a video frame thumbnail",
    ),
    BlobRef(
        "app.external_sources",
        _frames("frames", "$[*].thumb_id"),
        "a research video's frame thumbnail",
    ),
    BlobRef(
        "app.media_analysis_results",
        _frames("result", "$.frames[*].thumb_id"),
        "a cached media analysis' frame thumbnail",
    ),
    BlobRef(
        "app.generated_images",
        "blob_sha256 = :sha OR source_sha256 = :sha",
        "a generated image (or the source it was edited from)",
    ),
    BlobRef(
        "app.generated_music",
        "blob_sha256 = :sha OR cover_sha256 = :sha",
        "a track from the Music launcher (or its cover art)",
    ),
    BlobRef(
        "app.generated_videos",
        "blob_sha256 = :sha OR source_sha256 = :sha OR poster_sha256 = :sha OR html_sha256 = :sha",
        "a rendered video (or its full-quality original, its poster, or its page)",
    ),
    BlobRef("app.video_drafts", "html_sha256 = :sha", "a draft video page"),
    BlobRef("app.door_talks", "audio_sha256 = :sha", "a door conversation's recording"),
    # A chat's pictures, clips, track and narration are referenced ONLY inside this
    # manifest: a delete that looked at columns alone would pull them out from under a
    # draft, and a full-quality re-render of a draft would lose its pictures.
    BlobRef(
        "app.video_assets",
        " OR ".join(
            _frames("manifest", path)
            for path in (
                "$.pictures[*].sha256",
                "$.clips[*].sha256",
                "$.track.sha256",
                "$.track.audio_data_sha256",
                "$.more_tracks[*].sha256",
                "$.more_tracks[*].audio_data_sha256",
                "$.narration[*].sha256",
            )
        ),
        "a video's picture, clip, track (or a song after it), narration or audio data",
    ),
    # The pictures and clips a jerv turn's tool results showed the model, named only inside the
    # turn's replay record so the next turn can show them again (agent/history_replay.py).
    BlobRef(
        "app.agent_turns",
        _frames("wire", "$.images.*[*].sha", "$.videos.*[*].sha"),
        "a picture or clip a chat's tool showed the model",
    ),
    BlobRef("app.jlaunch_runs", "artifact_sha256 = :sha", "a jlaunch build artifact"),
    # MISSED WHEN 0208 ADDED IT, which is precisely the failure this module's header
    # describes: the migration that adds a blob column must add the row in the same PR, and
    # this one did not. Nothing had gone wrong yet because nothing had deleted a digest these
    # rows share — but the path was open. The owner downloads a voice message from the PWA,
    # attaches it to a chat, deletes the attachment: identical bytes, identical digest, one
    # file, and a four-year-old's message to her sister stops playing with a 500 that names
    # nothing. Unplayed messages are kept indefinitely by design; they must also be kept
    # ACTUALLY, not just as a row pointing at a file something else unlinked.
    BlobRef("app.jpanel_message", "blob_sha256 = :sha", "a voice message between the twins"),
    BlobRef("app.entities", "image_sha = :sha", "an entity's portrait"),
    BlobRef("app.panel_debug_request", "png_sha256 = :sha", "a panel debug screenshot (decoded)"),
    BlobRef(
        "app.panel_notice",
        "image_sha256 = :sha OR audio_sha256 = :sha",
        "a desk-panel notice's picture or sound, as the panel takes it",
    ),
    BlobRef("app.cast_notice", "frame_sha256 = :sha", "a notice's frame, as the TVs were cast it"),
    BlobRef("app.wiki_articles", "image_sha = :sha", "a wiki article's portrait"),
    BlobRef("app.jshare_items", "blob_sha256 = :sha", "a JShare item"),
    # The card scan (CARD_VALUES_PLAN W3): the video or photos a stack was scanned from, and
    # each card's flattened crop and the picture it was read from.
    BlobRef("app.card_stacks", ":sha = ANY(source_sha256s)", "the clip or photos of a card scan"),
    BlobRef(
        "app.card_stack_cards",
        "(crop_sha256 = :sha OR source_sha256 = :sha)",
        "a scanned card's picture, or the one it was read from",
    ),
    BlobRef("app.card_uploads", "sha256 = :sha", "a card upload not yet in a stack"),
    # A library widget holds its own copies of its files and picture, named only here, so the
    # chat it was saved from can be deleted without taking them.
    BlobRef(
        "app.widget_library",
        f"preview_sha256 = :sha OR {_frames('files', '$[*].sha256')}",
        "a library widget's file or picture",
    ),
)


async def blob_referenced(
    session: AsyncSession,
    sha256: str,
    *,
    except_row: tuple[str, str | None] | None = None,
) -> bool:
    """Whether ANY table still stores this digest — ask before you unlink.

    `except_row` is `(table, id)`: the one row whose reference does not count, because it
    is the row being repointed or was just deleted. A None id excepts nothing, so callers
    need no branch.

    **Runs on the session it is given, and therefore under that session's scope.** It
    must be a context that can see every domain — an `OwnerDep` context is exactly that
    (`app.has_domain_scope` is true for an owner who is not `owner_scoped`). A narrowed
    scope would hide a health-domain attachment and report its file free to delete, so
    the callers are owner-only routes and this stays where the reader can see it.

    **Fails closed.** A check that could not run is not permission to unlink: this
    answers True and the blob is kept. A leaked blob costs disk; a wrong False costs
    somebody's file.
    """
    clauses: list[str] = []
    params: dict[str, str] = {"sha": sha256}
    for i, ref in enumerate(BLOB_REFERENCES):
        where = f"({ref.where})"
        if except_row is not None and except_row[0] == ref.table and except_row[1]:
            params[f"skip{i}"] = except_row[1]
            where = f"{where} AND id <> CAST(:skip{i} AS uuid)"
        clauses.append(f"EXISTS (SELECT 1 FROM {ref.table} WHERE {where})")
    # One statement, not one per table: a failure part-way through a sequence of queries
    # aborts the transaction and leaves the rest unasked, which is the shape that answers
    # "nothing points at it" for the wrong reason.
    sql = "SELECT " + " OR ".join(clauses)
    try:
        return bool((await session.execute(text(sql), params)).scalar_one())
    except Exception as exc:  # noqa: BLE001 — see "fails closed" above
        log.warning("blob_refs.check_failed", error=repr(exc), sha=sha256[:12])
        return True


async def lock_blobs(session: AsyncSession, shas: Iterable[str | None]) -> list[str]:
    """Hold each digest's blob lock until `session`'s transaction ends; the digests, distinct.

    The check in `blob_referenced` and the unlink after it are two steps, and so are a
    writer's `put` and the row that records the digest. Without a lock between them a
    delete can see "unreferenced" in the gap after a writer stored identical bytes and
    before it committed the row, and unlink the writer's file. So both sides take this
    lock: a freer around check-plus-unlink (`free_unreferenced`), a writer from the row's
    write through its commit, re-checking under it that its file is still there. Sorted,
    so two sessions locking overlapping sets cannot deadlock.

    Taken today by a video's delete, a render's finish and JShare's `find_or_add`. JShare's
    own upload and item delete do not take it yet, so a byte-identical file shared through
    them can still race those three; it costs a missing file only on an exact collision.
    """
    held = sorted({s for s in shas if s is not None})
    for sha in held:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"blob:{sha}"},
        )
    return held


async def free_unreferenced(
    session: AsyncSession, blobs: BlobStore, shas: Iterable[str | None]
) -> list[str]:
    """Unlink each of these blobs that nothing references, under its blob lock; the digests
    unlinked. The session's scope must see every domain, as `blob_referenced` says."""
    freed: list[str] = []
    for sha in await lock_blobs(session, shas):
        if not await blob_referenced(session, sha):
            await blobs.delete(sha)
            freed.append(sha)
    return freed

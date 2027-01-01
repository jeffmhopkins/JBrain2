"""The RPG's character roster and portraits (`docs/plans/SCIFI_RPG_PLAN.md` §3a, §11 row A).

- `router` — the owner (`OwnerDep`), under `/api/rpg`: the intake, where Jerv turns the owner's
  description into a build; list, read, make, edit and delete roster characters; export one
  as a JSON backup or a Markdown sheet, and import a backup as a new character; upload and
  serve a character's portrait; and upload and serve a persona's, for the personas that play
  seats and the GM's chair.
- `router` also paints a character's portrait with the box's image model (FLUX.2 [klein], the
  shared render core: square, 512 px, beside the language model or refused, never evicting it),
  and edits one by the owner's words with klein's edit model. Both answer a preview and store
  nothing; the PWA keeps a preview with the ordinary upload.
- `debug_router` — a debug token: reads, exports and imports the roster and runs the intake
  under `/api/debug/rpg`, so the intake prompt can be tuned and a headless game set up from a
  debug session (owner rule 10).

A character outlives its games, but while a game that is not done seats it, the game holds its
sheet and writes it back at the end: an edit or delete now returns 409. Portraits are served
only to the owner; a seat link's guest reaches its own seat's in R5, through its own route.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable
from datetime import UTC, datetime
from functools import cache
from typing import Annotated, Any, cast

from fastapi import APIRouter, Form, HTTPException, Path, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StrictInt

from jbrain import model_calls
from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.db.session import SessionContext
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.render import ModelNotInstalledError, NoRoomError, RenderValidationError
from jbrain.llm.errors import LlmError
from jbrain.rpg import export
from jbrain.rpg.engine import RuleError
from jbrain.rpg.intake import (
    TEXT_MAX,
    Conversant,
    IntakeError,
    SqlIntakes,
    accept,
    check_build,
    edit_character,
    take_turn,
)
from jbrain.rpg.personas import at_table
from jbrain.rpg.portrait import MAX_UPLOAD_BYTES, PERSONA_KEY, PortraitError, make_portrait
from jbrain.rpg.setting import Setting, load_settings
from jbrain.rpg.store import CharacterRow, SqlRpg, StoreError
from jbrain.rpg.traveller.careers import rules_from_rules_pack
from jbrain.rpg.traveller.creation import public
from jbrain.rpg.traveller.creation import view as creation_view
from jbrain.rpg.traveller.pack import RulesLibrary
from jbrain.settings_store import SqlSettingsStore
from jbrain.storage import BlobStore

router = APIRouter(prefix="/rpg", tags=["rpg"])
debug_router = APIRouter(prefix="/debug/rpg")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
_DIGEST = re.compile(r"[0-9a-f]{64}")
PAINT_PROMPT_MAX = 600
# One house look for painted faces, so a crew painted on different days sits together.
PAINT_STYLE = (
    "Painterly science-fiction illustration, soft rim light, muted colors, plain dark"
    " background, face centered and in focus."
)
# A versioned URL never changes its bytes, so the phone may keep it; a new upload is a new URL.
_CACHE = "private, max-age=31536000, immutable"

CharacterId = Annotated[int, Path(ge=1, le=2**63 - 1)]
PersonaName = Annotated[str, Path(min_length=1, max_length=64)]


@cache
def settings() -> dict[str, Setting]:
    return load_settings()


class CharacterOut(BaseModel):
    id: int
    name: str
    setting: str | None
    ruleset: str
    sheet: dict[str, Any]
    story: dict[str, Any]
    portrait_url: str | None
    updated_at: datetime


class BuildIn(BaseModel):
    """A build as the owner types it, outside the intake."""

    setting: str = Field(max_length=64)
    name: str = Field(max_length=200)
    playbook: str = Field(max_length=64)
    actions: dict[str, StrictInt] = Field(max_length=12)
    ability: str = Field(max_length=120)
    story: dict[str, str] = Field(default_factory=dict, max_length=8)


class EditIn(BaseModel):
    """`sheet` takes any of name, playbook, actions and ability; `story` any story field, an
    empty one clearing it."""

    sheet: dict[str, Any] | None = Field(default=None, max_length=4)
    story: dict[str, str] | None = Field(default=None, max_length=8)


class IntakeStartIn(BaseModel):
    setting: str = Field(max_length=64)
    text: str = Field(max_length=TEXT_MAX)


class IntakeIn(BaseModel):
    """`{text}` to go on talking, or `{accept: true, edits?}` to save the proposal."""

    text: str | None = Field(default=None, max_length=TEXT_MAX)
    accept: bool = False
    edits: dict[str, Any] | None = Field(default=None, max_length=12)


class IntakeOut(BaseModel):
    intake_id: int
    reply: str
    proposal: dict[str, Any] | None


class PortraitOut(BaseModel):
    portrait_url: str


class PaintIn(BaseModel):
    # Empty means "from the character's own appearance" (story.look).
    prompt: str = Field(default="", max_length=PAINT_PROMPT_MAX)


def _rpg(request: Request) -> SqlRpg:
    store = getattr(request.app.state, "rpg", None)
    if store is None:
        raise HTTPException(503, "The RPG isn't available on this box.")
    return cast(SqlRpg, store)


def _portraits(request: Request) -> BlobStore:
    blobs = getattr(request.app.state, "rpg_portraits", None)
    if blobs is None:
        raise HTTPException(503, "The RPG isn't available on this box.")
    return cast(BlobStore, blobs)


def _intakes(request: Request) -> SqlIntakes:
    store = getattr(request.app.state, "rpg_intakes", None)
    if store is None:
        raise HTTPException(503, "The RPG isn't available on this box.")
    return cast(SqlIntakes, store)


def _llm(request: Request) -> Conversant:
    return cast(Conversant, request.app.state.llm_router)


def _settings_store(request: Request) -> SqlSettingsStore:
    return cast(SqlSettingsStore, request.app.state.settings_store)


def _owner(owner: Any) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


def _setting(name: str | None) -> Setting | None:
    return settings().get(name) if name else None


def portrait_url(character: CharacterRow) -> str | None:
    key = character.portrait_key
    if not key or not _DIGEST.fullmatch(key):
        return None
    return f"/api/rpg/characters/{character.id}/portrait?v={key[:12]}"


def _out(character: CharacterRow) -> CharacterOut:
    setting = character.sheet.get("setting")
    return CharacterOut(
        id=character.id,
        name=character.name,
        setting=setting if isinstance(setting, str) else None,
        ruleset=character.ruleset,
        # A Traveller in the making holds the boards that hide the owner's next dice.
        sheet=public(character.sheet) if character.ruleset == "traveller" else character.sheet,
        story=character.story,
        portrait_url=portrait_url(character),
        updated_at=character.updated_at,
    )


def character_out(character: CharacterRow) -> CharacterOut:
    return _out(character)


async def _found(request: Request, ctx: SessionContext, number: int) -> CharacterRow:
    character = await _rpg(request).character(ctx, number)
    if character is None:
        raise HTTPException(404, "no such character")
    return character


async def _not_seated(request: Request, ctx: SessionContext, number: int) -> None:
    if await _rpg(request).character_seated(ctx, number):
        raise HTTPException(409, "That character is in a game that is still going.")


async def _persona_portraits(request: Request, ctx: SessionContext) -> dict[str, str]:
    raw = await _settings_store(request).get(ctx, PERSONA_KEY, {})
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}


async def _release(request: Request, ctx: SessionContext, key: str | None) -> None:
    """Delete a portrait nobody shows any more. Blobs are content-addressed, so the same
    picture on two characters is one file, and it stays while either still uses it."""
    if not key or not _DIGEST.fullmatch(key):
        return
    if await _rpg(request).portrait_in_use(ctx, key):
        return
    if key in (await _persona_portraits(request, ctx)).values():
        return
    await _portraits(request).delete(key)


async def release_portrait(request: Request, ctx: SessionContext, key: str | None) -> None:
    await _release(request, ctx, key)


async def _upload(request: Request, file: UploadFile) -> str:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        webp = await make_portrait(data)
    except PortraitError as exc:
        raise HTTPException(413 if len(data) > MAX_UPLOAD_BYTES else 415, str(exc)) from None
    return await _portraits(request).put(webp)


def _serve(request: Request, key: str | None) -> FileResponse:
    """Only the URL naming these very bytes may be kept for good: a stale page asking for an
    old version gets today's picture, and caching that under the old URL would show it again
    if the old picture were ever uploaded back."""
    if not key or not _DIGEST.fullmatch(key):
        raise HTTPException(404, "no portrait")
    path = _portraits(request).path_for(key)
    if not path.is_file():
        raise HTTPException(404, "no portrait")
    return FileResponse(
        path,
        media_type="image/webp",
        headers={
            "Cache-Control": _CACHE
            if request.query_params.get("v") == key[:12]
            else "private, no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ---------- the roster ----------


@router.get("/characters")
async def list_characters(request: Request, owner: OwnerDep) -> list[CharacterOut]:
    return [_out(c) for c in await _rpg(request).characters(_owner(owner))]


@router.post("/characters", status_code=201)
async def make_character(request: Request, owner: OwnerDep, body: BuildIn) -> CharacterOut:
    setting = _setting(body.setting)
    if setting is None:
        raise HTTPException(422, f"There is no setting called {body.setting!r}.")
    try:
        sheet, story = check_build(
            setting,
            {
                **body.story,
                "name": body.name,
                "playbook": body.playbook,
                "actions": body.actions,
                "ability": body.ability,
            },
        )
    except RuleError as exc:
        raise HTTPException(422, str(exc)) from None
    ctx = _owner(owner)
    number = await _rpg(request).add_character(ctx, sheet=sheet, story=story)
    return _out(await _found(request, ctx, number))


@router.get("/characters/{number}")
async def get_character(request: Request, owner: OwnerDep, number: CharacterId) -> CharacterOut:
    return _out(await _found(request, _owner(owner), number))


@router.put("/characters/{number}")
async def edit(
    request: Request, owner: OwnerDep, number: CharacterId, body: EditIn
) -> CharacterOut:
    ctx = _owner(owner)
    character = await _found(request, ctx, number)
    if character.ruleset != "fitd":
        # This edit checks a dice-pool build; a Traveller sheet changes through its own rules.
        raise HTTPException(409, "That character is edited through its own ruleset's screens.")
    await _not_seated(request, ctx, number)
    try:
        sheet, story = edit_character(
            _setting(character.sheet.get("setting")),
            character.sheet,
            character.story,
            build=body.sheet,
            new_story=body.story,
        )
        await _rpg(request).save_character(ctx, number, sheet=sheet, story=story)
    except (RuleError, StoreError) as exc:
        raise HTTPException(422, str(exc)) from None
    return _out(await _found(request, ctx, number))


@router.delete("/characters/{number}", status_code=204)
async def delete_character(request: Request, owner: OwnerDep, number: CharacterId) -> Response:
    ctx = _owner(owner)
    character = await _found(request, ctx, number)
    await _not_seated(request, ctx, number)
    # Its save points go with it by cascade, and may hold pictures it no longer shows.
    keys = {
        character.portrait_key,
        *(s.portrait_key for s in await _rpg(request).snapshots(ctx, number)),
    }
    await _rpg(request).delete_character(ctx, number)
    for key in keys:
        await _release(request, ctx, key)
    return Response(status_code=204)


# ---------- export and import (rpg/export.py) ----------


def _attachment(name: str) -> dict[str, str]:
    return {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}


async def _portrait_bytes(request: Request, key: str | None) -> bytes | None:
    if not key or not _DIGEST.fullmatch(key):
        return None
    try:
        return await _portraits(request).get(key)
    except (FileNotFoundError, OSError):
        # A backup without its picture is still the character; a lost file mustn't stop it.
        return None


async def _export_json(request: Request, ctx: SessionContext, number: int) -> JSONResponse:
    character = await _found(request, ctx, number)
    body = export.export_json(character, await _portrait_bytes(request, character.portrait_key))
    return JSONResponse(body, headers=_attachment(export.filename(character, "json")))


async def _export_md(request: Request, ctx: SessionContext, number: int) -> Response:
    character = await _found(request, ctx, number)
    return Response(
        export.markdown(character),
        media_type="text/markdown; charset=utf-8",
        headers=_attachment(export.filename(character, "md")),
    )


def _no_constant(name: str) -> Any:
    # Python's json reads NaN and Infinity, which no sheet holds and `int()` can't take.
    raise ValueError(f"{name} isn't a number a sheet holds")


async def _read_body(request: Request) -> Any:
    length = request.headers.get("content-length", "")
    too_big = f"An export is at most {export.IMPORT_MAX_BYTES // 1_000_000} MB."
    if length.isdigit() and int(length) > export.IMPORT_MAX_BYTES:
        raise HTTPException(413, too_big)
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > export.IMPORT_MAX_BYTES:
            raise HTTPException(413, too_big)
        chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks), parse_constant=_no_constant)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise HTTPException(422, "That file isn't JSON.") from None


async def _import(request: Request, ctx: SessionContext) -> CharacterOut:
    """A new character from an export. Every field is rebuilt by the code that made it, so a
    file edited by hand or from elsewhere either reads as a real character or is refused."""
    raw = await _read_body(request)
    try:
        ruleset, sheet, story, picture = export.read_export(raw)
        if ruleset == "traveller":
            library = cast(RulesLibrary | None, getattr(request.app.state, "rpg_rules", None))
            if library is None:
                raise HTTPException(503, "The RPG isn't available on this box.")
            pack_id = export.pack_of(sheet)
            pack = await library.get(ctx, pack_id)
            if pack is None:
                raise HTTPException(409, f"The rules pack {pack_id!r} isn't on this box.")
            try:
                rules = rules_from_rules_pack(pack)
            except RuleError as exc:
                raise HTTPException(409, f"The rules pack can't read characters: {exc}") from None
            sheet = export.traveller_sheet(sheet, rules)
            # The creation screen and the sheet read every record the lifepath kept, so a
            # file that would break either is refused here, not stored to fail every load.
            try:
                creation_view(sheet, rules, pack)
                export.markdown(
                    CharacterRow(0, "", sheet, {}, None, datetime.now(UTC), "traveller")
                )
            except Exception as exc:  # noqa: BLE001 — any failure is the file's, so a 422
                raise export.ImportError_(f"The lifepath doesn't read back: {exc!r}") from None
        else:
            sheet = export.fitd_sheet(sheet, settings().keys())
    except export.ImportError_ as exc:
        raise HTTPException(422, str(exc)) from None
    key = None
    if picture is not None:
        try:
            key = await _portraits(request).put(await make_portrait(picture))
        except PortraitError as exc:
            raise HTTPException(422, f"The portrait can't be read: {exc}") from None
    store = _rpg(request)
    try:
        number = await store.add_character(ctx, sheet=sheet, story=story, ruleset=ruleset)
        if key is not None:
            await store.save_character(ctx, number, portrait_key=key)
    except StoreError as exc:
        raise HTTPException(422, str(exc)) from None
    return _out(await _found(request, ctx, number))


@router.get("/characters/{number}/export")
async def export_character(request: Request, owner: OwnerDep, number: CharacterId) -> JSONResponse:
    return await _export_json(request, _owner(owner), number)


@router.get("/characters/{number}/export.md")
async def export_character_sheet(
    request: Request, owner: OwnerDep, number: CharacterId
) -> Response:
    return await _export_md(request, _owner(owner), number)


@router.post("/characters/import", status_code=201)
async def import_character(request: Request, owner: OwnerDep) -> CharacterOut:
    return await _import(request, _owner(owner))


# ---------- the intake ----------


async def _start_intake(request: Request, ctx: SessionContext, body: IntakeStartIn) -> IntakeOut:
    intakes = _intakes(request)
    setting = _setting(body.setting)
    if setting is None:
        raise HTTPException(422, f"There is no setting called {body.setting!r}.")
    try:
        turn = await take_turn(_llm(request), setting, [], None, body.text)
    except IntakeError as exc:
        raise HTTPException(422, str(exc)) from None
    except LlmError:
        raise HTTPException(503, _NO_ANSWER) from None
    number = await intakes.add(
        ctx, setting=setting.id, messages=turn.messages, proposal=turn.proposal
    )
    return IntakeOut(intake_id=number, reply=turn.reply, proposal=turn.proposal)


async def _go_on(
    request: Request, response: Response, ctx: SessionContext, number: int, body: IntakeIn
) -> IntakeOut | CharacterOut:
    intakes = _intakes(request)
    intake = await intakes.get(ctx, number)
    if intake is None:
        raise HTTPException(404, "no such intake")
    setting = _setting(intake.setting)
    if setting is None:
        raise HTTPException(422, f"There is no setting called {intake.setting!r}.")
    if body.accept:
        try:
            sheet, story = accept(setting, intake.proposal, body.edits)
        except IntakeError as exc:
            raise HTTPException(409, str(exc)) from None
        except RuleError as exc:
            raise HTTPException(422, str(exc)) from None
        if await intakes.claim(ctx, number) is None:
            raise HTTPException(404, "no such intake")
        made = await _rpg(request).add_character(ctx, sheet=sheet, story=story)
        response.status_code = 201
        return _out(await _found(request, ctx, made))
    if body.text is None:
        raise HTTPException(422, "Send text to go on, or accept the proposal.")
    try:
        turn = await take_turn(_llm(request), setting, intake.messages, intake.proposal, body.text)
    except IntakeError as exc:
        raise HTTPException(422, str(exc)) from None
    except LlmError:
        raise HTTPException(503, _NO_ANSWER) from None
    await intakes.save(ctx, number, messages=turn.messages, proposal=turn.proposal)
    return IntakeOut(intake_id=number, reply=turn.reply, proposal=turn.proposal)


_NO_ANSWER = "Jerv couldn't answer just now. Try again in a moment."
IntakeId = Annotated[int, Path(ge=1, le=2**63 - 1)]


@router.post("/intake")
async def start_intake(request: Request, owner: OwnerDep, body: IntakeStartIn) -> IntakeOut:
    return await _start_intake(request, _owner(owner), body)


@router.post("/intake/{number}")
async def continue_intake(
    request: Request, response: Response, owner: OwnerDep, number: IntakeId, body: IntakeIn
) -> IntakeOut | CharacterOut:
    return await _go_on(request, response, _owner(owner), number, body)


# ---------- portraits ----------


@router.get("/characters/{number}/portrait")
async def character_portrait(
    request: Request, owner: OwnerDep, number: CharacterId
) -> FileResponse:
    return _serve(request, (await _found(request, _owner(owner), number)).portrait_key)


@router.put("/characters/{number}/portrait")
async def upload_character_portrait(
    request: Request, owner: OwnerDep, number: CharacterId, file: UploadFile
) -> PortraitOut:
    ctx = _owner(owner)
    character = await _found(request, ctx, number)
    key = await _upload(request, file)
    await _rpg(request).save_character(ctx, number, portrait_key=key)
    if character.portrait_key != key:
        await _release(request, ctx, character.portrait_key)
    updated = await _found(request, ctx, number)
    return PortraitOut(portrait_url=cast(str, portrait_url(updated)))


def _persona(name: str) -> str:
    # Only a persona the table offers gets a portrait (§3): a name off that list could be any
    # string, and `agent_for` would quietly resolve an unknown one to another agent.
    if not at_table(name):
        raise HTTPException(404, "no such persona")
    return name


def persona_portrait_url(name: str, key: str) -> str:
    return f"/api/rpg/personas/{name}/portrait?v={key[:12]}"


async def persona_portrait_urls(request: Request, ctx: SessionContext) -> dict[str, str]:
    """Each persona's portrait URL, for the persona list a seat picker shows (§11, row B)."""
    return {
        name: persona_portrait_url(name, key)
        for name, key in (await _persona_portraits(request, ctx)).items()
        if _DIGEST.fullmatch(key)
    }


def _paint_prompt(character: CharacterRow, asked: str) -> str:
    """What the model is asked for: the owner's words, else the character's own appearance,
    framed as a head-and-shoulders portrait with no text (klein draws lettering badly)."""
    look = asked.strip()
    if not look:
        story_look = character.story.get("look")
        look = story_look.strip() if isinstance(story_look, str) else ""
    if not look:
        raise HTTPException(422, "Write how they look (Appearance) first, then paint.")
    return (
        f"Head-and-shoulders character portrait of {character.name}: {look}. "
        f"{PAINT_STYLE} No text, no lettering, no border."
    )


async def _rendered(work: Awaitable[tuple[Any, ...]]) -> bytes:
    """The render's PNG, its failures said in the Images launcher's statuses
    (api/images_render.py), so the PWA reads one error shape for every render. Size and aspect
    are constants here, so a validation error can only mean a missing model."""
    try:
        return cast(bytes, (await work)[0])
    except (RenderValidationError, ModelNotInstalledError) as exc:
        raise HTTPException(400, str(exc)) from exc
    except NoRoomError as exc:
        raise HTTPException(503, str(exc)) from exc
    except ImageGenInterrupted as exc:
        raise HTTPException(409, "The render was stopped.") from exc
    except ImageGenError as exc:
        raise HTTPException(502, "The image model did not respond.") from exc


async def _preview(png: bytes) -> Response:
    """A rendered face as the WebP it would be stored as, saved nowhere: the owner looks at it
    and keeps it with the ordinary upload, or backs out and the old portrait never moved."""
    try:
        webp = await make_portrait(png)
    except PortraitError as exc:
        raise HTTPException(
            502, "The image model returned something that is not a picture."
        ) from exc
    return Response(webp, media_type="image/webp", headers={"Cache-Control": "no-store"})


def _image_render(request: Request) -> Any:
    render = getattr(request.app.state, "image_render", None)
    if render is None:
        raise HTTPException(503, "Image generation is not set up on this box.")
    return render


@router.post("/characters/{number}/portrait/paint")
async def paint_character_portrait(
    request: Request, owner: OwnerDep, number: CharacterId, body: PaintIn
) -> Response:
    """Paint a portrait preview on the box, the cheap way: square at the 512 preset, a few
    seconds warm."""
    character = await _found(request, _owner(owner), number)
    render = _image_render(request)
    prompt = _paint_prompt(character, body.prompt)
    with model_calls.about(purpose="Painting a character portrait"):
        return await _preview(
            await _rendered(
                render.render_generate(prompt=prompt, aspect="square", resolution="tiny")
            )
        )


@router.post("/characters/{number}/portrait/edit")
async def edit_character_portrait(
    request: Request,
    owner: OwnerDep,
    number: CharacterId,
    prompt: Annotated[str, Form(min_length=1, max_length=PAINT_PROMPT_MAX, pattern=r"\S")],
    file: UploadFile | None = None,
) -> Response:
    """Change a face by the owner's words ("give her a scar", "make the parrot green") with
    klein's edit model, at the same 512 budget as a paint, into a preview like a paint's. The
    source is `file` when sent (a preview not yet kept, so edits can stack before saving),
    else the stored portrait."""
    character = await _found(request, _owner(owner), number)
    render = _image_render(request)
    # An empty file part is no upload, as on the Images launcher (api/images_render.py).
    if file is not None and file.filename:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        try:
            # Normalized like an upload, so the edit model only ever sees a sane ≤512 picture.
            source: bytes | None = await make_portrait(data)
        except PortraitError as exc:
            raise HTTPException(413 if len(data) > MAX_UPLOAD_BYTES else 415, str(exc)) from None
    else:
        source = await _portrait_bytes(request, character.portrait_key)
    if source is None:
        raise HTTPException(409, "There is no portrait to edit yet: paint or upload one first.")
    with model_calls.about(purpose="Editing a character portrait"):
        return await _preview(
            await _rendered(
                render.render_edit(prompt=prompt.strip(), source_bytes=source, resolution="tiny")
            )
        )


@router.get("/personas/{name}/portrait")
async def persona_portrait(request: Request, owner: OwnerDep, name: PersonaName) -> FileResponse:
    key = (await _persona_portraits(request, _owner(owner))).get(_persona(name))
    return _serve(request, key)


@router.put("/personas/{name}/portrait")
async def upload_persona_portrait(
    request: Request, owner: OwnerDep, name: PersonaName, file: UploadFile
) -> PortraitOut:
    persona = _persona(name)
    ctx = _owner(owner)
    key = await _upload(request, file)
    # Read, change, write: two uploads at the same moment could lose one. One owner uploading
    # from one phone makes that a retry at worst, not worth a lock.
    current = await _persona_portraits(request, ctx)
    old = current.get(persona)
    await _settings_store(request).upsert(ctx, PERSONA_KEY, {**current, persona: key})
    if old != key:
        await _release(request, ctx, old)
    return PortraitOut(portrait_url=persona_portrait_url(persona, key))


# ---------- debug ----------


@debug_router.get("/characters")
async def debug_list_characters(request: Request, _p: DebugDep) -> list[CharacterOut]:
    request.state.debug_detail = "rpg characters"
    return [_out(c) for c in await _rpg(request).characters(_DEBUG_OWNER)]


@debug_router.post("/intake")
async def debug_start_intake(request: Request, _p: DebugDep, body: IntakeStartIn) -> IntakeOut:
    request.state.debug_detail = f"rpg intake {body.setting}"
    return await _start_intake(request, _DEBUG_OWNER, body)


@debug_router.post("/intake/{number}")
async def debug_continue_intake(
    request: Request, response: Response, _p: DebugDep, number: IntakeId, body: IntakeIn
) -> IntakeOut | CharacterOut:
    request.state.debug_detail = f"rpg intake {number}"
    return await _go_on(request, response, _DEBUG_OWNER, number, body)


@debug_router.get("/characters/{number}")
async def debug_get_character(request: Request, _p: DebugDep, number: CharacterId) -> CharacterOut:
    request.state.debug_detail = f"rpg character {number}"
    return _out(await _found(request, _DEBUG_OWNER, number))


@debug_router.get("/characters/{number}/export")
async def debug_export_character(
    request: Request, _p: DebugDep, number: CharacterId
) -> JSONResponse:
    request.state.debug_detail = f"rpg character {number} export"
    return await _export_json(request, _DEBUG_OWNER, number)


@debug_router.get("/characters/{number}/export.md")
async def debug_export_character_sheet(
    request: Request, _p: DebugDep, number: CharacterId
) -> Response:
    request.state.debug_detail = f"rpg character {number} sheet"
    return await _export_md(request, _DEBUG_OWNER, number)


@debug_router.post("/characters/import", status_code=201)
async def debug_import_character(request: Request, _p: DebugDep) -> CharacterOut:
    request.state.debug_detail = "rpg character import"
    return await _import(request, _DEBUG_OWNER)

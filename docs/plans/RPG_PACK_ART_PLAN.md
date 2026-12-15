# RPG pack art: a pack's own look and its places, painted once

> **Status:** In progress · **Last verified:** 2026-12-15 · **Waves:** A1✅ A2✅ A3◻️

The owner asked (2026-12-15) for reference pictures in the adventure packs, "for individual
scenes or locations, or even just overall aesthetics", so a game's pictures carry the
adventure's feel. Scene pictures already paint against the crew's portraits and the scene's
first picture (`SCIFI_RPG_PLAN.md` §4a). This plan adds the adventure's own art beside them.

## 1. Two layers

| Layer | What | Who may see it |
|---|---|---|
| **The pack's look** | A style line (palette, materials, light) and one or two mood pictures, the adventure's feel, not its plot. | The owner, who can be shown it and asked to approve it. |
| **Its places** | The adventure's key locations, ships and recurring sights, each painted once from the book's own description. | The GM's only, like the campaign corpus. A place picture reaches the table only as the scene picture painted when the crew is there. |

The owner is a **player** of these adventures (`TRAVELLER_PLAN.md` §2), so the place list, its
words and its pictures are never shown to them before play reaches them: not on a pack screen,
not in an *Ask* answer, not in a seat's prompt. Choosing what goes in a pack's art is done by
whoever writes the pack (Claude, from the book), never shown to the owner for review.

## 2. The pack format

A setting pack (`rpg/setting.py`, YAML or JSON) gains an optional `art` block:

```json
"art": {
  "look": "Cold, worn industrial station; sodium-orange work lights, frost on steel ...",
  "mood": [{"id": "feel", "words": "A long frozen corridor under failing lights ..."}],
  "places": [
    {"id": "hub", "name": "...", "chapter": "<hook or plot id>", "words": "..."}
  ]
}
```

- `look` (at most 300 characters) follows the house `STYLE` in every picture of a game on that
  pack. Any key in `art` but these three is refused, never silently dropped.
- `mood` (at most 2) and each place (at most 40) hold **words** (at most 600 characters), not
  image files. The box paints them itself on load, in the house style and the pack's look, so a
  pack carries no images and its art matches the scenes by construction. They are painted on
  the HD klein (9B) where the box has it: painted once and never in play, its closer reading
  of the words is worth its time. Measured on the box (2026-12-15), the 9B took about 21 s
  against the 4B's 9 to 14 s for a referenced scene edit and copied image 1 near verbatim
  rather than re-angling it, so scene pictures stay on the 4B.
- A place's optional `chapter` is one of the pack's starter hook or plot ids, so the GM is
  offered only the current chapter's places (and those with none). Only a Traveller game pins
  its chapter, so only a Traveller pack's places may name one. Book sections were dropped:
  the chapter already scopes them.

## 3. Storage

An owner-only table, `app.rpg_pack_art (pack, kind, piece, prompt, status, image_key, reason)`
(migration 0311, FORCE RLS, isolation-tested), holds each mood picture and place. `prompt` is
the whole prompt painted, so a changed look or changed words repaint only that piece, and the
replaced picture's blob is let go. The images live in their own blob namespace (`rpg-art`).
Uploading a pack, and a game's first turn on it after a restart, sync its rows and paint what
waits in the background, one at a time on the shared render core. That core's lock is first
come, first served, so a scene picture asked while a piece paints waits for that one piece. A
box without the image model syncs nothing until it has one. A piece that fails is synced again,
and so painted again, by the next game turn, up to three tries in a process (after that only
the debug repaint tries it); the 9B without room beside the language model
falls back to the 4B. Removing a pack drops its rows and pictures. The debug routes
`GET /api/debug/rpg/settings/{pack}/art` (each piece's kind, status and reason, a place by an
opaque token rather than its id, never its words or picture) and `POST …/art/paint` (sync
again and paint, failed pieces included) report and drive it.

## 4. Use in play

- **Image 1 for a scene.** `frame_scene` gains an optional `place` (one of the current chapter's
  place ids, listed by id and name in the GM's setting block, inside a private pack's fence; an
  id not offered is dropped). The game's state, which the play screen and seat-link guests
  read, keeps only an opaque token of the place, never its id: a hash of the pack,
the id and the place's whole prompt, so a short id can't be guessed back from it. A scene framed at a pack place is painted as
  an edit of that place's picture instead of a blank canvas, and later pictures in the scene
  follow the scene's first picture as now.
- **The mood.** With a free image slot (fewer than two crew named), a mood picture rides as the
  last reference: "match the colors, light and mood of image N".
- **Never served.** No route serves a pack art image; only the scene pictures painted from them
  reach the play screen.

## 5. Waves

| Wave | Delivers |
|---|---|
| **A1** ✅ | The `art.look` line: parsed with the pack (`Setting.look`), and put after the house style in its games' pictures, from the GM's triggers and *Picture this* alike. |
| **A2** ✅ | Mood pictures and places: the table, the paint-on-load queue, a mood picture as the free-slot reference, `frame_scene` `place`, and the painter using a place picture as image 1. Mood moved here from A1 because a painted picture needs the table to live in. |
| **A3** | Death Station's kit, written from the book: its look, mood and places, loaded on the box and checked with the edit probe before a game uses it. |

## 6. Open questions

- Whether the owner wants to see and approve a pack's look (layer 1) before it is used.

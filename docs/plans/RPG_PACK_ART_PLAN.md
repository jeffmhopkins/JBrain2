# RPG pack art: a pack's own look and its places, painted once

> **Status:** In progress · **Last verified:** 2026-12-15 · **Waves:** A1✅ A2◻️ A3◻️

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
    {"id": "hub", "name": "...", "chapter": "...", "sections": ["..."], "words": "..."}
  ]
}
```

- `look` (at most 300 characters) follows the house `STYLE` in every picture of a game on that
  pack. Shipped in A1; until A2 lands, any other key in `art` is refused, so a pack written
  for it never loads with its places silently dropped.
- `mood` and each place hold **words**, not image files. The box paints them itself on load,
  the same model that paints the scenes, so a pack carries no images and its art matches the
  house style by construction.
- A place is tied to its chapter and book sections, so the GM is offered only the current
  chapter's places.

## 3. Storage

A new owner-only table, `app.rpg_pack_art (pack, kind, id, name, words, image_key, status)`,
with FORCE RLS and an isolation test, holds each mood picture and place. The images live in their
own blob namespace (`rpg-art`). Loading a pack queues each one to paint on the shared render
core, one at a time when the box is idle, and a debug route reports the progress. A pack
reloaded with changed words repaints only what changed.

## 4. Use in play

- **Image 1 for a scene.** `frame_scene` gains an optional `place` (one of the current chapter's
  place ids, offered by name in the GM's sheet). A scene framed at a pack place is painted as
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
| **A2** | Mood pictures and places: the table, the paint-on-load queue, a mood picture as the free-slot reference, `frame_scene` `place`, and the painter using a place picture as image 1. Mood moved here from A1 because a painted picture needs the table to live in. |
| **A3** | Death Station's kit, written from the book: its look, mood and places, loaded on the box and checked with the edit probe before a game uses it. |

## 6. Open questions

- Whether the owner wants to see and approve a pack's look (layer 1) before it is used.

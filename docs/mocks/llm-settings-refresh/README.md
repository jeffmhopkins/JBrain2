# GUI gate — LLM Settings refresh

> **Status:** Plan · **Last verified:** 2026-12-23
>
> **Decided 2026-12-23: v2** (`v2-one-level.html`) is the binding spec, built in the screen
> redesign. v1 (`v1.html`, "It's beautiful") had per-task thinking levels; v2 keeps its three
> cards and gives the engine one Thinking level. `../../reference/DESIGN.md` "LLM Settings: one
> page for what runs on the box" is the current spec.

The owner's ask (2026-12-23): the page was "all over the place"; every model's switch and
Remove should be the same, the catalog should remove models too, and the LLM and engine
settings should be one GUI. Both mocks are interactive: tabs, filters, switches and the
two-tap Remove all work.

- **Engine**: Ops → Engine's row with Change and the memory bar, Thinking, Keep earlier
  thinking, then the memory rules for a load.
- **Images and music**: ComfyUI's Free / Stop / Start and how long a model stays loaded.
- **Models**: On the box | Catalog, All · Text · Image · Music, one row shape for every model.

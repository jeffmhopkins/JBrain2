# GUI gate — Flash engine model switcher (Qwen4 plan, wave Q2)

> **Status:** Plan · **Last verified:** 2026-12-07
>
> **Decided 2026-12-05: A — a Model row on Ops → Engine plus a bottom sheet** is the binding
> spec (`a-model-row-sheet.html`); B (segmented control on the card) and C (a model table)
> are kept as the rivals. Behaviour source: `../../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md` §3.2.

Three mocks of how the owner picks which model the Flash engine serves (Flash-Next or
Qwen4 35B-A3B; one at a time; Flash-Next on eleven slots, Qwen4 on fourteen since 2026-12-07) and sets that model's shared KV pool
(512k or 1M). Open each `.html` in a browser; the panel above the phone drives the states.

| Mock | Shape | Why not chosen |
|---|---|---|
| **A** `a-model-row-sheet.html` | One *Model* row with *Change*; the shared Sheet lists the models, each with its pool, and *Continue* arms the page's usual inline confirm | — chosen |
| B `b-segmented.html` | A model segmented control and the pool right on the card | A second always-visible control on a status page; a tap reads as instant when it costs a minute of reload |
| C `c-model-table.html` | Both models in a table with memory and a Switch per row | The most information, but a dense table on a phone for a choice made rarely |

As built, the sheet shows only the catalog's Q4 entry (the owner dropped Q8), an uninstalled
model is listed but disabled with a pointer to On-box models, and resizing the model that is
serving goes through the same inline confirm (the api unloads it to resize).

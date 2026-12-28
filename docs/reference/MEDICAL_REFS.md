# Medical references on the box

> **Status:** Living · **Last verified:** 2026-12-28

The owner, 2026-12-28: *"Are there public medicine databases and condition databases we could
just download? Similar to how we did food."* Two NLM tables now live on the box, and Brain's
`lookup_medication` and `lookup_condition` answer from them first. A match there needs no
approval card and sends nothing anywhere. The online NLM lookup, with its card, is only the
fallback when the box has no match or no copy yet.

## The two tables

| Source | What it holds | Size (measured 2026-12-28) | Terms |
|---|---|---|---|
| **RxNorm Current Prescribable Content** (`RxNorm_full_prescribe_current.zip`) | Every US prescribable drug: ingredients, precise ingredients (salts), combinations, brands, and clinical and branded drugs with strength and dose form. 33,250 rows. | 75 MB download, 17 MB in Postgres | The one RxNorm release that needs no UMLS license. Monthly. |
| **MedlinePlus health topics** (`mplus_topics_compressed_<date>.zip`) | Plain-language summaries of 1,017 English health topics (conditions, tests, wellness), each with its other names, topic groups and page. | 5 MB download, 6 MB in Postgres | Summaries are public domain; MedlinePlus asks to be credited as *"Source: MedlinePlus, National Library of Medicine"*, which every answer carries. Rebuilt Tuesday to Saturday. |

Both together take well under 100 MB at their peak, so the free-room check (1 GB for RxNorm,
300 MB for MedlinePlus) is a guard against a full disk, not a real cost.

Looked at and not taken, for now: **DailyMed / openFDA drug labels** (uses, warnings, side
effects) run to several GB; **ICD-10-CM** codes would let a condition be found by code, which
MedlinePlus' topics file does not carry, so a code still goes to the online lookup.

## How it is built

The same way as the food tables (`../plans/FOOD_TRACKER_PLAN.md` F8a), on the same pieces of
`jbrain.food.refs`:

- **Tables** (migration `medical_refs`): `app.medicine_refs` (one row per RxNorm concept of
  type IN, PIN, MIN, BN, SCD or SBD, keyed by `rxcui`, with `synonyms`, `ingredients`, `brands`
  and up to twelve `products` as text) and `app.condition_refs` (one row per English topic,
  keyed by its MedlinePlus id, with `also_called`, the summary as plain text, `groups` and
  `url`). Each has a generated, weighted `search` tsvector and a GIN index: a drug's name
  outweighs its synonyms, and a topic's title and other names outweigh its summary.
  `app.medical_ref_sources` holds each source's state, as `food_ref_sources` does.
- **RLS.** Both tables are the public downloads row for row, no one's record: read open
  (`USING (true)`, so no policy function sits between a lookup and its index), written only by
  the full owner, which only the import holds. The state table is owner-only to read. The tools
  keep their `health` scope check, so a chat not scoped to health still can't use them.
- **Download** (`medical/refs.py`), started from the PWA, one at a time per source in the API
  process. RxNorm publishes one fixed URL for the current release; MedlinePlus a new dated file
  most days, so its file is read off `medlineplus.gov/xml.html`, and only a link on
  `medlineplus.gov/xml/` itself is followed. Every hop of a download, redirects included, must
  be HTTPS on an NLM host (`download.nlm.nih.gov`, `medlineplus.gov`, `www.nlm.nih.gov`).
  Neither is pinned to a digest (both change under
  one name or by date); each is capped by size instead. The file streams into the blob store's
  `medical-refs` namespace, is parsed in a child process (`medical/refs_parse.py`, so the
  200 MB relationship file never holds the API's GIL), its rows COPY into a temp table, and are
  swapped in with one DELETE + INSERT in one transaction. An empty parse fails and keeps the old
  rows. A restart mid-import is reported at boot and the spool is emptied, as for food.
- **Parsing.** RxNorm's RRF files are read for `SAB=RXNORM` rows that are not suppressed. A row
  of `RXNREL` reads "RXCUI2 is RELA of RXCUI1": a brand is `tradename_of` its ingredient, a
  combination `has_part` each ingredient, a salt is `form_of` its ingredient, a clinical drug
  `consists_of` components that each `has_ingredient`, and a branded drug `has_ingredient` its
  brand and is `tradename_of` its clinical drug. A combination's brands are the brands made of
  exactly its ingredients (Bactrim for sulfamethoxazole / trimethoprim). An ingredient lists
  single-ingredient products before combinations, and a long list keeps whole names within its
  column and ends with how many it left out. A member that declares more than 2 GB unpacked is
  refused, which is what stops a zip bomb (a zip member never reads past its declared size). MedlinePlus' XML is read with ElementTree, which fetches no DTD or
  external entity, and whose expat refuses runaway entity expansion; the file is capped at
  400 MB unpacked.
- **Backups** keep the rows (23 MB with their indexes, and a restored box keeps answering offline) and skip
  the `ns-medical-refs` spool, which only holds a download while it is read in.

## The lookups

- **`lookup_medication {name}`**: an exact name first, then ingredients and brands before the
  products that carry them, then `ts_rank`, then the shorter name. Every word must match; when
  that finds nothing, the query is tried once more with its strength and form words dropped
  ("metformin 250 mg chewable" finds metformin), never with a name word dropped, so
  "zorblax tablet" stays a miss and goes to the online lookup instead of answering with some
  other tablet. Up to five matches, each with its type, rxcui, other names,
  ingredients, brands and products. "metformin" answers with metformin, its brands and its
  tablets; "Lipitor" with the brand and its strengths; "lisinopril 10 mg" with the 10 mg
  tablets.
- **`lookup_condition {name}`**: every word must match; a title or other name that is the
  query itself first, then rank. There is no OR widening: summaries are searched too, so OR
  would answer "my strange skin thing" with Skin Aging. Up to three topics: the first with its whole summary, the rest by title and page.
- Both read about 25 ms on the real tables. Answers are framed as data
  (`untrusted_external_data`), with a name in a table unable to close the frame, and say the
  release they came from.
- **The fallback.** `agent/medicaltools.py` is a local step inside the connector's own handler
  (`connectortools.build_connector_handlers(…, local=…)`): the scope check runs first, then the
  local lookup, and only on a miss does the handler stage the egress Proposal as before, its
  text opening with why (*"'x' isn't in the box's copy of RxNorm."* or *"The box has no copy
  of RxNorm yet …"*). A local lookup that raises is logged and treated as a miss.

## Operating it

PWA, **Settings → The assistant → Medicines & conditions**: each table with what it holds, its
license, its state (a progress bar while it runs, polled every 2 s), *Download* or *Update*, and
*Remove* behind a second tap. API, owner-only: `GET /api/medical/refs`, `POST
/api/medical/refs/{rxnorm|medlineplus}`, `DELETE /api/medical/refs/{source}` (409 while it
runs). There is deliberately no search route: a health query in a URL would land in the access
log. Updates are the owner's tap, as for food; nothing
refreshes on its own yet.

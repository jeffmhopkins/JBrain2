# JBrain2 — Note Analysis Pipeline

> **Status:** Living · **Last verified:** 2026-12-28
>
> Changes up to 2026-12-23 are logged in `../archive/changelogs/ANALYSIS.md`; later ones are in git.

Binding reference for Phases 2–3 (and the Phase 6 wiki's inputs). Produced
from the owner's workflow concept plus a red-team and design review; owner
decisions are marked **[decided]**.

## The workflow

**A note has ONE producer: the conversation about it.** The two-stage
`note.extract` → Integrator → `apply_intent` chain this doc used to open with was
deleted in R4 of `AGENT_INGEST_REWRITE.md`; what survives of it is the deterministic
write core below, which the conversation and the EMR importer both commit through.

```
capture (Phase 1)
  → chunk + embed + FTS            (local, no LLM — searchable within seconds)
  → note_converse                  (see the conversation block below)
```

The food tracker's notes (destination `Food` or `Weight`) never enter this workflow:
ingest settles them with no chunks and no `note.ingested`, and `note_converse` refuses one
(`../plans/FOOD_TRACKER_PLAN.md` §3, "Tracker notes are quiet").

and the deterministic EMR half, which writes through the same core and is the
one producer the model has no verb for (W4/D9) —
  note.ingested (health Records)
  → emr_parse                      (extract/OCR each decrypted PDF, fingerprint
                                    it to its parser, reconcile OCR reprints)
  → EmrNoteCommit.commit_source    (per source: Layer-2 firewall inside
                                    lower_parse_result, then plan_intent and
                                    commit_intent in that source's own
                                    transaction, carrying fhir_status)
  → EmrNoteCommit.settle           (ONCE, over every source's union)
nightly: entity hygiene, merge proposals, stale-model re-embedding
         (summaries AND note chunks — see reembed_stale),
         tag consolidation; (Phase 6) wiki triage, wiki_lint health sweep

and the note itself (AGENT_INGEST_REWRITE.md): the conversation writes the graph
THROUGH TOOLS, and through the SAME deterministic core —
  note.ingested
  → note_converse                  (the note as turn 0 of an ordinary agent
                                    conversation, `note_ingest` persona. Turn 0 is
                                    the composed body PLUS each attachment's
                                    machine-read text behind its provenance
                                    marker — `converse.note_text`, inside the same
                                    untrusted fence)
  → resolve_entity (batch ≤12)     (the shipped layered resolver + the mention
                                    spine, via commit_facts with no facts;
                                    the ONLY minting path, and the only source
                                    of the `e1`/`e2` handles a fact may name)
  → close_reading (batch ≤8)       (the WHOLE-note reading: title, tags and
                                    every fact. One Extraction per element
                                    through commit_facts: the same domain
                                    floor/ratchet, the same decide(), the same
                                    citation anchor. Per-element SAVEPOINT, so a
                                    bad element cannot undo the good ones. The
                                    handler reads a repeating schedule out of
                                    each fact's attested quote and writes the
                                    temporal token that carries the RRULE)
  → assert_fact (batch ≤8)         (the same write, one fact at a time — what
                                    the owner's REPLY turn adds after the
                                    reading. Identical rows; what it cannot do
                                    is say what the note says NOW)
```

The tools add **no second write path**: `supersession.decide()` is never a
model-facing verb (plan constraint 5), there is no `domain` / `inferred` /
`supersedes` field on either write verb, and what the write path did that the model
did not ask for — a value replaced and kept as history, a duplicate recognized,
a clash `held` — comes back as the tool's RESULT TEXT, which is the model's only
window into `decide()`. Each written row is reported structurally as well, and
that is what fills `note_conversation_tool_calls.fact_ids` — the whole-conversation
set the settle's TAIL reprojects. It is NOT the sweep's `touched`: a record of what a
producer WROTE cannot say what the note stopped saying, so the sweep reads the pass's
closing READING instead (`close_reading`, and `clarify.settle_conversation`).

Capture-to-searchable never waits on a cloud LLM: embeddings/FTS index
immediately; facts and entities are async enrichment.

Chunking stores two overlapping granularities per source — **paragraph** (the
precise citation unit) and **section** (larger retrieval windows that contain
those paragraphs). Chunks are no longer what a READER is handed — the conversation
reads the note's own text — but they remain what a quote is ANCHORED to: `_locate`
resolves an attested span against paragraph chunks, so a fact quoting an
attachment's OCR line cites that line's chunk. Paragraph chunks tile every source
with no overlap and keep span anchoring on the citation unit **[decided]**.

## Facts

A fact is a **semi-structured statement with a structural identity**, not a
free-text blob:

- Identity: `(subject, entity, predicate, qualifier)` — this is what makes
  "same fact, new value" detectable and re-extraction upsertable.
- `statement` (canonical one-sentence rendering — embedded, cited, shown),
  `value_json` for structured payloads (measurements: value + unit).
- `predicate` is free text plus the kind enum below — no controlled
  ontology **[decided]** — but **schema.org-guided [decided]**: extraction
  prefers schema.org type and property names where they exist
  (`Person.birthDate`, `worksFor`, `address`), coining `snake_case`
  predicates otherwise. LLMs know the vocabulary cold, so every model and
  prompt version converges on the same names — which is what keeps the
  structural identity key matchable across re-extractions. Nightly
  consolidation normalizes drift *toward* schema.org as the attractor.
  Domain complements: FHIR's Observation/LOINC shapes the Phase 7 typed
  health records; iCalendar RRULE encodes `recurrence`-kind temporal
  tokens.
- Assertion status: `asserted | negated | hypothetical | reported |
  question` — the wiki demotes everything below `asserted`. "Doctor wants
  to rule out diabetes" is not a diabetes fact.
- Provenance: `note_id`, `chunk_id`, `extractor` (model id),
  `prompt_version`, `confidence`.

### The fact grammar: a property graph **[decided]**

Every fact is an **edge addressed as `entity.predicate[.qualifier]`**,
pointing at a value (`me.weight → 182 lb`) or another entity
(`me.employer → Acme`). The structural identity key IS the graph address,
and the supersession chain on that address IS the property's **full
revision history** — `me.weight` yields a time series, `me.address` an
interval history, `appointment.scheduled_time` a reschedule chain — every
link citing its source note. Nothing is deleted, ever — except when a source
note is deleted: notes are the sole sources of truth, so deletion purges
every derived artifact (facts, mentions, tokens, review items incl. resolved
history, provisional entities no surviving note references, and the note's
agent ingest conversations — whole, session and transcript included) and
repairs affected supersession chains **[decided]**. The note's own
**clarification blocks** go with them — not derived, but part of the note's
text. Delete = gone; the note row itself stays soft-deleted, which is why the
block, episode and conversation purges are all explicit statements rather than
FK cascades.

Entity-row fields (`canonical_name`, summary) are **denormalized
projections of current facts**: a name change is an `entity.name`
transition with history, not an overwrite. The same rule that made
appointments reschedule-safe applies to every property: identity is
stable; properties are supersedable bindings.

**Notes source facts; the entity graph arbitrates current truth [decided].**
"Sole source of truth" above is about *provenance* — every fact traces to a note
and dies with it. It does **not** mean a note's prose is the current truth: a
note records the world *as captured*, frozen, while **what holds now** is the
entity graph after supersession and the review inbox have run — a later note
supersedes an old value, a correction note retracts an error, a conflict waits
in review. The live value of `entity.predicate` is the active head of its chain,
not whatever any one note (old or new) happens to say. Consumers that read raw
notes — notably the assistant's retrieval tools — must reconcile against the
graph rather than quote note prose as current (docs/reference/ASSISTANT.md "Notes are the
source of facts; the entity graph is the arbiter of current truth").

### Fact kinds and supersession **[decided: per-kind policy]**

| kind | example | temporal | conflict policy |
|---|---|---|---|
| `event` | "saw Dr. Patel June 3" | `valid_from` = occurrence | **never auto-supersede** — immutable; a conflict is an extraction error → review. The newest *mention* of an old event is usually the least precise. |
| `measurement` | BP 120/80, weight | instant + `value_json` | **never** — time-series, accumulate; same metric+time disagreeing → review |
| `state` | address, employer | `valid_from`/`valid_to` | newest-wins eagerly: close old interval (SCD-2), **supersede silently with retained history** (Lever B). The old fact stays true *about its interval*. |
| `attribute` | birthday, blood type; every tier-2 predicate a type defaults here | from `reported_at` (an attribute's `when` is routinely the value itself) | **newest statement wins** — supersede with retained history, and the note conversation is obliged to ask the owner which value is right. Guarded: a pinned head, an irrealis value or a low-weight read is held instead |
| `preference` | "prefers aisle seats" | from `reported_at` | newest-wins, **silent** (Lever B — treated as a state change); superseded ones stay agent-visible |
| `relationship` | Bob —works_at→ Acme | interval | supersede only for functional predicates (small allowlist: employer, spouse…), **silently with retained history** (Lever B); default accumulate |

Supersession compares **fact validity time, never note capture time** — a
retrospective note about 2019 must not supersede the current address.
"Newest" = latest `reported_at` *among facts about the same validity
period*. Three kinds order by REPORT time instead, for one reason: their
`valid_from` is not a validity period but a restatement of the value. A
`preference` is valid from when it is voiced; a schedule binding's value IS an
instant; and an `attribute`'s `when` is routinely the value itself, so validity
order would make correcting a birthday to an EARLIER date lose to the date it
corrects.

**Disposition default (Lever B, `docs/plans/ENTITY_GRAPH_INGEST_V2_PLAN.md`).** A clean
*strictly-newer* `state`/`preference`/functional-`relationship` supersession now enacts
**silently** — the old interval is closed and chained (history is retained, never
destroyed), and **no `fact_conflict` review card is filed**. The not-clean-and-newer cases —
a same-instant clash, a blocked/derived-defers-primary case, or an `attribute` collision
(which supersedes, but never silently) — are still what `decide()` flags, and where that flag GOES
now depends on the producer (`AGENT_INGEST_REWRITE.md` R1b): the note conversation is told
in the write's own tool result and its agent settles it, while the deterministic analyzer
and the EMR importer, which have no agent to tell, still file the card. This flipped the
earlier "every supersession flags review" default twice over — first to genuine conflicts
rather than routine value changes, then to one channel rather than two.

**Commit-vs-review (Lever A).** A fact **commits by default**, including an *inferred* one;
the retired weight-ceiling gate no longer routes low-weight/inferred facts to review. A fact
is held `pending_review` only when the arbiter raises an explicit reason — a safety flag
(cross-subject, ambiguous entity, attribute collision, low-confidence supersede guard) or the
**I5 sensitive-inference net**: an *inferred* fact on a deterministically floored-sensitive
predicate (health/finance/precise-location, e.g. an inferred `mood`/`diagnosis`) is held so a
sensitive value the note never literally stated can't commit silently. The fact's weight is
still computed and stored (the supersession low-confidence guard reads it); it is no longer a
review gate.

### Temporal model **[decided: always resolve to absolute]**

Bi-temporal: `valid_from`/`valid_to` (true in the world) vs `reported_at`
(= note capture time, client-side with timezone — the offline outbox means
server receipt time is wrong). Relative phrases are resolved at extraction
against the capture anchor and stored absolute with
`temporal_precision (instant|day|month|year|era|unknown)` plus the original
`temporal_phrase` for audit. "Last Tuesday" → a date; "when I was a kid" →
era-precision range; never store only-relative. Future-tense facts carry
`expected` status (they are not occurred events) and defer to the
appointments pipeline where applicable.

### Temporal tokens and appointment identity **[decided]**

Every resolved date/time expression is a first-class **temporal token** —
span-anchored like an entity mention: surface phrase, resolved absolute
value, `temporal_precision`, the capture anchor used, kind
(`point | range | recurrence`). Facts and structured records *reference*
tokens (keeping their own valid_from/to denormalized for query speed), so
every datetime in the system traces to the words that produced it and
re-resolution after an anchor correction is a targeted update.

**Appointments are entities with time as a binding, not identity.** An
appointment entity is stable; its scheduled time is a supersedable binding
to a temporal token (state-fact semantics: newest-wins + review flag,
full reschedule chain retained). "Dentist moved to Friday" = resolve the
mention to the existing appointment entity (candidate scope: upcoming
appointments; ambiguity → review inbox), mint a new token from the new
note, supersede the binding. The calendar/ICS feed reads the current
binding; the entity, its facts, and its citations survive any number of
reschedules. Past-tense references convert `expected` → `occurred`.

**Which spelling of the binding the projection reads.** Under the two-tier
predicate model a predicate the registry has never seen commits raw, with no
review card — so "the stored predicate is canonical" is an assumption the
projection may not make, and it cost the owner his only appointment (the agent
wrote `startsAt`; the gate wanted `scheduledTime`; `read_appointments` reported
nothing). Two mechanisms, at the two ends. At WRITE time the registry's
`renamed_from` attractor pulls the drift spellings onto `scheduledTime`, which
matters beyond the calendar because the domain floor and supersession are keyed
on the normalized name. At READ time `appointment_projection._TIME_PREDICATES`
accepts a short, ordered list — most specific first — which covers rows written
before an attractor entry existed and `startDate`, the Temporal facet's own
canonical predicate that can never be aliased away. That tolerance is safe where
it sits and would not be as a wider rename: nothing but an appointment entity
reaches that module.

**Where a stated clock gets bound.** The model routinely splits a time across
two fields — the phrase it read into `when` ("tomorrow", a day) and the value
into `object` ("2026-09-22T12:45") — which resolves the binding to midnight and
puts a 12:45 appointment on the calendar as an all-day entry.
`graphwritetools._sharpened` takes the object as the binding when a date-shaped
predicate's object restates the same period more precisely. It only sharpens (a
fact the model left undated stays undated, or an object would silently re-key
validity-newest-wins for every date-shaped predicate), and only where the two
agree on the period. It belongs at the write path and nowhere downstream:
`_temporal` reads a naive clock in the NOTE'S OWN ZONE, an offset no projection
holds, so a reader recovering that 12:45 could only pin it to 12:45Z — wrong by
the owner's offset, forever, and silently. `temporal_precision` therefore stays
the single carrier of "was a clock stated", which is what `all_day` reads.

## Entities

- `entities` carry `kind`, `canonical_name`, summary + embedding, and
  **`subject_id`** when the entity is also a security subject — "Mom" the
  entity and Mom the subject are one identity; fact→subject attribution is
  a security field. Cross-*subject* misattribution is treated as a leak.
- `kind` follows the same **schema.org guidance** as fact predicates:
  prefer schema.org type names (`Person`, `Organization`, `Place`,
  `Event`, `Product`…), coining `snake_case` kinds only where schema.org
  has no fit (e.g. `appointment` as a temporal-token-bound entity). Same
  rationale: models converge on the vocabulary, so kinds stay matchable
  across re-extractions.
- Every link is span-anchored via `entity_mentions` (surface text + chunk +
  offsets), so merges are reversible: merge = tombstone
  (`merged_into_id`) + repoint, un-merge = re-resolve mentions.
- **A stale id resolves through the fold.** A caller holding an entity id may be
  holding one the owner has since merged away: every context builder filters
  `status != 'merged'`, so the Integrator is handed live ids only — but a merge that
  lands while an analysis is in flight makes the id it echoes back a tombstone, and any
  replay of a stored decision (the persisted `resolution_pin` rows already carry entity
  ids) would make that the ordinary case rather than a race.
  `entities.live_entity_by_id` is the one loader for it: it follows `merged_into_id` to
  the survivor, chases an `a -> b -> c` chain (a fold leaves older tombstones pointing
  at a row that is now itself merged) to its end under a bound, and returns None — the
  caller's ordinary "can't resolve this" path — when the id is unknown, out of scope, or
  the chain ends nowhere live. Redirecting is what the merge decided; refusing is not
  the safe alternative, because the loser's aliases stay on the tombstone, so falling
  through to `_exact_matches` would mint the duplicate straight back.
- **An accepted merge card is enacted on the pair as it stands NOW.** A card is a
  proposal held open across arbitrary time, so both its ids can go stale under it:
  an overlapping card resolved first turns one side into a tombstone, and the
  ranking that chose the card's direction (`plan_merge`, at *filing* time) predates
  any later promotion to `confirmed` or link to a subject. `resolve_review`'s
  `merge_proposal` accept arm used to fold the payload verbatim, so two overlapping
  cards resolved in sequence repointed the second pair's rows onto a tombstone — a
  merge that silently undid the merge before it. `_accept_merge` re-derives the pair
  instead: the scope guard first (a narrowed session sees an RLS-filtered
  `app.entities`, so a fold chain can dead-end or resolve to the wrong survivor for
  want of an invisible tombstone — none of the reasoning below is trustworthy under
  one, and a narrowed accept is therefore a scope refusal, not a can't-resolve one);
  then each side through `live_entity_by_id`, the same fold-following loader
  `_resolve_from_intent` uses; then `are_distinct` on the LIVE pair; then
  `plan_merge`. Where the agent's `merge_entities` no-ops on a stale side, the inbox
  redirects, because the two callers answer different questions — `merge_entities`
  re-enacts a decision already carried out, while accepting a card asserts for the
  FIRST time that these two are one thing. Discarding that would leave the third
  duplicate live under a log that says "resolved"; refusing outright would leave the
  card acceptable by no verb but `reject`, which writes a false permanent
  `distinct_from`. Both sides landing on one live entity IS a no-op — the assertion
  is already true, so nothing is written, the card records `merge_noop`, and the
  reopen says it folded nothing to undo. A side resolving nowhere live, or a
  permanent `distinct_from` on the live pair (which outlives a reopen by doctrine,
  so the re-queued card must not be acceptable), refuses and leaves the card open.
  The recorded effect names the pair actually FOLDED, never the payload's, which is
  what keeps `_reverse_effects` — which un-merges by id — exact.
- **A fold needs a full-owner session, and fails closed without one.** Facts
  carry their own `domain_code`, so a `general` entity routinely owns `health`
  and `finance` facts; on a domain-narrowed session (`owner_scoped`) RLS filters
  the repoint UPDATEs to the visible rows, tombstoning an entity while half its
  facts stay bolted to it. Nothing inside that session can notice —
  `RETURNING` also returns only visible rows, so counting the leftovers needs
  exactly the cross-domain read the narrowing forbids, and the tombstone UPDATE
  runs first, so it can match zero rows while the repoints partly succeed. There
  is no in-scope evidence a fold is safe, so `merge_entity_pair` (and the
  un-merge in `_reverse_effects`) refuses a narrowed session *before* its first
  statement, and the escalation becomes the caller's visible choice. That session
  guard is the guarantee.
- **The `app.entities` trigger is defense in depth, not the guarantee.** It refuses
  the merge tombstone (on INSERT as well as UPDATE) from a narrowed session, and is
  deliberately not `SECURITY DEFINER` — it reads nothing and bypasses no policy, so
  it adds no RLS-bypassing primitive a model-facing tool could reach. But a `BEFORE
  ... FOR EACH ROW` trigger only fires for rows the statement matched, and RLS
  filters the scan first: fold a `health` entity from a `general`-narrowed session
  and the tombstone matches zero rows, raises nothing, and the repoints still move
  every fact that session can see. The table cannot police the shape where the
  *loser row itself* is out of scope — only the session guard can, because it asks
  about the session rather than about a row.
- Auto-merge only on exact alias + same kind; everything else is a
  review-inbox proposal. Bare first names never auto-merge without
  co-mention signals. New entities are `provisional` until implicitly
  confirmed.
- Relational aliases ("Mom", "the Honda") live in `entity_aliases` —
  unambiguous in a single-owner corpus.
- **Relationship object binding is deterministic [decided: a pipeline net, not
  the model's job]**: a `relationship` fact's value IS its object node, so the
  property must render the object entity's NAME, never the statement sentence
  it's buried in (`spouse → "I have a wife Odette Hopkins."` is the bug). The
  model sets `object_entity_ref` inconsistently — sometimes naming the object,
  sometimes folding it into the statement, sometimes near-missing the mention —
  and that run-to-run flip swings an edge between linked and unlinked across
  re-extractions. `link_relationship_objects` makes the binding a pure function
  of `(mentions, fact)`: a near-miss ref (case/possessive drift) snaps to its
  mention; a dropped ref is recovered from `value_json` or the single
  non-subject mention the statement names. The object only ever binds to a
  mention the model ALREADY emitted — never a minted entity — so it cannot
  hallucinate a person (the risk that ruled out auto-minting). Notes written
  before the net are re-analyzed by a self-limiting startup backfill keyed on
  unlinked primary relationship edges.
- **Duplicate-fact collapse is deterministic [decided: an arbiter net, like the
  extraction's]**: `extraction.dedup_facts` collapses same-key restatements
  within an extraction, but the Integrator re-emits facts with no equivalent
  pass — so a note listing two medications in one sentence ("lisinopril 10 mg and
  hydrochlorothiazide 12.5 mg daily") can come back with one drug DUPLICATED, and
  the duplicate is the DEGENERATE one: the good copy binds the drug as its OBJECT
  entity (`Me.medication -> hydrochlorothiazide`, which `_object_named` grounds
  because the drug name is verbatim), while the spurious twin DROPS the object and
  folds the drug into a free-text statement. Left alone the arbiter commits the
  object-bearing copy active and holds the object-less twin for review (no object
  to ground, a paraphrased statement), so the owner sees a review card for a fact
  already on the graph. `arbiter.dedup_intent_facts` (run after predicate
  canonicalization, before the weight signals) groups facts on a base key that
  EXCLUDES the object AND the statement — entity.predicate.qualifier, assertion,
  value_json — then within a group an object-less copy is SUBSUMED by any
  object-bearing sibling and dropped, while edges to DIFFERENT objects (enumerated
  children, two distinct medications) all survive even when their statements
  coincide. The surviving copy is the one the arbiter would have committed
  (grounded, not inferred), never the drifted twin. **The statement is out of the
  key on purpose**: a prose-valued attribute puts its value in the SENTENCE and
  leaves value_json null (an `address` the model rendered nine ways — "the address
  should be…", "corrected address:…", "account address set to…"), so keying on
  statement would fragment one value into nine groups and file an
  attribute_collision card per paraphrase (the account-address explosion). Value
  distinction rides value_json (the datum a reading carries for every non-edge fact)
  and the object node, never the free-text rendering.
- **Domain placement [decided: inherit + promote]**: an entity inherits the
  domain of the note that created it; a later mention from a *less*
  restrictive domain proposes promotion via the review inbox. Facts always
  carry their own domains regardless of their entity's domain.

### First person and the owner **[decided]**

Unattributed first person resolves to the **note's author-subject**: in the
owner's notes, "my BP" is the owner's; in a Phase-7 intake session, "I had my
gallbladder out" is that subject's. This is a resolution *rule* keyed to
note authorship — pronouns are never stored as aliases. The owner exists as
a canonical **"Me" entity** hard-linked to the owner subject row, the
implicit center of the graph **[decided]**. Quoted or relayed first person
("Mom says: I take lisinopril") attributes to the speaker with
`assertion=reported`; the default applies only to genuinely unattributed
statements.

### Alias resolution & separation **[decided]**

Resolution layers, cheapest first: exact alias match (case/diacritic
insensitive) → embedding similarity vs entity name+summary → batched cheap
LLM disambiguation with candidates → NO LINK for the gray zone, reported to whoever
asked: a card for the deterministic producers, `resolve_entity`'s own result — which names
the candidates and takes a `distinguish` answer — for the conversation (R1/R1b).

- **Bare first names [decided: auto-link + retro-recheck]**: if exactly one
  matching entity exists, mentions auto-link; the moment a second entity
  with the same name appears, all prior auto-linked mentions of that name
  are flagged for retroactive re-review. Low friction, self-correcting.
- **Declared names [decided: self-naming fact → exact alias]**: an asserted
  naming fact ("my full name is Jeffrey Mark Hopkins", `name`/`fullName`/
  `givenName`/`alternateName`/`nickname`/…) registers its value as an exact
  alias on the fact's entity, so a later bare "Jeffrey Mark Hopkins" resolves
  to the owner instead of forking a new person. Only `asserted` facts (a
  reported/negated/hypothetical name is not a declaration), and only when the
  name does not already key a *different* live entity. That collision is the
  high-confidence same-person signal: instead of widening one name across two
  entities (the wrong silent link), it **files a `merge_proposal`** directed by
  `plan_merge` so the more-anchored side (a subject/the owner, then confirmed,
  then older) survives — gated by the `distinct_from` edge so a rejected merge
  is never re-proposed, and deduped to one open card per pair across
  re-analysis. The alias itself inherits the entity's firewall partition and is
  append-only (a corrected name adds an alias; it never silently rewrites
  identity). Nicknames the note never states ("Jeff" with only "Jeffrey Mark
  Hopkins" declared) still need their own declaration or a human merge —
  declaration-driven, never guessed.
- **Role references [decided: via relationship facts]**: "my dentist" /
  "my boss" resolve through the relationship fact (`dentist_of`,
  `employer`) **valid at the note's time** — never static aliases, so a
  provider or job change can't silently misattribute later notes. No such
  fact at that time → review inbox. Kinship terms ("Mom") remain ordinary
  stable aliases.
- **Negative knowledge**: rejecting a merge proposal writes a permanent
  `distinct_from` edge — never re-proposed, and a hard constraint for the
  disambiguator. Rejections teach as much as confirmations.
- **Split detection** *(designed, unbuilt)*: conflicting `attribute` facts on
  one entity (two birthdays) are evidence of a hidden two-people merge — the
  right answer there is a **split**, not a supersession, and mention-level
  provenance makes the split a re-resolution of spans rather than archaeology.
  Until it exists, `decide()` makes the newest value live and the note's
  conversation asks the owner (§8 O15) — the split is the answer he may give.
- **Same-name coexistence [decided: rejected — conservative collision wins].**
  Letting two live entities share a normalized name, auto-distinguished by
  context, was evaluated (multi-agent research + red-team) and rejected for
  this single-user system. The exact-match gate (`entities.resolve_entity`:
  one match auto-links, 2+ → no link, and the candidates named to whoever asked) already
  satisfies the intent — "don't misattribute when two same-named people
  exist" — more safely than coexistence would. The **agent's own `existing`
  resolution is held to this same gate**: `_resolve_from_intent` withholds a
  same-name `existing` override (surface matching 2+ live entities) so it falls
  through to the deterministic resolver and its collision card — the agent can
  never commit a per-run bare-name guess the resolver itself would refuse
  (integrate-v13 pairs a mechanical-counting prompt with this engine backstop).
  Coexistence is a net loss
  here: re-analysis rebuilds mentions wholesale with no pinned routing, so
  resolving a bare name through the LLM would be **non-deterministic across
  re-runs** (a silent flip — the one outcome no layer may produce); the
  "retro-recheck" of bare first names would fan one new common name out into
  a notice per historical mention (worse than one deduped refusal at the surface);
  feeding `distinct_from` to the per-mention disambiguator is a no-op (it
  picks one entity per mention — `distinct_from` only constrains *merges*,
  where it is already enforced); and `_exact_matches` being domain-blind is
  load-bearing, not a leak (declared-name collision needs cross-domain
  visibility). The only correction worth building is the **human-initiated
  split** (above) — never an auto-minted second entity. So "bare-first-name
  retro-recheck" and "layer-3 `distinct_from`" are moot *by design*; the
  auto-link half of the bare-first-names rule stands, the retro-recheck half
  is superseded by the collision card.

## Domains and the firewall

- Every fact, entity, mention, and derived chunk carries a domain and sits
  under the standard `has_domain_scope` RLS policy.
- **Mixed-domain notes [decided: split]**: analysis derives per-domain
  chunks from a mixed note; citations always point at a chunk in the
  *fact's own domain*, so no citation ever crosses the firewall and the
  RLS test for it is straightforward. The original note remains the source
  of truth in its capture domain; derived chunks reference their spans.
- Classification bias is asymmetric: misclassifying *into* health/finance
  is cheap; *out of* them is a leak. Domain can ratchet **up** without
  review, never down. Health/finance keywords block `general` assignment
  without review. Titles and tags are generated per-domain-content so a
  note list never leaks a sensitive auto-title.
- **The floor is matched on the predicate's MEANING, not its spelling.**
  `domain_floor` keys ~45 clearly-sensitive predicates to the domain they
  force, and its table is written in canonical camelCase — the spelling the deleted
  `note.extract` prompt taught, and still the registry's. That was sufficient while the
  prompt was the only writer; it is not now that the note-conversation agent writes
  predicates through `close_reading`, where the natural spelling is snake_case.
  So the lookup strips separators and case (`blood_pressure`,
  `Blood Pressure` and `bloodPressure` are one predicate) and a dotted path
  falls back to its base segment (`bloodPressure.systolic` floors as
  `bloodPressure` does). Both rules only ever ADD a floor. This is what
  D18 of `docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md` actually rests on:
  the agent has no `domain` field and never will (the firewall red-team
  rule) — it chooses a fact's domain only by choosing its PREDICATE, so the
  predicate lookup is the thing that has to hold, and a novel predicate the
  registry has never seen lands in the note's own domain, ratcheted.

## Privacy routing **[decided: everything on the box]**

Every model runs on the box: the `local` provider (the on-box gateway) is the only one, and
the cloud adapters (Anthropic, xAI) are gone (2026-12-19, owner: "get rid of the cloud
connections all together"). No note, fact or chat leaves the box for an LLM call. Grok Build
(the `grok` CLI in code mode), Grokipedia and the Anthropic-shaped `external_llm` endpoint
keep their names but all run on or read for the box's own models.

**Runtime routing overrides.** Per-task model selection and reasoning effort are
runtime-editable from the settings screen, persisted in `app.settings` under
`llm_task_overrides` (task → `{spec, reasoning_effort}`). The router reads this map on every
call and merges it at the **highest** precedence — **DB override > env pin
(`JBRAIN_LLM_TASKS`) > a routed strength tier (`JBRAIN_LLM_TIERS`) > the chat model
(`agent.turn`) > the box default** — so the screen is the live control surface and takes
effect without a restart. A task nobody routed follows `agent.turn`, the model the WarmKeeper
holds warm, so no task loads a second model unasked — except a task that sends images, which
skips a chat model that cannot see for the box's vision model (`box_vision_model`). The box
default (`box_default_model`) is the most capable provisioned standard-engine model
(tool-calling first, then the largest). A stored pick dropped for naming a retired provider
takes its reasoning effort with it. `reasoning_effort` (`none|low|medium|high`) is
sent only to a reasoning-capable model (`local_catalog.REASONING_SERVED_MODELS`). A malformed
stored override is ignored on read, and one naming a retired provider (`xai:`, `anthropic:`)
is dropped with a warning — in the store, the env pins and a per-call pick alike — so a box
upgraded from the cloud era boots and runs on its own models. Exposed via `GET`/`PUT
/api/settings/llm`.

**The engine's one reasoning level.** Every local route runs on the engine's one model (Gufo,
`../plans/GUFO_ONLY_ENGINE_PLAN.md`), and every task there runs at ONE level: the owner's pick,
else the model's own default put on the wire as a level (Qwen's recommended thinking; owner,
2026-12-23: the model is fast enough that a lighter level for a title, a click or a caption
bought nothing but a worse answer). It replaces the Standard bucket's effort above, so the low
bucket no longer runs light on the engine; a per-call `effort_override` (an agent turn's picked
level, GrowBot's dial) still wins, and a Coder session carries the same level through its
model route (`coder/llm_route.py`), which replaces any reasoning field the sandbox sent. The pick is the `tier`-scoped row
keyed `all` in `app.llm_engine_effort` (owner-only RLS, jmolt denied), read through a
5-second cache the api's own writes invalidate (`jbrain.llm.engine_effort.level_on`); a stored
level the model no longer takes reads as unset. The per-task and per-tier rows that table also
held are no longer read, and the first write of the one level clears them. The load-time
warm-up folds in the same level so its prompt prefix matches a routed turn. Read in the
snapshot's `engine_efforts` (`level`, `effective`); written with `PUT
/api/settings/llm/engine-thinking/{engine}` `{"level": str | null}`. The same card holds the
engine's **replay of earlier thinking**: whether its model, when its template takes it
(`LocalModel.preserves_reasoning`: Flash-Next and Qwen4), is shown every step's own reasoning
again. On by default, stored as the engines turned off (`llm_engine_replay_off` in
`app.settings`, so a box that never set it reads on), read through the same cache, and written
with `PUT /api/settings/llm/engine-replay/{engine}` `{"on": bool}`.

## Reprocessing and corrections

- Re-extraction (model/prompt upgrade) **upserts on the structural identity
  key**: same key → update rendering in place, re-anchoring the citation on
  the note's current chunks; key gone → `retracted_by_reextraction` (not a
  conflict, no inbox noise); new key → insert. `prompt_version` makes corpus
  re-runs a planned, budgeted migration. Re-anchoring is not cosmetic: a
  re-ingest *replaces* the note's chunks and `facts.chunk_id` is
  `ON DELETE SET NULL`, so a refresh that left it alone would strand the fact
  with no citation — and the wiki builder INNER JOINs chunks, so the article
  would rebuild without it, silently. (Since `jbrain.ingest.carryover`, a chunk
  that comes back unchanged keeps its row and a replaced one hands its
  references over, so most re-ingests no longer null anything. This re-anchor
  is still the backstop for the cases carry-over declines — a rewritten body, a
  domain move — and for a fact whose identity key moved between chunks.)
  **Every** in-place path re-anchors — the
  refresh, the interval close, the held-row refresh, and a relationship's
  derived shadow, which nothing else would ever re-link because the retraction
  sweep deliberately skips derived rows. Only a fact THIS note owns is
  re-anchored; an in-place update landing on another note's fact leaves that
  note's citation to its own re-integration.
- The note's **mentions** are upserted incrementally, keyed on (chunk, span,
  entity) — not (chunk, span), which is not unique: `_locate` anchors every
  surface it cannot find at the same zero-width span, and two mentions may share
  one surface. The reconcile that drops what is no longer asserted runs in
  `settle_note`, over the union of every pass's ids, for the same reason the
  fact sweep does. A re-asserted row keeps its id, so re-analysis no longer
  churns the co-mention spine, an un-merge can still replay stored
  `mention_ids` across an intervening re-analysis, and `created_at` is now
  first-link time rather than last-re-analysis time (which changes the
  entity page's mention ordering to a stable one). A re-run that re-asserts
  the same mentions writes nothing at all, so it no longer re-dirties every
  mentioned entity's article — `confidence` is compared with a tolerance to
  make that true, since the column is `real` and a resolver's float64 never
  round-trips exactly.
- **Re-run = the same incremental pass [decided]**, on demand via
  `POST /api/notes/{id}/analyze` (202 + job id, a plain `note_converse` job; 409 while a
  pass is already queued/running, while one is parked on a question, or while ingest/OCR
  will run one anyway — the gate owns that sequencing). The retraction sweep
  carries two repairs so a re-run leaves a coherent graph: a retracted fact
  must not keep another fact superseded — survivors re-attach to the first
  non-retracted transitive supersessor or are restored (active, link
  cleared, SCD-2 close reopened when it came from the retracted fact), the
  same chain repair note deletion runs — and **open** review cards
  referencing a retracted fact, plus open ambiguous-mention cards for names
  the re-extraction no longer references, are retired. Resolved and
  dismissed items are human history and survive any re-run; pinned facts
  never enter the sweep at all. **Full unwind-on-re-run was rejected
  [decided]**: purge stays a deletion-only privilege of note deletion,
  because tearing the note's artifacts down to replay them would discard
  exactly what incremental repair preserves — pins, resolution history, and
  the cross-note supersession evidence other notes' facts hang off.
- **The corpus rebuild sweep is the one exception to that, and it is an
  operator instrument, not a re-run path.** `jbrain.analysis.rebuild` re-derives
  the WHOLE graph from the notes while keeping the notes — the acceptance check
  on a pipeline change, and the rollback lever, that Ops → Reset (which drops
  the schema and takes the notes with it) could never be. It reuses the purge's
  destructive half with five exemptions that answer two of the rejection's
  three worries: **the facts a human verdict rests on survive** — the pinned
  row, the chain it superseded, and every fact a review item that OUTLIVES the
  purge names, which no supersession walk can reach because resolving a card
  writes no chain edge at all (it pins the winner and retracts the loser, and
  a rejected `low_confidence_inference` only retracts); **only open review
  items are retired**, so resolved, dismissed and *deferred* history stands —
  and it stands with its facts, since a card whose payload was purged is a
  dangling pointer whose reopen silently no-ops; agent episodes are untouched,
  since nothing re-derives them; **note conversations** are untouched for the
  same reason and one stronger, in that a thread holds the owner's answers to
  the agent's clarification questions, which no re-derive from the notes can
  reconstruct, and destroying one would orphan a question still waiting in the
  notes inbox; and the notes' **clarification blocks** are untouched, since
  they are source the owner typed and the whole premise of the sweep is
  re-deriving *from* the notes — a rebuild that took them would break
  re-derivability corpus-wide and silently. Both halves of "a review item that
  outlives the purge" are **derived, never enumerated**: the statuses are the
  complement of the one status the purge deletes, and the payload keys are the
  single list (`fact_id`, `fact_a`, `fact_b`, `source_fact_id`) that the
  card-delete reads too — taken kind by kind from every kind the `review_items`
  CHECK admits (including `inverse_proposal`, which is filed outside
  `decide()`'s `review_kind` and names its fact by `source_fact_id`), so a
  `fact_id` kind or a parked card cannot be missed the way an
  enumerated-from-the-bug-report list missed both.
  **A card's payload is not the only way it names a row.** A settled resolution
  records the ids it MOVED in `resolution->'effects'` — `mention_ids`,
  `fact_ids`, `object_fact_ids` for a merge fold, `fact_ids` for a predicate
  remap — and a reopen replays exactly those ids, one UPDATE each. A
  `merge_proposal` payload holds two ENTITY ids and nothing else, so a
  payload-only spare set spares none of them: the reopen would restore the
  entity row (from the recorded prior status, a value) while moving zero
  mentions and zero facts. A half un-merge, silent, and worse than a clean
  no-op. So those id arrays are a second spare arm, and the entity-mention wipe
  is conditional on it for the same reason the fact delete is — a replay finds
  rows by id or not at all. (The purge is that promise's first half; whether a
  later re-analysis of the note preserves the mention ids it re-asserts is the
  mention writer's own contract.)
  Sparing is only half of what
  keeps a settled decision settled: `decide()` filters retracted rows out of
  its live set, so it also takes a **retracted twin as a re-extraction** and
  refreshes it in place, rather than inserting a fresh active twin — without
  which one rebuild files one collision card per settled decision, corpus-wide.
  Two things can make a retracted row a settled verdict rather than the
  machine's own `retracted_by_reextraction` (which must still resurrect when
  its key comes back): a **pinned head** beside it, or the resolution's own
  recorded **`{"action": "retracted"}` effect** naming it. The second arm is
  not redundant — a `low_confidence_inference` REJECT retracts and pins
  *nothing*, so a pinned-head-only guard silently re-mints the value the owner
  rejected as a fresh active row with no card filed. The effect is also the
  honest discriminator: it is the decision itself, recorded, not an inference
  from a neighboring row. Either way the match is on value AND
  exact `valid_from`, so validity drift on re-extraction still falls through to
  the re-flag; that limit is inherent, not a gap in the spare set. The third
  worry stands unanswered and is
  inherent to a rebuild: **cross-note supersession chains that reach no pin are
  dissolved and re-derived.**
  **The re-derive drives BOTH producers.** A health `Records` note's facts come
  from the generic LLM extraction *and* from the deterministic EMR parsers
  (`emr_parse`), which are what turn a lab PDF into cited analyte readings; both
  fan out from one `note.ingested` at ingest, and only the first had a re-drive
  path. Re-queuing integration alone would hand back a rebuilt medical record
  holding only the LLM's read of it, silently — so the sweep re-enqueues
  `emr_parse` for every note still matching stage 2's markers, and the drain
  waits on that job too before chaining the wiki repair. It is enqueued
  directly rather than by re-emitting `note.ingested`, which would claim the
  chunks were rebuilt, give integration a second producer beside the sweep's own
  drain, and put stage 1 back in scope. No ordering is promised between the two
  passes and none is at ingest either; the Layer-2 location firewall is a
  property of the parser's own lowering, so re-driving restores it for exactly
  the facts it ever covered — it never guarded the generic extraction.
  It runs one transaction per note from a durable
  cursor, so it is resumable, and it **chains into a three-job wiki repair** —
  `wiki_prune` first (only it can archive an article whose `entity_ref` the
  sweep orphaned; `wiki_rebuild` iterates those very refs and so cannot repair
  a dead one), then `wiki_rebuild` to re-derive survivors and restore their
  citations, then `wiki_refresh` for entities the re-derivation newly minted,
  which have no article row for `wiki_rebuild` to visit. Without that repair a
  graph re-derive degrades every published revision to chunk-only claims
  (`wiki_citations.fact_id` is ON DELETE SET NULL) and orphans articles to dead
  entity ids (`wiki_articles.entity_ref` is a soft ref with no FK). It is fired from
  Ops → Automations ("Run now" on the `graph_rebuild_start` trigger) and
  reports progress on its run; a recurring drain schedule resumes a run
  stranded by a restart. Never automatic, never scheduled to start itself.
- **Human decisions are pinned overrides**: review-inbox resolutions,
  entity merges/rejections, domain corrections, and tag fixes survive any
  reprocessing; auto-supersession cannot override a pinned fact, only
  re-flag it.
- Doctrine split: *prose* (wiki) is corrected via correction notes;
  *structured pipeline outputs* (tags, domains, entity links, fact status)
  are corrected directly in the review inbox. A correction note's "elevated
  weight" is implemented as pinning the facts it asserts.
- **Where that elevation lives**: the note's own agent conversation, not the
  arbiter. `agent/graphwritetools.NoteTarget.is_correction` reads
  `notes.provenance == 'owner_correction'` (the four owner-gated producers:
  `file_correction`, `POST /api/wiki/{id}/corrections`,
  `POST /api/review/{id}/correction`, and the lint card's `correct` verb), and
  `_assert_one` sets `ExtractedFact.correction` on a fact the correction note's
  own text ATTESTS — full weight, force-supersede + pin through
  `supersession.decide()`. An INFERRED fact in a correction note is **not**
  elevated, and **nor is one read on a reply turn whose words never reached the
  note** (`AGENT_INGEST_REWRITE.md` R3's third review): attestation is a span
  check on the note's chunks, never a check that the quoted line supports the
  value, so a reply pairing a real line of the note with a value the owner typed
  only into the thread would otherwise mint a row at confidence 1.0 that no
  sweep, no later note and no correction note could ever reach. That element
  still commits — unpinned, falsifiable, and swept by the next clean reading,
  rather than being a permanent wrong row. (Which turn that IS narrowed with
  migration 0203: an unprompted reply files an `addition` block, so its words are
  the note's text and the elevation applies to it normally. What reaches the gate
  is an answer that could not be placed, or an append that failed.)
  This is the rule `arbiter.plan_intent(correction=True)` implemented, ported unchanged
  off `integrate_note` ahead of its deletion (R4) and now living in
  `graphwritetools.NoteTarget.is_correction`. Nothing about it is model-facing:
  `assert_fact` has no `correction` field and the capture API has no
  `provenance` field.
- Contested (flagged-and-unreviewed) facts are **held out of wiki builds**;
  the wiki never publishes an unreviewed supersession.
- The pipeline records per-note stage state so retries are idempotent and a
  worker crash never double-extracts (full engine arrives Phase 5; Phase 3
  ships the minimal watermark).

## Attachments: the analysis dispatcher

Every attachment flows through a media-type **dispatcher** that routes to a
registered tool chain; every tool implements the same extractor interface,
so backends are config, not code:

| media | chain |
|---|---|
| `text/*` | decode |
| `application/pdf` | per-page text layer (PyMuPDF); pages without one render to images → image chain |
| `image/*` | OCR (vision-LLM via the adapter, cross-validated by the deterministic RapidOCR sidecar) **and** captioning (vision-LLM) as separate products |
| `video/*` | ffmpeg → audio track → transcription backend; keyframes → image chain (fast-follow; needs ffmpeg) |
| `audio/*` | **shipped:** Parakeet (English only) on the on-box tts-stt server, an async `transcribe_attachment` job → `kind='transcript'` cache row (docs/plans/PARAKEET_STT_PLAN.md) |

Extractors return **provenanced segments**: source anchor (page, frame
time, audio range), kind (`text-layer | ocr | transcript | caption`),
tool+version, confidence. Chunks built from segments inherit the anchor, so
citations can point at *"video X @ 02:13"*, and re-analysis after a tool
upgrade is a targeted job over the old tool's segments — same philosophy as
re-embedding and re-extraction.

Dispatcher-level policy: per-domain backend routing (rides the privacy
routing axis — sensitive-domain media can be pinned to local tools), and
per-task size/cost budgets with a sample-or-summarize fallback for large
media. Phase mapping: Phase 2 ships the dispatcher + text/PDF chains;
Phase 3 adds vision backends (they require the LLM adapter); audio
transcription is now shipped on Parakeet in the on-box tts-stt server (English
only; the model loads on demand and unloads when idle), mirroring the OCR job
— not a synchronous extractor, since it is a slow call. It is on whenever
`brain_tts_url` is set (`settings.stt_url` derives from it); video
transcription (ffmpeg → audio) shipped with it.

The image chain [decided: per-attachment on-demand run; the description kind rides
`'caption'`] makes one `vision.ocr` transcription call plus one `vision.caption` call
producing a salient multi-sentence description the fact pipeline mines [decided: the
description states the information itself — names, dates, quantities, relationships,
states, one sentence per distinct detail — never a narration of the medium ("a screenshot
showing…") or its UI chrome]. There is no mode: the text-only `image_analysis_mode` was cut
in the settings sweep (W3), and a stored value or a queued job's `mode` is ignored.
`POST /attachments/{id}/analyze` enqueues one attachment (also the re-run path — the
handler re-describes via delete+insert of the caption row and re-runs OCR only if its cache
row is missing, then re-ingests).
Confidence caps are unchanged: OCR 0.7, description 0.6.

**Dual-engine OCR cross-validation** (`../plans/RAPIDOCR_PLAN.md`): the
`vision.ocr` call now runs alongside the deterministic **RapidOCR** sidecar
(`asyncio.gather`), and **both** readings are stored as `kind='ocr'` rows,
distinguished by `tool` (`rapidocr` vs the VLM's `provider:model`). The chunker
(`image_segments`) prefers the **VLM** row per anchor — falling back to RapidOCR
only when the model read nothing — and divergence is logged (`ocr.crosscheck`
agreement). It preferred RapidOCR until 2026-12-28; the owner's stored pairs
(nutrition labels, appointment screenshots, a visit summary) had the vision model
equal or ahead on every one, while RapidOCR fused words, misread digits
("Cholesterol Oig") and scrambled two-column labels into facts. A VLM reply that
is only a "no legible text" sentence counts as empty, both when stored and when an
older cached row is read, so it cannot outrank a real reading. Both
rows keep the **0.7 cap regardless of engine** — the cross-check raises trust in
the string, never a fact's auto-supersede power. A sidecar that's off/unreachable
degrades to VLM-only; the cross-check never fails the OCR job.

**Analysis gating [decided: keyed on outstanding vision work]**: ingest emits
`note.ingested` (which the dispatcher resolves to `note_converse`) only when no
`ocr_attachment` job is queued or running for ANY of the note's attachments and the run
enqueued none — so an image note is READ once, *with* its OCR text (the OCR handler's
re-ingest re-emits), never a blind body-only pass plus a re-run. The gate keys on outstanding **work**, never on extract kinds or
the image-analysis mode: flipping ocr→full on an already-cached attachment
enqueues no job and must not block — captions then arrive only via the
on-demand endpoint, which is intended. A queued analyze job dedups a second
enqueue; a *running* one does not (it may have read stale chunks — a fresh
pass must follow). Two escape hatches keep the gate from stranding a note
unanalyzed: oversized images are skipped at enqueue with no cache row, so
they are never outstanding and never block; and an OCR job that exhausts
its retries falls back to enqueueing **body-only analysis** directly (the
failed job row stays the durable record — a re-ingest would just re-enqueue
OCR and loop). The startup backfill respects the same gate. Embedding is
never gated: capture-to-searchable still waits on nothing.

**Capture-race gate [decided: keyed on client-declared attachment intent].**
Capture posts the note and its attachments as **separate requests** (the offline
outbox: `POST /notes`, then a `POST /notes/{id}/attachments` per file), so the
first ingest can run *before* a promised image has uploaded — seeing zero
attachments and no outstanding OCR, the work-gate above has nothing to hold on,
so it would emit `note.ingested`, drive a blind body-only extraction, and (once
the image lands and OCRs) redo it — the exact double-pass the gate exists to
prevent, plus a ~minutes window showing the wrong analysis. The client knows at
create time how many files follow, so `POST /notes` carries an
**`attachments_expected`** count (`notes.attachments_expected`, migration 0154);
ingest defers the emit until at least that many attachments are present. The
uploading attachment's own ingest re-drives it once they land (then the OCR work
gate takes over), so an image note is still extracted **once, with its OCR text**.
The integration reconciler (`backfill_pending_integration`) honors the same wait —
else it would body-only integrate during the upload window and defeat the gate —
bounded by a **settle window** (`INTEGRATION_ATTACHMENT_SETTLE_SECONDS`) so a
promised attachment that never arrives (a failed upload) integrates on what it has
rather than stranding. That window is measured from **`notes.received_at`**, the
server's receipt instant — never `created_at`, which is the *client's* capture time
(the offline outbox flushes later), so a note captured yesterday and flushed now
would arrive already past its own window and defeat the gate in exactly the case it
exists for. Absent/0 (a plain note, or a client that doesn't send the hint) =
today's immediate behavior; the common no-attachment path is never delayed.

Guards on what extraction feeds the fact pipeline: structured
medical/financial documents are *detected and routed* (deferred to the
Phase 7 typed parsers) rather than free-extracted into hundreds of facts;
facts derived from OCR carry reduced confidence, and a low-confidence fact
never auto-supersedes a more-confident prior — `supersession.decide()` parks it
in `pending_review` behind a `low_confidence` card instead. That guard keys on
the model's **self-confidence** (threaded as `ExtractedFact.self_confidence` →
`Candidate.self_confidence`), not the deterministic plan weight: the weight
model grants a surface-attested fact its full ceiling regardless of how unsure
the model was about the *read*, so the self-report is what protects a confident
prior from a blurry OCR value.

## Model routing & cost

| task | tier |
|---|---|
| `agent.turn` (the note conversation's own turn) | strong |
| `entity.disambiguate` (batched, only uncertain mentions) | cheap |
| `fact.adjudicate` (batched, only retrieved candidates) | cheap |
| `correction_note.extract` | strong |
| `vision.ocr` / `vision.caption` (P3 image backend) | strong (vision) |
| embeddings | local container |

**Provider routing [decided]**: every task is individually configurable to any
provisioned on-box model; with nothing picked, a task follows the chat model, and the chat
model is the box default (above). **Vision-LLM is the first OCR backend [decided]** —
Tesseract remains a later config option on the dispatcher's routing axis.

**Tiers track prompt strength**: tasks carry their prompt `strength:` (high / low / vision)
in the API. The settings screen no longer shows routing tiers (2026-12-23): Gufo serves every
local task at one thinking level, so the per-tier picks described nothing that ran.

**On-box models [required]**: with no cloud provider, a box needs local hosting to run any
LLM task. The installer offers it with a default of yes (`JBRAIN_LOCAL_LLM_ENABLED` itself
still defaults off in config, and a box with it off has no models: the settings screen lists
none). Enabling it at install (or `jbrain enable-local-models`) provisions a
curated set from `jbrain.llm.local_catalog` and starts the on-box engine. Since 2026-12-22
that is **Gufo alone** (`../plans/GUFO_ONLY_ENGINE_PLAN.md`): the `gufo` service, Gufo (ROCm)
under llama-swap, serving Qwen4-35B-A3B and Qwen3.8-Flash-Next; the llama.cpp gateway built on
`kyuz0/amd-strix-halo-toolboxes` and its `LOCAL_LLM_BASE` are retired, with no fallback engine.
Host prerequisites the image can't supply: **kernel ≥ 6.18.4** (older has a gfx1151
stability bug) and avoid `linux-firmware-20251125` (breaks ROCm). The optional
`scripts/strix-halo-host-setup.sh` (`jbrain strix-halo-host-setup`) applies the
host tweaks from strix-halo-toolboxes.com — kernel params
(`amdgpu.gttsize`/`ttm.pages_limit`/`amd_iommu=off` for the ~124GB unified pool),
GPU device permissions, and a `tuned` perf profile — and is never run by the
installer (it edits GRUB and needs a reboot). The catalog is
the single source of truth — the settings screen surfaces enabled models as
routing choices (vision tasks filter to vision-capable ones) and
`scripts/local-llm-setup.sh` reads its JSON manifest to download weights. Routing stays a
deliberate per-task/tier choice.

**Token accounting [decided]**: every adapter call persists a usage row
(`llm_usage`: task, provider, model, input/output tokens, the share of input served
from the prompt cache, timestamp) —
written fire-and-forget so accounting can never fail or slow a call.
Owner-only RLS (telemetry, not domain data; still gets the standard
isolation test). The ledger is append-only and never pruned, so it is the
lifetime ground truth. Surfaced live on the LLM Settings screen as an **AI
usage card**: today / this month / all-time totals with per-task breakdown,
aggregated at query time, each showing its cached tokens beside the input they are part
of (rows from before the ledger kept them read 0 and show no cached figure). The today/month buckets roll over at the owner's
local midnight (SQL `AT TIME ZONE` against `owner_timezone`, degrading to UTC
when unset); the all-time total is a full-ledger `SUM` bounded by no window.

**Cost estimates [decided]**: the card can show estimated dollars alongside tokens, computed
at query time from a config price table (`JBRAIN_LLM_PRICES` JSON of `provider:model` → $/M
input, $/M output). It ships empty — every model runs on the box, so there is no per-token
bill — and a model missing from the table shows tokens only, never a guessed price.

One `agent.turn` per pass (the conversation reads the whole note in one thread) + up to
two conditional cheap calls per note; ~5–7k tokens for a plain note. Conflict detection is bounded by candidate retrieval (SQL identity match, else
pgvector top-k scoped to same entity+domain+kind) — never corpus-wide comparison.
Concurrent offline-sync bursts serialize per (entity, predicate) to keep supersession
chains deterministic. Over-reading is the known quality risk, bounded twice: the tools
clamp their own batches and SAY SO (`close_reading` takes 8 facts a call and reports what
it dropped), and a soft cap on facts-per-note that **scales with note length**
(`prompt.fact_cap`: a word-count proxy clamped to `[MIN_FACTS, MAX_FACTS]`) is enforced
wherever a payload is parsed into an `Extraction`.

**`extraction_truncated` is now the EMR importer's card alone.** When a per-note budget
clipped the tail (`dropped_facts > 0`), the pipeline filed an informational review card so
the loss was visible rather than silent — dismiss-only, since it wrote no graph state, and
retired automatically when a larger-budget re-run fit. `settle_note` still files and
retires it, for the producer that reaches that seam. The conversation does not: a clamped
reading is reported to the agent in the tool's own result text and to the owner in the
note's thread (one channel), and a clamped pass does not sweep at all.

**Long input.** The chunk-level map-reduce that split a long note into token-bounded
groups, extracted each in its own `note.extract` call and merged them
(`prompt.group_texts`, `extraction.merge_extractions`) went with the prompt in R4. The
conversation reads the note as one text and paces itself across calls instead: six
`close_reading` calls of eight facts is its ceiling, and the handler reports every clamp.

**The note the agent reads includes its attachments' machine-read text**
(`converse.note_text`), and this is the *input* guarantee behind the ingest-level
capture-race gate above: the gate ensures the OCR text is present for the ONE pass, and
`note_text` ensures the pass is handed it. Body first, then one block per attachment
extract, each behind its `prompt_block` marker (`[ocr from receipt.png]`,
`[low-confidence transcript from memo.wav]`) — which is the only thing in the text that
says these words were read by a machine, and what the persona is taught to discount. The
blocks ride INSIDE the untrusted note fence with the body: text read off a photograph is
the most attacker-controllable input on the box.

That text comes from two stores, and both are read. `attachment_extracts` holds what a
MODEL read (OCR, caption, transcript), deduped by the SAME `ingest.extract.image_segments`
the chunk builder reads it with — dual-engine OCR persists two `ocr` rows per source
anchor, and one engine's transcription per anchor reaches the prompt, so a scanned PDF
still contributes every page and turn 0 never quotes words that exist in no chunk. A PDF
carrying its own text layer is never OCR'd and a `text/*` file was never an OCR candidate,
so a lab report, a statement, a lease or a `.md` file has no extract row at all and its
words exist only as chunks — `notes.list_text_layer` is that half (`text-layer` chunks, in
`seq` order, so a PDF reads page by page). It is consulted per attachment and only where
the vision cache gave that attachment nothing, which is what keeps an attachment from
being read into the prompt twice; both halves spend the one shared budget below, in
attachment order — an order the `Note.attachments` relationship pins (`created_at`, then
`id`), because which document the cap truncates must not vary run to run.

**Capped, and the cut says so** (`MAX_ATTACHMENT_TEXT_CHARS`). The deleted path bounded
this by FANNING OUT; a conversation has one turn 0 and cannot, so the bound is a cap. Its
absence would let the largest input on the box — a decrypted medical PDF, OCR'd page by
page — take the whole context window and fail the pass. When it bites, a line inside the
fence names how many blocks were cut and says the rest was not read: a reading over text
the model never saw omits facts, and this producer's sweep acts on omission.

*What this replaced, and why the shape changed.* One shared extraction call used to give
every source's blocks a SINGLE fact budget, so a content-rich attachment could crowd the
note body's own first-party facts out of it entirely — the observed failure where a note
reading *"car loan for the Kia, attached as an image"* lost its `owns → car loan` /
`owns → Kia` edges the moment an unrelated card image's OCR was present. That was a
**sole-source-of-truth** violation, and the fix was per-source grouping: one call per
source, each with its own budget. The conversation has no per-call fact budget to crowd —
it reads the whole note, body first, and decides what the note says — so the guarantee
survives without the fan-out, and a note with attachments costs one turn rather than N+1
calls.

**Enumerated and symmetric relationships [decided: one edge per individual,
never a sentence-valued attribute].** "I have four daughters, A, B, C and D"
must emit a separate relationship edge per named child (each its own
`object_entity_ref`), not one edge to the first-named with the rest left as
bare mentions — the prompt teaches the fan-out and the dedup key (which
includes `object_entity_ref`) keeps the distinct edges. A relationship between
two named people is always a `relationship` edge, never an `attribute` whose
value restates the sentence ("Tamsin and Quorra are identical twins" is
`Tamsin.sibling →twin Quorra`, not `twinStatus → "…the whole sentence…"`); the
reciprocity registry then materializes the symmetric mirror on the other
party's stream, and kinship (`children`/`parent`, alongside the existing
`parent_of`/`child_of`) reciprocates the same way.

## Review inbox integration

One generic `review_items` queue absorbs what the DETERMINISTIC producers cannot say to
anyone: fact conflicts, attribute collisions, entity-merge proposals, ambiguous mentions,
domain promotions/demotions, low-confidence extractions, fact-budget truncations
(`extraction_truncated`). Resolutions write pinned overrides and, where the fix is
prose-shaped, draft correction notes.

**What the queue is NOT is a second channel to the owner about his own note**
(`AGENT_INGEST_REWRITE.md` §2, R1b). Everything a person would call an inbox item about a
note they wrote reaches them as a message in that note's thread instead, because the agent
holding the note has what a card reader never has: the note's full text, the graph it just
read, and a channel back. So from the note conversation's write path the queue takes
firewall catches only — `domain_promotion`, `inverse_proposal`, the EMR location
firewall's card — beside the wiki linter's findings, which never start from a note at all.
The rest of the list above is still live because the whole-note analyzer and the EMR
importer still write through it, and it shrinks with them.

**Resolutions record their graph effects, and reopen reverses them
[decided: full unwind].** Each resolution writes an `effects` array into
the item's resolution jsonb capturing the prior state every write
destroyed: pins record the fact's prior status/pin/supersession link,
retractions the prior status, merges the tombstoned entity's prior state
plus the exact mention/fact row ids that were repointed (which is what
makes un-merge a replay, not span archaeology), domain moves the prior
domain and pin. Reopening a resolved or dismissed item reverses those
effects in the same transaction that re-queues it and stamps a
`reopened_at` marker into the jsonb (the UI's tombstone). The one
exception: permanent `distinct_from` edges survive reopen by doctrine — a
reopened merge-rejection re-queues the item but the edge stays, and the
reopen response says so. Dismissals record no effects; their reopen is a
bare re-queue. Reversing a *merge* effect carries the fold's scope rule: the
un-merge refuses a domain-narrowed session before reversing any effect at
all, so a refused reopen leaves the whole resolution intact rather than half
of it.

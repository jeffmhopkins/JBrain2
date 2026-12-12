# Traveller rules pack and book corpus: the formats

> **Status:** Living · **Last verified:** 2026-12-12 — a ship carries its armour, sensors and weapons for a space fight; the ship runs as a business (running costs, passengers, freight, mail and speculative trade) from typed pack tables; each appearance draft starts from a random look; a Traveller has a personality an AI seat plays them from; a Traveller shows an uploaded portrait on its sheet and seats; the finished sheet can rewrite the history; a term note's draft knows whether stay-or-leave is still open; an event's automatic promotion can be taken as the commission; a table roll can offer a set row or the lowest of several; every item on a sheet has an ⓘ; a draft can rewrite the owner's own words; a check's result clause is its own step, and failing a check made to avoid injury rolls one

How the owner's private Traveller data is shaped and loaded (`../plans/TRAVELLER_PLAN.md` §2,
wave T0). The data itself is the owner's own extraction from books he bought, so **none of it
is ever committed here**: it lives in his private `rpg-sources` repo and on his box. Every
example below is invented.

Code: `backend/src/jbrain/rpg/traveller/pack.py` (the pack and its library),
`backend/src/jbrain/rpg/traveller/books.py` (the corpus), `backend/src/jbrain/api/rpg_traveller.py`
(the routes).

## The rules pack (one YAML file)

Read like a setting pack: at most 4,000,000 characters, safe YAML (libyaml when the box has
it), no anchors or aliases, and anything that is not JSON-shaped refused (a YAML date becomes
text, an integer key a string). A pack is marked private, so a prompt fences it as data.

```yaml
kind: rules                # always "rules"; a setting pack goes to /settings
ruleset: traveller
id: starwright_rules       # 2 to 40 of [a-z0-9_], starting with a letter
name: Starwright Rules
edition: "2031"            # optional
credit: An invented pack.  # optional, ≤ 800 characters

glossary:                  # the info boxes' text and the referee's term bound
  - id: fold_drive         # 1 to 64 of [a-z0-9_]; unique
    term: Fold drive
    aka: [fold, F-drive]   # optional; every term and aka names one entry only
    kind: tech             # term | rule | tech | skill | characteristic | career |
                           # item | ship | world | trade
    summary: Moves a ship between systems in a week.   # our own words, ≤ 800 characters
    pages: "12-13"         # "56", "56-57" or "56, 60-61"
    see: [fold_limit]      # optional; ids of other entries

skills:
  - id: hull_welding
    name: Hull Welding     # unique by name in any case
    summary: Joining plates in vacuum.
    pages: "40"
    specialities:          # optional
      - {id: arc, name: Arc, summary: optional}

tables:                    # generic dice tables (draft, aging, injury, events, …)
  - id: mishap
    name: Mishap
    pages: "50"
    dice: 2D               # 1D, 2D, 3D+2, D3, D66, 2D-1, 2D-7+Size (up to three terms)
    rows:                  # rows may not overlap; a total no row covers reads as none
      - {roll: "2-", text: "…"}     # 2 or less
      - {roll: "3-6", text: "…"}
      - {roll: "7", text: "…"}
      - {roll: "12+", text: "…"}    # 12 or more
      # A row may carry typed fields beside its words, kept as `TableRow.fields`:
      # `effects` (as a career event's), and a draft row's `career` and `assignment`.

# Each of these is a list of entries with a unique `id`, a `name`, and an optional
# `summary` (≤ 800) and `pages`. T0 checks only that much; the wave that plays a section
# types it strictly (careers in T2, ships in T5).
education: []
careers: []
equipment: []
weapons: []
armour: []
vehicles: []
spacecraft: []
trade: []
packages: []               # skill packages: {id, name, pages, skills: [names]}
benefit_items: []          # benefits that are things ("Weapon", "Yacht"); see below
reference_tables: []       # tables read by lookup, not a roll (DM bands, difficulty, ranges);
                           # rows are free: labels and typed columns
```

A top-level key not listed here is refused, so a misspelt section fails at upload, not in play.

### Benefit items

A benefits-table entry whose name is a `benefit_items` entry is a thing, not a skill (a pack
with none falls back to the book's list). An entry with a `budget` is one the book gives as a
budget: rolling it holds a pending `item` until the player names the thing, from the pack's
priced `weapons`, `armour` or `equipment` within it. A repeat may instead raise one of
`repeat_skills`.

```yaml
benefit_items:
  - id: weapon
    name: Weapon
    budget: 1000                     # Cr, at most
    tl: 12                           # at most
    from: ["weapons:melee", "weapons:slug", armour]   # section, or section:category
    repeat_skills: [Melee, Gun Combat]                 # optional
  - {id: yacht, name: Yacht}         # a plain item: kept by name
  - {id: courier_ship, name: Courier Ship, spacecraft: courier}   # its ⓘ shows that ship
```

Every item on a sheet opens an ⓘ built from what the pack says of it (`creation.item_term`):
its `spacecraft` entry (by the item's `spacecraft` link or its own name) and its `weapons`,
`armour`, `equipment` or `vehicles` entry, each with its summary and key numbers; else its
glossary entry or the benefit item's `summary`; and, where neither of those spoke, the row of a
`reference_tables` table whose `benefit` names it ("As a benefit: ..."). An item the pack is
silent on has no box.

### Careers (shape agreed for T2)

Agreed with the threads building the pack and the engine on 2026-12-09; T2 types it.

```yaml
careers:
  - id: hauler
    name: Hauler
    pages: "60-62"
    summary: optional
    notes: free text for a career's own rules        # optional
    optional: psionics                                # only on an optional-rule career
    qualification: {characteristic: END, target: 6, dm_per_previous_career: -1}
    commission: {characteristic: SOC, target: 8}      # or null
    assignments:
      - id: long_haul
        name: Long haul
        summary: optional
        survival: {characteristic: END, target: 6}
        advancement: {characteristic: EDU, target: 7}
    skill_tables:                   # six entries each, rolled on 1D
      personal_development: ["+1 STR", "…"]
      service_skills: ["Hull Welding (arc)", "Star Reading", "…"]
      advanced_education: {min_edu: 10, entries: ["…"]}
      officer: ["…"]
      long_haul: ["…"]              # one table per assignment id
    ranks:                          # rank 0 to 6
      enlisted: [{rank: 0, title: optional, bonus: optional}]   # shared across assignments
      officer: ["…"]
      long_haul: ["…"]              # or per assignment
    mishaps: [{text: "…"}]          # six, rolled on 1D
    events:                         # "2" to "12", rolled on 2D
      "7": {text: "…", effects: [{gain: "Star Reading", level: 1}]}
    mustering_out: {cash: [7 values], benefits: [7 values]}
```

Characteristics are named `STR`, `DEX`, `END`, `INT`, `EDU` and `SOC`; a skill-table entry is a
skill name, a skill with its speciality (`"Hull Welding (arc)"`, `"(any)"`), or a characteristic
change (`"+1 DEX"`). An event's `effects` are filled only where unambiguous: `{gain, level}`,
`{dm_next, value}`, `{contact|ally|rival|enemy: n}`, `{roll: <table id>}` (with `or_result: n`
where the words offer that row instead of rolling, and `lowest_of: n` for "roll twice and
take the lower"; given either, the screen offers only those), `{lose_benefit: n}`,
`{ejected: true}`.

### Lookups the engine and referee use

`RulesPack.term(name)` finds a glossary entry by id, term or any aka, in any case.
`find_terms(q)` lists entries whose names start with `q`, then those that hold it.
`skill(name)` finds a skill by id or name, ignoring a speciality (`"hull welding (arc)"`).
`table(id).row(total)` reads a dice table. `section(name)` is a content section, keyed by id.

### Loading from a pack directory

`scripts/debug-connect.sh rpg-pack <dir>` loads a directory of the owner's private files through
the debug routes below. `<dir>/pack.json` names them, relative to `<dir>`:
`{"rules": [...yaml], "books": [...json], "settings": [...yaml]}`. The whole manifest is checked
first (only those keys, files inside `<dir>`), then the rules packs, books and settings load in
that order, since a setting names its rules pack. Each body is sent from disk, so a book of
megabytes is not limited by the shell. It prints each item's id, never its text, and stops at
the first refusal.

### Where a pack is kept

The box's blob store (namespace `rpg-rules`), indexed in `app.settings` under
`rpg_rules_packs` as `{pack id: sha256}`, at most 5 packs, parsed on first use after a restart.
A re-upload of the same id replaces it.

## A Traveller setting pack

A campaign pack is a setting pack (`rpg/setting.py`) with `ruleset: traveller` and
`rules_pack: <id>`; it has no playbooks. Its `ship` names the ship and may give its numbers,
each a whole number, and a `class`: a `spacecraft` entry's id in the rules pack, whose own
`tons`, `jump`, `thrust`, `hull`, `fuel`, `cargo`, `payment`, `maintenance` and `armour` fill
any the setting leaves out. A stat neither gives has no tile on the ship sheet. A space fight
(`traveller/space.py`) also reads the ship's `sensors` (its suite's grade: basic, civilian,
military, improved or advanced) and its `weapons`, each `{name, damage, range, mount}`: damage
dice, the longest range band (`any` for a missile) and the mount (turret by default, which
decides the Gunner speciality). The setting's are checked strictly; a spacecraft entry's that
don't read in that shape are passed over. Any other key is refused.

```yaml
ship:
  name: The Kettle
  class: kettle_hauler      # optional; a spacecraft id in the rules pack
  cargo: 50                 # optional; overrides the spacecraft's
  account: 2000             # optional; the ship's account when the campaign starts (Cr)
  sensors: civilian         # optional; read by a space fight
  weapons:                  # optional; read by a space fight
    - {name: Pulse laser, damage: 2D, range: short}
```

Each game reads the stats afresh (a corrected pack corrects the sheet) and carries what play
spent (fuel, hull, account, where the ship is) from the campaign. Two optional fields scope
what the referee may read of the GM-only books (T3):

```yaml
books: [starwright_adventure]        # the book ids read_book may read; default: [<setting id>]
starter_hooks:
  - id: opening
    title: The Opening
    pitch: …
    sections: ["Arrival, p4", "The dock, p5"]   # optional; read_book reads only these
```

A plot takes `sections` the same way. At most 40 of each; a book id is a pack id. A dice-pool
setting may not name `books`.

### What each UWP code means

The world card decodes a world's UWP digit by digit. The words for each code come from the
rules pack's optional `uwp` section, an entry per field (`starport`, `size`, `atmosphere`,
`hydrographics`, `population`, `government`, `law`, `tech`), in the owner's own words:

```yaml
uwp:
  - id: starport
    name: Starport
    codes: {A: "Excellent: refined fuel, shipyard", X: "None"}
```

A field with no entry shows its digit and name only. `GET /api/rpg/rules/{id}/uwp` serves them.

## Ship business (running costs, passengers, freight, mail, trade)

`rpg/traveller/trade.py` (the rules) and `rpg/traveller/business.py` (the referee's `cargo`,
`trade` and `upkeep` tools). Every number comes from the pack below; code holds only the
procedure. A table the pack leaves out refuses the step that needs it by name ("The rules pack
has no passage_rates table"), so a partly typed pack plays what it can. All values invented:

```yaml
tables:                                    # dice tables, read by the total rolled
  - id: passenger_traffic                  # 2D + the search check's Effect + traffic_dms
    name: Passenger Traffic
    pages: "90"
    dice: 2D
    rows:
      - {roll: "1-", text: "None.", passengers: "0"}      # how many passengers, as dice
      - {roll: "2-6", text: "Few.", passengers: "1D"}
      - {roll: "7+", text: "Many.", passengers: "3D"}
  - id: freight_traffic                    # the same, per lot size; `lots` is how many lots
    rows: [{roll: "4+", text: "Some.", lots: "1D"}, ...]
  - id: modified_price                     # 3D + Broker + trade-code DMs
    rows: [{roll: "6-12", text: "Fair.", purchase: 100, sale: 100}, ...]   # percents

reference_tables:
  - id: passage_rates                      # a row per jump distance, 1 to 6 parsecs
    name: Passage
    rows: [{parsecs: 1, high: 9000, middle: 5000, basic: 2000, low: 500, freight: 800}]
  - id: traffic_dms                        # every DM on a traffic roll, one row each
    name: Traffic DMs
    rows:
      # `applies`: passage classes (high middle basic low), lot sizes (major minor
      # incidental), mail, or the groups `passengers` / `freight`.
      - {id: big_port, applies: [passengers, freight], field: starport, codes: [A], dm: 2}
      - {id: crowded, applies: [passengers], field: population, min: 8, dm: 3}   # eHex values
      - {id: dear_berth, applies: [high], dm: -4}                    # no condition: always
      - {id: far, applies: [passengers, freight], per_parsec: -1}     # x (parsecs - 1)
      - {id: service, applies: [passengers], skill: Steward}          # the crew's best level
      - {id: danger, applies: [passengers], zone: amber, dm: 1}
      - {id: trade_world, applies: [freight], code: In, dm: 1}        # a trade code
      - {id: busy_mail, applies: [mail], freight_dm_min: 2, dm: 1}     # by the freight DM
      # A world condition reads the origin; add `world: destination` or `world: both`.
  - id: freight_lots                       # each lot size's tonnage, as dice
    rows: [{kind: major, tons: "1D x 10"}, {kind: minor, tons: "1D x 5"}, {kind: incidental, tons: "1D"}]
  - id: mail_rules                         # one row; optional, no mail without it
    rows: [{target: 12, containers: "1D", tons: 5, pay: 20000, armed_dm: 2}]
  - id: running_costs                      # monthly life support
    rows: [{id: person, monthly: 1000}, {id: low_berth, monthly: 100}, {id: stateroom, monthly: 500}]
  - id: crew_salaries                      # a hire's pay by role, unless agreed otherwise
    rows: [{role: Pilot, monthly: 6000}, {role: Steward, monthly: 2000}]

trade:                                     # the trade goods; an entry with no price is skipped
  - id: grain
    name: Grain
    availability: [Ag]                     # trade codes, or [All] for a common good
    tons: "1D x 10"                        # what one supplier has
    base_price: 500                        # Cr per ton
    purchase: {Ag: 3}                      # purchase DMs by trade code
    sale: {In: 2}                          # sale DMs by trade code
    illegal: false                         # optional
```

**How play runs it.** The world card's worlds carry `codes` (the book's, given to the `world`
tool, else derived from the UWP by the core rules' classifications) and `zone`. `cargo look`
needs the searcher's Average (8+) Broker, Carouse or Streetwise check in the same scene (its
Effect is the DM; one check serves one search, and a search the pack refuses spends none), then rolls each passage class and lot size and, where the
pack has it, mail. `trade goods` lists what a supplier at that world has (the common goods and
those its codes make), each lot's tonnage and its price per ton rolled on 3D + the dealer's
Broker DM + the world's best purchase DM - its best sale DM. `trade quote` rolls a buyer's
price the other way round, at another world than the lot was bought at. A market found at a
world and a buyer's quote for a lot there stand for a week of game time, so nothing is
re-rolled by asking again; each world keeps its own offers.
`cargo take` loads whole lots (all or none, within the hold and the free low berths; staterooms
are the referee's to judge),
`trade buy` pays from the ship's account (never past it), `cargo deliver` pays fares, freight
and mail on arrival, and `upkeep month` bills the payment, maintenance, life support (every
Traveller, hired hand and passenger aboard, low passengers at the low rate, plus staterooms)
and salaries, once per four weeks of game time; the account may go negative. World names, good
names and DM labels are kept to one line that can't open a prompt tag. A setting or spacecraft entry may give
`staterooms` and `low_berths` beside the other stats. The ship's `hold`, `passengers`,
`crew_hired` and `last_month` go back to the campaign with it; the game's `market` does not.

## The book corpus (one JSON per book)

```json
{
  "book": "starwright",
  "title": "The Starwright Book",
  "visibility": "rules",
  "sections": [{"section": "Fold drives", "pages": "12-13", "text": "…"}]
}
```

- `visibility` is `rules` (the core rulebook: players may read it) or `gm` (a campaign book:
  the referee's alone, because the owner is a player).
- Section names are unique in a book in any case, since the referee reads a section by name;
  at most 5,000 sections, 100,000 characters each and 6,000,000 a book (split a larger book in
  two), and at most 20 books on the box.
- An upload replaces the whole book in one transaction.

Tables `app.rpg_books` and `app.rpg_book_sections` (migration 0286), owner-only with FORCE
row-level security. Search is Postgres full text (`websearch_to_tsquery`, English), a section's
name weighted above its text. **Every read takes the visibilities it may see and defaults to
`rules`**: only the referee's own tools (T3) ask for `gm`, and no owner, guest or debug route
returns a line of a `gm` book.

## Routes

The owner (`/api/rpg`) and a debug token (`/api/debug/rpg`) both read:

| Route | Returns |
|---|---|
| `GET /rules` | Each pack's id, name, edition, credit and counts per section. |
| `GET /rules/{id}/glossary?q=&kind=` | The glossary, or the entries matching `q`, optionally of one kind. |
| `GET /rules/{id}/glossary/{name}` | One entry by id, term or aka (404 if none). |
| `GET /rules/{id}/skills` | The skill list with specialities. |
| `GET /books` | Each book's id, title, visibility, section count and size, never its text. |
| `GET /books/search?q=&book=&limit=` | Matching sections of `rules` books, with pages and a snippet. |

Only the debug token loads and removes (the data reaches the box from the owner's private
sources, never from a screen a guest can reach):

| Route | Does |
|---|---|
| `POST /rules` `{text}` | Loads or replaces a pack (201; 422 with the reason; 409 past 5 packs). |
| `DELETE /rules/{id}` | Forgets a pack (204; 404). |
| `POST /books` (the JSON above) | Loads or replaces a book (201; 422 with the reason). |
| `DELETE /books/{id}` | Removes a book and its sections (204; 404). |

### Character creation

`backend/src/jbrain/api/rpg_traveller_creation.py`, over `rpg/traveller/creation.py`. The owner
(`/api/rpg/traveller/characters`) and a debug token (`/api/debug/rpg/traveller/characters`)
both:

| Route | Does |
|---|---|
| `POST ""` `{name, pack}` | Starts a roster character with `ruleset: traveller` on a loaded pack (201; 422 if the pack isn't on the box). |
| `GET /{n}` | Where it stands: the step, the lifepath so far (UPP, skills, careers, the whole log: each entry's `term` is the term it belongs to, so leaving, mustering out and the choice of what comes next sit with the term they close, and what a finished life adds is numbered past its last term; a life saved before this is regrouped when read), `term_heads` (each term lived in a line, e.g. "Joined the Army (Infantry). Commissioned, promoted."), what the step offers (`options`), the step's glossary boxes (`help`), the sheet's glossary boxes (`glossary`), which steps roll (`rolls`), an open choice with its options (`pending`), the next check's target with every DM that roll applies (`check`, null when no roll will be made), and dice kept from a refused step (`held`). Training options carry each row's options as the engine parses them (`choices`); skill package entries say whether they ask for a speciality and whether they are taken. University's skills come as `choices`, one per speciality where a skill has them. Every view also carries `characteristics` (STR … SOC) and `skills` (by lower-case name): the pack's own box for each, so every one a screen shows opens its ⓘ. On the term step, `guide` explains each career, assignment and education from the pack's summaries, with this Traveller's chance at each roll. An open event carries `hints`: each sentence of the words the pack left untyped, with the actions it names (`event_check` with this Traveller's `chance`, or `adjust` args) and `when` (`success`, `failure` or null) for a step that follows a check; `own_skills` / `any_skills` for a "raise one of your skills" or "any skill" pick; a `convert` pick (`from` / `to` kinds) for "that Ally becomes an Enemy", with the Traveller's `associates` by index for `adjust` kind `convert_associate`; a bare "roll 2D" that the next sentence reads ("If you roll 2, ...") as an `event_check` with only a target, and that next step's `when`; a clause after a semicolon that names a check's result ("Roll EDU 8+ to avoid injury; if you succeed, ...") is its own step with that `when`; a check made "to avoid injury" adds a `failure` step rolling on the Injury table, unless a failure sentence spells out the injury itself (a further penalty such as "gain an Enemy" keeps it); a condition standing alone ("If successful, you become a leading figure.") gives its `when` to the next step that names a change; `rolls`, the tables the event sends the Traveller to, each with its `ways` (`roll`, `result` with that row's `result_text`, or `lowest` of `lowest_of` rolls), taken by `event_roll` `{how}`; worded "roll twice on the X Table and take the lower" gives `adjust` kind `table` with `lowest_of: 2`, and a roll made "for them" (someone else) gives none; `done`, what the typed effects already applied; and `steps` (what each step did: its `check` result with its `total` and `target`, its `injury`, the changes `applied`) with `outcome`, the last check's result. `event_check`, `injury_roll` and `adjust` take that step as `step`: the engine keeps the record on the event and refuses a second roll for one step. A skill roll's options carry each table's `rows`. A pending `item` (a budget benefit) carries its `benefit`, `budget`, `tl`, the pack's `gear` within them (id, name, cost, TL, summary, `stats`), and on a repeat its `repeat_skills`; `pick_item` `{gear}` or `{skill, speciality}` settles it. `unchosen_items` lists items still named only by a budget benefit (a sheet made before the pack priced it); `reopen_item` `{index}` sends one back to the picker. Each skill box carries `speciality_info` (what each speciality covers) for the cards a screen offers instead of dropdowns (`{}` keeps the bare name when the pack lists nothing within it). Each associate carries the player's `about` line once asked (`describe_associate` `{index, about}`, at most 400 characters; null leaves it blank and stops the asking). The player's own account of each term is `lifepath.notes` (by term number as text), set by `term_note` `{term, text}` for any term lived (or the one under way, until the life is done), at most 1,000 characters (empty text removes it); the rules never read it. `item_terms` holds each item's box by the name the sheet shows. Every view carries `history`, the character's saved written history (null until one is saved); the finished sheet edits and redrafts it, as the last creation screen does, until a game seats the Traveller. `portrait_url` is the owner's uploaded portrait (`PUT /api/rpg/characters/{n}/portrait`), null until one is uploaded: nothing is generated for a Traveller. The sheet header and the game's seat strip and seat sheet show it. |
| `POST /{n}/step` `{action, args, dice}` | Takes a step (one per `Lifepath` method: `qualify` `{career, assignment}`, `skill_roll` `{table}`, `muster_roll` `{column}`, …). `dice: "engine"` rolls on the box; `"mine"` (the default) deals hidden boards bound to this step and its args, and answers `roll`. 422 with the rule that refused it. |
| `POST /{n}/pick` `{section}` | Reveals the next die (0-5) as `face`, with the whole tapped board as `faces`; `done` on the last, which runs the bound step. |
| `POST /{n}/cancel` | Takes dealt dice back, only before any is picked. |
| `POST /{n}/history/draft` | Once creation is done, the model drafts the Traveller's history from the lifepath (careers, ranks, skills, associates and their `about`, items, each term's record) and the term notes, which it treats as canon (`rpg/traveller/backstory.py`, `backstory.prompt`, through the LLM adapter). Answers `{draft}` and saves nothing (409 before the end; 503 with no model or when it fails). |
| `POST /{n}/notes/{term}/draft` | Drafts the note on one term lived (or the one under way, until the life is done) from that term's record, agreeing with the whole lifepath so far, every term note (a note already on this term is kept and improved) and any saved history (`backstory_term.prompt`, at most 1,000 characters). The draft is told where the term stands: under way, just ended with stay-or-leave still open (so it never says they left), or over; and that an event's branches happened only as the entries after it record. Answers `{draft}`; the owner saves what they keep with `term_note`. Each draft route takes an optional `{idea}` (at most 1,500 characters; 422 past it): the owner's own words, which the draft rewrites in full, fuller and more vivid, keeping every fact and idea in them, rather than starting from the life alone. 409 for a term not lived, 503 with no model. |
| `POST /{n}/associates/{index}/draft` | Drafts who one associate is: a name, a short descriptor and a sentence or two of background, from the event that brought them in (the open event, else the logged one their source names), the record, the term notes and any saved history (`backstory_associate.prompt`, at most 400 characters, the `about` line's cap). Takes `{idea}` like the other drafts. Answers `{draft}` and saves nothing: `describe_associate` saves what the owner keeps. 409 for an associate the Traveller doesn't have. |
| `POST /{n}/appearance/draft` | Drafts how the Traveller looks now (hair, face, build, clothes, gear and any marks) from the characteristics, age, careers, injuries, the term notes and any saved history (`backstory_look.prompt`, at most 400 characters, the `look` story field's cap). Answers `{draft}` and saves nothing. 409 before the characteristics are assigned. Each draft starts from a fresh random draw of hair, skin, eyes, face, build, clothes and one detail (`looks.py`), which the record, notes, history and the owner's idea override, so two Travellers don't come out alike. |
| `PUT /{n}/history` `{text}` | Saves the history the owner kept or edited as the character's `history` story field (at most 1,500 characters; empty removes it), which a referee reads as "who they are" at the table. Refused (409) while the character sits in a game still going, or if it changed since it was read. |
| `POST /{n}/personality/draft` · `PUT /{n}/personality` `{text}` | Drafts the Traveller's personality (temperament, drive, how they talk and treat people, a habit, a flaw) from the characteristics, the lifepath, the term notes, any saved history and appearance (`backstory_personality.prompt`, at most 600 characters; optional `{idea}` as the other drafts), and saves it as the `personality` story field (empty removes it). An AI seat playing the Traveller reads it each turn ("Personality: …" on its sheet), so, like the history, it is refused (409) while the Traveller sits in a game still going. Every view carries it as `personality`. 409 for no characteristics yet, 503 with no model. |

No client ever sends a face. Dice seen by a step the rules then refuse are kept (`held` in the
view) and read again when that step is retried, whatever other steps come between. Other
arguments are allowed only where the ones the dice were dealt for still cannot work, so a
refusal is never a second roll and a seen face never moves to a better choice. A step refused whatever the dice is refused before any are dealt. Each
change is saved only if the character is unchanged since it was read (409 otherwise), so two
taps at once cannot both see the dice. A step whose roll the rules can skip (an automatic qualification,
an event's promotion, or that promotion taken as the term's commission, after which advancement
is rolled as normal) runs with no dice. A seated character is refused (409), and the boards
never leave the box: the roster's own routes show a Traveller's sheet through `creation.public`.

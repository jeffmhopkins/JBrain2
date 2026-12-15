# Traveller rules pack and book corpus: the formats

> **Status:** Living · **Last verified:** 2026-12-15 — a setting pack's `art` block also holds mood pictures and GM-only places, painted on the box. Prior: a setting pack's `art.look` line is added to its games' pictures. Prior: the sheet's header is a round avatar beside the name; tapping it opens the portrait sheet, where a portrait is painted, edited by words or chosen as a preview and kept only on **Keep this portrait**. Prior: a Traveller's portrait can be painted on the box from its appearance (`POST /api/rpg/characters/{n}/portrait/paint`); a good's codes may be the book's names ("High Tech"); the rulebook audit: a D66 table's DMs go on its first die, `encounter` rolls the daily space check, Encounter Distance and the quick patron tables, ship mounts in words are read, and trade adds zone and starport DMs; a ship can carry its plant's Power; a ship weapon can name its kind (missile or sand) and a missile's TL; priced gear stocks the outfitting shop; a finished Traveller trains a skill in study periods, and a table can be marked as an encounter or reaction table; a ship carries its armor, sensors and weapons for a space fight; the ship runs as a business (running costs, passengers, freight, mail and speculative trade) from the pack's own trade tables; each appearance draft starts from a random look; a Traveller has a personality an AI seat plays them from; a Traveller shows an uploaded or box-painted portrait on its sheet and seats; the finished sheet can rewrite the history; a term note's draft knows whether stay-or-leave is still open; an event's automatic promotion can be taken as the commission; a table roll can offer a set row or the lowest of several; every item on a sheet has an ⓘ; a draft can rewrite the owner's own words; a check's result clause is its own step, and failing a check made to avoid injury rolls one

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
    use: encounter         # optional: what play rolls the table for, `encounter` (a random
                           # encounter table), `reaction` (how an NPC reacts), `generator` (a
                           # quick patron/mission/NPC table) or `distance`; see below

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

Every priced entry of `weapons`, `armour` and `equipment` (an integer `cost` in Cr and `tl`) is
also on the outfitting shop's shelves (`inventory.shelf`, `GET /rules/{pack}/gear?tl=`), listed by
section and `category` with its `kg`, `damage`, `range`, `protection`, `traits`, `summary` and
`pages`; an entry without a price is not for sale (`../plans/TRAVELLER_PLAN.md` §5, the gear log).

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
skill name, a skill with its specialty (`"Hull Welding (arc)"`, `"(any)"`), or a characteristic
change (`"+1 DEX"`). An event's `effects` are filled only where unambiguous: `{gain, level}`,
`{dm_next, value}`, `{contact|ally|rival|enemy: n}`, `{roll: <table id>}` (with `or_result: n`
where the words offer that row instead of rolling, and `lowest_of: n` for "roll twice and
take the lower"; given either, the screen offers only those), `{lose_benefit: n}`,
`{ejected: true}`.

### Encounter and reaction tables

The referee's `encounter` tool rolls on a random encounter table and its `reaction` tool on the
reaction table (`rpg/traveller/encounters.py`): code finds the table, rolls its `dice` (D66
included) on the engine's dice and reads the row; every row's words are the pack's. Both take
the referee's DMs; on a D66 table they go on the first die only (p145), so a location DM moves
the roll by whole tens and reaches rows like "01-06" or "71-96", and a D66 roll past every row
is nothing met. A row's `must_respond: true` (the book's bold space encounters) comes back with
the result. `encounter` can first roll the daily 1D for space (`daily_check`, only a 6 goes on,
p145) and can also roll the Encounter Distance table (p79) with its own DMs. A row that reads
"Roll on the ... table" is followed onto that table, a few links deep at most.

A table marked `use: encounter` is an encounter table; a pack that marks none has every
unmarked table whose id or name ends "encounters" read as one (so "Starport Encounters" is one
and "Encounter Distance" is not). `encounter` also rolls the quick-generation tables (p86-88):
those marked `use: generator`, else unmarked ones named "Allies and Enemies", "Character
Quirks", "Random Opposition", "Random Patrons", "Random Mission(s)" or "Random Targets". The
distance table is the one marked `use: distance`, else one named "Encounter Distance". The
reaction table is the one marked `use: reaction`, else an unmarked one with the id `reaction`
or named "Reaction", "Reactions" or "NPC Reaction(s)" (a trailing "Table" ignored). A total
past a closed 2D or 1D table's ends reads its nearest row. The Core Rulebook gives no roll for
how a person reacts (only animals have one, p85), so a pack may carry no reaction table: the
tool then tells the referee it is their call, with `call_for_check` and a social skill when a
Traveller tries to sway the person.

### Lookups the engine and referee use

`RulesPack.term(name)` finds a glossary entry by id, term or any aka, in any case.
`find_terms(q)` lists entries whose names start with `q`, then those that hold it.
`skill(name)` finds a skill by id or name, ignoring a specialty (`"hull welding (arc)"`).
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
any the setting leaves out. A setting's `power` (its plant's output) makes a space fight keep
the ship's power budget. A stat neither gives has no tile on the ship sheet. A space fight
(`traveller/space.py`) also reads the ship's `sensors` (its suite's grade: basic, civilian,
military, improved or advanced, also read as a stat block writes it, "Civilian Grade (DM-2)")
and its `weapons`, each `{name, damage, range, mount, dm}`: damage dice, the longest range band
(`any` for a missile), the mount (turret by default, which decides the Gunner specialty) and
an attack DM where it is not a beam laser's +4 or a pulse laser's +2. A weapon may also carry a
`kind` (`missile` or `sand`, else read from its name: a missile rack or torpedo launches salvos,
a sandcaster only defends and needs no damage dice), a `tl` (a missile's, for Smart) and a
`count` (2 or 3: a double or triple turret of that weapon, fired as one). A spacecraft entry
may instead write its weapons in words (invented here: "Three Double Turrets (Arc Projectors)",
"Fixed Mount (Ion Lance)"), each named weapon's damage and range read from the pack's own `weapons` entry
of `category: spacecraft` by that name; a mount with no weapons listed adds none. A spacecraft entry's
`armour_value` stands in for an `armour` given in words. The setting's are checked strictly; a spacecraft entry's that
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

Any setting pack may give its pictures a look and art of its own
(`../plans/RPG_PACK_ART_PLAN.md`):

```yaml
art:
  look: Cold, worn industrial station; sodium-orange work lights, frost on steel.
  mood:                      # at most 2: the adventure's feel, painted once
    - {id: feel, words: A long frozen corridor under failing lights.}
  places:                    # at most 40, GM-only
    - {id: hub, name: The Hub, chapter: opening, words: A ring of dead screens around a well.}
```

The look, at most 300 characters, follows the house style in every picture painted in a game
on that pack. A look without a closing stop gets one, so it never runs on into the scene's
words. The house style it follows is science fiction, so a dice-pool pack's look sits on top
of that. Mood pictures and places are words (at most 600 characters each), painted on the box
when the pack loads. An id is a pack id; a place's `chapter`, optional, is a starter hook or plot
id, in a Traveller pack only (only its games pin a chapter). Any other key in `art` is refused.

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
`trade` and `upkeep` tools). Every number comes from the pack's own tables below; code holds
only the procedure. A table the pack leaves out refuses the step that needs it by name ("The
rules pack has no passage_and_freight_costs table"), so a partly built pack plays what it can.
A DM or cost row is read either **as the book words it** (the owner's extraction keeps the
book's row labels, and the engine reads them: "Starport A", "World Population 2-6", "Tech
Level 10 or more", "Amber Zone", "Rolling for Major cargo", "Chief Steward", "Freight Traffic DM
-8 to -4", "ship is armed", "Social Standing", "Salary: Pilot", "Cr500 per stateroom, ...")
or **typed**, which wins where both are given ("Naval or Scout rank" reads the crew's highest
Navy or Scout rank). A row it can read neither way is skipped. All values invented:

```yaml
tables:                                    # dice tables, read by the total rolled
  - {id: passenger_traffic, name: Passenger Traffic, pages: "90", dice: 2D,
     rows: [{roll: "1-", text: "0", passengers: "0"}, {roll: "2-6", text: 1D, passengers: 1D}]}
  - {id: freight_traffic, ..., rows: [{roll: "4+", text: 1D, lots: 1D}]}
  - {id: modified_price, ..., dice: 3D,            # `purchase` / `sale` also read
     rows: [{roll: "6-12", text: Fair, purchase_pct: 100, sale_pct: 100}]}

reference_tables:
  - id: passage_and_freight_costs          # a row per jump distance, 1 to 6 parsecs
    rows: [{parsecs: 1, high_cr: 7300, middle_cr: 4100, basic_cr: 1700, low_cr: 450,
            freight_per_ton_cr: 650}]      # or high, middle, basic, low, freight
  - id: passenger_traffic_dms              # every passage class's roll
    rows:
      - {text: "Rolling for High passengers", dm: -3}      # one class only
      - {text: "World Population 7 or more", dm: 2}        # the world the ship is at
      - {text: "Chief Steward", dm: "+highest Steward skill on ship"}
      - {id: festival, applies: [middle, basic], field: population, min: 6, dm: 1}  # typed
  - id: freight_traffic_dms                # every lot size's roll; mail reads their sum
    rows: [{text: "Starport A", dm: 3}, {text: "Rolling for Major cargo", dm: -3}]
  - id: freight_lot_sizes
    rows: [{roll: major, tons: 1Dx7}, {roll: minor, tons: 1Dx3}, {roll: incidental, tons: 1D+1}]
  - id: mail                               # optional: no mail without it
    target: "9+"
    containers: 1D
    tons_per_container: 4
    pay_per_container_cr: 17000
    rows: [{text: "Freight Traffic DM +3 or more", dm: 1}, {text: "Travellers' ship is armed", dm: 3}]
  - id: running_cost_summary
    rows:
      - {text: Life Support, monthly_cost: "Cr500 per stateroom, Cr150 per low berth, Cr900 per person"}
      - {text: "Salary: Pilot", monthly_cost: Cr5300}
      - {text: Fuel, monthly_cost: "Cr450 per refined ton, Cr80 per unrefined ton"}  # refuel
  - id: starport_facilities                # optional: refuel at a port and berthing need it
    rows: [{roll: C, fuel: Unrefined, berthing_cost: "1D x Cr90"}, {roll: E, fuel: None}]

trade:                                     # the trade goods; one with no price is skipped
  - id: grain
    name: Grain
    roll: "21"                             # its D66 on the trade goods table
    availability: [Ag]                     # trade codes (or p228's names), or [All]
    tons: 1Dx7                             # what one supplier has
    base_price_cr: 430                     # Cr per ton (`base_price` also read)
    purchase_dm: {Ag: 3}
    sale_dm: {In: 2}
    illegal: false
```

Typed DM keys: `applies` (passage classes, lot sizes, `mail`, or the groups `passengers` /
`freight`), `field` with `codes` or `min`/`max` (eHex UWP values), `zone`, `code` (a trade
code), `skill` (the crew's best level), `freight_dm_min`/`freight_dm_max` (mail), `armed`,
`soc`, `rank`. A good's `purchase_dm`/`sale_dm` may key `Amber` or `Red` beside trade codes,
matched against the world's zone. The dice tables `law_level` (its Military weapons row gives a
weapons good's ban level, for the p211 smuggling Sale DM) and `poor_maintenance` (the breakdown
a skipped month risks) are read where the pack has them. A setting or spacecraft entry's
`staterooms` and `low_berths` fill the ship's.

**How play runs it.** The world card's worlds carry `codes` (the book's, given to the `world`
tool, else derived from the UWP by the core rules' classifications) and `zone`. Every search
needs the searcher's Average (8+) check in the same scene, whose Effect is its DM; one check
serves one search, and a search the pack refuses spends none. A supplier or buyer search adds
the starport's DM (A +6, B +4, C +2) and DM-1 per earlier search for one on that world in the
last four weeks, failed ones included, to that Effect itself; Admin (online) needs a TL8+
world. `cargo look` takes Broker,
Carouse or Streetwise (Carouse finds passengers only, not freight) and rolls each passage class
and lot size and, where the pack has it, mail. `trade goods` needs a successful Broker check to
find a supplier (Streetwise finds a black market one, the only kind with illegal goods; Admin
an online one): it has the common goods, those the world's codes make and 1D more rolled on the
goods' D66, each with tonnage and a price per ton on 3D + the dealer's Broker DM + the world's
best purchase DM - its best sale DM (a hired `local_broker` rolls Broker 1D-2 plus DM+1 per 5%
of the deal it takes, 10% on the black market, to +4, and takes that cut at buy or sell).
`trade quote` finds a buyer the same way at another world and rolls the price the other way
round, one price per good and world, whichever lot asks; another buyer's search, at its DM-1,
replaces it. Traffic found stands a week of game time, so a route's traffic is not re-rolled by
asking again. Each world keeps its own offers, taken only there (`cargo take`, `trade buy`,
whole lots, all or none, within the hold, the free low berths and, where the sheet counts them,
the staterooms left after hired crew: high and middle passengers a room each, basic ones four to
a spare room or 2 t of hold each, a ton of hold per high passenger, and the crew's summed
Steward levels one per ten high and per hundred middle, Steward 0 serving ten middle; a hired
hand counts at the `level` given at hire, 1 if none), and a lot sells only at the price got where
it is (`trade sell`). `trade buy` pays from the ship's account (never past it), `cargo deliver`
pays fares, freight and mail on arrival (freight marked `late` 1D+4 x 10% less), and `upkeep
month` bills the payment, maintenance, life support (every stateroom, everyone aboard not in a
low berth, each occupied low berth) and salaries, once per four weeks of game time; the account
may go negative. `upkeep month` may skip maintenance: the ship's `maintenance_skipped` rises, each
later month rolls 2D + those months for a Poor Maintenance critical on 8+ (put on the ship's
crits, damage, fuel or hull), the jump check takes DM-1 a month, and `upkeep maintain` pays the
backlog. `upkeep refuel` buys a port's grade at the pack's price (or skims a gas giant on a
Difficult Pilot check, or draws water, free and unrefined) and counts unrefined tons
(`fuel_unrefined`, burned first) so the jump's DM-2 applies itself; `upkeep berth` charges the
starport's fee, rolled once and kept on the world card as `berthing`. World names, good names and DM labels are kept to
one line that can't open a prompt tag. The ship's `hold`, `passengers`, `crew_hired`,
`last_month`, `fuel_unrefined` and `maintenance_skipped` go back to the campaign with it; the game's `market` does not, so
a new game's clock starts the week and month guards afresh (a known gap: it needs a
campaign clock). The world the ship is at is the `world` the referee names; nothing yet checks
it against the ship's whereabouts.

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
| `GET /rules/{id}/skills` | The skill list with specialties. |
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
| `GET /{n}` | Where it stands: the step, the lifepath so far (UPP, skills, careers, the whole log: each entry's `term` is the term it belongs to, so leaving, mustering out and the choice of what comes next sit with the term they close, and what a finished life adds is numbered past its last term; a life saved before this is regrouped when read), `term_heads` (each term lived in a line, e.g. "Joined the Army (Infantry). Commissioned, promoted."), what the step offers (`options`), the step's glossary boxes (`help`), the sheet's glossary boxes (`glossary`), which steps roll (`rolls`), an open choice with its options (`pending`), the next check's target with every DM that roll applies (`check`, null when no roll will be made), and dice kept from a refused step (`held`). Training options carry each row's options as the engine parses them (`choices`); skill package entries say whether they ask for a specialty and whether they are taken. University's skills come as `choices`, one per specialty where a skill has them. Every view also carries `characteristics` (STR … SOC) and `skills` (by lower-case name): the pack's own box for each, so every one a screen shows opens its ⓘ. On the term step, `guide` explains each career, assignment and education from the pack's summaries, with this Traveller's chance at each roll (qualification per assignment too, and counting the worded entry DMs the sheet decides: the term, the age, a characteristic). An open event carries `hints`: each sentence of the event's words, less what the pack typed and the engine already applied (`untyped` keeps the words with the typed effects they `covered`), with the actions it names (`event_check` with this Traveller's `chance`, or `adjust` args) and `when` (`success`, `failure` or null) for a step that follows a check; `own_skills` / `any_skills` for a "raise one of your skills" or "any skill" pick; a `convert` pick (`from` / `to` kinds) for "that Ally becomes an Enemy", with the Traveller's `associates` by index for `adjust` kind `convert_associate`; a bare "roll 2D" that the next sentence reads ("If you roll 2, ...") as an `event_check` with only a target, and that next step's `when`; a clause after a semicolon that names a check's result ("Roll EDU 8+ to avoid injury; if you succeed, ...") is its own step with that `when`; a check made "to avoid injury" adds a `failure` step rolling on the Injury table, unless a failure sentence spells out the injury itself (a further penalty such as "gain an Enemy" keeps it); a condition standing alone ("If successful, you become a leading figure.") gives its `when` to the next step that names a change; `rolls`, the tables the event sends the Traveller to, each with its `ways` (`roll`, `result` with that row's `result_text`, `lowest` of `lowest_of` rolls, or `highest` of `highest_of`), taken by `event_roll` `{how}`; worded "roll twice on the X Table and take the lower" (or "higher") gives `adjust` kind `table` with `lowest_of: 2` (`highest_of: 2`); education event 11's "flee ... or be drafted (roll 1D: ...)" gives a Drifter `next_career` or `adjust` kind `table` `war_draft`, the event's own 1D list, after its escape roll; a prison event's "reduce your Parole Threshold by 1D" or "Re-roll your Parole Threshold" gives a `parole_roll` `{how: reduce | reroll, step}` (one die); and a roll made "for them" (someone else) gives none; `done`, what the typed effects already applied; and `steps` (what each step did: its `check` result with its `total` and `target`, its `injury`, the changes `applied`) with `outcome`, the last check's result. `event_check`, `injury_roll` and `adjust` take that step as `step`: the engine keeps the record on the event and refuses a second roll for one step. A skill roll's options carry each table's `rows`. A pending `item` (a budget benefit) carries its `benefit`, `budget`, `tl`, the pack's `gear` within them (id, name, cost, TL, summary, `stats`), and on a repeat its `repeat_skills`; `pick_item` `{gear}` or `{skill, speciality}` settles it. `unchosen_items` lists items still named only by a budget benefit (a sheet made before the pack priced it); `reopen_item` `{index}` sends one back to the picker. Each skill box carries `speciality_info` (what each specialty covers) for the cards a screen offers instead of dropdowns (`{}` keeps the bare name when the pack lists nothing within it). Each associate carries the player's `about` line once asked (`describe_associate` `{index, about}`, at most 400 characters; null leaves it blank and stops the asking). The player's own account of each term is `lifepath.notes` (by term number as text), set by `term_note` `{term, text}` for any term lived (or the one under way, until the life is done), at most 1,000 characters (empty text removes it); the rules never read it. `item_terms` holds each item's box by the name the sheet shows. Every view carries `history`, the character's saved written history (null until one is saved); the finished sheet edits and redrafts it, as the last creation screen does, until a game seats the Traveller. `portrait_url` is the Traveller's portrait, null until the owner uploads one (`PUT /api/rpg/characters/{n}/portrait`) or has the box paint one from the appearance (`POST /api/rpg/characters/{n}/portrait/paint`, a 512 px FLUX.2 [klein] render) or edit one by the owner's words (`POST /api/rpg/characters/{n}/portrait/edit`, multipart `prompt` plus an optional `file`, the unsaved preview to edit; without it the stored portrait). Paint and edit answer a 512 px WebP preview and store nothing; keeping it is the upload. The sheet header shows it as a round avatar beside the name; tapping it opens the portrait sheet (paint a new one, choose a picture, change something), where a preview stays until **Keep this portrait**, and closing the sheet keeps the old one. The game's seat strip and seat sheet show it too. |
| `POST /{n}/step` `{action, args, dice}` | Takes a step (one per `Lifepath` method: `qualify` `{career, assignment}`, `skill_roll` `{table}`, `muster_roll` `{column}`, …). `dice: "engine"` rolls on the box; `"mine"` (the default) deals hidden boards bound to this step and its args, and answers `roll`. 422 with the rule that refused it. |
| Training steps (a finished Traveller) | `train` `{skill, speciality}` starts studying one skill toward its next level (a specialty, from the pack's list, is needed past level 0; another course under way is dropped with its progress), `study` `{weeks}` (1 to 52) counts weeks toward the eight-week study period (weeks past its end don't count until its check is made; naming the skill already under study carries on with it), `study_check` rolls the period's Average (8+) EDU check on two dice (the owner's picks or the box's), and `stop_training` drops the course. A skill the pack doesn't list is refused, as are Jack-of-all-Trades and a level past the lifelong 3 x (INT + EDU) limit; Athletics is checked with the physical characteristic its specialty names (the best one for level 0), and the view's `characteristic` says which. Every view carries `training`: the skill, the level studied for, `weeks` of `period_weeks`, `periods` won of `needed`, `due` (the check is owed), the check's `characteristic`, `target` and this Traveller's `dm`, and the skill levels still open (`room`); null when nothing is studied. The log keeps `training`, `studied`, `study check`, `trained` and `training stopped` entries after the last term. |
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
an event's promotion, or that promotion taken as the term's commission, after which no
advancement is rolled that term, p16) runs with no dice. A seated character is refused (409), and the boards
never leave the box: the roster's own routes show a Traveller's sheet through `creation.public`.

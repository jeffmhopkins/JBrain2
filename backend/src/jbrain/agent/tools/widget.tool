---
name: widget
version: 23
permission: web
side_effecting: true
# No `enum` on `action`: a flat object of many optional properties, like canvas.tool (an enum
# there segfaults gpt-oss's grammar path). The handler validates it.
params:
  type: object
  properties:
    show:
      type: boolean
      description: For run, default true posts the card; false returns only the result to you.
    action:
      type: string
      description: >-
        save keeps a widget by name (saving again over the same name changes it); run fetches
        its sources, runs its code and shows its card; list shows this chat's widgets; delete
        removes one; rename sets its title (the owner has no rename button: you do it). watch reruns it on a schedule with no turn of yours, pushing the owner's
        phone when its alert crosses; unwatch stops that; pause and resume hold and restart it.
        schedule runs it every day, weekday or chosen weekday at set local times, for good;
        unschedule stops that. desk puts its latest values on the desk for a builder.
        library_save offers to save this chat's widget to the box's widget library (the owner
        taps Save on the card); library_find finds library widgets from loose words; library_add
        adds one to this chat by its id. You are the one who adds: the owner asks you.
    from:
      type: string
      description: >-
        For save, a builder's draft on the desk, e.g. "desk:widget-stock-prices.json": its
        name, title, sources, research, code, controls, width and theme are the save's (give none
        of those here too); the draft is removed once saved or asked.
    name:
      type: string
      description: >-
        The widget's short name in this chat: lowercase letters, digits and dashes, e.g.
        "airspace-sweep". Needed for every action but list, library_find and library_add.
    title:
      type: string
      description: >-
        For save, optional: the name the owner reads on the card, the Tasks tab and a watch's
        push, e.g. "Where's the ISS" (60 characters at most, no site or address). Saving again
        without one keeps it. For rename, the new title. For library_save, the name it gets in
        the library.
    sources:
      type: array
      items:
        type: object
        properties:
          name: {type: string}
          url: {type: string}
      description: >-
        For save: up to 6 literal https addresses fetched on every run, each with a file name
        the code reads it by, e.g. {"name": "aircraft.json", "url": "https://..."}. Use only
        addresses the owner gave or a search or fetch produced. They are fixed: nothing the
        code computes changes them, so change a source by saving again. Empty for a widget
        that only computes (a countdown), and always empty in a chat with no internet, where
        a widget reads only its pad and files.
    code:
      type: string
      description: >-
        For save: Python that reads each source from artifacts/<name> (and artifacts/meta.json:
        each source's final url, status, bytes and fetched_at) and ends with
        print(json.dumps({"html": ..., "values": {...}, "as_of": ..., "alert": ...})) on one
        line. html is the card (HTML or inline SVG, no scripts, no outside images); wrapped in
        one outer block element with its own background, it runs to the picture's edges, so
        give its text its own padding and leave its outer corners square. values are
        the numbers you want back, as_of is the data's own time from the feed. alert is for a
        watch: {"level": "none" | "push" | "wake", "key": "N100DZ", "fields": {"tail":
        "N100DZ", "dist_nm": 4.1}}, or {"alerts": [...]} for several keys; key names the one
        thing that crossed (one plane), so it fires once per key. For a long html, write that
        JSON to widget.json instead of printing it. At most 20 kB, and that is for code: put
        data (a coastline, a TLE set, a lookup table) in `files` or the pad, never in the code.
    controls:
      type: array
      items:
        type: object
      description: >-
        For save, optional: the inputs and buttons the app draws on the card for the owner.
        Inputs are {type: number, name, label, min, max, step, unit, default}, {type: choice,
        name, label, options (2 to 6), default}, {type: toggle, name, label, default} and
        {type: text, name, label, default (60 characters at most)}; at most 6. Buttons are
        {type: button, label, action}, at most 4, and one {type: ask, label, message} that
        posts message into the chat as the owner's, after he confirms it, with {name} filled
        from the inputs (no links in it). Only the owner sets the values; every run reads them
        and the pressed button's action from artifacts/controls.json as {"inputs": {...},
        "action": "zoom-in" or null}. A number or choice input may fill a {name} slot in a
        source's path or query, like .../dist/{radius}. New or changed controls need the
        owner's OK like new sources.
    files:
      type: array
      items:
        type: string
      description: >-
        For save, optional: up to 5 of this chat's files (uploads or save_file downloads, as
        att:<id>, the way run_python's artifacts takes them, or a picture made in this chat,
        as img:<id>), 2 MB in all, handed to every run as artifacts/<name>; put a picture on
        the card as a base64 data: URL; the save's result names each path (att-<id8>-<stem>.<ext>, as
        run_python names them). To pick the name, write "att:<id> as tle.txt" (a short file
        name, one extension). A file deleted later
        makes the run fail until you save without it. Adding or changing files needs the
        owner's OK like a new source, unless the owner's own clean turn saves it.
    pad:
      type: boolean
      description: >-
        For save: true gives every run this chat's pad files in its working folder, saving
        back what it changes (state between runs, like the last positions).
    width:
      type: integer
      description: For save, the card's width in CSS pixels (default 720, 240 to 1600).
    theme:
      type: string
      description: For save, the card's page ground, dark (default) or light.
    alert_template:
      type: string
      description: >-
        For save, optional: the one line a watch pushes to the owner's phone, with {field}
        slots filled from the alert's fields, e.g. "{tail} {dist_nm} nm from the pad,
        {alt_ft} ft". The box cuts each field to letters, digits and .-_ (40 characters), and
        the line may name no site or address. Changing it needs the owner's OK like a source.
        Add an alert only when the owner asks for one, and fire it at what matters to them (a
        foot of new snow, a road closing), never on any small change: a schedule's 3 AM run
        pushes too.
    alert_hold:
      type: integer
      description: >-
        For save, optional: how many runs in a row an alert must hold before it fires, 1
        (default) to 3, so one noisy reading doesn't ping.
    description:
      type: string
      description: >-
        For library_save: one line on what the widget shows, e.g. "The space station's spot on
        a world map, with day and night" (200 characters at most, no site or address).
    topic:
      type: string
      description: >-
        For library_save: one short word the library groups it under, e.g. Space, Weather,
        Flights or Sky. For library_find, optional: only widgets of that topic.
    query:
      type: string
      description: >-
        For library_find, the owner's own loose words for the widget, e.g. "space station map"
        or "planes near the pad"; leave it out to list the whole library.
    id:
      type: string
      description: For library_add, the library widget's id as library_find lists it.
    every_minutes:
      type: number
      description: For watch, how often it runs, 1 to 60 minutes.
    until:
      type: string
      description: >-
        For watch: when it ends, an ISO time with its offset, at most 48 hours ahead (e.g.
        launch plus one hour). Or give for_hours instead. For schedule: the last local day it
        runs, YYYY-MM-DD (up to a year ahead); leave it out to run for good.
    for_hours:
      type: number
      description: For watch, instead of until, how many hours from now it runs (at most 48).
    push_when:
      type: string
      description: >-
        For watch: in a few words, what pushes the owner, as the receipt card shows it, e.g.
        "a plane inside 10 nm of SLC-4E". Your code decides it; this only describes it.
    research:
      type: object
      description: >-
        For save, optional: the widget's research helper, a sub-agent that searches the web for
        it on its schedule and hands the code a small typed file. {"name": "outlook.json",
        "brief": what to find (400 characters at most), "queries": up to 3 starting searches,
        "fields": [{"key": "headline", "type": "string", "max": 100}, {"key": "stance", "type":
        "enum", "values": ["up", "down", "mixed"]}] (string, text, number, integer, boolean or
        enum; 12 at most; a string is a label of up to 300 characters, a text a write-up of up
        to 4,000, two at most, rows times their max 24,000 at most), "rows": 1 to 25, "max_age_h": 1 to 72, "mode": "agent" or "fixed"}.
        Saving again without research keeps it. Asked like a new source. Chats with internet
        only; the brief and queries name no site. A health, finance or location widget's is
        always "fixed" (the default there): the box runs only its 1 to 3 queries, word for
        word, so write them as exactly what may be searched.
    research_off:
      type: boolean
      description: For save, true removes the widget's research helper.
    freq:
      type: string
      description: For schedule, daily, weekdays, weekly, or hours (every few hours).
    every:
      type: integer
      description: For an hours schedule, how many hours apart, 1, 2, 3, 4, 6, 8 or 12.
    times:
      type: array
      items:
        type: string
      description: >-
        For schedule, 1 to 4 local times of day in 24-hour HH:MM, e.g. ["07:00", "16:30"]; for
        an hours schedule, one: the first run's, e.g. ["03:00"] for 3, 9, 15 and 21.
    days:
      type: array
      items:
        type: string
      description: For a weekly schedule, the days, e.g. ["mon", "thu"].
    wake_when:
      type: string
      description: >-
        For watch: in a few words, what wakes you for a turn, e.g. "a plane inside 5 nm, under
        8,000 ft". Empty when nothing wakes you.
  required: [action]
examples:
  - {action: save, name: "airspace-sweep", title: "Airspace sweep", sources: [{name: "near.json", url: "https://api.adsb.lol/v2/point/34.63/-120.61/30"}], code: "import json\nd = json.load(open('artifacts/near.json'))\nac = sorted(d.get('ac', []), key=lambda a: a.get('dst', 99))[:4]\nrows = ''.join(f\"<tr><td>{a.get('flight','?').strip()}</td><td>{a.get('dst',0):.1f} nm</td></tr>\" for a in ac)\nprint(json.dumps({'html': f'<table>{rows}</table>', 'values': {'closest': ac[0].get('flight') if ac else None}, 'as_of': str(d.get('now'))}))"}
  - {action: save, name: "airspace-sweep", sources: [{name: "near.json", url: "https://api.adsb.lol/v2/point/34.63/-120.61/{radius}"}], controls: [{type: number, name: radius, label: Radius, min: 10, max: 60, step: 5, unit: nm, default: 30}, {type: ask, label: "Ask Dave", message: "Tell me about the closest plane inside {radius} nm"}], code: "import json\nc = json.load(open('artifacts/controls.json'))['inputs']\nd = json.load(open('artifacts/near.json'))\nprint(json.dumps({'html': f\"<p>{len(d.get('ac', []))} planes in {c['radius']} nm</p>\", 'as_of': str(d.get('now'))}))"}
  - {action: run, name: "airspace-sweep"}
  - {action: watch, name: "airspace-sweep", every_minutes: 2, until: "2026-12-26T18:15:00-08:00", push_when: "a plane inside 10 nm of SLC-4E", wake_when: "a plane inside 5 nm, under 8,000 ft"}
  - {action: unwatch, name: "airspace-sweep"}
  - {action: schedule, name: "morning-stocks", freq: weekdays, times: ["07:00"]}
  - {action: schedule, name: "snow-watch", freq: hours, every: 6, times: ["03:00"], until: "2027-01-12"}
  - {action: save, name: "morning-stocks", sources: [{name: "quote.json", url: "https://query1.finance.yahoo.com/v8/finance/chart/NVDA"}], research: {name: "outlook.json", brief: "Today's top stories about NVDA, each with whether it reads up, down or mixed", queries: ["NVDA stock news today"], fields: [{key: headline, type: string, max: 100}, {key: stance, type: enum, values: [up, down, mixed]}], rows: 5}, code: "import json\nq = json.load(open('artifacts/quote.json'))\nr = json.load(open('artifacts/outlook.json'))\nprint(json.dumps({'html': '<p>' + str(len(r['items'])) + ' stories</p>'}))"}
  - {action: list}
  - {action: library_save, name: "wheres-the-iss", title: "Where's the ISS", description: "The space station's spot on a world map, with day and night", topic: "Space"}
  - {action: library_find, query: "space station map"}
  - {action: library_add, id: "3f2a9c1e"}
  - {action: rename, name: "airspace-sweep", title: "Planes near the pad"}
  - {action: delete, name: "airspace-sweep"}
---
Save a fetch-compute-draw loop once, then rerun it in one step. When the owner wants a card
kept current (planes near a pad, a tide table, a price, a countdown) and you would otherwise
fetch, read, compute and redraw it again every time, save it as a widget once and call
`widget run` after: the box fetches the sources, runs the code in the sandbox and shows the
new card (none with `show: false`), and you get its values back to talk about.

Write the code the way `run_python` runs it: a fresh process each run, the standard library,
numpy and pandas, no network. Each source's body is a file under artifacts/; a source that
fails or is over 2 MB stops the run, and the result says why. Test the logic with `run_python`
first if it is long. A chat holds at most 5 widgets. The 20 kB cap is for code: data the card
needs goes in `files` (this chat's own files) or the pad.

**A picture can be a source.** A webcam's latest still, a radar frame or a chart image that
its site redraws: give its address as a source (e.g. `cam.jpg`) and every run, Refresh and
schedule fetches the newest one, with no helper and no staged file. The code gets its bytes;
inline them as `<img src="data:image/jpeg;base64,...">` (`base64.b64encode(open(
'artifacts/cam.jpg','rb').read())`), reading its type from `artifacts/meta.json`'s sources'
`content_type`, since the card is drawn offline. Pick the site's small size: the card's HTML is
capped at 1 MB. A helper never brings a picture: it fills words and numbers only. When the
site's still sits behind a CDN that holds one address for hours, add `{now}` to its query
(e.g. `...&_={now}`): the box fills it with the run's Unix seconds, so every run asks anew. A
live stream's own snapshot or thumbnail address (often the player's `poster`) is the live
grab; a widget never reads the video itself.

**Find the feed, not the page.** A widget reads JSON or CSV, or a picture as above. Before saving, find the data
endpoint behind what the owner wants: web_search for the site's API or a free JSON feed for it
(a quote, a forecast, a gauge), then web_fetch that address to see its body as the widget will.
Never regex-scrape a web page's HTML or its CSS class names: page markup changes without
notice and breaks the widget silently. An address must have come from a search, a fetched page
or the owner before it can be a source.

Every save is tried once before it is kept: the box fetches fresh copies of its sources, new
addresses included, and runs the new code on them (no picture, nothing kept). A new address's
`{slot}` is filled from the control's default for the try. The result tells you what each
address answered (status, type, size), and the owner's card shows the same. If the try fails, a
new address included, nothing is saved and the owner is not asked; you get the error to fix,
so save again once it is fixed.

In the owner's own turn before anything outside was read, a save takes effect at once.
Otherwise (a reminder's turn, or after a fetch or search this turn, which is the usual case)
the owner gets a card listing every address, and the widget runs only once they tap Allow;
tell the owner what it will fetch and why. Saving again with only new code, same sources,
controls and files, takes effect at once (on a watched widget it asks too). Your next turn
starts with what the owner answered on each card.

A widget's title heads the owner's pushes, so `widget rename` (like a save's title on an
allowed widget) takes only in the owner's own turn before anything outside was read (a widget
list counts). When the owner asks for a new title, rename first in that turn. The owner has no rename button; never
tell them to rename it themselves.

The run's card shows in the chat with its time, and the owner can refresh it or work its
controls himself, with no turn of yours. `widget run` takes no inputs: it runs with the values
the owner last set.

To keep watching without the owner asking, `widget watch` it: every 1 to 60 minutes until an
end within 48 hours, the box reruns it with no turn of yours, and each run's `alert` goes
through the box's rules: it fires when a key crosses (once per key until it clears for two
runs), at most one push per run, every 10 minutes per key, 12 pushes and 4 wakes a day. A push
is the widget's alert_template filled from the alert's fields; a wake also gives you one turn
here holding only `widget run` on that widget, the clock and the pad: say what you see. Three
failed runs in a row tell the owner it stopped. A chat holds 3 watches, the box 10, one per
widget. In the owner's own clean turn a watch starts at once; otherwise the owner gets a
receipt card to allow it.

To run it at set times ("every weekday at 7", "every 6 hours until the 12th"), `widget
schedule` it: daily, weekdays or weekly on chosen days at 1 to 4 local times, or `hours` every
1 to 12 hours from a start time, for good or `until` a day up to a year ahead. This, not a
watch (minutes apart, 48 hours at most) and never a run of future tasks, is how a widget keeps
itself fresh for days: one schedule, one OK, no turn of yours per run. Each run is the same as
the owner's refresh, and its alert pushes once, never a wake (a widget with a watch leaves
alerts to the watch); its alert is how a run reaches the owner, so set one only for what they
asked to hear about. A slot the box missed by over two hours is skipped. In the owner's own
clean turn it takes at once; otherwise the owner gets one card with its words and an Allow. `widget unschedule` stops it. The widget list shows
each schedule.

**A research helper** is for what no feed gives: the morning's analyst view, the day's top
headlines about a stock. Declare `research` on the save: the box runs a research sub-agent on
the widget's schedule (web search, news, fetch; no pad, files or memory; 10 steps, 6 minutes),
then fills exactly the declared fields from the pages it read, each row citing one of them. The
code reads `artifacts/<name>` as {"items": [...each row's fields and its source host...],
"note", "hosts", "produced_at"}, and `meta.json` gains `research_at`, `stale` (older than
max_age_h, or none yet), `research_missing` and `research_stopped` (a library copy whose
widget is gone): draw the rows when there, and say they are
stale or missing when not. Give the widget a schedule, or it never researches; the owner can
also tap Update now. Keep live numbers in sources: research is for words and judgments. A summary, an
outlook or a trip report is a `text` field (`max` up to 4,000 characters, default 2,000), not a
string. In a
health, finance or location chat the helper is `fixed`: no model searches; the box news-searches
each query word for word and reads the top pages, so the queries are the only words that leave
the box and must hold nothing private. An everyday widget may ask for `fixed` too. A box
holds 8 widgets with helpers. A new or changed helper asks the owner like a new source. A widget
with a helper goes to the library with its newest result, which its runs keep current on every
copy (the phone and share pages too); the helper itself stays with it. Its alert words carry
only numbers, yes or no and its enum values.

**A heavy card** (a map, a big chart): hand the code to a builder. Ask it to write
desk/widget-<name>.json, an object with name, title, sources (the URLs it used, which its report
lists), research, code and controls, testing the code in run_python first; then `widget save
from="desk:widget-<name>.json"`, which runs and asks like any save after outside text. Only in an
everyday chat: in a health, finance or location chat, write the code yourself.

**Its big view and files.** For a bigger map, a week's chart or a CSV of a widget's values,
`widget desk` puts its latest values on the desk as desk/latest-<name>.json; brief a builder to
read that and write the figure's markup or the file to the desk, then place it yourself: a
`canvas` figure with `widget: "<name>"` and `show: true` becomes the card's *Open the big view*,
and `save_file` keeps a file. The builder never saves the widget. Only in an everyday chat.

**Fixing a failed card.** The owner's *Ask Dave to fix it* tap starts a turn that says "Fix
the widget <name>: <why>", the why in the box's words. Run it to see the failure, then fix it:
a change to the code alone saves at once and its card offers the owner Undo; a new address asks
as always. Never fix a widget nobody asked you to.

The box keeps a **widget library** every chat can add from. When a widget works and the owner
may want it elsewhere, or asks to keep it, `widget library_save` it with a title, a one-line
description and a one-word topic: the owner gets a card showing the name, the description and
exactly what goes with it (its code, its addresses, its files, and the pad files its code opens
by name; the rest of the pad and his control settings never go), and only his Save on it saves.
A copy brings those pad files into its new chat's pad. Adding is yours: the owner's library page only browses,
so when he asks for a widget the box may already have ("put the space station map here"),
`widget library_find` with his words as he said them (it matches loosely, typos too, and says
what matched; no query lists everything), then `widget library_add` the one he means, asking him
when two fit. In his own turn it is added at once, even after a fetch or search, since its
addresses were allowed when it was saved (one that carries pad files asks after outside text,
since it reads this chat's pad); a turn not his (a reminder's, a watch's) gets the usual card. Run it
after adding so its card draws. Adding respects the
chat's 5 widgets. A copy in a chat is its own: changing it never changes the library's.

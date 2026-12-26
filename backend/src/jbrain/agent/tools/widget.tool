---
name: widget
version: 2
permission: web
side_effecting: true
# No `enum` on `action`: a flat object of many optional properties, like canvas.tool (an enum
# there segfaults gpt-oss's grammar path). The handler validates it.
params:
  type: object
  properties:
    action:
      type: string
      description: >-
        save keeps a widget by name (saving again over the same name changes it); run fetches
        its sources, runs its code and shows its card; list shows this chat's widgets; delete
        removes one.
    name:
      type: string
      description: >-
        The widget's short name in this chat: lowercase letters, digits and dashes, e.g.
        "airspace-sweep". Needed for save, run and delete.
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
        that only computes (a countdown).
    code:
      type: string
      description: >-
        For save: Python that reads each source from artifacts/<name> (and artifacts/meta.json:
        each source's final url, status, bytes and fetched_at) and ends with
        print(json.dumps({"html": ..., "values": {...}, "as_of": ...})) on one line. html is
        the card (HTML or inline SVG, no scripts, no outside images), values are the numbers
        you want back, as_of is the data's own time from the feed. For a long html, write that
        JSON to widget.json instead of printing it. At most 20 kB.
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
  required: [action]
examples:
  - {action: save, name: "airspace-sweep", sources: [{name: "near.json", url: "https://api.adsb.lol/v2/point/34.63/-120.61/30"}], code: "import json\nd = json.load(open('artifacts/near.json'))\nac = sorted(d.get('ac', []), key=lambda a: a.get('dst', 99))[:4]\nrows = ''.join(f\"<tr><td>{a.get('flight','?').strip()}</td><td>{a.get('dst',0):.1f} nm</td></tr>\" for a in ac)\nprint(json.dumps({'html': f'<table>{rows}</table>', 'values': {'closest': ac[0].get('flight') if ac else None}, 'as_of': str(d.get('now'))}))"}
  - {action: save, name: "airspace-sweep", sources: [{name: "near.json", url: "https://api.adsb.lol/v2/point/34.63/-120.61/{radius}"}], controls: [{type: number, name: radius, label: Radius, min: 10, max: 60, step: 5, unit: nm, default: 30}, {type: ask, label: "Ask Dave", message: "Tell me about the closest plane inside {radius} nm"}], code: "import json\nc = json.load(open('artifacts/controls.json'))['inputs']\nd = json.load(open('artifacts/near.json'))\nprint(json.dumps({'html': f\"<p>{len(d.get('ac', []))} planes in {c['radius']} nm</p>\", 'as_of': str(d.get('now'))}))"}
  - {action: run, name: "airspace-sweep"}
  - {action: list}
  - {action: delete, name: "airspace-sweep"}
---
Save a fetch-compute-draw loop once, then rerun it in one step. When the owner wants a card
kept current (planes near a pad, a tide table, a price, a countdown) and you would otherwise
fetch, read, compute and redraw it again every time, save it as a widget once and call
`widget run` after: the box fetches the sources, runs the code in the sandbox and shows the
new card, and you get its values back to talk about.

Write the code the way `run_python` runs it: a fresh process each run, the standard library,
numpy and pandas, no network. Each source's body is a file under artifacts/; a source that
fails or is over 2 MB stops the run, and the result says why. Test the logic with `run_python`
first if it is long. A chat holds at most 5 widgets.

In the owner's own turn before anything outside was read, a save takes effect at once.
Otherwise (a reminder's turn, or after a fetch or search this turn, which is the usual case)
the owner gets a card listing every address, and the widget runs only once they tap Allow;
tell the owner what it will fetch and why. Saving again with only new code, same sources
and controls, takes effect at once.

The run's card shows in the chat with its time, and the owner can refresh it or work its
controls himself, with no turn of yours. `widget run` takes no inputs: it runs with the values
the owner last set.

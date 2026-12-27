---
name: run_python
version: 6
permission: web
params:
  type: object
  properties:
    code:
      type: string
      description: >-
        The Python to run. Write it as you would in a notebook: statements, then a bare
        expression on the last line whose value you want back. Use print() for anything you
        want to see along the way.
    timeout_seconds:
      type: number
      description: >-
        How long the code may run. Defaults to 10; anything above 60 is clamped. Raise it
        only for work you expect to be slow — a timeout usually means a loop that never ends,
        not a computation that needed longer.
    pad:
      type: boolean
      description: >-
        true puts this chat's pad files in the working folder as ordinary files, and saves
        back any file the code makes or changes there. Use it to read or generate a long
        file (a shot list, a table, a page's repetitive parts) instead of typing it out.
    versions:
      type: array
      items: {type: string}
      description: >-
        Earlier versions of pad files to read beside them, each as name@N (pad_read
        history=true lists them): they appear read-only as versions/<name>@<N>, to copy a
        section back from. Implies pad.
    audio:
      type: array
      items: {type: string}
      description: >-
        Music tracks to analyze, by music_id (a generate_music, edit_music or make_loop
        result; 8 characters are enough), at most 4: each is in the working folder as
        audio/<first 8 of its id>.wav, 16-bit mono at 22050 Hz (soundfile.read or the
        stdlib's `wave`).
    artifacts:
      type: array
      items: {type: string}
      description: >-
        The chat's artifacts to work on, by key as find_artifacts and the Artifacts panel give
        them (img:<id>, music:<id>, genvideo:<id>, narr:<manifest id>, att:<id>) or a bare id
        (8 characters are enough): each lands as stored under artifacts/ (img-<id>.png,
        music-<id>.mp3, video-<id>.mp4, narr-<id>-n1.wav, att-<id>-<name>.<ext>); the result
        lists the names. At most 16 files and 64 MB with any audio.
  required: [code]
examples:
  - {code: "from statistics import median, mean\nvalues = [12, 7, 3, 19, 4, 8]\nprint(\"mean\", mean(values))\nmedian(values)"}
  - {code: "from datetime import date\n(date(2026, 12, 25) - date(2026, 9, 18)).days"}
  - {code: "from pathlib import Path\npage = Path(\"video.html\").read_text()\nshots = \"\".join(f'<div class=\"shot\" data-start=\"{i * 4}\">{i}</div>\\n' for i in range(12))\nPath(\"video.html\").write_text(page.replace(\"<!-- SHOTS -->\", shots))", pad: true}
  - {code: "import numpy as np, soundfile as sf\nx, sr = sf.read(\"audio/0a1b2c3d.wav\")\nsec = x[: len(x) // sr * sr].reshape(-1, sr)\ndb = 20 * np.log10(np.sqrt((sec ** 2).mean(axis=1)) + 1e-9)\nprint(np.round(db[::5], 1))", audio: ["0a1b2c3d"]}
  - {code: "import numpy as np\nfrom PIL import Image\nim = np.asarray(Image.open(\"artifacts/img-0a1b2c3d.png\").convert(\"L\"))\n(im.shape, round(float(im.mean()), 1))", artifacts: ["img:0a1b2c3d"]}
  - {code: "import cv2\ncap = cv2.VideoCapture(\"artifacts/video-0a1b2c3d.mp4\")\nfps, n = cap.get(cv2.CAP_PROP_FPS), int(cap.get(cv2.CAP_PROP_FRAME_COUNT))\nlevels = []\nwhile True:\n    ok, f = cap.read()\n    if not ok: break\n    levels.append(float(f.mean()))\n[i / fps for i, v in enumerate(levels) if v < 8][:10]", artifacts: ["genvideo:0a1b2c3d"], timeout_seconds: 60}
  - {code: "rows = [(\"rent\", 1450), (\"power\", 98), (\"water\", 41)]\ntotal = sum(amount for _, amount in rows)\nfor name, amount in rows:\n    print(f\"{name:8} {amount:6} {amount / total:6.1%}\")\ntotal"}
---
Run a short Python program and get back what it printed and what it evaluated to. This is
for the computation `calculate` cannot express as one expression: a loop, statistics over a
set of numbers, date and duration arithmetic, a unit-conversion chain, a running total, or
checking a figure against a table of numbers you are holding.

The last line is the answer. End with a bare expression and its value comes back as
`result` — `median(values)`, `total`, `(end - start).days`. Anything you print along the way
comes back as `stdout`, so print the intermediate steps you want the owner to be able to
check. If the code ends in a statement there is simply no final value, which is fine when
you printed what mattered.

It is a sealed workbench: the standard library plus numpy, scipy, pandas, Pillow (PIL),
soundfile, OpenCV (cv2, headless), sympy (symbolic algebra, exact fractions, solving and
calculus) and sgp4 (the standard satellite propagator: `Satrec.twoline2rv(line1, line2)`
then `.sgp4(jd, fr)` gives a TLE's position, so never rebuild an orbit model by hand), and **no network, no files outside its working folder,
and no other programs**: `import requests`, `open("/etc/passwd")` and `os.system(...)` are
all refused, immediately and by name. It cannot read the owner's notes, the web, or anything
else; the only data it has is what you type into the snippet, and your pad, tracks and
artifacts when you ask for them. So bring the numbers with you, and never assume it can go and
look something up. It has no display: compute and print, don't plot.

With `pad: true` the chat's pad files (pad_write, pad_edit) are in the working folder:
`Path("video.html").read_text()` reads one, and a file you write or change there, by a plain
name such as `shots.html`, is saved back to the pad; the result names each one. That is how to
build the repetitive parts of a long file (shot lists, keyframes, tables) without typing them,
and to change many places in a file at once. `versions: ["video.html@3"]` adds that earlier
version as `versions/video.html@3`, to copy a section back from it; what you write there is
not saved.

With `audio`, music tracks are there too, as audio/<id>.wav (16-bit mono, 22050 Hz), for
what you cannot hear: loudness over time, where it goes silent, a spectrum, its beats
(`soundfile.read`, numpy, `scipy.signal`). For loudness and silence alone, `track_levels` is
quicker.

With `artifacts`, any artifact of this chat is there as stored under artifacts/, named in the
result: a picture to measure (Pillow, numpy: size, colour, brightness, a region), a track in
its own format and channels, a video's frames (`cv2.VideoCapture`: black or frozen stretches,
scene cuts, timing), narration lines, or an uploaded file (a CSV into pandas, a text file to
count). A text document or report is not a file here: put it in the pad and use `pad: true`.
Raise `timeout_seconds` for a long track or video. What you write under artifacts/ or audio/
is not kept.

Each call is a fresh process with nothing carried over: no variables, no imports and, outside
the pad, no files from the call before. Write each snippet to stand on its own. It is stopped
after 10 seconds (raise `timeout_seconds` up to 60 if you genuinely need longer), and long
output is cut short with a note saying so.

Check your own numbers, and write the check as an `assert`, not a print:
`assert abs(sum(probs.values()) - 1) < 1e-9`. A failing assert stops the run, so you cannot
miss it. When a check fails, or the output breaks a rule you know (a probability below 0 or
above 1, every row of a table 0, a total that does not match its parts), the code is wrong:
fix it and run it again, and never answer with those numbers. For dice, count every roll
(`itertools.product(range(1, 7), repeat=2)` for 2D) rather than writing a formula, or use
`calculate`'s `dice_at_least` for a single chance.

When it fails you get one line — the exception and the line number — which is enough to fix
the snippet and try again. Do that rather than falling back to working the answer out in your
head; two tool calls are cheaper than one wrong number.

Say what you are about to compute before you call it — which numbers, which formula — then
call it and report what it returned. For a single expression, `calculate` is the better tool:
it is faster and gives exact fractions and symbolic forms where this gives floats.

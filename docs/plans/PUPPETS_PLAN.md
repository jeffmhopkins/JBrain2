# Talking puppets — build plan

> **Status:** In progress · **Last verified:** 2027-01-01 · **Waves:** P0✅ P1✅ P2🟡 P3✅ P4🟡

The owner wants a character that speaks the owner's narration in the videos Jerv makes, and asked
for a puppet look over a lifelike talking head (2026-12-29: "a puppet might be the best
description of what I'm looking for"). The research behind this plan (open-source talking
heads, stylized avatars, and a 2D puppet driven by Rhubarb Lip Sync) is the Claude Doc
"Talking avatars for narrated videos"; it recommends the puppet, and the owner agreed.

What he picked, in order:

- **Two locked puppets.** *Tinker Tom* (an old tinkerer: tufts of gray hair, full beard,
  loupe, apron) and *Scout* (a white phone-faced robot with a violet face light, orange
  ears and treads). Locked means nothing ever overwrites them; they are also the examples
  the generator learns from.
- **One screen, mock E** (`../mocks/puppets/e-generate.html`, 2026-12-29): "I kind of just
  want a puppet and then a button next to it says generate … put in a text prompt and then
  it will go ahead and generate a new puppet from that." The puppet sits on top and talks
  when tapped, a prompt box and **Generate** sit under it, the result is kept or tried
  again, and kept puppets sit in a strip at the bottom. The earlier four-screen set
  (library, test screen, tabbed editor) was not picked.
- **An open prompt.** "I do want to make sure the prompt isn't locked down too hard because
  I want to probably push the aesthetic different ways with the generator and see where we
  can go." So the generator draws the whole character, not a pick from fixed options (§2).
- **Puppets in videos.** Jerv adds one as a presenter in a corner, or as a full-frame
  talking character, when asked in chat (mock D's chat frames, `../mocks/puppets/d-video.html`).

Out of scope here: the J panels' live mouth (a firmware change answered in the same thread;
it gets its own plan if the owner wants it), and photo-real talking heads.

## 1. How a puppet talks

Rhubarb Lip Sync (MIT, v1.14) reads a WAV and its text and returns mouth cues: a list of
`{start, end, value}` with values A to H and X (rest). Measured in a sandbox with 4 cores,
14 s of Kokoro speech took 8.4 s, so it runs once per narration line at narration time and
never at render time. Its cues are saved beside each line in the narration manifest.
A read that comes back as one shape held over the line (a shape over a second long, or fewer
than two a second of speech) is read again with Rhubarb's phonetic recognizer, and dropped when
that is no better, so the puppet babbles in time instead of holding its mouth shut: on one of
the owner's cloned voices the word recognizer held a "B" over all 1.5 s of "Hello how are you
today" (the owner's report: "Just the custom voice made in the puppet screen doesn't work").
Pauses are rested before a read is judged, and both reads share the one budget. `/api/debug/puppets/{id}/say` reads a
line's cues on the box without its audio.

On a cloned voice the mouth often didn't match the voice ("The Keeper's Light", 2027-01-01).
The timing was right, within 50 ms of the audio on every line. The shapes were the problem.
Rhubarb held B, its near-shut consonant, through 47% of the syllables' loud voiced peaks, and
the fixed silence bar rested the mouth on whole words of the voice, which speaks about 6 dB
under Kokoro. The quiet bar now follows the line's own loud level (an eighth of it, never over
Kokoro's 0.01). A cue that runs from a word into a pause, or over one between two words, rests only for the pause. A
syllable's peak that lands on a rest, or on a B held 0.2 s or longer, opens to C for 0.12 s
around it. On that video this cut the peaks shown near-shut from 48% to 15%, most of the rest
being real closures. `watch_video` also says a watch can't judge lip sync: Jerv had told the
owner the mouth was "synced to every line" from a silent 4 fps grid.

The owner then found some syllables still ran together. On that video 28% of neighboring
syllables showed one mouth from peak to peak. Rhubarb often put a B between them, but only a
frame or two long, and the driver merges a B under three frames inside open speech as a blip.
Where the voice dips under 0.6 of the softer of two peaks 0.45 s or less apart, a B near the
dip now grows to 0.11 s from its open neighbors' spare, or, where one open look (C and H are
one) spans both peaks, a B of 0.11 s goes in at the dip. A parting stays 0.03 s clear of both
peaks, so it never shuts a vowel. That cut the one-mouth pairs to 19%.

Research the owner asked for the same day (Williams' dialogue chapter, Rhubarb's own timing
rules, JALI, lip-reading and A/V-sync studies) found sync reads by rhythm and size more than by
which vowel shows. Three rules came of it. In each phrase (syllable peaks 0.5 s or less apart)
the loudest quarter of the syllables (at least one, so a lone word pops too) go a size up for
0.1 s at their peak (eh to ah, oo to oh). In a phrase of three or more, the quietest 40% drop
one size (ah to eh, oh to oo). A popped ah keeps its full 0.1 s, and the partings between
syllables are cut around it. An m/b/p or f/v holds three frames (100 ms). It takes that time
from the sound before, staying clear of that syllable's peak, else from a rest after it. It
never takes time from the vowel after, as Rhubarb ends a closure on its release. And the
driver reads each two-frame step at its middle, so with its one-frame lead a painted mouth
lands on its sound or up to two frames early, never late: read at a step's start, a mouth that
began just after it showed up to a frame late, and viewers notice sound ahead of picture at
about 45 ms.

The same research named forced alignment as the accurate way to time a mouth: hear the
line's known words in the audio, rather than guess the sounds the way Rhubarb does. So a line
with words is now timed by a speech-sound aligner (`sadda-speech/wav2vec2-espeak-ctc`,
Apache-2.0, Meta's `wav2vec2-lv-60-espeak-cv-ft` as ONNX). espeak-ng turns the words into
phonemes, and the model places each one in the audio at 20 ms. Every voice gets this,
the owner's cloned one included. Each phone shows its shape from 30 ms before its mark to the
next phone's. An h takes its vowel's shape, a short i shows eh (the painted ee barely differs
from rest), and a gap over 0.3 s holds the phone 0.2 s and then rests. The same silence,
size and closure passes then run as on a Rhubarb read. On "The Keeper's Light" it was as
loudness-true as the Rhubarb read (vowels within 10 ms of their peaks), and the syllable
pairs sharing one mouth fell from 23 to 18. It reads about three times faster than real time
on its two threads, so a line over 30 s goes to Rhubarb. The model is published in fp16, and the image upcasts it to fp32 (about
1.3 GB), which ran five times faster on CPU with identical alignments. It is loaded on the
first line and let go after five idle minutes. A line without words, one the aligner cannot
place, or a box without the model goes to Rhubarb as before.

Rhubarb goes in the `tts-stt` container as `POST /mouth` (a WAV plus the line's text in,
the cues out), because that container already holds every narration WAV's voice and runs
on the CPU. The binary and its acoustic model are baked into the image like the Kokoro
weights, so it arrives with Ops → Update's image rebuild and needs no terminal step;
`scripts/dev-setup.sh` gets the same download for local tests.

The page draws the puppet with one helper, `jb_puppet.js`, beside `jb_fx.js`. It puts every
mouth change, blink, brow lift and head bob on the paused GSAP timeline from the cues and a
seeded clock, so a frame looks the same in every render worker and in `check_video`'s
stills. The jaw does the opening (the top lip barely moves and the bottom one drops), so a
mouth under a mustache or a visor stays tucked against it, and each shape shows 60 ms
before its sound, which reads as on time where a mouth landing with the sound reads late
(owner, 2026-12-29: "the mouth needs a little bit of work to get it lined up").
The PWA's preview runs the same file, so what the owner sees on the Puppets screen is
what renders. A copy lives in the frontend (`frontend/src/puppets/jb_puppet.js`, bundled with
the app rather than fetched from the box), and a backend test pins it to this file byte for
byte. The screen has no GSAP timeline, so it hands the driver a stand-in and calls the draw it
returns with the audio's clock.

## 2. The rig: an open look with a fixed skeleton

A generated puppet is a sanitized SVG with a few named parts the helper animates. Anything
else in it is the generator's to draw: species, style, shape, colors, outfit, props, a
background. The rig:

| Part | Required | What the helper does with it |
|---|---|---|
| `#head` | yes | bobs and tilts it a little with speech; the mouth, eyes and brows must sit inside it |
| `#mouth` | yes | a rectangle that marks where the mouth goes and how big; the helper draws the mouth there in the rig's `mouth` style and colors |
| `#eye-l`, `#eye-r` | yes | blinks each by squashing it around its center; `#pupil-l`/`#pupil-r` inside, if present, glance about |
| `#brow-l`, `#brow-r` | no | lifts them on stressed words |
| `#body` | no | stays still; breathing is a slight scale |

Mouth styles the helper draws (the generator picks one and its colors): `lips` (an
outlined mouth with a soft fill and a tinted tongue, no teeth, per the owner's "I didn't
like the detailed mouth with the teeth"), `screen` (a glowing line on a robot's face, like
Scout's), `bars` (an LED bar), and `beak`. Each maps the nine cue values to its own shapes,
blended over 70 ms so diction reads.

The parts are named by id in the generator's SVG, but ids are global in a page, and two
puppets can share one (the saved strip, a presenter beside a full-frame puppet). So when a rig
is drawn, every id in it (the parts and the generator's own gradients, filters, clips and
masks) is prefixed with the puppet's own key, and every `#…` and `url(#…)` reference is
rewritten to match. The mouth box is read in the head's own coordinates, so it stays put
under the generator's transforms.

Why the mouth and eyes stay engine-drawn: they are the parts that must move per frame, and
a model drawing nine mouth shapes per character would be slow and uneven. The rest of the
look is free.

**Sanitizing.** It renders in the owner's browser and in the renderer, so this is a security
path and gets 100% test coverage. The sanitizer:

- refuses any `<!` declaration or `<?` instruction before parsing, so there is no DOCTYPE and no
  entity to expand, then parses with the standard library (no new dependency) and writes out
  the parsed tree, never the original text, so a parser difference can't carry anything
  through;
- keeps an element and attribute allowlist (shapes, paths, groups, gradients, a short list of
  filter primitives, text, clip paths, masks, and `use` pointing at a local fragment only);
- drops `script`, `foreignObject`, `style` elements (they would restyle the whole PWA page),
  SMIL (`animate`, `set`), `feImage`, event attributes, any `href` that is not a `#` fragment,
  and any `url()` that is not a local `#` reference;
- keeps inline `style` attributes only for an allowlist of paint properties;
- caps the size, the element count, the nesting depth, and filter cost (a blur radius cap and
  no `feTurbulence` at all), so one rig can't stall a render worker.

It runs again every time a rig is read or embedded, not only when it is generated, so a
tightened sanitizer covers puppets kept before the change.

## 3. Generating

`generate_puppet` takes the owner's words and returns a new puppet: name, rig SVG, mouth
style, Kokoro voice and speed, and a motion profile (bob, blink rate, brow lift). It runs
through the LLM adapter as one call with a dedicated prompt file. The prompt carries the
rig contract, Tom's and Scout's SVG as worked examples, and a note that the examples show
the format, not a style to copy. The answer is sanitized and checked for the rig's
required parts. The other fields are untrusted too: the voice must be one of the box's Kokoro
voices (the owner may later give it a Qwen3 speaker or one of their own cloned or designed
voices, which speak from the clone's recording, also in a video's narration; a puppet in a
video always speaks in its own voice, `video_assets voice_of`), speed and
motion are clamped to their ranges, and the name is escaped wherever it lands in a page. One failure is retried once with the checker's message, and a second
failure tells the owner what went wrong.

A generated puppet is saved at once as a draft row on the server; **Keep** marks it kept, and
drafts not kept are deleted after a day. The screen and the tools never send a rig back to the
box, only a puppet's id. **Try again** reruns the same words with a new seed. A kept puppet stores its prompt, so
the owner can refine it ("same, but taller and green"), which sends the kept puppet's SVG
back with the new words.

Open decision for P2: which model draws. The box has no cloud route any more (every router
task runs on the box's own models), so P2 measures the box's models it can load on ten prompts
across styles and reports to the owner before choosing a default. The pick is the
`puppet.draw` task's model in LLM settings, not fixed in code.

**Picture mode (P4, test feature).** A Drawing / Clay switch beside Generate. Clay asks the
box's image model (FLUX.2 klein, the 9B when it is installed and switched on, else the 4B:
the owner's pick on 2027-01-01, after the 9B held a shrug and read its mouths clearer for
about twice the time an edit; `puppet_picture.OnHd`) for a close-up claymation face of the
subject the owner names, then edits that face eight times: blinking, and the mouth in seven shapes (mm, ee, eh,
ah, oh, oo, f/v). Only the part each edit changed is kept, the eyes' for the blink and the
mouth's for the rest, each toned to the face around it, so the expression never moves
between shapes. The rig is the face as one picture with those patches over it as small
pictures (`eye-l`, `eye-r`, `mouth-ee` …); `jb_puppet.js`'s `painted` mouth style shows one
mouth at a time for each mouth cue, never a blend of two (the owner's first look at a
crossfade: two mouths at once), and swaps the eyes for the blink. The edits' changes place
the mouth; a vision read does only when they don't. The eyes are read off what the blink
changed and the mouth edits didn't, and never at or under the mouth: a blink that took a
mustache off once had the mustache read as the eyes, flashing bare lips at every blink
("At rest the puppet keeps on flashing"); a stored rig whose blink sits on its mouth has the
blink emptied as it is read (`puppets.mend_rig`). The sanitizer keeps an `<image>` only
for a base64 JPEG or PNG whose bytes and header match, at most ten, so the rig is still one
self-contained SVG in the `rig` column (no blob). The style is clay alone: on 2026-12-30 the
owner tried photo, clay, comic and watercolor and liked only clay, and an early version that
laid the drawn puppets' cartoon mouth over the painting read as a sticker. The language
model can't redraw a painting, so a painted puppet has no change line; Try again paints
anew. The swaps follow replacement-mouth practice (Rhubarb's Hanna-Barbera set, Preston
Blair; animators "never show a viseme for less than two frames", arxiv.org/abs/1910.08685):
seven mouths, one per cue (mm for A, a near-shut slit for B, or f/v where the slit wasn't
painted, eh, ah, oh, oo, f/v); every mouth held at least two frames at 30 fps and swapped on
2s; a closure never dropped and lengthened from the shape before it; a D under three frames shown as C; a long D easing shut
through C; a closure opening into a long vowel through two frames of the near-shut mouth; one
frame of lead, since Rhubarb already anticipates closures; a blip of rest or near-shut under
four frames inside open speech merged away. A consonant whose own mouth wasn't painted rests
shut rather than showing a vowel's. A frame-by-frame review of a clay Tinker Tom (2026-12-30)
found three faults, now fixed. A consonant's thin teeth slit under a mustache was filtered
out as noise, so he spoke 44% of a line at rest. Rhubarb laid vowels over pauses; the speech
service now turns a cue that is mostly silence into a rest. Wide-grown patches carried each
edit's redrawn beard and mustache, which boiled on every swap; patches now hug the lips. The
backdrop is cut away so a painted puppet presents over a page's corner with the page around
it. The speech service's cutout model (BiRefNet-lite, `POST /matte`, about 10 s on the CPU in a short-lived process that peaks near 7 GB) says
how much of each pixel is the character, and that coverage enters the rig as one gray picture
masking the head: a real soft edge with no screen, so no screen color creeps into the rim (owner,
2026-12-30: "Were getting green fringe still.... Is the a better way?"; a dark backdrop was ruled
out because it disappears into black hair and hats). The rig fence allows that one picture in a
mask only when the mask is that picture alone and one part uses it. On a box without the model,
or when its cutout keeps no face-sized share, the older way runs: the painting is moved onto a
flat green screen by its own edit (magenta for a mostly green character), so the screen never
recolors the character. The screen is filled from the edges
on a 256-px copy, and the outline that leaves is smoothed (a median drops notches, a mean
rounds steps). Backdrop left inside it, beside a neck, is cut back out as even-odd holes, and
the rig masks its pictures with that outline through a small blur, so the edge is soft. The screen's
color is taken out of the pixels around the edge (despill), so the rim it lights doesn't glow. There
is no cut when what's left isn't a character's share of the picture. Each edit is also looked
over by the vision model against the face (owner, 2026-12-30: a mouth edit gave a clean-shaven
man a mustache). A mouth is also checked against a short description of its own shape, and
each shape that shows the upper teeth is shown beside the first such shape kept, so teeth that
moved, grew or changed fail it (owner, 2026-12-30: "tell the local model what it should be
looking at for each mouth position"; "teeth are moving positions"). One that fails is painted
once more with the next seed, and a mouth that still fails is left out. Four looks share
the pipeline (`puppet_picture.Look`): Clay; Cartoon, a flat 2D animated look with clay's seven
mouths ("maybe add a full cartoon style too"); Comic, an inked comic-book hero with the same
seven ("something like heavily... comic book hero style"), at the middle of three strengths
the owner was shown painted from test faces; and Felt, a foam-and-fleece TV hand puppet
whose hinged jaw has only a nearly shut and a modest open mouth ("muppets should have more
limited mouth", "an almost closed for this like s f w"), the driver sending an f or a w to the
nearly shut one. A photo can stand in for the words: one edit turns whoever is in it into the
look, kept recognizable ("Can a puppet take a picture reference?"), set first on a square
plain border with room around it so a close-up keeps its whole head and beard ("Stayed too
zoomed in"), asked for the whole head and the shoulders but never for "all of its hair", which grew hair on
bald heads ("ended up getting a lot more hair"); asked for the head alone, a close selfie came
back in clay as a head on a stand ("Claymation heads often get no shoulders?"). With no words beside it, the photo is read first
for who it shows ("a young woman with a buzz cut") and the edit is told: without that, a
buzz-cut woman came out a man in cartoon and comic alike. A painted puppet's first voice is of the kind its words or that read say (a woman's for a
woman or a girl, where every painting took the default man's), and a voice made for a photo
puppet with no words is grown from its face read the same way. A new puppet speaks in a Qwen3 speaker of the kind its Kokoro pick was (a man's or
a woman's) while the box has them, as puppets and narrators lean on the newer engine and
everyday speech stays on Kokoro (`puppets.qwen_voice`). A puppet's voice is picked
from the roster (`PATCH voice`), or made for it (owner, 2026-12-31: "an option to
auto-generate a voice ... a description that matches the puppet"): `POST
/{id}/voice/describe` is a job whose live feed streams `description` events as the model
writes a voice from the puppet's name and words (`voice_describe`), and `POST
/{id}/voice/design` makes the edited description with VoiceDesign, keeps it as one of the
owner's voices and sets it as the puppet's. Both hold the one-at-a-time drawing hold, so the
painter and the voice models never load over each other. A painted puppet is changed from its own pictures, read back
out of its rig (`puppet_picture.repaint`), each change saved as a new draft so the one before
is kept as a version: typed words edit the face and paint it through again; one mouth is
repainted with the words as its change; or the mouth's box is moved and every mouth repainted
there (owner, 2026-12-30: "I need a separate edit puppet", "need to be able to edit mouth
position too"). The screen splits into New puppet and Edit puppet tabs (DESIGN.md
"Puppets"): the Look switch (Drawing, Clay, Felt, Cartoon, Comic) and Add a photo in New; the change
line, a grid of mouth close-ups with Repaint, a box dragged on the stage to move the mouth,
Save, Save as new and Discard for a change, name, and a voice picker with Randomize in Edit. A mouth edit that misses only its shape is kept over
none after up to three paintings, and one that changed the face is left out and shown as
missing in Edit's mouth grid to paint again. The face's facial hair is read once and named in
every mouth edit: told only "do not remove a mustache", the edits lost a beard 4 of 4 times,
and named, kept it 4 of 4 (owner, 2026-12-30: "Lots of repaint and fail"). It is marked as a test until the
owner has tried it. The first picture mode's few
puppets (that morning, eyes drawn through a `<pattern>` the fence no longer keeps) are refused
on read and drop from the list; they were test drafts, and painting again remakes them.

## 4. Storage and tools

- **`puppets` table**: box-wide under the `general` domain's policy (the box has one owner),
  RLS-fenced with its isolation test. An owner chat that reads no domains (Research, a spoken
  turn) reads puppets as the owner narrowed to `general`, as the food log and cards do, so Jerv
  there lists the owner's saved puppets rather than only Tom and Scout. Columns: id, name,
  prompt, rig (sanitized SVG text), mouth style and colors, voice and speed, motion, seed,
  source (`generated` or `picture`), kept, created and updated times, and `parent_id`
  (migration 0445): a draft whose `parent_id` is set is a change to that puppet, not saved
  yet. A puppet is saved or modified (owner, 2027-01-01): the screen shows it Modified with
  Save (`POST /api/puppets/{change}/save` writes the change over the puppet, which keeps its
  id and name, so a video made with it still finds it), Save as new (`PATCH detach`), or
  Discard. A puppet has one change at a time (a change to a change replaces it, the box
  drops the old one), the sweep never takes a change, a draft not kept yet has no change (its
  change is a new draft), and deleting the puppet takes its change with it. There are no version pills; picture mode (P4) adds its picture's blob through the
  storage abstraction. Tom and Scout are not rows: they ship as files
  in the backend and are always listed first, locked.
- **Box API** for the screen: list, get, generate (a background job the screen polls, one at
  a time, since a drawing outlasts a request through the tunnel), keep, rename, delete, and
  test-speak
  (speaks a line in the puppet's voice through Kokoro and Rhubarb and returns the WAV and
  cues).
- **Agent tools** (`agent/puppettools.py`). `puppets` lists characters, Tom and Scout first,
  then the kept ones (the day's drafts with `drafts=true`), or gets one by id.
  `generate_puppet` is the generator above. It saves its drawing as a draft and hands back
  the draft's id and details, so Jerv can use it in a video at once. Its drawing shares the
  screen's one-at-a-time hold on the model (`puppet_gen.claim`, `DrawBusy`). A draft goes a
  day after it was drawn, so `puppets keep=true` keeps one when the owner says to, as do the
  card's Keep and the Puppets screen. Each has `show`: `puppets show=true` posts the cast as
  the `puppet_cast` card (a stage and a strip that talk on a tap; default false), and
  `generate_puppet` posts the drawing talking as `puppet_draft`, with Keep and Try again
  (default true, since the owner asked to see a new character). `show=false` is data only,
  per the project rule. `puppets look=true` renders one puppet on the screen's stage
  through the egress-free htmlrender sidecar, so Jerv can judge a drawing it made and redraw
  it with `start_from` until it is right; the picture goes to a model that sees, and a
  separate vision read in words to one that cannot. `puppets name` renames a saved one, so
  Jerv can name a puppet it drew for a video (owner, 2026-12-30: "iterate and view the
  puppet until it's happy").
  Both go to Jerv, not to the panel or GrowBot personas, and only where videos are made.
- **In videos.** `make_video`'s slideshow, parallax and chart_story recipes (the ones that play
  narration; a title card plays none) take
  `presenter: {puppet, corner, size}`, and a new `puppet` recipe makes a full-frame talking
  character over a background. `puppet` is Tom, Scout or a saved puppet's id, drafts too; the
  video tools look the id up on the RLS-scoped session and hand it to the recipe as `cast`,
  so Tom and Scout can never be stood in for. The recipe embeds the rig and the narration's cues; the
  page's outline lists the presenter, so `check_video` names it. A hand-written page takes one
  too, through `check_video draft_id presenter` (`puppets.add_presenter`): the box goes last
  inside the composition root and the mount runs after the page's scripts, on the timeline the
  page hands the renderer (owner, 2026-12-29: "add a tom presenter to the news report").

## 5. Waves

- **P0 ✅ — plan and mocks.** This plan; the picked mock E and the video-chat mock D in
  `../mocks/puppets/`.
- **P1 ✅ — the talking puppet.** Rhubarb in `tts-stt` (`/mouth`, baked by Ops → Update,
  fetched by `dev-setup.sh` for the real-binary test) and each narration line's cues saved as
  `mouth` in the manifest; `jb_puppet.js` with the four mouth styles, driven by a tween's
  property setter so a seek that suppresses callbacks still draws it; Tom and Scout as rig SVG
  (`video/puppet_rigs/`); the sanitizer and id prefixing (`video/puppets.py`); the `presenter`
  option and the `puppet` recipe, with Tom and Scout only. The fence prices a rig by what it
  draws, copies and masks included, and refuses dashes and transforms on moving parts. The
  on-box check (a video with Tom presenting) rides with P3's first "Say something" test.
- **P2 🟡 — the generator.** The `puppets` table and API, `generate_puppet` and `puppets`
  (with `show`), the prompt file, the model measurement (§3 open decision), and generated
  puppets accepted by the recipes. Landed first (P2a): `app.puppets` (migration 0427), the
  repo (`video/puppet_store.py`, drafts swept after a day), the generator
  (`video/puppet_gen.py`, `puppet_draw.prompt`, its own `puppet.draw` route so the model is a
  pick in LLM settings, and a per-call `model` for the measurement), and `/api/puppets` (list,
  get, generate as a polled job, keep and rename, delete, and `say`, a typed line in the
  puppet's voice with its cues). Then (P2b) the two agent tools, data only, and recipes and
  `check_video`'s presenter taking a saved puppet's id. Still to come: the measurement.
- **P3 ✅ — the Puppets screen.** `PuppetsScreen.tsx`, from a launcher tile beside Cast
  (DESIGN.md "Puppets"). The list and job answers carry `svg` and `thumb`, each the rig
  fenced again under its own key, so the stage and the strip never share an id. Mock E in the
  PWA: preview, Generate, Keep
  or Try again, the saved strip with rename and delete, and a **Say something** box under the
  puppet: any typed line is spoken in that puppet's voice through Kokoro and Rhubarb and played
  with the puppet talking, for a saved puppet or a draft before it is kept (owner, 2026-12-29:
  "we can just put in text and have him talk it and make sure it looks okay there").
- **After P3 (2026-12-30).** Two black lab drawings worked on the box but never showed: the
  screen stopped following a drawing once closed and listed kept puppets only. It now lists
  the day's drafts, picks a running drawing back up, streams the model's thinking
  (`live.watching` into the job, then piece by piece to the screen over
  `GET /api/puppets/jobs/{id}/live`; the poll carries only the result), and keeps the last tries with their thinking and errors
  (`GET /api/puppets/jobs`, in memory until a restart). The measurement runs from a debug
  token through `POST /api/debug/puppets/draw` (`debug-connect.sh puppet-draw`).
  The screen's **What should change?** line redraws the shown puppet from the owner's words
  through the same `start_from` path jerv's `generate_puppet` already had.
- **P4 — picture mode.** 🟡 Built as a test switch on the screen (clay face, blink, seven painted mouth shapes); waits on the owner's try.

## 6. Risks

- **The model draws badly.** Measured in P2 before any default is chosen; the locked pair
  keep the feature useful either way.
- **Rhubarb on the box's CPU** competes with Kokoro during long narrations. It runs after
  each line lands, in the same background job; if it slows a long script past the owner's
  patience, the fallback is the seeded babble a line without cues already gets (mouth shapes
  in time with the line, not its words), which costs nothing. Kokoro (kokoro-onnx) gives no per-phoneme timings to use.
- **A hostile SVG** in a prompt-injected generation. The sanitizer is the fence, tested at
  100%, and the PWA and the renderer only ever draw a rig that passed it.

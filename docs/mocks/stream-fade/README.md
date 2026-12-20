# GUI gate: fade-in for fast streaming text

> **Status:** Plan · **Last verified:** 2026-12-18 — **Decided 2026-12-18: A, word fade** (`a-word-fade.html`) is the binding spec, built as `frontend/src/streamFade.ts` (DESIGN.md "Motion"), its fade since lengthened to 400 ms (`../stream-scroll/`, 2026-12-19); B and C are kept as the rivals. Three mocks for one fade-in effect that every streaming surface on the box shares, replacing today's three typewriter reveals (owner 2026-12-18: "a fade in effect that can handle the speed and still be realtime … the existing ones on box are no good and should be scrapped … refactored to a single show effect for all streaming text").

Each mock streams a fake Gufo turn (thinking trace, then answer) into a dark and a light phone,
plus the Vitals one-line ticker and a running call's four-line page, all driven by one shared
clock (`stream.js`). Controls set the speed (30 to 400 tok/s), the delivery cadence (per token,
50 ms batches, 250 ms slices) and the fade on or off. The HUD reports fps, the worst frame, how
many nodes are animating, the most delay the effect added before a word started to show, and
that nothing is queued behind the stream. Text is placed the moment it arrives in all three;
only its appearance is eased, and a piece that has finished fading folds back into one plain
text node so a long answer never carries thousands of spans.

| Mock | Idea | Trade-off |
|---|---|---|
| `a-word-fade.html` | Each word fades up over 240 ms ease-out; a burst delivered at once ripples across its words over at most 80 ms. | The familiar look (LibreChat, Streamdown). Adds up to 80 ms before the last word of a burst starts to show; about 300 animating spans at 400 tok/s, 60 fps headless. |
| `b-soft-edge.html` | Whatever lands in one frame is one piece, faded over 400 ms with no stagger: a soft gradient at the writing edge. | Zero added delay and the fewest nodes (one per frame per surface). A 250 ms slice reads as one soft block rather than a ripple. |
| `c-ink-settle.html` | Word fade plus a settle: each word arrives slightly blurred in the surface's accent and sharpens to the text color over 420 ms. | The most alive. The blur is the costly part: headless (no GPU) it fell to about 40 fps at 400 tok/s, so it needs a check on the phone. |

## What it replaced

Three separate reveals, each with its own clock, all of them pacing (holding text back)
rather than fading:

- `frontend/src/agent/usePacedText.ts` `usePacedText`: the chat answer and the deep-research
  preview and reasoning, a typewriter at Settings' tokens/second (`tokenRate.ts`).
- `usePacedCount` in the same file: a tool call's draft window in the thinking trace.
- `frontend/src/screens/vitalsCalls.tsx` `LiveLine`: the Vitals ticker and four-line page, a
  `setInterval` typer.
- The thinking trace itself was not paced at all.

All of them now use `useStreamFade`, which paints the fade with the CSS Custom Highlight API on
one shared clock instead of per-word spans, so the renderer's DOM is untouched; the
tokens/second setting is gone (a fade has no rate).

## Prior art

- LibreChat's smooth streaming: per-word fade on the latest response including reasoning, the
  caret hidden while it runs, no re-animation on reconnect, off under reduced motion.
  <https://www.librechat.ai/docs/features/smooth_streaming>
- Streamdown's animate plugin: a rehype pass splits text nodes into per-word spans (code, math
  and SVG skipped), `Intl.Segmenter` so a growing emoji doesn't restart, 150 ms default and
  200 to 300 ms ease-out suggested for fast models, and the plugin dropped once the stream ends.
  <https://streamdown.ai/docs/animation>
- FlowToken: fadeIn, blurIn and slide variants for streamed Markdown, diffing so only new text
  animates. <https://github.com/ephibbs/flowtoken>

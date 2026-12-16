"""The 44px rule, gated on the controls R3f added (frontend/src/styles.css).

`docs/reference/DESIGN.md` is binding on two lines: *"Touch targets ≥ 44×44px"*, and
*"compact-variant rows may reduce to 36px height but never shrink tap areas below 44px
including padding."* Nothing enforced it, and R3f's review found three controls under it
— a `.chip` made a `<button>` is 3px of padding around 9px of text, about 17px of box,
and it sits INSIDE a stream row whose own tap opens the note screen, so a near-miss does
not no-op, it opens the wrong screen.

**Why the gate lives in pytest and reads a CSS file.** It is the shape
`test_tool_step_polish.py` and `test_live_phase_labels.py` already use — a Python test
parsing a frontend source that is the single source of truth. The frontend's own suite
cannot do it: jsdom computes no layout, so no rendering test can measure a tap target,
and vitest stubs a `?raw` stylesheet import to the empty string.

**Scoped to this wave's controls, not to every button in the app**, for the reason
§3b I4 gave when it scoped the live-phase gate: a gate that lands red over hundreds of
existing selectors is a gate that gets skipped. What it pins is that each of these three
reaches the minimum — and, for the one that shares a WRAPPING row with other tappables,
that it does so without taking their hit area with it (R3f's second review, finding 2:
a gate that asserts a declaration is not a gate that establishes the property named in
its own comment)."""

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_STYLES = _REPO / "frontend" / "src" / "styles.css"


def _rule(selector: str) -> str:
    """The declaration block of one rule, by its exact selector text."""
    src = _STYLES.read_text(encoding="utf-8")
    at = src.index(f"\n{selector} {{")
    return src[at : src.index("}", at)]


def _rules_for(selector: str) -> str:
    """Every declaration block that applies to `selector`, concatenated — including the
    ones it reaches through a comma-separated selector LIST. `_rule` finds a block by its
    exact selector text, which silently reads the wrong rule when a property is set on a
    group (`.a::after, .b::after { height: 44px }`) and refined per-selector below it: the
    grouped block is invisible to the first member and the second member's own block wins
    for the first. A floor set on a group is still a floor, so it has to be read as one."""
    src = _STYLES.read_text(encoding="utf-8")
    blocks = []
    for m in re.finditer(r"(?m)^((?:[^{}\n]+,\s*\n)*[^{}\n]+)\{([^}]*)\}", src):
        names = [part.strip() for part in m.group(1).split(",")]
        if selector in names:
            blocks.append(m.group(2))
    assert blocks, f"no rule declares {selector}"
    return "\n".join(blocks)


def _min_font_scale() -> float:
    """The smallest text size the app ships (`frontend/src/fontScale.ts`), read rather than
    hardcoded — add a smaller one and the tap-target arithmetic below is re-judged at it."""
    src = (_REPO / "frontend" / "src" / "fontScale.ts").read_text(encoding="utf-8")
    m = re.search(r"FONT_SCALES:\s*FontScale\[\]\s*=\s*\[([^\]]+)\]", src)
    assert m is not None, "fontScale.ts no longer declares FONT_SCALES"
    return min(int(v) for v in re.findall(r"\d+", m.group(1))) / 100


MIN_FONT_SCALE = _min_font_scale()


def test_the_streams_ask_chip_is_a_44px_box_that_cannot_overlap_its_neighbours() -> None:
    """The 44px minimum, and — the half the first version of this gate did not reach —
    that reaching it costs no OTHER tappable on the row its own hit area.

    ⟲ **It used to assert only that `button.chip-ask::before` declared `min-height: 44px`,
    which was true and did not establish what its comment claimed** (R3f's second review,
    finding 2). `.note-chips` is `flex-wrap: wrap` and holds the attachment links BEFORE
    this chip. On one line the bleeding pseudo-element was contained by the row's own
    floor; on two lines the wrapped chip's 44px pseudo reached ~6px up into line 1, and —
    absolutely positioned on a relative button, so painted after the static flex items —
    it won the hit test. A tap on the bottom third of an attachment chip opened the thread
    instead of the attachment, at ~400px with two ordinary filenames. The old assertions
    all passed over that.

    So this pins the PROPERTY instead: the chip's tap area is its own IN-FLOW box, which
    is the only shape that cannot reach a sibling, whatever the row does. It is the same
    trade `.fb-q-opt` makes below and for the same stated reason — a wrapping row of
    tappables is where a bleeding hit area stops being free."""
    # The premise the whole finding rests on, pinned so it cannot quietly stop being true:
    # the row WRAPS, and it holds other tap targets — the attachment links, rendered into
    # `.note-chips` ahead of this chip (`Stream.tsx`).
    assert re.search(r"flex-wrap:\s*wrap", _rule(".note-chips"))
    stream = (_REPO / "frontend" / "src" / "components" / "Stream.tsx").read_text(encoding="utf-8")
    chips_row = stream[stream.index('<div className="note-chips">') :]
    assert chips_row.index("<a\n") < chips_row.index("<AskChip")

    chip = _rule("button.chip-ask")
    assert re.search(r"min-width:\s*44px", chip)
    assert re.search(r"min-height:\s*44px", chip)
    # IN FLOW: no positioning on the chip, and no out-of-flow hit area hung off it. A
    # `position: absolute` pseudo is exactly what reached the neighboring chip, so its
    # absence is the property, not a style preference.
    assert not re.search(r"position:\s*(absolute|fixed|relative)", chip)
    # And no out-of-flow hit area is hung off the chip ANYWHERE in the sheet, however the
    # rule is spelled. ⟲ This was two literal substring checks for `button.chip-ask::before`
    # / `::after` (R3f's third review, finding 4), which a rule written `.chip-ask::before`,
    # `button.chip-ask:before` (one colon) or `.note-chips .chip-ask::after` walks straight
    # past — the property is about the chip, not about one way of naming it.
    src = _STYLES.read_text(encoding="utf-8")
    for at in (m.end() for m in re.finditer(r"\bchip-ask", src)):
        brace = src.find("{", at)
        # Only this selector of a comma list, so a pseudo on a SIBLING selector is not
        # read as one on the chip.
        tail = src[at : brace if brace != -1 else len(src)].split(",")[0]
        assert not re.search(r"::?(before|after)", tail), (
            f"a pseudo-element hit area is hung off the ask chip: {src[at - 8 : brace]!r}"
        )


def test_a_question_candidate_is_a_44px_box() -> None:
    """Here the BOX grows rather than a bleeding hit area, which is the one place this
    departs from the vitals precedent and does so on purpose: the candidates WRAP, so a
    hit area 44px tall centered on a 26px chip reaches ~9px into the row above and below,
    and a tap near the edge then lands on the WRONG candidate. Offering a mistaken pick
    is the mispairing this block exists to refuse, and the block has the vertical room a
    top bar does not."""
    opt = _rule(".fb-shell .fb-q-opt")
    assert re.search(r"min-width:\s*44px", opt)
    assert re.search(r"min-height:\s*44px", opt)


def test_a_questions_typed_field_is_44px_tall() -> None:
    """The field a no-candidate question gets, and the one "Something else" reveals."""
    assert re.search(r"min-height:\s*44px", _rule(".fb-shell .fb-q-input"))


def test_the_answers_action_row_clears_the_floor() -> None:
    """The Thought / Worked chips and the copy and play controls at the foot of an
    answer — four adjacent controls that were 22-25px tall.

    This row is the ONE path to both the thinking trace and what the turn wrote to the
    graph, and the owner reported not being able to see either ("when first analyzing
    the note, I can't see the thinking trace"; "I don't see how it actually added the
    entity to the database"). A control that small on the only road to the answer is
    part of that. `.fb-act-play` is also the LONG-PRESS target that arms auto-play — a
    gesture asked of a 25px box.

    ⟲ **The chip reaches the floor through a transparent bleed, and the other two
    directly, and the difference is not stylistic.** `.fb-act-copy` and `.fb-act-play`
    paint nothing (`background: none; border: none`), so a 44px box on the button IS a
    44px hit area and nothing else. `.fb-act-chip` paints: `.fb-act-think.on` and
    `.fb-act-work.on` tint its background and show its border, so the same declaration
    there would have drawn a 44px capsule around 12px of text on every answer in the app.
    A gate that only asserted `min-height` on all three would have passed over exactly
    that — the failure this file's own docstring names, "a gate that asserts a
    declaration is not a gate that establishes the property named in its own comment".

    ⟲ **All three reach the floor through an overlay now.** #1423 paired the glyphs at the
    row's end, which meant dropping the 44px WIDTH box off copy and play — two adjacent
    44px targets cannot also sit glyph-to-glyph — and taking the height back on an
    `::after` that extends OUTWARD into the empty half of the row. So the assertion moved
    with it: the floor lives on the overlay, not the button, and asserting `min-height` on
    the button here would now fail against a control that does clear the floor."""
    for selector in (".fb-shell .fb-act-copy", ".fb-shell .fb-act-play"):
        # The box stopped painting the target, so the overlay has to carry it.
        overlay = _rules_for(f"{selector}::after")
        assert re.search(r"height:\s*44px", overlay), selector
        assert re.search(r"transform:\s*translateY\(-50%\)", overlay), selector
    # The painted one: small chrome, 44px of reachable box centered on it.
    chip = _rule(".fb-shell .fb-act-chip")
    assert re.search(r"position:\s*relative", chip)
    assert not re.search(r"min-height:\s*44px", chip), "a painted chip must not BE 44px"
    bleed = _rule(".fb-shell .fb-act-chip::before")
    assert re.search(r"height:\s*44px", bleed)
    assert re.search(r"transform:\s*translateY\(-50%\)", bleed)


def test_the_mode_row_clears_the_floor_at_every_text_size() -> None:
    """The app's PRIMARY navigation. Its padding is expressed in `em` of a scaled font,
    so at the shipped 0.75 default it computed to ~37px and at 65% to ~34.6px: lowering
    the text size was shrinking every tap target with it. The 44px floor is absolute and
    must not ride `--font-scale`, so the rule needs a `min-height` in px and not padding
    alone."""
    seg = _rule(".seg")
    assert re.search(r"min-height:\s*44px", seg)


def test_the_icon_button_is_a_44px_box_that_does_not_crowd_its_neighbour() -> None:
    """`.icon-btn` is the top bar's glyph button AND the composer's paperclip and send.
    It was 8px of padding around a 22-24px glyph — 38px, or 40px in the composer.

    The second half is the one the first pass of this gate would have missed: the rule
    pulls its layout box back with `margin: -8px`, so the hit area bleeds 8px past what
    the flex `gap` spaces. At `gap: 14px` the paperclip's and send's 44px boxes
    OVERLAPPED by 2px, and a near-miss on attach does not no-op — it sends the note. The
    gap has to clear twice the bleed with room to spare.

    ⟲ **And it has to clear it at every text size.** #1420's scaling sweep took
    `.foot-icons` to `gap: calc(24px * var(--font-scale))` while the bleed it spaces stayed
    absolute, so the dead space thinned with the text: 2px at the shipped 75% default, and
    at 65% the two hit areas overlapped again by 0.4px — the exact failure the 24px was
    chosen to end, re-introduced by a rule that was only trying to make text smaller. A gap
    that scales is therefore read at the SMALLEST shipped scale, not at 100%, and that is
    what makes this gate catch the sweep rather than be silently un-matched by it.

    The composer's `.foot-icons` may sit edge to edge (0px clear, never overlapping): the
    owner traded its 8px of dead space for a tighter 20px glyph gap (2026-12-15). The top
    bar keeps the 8px."""
    btn = _rule(".icon-btn")
    assert re.search(r"min-width:\s*44px", btn)
    assert re.search(r"min-height:\s*44px", btn)
    bleed_m = re.search(r"margin:\s*-(\d+)px", btn)
    assert bleed_m is not None, ".icon-btn no longer pulls its layout box back"
    bleed = int(bleed_m.group(1))
    for row, floor in ((".foot-icons", 0), (".top-bar-right", 8)):
        rule = _rule(row)
        # An absolute gap holds at every size; a scaled one is only as wide as the smallest
        # scale makes it, so that is the width this floor has to be judged against.
        gap_m = re.search(r"gap:\s*(\d+(?:\.\d+)?)px", rule)
        scaled_m = re.search(
            r"gap:\s*calc\(\s*(\d+(?:\.\d+)?)px\s*\*\s*var\(--font-scale\)\s*\)", rule
        )
        if scaled_m is not None:
            gap = float(scaled_m.group(1)) * MIN_FONT_SCALE
        else:
            assert gap_m is not None, f"{row} declares no gap"
            gap = float(gap_m.group(1))
        clear = gap - 2 * bleed
        assert clear >= floor, f"{row}: {clear:.1f}px between hit areas" + (
            f" at the {MIN_FONT_SCALE:.0%} text size" if scaled_m else ""
        )


def test_the_older_notes_pill_is_a_button_with_a_buttons_floor() -> None:
    """DESIGN.md Buttons: "All 12px radius, 44px min height." It was ~22px — 9px of text
    in 5px of padding — and it is the only control in the empty upper half of the home
    screen.

    Through a bleed, like `.fb-act-chip` and for its reason: this pill is tinted and
    rounded, so a 44px box would draw a fat lozenge rather than a bigger target."""
    pill = _rule(".older-pill")
    assert re.search(r"position:\s*relative", pill)
    bleed = _rule(".older-pill::before")
    assert re.search(r"height:\s*44px", bleed)
    assert re.search(r"transform:\s*translateY\(-50%\)", bleed)


def test_the_ledgers_overflow_control_cannot_reach_the_worked_chip() -> None:
    """The ledger card renders directly above the activity strip, so its last control's
    hit area is a hair from the Worked chip's.

    A bleed is what this control would ordinarily get — it is a quiet "+N more" in the
    same register as `.entity-chip-more`, and painting a 44px box around eleven-pixel
    text is the thing bleeds exist to avoid. It does not get one, because `button.
    chip-ask` above already paid for that lesson on a wrapping row: an absolutely
    positioned pseudo is painted after the static siblings and WINS the hit test, so the
    bottom third of this control would open the Worked disclosure's neighbor instead of
    the steps. A ledger's last line is cheap to make tall. The property is that its tap
    area is its own in-flow box."""
    more = _rule(".fb-shell .fb-ledger-more")
    assert re.search(r"min-height:\s*44px", more)
    assert not re.search(r"position:\s*(absolute|fixed|relative)", more)
    # And no out-of-flow hit area hung off it anywhere in the sheet, however spelled.
    src = _STYLES.read_text(encoding="utf-8")
    for at in (m.end() for m in re.finditer(r"\bfb-ledger-more", src)):
        selector = src[at : src.find("{", at)]
        assert ":before" not in selector and ":after" not in selector


def test_the_composer_paperclip_sits_centered_and_clear_of_the_meter() -> None:
    """The paperclip's glyph sits as far from the meter (or pill) on its left as from send
    on its right, at every text size. The foot's own gap scales, so the margin that tops it
    up must cancel exactly that scaled term, leaving an absolute lead. The right side
    crosses two 2px glyph insets (one per `.icon-btn` box), the left only one, so the lead
    is the icon gap plus 2px — and it must still clear the paperclip's 8px bleed."""
    foot = _rule(".composer-foot")
    foot_m = re.search(r"\bgap:\s*calc\(\s*(\d+(?:\.\d+)?)px\s*\*\s*var\(--font-scale\)\s*\)", foot)
    assert foot_m is not None, ".composer-foot no longer declares a scaled gap"
    lead = _rule(".composer-foot > .foot-icons")
    lead_m = re.search(
        r"margin-left:\s*calc\(\s*(\d+(?:\.\d+)?)px\s*-\s*(\d+(?:\.\d+)?)px\s*\*\s*"
        r"var\(--font-scale\)\s*\)",
        lead,
    )
    assert lead_m is not None, "the paperclip lost its lead off the meter"
    assert float(lead_m.group(2)) == float(foot_m.group(1)), (
        "the lead no longer cancels the foot gap"
    )
    absolute = float(lead_m.group(1))
    gap_m = re.search(r"gap:\s*(\d+(?:\.\d+)?)px", _rule(".foot-icons"))
    assert gap_m is not None
    assert absolute == float(gap_m.group(1)) + 2, "the paperclip is off-centre"
    bleed_m = re.search(r"margin:\s*-(\d+)px", _rule(".icon-btn"))
    assert bleed_m is not None
    assert absolute - int(bleed_m.group(1)) >= 8, "the paperclip's hit area crowds the meter"

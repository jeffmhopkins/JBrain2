// The band picker: the front door to everything the radio does.
//
// Binding spec: docs/mocks/sdr-launcher/shapes.html — "the band picker is the front
// door", identical across all three shapes and therefore not part of what the owner
// chose between. 32 curated US sections, each carrying its own mode, step, channel
// spacing and sweep settings, because those settings are only correct TOGETHER
// (jbrain/sdr/bands.py says why at length).
//
// **Manual entry is the last item in the sheet, not a control on the surface.** The
// expert path reaches anywhere the radio does; it is simply not the ordinary way in,
// and putting it on the main screen would make the curated list look like a shortcut
// rather than the answer.
//
// **The filter and the Recent group are shape C** of `docs/mocks/band-recents/`, chosen
// 2026-09-07 over pinning recents alone and over reordering the whole list by use. The
// table reached 57 sections and the band you want is usually off-screen; at that size
// the fastest path is not scrolling at all. Empty, the field costs nothing — the list
// underneath is the one that was always there, with what this device tuned lately on
// top of it.

import { useEffect, useMemo, useState } from "react";
import { type BandPicks, loadPicks, notePick, recentlyPicked } from "../sdrBandPicks";
import {
  type BandSection,
  type SdrBands,
  type SpectrumRange,
  byBand,
  dutyNote,
  imageNote,
  loadBands,
  whyNotLive,
} from "../sdrBands";
import { MAX_MHZ, MIN_MHZ, whyNotSpannable, whyNotTunable } from "../sdrTunable";
import { Sheet } from "./Sheet";

export function SdrBandSheet({
  /** What the sheet is choosing FOR. `listen` offers every section; `spectrum` adds the
   *  duty-cycle cost and disables anything with no capture to draw it, with the reason
   *  on the row. Shortwave is on both lists now — the waterfall reads raw I/Q and no
   *  longer inherits the sweep tool's blind spot. */
  purpose,
  onPick,
  onClose,
}: {
  purpose: "listen" | "spectrum";
  onPick: (range: SpectrumRange, section: BandSection | null) => void;
  onClose: () => void;
}) {
  const [bands, setBands] = useState<SdrBands | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [manual, setManual] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [picks, setPicks] = useState<BandPicks>(() => loadPicks());

  function choose(section: BandSection) {
    setPicks(notePick(section.id));
    onPick({ section: section.id }, section);
  }

  const found = useMemo(() => (bands ? matching(bands.sections, query) : []), [bands, query]);
  const recent = useMemo(
    () => (bands ? recentlyPicked(bands.sections, picks, RECENT_SHOWN) : []),
    [bands, picks],
  );

  useEffect(() => {
    let alive = true;
    void loadBands().then(
      (next) => alive && setBands(next),
      () => alive && setError("Couldn't read the band table."),
    );
    return () => {
      alive = false;
    };
  }, []);

  return (
    <Sheet title="Choose a band" onClose={onClose}>
      {error && (
        <p className="radio-error" role="alert">
          {error}
        </p>
      )}
      {!bands && !error && <p className="radio-empty">Reading the band table…</p>}
      {bands && manual === null && (
        <>
          <div className="bfind">
            <input
              type="search"
              className="bfind-in"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Band, group or frequency"
              aria-label="Filter bands"
            />
          </div>
          <div className="bandlist">
            {query.trim() !== "" ? (
              <>
                <p className="bgroup">
                  {found.length} of {bands.sections.length}
                </p>
                {found.map((section) => (
                  <BandRow
                    key={section.id}
                    section={section}
                    purpose={purpose}
                    onPick={() => choose(section)}
                  />
                ))}
                {found.length === 0 && (
                  <p className="sheet-hint">
                    Nothing matches. Any frequency the radio reaches can still be entered by hand
                    below.
                  </p>
                )}
              </>
            ) : (
              <>
                {recent.length > 0 && (
                  <>
                    <p className="bgroup">Recent</p>
                    {recent.map((section) => (
                      <BandRow
                        key={`recent-${section.id}`}
                        section={section}
                        purpose={purpose}
                        onPick={() => choose(section)}
                      />
                    ))}
                  </>
                )}
                {byBand(bands.sections).map(([band, sections]) => (
                  <div key={band}>
                    <p className="bgroup">{band}</p>
                    {sections.map((section) => (
                      <BandRow
                        key={section.id}
                        section={section}
                        purpose={purpose}
                        onPick={() => choose(section)}
                      />
                    ))}
                  </div>
                ))}
              </>
            )}
            <button type="button" className="bitem" onClick={() => setManual("")}>
              <span className="bband">
                <span className="bt">Enter a frequency…</span>
                <span className="bd">
                  Anywhere from {MIN_MHZ} to {MAX_MHZ} MHz. Settings are inherited from whichever
                  section it lands in.
                </span>
              </span>
            </button>
          </div>
        </>
      )}
      {bands && manual !== null && (
        <ManualEntry
          bands={bands}
          purpose={purpose}
          value={manual}
          onChange={setManual}
          onPick={onPick}
          onBack={() => setManual(null)}
        />
      )}
    </Sheet>
  );
}

/** How many recently-picked bands lead the list. Four: enough to cover a session's
 *  worth of habits, few enough that the groups below are still visible without
 *  scrolling — the whole point of the shape is that the list underneath is unchanged. */
const RECENT_SHOWN = 4;

/**
 * The sections a query matches — name, group, note or frequency.
 *
 * The frequency is matched as the RANGE READ OFF THE ROW ("7.125-7.300"), not as a
 * number compared against the edges: someone typing 27 means the CB band, and someone
 * typing 162 means the weather radio, and neither is asking for a numeric comparison
 * they would have to be precise about. It is the string the owner can see.
 */
export function matching(sections: readonly BandSection[], query: string): BandSection[] {
  const want = query.trim().toLowerCase();
  if (want === "") return [...sections];
  return sections.filter((section) =>
    [section.name, section.band, section.note, `${edge(section.start_hz)}-${edge(section.stop_hz)}`]
      .join(" ")
      .toLowerCase()
      .includes(want),
  );
}

function BandRow({
  section,
  purpose,
  onPick,
}: {
  section: BandSection;
  purpose: "listen" | "spectrum";
  onPick: () => void;
}) {
  // Only the waterfall has bands it cannot reach. Listening works everywhere the radio
  // tunes — including the shortwave the sweep tool cannot touch — so disabling a row
  // for the tuner would take away something that works.
  const refusal = purpose === "spectrum" ? whyNotLive(section) : null;
  const duty = purpose === "spectrum" ? dutyNote(section) : null;
  // Said on both purposes, because the fold is in the SIGNAL rather than in the
  // picture: a station folded in from 21.4 MHz is as audible on a listen as it is
  // visible on a waterfall, and either way it is not where the label says it is.
  const image = imageNote(section);

  return (
    <button type="button" className="bitem" onClick={onPick} disabled={refusal !== null}>
      <span className="bband">
        <span className="bt">
          {section.band} · {section.name}
          {section.direct_sampling && <span className="btag hf">HF</span>}
          {section.hops > 1 && <span className="btag slow">{section.hops} hops</span>}
        </span>
        <span className="bd">{refusal ?? duty ?? section.note}</span>
        {image && <span className="bd">{image}</span>}
      </span>
      <span className="bhz">
        {edge(section.start_hz)}–{edge(section.stop_hz)}
      </span>
    </button>
  );
}

/** The expert path. A frequency, and a width around it — because a waterfall needs a
 *  span and a single number is not one. The width defaults to the widest single hop the
 *  radio takes, which is the most that can be watched without the picture starting to
 *  miss things (bands.py, `HOP_MAX_HZ`). */
function ManualEntry({
  bands,
  purpose,
  value,
  onChange,
  onPick,
  onBack,
}: {
  bands: SdrBands;
  purpose: "listen" | "spectrum";
  value: string;
  onChange: (next: string) => void;
  onPick: (range: SpectrumRange, section: BandSection | null) => void;
  onBack: () => void;
}) {
  const [widthMhz, setWidthMhz] = useState(2);
  const at = Number.parseFloat(value);
  // NOT `bands.tuner_min_hz`, which is the R820T2 TUNER's floor and refuses everything
  // the box reaches with that tuner powered down. It refused a manual 4.625 MHz while
  // the picture behind this sheet was drawing 4.393-5.417 MHz from the 60 m button —
  // the band table could go somewhere the box's own entry field called unreachable.
  const low = MIN_MHZ;
  const high = MAX_MHZ;
  // A picture is a RANGE, so both its edges are checked; a tuned frequency is a point.
  // The aliasing hole is why that difference matters rather than being tidiness: a span
  // centered at 20 MHz passes a center-only test and is drawn half from a mirror of
  // somewhere else.
  const refusal =
    purpose === "spectrum" && widthMhz > 0
      ? whyNotSpannable(at - widthMhz / 2, at + widthMhz / 2)
      : whyNotTunable(at);
  const legal = refusal === null;
  // Which curated section it lands in, if any. Its settings are what a manual frequency
  // inherits — the alternative is asking the owner for a mode and a step they have no
  // way to know, on a band the table already describes.
  const landed =
    bands.sections.find((s) => at * 1_000_000 >= s.start_hz && at * 1_000_000 <= s.stop_hz) ?? null;

  return (
    <div className="manual">
      <button type="button" className="manual-back" onClick={onBack}>
        ‹ Back to the list
      </button>
      <label className="sheet-field" htmlFor="manual-mhz">
        Frequency (MHz)
        <input
          id="manual-mhz"
          inputMode="decimal"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={`${low} – ${high}`}
        />
      </label>
      {purpose === "spectrum" && (
        <label className="sheet-field" htmlFor="manual-width">
          Width (MHz)
          <input
            id="manual-width"
            inputMode="decimal"
            value={widthMhz}
            onChange={(event) => setWidthMhz(Number.parseFloat(event.target.value) || 0)}
          />
        </label>
      )}
      <p className="sheet-hint">
        {!value
          ? "Anywhere the radio reaches."
          : refusal !== null
            ? refusal
            : landed
              ? `Lands in ${landed.band} · ${landed.name} — ${landed.mode.toUpperCase()}, steps of ${landed.step_hz / 1000} kHz.`
              : "No curated section covers this, so it keeps the mode you are already on."}
      </p>
      <button
        type="button"
        className="sheet-primary"
        disabled={!legal || (purpose === "spectrum" && widthMhz <= 0)}
        onClick={() =>
          onPick(
            purpose === "spectrum"
              ? { startMhz: at - widthMhz / 2, stopMhz: at + widthMhz / 2 }
              : { startMhz: at, stopMhz: at },
            landed,
          )
        }
      >
        Go there
      </button>
    </div>
  );
}

/** A range EDGE in a list, abbreviated on purpose — "88–108", not "88.000–108.000".
 *  Deliberately not `mhz()`: this is a label for browsing, and the full precision that
 *  matters when naming a channel is noise in a column of thirty-two of them. */
function edge(hz: number): string {
  const at = hz / 1_000_000;
  if (at >= 100) return at.toFixed(0);
  if (at >= 1) return at.toFixed(1);
  return at.toFixed(3);
}

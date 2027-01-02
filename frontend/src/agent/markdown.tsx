// A small, safe Markdown renderer for assistant responses — builds React nodes
// (never dangerouslySetInnerHTML), so there's no injection surface, and it
// degrades unclosed constructs to text so a mid-stream partial answer still
// renders. Plain-text runs are additionally scanned for temporal tokens (explicit
// dates) and rendered as quiet <time> chips with a normalized tooltip. The inline
// scanner is the seam where entity/place/citation tokens slot in later.
//
// Math is the one exception to the no-innerHTML rule: models emit LaTeX shorthand
// ($…$, \(…\) inline; $$…$$, \[…\] display) that reads as raw markup otherwise, so
// we typeset it with KaTeX. KaTeX parses the LaTeX itself and emits only its own
// span markup — with trust off (the default) it can't render \href/\includegraphics
// or pass arbitrary HTML through — so injecting its output is safe. A delimiter is
// only consumed when it's balanced, so an unclosed $… in a streamed partial answer
// falls through to plain text rather than swallowing the rest of the bubble; and a
// balanced-but-not-yet-complete formula (display math reveals its body before the
// close) shows a subdued "building math render…" placeholder while `streaming`
// rather than KaTeX's bright-red parse error, settling to the typeset math (or, if
// still malformed, its raw source) once the turn finishes.

import katex from "katex";
import "katex/dist/katex.min.css";
import {
  Fragment,
  type ReactNode,
  type SyntheticEvent,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { faviconUrl } from "../api/client";
import {
  AlertTriangleIcon,
  CheckIcon,
  CopyIcon,
  ExternalLinkIcon,
  LinkIcon,
  PlaceIcon,
} from "../components/icons";
import { DOMAIN_COLOR } from "../notes/modes";
import { safeHref } from "../safeHref";
import { useStreamFade } from "../streamFade";
import { XPostCard } from "./XPostCard";
import { YouTubeCard } from "./YouTubeCard";
import { CodeBlock } from "./codeBlock";
import { type FenceLang, fenceLang } from "./codeLang";
import { OpenChatContext, settleChatLink } from "./openChat";
import type { ViewPayload } from "./types";
import { unmarkXEmbeds, xEmbeds } from "./xpost";
import { BARE_URL_SRC, type YouTubeRef, trimUrl, youtubeRefs } from "./youtube";

/** What a `[^n]` citation marker resolves to: an owner note (tap opens it, via
 * `onCite`), a graph entity (tap opens the entity, via `onCite`), or a web page (a
 * tappable favicon that opens the URL). Built by the surface from the turn's tool
 * sources, positional with the `[^n]` numbering. */
/** What a `[=n]` computation marker resolves to: the `code_run` view of the call that
 * produced the number, built by the surface from the turn's own steps. The marker names a
 * POSITION; everything shown comes from the persisted call. */
export interface CalcTarget {
  payload: ViewPayload;
}

export type CiteTarget =
  | { kind: "note"; noteId: string }
  | { kind: "entity"; entityId: string }
  | { kind: "web"; url: string; title: string; unopened?: boolean };

const MONTHS =
  "Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?";
// Explicit dates only — low false-positive: ISO (2026-03-19), "March 19, 1986",
// "19 March 1986", "March 2026".
const DATE = new RegExp(
  `\\b(\\d{4}-\\d{2}-\\d{2}|(?:${MONTHS})\\.?\\s+\\d{1,2}(?:,)?\\s+\\d{4}|\\d{1,2}\\s+(?:${MONTHS})\\.?\\s+\\d{4}|(?:${MONTHS})\\.?\\s+\\d{4})\\b`,
  "gi",
);
// Inline markdown: code first (so ** inside code is literal), then math (so * and
// _ inside a formula stay literal), then bold, italic, links, then `[^n]` source
// citations, then a browsing model's bare-URL citation (【https://…】). Emphasis
// can't hug a space (avoids "3 * 4 * 5"). Bold may hold an italic span, as in
// "**cannot write 1,000 *random* numbers**", which otherwise italicized the inner word and
// left both `**` on screen (2027-01-01). Inline math comes in two delimiters: `$…$`
// (guarded so it doesn't fire on currency — not adjacent to a digit, and content
// can't open/close on a space) and `\(…\)`; `$$…$$` is display math that happened to
// land mid-line.
// `[^n]` is the ASCII footnote the prompt asks for; `【^n】` / `【n】` is the
// fullwidth form a browsing model (gpt-oss) emits instead — recognized here (digits
// only, so CJK content like 【重要】 is untouched) so a disobedient turn's citation
// still becomes a tappable chip rather than leaking the raw token as prose.
// `<br>` (and `<br/>`/`<br />`, any case) is the one raw-HTML tag we honor: a GFM
// table cell can't hold a literal newline, so models emit `<br>` to break lines
// inside a cell — without this it leaks as the literal text "<br>". It renders to a
// real `<br>` node in every inline context (cells, list items, headings, prose).
const INLINE_TOKENS =
  /(`[^`]+`)|(\$\$(?! )[^\n]+?(?<! )\$\$)|((?<!\d)\$(?![ $])[^$\n]+?(?<! )\$(?!\d))|(\\\([^\n]+?\\\))|(\*\*(?! )(?:[^*\n]|\*(?![ *])[^*\n]+(?<! )\*(?:(?!\*)|(?=\*\*(?!\*))))+?(?<! )\*\*)|(\*(?! )[^*\n]+(?<! )\*)|(\[[^\]\n]+\]\([^)\n]+\))|(\[\^\d+(?:[ \t][^\]\n]{1,40})?\])|(\[=\d+\])|(【\^?\d+】)|(【\s*https?:\/\/[^】\n]+】)|(<[bB][rR]\s*\/?>)/;
// A bare URL comes last, so every token that can contain one (a markdown link, a citation
// bracket, code) claims it first.
const INLINE = new RegExp(`${INLINE_TOKENS.source}|(${BARE_URL_SRC})`);

const isIsoDate = (s: string): boolean => /^\d{4}-\d{2}-\d{2}$/.test(s);

// A browsing model (gpt-oss) emits source citations in its own notation —
// 【13†L9-L13】 (fullwidth brackets, a † dagger, optional line span), sometimes in
// ASCII [13†L9-L13]. They point at the model's internal browse state, not our note
// sources, so they can't become tappable chips — strip them (with one leading space
// if present) so the prose reads clean rather than leaking the raw token.
const MODEL_CITATION = /[ \t]?(?:【[^】\n]*†[^】\n]*】|\[[^\]\n]*†[^\]\n]*\])/g;
// A browsing model also sometimes narrates a source in prose — 【source: Wikipedia
// page for …】 — with no dagger and no URL, so it can't become a tappable chip. We
// now ask jerv to cite with [^n] markers instead (jerv.prompt), but strip this stray
// form as a fallback so a disobedient/legacy turn reads clean. Targeted to the
// "source" keyword so it never eats legitimate 【…】 brackets (e.g. CJK headings).
const SOURCE_PROSE = /[ \t]?【\s*source\b[^】\n]*】/gi;
export function stripModelCitations(text: string): string {
  return text.replace(MODEL_CITATION, "").replace(SOURCE_PROSE, "");
}

// gpt-oss writes its cursor number in Unicode superscripts (【⁴¹⁰†L1-L8】), so fold them
// back to ASCII before parsing the number.
const SUPERDIGIT: Record<string, string> = {
  "⁰": "0",
  "¹": "1",
  "²": "2",
  "³": "3",
  "⁴": "4",
  "⁵": "5",
  "⁶": "6",
  "⁷": "7",
  "⁸": "8",
  "⁹": "9",
};
// A harmony citation whose cursor is NUMERIC — 【N†…】 or [N†…], N ascii or superscript.
// Unlike a browse turn (where N is the model's private browse cursor, stripped above), a
// deep-research synthesizer is handed a NUMBERED sources list, so N *is* the source index.
const HARMONY_NUM_CITE =
  /【\s*([\d⁰¹²³⁴⁵⁶⁷⁸⁹]+)\s*†[^】\n]*】|\[\s*([\d⁰¹²³⁴⁵⁶⁷⁸⁹]+)\s*†[^\]\n]*\]/g;

/** Rewrite gpt-oss's harmony citations (【N†L1-L8】) to the `[^N]` footnotes the renderer
 * maps to `web_sources[N-1]`. Opt-in — used ONLY where N indexes a real numbered sources
 * list (a deep-research report), never on a browse turn where the cursor is meaningless. */
export function harmonyToFootnotes(text: string): string {
  return text.replace(HARMONY_NUM_CITE, (_m, curly?: string, square?: string) => {
    const raw = curly ?? square ?? "";
    const ascii = [...raw].map((c) => SUPERDIGIT[c] ?? c).join("");
    return `[^${ascii}]`;
  });
}

// Typeset a LaTeX fragment to KaTeX's own span markup, or null when it isn't valid
// (yet). `throwOnError: true` makes KaTeX throw on a parse/build error instead of
// emitting a bright-red error span — so a half-streamed formula ("\frac{a}{") reads
// as "not ready" rather than as a loud mistake. `strict: "ignore"` keeps
// unknown-command warnings out of the console.
function katexHtml(latex: string, displayMode: boolean): string | null {
  try {
    return katex.renderToString(latex, { displayMode, throwOnError: true, strict: "ignore" });
  } catch {
    return null;
  }
}

/** A LaTeX fragment typeset with KaTeX — inline by default, display (centered, own
 * line) when `display`. The rendered markup is KaTeX's own (trust off), so the
 * innerHTML carries no injection surface. When the LaTeX isn't valid yet: while the
 * answer is still streaming it shows a subdued "building math render…" placeholder
 * (the closing delimiter has arrived but the body is mid-token); once the turn has
 * settled, a still-malformed formula degrades to its raw source rather than vanish
 * or flash red. */
function MathPart({
  latex,
  display,
  streaming,
}: { latex: string; display?: boolean; streaming?: boolean }): ReactNode {
  const trimmed = latex.trim();
  const html = useMemo(() => katexHtml(trimmed, display ?? false), [trimmed, display]);
  if (html) {
    const cls = display ? "md-math-block" : "md-math";
    // biome-ignore lint/security/noDangerouslySetInnerHtml: KaTeX-generated markup, trust off — see file header
    return <span className={cls} dangerouslySetInnerHTML={{ __html: html }} />;
  }
  if (streaming) return <span className="md-math-pending">building math render…</span>;
  return display ? `$$${latex}$$` : `$${latex}$`;
}

function parseDate(raw: string): Date | null {
  const iso = isIsoDate(raw) ? `${raw}T00:00:00Z` : raw;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

function TemporalToken({ raw }: { raw: string }): ReactNode {
  const d = parseDate(raw);
  if (!d) return <time className="md-temporal">{raw}</time>;
  const title = new Intl.DateTimeFormat(undefined, {
    weekday: "long",
    year: "numeric",
    month: "long",
    day: "numeric",
    ...(isIsoDate(raw) ? { timeZone: "UTC" } : {}),
  }).format(d);
  return (
    <time className="md-temporal" dateTime={d.toISOString()} title={title}>
      {raw}
    </time>
  );
}

/** Split a plain-text run into strings and temporal <time> chips. */
function withTemporal(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of text.matchAll(DATE)) {
    const at = m.index ?? 0;
    if (at > last) out.push(text.slice(last, at));
    out.push(<TemporalToken key={`${key}-d${i++}`} raw={m[0]} />);
    last = at + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

// A place worth a map pin: a US postal address (ZIP-bearing, or a ZIP-less street
// address) or a raw GPS pair, each rendered with a small place glyph after it that
// deep-links to Google Maps. The scanner runs ahead of entity/temporal scanning so
// a multi-word address stays one unit (a city name that is also an entity doesn't
// fragment it).

// A Google Maps deep link — opens the native app on mobile, the web map elsewhere.
// The `search` endpoint takes a free-text address or a bare "lat,lng" pair equally.
const mapsUrl = (query: string): string =>
  `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(query)}`;

// US states gate address detection to a real locality (a bare "Foo 12345" is not
// an address). Matched case-sensitively — Titlecase names, uppercase codes — so a
// lowercase prose word ("in", "or") can't masquerade as a 2-letter code.
const STATE_NAMES =
  "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming|District of Columbia";
const STATE_CODES =
  "AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC";
const COUNTRY = "(?:\\s*,\\s*(?:USA|U\\.S\\.A\\.|United States))?";
// A US postal tail: up to a few comma-separated leads, then State + ZIP (+ZIP4 and
// country, both optional). A full state name may stand alone, but a 2-letter code
// must follow a comma (the "City, ST 12345" shape) — that comma is what keeps a
// stray uppercase word from reading as a code.
const ADDR_SRC = `(?:(?:[^,\\n]+,\\s*){0,3}(?:${STATE_NAMES})|(?:[^,\\n]+,\\s*){1,3}(?:${STATE_CODES}))\\.?\\s+\\d{5}(?:-\\d{4})?${COUNTRY}`;

// Common US street-type suffixes — the anchor for a ZIP-less street address.
const STREET_SUFFIX =
  "Street|St|Avenue|Ave|Boulevard|Blvd|Road|Rd|Drive|Dr|Lane|Ln|Way|Court|Ct|Circle|Cir|Place|Pl|Terrace|Ter|Highway|Hwy|Parkway|Pkwy|Square|Sq|Trail|Trl|Plaza|Crossing|Xing";
// A street address the model emitted without a trailing ZIP ("2505 South Hopkins
// Ave, Titusville, FL"). A leading house number plus a street suffix (Ave, St, …)
// makes the shape unambiguous enough to pin without a ZIP — that number+suffix
// pair is the false-positive guard (ordinary prose doesn't pair them ahead of a
// city + state). City segments, ZIP, and country all stay optional; the state
// (full name or code) is still required as the locality gate.
const STREET_ADDR_SRC = `\\d{1,6}\\s+[^,\\n]*\\b(?:${STREET_SUFFIX})\\b\\.?[^,\\n]*,\\s*(?:[^,\\n]+,\\s*){0,2}(?:${STATE_NAMES}|${STATE_CODES})\\b(?:\\.?\\s+\\d{5}(?:-\\d{4})?)?${COUNTRY}`;

// A decimal lat/lng pair. To stay clear of prose number-lists and prices, a plain
// comma'd pair must carry a minus on one side (40.71, -74.01) and fractional
// digits on both; an all-positive pair instead needs the N/S + E/W hemisphere form
// (34.05° N, 118.24° W). Ranges are validated after the match.
const GPS_SRC =
  "(?<![\\w.])(?:-\\d{1,2}\\.\\d+\\s*,\\s*[-+]?\\d{1,3}\\.\\d+|[-+]?\\d{1,2}\\.\\d+\\s*,\\s*-\\d{1,3}\\.\\d+|\\d{1,2}(?:\\.\\d+)?\\s*°?\\s*[NSns]\\s*,?\\s*\\d{1,3}(?:\\.\\d+)?\\s*°?\\s*[EWew])(?!\\w)(?!\\.\\d)";

const PLACE = new RegExp(`(?<gps>${GPS_SRC})|(?<addr>${ADDR_SRC}|${STREET_ADDR_SRC})`, "g");

/** A "lat,lng" map query from a matched coordinate run, or null when the numbers
 * fall outside the lat/lng ranges — so a false positive degrades back to prose. */
function gpsQuery(raw: string): string | null {
  const [latMag, lngMag] = raw.match(/\d{1,3}(?:\.\d+)?/g) ?? [];
  if (latMag === undefined || lngMag === undefined) return null;
  let lat = Number.parseFloat(latMag);
  let lng = Number.parseFloat(lngMag);
  const [latHemi, lngHemi] = raw.match(/[NSEWnsew]/g) ?? [];
  if (latHemi && lngHemi) {
    if (/[Ss]/.test(latHemi)) lat = -lat;
    if (/[Ww]/.test(lngHemi)) lng = -lng;
  } else {
    if (/^\s*-/.test(raw)) lat = -lat;
    if (/,\s*-/.test(raw)) lng = -lng;
  }
  if (lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
  return `${lat},${lng}`;
}

/** The map-pin affordance placed just after an address/coordinate — taps through
 * to Google Maps in a new tab. */
function PlaceLink({ query }: { query: string }): ReactNode {
  return (
    <a
      className="md-place"
      href={mapsUrl(query)}
      target="_blank"
      rel="noreferrer noopener"
      aria-label="Open in Google Maps"
      title="Open in Google Maps"
    >
      <PlaceIcon size={13} />
    </a>
  );
}

/** Split a plain run on map-linkable places, appending a pin after each. The
 * non-place gaps — and each place's own text — still scan for entities and dates,
 * so a city inside an address keeps its entity link. */
function scanPlaces(text: string, key: string, ctx: Ctx): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of text.matchAll(PLACE)) {
    const at = m.index ?? 0;
    const raw = m[0];
    const query = m.groups?.gps ? gpsQuery(raw) : raw.replace(/\s+/g, " ").trim();
    if (!query) continue; // a coordinate that failed range validation — leave as prose
    if (at > last) out.push(...scanEntities(text.slice(last, at), `${key}-pg${i}`, ctx));
    out.push(...scanEntities(raw, `${key}-pt${i}`, ctx));
    out.push(<PlaceLink key={`${key}-pl${i}`} query={query} />);
    last = at + raw.length;
    i++;
  }
  if (out.length === 0) return scanEntities(text, key, ctx);
  if (last < text.length) out.push(...scanEntities(text.slice(last), `${key}-pg${i}`, ctx));
  return out;
}

/** An entity a tool resolved this turn — linkified inline where any of its
 * surface forms (canonical label or an alias) appears in the answer prose. */
export interface MdEntity {
  entity_id: string;
  label: string;
  domain: string;
  aliases?: string[];
}

/** A matcher over every entity surface form, plus a lookup from a matched form
 * (lowercased) back to its entity. Null matcher when there's nothing to link. */
interface EntityIndex {
  matcher: RegExp | null;
  byForm: Map<string, MdEntity>;
}

/** An ungrounded claim the reflexion verdict flagged — the verbatim answer
 * sentence to anchor an amber ⚠ flag after, where it appears in the prose. */
export interface MdFlag {
  id: string;
  /** The verbatim answer sentence (markdown source) that failed grounding. */
  claim: string;
  /** The reason to show on tap (drawn from the matching issue). */
  reason: string;
  /** Which reflexion check raised it (default `grounding`). An `arithmetic` claim is a bare
   * NUMBER, not a sentence: it anchors on the number's own boundaries, once, instead of on
   * sentence boundaries — which a figure mid-sentence never meets, so every one used to
   * strand at the bubble's end as an anonymous ⚠ with nothing to say which number it meant.
   * The kind also picks the hover title: an untraced number is never "not in your notes". */
  kind?: "grounding" | "arithmetic";
}

const FLAG_TITLE: Record<NonNullable<MdFlag["kind"]>, string> = {
  grounding: "unverified — not grounded in your notes",
  arithmetic: "unverified — not traced to a calculation",
};

/** A matcher over the ungrounded-claim sentences, plus a lookup from a matched
 * (normalized) sentence back to its flag and a set the scanner marks as it places
 * each flag — so the caller can fall back to an end-of-bubble flag for any claim
 * it couldn't anchor in the rendered prose. Null matcher when there's nothing to
 * flag. */
interface FlagIndex {
  matcher: RegExp | null;
  byNorm: Map<string, MdFlag>;
  placed: Set<string>;
}

interface Ctx {
  onCite?: ((n: number) => void) | undefined;
  /** The turn's citation targets, positional with the `[^n]` numbering — a web
   * target renders as a favicon link, a note (or absent) as the numbered chip. */
  cites?: CiteTarget[] | undefined;
  /** The turn's computations, positional with the `[=n]` numbering — one per `calculate`
   * or `run_python` call that succeeded (the backend's `is_computation`). */
  calcs?: CalcTarget[] | undefined;
  /** This message states exactly ONE computation and carries exactly ONE marker, so the
   * marker's DIGIT cannot be telling us anything the position does not — see `soleCalc`. */
  soleCalc?: boolean | undefined;
  onCalc?: ((n: number, anchor: HTMLElement) => void) | undefined;
  onEntity?: ((entityId: string) => void) | undefined;
  onFlag?: ((flagId: string) => void) | undefined;
  openFlag?: string | null | undefined;
  index: EntityIndex;
  flags: FlagIndex;
  /** The turn is still streaming — a not-yet-valid formula shows a placeholder
   * instead of degrading to raw source. */
  streaming: boolean;
  /** The inline tool marks, by the index their sentinel carries (`placeMarks`). */
  marks?: readonly ReactNode[] | undefined;
  /** Name each link's host beside it (`LinkHostContext`). */
  linkHosts?: boolean;
  /** The videos and X posts (as `x:<id>`) this message has already carded, so a link
   * repeated further down doesn't card twice. Null where cards are off (an untrusted surface,
   * `LinkHostContext`). */
  youtube: Set<string> | null;
}

/** On a surface where the text was written by something the owner does not trust (a Coder
 * session's agent, steered by whatever it read in the sandbox), a link's label can say
 * anything, so the host it really goes to is shown beside it: a convincing https link must
 * not pass as one to the owner's own box (CODER_SESSIONS_PLAN C4). Off everywhere else. */
export const LinkHostContext = createContext(false);

function linkHost(href: string): string | null {
  try {
    return new URL(href).host || null;
  } catch {
    return null;
  }
}

/** The host chip after a link, whenever the surface asks for one: even a bare URL gets it,
 * because userinfo (`https://my-box@evil.example/`) or a lookalike host reads as a box link
 * until its real host is spelled out. */
function hostChip(ctx: Ctx, href: string, _label: string, key: string): ReactNode {
  if (!ctx.linkHosts) return null;
  const host = linkHost(href);
  return host ? (
    <span key={`${key}h`} className="md-link-host">
      {host}
    </span>
  ) : null;
}

const escapeRe = (s: string): string => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Every surface form of an entity: its canonical label and any aliases. */
function surfaceForms(e: MdEntity): string[] {
  return [e.label, ...(e.aliases ?? [])].filter(Boolean);
}

/** Index the entities by surface form into a case-insensitive, word-bounded
 * matcher (longest form first, so "Odette Hopkins" wins over "Odette"). The
 * first entity to claim a form keeps it. */
function buildIndex(entities: MdEntity[]): EntityIndex {
  const byForm = new Map<string, MdEntity>();
  const forms: string[] = [];
  for (const e of entities) {
    for (const f of surfaceForms(e)) {
      const key = f.toLowerCase();
      if (!byForm.has(key)) {
        byForm.set(key, e);
        forms.push(f);
      }
    }
  }
  if (forms.length === 0) return { matcher: null, byForm };
  forms.sort((a, b) => b.length - a.length);
  const alt = forms.map(escapeRe).join("|");
  return { matcher: new RegExp(`(?<![\\p{L}\\p{N}])(?:${alt})(?![\\p{L}\\p{N}])`, "giu"), byForm };
}

/** Entities none of whose surface forms appear in the text — the caller renders
 * these as fallback chips so a surfaced entity is never left without an
 * affordance. */
export function unlinkedEntities(text: string, entities: MdEntity[]): MdEntity[] {
  const { matcher, byForm } = buildIndex(entities);
  if (!matcher) return entities;
  const linked = new Set<string>();
  for (const m of text.matchAll(matcher)) {
    const ent = byForm.get(m[0].toLowerCase());
    if (ent) linked.add(ent.entity_id);
  }
  return entities.filter((e) => !linked.has(e.entity_id));
}

/** Normalize a claim/run for matching: drop inline markdown emphasis/code markers
 * (so a claim's `**bold**` source matches the rendered run where the markers are
 * gone), collapse whitespace, lowercase. Trailing sentence punctuation is dropped
 * by the verbatim split already, so we don't strip it here. */
const normalizeClaim = (s: string): string =>
  s.replace(/[*`_]/g, "").replace(/\s+/g, " ").trim().toLowerCase();

/** Index the ungrounded claims into a matcher over their normalized text (longest
 * first, so a superset sentence wins). The first claim to claim a normalized form
 * keeps it; an empty/contentless claim is dropped (nothing to anchor). */
export function buildFlagIndex(flags: MdFlag[]): FlagIndex {
  const byNorm = new Map<string, MdFlag>();
  const forms: string[] = [];
  for (const f of flags) {
    const norm = normalizeClaim(f.claim);
    if (norm && !byNorm.has(norm)) {
      byNorm.set(norm, f);
      forms.push(norm);
    }
  }
  if (forms.length === 0) return { matcher: null, byNorm, placed: new Set() };
  forms.sort((a, b) => b.length - a.length);
  const alt = forms.map(escapeRe).join("|");
  // Case-insensitive (the run carries the source casing); whitespace in a claim
  // matches any run of whitespace, so a soft-wrapped sentence still anchors.
  const pattern = alt.replace(/ /g, "\\s+");
  return { matcher: new RegExp(`(?:${pattern})`, "gi"), byNorm, placed: new Set() };
}

/** A small amber ⚠ footnote flag placed after an ungrounded claim — tappable to
 * reveal the reason ("not in your notes"). Shared by the inline anchor and the
 * end-of-bubble fallback. */
function FlagMark({ flag, ctx, fkey }: { flag: MdFlag; ctx: Ctx; fkey: string }): ReactNode {
  const open = ctx.openFlag === flag.id;
  return (
    <span className="md-flag-wrap">
      <button
        key={fkey}
        type="button"
        className="md-flag"
        aria-expanded={open}
        aria-label="unverified claim"
        title={FLAG_TITLE[flag.kind ?? "grounding"]}
        onClick={() => ctx.onFlag?.(flag.id)}
      >
        <AlertTriangleIcon />
      </button>
      {open && (
        <span className="md-flag-note" role="note">
          {flag.reason}
        </span>
      )}
    </span>
  );
}

/** Split a plain-text run into entity links first, then temporal chips on the
 * gaps — so a name reads as prose but taps through to its entity page. When an
 * ungrounded claim sentence falls within this run, an amber ⚠ flag is appended
 * right after it (mirroring the entity inlining), and the flag is marked placed so
 * the caller doesn't double it at the bubble's end. */
function scanPlain(text: string, key: string, ctx: Ctx): ReactNode[] {
  // Flags anchor on whole sentences; match them first, render each matched
  // sentence's interior through the normal entity/temporal scan, then append the
  // flag. The gaps between flagged sentences scan normally too.
  if (ctx.flags.matcher) {
    const out: ReactNode[] = [];
    let last = 0;
    let i = 0;
    for (const m of text.matchAll(ctx.flags.matcher)) {
      const at = m.index ?? 0;
      const norm = normalizeClaim(m[0]);
      const flag = ctx.flags.byNorm.get(norm);
      // Anchor on SENTENCE boundaries: an ungrounded claim is a whole sentence
      // (claims_from splits on sentence enders), so a real occurrence starts the run
      // / follows a terminator+space / a newline, and ends the run / is followed by a
      // terminator. Without this, a claim that is a prefix of a LONGER *grounded*
      // sentence ("The roof needs replacing" inside "…replacing soon and was paid
      // for.") would inject a false warning into grounded prose. A claim that fails
      // the boundary check is left to the gap scan and the end-of-bubble fallback
      // flags it instead — degrade safely, never mis-anchor.
      const before = text.slice(0, at);
      const after = text.slice(at + m[0].length);
      const token = flag?.kind === "arithmetic";
      const leftOk = token
        ? !/[\p{L}\p{N}]$|\d[.,]$/u.test(before)
        : at === 0 || /[.!?]['")\]]?\s+$/.test(before) || /\n\s*$/.test(before);
      const rightOk = token
        ? !/^[\p{L}\p{N}]|^[.,]\d/u.test(after)
        : after === "" || /^['")\]]?\s*[.!?]/.test(after) || /^\s*\n/.test(after);
      if (!flag || !leftOk || !rightOk) continue; // not a clean sentence match — scan as prose
      // A number repeats far more often than a sentence does; flag its first occurrence.
      if (token && ctx.flags.placed.has(flag.id)) continue;
      if (at > last) out.push(...scanPlaces(text.slice(last, at), `${key}-g${i}`, ctx));
      // Mark the flagged TEXT (subtle amber), not just the trailing ⚠ — so the
      // reader sees *which* prose is unverified. The interior still scans for
      // place/entity/temporal tokens; the end-of-bubble fallback (below) carries
      // only its flag, never this highlight.
      out.push(
        <span key={`${key}-cm${i}`} className="md-claim">
          {scanPlaces(m[0], `${key}-c${i}`, ctx)}
        </span>,
      );
      ctx.flags.placed.add(flag.id);
      out.push(<FlagMark key={`${key}-f${i}`} flag={flag} ctx={ctx} fkey={`${key}-fb${i}`} />);
      i++;
      last = at + m[0].length;
    }
    if (last < text.length) out.push(...scanPlaces(text.slice(last), `${key}-g${i}`, ctx));
    if (out.length) return out;
  }
  return scanPlaces(text, key, ctx);
}

/** The entity/temporal half of a plain run — split out so the flag scanner can
 * re-run it over a flagged sentence's interior and over the gaps. */
function scanEntities(text: string, key: string, ctx: Ctx): ReactNode[] {
  if (!ctx.index.matcher) return withTemporal(text, key);
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of text.matchAll(ctx.index.matcher)) {
    const at = m.index ?? 0;
    if (at > last) out.push(...withTemporal(text.slice(last, at), `${key}-t${i}`));
    const label = m[0];
    const ent = ctx.index.byForm.get(label.toLowerCase());
    if (ent) {
      out.push(
        <button
          key={`${key}-e${i}`}
          type="button"
          className="md-entity"
          style={{ borderBottomColor: DOMAIN_COLOR[ent.domain] ?? "var(--text-3)" }}
          onClick={() => ctx.onEntity?.(ent.entity_id)}
        >
          {label}
        </button>,
      );
    } else {
      out.push(label);
    }
    i++;
    last = at + label.length;
  }
  if (last < text.length) out.push(...withTemporal(text.slice(last), `${key}-t${i}`));
  return out;
}

/** A link's short form: its host (no `www.`), and `/…` when it goes deeper than the root,
 * so a three-line raw address reads as one word in the prose. */
export function shortLink(href: string): string {
  try {
    const u = new URL(href);
    const host = u.host.replace(/^www\./, "");
    const deep = u.pathname.length > 1 || u.search !== "" || u.hash !== "";
    return deep ? `${host}/…` : host;
  } catch {
    return href;
  }
}

/** Where a link's popover sits: under the link, or over it when there is more room above,
 * held inside the viewport and never taller than the room it has. Fixed, so it is portaled
 * out of any clipped or scrolling bubble. */
interface PopPlace {
  left: number;
  top?: number | undefined;
  bottom?: number | undefined;
  maxHeight: number;
  caret: number;
}

const POP_W = 360;
const POP_GAP = 8;
const POP_EDGE = 12;

function placePop(r: DOMRect): PopPlace {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const w = Math.min(POP_W, vw - 2 * POP_EDGE);
  const left = Math.max(POP_EDGE, Math.min(r.left, vw - w - POP_EDGE));
  // The caret points at the link's first stretch, wherever the box had to slide to.
  const caret = Math.max(14, Math.min(w - 26, r.left - left + Math.min(r.width, 80) / 2 - 6));
  const below = vh - r.bottom - POP_GAP - POP_EDGE;
  const above = r.top - POP_GAP - POP_EDGE;
  return below >= 260 || below >= above
    ? { left, top: r.bottom + POP_GAP, maxHeight: below, caret }
    : { left, bottom: vh - r.top + POP_GAP, maxHeight: above, caret };
}

/** An outward link that takes two taps (owner 2026-12-22): the first opens a popover under it
 * naming the site and showing the whole address, the second (its Open) follows it. A one-tap
 * link sent the owner off the chat on a stray touch, and a raw address took three lines of the
 * reply; the short form fixes both, and the popover is the honest preview. The address is shown
 * whole, scrolling only past about a third of the screen (owner: "the whole URL stays visible
 * unless actually super long"). A tap anywhere else, a scroll, or Escape closes it.
 *
 * The short form is a span rather than a `<button>`, so a long label wraps with its sentence;
 * bold and underlined with a link icon, in the prose's color rather than link-blue. */
function ExtLink({
  href,
  label,
  chip,
}: {
  href: string;
  label?: string | undefined;
  /** In place of the short text, a source pill (WebCite) opens the same box; `label` then
   * only titles the box. */
  chip?: ReactNode;
}): ReactNode {
  const [place, setPlace] = useState<PopPlace | null>(null);
  const [copied, setCopied] = useState(false);
  const short = useRef<HTMLSpanElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const go = useRef<HTMLAnchorElement>(null);
  const open = place !== null;
  const close = useCallback((refocus: boolean): void => {
    setPlace(null);
    setCopied(false);
    if (refocus) short.current?.focus();
  }, []);
  useEffect(() => {
    if (!open) return;
    go.current?.focus({ preventScroll: true });
    const outside = (e: Event): void => {
      const t = e.target as Node;
      if (!pop.current?.contains(t) && !short.current?.contains(t)) close(false);
    };
    // The chat scrolls itself while a reply streams, and a phone's toolbar resizes the view as
    // it scrolls, so either moves the box with its link rather than closing it; only a link
    // gone from view closes it. A scroll inside the box (a very long address) is the reading.
    const follow = (e: Event): void => {
      if (pop.current?.contains(e.target as Node) || !short.current) return;
      const r = short.current.getBoundingClientRect();
      if (r.bottom < 0 || r.top > window.innerHeight) close(false);
      else setPlace(placePop(r));
    };
    const key = (e: KeyboardEvent): void => {
      if (e.key !== "Escape") return;
      // Caught first, so the sheet or panel the link sits in doesn't close on the same press.
      e.stopPropagation();
      close(true);
    };
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("scroll", follow, true);
    document.addEventListener("keydown", key, true);
    window.addEventListener("resize", follow);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("scroll", follow, true);
      document.removeEventListener("keydown", key, true);
      window.removeEventListener("resize", follow);
    };
  }, [open, close]);
  const toggle = (e: SyntheticEvent): void => {
    // Inside a toggle (a plan task's head), the tap is the link's, not the row's.
    e.stopPropagation();
    e.preventDefault();
    if (open) close(false);
    else if (short.current) setPlace(placePop(short.current.getBoundingClientRect()));
  };
  const copy = (e: SyntheticEvent): void => {
    e.stopPropagation();
    navigator.clipboard?.writeText(href).then(
      () => setCopied(true),
      () => undefined,
    );
  };
  let host = "";
  try {
    host = new URL(href).host.replace(/^www\./, "");
  } catch {
    host = href;
  }
  const trigger = (
    // biome-ignore lint/a11y/useSemanticElements: a <button> is inline-block, so a long label would not wrap with its sentence, and a link in a plan task's head would nest a button in a button
    <span
      role="button"
      ref={short}
      tabIndex={0}
      className={
        chip !== undefined
          ? open
            ? "md-webcite-btn md-webcite-btn-on"
            : "md-webcite-btn"
          : open
            ? "md-link-short md-link-short-on"
            : "md-link-short"
      }
      title={chip !== undefined ? (label ?? href) : href}
      aria-label={chip !== undefined ? `Source: ${label ?? href}` : undefined}
      aria-haspopup="dialog"
      aria-expanded={open}
      onClick={toggle}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") toggle(e);
      }}
    >
      {chip ?? (
        <>
          {label ?? shortLink(href)}
          <span className="md-link-icon">
            <LinkIcon size={14} />
          </span>
        </>
      )}
    </span>
  );
  return (
    <>
      {trigger}
      {place &&
        createPortal(
          // biome-ignore lint/a11y/useKeyWithClickEvents: only stops the tap reaching a row behind; its controls take keys themselves
          // biome-ignore lint/a11y/useSemanticElements: a non-modal <dialog> brings UA styles and top-layer rules this fixed, portaled box does not want
          <div
            role="dialog"
            ref={pop}
            className="md-linkpop"
            aria-label={`Link to ${host}`}
            style={{
              left: place.left,
              top: place.top,
              bottom: place.bottom,
              maxHeight: place.maxHeight,
            }}
            onClick={(e) => e.stopPropagation()}
            onBlur={(e) => {
              // Tabbing on past Copy leaves the box behind at the end of the page, so it closes.
              const to = e.relatedTarget as Node | null;
              if (to && !pop.current?.contains(to) && !short.current?.contains(to)) close(false);
            }}
          >
            <span
              className={place.top !== undefined ? "md-linkpop-caret" : "md-linkpop-caret up"}
              style={{ left: place.caret }}
            />
            <div className="md-linkpop-host">
              <img
                className="md-linkpop-fav"
                src={faviconUrl(host)}
                alt=""
                aria-hidden="true"
                onError={(e) => {
                  e.currentTarget.style.display = "none";
                }}
              />
              {host}
            </div>
            {label !== undefined && <div className="md-linkpop-label">{label}</div>}
            <div className="md-linkpop-url">{href}</div>
            <div className="md-linkpop-row">
              <a
                ref={go}
                className="md-linkpop-go"
                href={href}
                target="_blank"
                rel="noreferrer noopener"
                onClick={() => close(false)}
              >
                Open
                <ExternalLinkIcon size={14} />
              </a>
              <button type="button" className="md-linkpop-btn" onClick={copy}>
                {copied ? "Copied" : "Copy"}
                {copied ? <CheckIcon size={14} /> : <CopyIcon size={14} />}
              </button>
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}

/** A web source citation: a superscript pill carrying the source-site favicon AND its
 * footnote number, so the icon gives at-a-glance provenance while the number keeps the
 * source nameable ("see [3]") and matchable to the roster. The favicon is served on-box
 * (`faviconUrl`); if it 404s or fails to load, the pill keeps just the number so neither
 * the link nor the reference is ever lost. A tap opens the same Open/Copy box as a short
 * link (owner 2026-12-23), so a stray touch on a pill no longer leaves the chat. */
function WebCite({
  n,
  url,
  title,
  unopened = false,
}: {
  n: number;
  url: string;
  title: string;
  unopened?: boolean;
}): ReactNode {
  const host = useMemo(() => {
    try {
      return new URL(url).hostname;
    } catch {
      return "";
    }
  }, [url]);
  const [failed, setFailed] = useState(false);
  return (
    // A page jerv cited without reading it in full (a search snippet, a listing row, a page
    // the browser passed through) carries a quiet dashed pill and says so in its box: the
    // tool-use review found answers built on snippets the search itself labels unverified,
    // and the owner keeps jerv free of ⚠ flags, so the mark is provenance, not a warning
    // (2026-12-29).
    <sup className={unopened ? "md-cite md-webcite md-webcite-unopened" : "md-cite md-webcite"}>
      <ExtLink
        href={url}
        label={unopened ? `Not read in full${title ? ` · ${title}` : ""}` : title || undefined}
        chip={
          <>
            {host && !failed && (
              <img
                className="md-favicon"
                src={faviconUrl(host)}
                alt=""
                aria-hidden="true"
                onError={() => setFailed(true)}
              />
            )}
            <span className="md-cite-n">{n}</span>
          </>
        }
      />
    </sup>
  );
}

/** A past chat jerv names (owner, 2026-12-21: "some kind of like inline component for linking to
 * a previous chat"). Where that chat can't open, a share page or one since deleted, just its title. */
function ChatLink({ id, title }: { id: string; title: string }): ReactNode {
  const nav = useContext(OpenChatContext);
  // A long-press (or a right-click) offers Open and Ask this chat; a tap still just opens.
  const [menu, setMenu] = useState(false);
  const held = useRef<ReturnType<typeof setTimeout> | null>(null);
  const opened = useRef(false);
  const letGo = () => {
    if (held.current) clearTimeout(held.current);
    held.current = null;
  };
  useEffect(
    () => () => {
      if (held.current) clearTimeout(held.current);
    },
    [],
  );
  // The menu closes on Escape or a press anywhere else, as a menu does.
  const box = useRef<HTMLSpanElement | null>(null);
  useEffect(() => {
    if (!menu) return;
    box.current?.querySelector("button")?.focus();
    const away = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setMenu(false);
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenu(false);
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [menu]);
  if (!nav?.has(id)) return title;
  const ask = id === nav.here ? undefined : nav.ask;
  const link = (
    // A link, not a button: a button can't wrap with the line, and titles are long.
    <a
      className="md-chat"
      href={`#chat-${id}`}
      onClick={(e) => {
        e.preventDefault();
        if (opened.current) {
          opened.current = false;
          return;
        }
        nav.open(id);
      }}
      onContextMenu={
        ask
          ? (e) => {
              e.preventDefault();
              setMenu(true);
            }
          : undefined
      }
      onPointerDown={
        ask
          ? () => {
              letGo();
              // A hold that fired no click after it (a phone's own long-press) must not eat
              // the next tap.
              opened.current = false;
              held.current = setTimeout(() => {
                opened.current = true;
                setMenu(true);
              }, 500);
            }
          : undefined
      }
      onPointerUp={ask ? letGo : undefined}
      onPointerCancel={ask ? letGo : undefined}
      onPointerLeave={ask ? letGo : undefined}
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M20 15a2 2 0 0 1-2 2H9l-5 4V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z" />
      </svg>
      {title}
    </a>
  );
  if (!menu || !ask) return link;
  return (
    <>
      {link}
      <span className="md-chat-menu" role="menu" aria-label={title} ref={box}>
        <button
          type="button"
          role="menuitem"
          onClick={() => {
            setMenu(false);
            nav.open(id);
          }}
        >
          Open
        </button>
        <button
          type="button"
          role="menuitem"
          onClick={() => {
            setMenu(false);
            ask(id);
          }}
        >
          ↗ Ask this chat
        </button>
        <button type="button" role="menuitem" onClick={() => setMenu(false)}>
          Cancel
        </button>
      </span>
    </>
  );
}

function inlineRun(text: string, key: string, ctx: Ctx): ReactNode[] {
  const out: ReactNode[] = [];
  // An X embed mark (`![label](x.com/…/status/…)`) asks for a card under the paragraph; the
  // text itself shows the ordinary link, so the mark is dropped before tokenizing.
  const unmarked = unmarkXEmbeds(text);
  let rest = ctx.streaming ? settleChatLink(unmarked) : unmarked;
  let n = 0;
  while (rest.length > 0) {
    const m = INLINE.exec(rest);
    if (!m) {
      out.push(...scanPlain(rest, `${key}-${n++}`, ctx));
      break;
    }
    // A bare URL gives back the punctuation that followed it, for the prose to keep.
    const tok = m[0].startsWith("http") ? trimUrl(m[0]) : m[0];
    // A `[=n]` naming no computation this message holds is dropped along with the space
    // before it, so the figure it followed reads as plain prose: a raw `[=2]` told the owner
    // nothing, and a chip on some OTHER call would be worse. Done here, on prose tokens only,
    // so a marker quoted in code (a fenced block, `inline code`) is never touched.
    const calcNum = /^\[=\d+\]$/.test(tok) ? (ctx.soleCalc ? 1 : Number(tok.slice(2, -1))) : 0;
    const unresolvedCalc = calcNum > 0 && !ctx.calcs?.[calcNum - 1];
    const prefix = unresolvedCalc
      ? rest.slice(0, m.index).replace(/[ \t]+$/, "")
      : rest.slice(0, m.index);
    if (prefix.length > 0) out.push(...scanPlain(prefix, `${key}-${n++}`, ctx));
    const k = `${key}-${n++}`;
    if (tok.startsWith("`")) {
      out.push(
        <code key={k} className="md-code">
          {tok.slice(1, -1)}
        </code>,
      );
    } else if (tok[0] === "<") {
      // A `<br>` line break — the only raw HTML tag we honor (models emit it to
      // break lines inside a table cell, where a literal newline is impossible).
      out.push(<br key={k} />);
    } else if (tok.startsWith("$$")) {
      out.push(<MathPart key={k} latex={tok.slice(2, -2)} display streaming={ctx.streaming} />);
    } else if (tok.startsWith("$")) {
      out.push(<MathPart key={k} latex={tok.slice(1, -1)} streaming={ctx.streaming} />);
    } else if (tok.startsWith("\\(")) {
      out.push(<MathPart key={k} latex={tok.slice(2, -2)} streaming={ctx.streaming} />);
    } else if (tok.startsWith("**")) {
      out.push(<strong key={k}>{inline(tok.slice(2, -2), k, ctx)}</strong>);
    } else if (tok.startsWith("*")) {
      out.push(<em key={k}>{inline(tok.slice(1, -1), k, ctx)}</em>);
    } else if (/^\[=\d+\]$/.test(tok)) {
      // A COMPUTATION citation. Its own namespace, deliberately: `[^n]` means "this came
      // from your note" and this means "this came from arithmetic I did" — different claims
      // with different failure modes, so sharing one numbering would hide which was which.
      //
      // The model authors the MARKER and nothing else. What the popover shows is read from
      // the persisted call, so a marker cannot assert a computation that did not happen; one
      // that resolves to no call is not shown at all, the same rule `ToolView` applies to an
      // unknown view name.
      const stated = Number(tok.slice(2, -1));
      // `soleCalc` means the digit carries no information this message's shape does not
      // already fix, so the one computation wins and the marker RENDERS as the position it
      // really is — showing ƒ2 beside a single call would be its own small lie.
      const num = ctx.soleCalc ? 1 : stated;
      const target = ctx.calcs?.[num - 1];
      // An unresolved marker renders nothing (its leading space went with it, above).
      if (target) {
        out.push(
          <button
            key={k}
            type="button"
            className="md-calc"
            // The popover re-finds its marker by this, so a re-render that replaces the
            // node (a verdict landing, the paced reveal settling) cannot strand the panel.
            data-calc={num}
            aria-label={`show the working for this number (${num})`}
            onClick={(e) => ctx.onCalc?.(num, e.currentTarget)}
          >
            {`\u0192${num}`}
          </button>,
        );
      }
    } else if (tok.startsWith("[^") || /^【\^?\d+】$/.test(tok)) {
      // A source citation, ASCII [^n] or the fullwidth 【^n】/【n】 a browsing model
      // emits. A web source renders as a tappable favicon that opens the page; a note
      // or entity (or no resolved target) keeps the numbered superscript that taps
      // through via onCite.
      // A model sometimes writes words after the number ("[^2 source list]"); the number
      // still names the source, so the marker keeps its chip and the words are dropped.
      const num = Number(/\d+/.exec(tok)?.[0]);
      const target = ctx.cites?.[num - 1];
      // A web source's URL came off the web: an unsafe scheme keeps the plain chip.
      const webHref = target?.kind === "web" ? safeHref(target.url) : undefined;
      if (target?.kind === "web" && webHref) {
        out.push(
          <WebCite
            key={k}
            n={num}
            url={webHref}
            title={target.title}
            unopened={target.unopened === true}
          />,
        );
      } else {
        out.push(
          <sup key={k} className="md-cite">
            <button type="button" onClick={() => ctx.onCite?.(num)}>
              {num}
            </button>
          </sup>,
        );
      }
    } else if (tok.startsWith("【")) {
      // A browsing model wraps a bare source URL in its fullwidth citation
      // brackets (【https://…】) with no dagger. The dagger form (【N†…】) is its
      // internal browse cursor and gets stripped upstream, but a plain URL is a
      // real, followable external source — surface it as a tappable link (brackets
      // dropped) rather than leaking the raw token as prose.
      const url = tok.slice(1, -1).trim();
      const href = safeHref(url);
      out.push(href ? <ExtLink key={k} href={href} /> : url);
    } else if (/^https?:\/\//.test(tok)) {
      const href = safeHref(tok);
      if (href) {
        out.push(<ExtLink key={k} href={href} />, hostChip(ctx, href, tok, k));
      } else {
        out.push(tok);
      }
    } else {
      const lm = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(tok);
      const href = safeHref(lm?.[2]);
      if (lm?.[1] && lm[2]?.startsWith("chat:")) {
        out.push(<ChatLink key={k} id={lm[2].slice(5).trim()} title={lm[1]} />);
      } else if (lm?.[1] && href) {
        out.push(<ExtLink key={k} href={href} label={lm[1]} />, hostChip(ctx, href, lm[1], k));
      } else {
        // Not a safe link — render the label text rather than a dead/unsafe href.
        out.push(...withTemporal(lm?.[1] ?? tok, k));
      }
    }
    rest = rest.slice(m.index + tok.length);
  }
  return out;
}

/** Render one paragraph's text, turning soft newlines into line breaks. */
function paragraph(text: string, key: string, ctx: Ctx): ReactNode {
  // A tool mark alone on its line (`placeMarks`) is a row of its own, not a paragraph.
  if (ctx.marks && /^[\ue000-\ue0ff]$/.test(text.trim())) {
    return (
      <div key={key} className="md-tmark-line">
        {inline(text.trim(), key, ctx)}
      </div>
    );
  }
  const lines = text.split("\n");
  const p = (
    <p key={key} className="md-p">
      {lines.flatMap((ln, i) =>
        i === 0
          ? inline(ln, `${key}-l${i}`, ctx)
          : // biome-ignore lint/suspicious/noArrayIndexKey: soft-break order is stable
            [<br key={`${key}-br${i}`} />, ...inline(ln, `${key}-l${i}`, ctx)],
      )}
    </p>
  );
  // Always the same wrapper, so the paragraph isn't remounted the moment a card first
  // streams in under it.
  return (
    <Fragment key={key}>
      {p}
      {linkCards(text, key, ctx)}
    </Fragment>
  );
}

/** A card for each video `text` links to, and each X post it marks to show, that this
 * message hasn't carded yet, to sit under the paragraph or list item holding the link. */
function linkCards(text: string, key: string, ctx: Ctx): ReactNode[] {
  const seen = ctx.youtube;
  if (!seen) return [];
  const out: ReactNode[] = [];
  if (/youtu/i.test(text)) {
    const fresh: YouTubeRef[] = youtubeRefs(text).filter((v) => !seen.has(v.id));
    for (const v of fresh) seen.add(v.id);
    out.push(...fresh.map((v) => <YouTubeCard key={`${key}-yt-${v.id}`} video={v} />));
  }
  for (const p of xEmbeds(text)) {
    if (seen.has(`x:${p.id}`)) continue;
    seen.add(`x:${p.id}`);
    out.push(<XPostCard key={`${key}-x-${p.id}`} id={p.id} url={p.url} />);
  }
  return out;
}

/** A pipe-table column's alignment from its delimiter cell (`:--`/`--:`/`:-:`);
 * null when unspecified (`---`) so the cell keeps the default left flow. */
type Align = "left" | "right" | "center" | null;

type Block =
  | { kind: "p"; text: string }
  | { kind: "h"; level: number; text: string }
  | { kind: "ul"; items: string[] }
  | { kind: "ol"; items: string[]; start: number }
  // `closed`: the closing fence arrived. A block still streaming renders plain, so a partial
  // answer is not re-highlighted on every token (codeBlock.tsx).
  | { kind: "code"; code: string; lang: FenceLang; closed: boolean }
  | { kind: "quote"; text: string }
  | { kind: "table"; head: string[]; align: Align[]; rows: string[][] }
  | { kind: "math"; latex: string };

// A display-math fence opening a line: `$$` or `\[`. Returns its matching close
// delimiter, or null when the line doesn't open one.
const displayMathClose = (l: string): "$$" | "\\]" | null => {
  const t = l.trim();
  if (t.startsWith("$$")) return "$$";
  if (t.startsWith("\\[")) return "\\]";
  return null;
};

// A bullet (`- `/`* `/`+ `) or ordered (`1. `) list item opening a line. The ordered
// form captures its number so a list can start at the marker the model actually used.
const UL_ITEM = /^\s*[-*+]\s+/;
const OL_ITEM = /^\s*(\d+)\.\s+/;

const isSpecial = (l: string): boolean =>
  /^(#{1,6})\s+/.test(l) ||
  /^```/.test(l.trim()) ||
  /^>\s?/.test(l) ||
  UL_ITEM.test(l) ||
  OL_ITEM.test(l) ||
  displayMathClose(l) !== null;

/** Collect a run of list items matching `item`, treating a blank line BETWEEN two
 * items as a loose-list separator, not a list break. Models routinely double-space
 * their bullets and restart every ordered marker at "1." — without this each item
 * parses as its own single-item list, so an ordered list renders "1. 1. 1." instead
 * of "1. 2. 3.". Blank runs are swallowed only when another same-kind item follows;
 * a blank line before anything else still ends the list. Returns the items and the
 * line index to resume from. */
function collectList(
  lines: string[],
  start: number,
  item: RegExp,
): { items: string[]; next: number } {
  const items: string[] = [];
  let i = start;
  while (i < lines.length) {
    const line = lines[i] ?? "";
    if (item.test(line)) {
      items.push(line.replace(item, ""));
      i++;
      continue;
    }
    if (line.trim() === "") {
      let j = i + 1;
      while (j < lines.length && (lines[j] ?? "").trim() === "") j++;
      if (j < lines.length && item.test(lines[j] ?? "")) {
        i = j; // swallow the blank run — the list continues past it
        continue;
      }
    }
    break;
  }
  return { items, next: i };
}

/** Split one pipe-table row into trimmed cells: drop a single leading/trailing
 * `|` border, then split on unescaped `|` (a `\|` is a literal pipe in a cell).
 * Models emit tables both with and without the outer borders, so both parse. */
function splitCells(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
  const cells: string[] = [];
  let cur = "";
  for (let i = 0; i < s.length; i++) {
    if (s[i] === "\\" && s[i + 1] === "|") {
      cur += "|";
      i++;
    } else if (s[i] === "|") {
      cells.push(cur);
      cur = "";
    } else {
      cur += s[i];
    }
  }
  cells.push(cur);
  return cells.map((c) => c.trim());
}

/** A GFM delimiter row — every cell is dashes with optional alignment colons
 * (`---`, `:--`, `--:`, `:-:`). This is what distinguishes a table header from an
 * ordinary pipe-bearing line, so it gates table detection. */
const isDelimRow = (l: string): boolean => {
  if (!l.includes("-")) return false;
  const cells = splitCells(l);
  return cells.length > 0 && cells.every((c) => /^:?-+:?$/.test(c));
};

const parseAlign = (c: string): Align => {
  const l = c.startsWith(":");
  const r = c.endsWith(":");
  return l && r ? "center" : r ? "right" : l ? "left" : null;
};

/** A pipe table starts where a header line (any line bearing a `|`) is followed
 * by a delimiter row — checked so prose/paragraph accumulation yields to it. */
const startsTable = (lines: string[], i: number): boolean =>
  (lines[i] ?? "").includes("|") && isDelimRow(lines[i + 1] ?? "");

function parseBlocks(src: string): Block[] {
  return parseRanges(src).blocks;
}

/** The blocks, and the line range `[from, to)` each one was parsed from — what an inline tool
 * mark needs to know it would land inside a table, a fence or a list (`snapBreak`). */
function parseRanges(src: string): { blocks: Block[]; ranges: [number, number][] } {
  const lines = src.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  const ranges: [number, number][] = [];
  let i = 0;
  let from = 0;
  // A block pushed in the last pass ends where this one starts.
  const close = () => {
    if (blocks.length > ranges.length) ranges.push([from, Math.min(i, lines.length)]);
  };
  while (i < lines.length) {
    close();
    from = i;
    const line = lines[i] ?? "";
    if (/^```/.test(line.trim())) {
      const lang = fenceLang(line);
      i++;
      const buf: string[] = [];
      while (i < lines.length && !/^```/.test((lines[i] ?? "").trim())) buf.push(lines[i++] ?? "");
      const closed = i < lines.length;
      i++; // consume closing fence (or run off the end on a partial answer)
      blocks.push({ kind: "code", code: buf.join("\n"), lang, closed });
      continue;
    }
    if (line.trim() === "") {
      i++;
      continue;
    }
    const mathClose = displayMathClose(line);
    if (mathClose) {
      const open = mathClose === "$$" ? "$$" : "\\[";
      const after = line.trim().slice(open.length);
      const onLine = after.indexOf(mathClose);
      if (onLine !== -1) {
        // `$$ … $$` all on one line.
        blocks.push({ kind: "math", latex: after.slice(0, onLine) });
        i++;
        continue;
      }
      // Multi-line: collect until the line bearing the close fence (or run off the
      // end on a streamed partial — render what we have so far).
      const buf = [after];
      i++;
      while (i < lines.length && !(lines[i] ?? "").includes(mathClose)) buf.push(lines[i++] ?? "");
      if (i < lines.length) {
        const closeLine = lines[i] ?? "";
        buf.push(closeLine.slice(0, closeLine.indexOf(mathClose)));
        i++;
      }
      blocks.push({ kind: "math", latex: buf.join("\n") });
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(line);
    if (h?.[1] && h[2] !== undefined) {
      blocks.push({ kind: "h", level: h[1].length, text: h[2] });
      i++;
      continue;
    }
    if (/^>\s?/.test(line)) {
      const buf: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i] ?? ""))
        buf.push((lines[i++] ?? "").replace(/^>\s?/, ""));
      blocks.push({ kind: "quote", text: buf.join(" ") });
      continue;
    }
    if (UL_ITEM.test(line)) {
      const { items, next } = collectList(lines, i, UL_ITEM);
      blocks.push({ kind: "ul", items });
      i = next;
      continue;
    }
    if (OL_ITEM.test(line)) {
      // Honor the first marker's number as the list's start; a model that (correctly)
      // opens at "1." lands start=1, so the rendered <ol> auto-numbers from there.
      const start = Number(OL_ITEM.exec(line)?.[1] ?? 1);
      const { items, next } = collectList(lines, i, OL_ITEM);
      blocks.push({ kind: "ol", items, start });
      i = next;
      continue;
    }
    if (startsTable(lines, i)) {
      const head = splitCells(line);
      const align = splitCells(lines[i + 1] ?? "").map(parseAlign);
      i += 2;
      const rows: string[][] = [];
      // Body runs until a blank line, a different block, or a line with no pipe —
      // so the table is bounded even on a streamed partial answer.
      while (
        i < lines.length &&
        (lines[i] ?? "").trim() !== "" &&
        (lines[i] ?? "").includes("|") &&
        !isSpecial(lines[i] ?? "")
      )
        rows.push(splitCells(lines[i++] ?? ""));
      blocks.push({ kind: "table", head, align, rows });
      continue;
    }
    const buf: string[] = [];
    while (
      i < lines.length &&
      (lines[i] ?? "").trim() !== "" &&
      !isSpecial(lines[i] ?? "") &&
      !startsTable(lines, i)
    )
      buf.push(lines[i++] ?? "");
    blocks.push({ kind: "p", text: buf.join("\n") });
  }
  close();
  return { blocks, ranges };
}

// --- Inline tool marks -----------------------------------------------------------------
//
// A mark sits where the answer stood when a tool ran (the tool's `textOffset`). It is placed
// by a private-use sentinel character dropped into the text BEFORE it is parsed, which the
// inline renderer turns into the mark — so the prose around it parses exactly as it would
// without it. The offset is first moved onto a boundary that cannot break the markdown:
// never inside an inline token (a `**bold**`, a link, a code span), never inside a list,
// a table, a code fence or display math — those move to the end of their block.

const MARK_BASE = 0xe000;
const MAX_MARKS = 256;
const MARK_CHAR = /[\ue000-\ue0ff]/;
const MARK_CHARS = /[\ue000-\ue0ff]/g;
// Blocks a mark may sit at the end of, inline. A table, fence or formula gets its mark on a
// line of its own after it.
const INLINE_END = new Set<Block["kind"]>(["p", "h", "quote", "ul", "ol"]);

/** Where a break at `offset` may go without cutting a block or an inline token, and whether
 * it needs a line of its own (after a table, fence or formula). An offset at the very start
 * of a block, or between blocks, belongs to the END of the block before it: the text that
 * was on screen when the tool ran. */
export function snapBreak(text: string, offset: number): { at: number; own: boolean } {
  return snapIn(layout(text), text, offset);
}

interface Layout {
  lines: string[];
  starts: number[];
  blocks: Block[];
  ranges: [number, number][];
}

function layout(text: string): Layout {
  const lines = text.split("\n");
  const starts: number[] = [];
  let pos = 0;
  for (const line of lines) {
    starts.push(pos);
    pos += line.length + 1;
  }
  return { lines, starts, ...parseRanges(text) };
}

/** Where each offset's mark will sit in `text` (`placeMarks`' own placement), parsing the
 * text once for however many offsets are asked. */
export function markSpots(text: string): (offset: number) => number {
  const clean = text.replace(MARK_CHARS, "\ufffd");
  const pre = layout(clean);
  const seen = new Map<number, number>();
  return (offset) => {
    let at = seen.get(offset);
    if (at === undefined) {
      at = lineSafe(clean, snapIn(pre, clean, offset).at);
      seen.set(offset, at);
    }
    return at;
  };
}

function snapIn(pre: Layout, text: string, offset: number): { at: number; own: boolean } {
  const { lines, starts, blocks, ranges } = pre;
  const at = Math.max(0, Math.min(offset, text.length));
  let line = starts.length - 1;
  while (line > 0 && (starts[line] ?? 0) > at) line--;
  const col = at - (starts[line] ?? 0);
  const endOf = (k: number): { at: number; own: boolean } => {
    const [bFrom, bTo] = ranges[k] ?? [0, 0];
    let last = bTo - 1;
    while (last > bFrom && (lines[last] ?? "").trim() === "") last--;
    const block = blocks[k];
    return {
      at: (starts[last] ?? 0) + (lines[last] ?? "").length,
      own: block === undefined || !INLINE_END.has(block.kind),
    };
  };
  const inside = ranges.findIndex(([bFrom, bTo]) => line >= bFrom && line < bTo);
  const block = inside >= 0 ? blocks[inside] : undefined;
  if (block === undefined || (line === ranges[inside]?.[0] && col === 0)) {
    // Between blocks, or at a block's first character: the end of the block before.
    let prev = -1;
    ranges.forEach(([, bTo], k) => {
      if (bTo <= line) prev = k;
    });
    return prev >= 0 ? endOf(prev) : { at, own: true };
  }
  if (block.kind !== "p" && block.kind !== "h" && block.kind !== "quote") return endOf(inside);
  // Inside prose: step out of any inline token the offset would cut.
  const lineText = lines[line] ?? "";
  const token = new RegExp(INLINE.source, "g");
  for (const m of lineText.matchAll(token)) {
    const start = m.index ?? 0;
    const end = start + m[0].length;
    if (col > start && col < end) return { at: (starts[line] ?? 0) + end, own: false };
  }
  return { at, own: false };
}

/** `text` with a mark sentinel for each offset, on safe boundaries (`snapBreak`), each on a
 * line of its own (owner, 2026-10-06: a mark trailing the sentence read as part of it). A
 * break inside a paragraph splits it there; one inside a heading or a quote line moves to
 * that line's end, so neither is cut in two. Marks that land on the same spot keep their
 * order. A sentinel-range character the text already held becomes U+FFFD first, so nothing
 * in the answer can stand in for a mark. */
export function placeMarks(text: string, offsets: readonly number[]): string {
  const clean = text.replace(MARK_CHARS, "\ufffd");
  const placed = offsets
    .slice(0, MAX_MARKS)
    .map((offset, index) => ({ at: lineSafe(clean, snapBreak(clean, offset).at), index }))
    .sort((a, b) => b.at - a.at || b.index - a.index);
  let out = clean;
  for (const { at, index } of placed) {
    const mark = String.fromCharCode(MARK_BASE + index);
    out = `${out.slice(0, at).trimEnd()}\n\n${mark}\n\n${out.slice(at).trimStart()}`;
  }
  return out;
}

/** `at`, or the end of its line when that line is a heading or a quote: a paragraph break
 * there would cut the heading or drop the rest of the line out of the quote. */
function lineSafe(text: string, at: number): number {
  const start = text.lastIndexOf("\n", at - 1) + 1;
  if (!/^\s{0,3}(#|>)/.test(text.slice(start))) return at;
  const end = text.indexOf("\n", at);
  return end < 0 ? text.length : end;
}

/** Inline text with its mark sentinels rendered as the marks they stand for. */
function inline(text: string, key: string, ctx: Ctx): ReactNode[] {
  if (!ctx.marks || !MARK_CHAR.test(text)) return inlineRun(text, key, ctx);
  const out: ReactNode[] = [];
  let piece = "";
  let n = 0;
  for (const ch of text) {
    const code = ch.charCodeAt(0);
    if (code >= MARK_BASE && code < MARK_BASE + MAX_MARKS) {
      if (piece) out.push(...inlineRun(piece, `${key}-m${n++}`, ctx));
      piece = "";
      const node = ctx.marks[code - MARK_BASE];
      if (node !== undefined) out.push(<Fragment key={`${key}-mk${n++}`}>{node}</Fragment>);
    } else {
      piece += ch;
    }
  }
  if (piece) out.push(...inlineRun(piece, `${key}-m${n++}`, ctx));
  return out;
}

function renderBlock(b: Block, key: string, ctx: Ctx): ReactNode {
  switch (b.kind) {
    case "h": {
      const Tag = `h${Math.min(b.level + 2, 6)}` as "h3" | "h4" | "h5" | "h6";
      return (
        <Tag key={key} className="md-h">
          {inline(b.text, key, ctx)}
        </Tag>
      );
    }
    case "ul":
      return (
        <ul key={key} className="md-ul">
          {b.items.map((it, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: list order is stable
            <li key={`${key}-${i}`}>
              {inline(it, `${key}-${i}`, ctx)}
              {linkCards(it, `${key}-${i}`, ctx)}
            </li>
          ))}
        </ul>
      );
    case "ol":
      return (
        // `start` only when the list doesn't begin at 1 — a plain <ol> auto-numbers
        // from 1, so the common case stays clean markup.
        <ol key={key} className="md-ol" start={b.start !== 1 ? b.start : undefined}>
          {b.items.map((it, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: list order is stable
            <li key={`${key}-${i}`}>
              {inline(it, `${key}-${i}`, ctx)}
              {linkCards(it, `${key}-${i}`, ctx)}
            </li>
          ))}
        </ol>
      );
    case "code":
      return (
        // An unclosed fence on a FINISHED answer (the model never closed it) is whole too.
        <CodeBlock key={key} code={b.code} lang={b.lang} ready={b.closed || !ctx.streaming} />
      );
    case "math":
      // Scroll wrapper: a wide equation stays bounded on a narrow phone (mirrors
      // the table treatment) rather than stretching the bubble.
      return (
        <div key={key} className="md-math-wrap">
          <MathPart latex={b.latex} display streaming={ctx.streaming} />
        </div>
      );
    case "quote":
      return (
        <blockquote key={key} className="md-quote">
          {inline(b.text, key, ctx)}
        </blockquote>
      );
    case "table": {
      const cols = b.head.length;
      const at = (i: number): Align => b.align[i] ?? null;
      return (
        // Scroll wrapper: a wide table stays bounded on a narrow phone rather than
        // stretching the bubble.
        <div key={key} className="md-table-wrap">
          <table className="md-table">
            <thead>
              <tr>
                {b.head.map((c, i) => (
                  <th
                    // biome-ignore lint/suspicious/noArrayIndexKey: column order is stable
                    key={`${key}-h${i}`}
                    style={at(i) ? { textAlign: at(i) ?? undefined } : undefined}
                  >
                    {inline(c, `${key}-h${i}`, ctx)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {b.rows.map((row, ri) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: row order is stable
                <tr key={`${key}-r${ri}`}>
                  {/* Render to the header's column count — pad short rows, drop
                      overflow — so a ragged model row still aligns to the grid. */}
                  {Array.from({ length: cols }, (_, ci) => (
                    <td
                      // biome-ignore lint/suspicious/noArrayIndexKey: column order is stable
                      key={`${key}-r${ri}c${ci}`}
                      style={at(ci) ? { textAlign: at(ci) ?? undefined } : undefined}
                    >
                      {inline(row[ci] ?? "", `${key}-r${ri}c${ci}`, ctx)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }
    default:
      return paragraph(b.text, key, ctx);
  }
}

export function Markdown({
  text,
  onCite,
  cites,
  calcs,
  onCalc,
  entities = [],
  onEntity,
  flags = [],
  onFlag,
  openFlag,
  streaming = false,
  growing = streaming,
  harmonyCitations = false,
  marks,
  calcMarkers,
}: {
  text: string;
  /** How many `[=n]` markers the WHOLE message carries, when its prose is cut into several
   * pieces around tool cards: a piece holding one of two markers must not read as the
   * message's only one (`soleCalc`). Absent = this text is the whole message. */
  calcMarkers?: number | undefined;
  /** Tap handler for a `[^n]` source citation. */
  onCite?: ((n: number) => void) | undefined;
  /** The turn's citation targets, positional with `[^n]` — a web target renders as
   * a favicon link; a note (or absent) renders as the numbered chip. */
  cites?: CiteTarget[] | undefined;
  /** The turn's computations, positional with `[=n]`: the `code_run` view of each call that
   * succeeded, in call order. A marker that resolves to none is dropped, leaving the figure as
   * plain prose. */
  calcs?: CalcTarget[] | undefined;
  /** Tap handler for a `[=n]` computation marker — opens its working. */
  onCalc?: ((n: number, anchor: HTMLElement) => void) | undefined;
  /** Entities the turn surfaced — linkified where their label appears in text. */
  entities?: MdEntity[];
  /** Tap handler for an inline entity link. */
  onEntity?: ((entityId: string) => void) | undefined;
  /** Ungrounded claims the reflexion verdict flagged — an amber ⚠ flag is placed
   * after each one where it appears in the prose. */
  flags?: MdFlag[];
  /** Tap handler for a ⚠ flag (toggles its reason note open). */
  onFlag?: ((flagId: string) => void) | undefined;
  /** The id of the flag whose reason note is currently open. */
  openFlag?: string | null | undefined;
  /** The turn is still streaming: new words fade in (`streamFade.ts`), and a not-yet-complete
   * formula shows a "building math render…" placeholder instead of its raw source. */
  streaming?: boolean;
  /** The text is being written right now, so it keeps a line of runway under it for the
   * follow (footFollow.ts). Defaults to `streaming`; a live turn that has moved on to tools or
   * reasoning passes false, or the reserved line sits as a blank band above its foot. */
  growing?: boolean;
  /** This text's citations index a numbered sources list (a deep-research report), so a
   * gpt-oss harmony citation (【N†…】) is a REAL source ref — convert it to `[^N]` instead
   * of stripping it as browse noise. Off everywhere else. */
  harmonyCitations?: boolean;
  /** Inline tool marks: each renders at its `at` offset into `text`, moved onto a boundary
   * that cannot break the markdown (`placeMarks`). */
  marks?: readonly { at: number; node: ReactNode }[] | undefined;
}): ReactNode {
  const index = useMemo(() => buildIndex(entities), [entities]);
  const root = useRef<HTMLDivElement>(null);
  useStreamFade(root, streaming, text);
  const linkHosts = useContext(LinkHostContext);
  const markAt = marks?.map((m) => m.at).join(",") ?? "";
  // Fresh per render: `placed` is mutated as the blocks scan, then read below to
  // decide which flags need an end-of-bubble fallback.
  const flagIndex = useMemo(() => buildFlagIndex(flags), [flags]);
  // The model numbers `[=n]` across the CONVERSATION while the surface builds `calcs` per
  // MESSAGE, so a second turn's only computation arrives as `[=2]` and resolves to nothing.
  // Observed on the box: "0.5705128205 [=1]" then "22.46 inches [=2]", the second rendering
  // as raw text. The prompt already says "this turn" and the model does not honor it, so
  // the renderer forgives the digit — but ONLY where it cannot be wrong: one computation and
  // one marker leaves nothing for the number to disambiguate. Two of either and the digit is
  // load-bearing again, and a marker that still resolves to nothing is dropped rather than
  // pointing at the wrong call.
  const calcCount = calcs?.length ?? 0;
  const soleCalc = useMemo(
    () => calcCount === 1 && (calcMarkers ?? (text.match(/\[=\d+\]/g) ?? []).length) === 1,
    [calcCount, calcMarkers, text],
  );
  // biome-ignore lint/correctness/useExhaustiveDependencies: `markAt` is the marks' identity
  const blocks = useMemo(() => {
    const marked = marks?.length
      ? placeMarks(
          text,
          marks.map((m) => m.at),
        )
      : text;
    return parseBlocks(stripModelCitations(harmonyCitations ? harmonyToFootnotes(marked) : marked));
  }, [text, harmonyCitations, markAt]);
  const ctx: Ctx = {
    onCite,
    cites,
    calcs,
    soleCalc,
    onCalc,
    onEntity,
    onFlag,
    openFlag,
    index,
    flags: flagIndex,
    streaming,
    marks: marks?.map((m) => m.node),
    linkHosts,
    youtube: linkHosts ? null : new Set<string>(),
  };
  const rendered = blocks.map((b, i) => renderBlock(b, `b${i}`, ctx));
  // Graceful fallback: any flagged claim the scanner couldn't anchor in the prose
  // (a markdown split, a reworded sentence) degrades to a single end-of-bubble
  // flag that opens the same note — never crash, never mis-anchor.
  const stranded = flags.filter(
    (f) =>
      !flagIndex.placed.has(f.id) &&
      // Only the flag that owns its normalized form (a duplicate sentence shares
      // one slot and one flag), and only when it had content to anchor at all.
      flagIndex.byNorm.get(normalizeClaim(f.claim))?.id === f.id,
  );
  return (
    // While it streams, the text is followed by the pixel and keeps a line of runway under it
    // (footFollow.ts): the attribute is both the follow's mark and the runway's.
    <div className="md" ref={root} data-stream-live={growing ? "" : undefined}>
      {rendered}
      {stranded.length > 0 && (
        <p className="md-flag-fallback">
          {stranded.map((f, i) => (
            <FlagMark key={`fb-${f.id}`} flag={f} ctx={ctx} fkey={`fbm-${i}`} />
          ))}
        </p>
      )}
    </div>
  );
}

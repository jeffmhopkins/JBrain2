import { describe, expect, it } from "vitest";
import {
  MAX_REFS,
  addRef,
  ago,
  excerpt,
  hookText,
  messageLinks,
  midTurnText,
  plain,
  refTarget,
  refsIn,
  refsOf,
  shownRefs,
  steadyLinks,
  wordedLead,
  wordedRefs,
} from "./messageRefs";

describe("messageRefs", () => {
  it("reads a reply's words without its markdown", () => {
    expect(plain("Yesterday at **4:35 PM** you [burned](http://x) in *lava*[^1].")).toBe(
      "Yesterday at 4:35 PM you burned in lava.",
    );
    expect(plain("# Plan\n- one\n- `two`")).toBe("Plan one two");
  });

  it("clips a long excerpt with an ellipsis", () => {
    const long = "word ".repeat(80);
    const e = excerpt(long);
    expect(e.length).toBe(160);
    expect(e.endsWith("…")).toBe(true);
    expect(excerpt("short  one")).toBe("short one");
  });

  it("adds a quote once, keeps one correction, and caps the list", () => {
    let refs = addRef([], { kind: "quote", role: "assistant", text: "a" });
    refs = addRef(refs, { kind: "quote", role: "assistant", text: "a" });
    expect(refs).toHaveLength(1);
    refs = addRef(refs, { kind: "fix", role: "user", text: "b" });
    refs = addRef(refs, { kind: "fix", role: "user", text: "c" });
    expect(refs.map((r) => r.text)).toEqual(["a", "c"]);
    for (const t of ["d", "e", "f", "g"])
      refs = addRef(refs, { kind: "quote", role: "user", text: t });
    expect(refs).toHaveLength(MAX_REFS);
    expect(
      addRef([{ kind: "quote", role: "user", text: "x", seq: 4 }], {
        kind: "quote",
        role: "user",
        text: "other words",
        seq: 4,
      }),
    ).toHaveLength(1);
  });

  it("sends the words and seq, and draws an excerpt until a reload", () => {
    const refs = [
      { kind: "quote" as const, role: "assistant" as const, text: "**hi** there", seq: 3, at: "t" },
    ];
    expect(refsIn(refs)).toEqual([
      { kind: "quote", role: "assistant", text: "**hi** there", seq: 3 },
    ]);
    expect(shownRefs(refs)).toEqual([
      { kind: "quote", role: "assistant", seq: 3, at: "t", excerpt: "hi there" },
    ]);
    expect(shownRefs([{ kind: "fix", role: "user", text: "x" }])[0]?.seq).toBeNull();
  });

  it("writes a mid-turn note's references as words", () => {
    expect(midTurnText("go", [])).toBe("go");
    expect(
      midTurnText("Tuesday", [
        { kind: "fix", role: "user", text: "Monday" },
        { kind: "quote", role: "assistant", text: "the vet" },
      ]),
    ).toBe(
      "(Correcting my earlier message: “Monday”)\n(Quoting your earlier message: “the vet”)\nTuesday",
    );
  });

  it("reads a note's worded references back as hooks over what the owner wrote", () => {
    const text = midTurnText("Tuesday", [
      { kind: "fix", role: "user", text: "Monday" },
      { kind: "quote", role: "assistant", text: "the vet" },
    ]);
    expect(wordedRefs(text)).toEqual({
      refs: [
        { kind: "fix", role: "user", seq: null, at: null, excerpt: "Monday" },
        { kind: "quote", role: "assistant", seq: null, at: null, excerpt: "the vet" },
      ],
      body: "Tuesday",
    });
    expect(wordedRefs("(Quoting my earlier message: “a “b” c”)\nok").refs[0]).toMatchObject({
      kind: "quote",
      role: "user",
      excerpt: "a “b” c",
    });
    // Only a leading run counts: the same words further down are his own.
    expect(wordedRefs("hi\n(Correcting my earlier message: “x”)")).toEqual({
      refs: [],
      body: "hi\n(Correcting my earlier message: “x”)",
    });
    expect(refsOf({ role: "assistant", text })).toEqual({ refs: [], body: text });
    expect(refsOf({ role: "user", text }).body).toBe("Tuesday");
    // A message with its own record still hides the words: they repeat what its hooks say.
    const own = [{ kind: "fix" as const, role: "user" as const, seq: 1, at: null, excerpt: "M" }];
    expect(refsOf({ role: "user", text, refs: own })).toEqual({ refs: own, body: "Tuesday" });
    expect(wordedLead(text)).toBe(text.slice(0, -"Tuesday".length));
    expect(wordedLead("plain")).toBe("");
  });

  it("links a mid-turn correction to the message it fixes, and back", () => {
    const sentAt = Date.parse("2026-12-31T13:30:00Z");
    const ms = [
      { role: "user", text: "She be the widget for this", seq: 1 },
      {
        role: "assistant",
        text: "",
        notes: [
          {
            id: "n1",
            text: midTurnText("Show me the widget for this", [
              { kind: "fix", role: "user", text: "She be the widget for this" },
            ]),
            sentAt,
          },
          { id: "n2", text: "plain", sentAt },
          { id: "n3", text: "(Correcting my earlier message: “x”)", sentAt, relay: {} },
        ],
      },
    ];
    const links = messageLinks(ms);
    expect(links.notes[1]).toEqual({ n1: [0] });
    expect(links.backs[0]).toEqual([
      { from: 1, kind: "fix", at: "2026-12-31T13:30:00.000Z", note: "n1" },
    ]);
    const again = steadyLinks(links, messageLinks(ms));
    expect(again.notes[1]).toBe(links.notes[1]);
    const moved = steadyLinks(
      links,
      messageLinks([ms[0] as (typeof ms)[0], ms[0] as (typeof ms)[0], ms[1] as (typeof ms)[1]]),
    );
    expect(moved.notes[2]).toEqual({ n1: [1] });
  });

  it("finds a late note by its own words when a mid-turn ref names it", () => {
    const late = "(Correcting my earlier message: “Monday”)\nTuesday";
    const ms = [
      { role: "user", text: late, seq: 1 },
      {
        role: "assistant",
        text: "",
        notes: [
          {
            id: "n",
            text: midTurnText("Wednesday", [{ kind: "fix", role: "user", text: "Tuesday" }]),
            sentAt: 0,
          },
        ],
      },
    ];
    expect(messageLinks(ms).notes[1]).toEqual({ n: [0] });
    expect(hookText("(Correcting my earlier message: “Monday”) Tuesday")).toBe("Tuesday");
    expect(hookText("Tuesday")).toBe("Tuesday");
  });

  it("hooks a late note's worded correction on the message it became", () => {
    const links = messageLinks([
      { role: "user", text: "Monday", seq: 1 },
      { role: "assistant", text: "ok" },
      { role: "user", text: "(Correcting my earlier message: “Monday”)\nTuesday" },
    ]);
    expect(links.targets[2]).toEqual([0]);
    expect(links.backs[0]).toEqual([{ from: 2, kind: "fix", at: undefined }]);
  });

  it("says how long ago, briefly", () => {
    const now = Date.parse("2026-12-24T12:00:00Z");
    expect(ago(null, now)).toBe("");
    expect(ago("nonsense", now)).toBe("");
    expect(ago("2026-12-24T11:59:30Z", now)).toBe("now");
    expect(ago("2026-12-24T11:55:00Z", now)).toBe("5m");
    expect(ago("2026-12-24T09:00:00Z", now)).toBe("3h");
    expect(ago("2026-12-21T12:00:00Z", now)).toBe("3d");
  });

  const chat = [
    { role: "user", text: "first", seq: 1 },
    { role: "assistant", text: "Yesterday at **4:35 PM** you burned", seq: 2 },
    { role: "user", text: "second" },
    { role: "assistant", text: "Yesterday at **4:35 PM** you burned" },
  ];

  it("finds a quoted message by seq, else by its words, only above the quote", () => {
    expect(refTarget(chat, { role: "assistant", seq: 2, excerpt: "zzz" }, 4)).toBe(1);
    expect(
      refTarget(chat, { role: "assistant", seq: null, excerpt: "Yesterday at 4:35 PM…" }, 4),
    ).toBe(3);
    expect(
      refTarget(chat, { role: "assistant", seq: null, excerpt: "Yesterday at 4:35 PM…" }, 3),
    ).toBe(1);
    expect(refTarget(chat, { role: "user", seq: 99, excerpt: "gone" }, 4)).toBe(-1);
  });

  it("links each quote to its message and back, and keeps unchanged rows' arrays", () => {
    const ms = [
      ...chat,
      {
        role: "user",
        text: "why?",
        at: "t5",
        refs: [
          { kind: "quote" as const, role: "assistant" as const, seq: 2, at: null, excerpt: "x" },
        ],
      },
    ];
    const links = messageLinks(ms);
    expect(links.targets[4]).toEqual([1]);
    expect(links.backs[1]).toEqual([{ from: 4, kind: "quote", at: "t5" }]);
    expect(links.backs[0]).toBeUndefined();
    const again = steadyLinks(links, messageLinks(ms));
    expect(again.targets[4]).toBe(links.targets[4]);
    expect(again.backs[1]).toBe(links.backs[1]);
    expect(steadyLinks(null, links)).toBe(links);
    // Quoting the message right above draws its hook but no backlink.
    const next = messageLinks([
      ...ms.slice(0, 4),
      {
        role: "user",
        text: "why?",
        refs: [
          {
            kind: "quote" as const,
            role: "assistant" as const,
            seq: null,
            at: null,
            excerpt: "Yesterday at 4:35 PM…",
          },
        ],
      },
    ]);
    expect(next.targets[4]).toEqual([3]);
    expect(next.backs[3]).toBeUndefined();
  });
});

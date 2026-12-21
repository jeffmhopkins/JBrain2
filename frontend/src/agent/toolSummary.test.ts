import { describe, expect, it } from "vitest";
import { allStepLabels, presentTense, toolStep } from "./toolSummary";
import type { ToolActivity } from "./transcript";
import type { EntityRef, FactWrite } from "./types";

function tool(over: Partial<ToolActivity> & { name: string }): ToolActivity {
  return { id: "c1", ok: true, ...over };
}

describe("toolStep", () => {
  it("prefers structured sources over parsing the summary, stripping marks", () => {
    const step = toolStep(
      tool({
        name: "search",
        summary: "- note zzz [general] 2026-06-12: ignored",
        sources: [{ noteId: "n1", domain: "health", text: "I was <mark>born</mark> in 1986" }],
      }),
    );
    expect(step.sources).toEqual([{ noteId: "n1", domain: "health", text: "I was born in 1986" }]);
  });

  it("parses search results into source refs (id, domain, mark-stripped text)", () => {
    const summary =
      "- note abc-123 [general] 2026-06-12: I was <mark>born</mark> March 19, 1986\n" +
      "- note def-456 [health] 2026-01-02: albumin trending up";
    const step = toolStep(tool({ name: "search", summary }));
    expect(step.label).toBe("Searched your notes");
    expect(step.sources).toEqual([
      { noteId: "abc-123", domain: "general", text: "I was born March 19, 1986" },
      { noteId: "def-456", domain: "health", text: "albumin trending up" },
    ]);
  });

  it("ignores non-result lines in a search summary (e.g. the degraded header)", () => {
    const summary =
      "(keyword-only search — semantic ranking unavailable)\n- note z9 [general] 2026-06-12: hi";
    expect(toolStep(tool({ name: "search", summary })).sources).toEqual([
      { noteId: "z9", domain: "general", text: "hi" },
    ]);
  });

  it("parses a read_note into a single source from its head + body", () => {
    const summary = "note abc-123 [general] 2026-06-12\nI was born March 19, 1986";
    const step = toolStep(tool({ name: "read_note", summary }));
    expect(step.label).toBe("Read a note");
    expect(step.sources).toEqual([
      { noteId: "abc-123", domain: "general", text: "I was born March 19, 1986" },
    ]);
  });

  it("gives other tools a friendly label and no sources", () => {
    expect(toolStep(tool({ name: "recall", summary: "stuff" })).sources).toEqual([]);
    expect(toolStep(tool({ name: "recall" })).label).toBe("Recalled past notes");
    expect(toolStep(tool({ name: "propose_correction" })).label).toBe("Staged a proposal");
    expect(toolStep(tool({ name: "lookup_medication" })).label).toBe("Checked medication");
    expect(toolStep(tool({ name: "queued" })).label).toBe("Queued a job");
  });

  it("falls back to the raw name for an unmapped tool", () => {
    expect(toolStep(tool({ name: "frobnicate" })).label).toBe("frobnicate");
  });

  it("labels the entity-graph tools and carries their resolved entities through", () => {
    expect(toolStep(tool({ name: "relate" })).label).toBe("Followed a relationship");
    expect(toolStep(tool({ name: "find_entity" })).label).toBe("Found an entity");
    const ents: EntityRef[] = [
      { kind: "entity", entity_id: "e9", label: "Celine", domain: "general" },
    ];
    const step = toolStep(tool({ name: "relate", entities: ents }));
    expect(step.entities).toEqual(ents);
    // A tool that resolved nothing gets an empty list, never undefined.
    expect(toolStep(tool({ name: "search" })).entities).toEqual([]);
  });

  it("carries the call's arguments and verbatim summary through for the detail rungs", () => {
    const step = toolStep(
      tool({ name: "search", args: { query: "born", limit: 8 }, summary: "raw text" }),
    );
    expect(step.args).toEqual({ query: "born", limit: 8 });
    expect(step.summary).toBe("raw text");
    // A tool with no arguments leaves args undefined (nothing to render).
    expect(toolStep(tool({ name: "recall" })).args).toBeUndefined();
  });

  it("carries the in-flight ok state through", () => {
    const t: ToolActivity = { id: "c1", name: "search" };
    expect(toolStep(t).ok).toBeUndefined();
    expect(toolStep(tool({ name: "search", ok: false })).ok).toBe(false);
  });

  it("gives the Gmail family friendly labels instead of raw snake_case", () => {
    expect(toolStep(tool({ name: "gmail_search" })).label).toBe("Searched Gmail");
    expect(toolStep(tool({ name: "gmail_read" })).label).toBe("Read an email");
    expect(toolStep(tool({ name: "gmail_count" })).label).toBe("Counted emails");
    expect(toolStep(tool({ name: "gmail_bulk_label" })).label).toBe("Relabeled emails");
    expect(toolStep(tool({ name: "gmail_sender_breakdown" })).label).toBe("Broke down senders");
    expect(toolStep(tool({ name: "archivist_memory_read" })).label).toBe("Read memory");
  });

  it("puts the call's human-readable target inline on the step", () => {
    expect(toolStep(tool({ name: "search", args: { query: "born", limit: 8 } })).inline).toBe(
      "born",
    );
    expect(
      toolStep(tool({ name: "web_fetch", args: { url: " https://x.example/a " } })).inline,
    ).toBe("https://x.example/a");
    // No args, or none of the listed keys present → no inline, never "".
    expect(toolStep(tool({ name: "search" })).inline).toBeUndefined();
    expect(toolStep(tool({ name: "search", args: { limit: 8 } })).inline).toBeUndefined();
  });

  it("names the block a Tricorder scan is set to, and nothing for a stop", () => {
    const set = toolStep(tool({ name: "mc_tricorder_scan", args: { block: "diamond_ore" } }));
    expect(set.label).toBe("Set the tricorder's scan");
    expect(set.inline).toBe("diamond_ore");
    expect(
      toolStep(tool({ name: "mc_tricorder_scan", args: { stop: true } })).inline,
    ).toBeUndefined();
  });

  it("joins an umbrella tool's action with its target (the jmolt_observe polish)", () => {
    expect(toolStep(tool({ name: "jmolt_observe", args: { action: "sessions" } })).inline).toBe(
      "sessions",
    );
    expect(
      toolStep(
        tool({ name: "jmolt_observe", args: { action: "scratch_read", filename: "index.md" } }),
      ).inline,
    ).toBe("scratch_read · index.md");
    expect(toolStep(tool({ name: "jmolt_observe", args: { action: "sessions" } })).label).toBe(
      "Observed jmolt",
    );
    expect(
      toolStep(tool({ name: "moltbook", args: { action: "search", query: "crabs", limit: 5 } }))
        .inline,
    ).toBe("search · crabs");
  });

  it("keeps opaque-id tools clean of an inline (explicit NO_INLINE opt-out)", () => {
    expect(
      toolStep(tool({ name: "read_note", args: { note_id: "n-123" } })).inline,
    ).toBeUndefined();
    expect(
      toolStep(tool({ name: "gmail_read", args: { message_id: "m9" } })).inline,
    ).toBeUndefined();
  });

  it("falls back to universally legible keys for a tool with no registered policy", () => {
    expect(toolStep(tool({ name: "frobnicate", args: { query: "x" } })).inline).toBe("x");
    expect(toolStep(tool({ name: "frobnicate", args: { blob_id: "z" } })).inline).toBeUndefined();
  });

  it("clamps a runaway inline value so a pasted body can't swallow the row", () => {
    const long = "a".repeat(500);
    const inline = toolStep(tool({ name: "remember", args: { body_md: long } })).inline;
    expect(inline?.length).toBe(201);
    expect(inline?.endsWith("…")).toBe(true);
  });

  it("labels the web tools and carries their web sources through", () => {
    expect(toolStep(tool({ name: "web_search" })).label).toBe("Searched the web");
    expect(toolStep(tool({ name: "web_fetch" })).label).toBe("Read a web page");
    const webSources = [{ url: "https://x.example/a", title: "A page" }];
    const step = toolStep(tool({ name: "web_search", webSources }));
    expect(step.webSources).toEqual(webSources);
    // A tool that surfaced none gets an empty list, never undefined.
    expect(toolStep(tool({ name: "search" })).webSources).toEqual([]);
  });
});

describe("the note-conversation write tools", () => {
  it("labels them in the owner's terms, never the raw verb", () => {
    expect(toolStep(tool({ name: "assert_fact" })).label).toBe("Recorded what the note says");
    expect(toolStep(tool({ name: "resolve_entity" })).label).toBe("Resolved who the note means");
    expect(toolStep(tool({ name: "ask_owner" })).label).toBe("Asked you a question");
    expect(toolStep(tool({ name: "prefs_read" })).label).toBe("Read your standing instructions");
    expect(toolStep(tool({ name: "prefs_write" })).label).toBe("Staged a standing instruction");
    // The on-reply pair (D8). The two labels have to say which one WROTE and which only
    // staged — that is the difference between something on file and something Jeff still
    // has to approve, and it is the whole content of the step for him.
    expect(toolStep(tool({ name: "correct_fact" })).label).toBe("Corrected a fact you disputed");
    expect(toolStep(tool({ name: "merge_entities" })).label).toBe("Staged an entity fold");
  });

  it("names the on-reply writes by what they are about, not by their arguments", () => {
    // Neither batches — one disputed value, one pair of records — so the inline piece is
    // the thing Jeff would recognize in the strip.
    expect(
      toolStep(
        tool({
          name: "correct_fact",
          args: {
            entity: "e-1",
            predicate: "homeLocation",
            statement: "Jeff lives at 412 Oak St.",
          },
        }),
      ).inline,
    ).toBe("Jeff lives at 412 Oak St.");
    expect(
      toolStep(
        tool({ name: "merge_entities", args: { entity_a: "Dana Whitfield", entity_b: "Dana W" } }),
      ).inline,
    ).toBe("Dana Whitfield · Dana W");
  });

  it("labels a goal count and shows what a counted goal collects", () => {
    const progress = toolStep(tool({ name: "mc_goal_progress", args: { goal: 3 } }));
    expect(progress.label).toBe("Counted toward a goal");
    expect(progress.inline).toBeUndefined();
    expect(
      toolStep(
        tool({
          name: "mc_goal_create",
          args: { title: "Get 23 iron blocks", item: "iron_block", count: 23 },
        }),
      ).inline,
    ).toBe("Get 23 iron blocks · iron_block");
  });

  it("names a BATCHED argument elementwise, capped with a +N", () => {
    // `entities`, not `surfaces` — the key `resolve_entity.tool` actually declares. The
    // polish landed before the sidecar did (the old `_FORWARD` window), and named the
    // wrong one; a backend test now pins every INLINE_ARGS key to its tool's schema.
    const step = toolStep(
      tool({
        name: "resolve_entity",
        // The real sidecar takes `entities`, an array of {surface, kind} — this fixture
        // guessed a flat `surfaces` before the tool existed.
        args: {
          entities: [
            { surface: "Priya", kind: "person" },
            { surface: "the shop", kind: "place" },
            { surface: "Dr. Okafor", kind: "person" },
            { surface: "Me", kind: "person" },
          ],
        },
      }),
    );
    expect(step.inline).toBe("Priya, the shop, Dr. Okafor +1");
  });

  it("names each question of a batched ask, so the whole set shows on the row", () => {
    // R1c: `ask_owner` takes a question SET, so its inline target is an ARRAY and each
    // element is named by its `question` — the owner sees WHAT is being asked in the
    // Worked strip, not just that something was.
    const step = toolStep(
      tool({
        name: "ask_owner",
        args: {
          questions: [
            { question: "Which Sarah?", blocks: "who ran with you" },
            { question: "Which coach?" },
          ],
        },
      }),
    );
    expect(step.inline).toBe("Which Sarah?, Which coach?");
  });

  it("names each element of an array of objects by its first legible field", () => {
    const step = toolStep(
      tool({
        name: "assert_fact",
        args: { facts: [{ subject: "Me", predicate: "takes" }, { subject: "Priya" }] },
      }),
    );
    expect(step.inline).toBe("Me, Priya");
  });

  it("carries the graph writes and the truncation flag onto the step", () => {
    const facts: FactWrite[] = [
      {
        fact_id: "f1",
        label: "Me takes lisinopril",
        domain: "health",
        status: "written",
      },
    ];
    const step = toolStep(tool({ name: "assert_fact", facts, truncated: true }));
    expect(step.facts).toEqual(facts);
    expect(step.truncated).toBe(true);
  });

  it("defaults to no writes and not truncated, so a read tool is unaffected", () => {
    const step = toolStep(tool({ name: "search" }));
    expect(step.facts).toEqual([]);
    expect(step.truncated).toBe(false);
  });
});

describe("the entities a step touched, each once", () => {
  it("collapses the per-fact repeats the wire really sends", () => {
    // `close_reading` emits an `EntityRef` per touched handle PER FACT
    // (`graphwritetools._assert_one` returns `[subject, object]`, and the loop does
    // `refs.extend(touched)`), so eight facts about two entities ship sixteen refs. The
    // write path unions them into a set and never noticed; every UI consumer does —
    // `EntityChips` keys on `entity_id`, so the repeats were duplicate React keys and a
    // chip wall naming Boss eight times.
    const me = {
      kind: "entity" as const,
      entity_id: "e1",
      label: "Me",
      domain: "general" as const,
    };
    const boss = {
      kind: "entity" as const,
      entity_id: "e2",
      label: "Boss",
      domain: "general" as const,
    };
    const step = toolStep(tool({ name: "close_reading", entities: [me, boss, me, boss, me] }));
    expect(step.entities).toEqual([me, boss]);
  });

  it("keeps the first ref, which is well defined", () => {
    // `created` is a property of the HANDLE and a handle lives for the whole pass, so
    // every ref naming one entity within a step carries the same value. There is nothing
    // to reconcile — which is why first-wins is a rule and not a coin toss.
    const first = {
      kind: "entity" as const,
      entity_id: "e1",
      label: "Boss",
      domain: "general" as const,
      created: true,
    };
    const step = toolStep(tool({ name: "resolve_entity", entities: [first, { ...first }] }));
    expect(step.entities).toEqual([first]);
  });
});

describe("jstream inline", () => {
  const inline = (args: Record<string, unknown>) =>
    toolStep(tool({ name: "jstream", args })).inline;

  it("names a call by the JStream operation it ran, not its tool and action", () => {
    expect(
      inline({ action: "call", tool: "scene", arguments: { op: { type: "scene.create" } } }),
    ).toBe("scene.create");
    expect(
      inline({ action: "call", tool: "scene", arguments: { edits: [{ type: "item.add" }, {}] } }),
    ).toBe("item.add +1");
    expect(inline({ action: "call", tool: "events", arguments: {} })).toBe("events");
  });

  it("marks schema look-ups and the catalog", () => {
    expect(inline({ action: "describe", tool: "source", op: "source.create" })).toBe(
      "schema · source.create",
    );
    expect(inline({ action: "describe", ops: ["scene.create", "item.add"] })).toBe(
      "schema · scene.create, item.add",
    );
    expect(inline({ action: "describe" })).toBe("schema");
    expect(inline({ action: "tools" })).toBe("list tools");
    expect(inline({})).toBe("list tools");
    expect(inline({ action: "status" })).toBe("status");
  });

  it("counts a batch and lists what it ran", () => {
    const calls = [
      { tool: "scene", arguments: { op: { type: "scene.create" } } },
      { tool: "source", arguments: { op: { type: "source.create" } } },
      { tool: "item", arguments: { op: { type: "item.add" } } },
      { tool: "events" },
    ];
    expect(inline({ action: "call", calls })).toBe(
      "4 calls · scene.create, source.create, item.add +1",
    );
    expect(inline({ action: "call", calls: [null] })).toBe("1 call");
    expect(
      inline({ action: "call", tool: "item", arguments: { edits: [{ type: "item.add" }] } }),
    ).toBe("item.add");
  });
});

describe("jcontrol inline", () => {
  const inline = (args: Record<string, unknown>) =>
    toolStep(tool({ name: "jcontrol", args })).inline;

  it("names what the call did, leaving the PC to the result phrase", () => {
    expect(inline({ action: "look", tool: "screenshot", pc: "Desk PC" })).toBe("screenshot");
    expect(inline({ action: "act", tool: "mouse_click", shot: "s1" })).toBe("mouse_click");
    expect(inline({ action: "act", tool: " key_press ", keys: "ctrl+s" })).toBe("key_press ctrl+s");
    expect(inline({ action: "act", tool: "type_text", text: "secret words" })).toBe("type_text");
    expect(inline({ action: "status" })).toBe("status");
  });
});

describe("a call still running reads in the present tense", () => {
  // In flight: no `ok` yet.
  const running = (name: string): ToolActivity => ({ id: "c1", name });

  it("flips the label while the result is out, and back once it lands", () => {
    expect(toolStep(running("generate_image"), true).label).toBe("Painting a picture");
    expect(toolStep(tool({ name: "generate_image" })).label).toBe("Painted a picture");
    expect(toolStep(running("close_reading"), true).label).toBe(
      "Reading the note and recording what it says",
    );
    expect(toolStep(running("coder.execute"), true).label).toBe("Running a command");
  });

  it("keeps the past tense for a call its finished turn never answered", () => {
    expect(toolStep(running("web_search"), false).label).toBe("Searched the web");
  });

  it("leaves a raw tool name with no verb alone", () => {
    expect(presentTense("clock")).toBe("clock");
    expect(presentTense("Searching the web")).toBe("Searching the web");
  });

  it("knows the lead verb of every label a step can show", () => {
    const stuck = allStepLabels().filter((l) => presentTense(l) === l);
    expect(stuck).toEqual([]);
  });
});

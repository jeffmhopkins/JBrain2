// A scripted chat turn for `npm run dev:mock`: send a message starting "stream test" and the
// mock answers with the turn that read as jumpy on the phone (owner 2026-12-29: "when rendering
// with multiple hooked subagents ... it gets super jumpy"). jerv thinks, starts four helpers
// that work beside it, writes its own reply at a fast model's pace while their lines tick,
// reads their results as they finish, and writes on. "stream test slices" delivers the reply
// in quarter-second slices, as a fast box does under load; plain "stream test" a word at a time.

const WORDS = (
  "The lost and found at Marrow's End had been kept by the same woman for sixty years, " +
  "and in all that time nobody had asked her why. She kept a green ledger on the counter " +
  "and a pencil tied to it with kitchen string, and every object that came in got a line: " +
  "a glove, a hymnal, a tin soldier, a letter never posted. When the boy came in out of " +
  "the snow he did not ask for anything. He stood by the radiator with his hands in his " +
  "sleeves and looked at the shelves the way people look at an aquarium. "
).repeat(12);

const REASONING =
  "The helpers are working. While waiting, I'll write my own story, something different " +
  "from last time: a station lost-and-found where lost objects are actually lost feelings. " +
  "Warm, a little magical. Then I'll call wait_subagents and gather theirs.";

const HELPERS = [
  ["h1", "Storyteller 1 — western"],
  ["h2", "Storyteller 2 — comic heist"],
  ["h3", "Storyteller 3 — cosmic wonder"],
  ["h4", "Storyteller 4 — time travel"],
] as const;

const CHILD_LINE =
  "a stranger rode into town on a mule the color of rust and asked for nobody by name " +
  "while the clock in the square ran four minutes slow ";

type Event = Record<string, unknown>;
type Step = { wait: number; events: Event[] };

/** Split `text` into pieces of `size` words each. */
function pieces(text: string, size: number): string[] {
  const words = text.split(/(?<= )/);
  const out: string[] = [];
  for (let i = 0; i < words.length; i += size) out.push(words.slice(i, i + size).join(""));
  return out;
}

function childTicks(tick: number): Event[] {
  return HELPERS.map(([id], i) => ({
    type: "subagent_delta",
    tool_call_id: "sp1",
    child_id: id,
    channel: "reasoning",
    text: pieces(CHILD_LINE, 3)[(tick + i * 5) % pieces(CHILD_LINE, 3).length],
  }));
}

/** The turn, as steps of events with the wait before each. */
export function streamTestSteps(message: string): Step[] {
  const slices = /slices/i.test(message);
  const steps: Step[] = [];
  for (const r of pieces(REASONING, 2)) {
    steps.push({ wait: 30, events: [{ type: "reasoning_delta", text: r }] });
  }
  steps.push({
    wait: 60,
    events: [
      { type: "tool_call", id: "sp1", name: "spawn_subagent", arguments: { tasks: 4 } },
      ...HELPERS.map(([id, label]) => ({
        type: "subagent_spawned",
        tool_call_id: "sp1",
        child_id: id,
        persona: "helper",
        label,
        depth: 1,
      })),
      {
        type: "tool_result",
        tool_call_id: "sp1",
        ok: true,
        summary: "",
        result_brief: "4 helpers started",
      },
      ...HELPERS.map(([id]) => ({
        type: "subagent_progress",
        tool_call_id: "sp1",
        child_id: id,
        phase: "working",
        step: 1,
        tree_spent: 0,
        tree_budget: 100,
      })),
    ],
  });
  // The reply, at about 300 tokens a second, with the helpers' lines ticking under it.
  const answer = slices ? pieces(WORDS, 60) : pieces(WORDS, 1);
  const wait = slices ? 250 : 4;
  let tick = 0;
  let elapsed = 0;
  answer.forEach((text, i) => {
    const events: Event[] = [{ type: "text_delta", text }];
    elapsed += wait;
    if (elapsed >= 120 * tick) {
      events.push(...childTicks(tick));
      tick += 1;
    }
    // Two helpers finish part-way through, one leaving a file on the desk.
    if (i === Math.floor(answer.length * 0.4)) {
      events.push(
        {
          type: "subagent_tool",
          tool_call_id: "sp1",
          child_id: "h3",
          name: "pad_write",
          arg: "desk/story-cosmic.md",
          ok: true,
        },
        {
          type: "subagent_done",
          tool_call_id: "sp1",
          child_id: "h1",
          ok: true,
          stop_reason: "end_turn",
          summary: "The Gospel of Bitterroot Flats. The stranger rode into town...",
          tree_spent: 40,
          tree_budget: 100,
        },
      );
    }
    if (i === Math.floor(answer.length * 0.6)) {
      events.push({
        type: "subagent_done",
        tool_call_id: "sp1",
        child_id: "h3",
        ok: true,
        stop_reason: "end_turn",
        summary: "The Long Walker. Nell Okafor had kept the little lending box...",
        tree_spent: 60,
        tree_budget: 100,
      });
    }
    steps.push({ wait, events });
  });
  // It stops to read the helpers' results, thinks, and writes its closing lines.
  steps.push({
    wait: 120,
    events: [{ type: "tool_call", id: "w1", name: "wait_subagents", arguments: {} }],
  });
  for (let k = 0; k < 8; k++) steps.push({ wait: 120, events: childTicks(tick++) });
  steps.push({
    wait: 120,
    events: [
      ...["h2", "h4"].map((id) => ({
        type: "subagent_done",
        tool_call_id: "sp1",
        child_id: id,
        ok: true,
        stop_reason: "end_turn",
        summary: "A finished story.",
        tree_spent: 90,
        tree_budget: 100,
      })),
      { type: "tool_result", tool_call_id: "w1", ok: true, summary: "4 results" },
    ],
  });
  for (const r of pieces("All four are done. Now the closing reply with their stories.", 2)) {
    steps.push({ wait: 30, events: [{ type: "reasoning_delta", text: r }] });
  }
  const close = pieces(WORDS.slice(0, 900), slices ? 60 : 1);
  for (const text of close) steps.push({ wait, events: [{ type: "text_delta", text }] });
  steps.push({ wait: 60, events: [{ type: "done", stop_reason: "end_turn" }] });
  return steps;
}

/** The answer the scripted turn leaves in the transcript. */
export function streamTestAnswer(): string {
  return WORDS + WORDS.slice(0, 900);
}

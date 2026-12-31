/* Punctuation said aloud, as JBrain Keyboard takes it: "comma", "period", "question mark", "new
 * line" and the rest become the mark, on top of the marks the speech engine adds by itself.
 *
 * A line-for-line port of the phone's `Spoken.kt` (android/app/.../dictate/Spoken.kt), which the
 * keyboard's dictation runs every phrase through. The two can't share code across Kotlin and the
 * page, so they share their cases instead: `spoken_cases.tsv` beside `SpokenTest.kt` is read by
 * both test suites, and a case that one of them takes differently fails that suite.
 *
 * A word that is also an ordinary word is a command only where an ordinary one can't be: "period"
 * and "colon" only at the end of what was said, before another mark, or before a new sentence, so
 * "a long period of time" stays as it is. The engine often writes its own mark beside the spoken
 * one ("comma," or "question mark."), which would double it: one mark is kept.
 */

type Kind = "always" | "ending";

interface Mark {
  words: string[];
  text: string;
  kind: Kind;
}

const MARKS: Mark[] = [
  { words: ["new", "paragraph"], text: "\n\n", kind: "always" },
  { words: ["new", "line"], text: "\n", kind: "always" },
  { words: ["question", "mark"], text: "?", kind: "always" },
  { words: ["exclamation", "mark"], text: "!", kind: "always" },
  { words: ["exclamation", "point"], text: "!", kind: "always" },
  { words: ["full", "stop"], text: ".", kind: "ending" },
  { words: ["comma"], text: ",", kind: "always" },
  { words: ["semicolon"], text: ";", kind: "always" },
  { words: ["colon"], text: ":", kind: "ending" },
  { words: ["period"], text: ".", kind: "ending" },
];

const ENGINE_MARKS = ".,?!;:";
const ENDS_SENTENCE = ".?!";

/** A word as the engine wrote it, and the marks it wrote after it. */
interface Token {
  word: string;
  after: string;
  bare: string;
}

function token(raw: string): Token {
  let end = raw.length;
  while (end > 0 && ENGINE_MARKS.includes(raw[end - 1] as string)) end--;
  const word = raw.slice(0, end);
  return {
    word,
    after: raw.slice(end),
    bare: word.toLowerCase().replace(/^["'“”]+|["'“”]+$/g, ""),
  };
}

function isUpper(ch: string | undefined): boolean {
  return ch !== undefined && ch !== ch.toLowerCase() && ch === ch.toUpperCase();
}

export function applySpoken(text: string): string {
  const tokens = text.trim().split(/\s+/).filter(Boolean).map(token);
  if (tokens.length === 0) return text.trim();
  let out = "";
  let capitalize = false;
  // How many of the last characters are marks the engine wrote, not ones said.
  let engineTail = 0;
  let i = 0;
  while (i < tokens.length) {
    const mark = match(tokens, i);
    if (mark) {
      // The engine's own mark just before a spoken one is the same mark, written twice.
      out = out.slice(0, out.length - engineTail).replace(/ +$/, "");
      engineTail = 0;
      out += mark.text;
      capitalize = ENDS_SENTENCE.includes(mark.text.slice(-1)) || mark.text.startsWith("\n");
      i += mark.words.length;
      continue;
    }
    const t = tokens[i] as Token;
    if (out !== "" && !out.endsWith("\n")) out += " ";
    out += (capitalize ? t.word.charAt(0).toUpperCase() + t.word.slice(1) : t.word) + t.after;
    capitalize = t.after !== "" && ENDS_SENTENCE.includes(t.after.slice(-1));
    engineTail = t.after.length;
    i++;
  }
  return out;
}

function match(tokens: Token[], at: number): Mark | null {
  for (const mark of MARKS) {
    const n = mark.words.length;
    if (at + n > tokens.length) continue;
    if (mark.words.some((w, k) => tokens[at + k]?.bare !== w)) continue;
    // Inside a mark ("question, mark") the engine's marks mean it was said apart, not as one.
    if (mark.words.slice(0, -1).some((_, k) => tokens[at + k]?.after !== "")) continue;
    if (mark.kind === "ending" && !ending(tokens, at + n, tokens[at + n - 1]?.after ?? ""))
      continue;
    return mark;
  }
  return null;
}

/** What follows could only follow a mark: nothing, another mark, a mark the engine wrote, or a
 *  new sentence (a capital, but not "I", which is capital anywhere). */
function ending(tokens: Token[], next: number, engineAfter: string): boolean {
  if (next >= tokens.length) return true;
  if (engineAfter !== "") return true;
  if (match(tokens, next)) return true;
  const word = (tokens[next] as Token).word;
  return isUpper(word[0]) && word !== "I" && !word.startsWith("I'");
}

/** [first] and [second] are the two words of one spoken mark ("question" and "mark"). */
export function splitsMark(first: string, second: string): boolean {
  const a = token(first);
  if (a.after !== "") return false;
  const b = token(second).bare;
  return MARKS.some((m) => m.words.length === 2 && m.words[0] === a.bare && m.words[1] === b);
}

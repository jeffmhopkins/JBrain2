// A big paste can ride as a text file instead of filling the composer (owner, 2026-12-30): the
// box asks, the owner can still keep it as typed text. Text attachments already reach the model
// in every mode, so the file is just a .txt staged like one picked with the paperclip.

/** Past this many characters, or lines, a paste asks first. About a screenful on a phone:
 * a few sentences never ask, a pasted log or list does. */
export const LARGE_PASTE_CHARS = 2000;
export const LARGE_PASTE_LINES = 30;

export function lineCount(text: string): number {
  return text === "" ? 0 : text.split(/\r\n|\r|\n/).length;
}

export function isLargePaste(text: string): boolean {
  return text.length >= LARGE_PASTE_CHARS || lineCount(text) >= LARGE_PASTE_LINES;
}

/** "Pasted text.txt", then "Pasted text 2.txt" and on, so two pastes in one message are told
 * apart in the chips and by jerv. */
export function pastedFileName(taken: readonly string[]): string {
  const names = new Set(taken);
  if (!names.has("Pasted text.txt")) return "Pasted text.txt";
  let n = 2;
  while (names.has(`Pasted text ${n}.txt`)) n += 1;
  return `Pasted text ${n}.txt`;
}

export function pastedFile(text: string, taken: readonly string[]): File {
  return new File([text], pastedFileName(taken), { type: "text/plain" });
}

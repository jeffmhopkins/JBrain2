// How a chat's song card opens the song's full page on the Music screen (owner, 2026-12-19:
// "I shouldn't have to add and view in library to be able to get that page"). The card
// renders deep in a chat transcript, far from the shell that owns the cards, so the shell
// registers how to get there: the map card's shape (minecraftMapNav.ts).

let opener: ((musicId: string) => void) | null = null;

/** The shell registers how to open a song's page; null when it unmounts. */
export function setSongOpener(fn: ((musicId: string) => void) | null): void {
  opener = fn;
}

/** Open the song's page, or false when nothing is registered to open it. */
export function openSongPage(musicId: string): boolean {
  if (!opener) return false;
  opener(musicId);
  return true;
}

/** Whether anything can open a song's page here: a surface with no Music screen (a guest's
 * app) shows no button that would do nothing. */
export function canOpenSongPage(): boolean {
  return opener !== null;
}

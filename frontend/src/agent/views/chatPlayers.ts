// Every chat card that plays sound (a music track, a narration line) claims the one shared
// player slot as it starts, pausing whichever other card was playing, so two never play over
// each other whatever their kind.

const playing = new Set<HTMLMediaElement>();

export function claimPlayer(el: HTMLMediaElement): void {
  for (const other of playing) if (other !== el) other.pause();
  playing.add(el);
}

export function releasePlayer(el: HTMLMediaElement): void {
  playing.delete(el);
}

// Every api request in flight, numbered by when it started, so a surface that just opened can
// hold its first paint until the reads its rows started have answered (components/Settle.tsx).
// Its own module, not client.ts, so a test that mocks the client still gets a working Settle.

let seq = 0;
const inflight = new Map<number, Promise<unknown>>();

/** Count a request as in flight until it settles; hands the same promise back. */
export function track<T>(pending: Promise<T>): Promise<T> {
  const n = seq++;
  inflight.set(n, pending);
  const done = () => inflight.delete(n);
  pending.then(done, done);
  return pending;
}

/** The number the next request will carry: a surface notes it as it opens. */
export function nextRequestSeq(): number {
  return seq;
}

/** The requests started at or after `since` that are still in flight. */
export function requestsInFlightSince(since: number): Promise<unknown>[] {
  const out: Promise<unknown>[] = [];
  for (const [n, p] of inflight) if (n >= since) out.push(p);
  return out;
}

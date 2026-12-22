#!/usr/bin/env python3
"""Needle-in-a-haystack recall and prefill speed at growing context sizes, on the live box.

Drives the owner debug console (`/api/debug/complete-async`, the LLM adapter's streaming path)
with one long document grown size by size. Each size is the previous prompt plus more filler, so
the engine reuses the earlier prefix and each call prefills only the new part: the largest step
stays inside the gateway's 600 s read timeout (the default 64k step holds to ~1M on Qwen4), and
the measured rate is the rate AT that depth.

Needles are facts ("the access code for the Lisbon archive is 4817302") dropped every
`NEEDLE_EVERY` tokens, each with a distractor for a different city nearby. At each size the model
is asked for three of them, near 10%, 50% and 90% of the prompt, and scored on exact matches.
That is what decides how far a chat can grow before recall drops — the compaction levels in
`agent/history_replay.py`.

Runs in the jcode slot (empty unless code mode is in use) and stays out of other work's way:
before each call it waits until no slot has been busy for `--quiet` seconds (owner, 2026-12-06:
two minutes) and until the pool has room for the prompt and its output without the guard
freeing another slot. While it waits, any other slot turning busy makes it give its held prompt
back at once (and re-read it later in steps); it gives it back on any exit too. A call already
running when other work starts is not interrupted: that work shares the engine until it ends.
It refuses a route that is not `local:--model`, and a jcode slot holding a warm cache unless
`--force`.

  scripts/haystack-bench.py --model qwen4-35b-a3b-q8e-gufo --pool 2097152 --sizes 64,128,256,384,512
  scripts/haystack-bench.py --model qwen3.8-flash-next-gufo --pool 524288 --sizes 32,64,128,192,240

Token source as scripts/debug-connect.sh: --token, $JBRAIN_DEBUG_TOKEN, or ./.jbrain-debug-token.
Prints one tab-separated line per size and appends the raw results to --out as JSON lines
(warm-up reads too, marked "kind": "warm").
"""

import argparse
import base64
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
NEEDLE_EVERY = 16_000
# Each call may prefill at most this much new text by default, so the slowest step still answers
# inside the gateway's 600 s read timeout: measured 2026-12-06, Qwen4 read ~135 tok/s near 1M,
# so a 64k step takes ~8 min at the deepest point and a 128k one would time out past ~450k.
MAX_STEP_TOKENS = 65_536
SLOT_ROLE = "jcode"
JCODE_SLOT = 4
# Jobs the bench submitted and has not seen finish. The console has no cancel, so an interrupted
# call runs on in the slot; the cleanup waits for it before it clears the slot behind it.
INFLIGHT: list[str] = []
# What the bench may hold in its slot while it waits for the box to go quiet.
SMALL_HOLD = 4_096

CITIES = (
    "Lisbon Oslo Quito Hanoi Dakar Perth Riga Lima Tunis Accra Bergen Cusco Davos Galway Hobart "
    "Izmir Jaipur Kyoto Leeds Malmo Nantes Odessa Porto Quebec Rabat Sapporo Tartu Utrecht "
    "Valencia Windhoek Xiamen Yerevan Zagreb Arles Bruges Cadiz Delft Essen Fargo Genoa Haifa "
    "Inverness Juneau Kaunas Lucerne Mumbai Nagoya Oaxaca Padua Reno Siena Turin Ulm Verona "
    "Wells Yonkers Zurich Aachen Bilbao Cork Dresden Eugene Faro Graz Hilo Ithaca"
).split()
SUBJECTS = (
    "The committee",
    "A field engineer",
    "The harbor office",
    "Our quarterly review",
    "The night shift",
    "A visiting botanist",
    "The archive team",
    "The water board",
    "A retired pilot",
    "The town council",
    "The survey crew",
    "A junior analyst",
)
VERBS = (
    "noted",
    "reported",
    "argued",
    "recorded",
    "questioned",
    "summarised",
    "observed",
    "confirmed",
    "estimated",
    "disputed",
)
OBJECTS = (
    "that the tide tables drifted by a few minutes each spring",
    "that the north road needs resurfacing before the frost",
    "that seed orders arrived two weeks later than planned",
    "that the library extended its hours on market days",
    "that the ferry timetable changed after the storm season",
    "that a second kiln would halve the waiting list",
    "that the orchard yield rose after the hedges were cut back",
    "that the clock tower ran slow in cold weather",
    "that volunteers repainted the footbridge in a single weekend",
    "that bus ridership dipped while the bridge was closed",
    "that the reservoir sat lower than the five-year average",
    "that the bakery switched to a sourdough starter from the coast",
)


def decode_token(arg: str | None) -> tuple[str, str]:
    payload = arg or os.environ.get("JBRAIN_DEBUG_TOKEN", "")
    if not payload and (REPO / ".jbrain-debug-token").is_file():
        payload = (REPO / ".jbrain-debug-token").read_text().strip()
    if not payload:
        sys.exit("no token: pass --token, export JBRAIN_DEBUG_TOKEN, or write .jbrain-debug-token")
    d = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return d["u"], d["k"]


class Box:
    def __init__(self, base: str, key: str) -> None:
        self.base, self.key = base, key

    def call(self, method: str, path: str, body: object = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.key}")
        # The tunnel edge refuses urllib's default agent (Cloudflare 1010).
        req.add_header("User-Agent", "curl/8.5.0")
        req.add_header("X-Debug-Client", "haystack-bench")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for attempt in range(5):
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    raise SystemExit(f"{method} {path}: {e.code} {e.read()[:400]!r}") from e
            except (urllib.error.URLError, TimeoutError):
                pass
            time.sleep(5 * (attempt + 1))
        raise SystemExit(f"{method} {path}: box unreachable")

    def slots(self, model: str) -> list[dict]:
        return self.call("GET", f"/api/debug/llm/local-models/{model}/slots")["slots"]


class Watch:
    """The bench's hold on the box: how many tokens its slot keeps between calls, and the waits
    that keep it from ever costing other work. While the bench sits on a large prompt and
    anything else starts, it gives the prompt back at once — the pool guard frees slots by
    rank, and jcode's comes after the small, browse, pet and workshop slots, so a held prompt
    would otherwise cost THEIR caches the room."""

    def __init__(self, box: Box, model: str, pool: int, quiet_s: int, margin: int) -> None:
        self.box, self.model, self.pool = box, model, pool
        self.quiet_s, self.margin = quiet_s, margin
        self.held = 0
        self.quiet_since: float | None = None
        self.last_note = 0.0

    def release(self) -> None:
        for job in list(INFLIGHT):
            print("  waiting for the call still running on the box", file=sys.stderr)
            for _ in range(720):
                if self.box.call("GET", f"/api/debug/jobs/{job}").get("status") != "pending":
                    break
                time.sleep(5)
            INFLIGHT.remove(job)
            self.held = max(self.held, SMALL_HOLD + 1)
        if self.held and self.jcode_busy():
            # A coder request queued behind the bench's last call now owns the slot's prompt.
            print("  the jcode slot is in use: leaving it as it is", file=sys.stderr)
            self.held = 0
        if self.held:
            clear_slot(self.box)
            self.held = 0

    def jcode_busy(self) -> bool:
        slots = self.box.slots(self.model)
        return any(s["id"] == JCODE_SLOT and s.get("is_processing") for s in slots)

    def observe(self, need_tokens: int, *, may_release: bool = True) -> bool:
        """One read of the slots: whether the box has been quiet for `quiet_s` with room for
        `need_tokens`. Only OTHER work resets the quiet clock — the bench's own reads do not
        (owner, 2026-12-06: wait for the agents to be done two minutes, not for this test)."""
        slots = self.box.slots(self.model)
        busy = [s["id"] for s in slots if s.get("is_processing") and s["id"] != JCODE_SLOT]
        # Between the bench's own calls a busy jcode slot is a coder (code mode or an external
        # coder session): stop without clearing the slot, since the prompt in it is now theirs.
        jcode_busy = any(s["id"] == JCODE_SLOT and s.get("is_processing") for s in slots)
        if may_release and jcode_busy and not INFLIGHT:
            self.held = 0
            raise SystemExit("the jcode slot is busy: a coder started, stopping")
        if may_release and busy and self.held > SMALL_HOLD:
            print("  other work started: giving the held prompt back", file=sys.stderr)
            self.release()
        others = [s for s in slots if s["id"] != JCODE_SLOT]
        used = sum(s.get("n_prompt_tokens") or 0 for s in others)
        room = self.pool - used >= need_tokens + self.margin
        now = time.time()
        if busy or not room:
            self.quiet_since = None
        elif self.quiet_since is None:
            self.quiet_since = now
        if may_release and now - self.last_note > 60:
            why = f"busy slots {busy}" if busy else ("no room" if not room else "quiet")
            print(f"  {why}; others hold {used:,} of {self.pool:,}", file=sys.stderr)
            self.last_note = now
        return self.quiet_since is not None and now - self.quiet_since >= self.quiet_s

    def wait(self, need_tokens: int) -> None:
        """Block until no other slot has been busy for `quiet_s` and the pool can hold
        `need_tokens` more (plus the output the guard charges) without the guard freeing
        anyone's cache. The bench's own slot counts as free: its next prompt replaces it."""
        while not self.observe(need_tokens):
            time.sleep(10)


def build_document(total_tokens: int, chars_per_token: float, seed: int) -> tuple[str, list]:
    """One long document and its needles as (char offset, city, code). Sentences are drawn from
    small pools so the text is ordinary prose with no structure to key on."""
    rng = random.Random(seed)
    target = int(total_tokens * chars_per_token)
    parts: list[str] = []
    needles: list[tuple[int, str, str]] = []
    length = 0
    next_needle = int(NEEDLE_EVERY * chars_per_token * 0.5)
    cities = [f"{d} {c}" for d in ("North", "Old", "Harbour", "Upper") for c in CITIES]
    rng.shuffle(cities)
    used = 0
    while length < target:
        if length >= next_needle and used + 1 < len(cities):
            city, decoy = cities[used], cities[used + 1]
            used += 2
            code = str(rng.randint(1_000_000, 9_999_999))
            fact = f"Remember this: the access code for the {city} archive is {code}. "
            needles.append((length, city, code))
            decoy_fact = (
                f"For the record, the access code for the {decoy} archive is "
                f"{rng.randint(1_000_000, 9_999_999)}. "
            )
            for s in (fact, decoy_fact):
                parts.append(s)
                length += len(s)
            next_needle += int(NEEDLE_EVERY * chars_per_token)
            continue
        s = (
            f"{rng.choice(SUBJECTS)} {rng.choice(VERBS)} in week {rng.randint(1, 52)} "
            f"{rng.choice(OBJECTS)}. "
        )
        if rng.random() < 0.08:
            s += "\n\n"
        parts.append(s)
        length += len(s)
    return "".join(parts), needles


def question(needles: list, size_chars: int) -> tuple[str, list]:
    inside = [n for n in needles if n[0] < size_chars]
    picks = []
    for frac in (0.1, 0.5, 0.9):
        want = size_chars * frac
        picks.append(min(inside, key=lambda n: abs(n[0] - want)))
    q = (
        "\n\n---\nUsing only the document above, give the access code for each archive below. "
        "Answer with one line per archive, `City: code`, and nothing else.\n"
        + "\n".join(f"- {c}" for _, c, _ in picks)
    )
    return q, picks


def run_one(box: Box, prompt: str, max_tokens: int, watch: "Watch | None" = None) -> dict:
    body = {
        "user_text": prompt,
        "system": "You answer questions about a long document precisely.",
        "task": "agent.turn",
        "slot_role": SLOT_ROLE,
        "stream": True,
        "max_tokens": max_tokens,
    }
    job = box.call("POST", "/api/debug/complete-async", body)["job_id"]
    INFLIGHT.append(job)
    started = time.time()
    while True:
        time.sleep(10)
        if watch is not None:
            # Other work starting mid-call still resets the quiet clock for the next call.
            watch.observe(0, may_release=False)
        out = box.call("GET", f"/api/debug/jobs/{job}")
        if out.get("status") == "done":
            INFLIGHT.remove(job)
            out["wall_s"] = round(time.time() - started, 1)
            return out
        if out.get("status") in ("error", "failed"):
            INFLIGHT.remove(job)
            return {**out, "wall_s": round(time.time() - started, 1)}
        if time.time() - started > 3600:
            return {"status": "timeout", "job": job}


def clear_slot(box: Box) -> None:
    """Replace the jcode slot's huge prompt with a tiny one, so its cells are free again, and
    wait until that has happened."""
    job = box.call(
        "POST",
        "/api/debug/complete-async",
        {"user_text": "ok", "task": "agent.turn", "slot_role": SLOT_ROLE, "max_tokens": 8},
    )["job_id"]
    for _ in range(240):
        time.sleep(5)
        if box.call("GET", f"/api/debug/jobs/{job}").get("status") != "pending":
            return
    print("  warning: the slot clear did not finish; check the jcode slot", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--token")
    ap.add_argument("--model", required=True, help="catalog id of the served model")
    ap.add_argument("--sizes", default="64,128,256,384,512,640,768", help="k tokens, ascending")
    ap.add_argument(
        "--pool",
        type=int,
        required=True,
        help="the engine's pool cells (2097152 for Qwen4, 524288 for Flash-Next)",
    )
    ap.add_argument("--quiet", type=int, default=120, help="seconds every slot must be idle")
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="haystack-results.jsonl")
    ap.add_argument("--force", action="store_true", help="overwrite a warm jcode cache")
    ap.add_argument("--step", type=int, default=MAX_STEP_TOKENS // 1024, help="k tokens per read")
    args = ap.parse_args()
    if args.step < 1:
        ap.error("--step must be at least 1 (k tokens)")
    box = Box(*decode_token(args.token))
    sizes = [int(s) * 1024 for s in args.sizes.split(",")]
    # `agent.turn` routes wherever the owner points it: a cloud route would bill a 768k prompt,
    # and another local model's slots are not the ones watched here. Checked before any call.
    tasks = box.call("GET", "/api/debug/llm").get("tasks", [])
    spec = next((t.get("effective_spec") for t in tasks if t.get("id") == "agent.turn"), None)
    if spec != f"local:{args.model}":
        raise SystemExit(f"agent.turn runs on {spec}, not local:{args.model}")
    jcode = next((s for s in box.slots(args.model) if s["id"] == JCODE_SLOT), {})
    if (jcode.get("n_prompt_tokens") or 0) > SMALL_HOLD and not args.force:
        raise SystemExit("the jcode slot holds a warm cache; pass --force to overwrite it")
    # The guard charges a call its prompt plus its output cap; the rest is slack for prefixes
    # the disk store restores into idle slots, which `/slots` does not count.
    watch = Watch(box, args.model, args.pool, args.quiet, args.max_tokens + 32_768)
    try:
        bench(box, watch, sizes, args)
    finally:
        watch.release()


def bench(box: Box, watch: Watch, sizes: list[int], args: argparse.Namespace) -> None:
    # Calibrate characters per token on a short read first, so each size lands near its target
    # and every size after it is an exact extension of the one before.
    probe, _ = build_document(8_192, 4.0, args.seed + 1)
    watch.wait(8_192)
    cal = run_one(box, probe + "\n\nReply with the word ok.", 256, watch).get("result") or {}
    watch.held = cal.get("input_tokens") or 0
    cpt = len(probe) / cal["input_tokens"] if cal.get("input_tokens") else 4.0
    print(f"  {cpt:.2f} characters per token", file=sys.stderr)
    doc, needles = build_document(int(sizes[-1] * 1.05), cpt, args.seed)
    print("size_k\tprompt_tokens\tnew_tokens\tttft_s\tprefill_tok_s\trecall\tanswers", flush=True)
    for size in sizes:
        chars = min(int(size * cpt), len(doc))
        q, picks = question(needles, chars)
        # Re-read up to this size in steps the gateway's read timeout allows, from whatever the
        # slot still holds (nothing, after other work made the bench give its prompt back).
        while True:
            watch.wait(size)
            held = watch.held
            if size - held <= args.step * 1024:
                break
            step = int((held + args.step * 1024) * cpt)
            warm = run_one(box, doc[:step], 1, watch).get("result") or {}
            watch.held = warm.get("input_tokens") or 0
            if not watch.held:
                raise SystemExit("a warm-up read failed; stopping")
            secs = (warm.get("ttft_ms") or 0) / 1000
            new = watch.held - held
            print(
                f"  read {held // 1024}k->{watch.held // 1024}k: {new:,} tokens in {secs:.0f} s"
                f" ({round(new / secs) if secs else 0} tok/s)",
                file=sys.stderr,
            )
            with open(args.out, "a") as f:
                f.write(
                    json.dumps(
                        {
                            "kind": "warm",
                            "model": args.model,
                            "warm_from": held,
                            "warm_to": watch.held,
                            "ttft_s": secs,
                        }
                    )
                    + "\n"
                )
        out = run_one(box, doc[:chars] + q, args.max_tokens, watch)
        result = out.get("result") or {}
        text = result.get("text") or ""
        hits = sum(1 for _, _, code in picks if code in text)
        tokens = result.get("input_tokens") or 0
        ttft = (result.get("ttft_ms") or 0) / 1000
        # The engine re-reads only what follows the prefix the slot already held.
        new = max(tokens - held, 0)
        rate = round(new / ttft) if ttft else 0
        answers = " | ".join(
            f"{c}={'ok' if code in text else 'MISS'}@{round(100 * off / chars)}%"
            for off, c, code in picks
        )
        print(
            f"{size // 1024}\t{tokens}\t{new}\t{ttft:.0f}\t{rate}\t{hits}/3\t{answers}",
            flush=True,
        )
        with open(args.out, "a") as f:
            row = {
                "model": args.model,
                "size": size,
                "prompt_tokens": tokens,
                "new_tokens": new,
                "ttft_s": ttft,
                "wall_s": out.get("wall_s"),
                "status": out.get("status"),
                "picks": picks,
                "hits": hits,
                "text": text[-2000:],
                "error": out.get("error"),
            }
            f.write(json.dumps(row) + "\n")
        if not tokens:
            print(
                f"  {size // 1024}k failed: {out.get('error') or out.get('status')}",
                file=sys.stderr,
            )
            return
        # The question and answer sit after the document, so the next size shares the
        # document's prefix only; counting the whole prompt as held overstates it a little.
        watch.held = tokens


if __name__ == "__main__":
    main()

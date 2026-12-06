#!/usr/bin/env python3
"""Needle-in-a-haystack recall and prefill speed at growing context sizes, on the live box.

Drives the owner debug console (`/api/debug/complete-async`, the LLM adapter's streaming path)
with one long document grown size by size. Each size is the previous prompt plus more filler, so
the engine reuses the earlier prefix and each call prefills only the new part: the largest step
stays inside the gateway's 600 s read timeout, and the measured rate is the rate AT that depth.

Needles are facts ("the access code for the Lisbon archive is 4817302") dropped every
`NEEDLE_EVERY` tokens, each with a distractor for a different city nearby. At each size the model
is asked for three of them, near 10%, 50% and 90% of the prompt, and scored on exact matches.
That is what decides how far a chat can grow before recall drops — the compaction levels in
`agent/history_replay.py`.

Runs in the jcode slot (empty unless code mode is in use) and never disturbs other work: before
each call it waits until no slot has been busy for `--quiet` seconds (owner, 2026-12-06: two
minutes) and until the pool has room for the prompt without evicting another slot. Afterwards it
replaces the slot's huge prompt with a tiny one, so the pool guard never has to free someone
else's cache to make room.

  scripts/haystack-bench.py --model qwen4-35b-a3b-q8e --sizes 64,128,256,384,512,640,768
  scripts/haystack-bench.py --model qwen3.8-flash-next --sizes 32,64,128,192,240

Token source as scripts/debug-connect.sh: --token, $JBRAIN_DEBUG_TOKEN, or ./.jbrain-debug-token.
Prints one tab-separated line per size and appends the raw results to --out as JSON lines.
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
# Each call may prefill at most this much new text, so the slowest step still answers inside the
# gateway's read timeout (600 s at ~400 tok/s deep in a 1M prompt).
MAX_STEP_TOKENS = 131_072
SLOT_ROLE = "jcode"
JCODE_SLOT = 4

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
    "The harbour office",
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


def wait_for_quiet(box: Box, model: str, need_tokens: int, pool: int, quiet_s: int) -> None:
    """Block until no slot has been busy for `quiet_s` and the pool can hold `need_tokens` more
    without the guard freeing anyone's cache. Our own slot's tokens count as free: our prompt
    replaces them."""
    quiet_since: float | None = None
    last_note = 0.0
    while True:
        slots = box.slots(model)
        busy = [s["id"] for s in slots if s.get("is_processing")]
        used = sum(s.get("n_prompt_tokens") or 0 for s in slots if s["id"] != JCODE_SLOT)
        if any(s["id"] == JCODE_SLOT and s.get("is_processing") for s in slots):
            sys.exit("the jcode slot is busy: code mode is running, so this bench must not use it")
        room = pool - used >= need_tokens + 8_192
        now = time.time()
        if busy or not room:
            quiet_since = None
        elif quiet_since is None:
            quiet_since = now
        if quiet_since is not None and now - quiet_since >= quiet_s:
            return
        if now - last_note > 60:
            why = f"busy slots {busy}" if busy else ("no room" if not room else "quiet so far")
            print(f"  waiting: {why}; pool in use {used:,} of {pool:,}", file=sys.stderr)
            last_note = now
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


def run_one(box: Box, prompt: str, max_tokens: int) -> dict:
    body = {
        "user_text": prompt,
        "system": "You answer questions about a long document precisely.",
        "task": "agent.turn",
        "slot_role": SLOT_ROLE,
        "stream": True,
        "max_tokens": max_tokens,
    }
    job = box.call("POST", "/api/debug/complete-async", body)["job_id"]
    started = time.time()
    while True:
        time.sleep(10)
        out = box.call("GET", f"/api/debug/jobs/{job}")
        if out.get("status") == "done":
            out["wall_s"] = round(time.time() - started, 1)
            return out
        if out.get("status") in ("error", "failed"):
            return {**out, "wall_s": round(time.time() - started, 1)}
        if time.time() - started > 3600:
            return {"status": "timeout", "job": job}


def clear_slot(box: Box) -> None:
    """Replace the jcode slot's huge prompt with a tiny one, so its cells are free again and
    the pool guard never evicts another slot to make room for a test leftover."""
    box.call(
        "POST",
        "/api/debug/complete-async",
        {"user_text": "ok", "task": "agent.turn", "slot_role": SLOT_ROLE, "max_tokens": 8},
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--token")
    ap.add_argument("--model", required=True, help="catalog id of the served model")
    ap.add_argument("--sizes", default="64,128,256,384,512,640,768", help="k tokens, ascending")
    ap.add_argument("--pool", type=int, default=2_097_152, help="the engine's pool cells")
    ap.add_argument("--quiet", type=int, default=120, help="seconds every slot must be idle")
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="haystack-results.jsonl")
    args = ap.parse_args()
    box = Box(*decode_token(args.token))
    sizes = [int(s) * 1024 for s in args.sizes.split(",")]

    # Calibrate characters per token on a short read first, so each size lands near its target
    # and every size after it is an exact extension of the one before.
    probe, _ = build_document(8_192, 4.0, args.seed + 1)
    wait_for_quiet(box, args.model, 8_192, args.pool, args.quiet)
    cal = (run_one(box, probe + "\n\nReply with the word ok.", 256).get("result") or {})
    cpt = len(probe) / cal["input_tokens"] if cal.get("input_tokens") else 4.0
    print(f"  {cpt:.2f} characters per token", file=sys.stderr)
    doc, needles = build_document(int(sizes[-1] * 1.05), cpt, args.seed)
    print("size_k\tprompt_tokens\tnew_tokens\tttft_s\tprefill_tok_s\trecall\tanswers", flush=True)
    prev_tokens = 0
    for size in sizes:
        if size - prev_tokens > MAX_STEP_TOKENS:
            print(f"  note: the step to {size // 1024}k prefills {size - prev_tokens:,} new "
                  "tokens; it may outlast the gateway's read timeout", file=sys.stderr)
        chars = min(int(size * cpt), len(doc))
        q, picks = question(needles, chars)
        wait_for_quiet(box, args.model, size, args.pool, args.quiet)
        out = run_one(box, doc[:chars] + q, args.max_tokens)
        result = out.get("result") or {}
        text = result.get("text") or ""
        hits = sum(1 for _, _, code in picks if code in text)
        tokens = result.get("input_tokens") or 0
        ttft = (result.get("ttft_ms") or 0) / 1000
        # The engine re-reads only what follows the last prompt's shared prefix.
        new = max(tokens - prev_tokens, 0)
        rate = round(new / ttft) if ttft else 0
        answers = " | ".join(
            f"{c}={'ok' if code in text else 'MISS'}@{round(100 * off / chars)}%"
            for off, c, code in picks
        )
        print(f"{size // 1024}\t{tokens}\t{new}\t{ttft:.0f}\t{rate}\t{hits}/3\t{answers}",
              flush=True)
        with open(args.out, "a") as f:
            row = {
                "model": args.model, "size": size, "prompt_tokens": tokens, "new_tokens": new,
                "ttft_s": ttft, "wall_s": out.get("wall_s"), "status": out.get("status"),
                "picks": picks, "hits": hits, "text": text[-2000:], "error": out.get("error"),
            }
            f.write(json.dumps(row) + "\n")
        if not tokens:
            print(f"  {size // 1024}k failed: {out.get('error') or out.get('status')}",
                  file=sys.stderr)
            break
        prev_tokens = tokens
    clear_slot(box)


if __name__ == "__main__":
    main()

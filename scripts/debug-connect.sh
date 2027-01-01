#!/usr/bin/env bash
# Drive a RUNNING JBrain box's owner debug console from a Claude session using a
# capability token the owner minted in the PWA (Server settings → Access → Debug access for Claude).
# Decodes the host+key payload and calls /api/debug/* so you don't hand-build
# curl. See docs/runbooks/DEBUG_ACCESS_SESSION_GUIDE.md for the full workflow.
#
# Token source (first found wins):
#   --token <payload>          a one-off, highest priority
#   $JBRAIN_DEBUG_TOKEN        an exported payload
#   ./.jbrain-debug-token      a gitignored file at the repo root (recommended)
#
#   scripts/debug-connect.sh whoami
#   scripts/debug-connect.sh version                   # git rev the running server was built from
#   scripts/debug-connect.sh panel-settings            # the panel's knobs; no args prints them
#   scripts/debug-connect.sh panel-settings --debug-overlay on   # draw the mic meter
#   scripts/debug-connect.sh version-history           # timeline of deployed versions
#   scripts/debug-connect.sh complete --strength high --system "Be terse" "ping"
#   echo "long prompt..." | scripts/debug-connect.sh complete --task agent.turn
#   scripts/debug-connect.sh complete --stream --task agent.turn "hi"  # + ttft_ms & frames
#   scripts/debug-connect.sh vision <attachment_id> --task vision.caption --system "..."
#   scripts/debug-connect.sh video <attachment_id> [--mode native|frames] [--question Q] [--max-tokens N] [--spec P:M]
#     (NATIVE_VIDEO_PLAN V0's instrument: one on-box clip sent natively to the routed
#      `video.summarize` model — first 60 s, Motion-JPEG at the engine's --video-fps — or
#      through the frame pipeline. Reports prompt_tokens, payload_bytes, transcode_ms and
#      elapsed_ms beside the answer. --spec local:qwen4-35b-a3b-v35-gufo targets one model for
#      this call only (native mode), without re-routing video.summarize. Runs as a job and
#      polls, since a minute of video outlasts the tunnel's ~100 s edge limit.)
#   scripts/debug-connect.sh sql "select code, name from app.domains"
#   scripts/debug-connect.sh fetch https://example.com/walled --find "keyword"
#   scripts/debug-connect.sh solve https://www.reuters.com/... # force ONLY the byparr solver tier
#   scripts/debug-connect.sh tavily https://example.com/walled # force ONLY the hosted Tavily tier
#   scripts/debug-connect.sh browse "On epictheatres.com pick Titusville; list today's showtimes" \
#       [--start-url https://www.epictheatres.com/] [--max-steps 20] [--spec local:MODEL]
#       [--budget N] [--no-wait]
#     (One goal through jerv's browse sub-agent — the fenced browser, the action gate, the same
#      loop jerv runs. Prints the step trace (action, snapshot tokens, model/browser ms), the
#      answer, whether its evidence was found on the final page, and the final URL. A job it
#      polls, since a run outlasts the tunnel's ~100 s. --spec runs it on one model for the
#      bake-off without re-routing the box. Also the on-box fence test: a goal that names
#      http://169.254.169.254/ or http://db:5432/ must come back refused or "access denied".
#      --budget caps each step's thinking. scripts/browse-bench.sh runs the six-task
#      benchmark through this.)
#   scripts/debug-connect.sh agent-turn "Compare these three plans in a table" [--image tree.jpg]
#       [--session ID] [--title T] [--model M] [--effort E] [--no-wait]
#     (One Jerv chat turn as the owner, through the PWA's own /chat: a new chat in the owner's
#      list unless --session continues one. Prints the answer and the tools it called; read
#      the rounds from app.agent_turns with sql.)
#   scripts/debug-connect.sh logs api --tail 100
#   scripts/debug-connect.sh external-calls --hours 720 --service tavily   # outside API use, kept 62 days
#   scripts/debug-connect.sh growbot-calls --minutes 30 --kind llm --full   # the creature's turns
#   scripts/debug-connect.sh growbot-latency --minutes 120   # where a creature turn's time went
#   scripts/debug-connect.sh growbot-brainlog --hours 3   # the brain log zip, saved here
#   scripts/debug-connect.sh host                      # host RAM + per-container + per-process RSS
#   scripts/debug-connect.sh gpu                       # GPU-sharing health: kernel/MES rows, KFD evictions
#   scripts/debug-connect.sh beside-gufo [N|off]       # let renders run beside a loaded Gufo for N minutes
#   scripts/debug-connect.sh disk [--refresh]          # where the disk went: fs, docker df, project dirs
#     (Images/containers/volumes/build cache with reclaimable bytes, and du of PROJECT_DIR one
#      level deeper under local-models, comfyui-models, backups. Cached ~60 s
#      on the supervisor; --refresh rebuilds. A cold build can outlast the tunnel's ~100 s
#      edge limit — it still finishes and caches, so rerun WITHOUT --refresh a minute later.
#      A du that hits its 140 s cap is PARTIAL (said in `errors`); a retry hits the same cap.
#      `host_dirs` sizes /home /root /var /tmp /opt /srv /usr /snap the same way, top 60 each.)
#   scripts/debug-connect.sh disk-clean [--apply] [build_cache unused_images orphan_volumes]
#     (Frees what `disk` reports as reclaimable. A DRY RUN unless --apply: it prints what each
#      action WOULD free. No actions = all three. unused_images never touches a compose/stack
#      image; orphan_volumes only removes allowlisted, unreferenced volumes (jbrain_llm_kv).)
#   scripts/debug-connect.sh gateway-logs --tail 200   # model engine's own slot lifecycle
#   scripts/debug-connect.sh upstream-logs --tail 400  # the engine's OWN log
#   scripts/debug-connect.sh drop-cache [ids]          # reclaim stale weights page cache
#   scripts/debug-connect.sh image                     # image gen: installed, reachable, room
#   scripts/debug-connect.sh image-service start|stop  # the comfyui service
#   scripts/debug-connect.sh image-provision [status]  # download the image model, start comfyui
#   scripts/debug-connect.sh image-probe [--resolution tiny|small|medium|large] [--aspect A] [--model ID] "prompt"
#   scripts/debug-connect.sh edit-probe --out out.png "prompt" first.png [ref.png [ref.png]]
#     (One real render beside whatever is loaded, nothing stored; prints its memory cost.)
#   scripts/debug-connect.sh puppet-draw [--model ID] [--seed N] [--out p.svg] "words"
#     (One puppet drawn on a chosen local model the way the Puppets screen does, nothing
#      saved; prints the time, the name and voice, the model's thinking, and with --out writes
#      the rig fenced for a page. A job it polls, since a drawing takes minutes.)
#   scripts/debug-connect.sh engine [next|current]     # what serves; a name switches the Gufo build
#   scripts/debug-connect.sh props <model_id>          # engine's own build / n_ctx / total_slots
#   scripts/debug-connect.sh slots <model_id>          # per-slot state; is speculation drafting?
#   scripts/debug-connect.sh spec-metrics <model_id>   # tokens/step + PROMPT-CACHE reuse
#     (`serving-metrics` is the same route. `prompt_tokens_cached_total` is the authoritative
#      reuse signal — /slots' n_prompt_tokens_cache is zeroed on release and reads 0 after any
#      completed request. Both are lifetime totals: delta them around one request.)
#   scripts/debug-connect.sh extra-args <id> --swa-full  # try launch flags live; no args clears
#   scripts/debug-connect.sh ctx <id> 65536            # the served -c
#   scripts/debug-connect.sh prime <id>                # real jerv prime, returns elapsed_ms
#   scripts/debug-connect.sh metrics                   # host telemetry: GPU busy %, power, load
#   scripts/debug-connect.sh llm                       # show live routing
#   scripts/debug-connect.sh llm-set agent.turn gpt-oss-120b high  # bare id, no 'local:'
#   scripts/debug-connect.sh load gpt-oss-120b
#   scripts/debug-connect.sh task-stop <task_id>       # stop a running task (the Tasks card Stop button)
#   scripts/debug-connect.sh replay --body-file sitting.json  # multi-turn replay
#   scripts/debug-connect.sh sweep 144 148 --seconds 300 --channel-khz 15
#     (TAKES A GENERAL RADIO, so on a two-dongle box it runs while APRS logs on the
#      dedicated one; the 409 names the radio when there is no free one. Writes the
#      waterfall PNG and, with --csv, rtl_power's raw numbers next to it; --out picks where.
#      --channel-khz is how wide a signal is HERE — 15 on 2m, 25 on 70cm/airband/marine,
#      200 on FM broadcast, thousands on a cellular carrier. Off the narrowband bands
#      it is not optional: it sizes the neighborhood `steady` judges a bin against.)
#   scripts/debug-connect.sh soapy-probe [--serial S] [--mhz 10.0] [--rate 256000] [--bins 1024]
#     (F0 of SDR_IQ_SPECTRUM_PLAN: does this radio really behave the way the I/Q spectrum
#      engine assumes? Returns a VERDICT — `ok`, a one-line summary, and `findings` naming
#      any claim that did not hold: does `serial=` open the radio it names, does
#      `direct_samp=2` take, do frequency AND rate change on a LIVE stream with no rebuild,
#      is SOAPY_SDR_OVERFLOW really reported under induced backpressure, does the achieved
#      rate match the requested one, and — the one nothing else can answer — did `bufflen`
#      actually take, measured as a callback period. Also captures one frame through the
#      real FFT — the strongest bin EXCLUDING the center one, since a peak there is the
#      receiver's own DC offset — so the 10 MHz default is a WWV check. The ADC path
#      below 24 MHz IS alive: an early single-frame reading called it `dead` at 5, 7.15
#      and 10 MHz and that verdict was WRONG — the direct-sampling branch needs a moment
#      after it is switched, and the probe now reads ten frames and judges the last
#      (SDR_IQ_SPECTRUM_PLAN F0). MEASURED 2026-09-07 at 7.15 MHz: floor -47.4 dBFS,
#      `dead: false`. What is still unproven is RECEPTION — on a short indoor whip, with
#      no gain stage at all below 24 MHz, every HF frame so far is noise with no station
#      in it, and only a real HF antenna answers that. TAKES THE RADIO for a few seconds
#      through the same lease as everything else; run it once per dongle with --serial.)
#   scripts/debug-connect.sh spectrum-probe --section 2m-ssb [--seconds 3] [--serial S]
#     (F6's twin of soapy-probe: starts a REAL live spectrum, watches it for a few
#      seconds and gives the radio back. Read `level` on any HF section: `headroom_db`
#      is how far the loudest SAMPLE of the worst row sat below the converter's full
#      scale and `clipped_share` is what reached the rail. No picture can tell you this
#      — every bin is normalized — and below 24 MHz there is no gain stage, so an
#      antenna that overloads the ADC is fixed with an attenuator or a filter, never a
#      setting. Answers the three things nothing else can —
#      which engine actually ran (the sidecar falls back to rtl_power at runtime when a
#      radio will not open, and a silent downgrade is a waterfall at a tenth of the rate
#      it claims), whether `bin_hz` on the wire is exactly `rate / bins`, and what the
#      frame rate really is. Above ~1.5 fps is the rtl_power ceiling being gone.
#      `--from/--to` takes a hand-typed range instead of a curated section. TAKES A
#      RADIO for those seconds.)
#   scripts/debug-connect.sh listen-probe --mhz 146.94 [--mode fm] [--seconds 5] [--serial S] [--band]
#     (--transcribe hands the DEMODULATED audio to speech-to-text, the only check here
#      that is not a measure of level — an FM discriminator is blind to amplitude, so a
#      chain demodulating the wrong spectrum reads healthy on every other number. Judge
#      `ok` first: speech-to-text hallucinates fluently on noise.)
#     (Does the NUMPY DEMODULATOR work on this radio? The twin of spectrum-probe, and
#      the only way to ask without being the owner pressing play: which engine really
#      ran, whether the station landed where the offset tuning says it should, whether
#      the audio is a signal rather than silence or a rail, and how many USB buffers
#      the driver threw away — one row slightly wrong on a waterfall, an audible click
#      on audio. TAKES A RADIO for those seconds and gives it back.)
#   scripts/debug-connect.sh sdr-sessions              # every held radio + the one the icon shows
#     (The owner's own `/api/sdr/status` is OwnerDep, so a token could start a session
#      and never read back what their screen says about it. Same call the composer
#      makes, so `listening` here IS the icon — on a two-radio box that is a choice
#      the api makes out of `sessions`, not something the sidecar reports.)
#   scripts/debug-connect.sh sdr-reset <serial>       # re-enumerate one dongle
#     (The software equivalent of unplugging it. An RTL-SDR left with transfers pending
#      can stay on the bus and stop answering descriptor reads — every lookup by serial
#      then fails while sysfs still lists it — and NOTHING else clears that: not a
#      container restart, not a rebuild, not an update. Refused with a 409 while a
#      session holds that radio; the other dongle is untouched.)
#   scripts/debug-connect.sh refresh sdr               # pull main, rebuild ONE service
#   scripts/debug-connect.sh refresh-status [tail]     # that refresh's state + log tail
#     (The FAST path, and why it exists: `update` pulls and then rebuilds the world —
#      backup, quiesce, every image, every model unloaded, about ten minutes — which is
#      the right price for shipping and the wrong one for asking the radio a question.
#      The sdr sidecar is pure Python behind an apt-only image, so a one-line change to
#      a measurement cost a full update to try. Takes NO ref, exactly as `update` does
#      not: it resets the source mirror to its tracked upstream, so this can still only
#      deploy what a merged PR put on `main`. PARTIAL by design — the mirror moves for
#      every service while only the named one is rebuilt, so `version` still reports the
#      api's older build, and a compose or Dockerfile-path change still needs the full
#      update. Recreating a container ends whatever it held, so `refresh sdr` drops any
#      live lease.)
#   scripts/debug-connect.sh panel-heard [--now]       # what each panel last heard
#   scripts/debug-connect.sh panel-reach [--now]       # can each panel reach the box, and why not
#   scripts/debug-connect.sh panel-report-now          # make them post it now (~3 s)
#   scripts/debug-connect.sh panel-list                # every panel: board, last pickup, commands
#   scripts/debug-connect.sh panel-cmd c6 snapshot     # ask the live C6 panel; prints its answer
#   scripts/debug-connect.sh panel-cmd c6 inject --arg event=touch --arg x=240 --arg y=200
#   scripts/debug-connect.sh panel-cmd c6 reboot --confirm
#   scripts/debug-connect.sh panel-shot c6 [out.png]   # the panel's screen, to a local PNG
#   scripts/debug-connect.sh panel-notify c6 "Title" [--body T] [--choice A]... [--image F]
#        [--mode full|banner] [--audio F | --say T] [--hide S] [--chime] [--sender S] [--no-wait]
#     (A notice on the panel, §2: prints the box's answer — 202 and the id, or the refusal:
#      503 offline, 409 not_accepting / quiet_hours + until / no_notice_surface — then waits
#      for the tap and prints it. --image is a PNG/JPEG/WebP, --audio a clip of ≤ 8 s.)
#     (The debug relay, JPANEL_C6_PLAN.md §4. <device> is a device id, a panel's name, or
#      `c6`: the one panel picking up as a C6 — refused, with the list, if there are several
#      or none. Commands are the panel's whitelist (`panel-cmd c6 help` lists them); ints for
#      level/x/y/value, strings for app/tag/event/name. `reboot` needs --confirm. A panel
#      that has not picked up in 30 s is refused as offline, never queued for later.)
#   scripts/debug-connect.sh update                    # pull main, rebuild, restart
#   scripts/debug-connect.sh update-status [tail]      # that update's state + log tail
#   scripts/debug-connect.sh update-runs [limit]       # every past update: start, end, duration
#   scripts/debug-connect.sh update-steps [name]       # one update's steps, slowest first
#     (No name = the newest run. Each step is one `[update]` line to the next, timed from
#      the updater container's own log timestamps, so every past update is measurable.)
#   scripts/debug-connect.sh backup                    # full backup ("Back up everything")
#   scripts/debug-connect.sh backup-status [tail]      # that backup's state + log tail
#     (The Ops → Update button, reachable with a token. It takes NO ref: the supervisor
#      builds whatever `main` is, so this can only deploy what a merged PR already put
#      there — a token cannot choose the code it runs. 409 while one is already going.
#      Read `version` afterwards, not just the status: a restart and a rebuild look the
#      same from outside and only `git_sha` tells them apart.)
#   scripts/debug-connect.sh rpg-pack <dir>            # load a private RPG pack directory
#     (The owner's private rules packs, setting packs and book corpora, kept outside this
#      repo, e.g. his rpg-sources checkout. <dir>/pack.json names the files, relative to
#      <dir>: {"rules": [*.yaml], "books": [*.json], "settings": [*.yaml]}, loaded in that
#      order, since a setting names its rules pack. Each file is sent from disk, so a
#      megabytes-long book is not squeezed through an argument. Prints only each item's id,
#      never its text (a campaign's text is a spoiler), and stops at the first refusal.)
#   scripts/debug-connect.sh raw GET /api/debug/whoami
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"

usage() {
  # The whole leading comment block, however long it grows — a hardcoded line range
  # silently stopped showing the last seven verbs the day someone added an eighth.
  awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"
  exit "${1:-0}"
}

# --- token resolution -------------------------------------------------------
PAYLOAD="${JBRAIN_DEBUG_TOKEN:-}"
if [ "${1:-}" = "--token" ]; then
  PAYLOAD="${2:-}"
  shift 2
fi

# Help needs no token, so handle it before demanding one.
case "${1:-help}" in help | -h | --help) usage 0 ;; esac
if [ -z "$PAYLOAD" ] && [ -f "$REPO/.jbrain-debug-token" ]; then
  PAYLOAD="$(tr -d '[:space:]' <"$REPO/.jbrain-debug-token")"
fi
if [ -z "$PAYLOAD" ]; then
  echo "no token: pass --token <payload>, export JBRAIN_DEBUG_TOKEN, or write .jbrain-debug-token" >&2
  exit 2
fi

# Decode the base64url(JSON{u,k}) payload into BASE + KEY via python (no jq dep).
read -r BASE KEY < <(PAYLOAD="$PAYLOAD" python3 - <<'PY'
import base64, json, os, sys
p = os.environ["PAYLOAD"].strip()
try:
    d = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    print(d["u"], d["k"])
except Exception as exc:  # noqa: BLE001 - a bad paste should fail loud, not crash cryptically
    sys.stderr.write(f"bad token payload: {exc}\n")
    sys.exit(2)
PY
)
[ -n "$BASE" ] && [ -n "$KEY" ] || { echo "could not decode token payload" >&2; exit 2; }

# --- plumbing ---------------------------------------------------------------
# Pretty-print JSON when the body parses as JSON; pass plain text (logs) through.
# Resolve a panel: an id as given; a name or `c6` against the live list, never a guess.
_panel_device() { # <device|name|c6>
  _call GET /api/debug/panel | WANT="$1" python3 -c '
import json, os, re, sys
want = os.environ["WANT"]
panels = json.load(sys.stdin)
if re.fullmatch(r"[0-9a-f-]{36}", want):
    print(want)
    raise SystemExit(0)
if want in ("c6", "c6-amoled-216"):
    hits = [p for p in panels if p.get("board") == "c6-amoled-216"]
    what = "picking up as a C6 (one must have polled since the box started)"
else:
    hits = [p for p in panels if p["name"].lower() == want.lower()]
    what = "named " + repr(want)
if len(hits) != 1:
    sys.stderr.write("%d panels %s; pass a device id:\n" % (len(hits), what))
    for p in panels:
        sys.stderr.write("  %s  %-16s board=%s last_seen_s=%s\n"
                         % (p["device_id"], p["name"], p["board"], p["last_seen_s"]))
    raise SystemExit(2)
print(hits[0]["device_id"])
'
}

_pp() { python3 -c 'import sys,json; d=sys.stdin.read();
try: print(json.dumps(json.loads(d), indent=2))
except Exception: sys.stdout.write(d)'; }

# Fails LOUDLY on a non-2xx, and that is not politeness — it is a safety property.
#
# This used to print the body and exit 0 whatever the status, so a refusal looked exactly
# like a success: `llm-set agent.turn local:gpt-oss-120b` returns 422 "unknown provider"
# (ids are bare, with no `local:` prefix), the routing silently did not change, and the
# caller went on believing it had. MEASURED cost on 2026-08-21: two loads of a 120B on top
# of an already-resident model, on a box whose documented failure mode is a reclaim livelock
# that needs a power cycle. A control call that quietly does nothing is worse than one that
# errors, because the next step is taken on a false premise.
#
# The body still prints — a 422 detail is the most useful thing on screen — and the status
# goes to stderr with a non-zero exit so `set -e` and any `||` guard actually catch it.
#
# The box stamps a warning header on every response once the token has under a day left
# (api/debug_expiry.py); it goes to stderr here so a long unattended session sees its own
# access running out in time to ask for a fresh token, not as a 401 at 04:00.
_call() { # METHOD PATH [JSON_BODY] [JSON_FILE]
  local method="$1" path="$2" body="${3:-}" file="${4:-}" hdr
  hdr="$(mktemp)"
  local args=(-sS -X "$method" -H "Authorization: Bearer $KEY" -D "$hdr" -w '\n%{http_code}')
  [ -n "$body" ] && args+=(-H "Content-Type: application/json" -d "$body")
  # A body read from disk: one argument is capped near 128 KiB, and a book corpus is megabytes.
  [ -n "$file" ] && args+=(-H "Content-Type: application/json" --data-binary "@$file")
  local out code
  out="$(curl "${args[@]}" "$BASE$path")" || { rm -f "$hdr"; echo "$out"; echo "curl failed: $method $path" >&2; return 1; }
  grep -i '^x-debug-token-warning:' "$hdr" | cut -d: -f2- | tr -d '\r' | sed 's/^ */WARNING: /' >&2 || true
  # Under 12 h is the owner's line for overnight work: a token that won't see the morning
  # has to be replaced before they go to bed, because nobody is awake to hand one over.
  local left
  left="$(grep -i '^x-debug-token-expires-in:' "$hdr" | cut -d: -f2- | tr -dc '0-9' || true)"
  if [ -n "$left" ] && [ "$left" -lt 43200 ]; then
    echo "WARNING: debug token has under 12h left — it will not last the night; ask the owner for a new one now" >&2
  fi
  rm -f "$hdr"
  code="${out##*$'\n'}"       # the -w status on the last line
  printf '%s' "${out%$'\n'*}" # ...stripped back off the body
  case "$code" in
    2*) return 0 ;;
    *)  echo >&2; echo "HTTP $code from $method $path" >&2; return 1 ;;
  esac
}

# Split a sweep result: the two big base64/text blobs go to files, the rest prints.
# Falls back to plain pretty-printing for an error job or anything unparsable, so a
# failed sweep still shows its message rather than a traceback about a missing key.
_sweep_out() { # JOB OUTDIR — reads the job JSON on stdin
  # `python3 -c`, not a heredoc: a heredoc IS the stdin of the script it feeds, so it
  # would eat the piped JSON this exists to read.
  JOB="$1" OUTDIR="$2" python3 -c '
import base64, json, os, pathlib, sys

raw = sys.stdin.read()
try:
    doc = json.loads(raw)
except ValueError:
    sys.stdout.write(raw)
    raise SystemExit(0)
result = doc.get("result")
if not isinstance(result, dict):
    print(json.dumps(doc, indent=2))
    raise SystemExit(0)
out = pathlib.Path(os.environ.get("OUTDIR") or ".")
out.mkdir(parents=True, exist_ok=True)
stem = "sweep-" + (os.environ.get("JOB") or "x")[:8]
png = result.pop("png_base64", "") or ""
if png:
    path = out / (stem + ".png")
    path.write_bytes(base64.b64decode(png))
    result["png_file"] = str(path)
csv = result.pop("csv", None)
if csv:
    path = out / (stem + ".csv")
    path.write_text(csv)
    result["csv_file"] = str(path)
print(json.dumps(doc, indent=2))
'
}

# Read the prompt/SQL text: remaining args if present, else stdin (for heredocs
# and pipes). Lets you paste multi-line prompts without shell-quoting hell.
_text_arg() { if [ "$#" -gt 0 ]; then printf '%s' "$*"; else cat; fi; }

cmd="${1:-help}"
[ "$#" -gt 0 ] && shift || true

case "$cmd" in
  whoami) _call GET /api/debug/whoami | _pp ;;

  version) _call GET /api/debug/version | _pp ;;  # git rev the running server was built from

  panel-settings) # [--volume N] [--mic-gain-db N] [--brightness N] [--debug-overlay on|off]
    # THE KNOBS THAT HAD NO HANDLE. `0206_endpoint_settings` moved volume, mic gain and
    # brightness out of firmware constants so the owner could change them without a build —
    # and then nothing was ever built to change them with. No PWA screen, no command here.
    # They have been settable in principle and unreachable in practice ever since, which is
    # the terminal dependency CLAUDE.md #10 exists to stop rather than an inconvenience.
    # With no arguments this prints the current settings; any argument writes.
    cur="$(_call GET /api/endpoint/settings)" || exit 1
    if [ "$#" -eq 0 ]; then printf '%s' "$cur" | _pp; exit 0; fi
    body="$(printf '%s' "$cur" | python3 -c '
import sys, json
d = json.load(sys.stdin)
a = sys.argv[1:]
i = 0
while i < len(a):
    k, v = a[i], a[i + 1] if i + 1 < len(a) else ""
    if k == "--volume": d["volume"] = int(v)
    elif k == "--mic-gain-db": d["mic_gain_db"] = int(v)
    elif k == "--brightness": d["brightness"] = int(v)
    elif k == "--debug-overlay": d["debug_overlay"] = v.lower() in ("on", "true", "1", "yes")
    else: sys.exit(f"unknown option {k}")
    i += 2
json.dump(d, sys.stdout)
' "$@")" || exit 1
    _call PUT /api/endpoint/settings "$body" | _pp
    ;;

  version-history) # [--limit N] — recorded history of deployed versions, newest first
    lim=50
    [ "${1:-}" = "--limit" ] && { lim="$2"; shift 2; }
    _call GET "/api/debug/version/history?limit=$lim" | _pp
    ;;

  complete) # [--stream] [--system S] [--task T] [--strength S] [--max-tokens N] "text"
    # --stream runs the turn through the STREAMING adapter path — the one a real chat turn
    # takes — and returns `ttft_ms` plus a timestamped frame per streamed part. That is how
    # you see WHERE a slow turn's time went: a long first gap is prefill, an even cadence
    # after it is generation. The frames are buffered on the box, not streamed over the wire,
    # so this survives the proxy timeout that kills a long held-open request.
    SYSTEM="" TASK="" STRENGTH="" MAXTOK="" SCHEMA="" STREAM=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --system) SYSTEM="$2"; shift 2 ;;
        --task) TASK="$2"; shift 2 ;;
        --strength) STRENGTH="$2"; shift 2 ;;
        --max-tokens) MAXTOK="$2"; shift 2 ;;
        --json-schema) SCHEMA="$2"; shift 2 ;;  # a JSON Schema string
        --stream) STREAM=1; shift ;;
        --) shift; break ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) break ;;
      esac
    done
    # Via a FILE, not an environment variable. The prompt is the one input here with no
    # natural size bound — a long-context probe is the whole point of a box serving 256k
    # windows — and env + argv share a fixed limit a real one blows straight through
    # ("Argument list too long", measured at ~180 KB).
    _tf="$(mktemp)"; trap 'rm -f "$_tf"' EXIT
    _text_arg "$@" > "$_tf"
    body="$(SYSTEM="$SYSTEM" TASK="$TASK" STRENGTH="$STRENGTH" MAXTOK="$MAXTOK" \
            SCHEMA="$SCHEMA" STREAM="$STREAM" TEXTFILE="$_tf" python3 - <<'PY'
import json, os
with open(os.environ["TEXTFILE"], encoding="utf-8") as f:
    b = {"user_text": f.read()}
for key, env in (("system","SYSTEM"),("task","TASK"),("strength","STRENGTH")):
    if os.environ.get(env): b[key] = os.environ[env]
if os.environ.get("MAXTOK"): b["max_tokens"] = int(os.environ["MAXTOK"])
if os.environ.get("SCHEMA"): b["json_schema"] = json.loads(os.environ["SCHEMA"])
if os.environ.get("STREAM"): b["stream"] = True
print(json.dumps(b))
PY
)"
    _call POST /api/debug/complete "$body" | _pp
    ;;

  tool-probe) # [--task agent.turn] [--tools a,b,c] [--raw-tools-file f.json] [--system "<prompt>"] [--max-tokens N] "<user text>"
    # Send a chosen set of tool SCHEMAS to the routed model and return its PROPOSED tool calls —
    # no handler runs. For bisecting tool-calling crashes (e.g. does gpt-oss die at N tools?):
    # vary --tools and watch which set returns an `error`. --raw-tools-file sends INLINE mutated
    # schemas ([{name,description,input_schema}, ...]) so you can bisect which schema construct
    # crashes the gateway's tool-grammar builder (strip a field/enum/punctuation, re-probe).
    SYSTEM="" TASK="" TOOLS="" MAXTOK="" RAWFILE=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --system) SYSTEM="$2"; shift 2 ;;
        --task) TASK="$2"; shift 2 ;;
        --tools) TOOLS="$2"; shift 2 ;;   # comma-separated registry tool names
        --raw-tools-file) RAWFILE="$2"; shift 2 ;;  # JSON file: [{name,description,input_schema}, ...]
        --max-tokens) MAXTOK="$2"; shift 2 ;;
        --) shift; break ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) break ;;
      esac
    done
    USERTEXT="$(_text_arg "$@")"
    body="$(SYSTEM="$SYSTEM" TASK="$TASK" TOOLS="$TOOLS" MAXTOK="$MAXTOK" RAWFILE="$RAWFILE" USERTEXT="$USERTEXT" python3 - <<'PY'
import json, os
b = {"user_text": os.environ["USERTEXT"] or "Use one of your tools to help me."}
if os.environ.get("SYSTEM"): b["system"] = os.environ["SYSTEM"]
if os.environ.get("TASK"): b["task"] = os.environ["TASK"]
if os.environ.get("MAXTOK"): b["max_tokens"] = int(os.environ["MAXTOK"])
b["tools"] = [t for t in os.environ.get("TOOLS", "").split(",") if t.strip()]
raw = os.environ.get("RAWFILE", "")
if raw:
    with open(raw, encoding="utf-8") as fh:
        b["raw_tools"] = json.load(fh)
print(json.dumps(b))
PY
)"
    _call POST /api/debug/tool-probe "$body" | _pp
    ;;

  vision) # <attachment_id> [--task vision.caption|vision.ocr] [--system "<prompt>"] [--max-tokens N]
    ATT="${1:-}"; [ -n "$ATT" ] || { echo "usage: debug-connect.sh vision <attachment_id> [--task ...] [--system ...]" >&2; exit 2; }
    shift
    SYSTEM="" TASK="" MAXTOK=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --task) TASK="$2"; shift 2 ;;
        --system) SYSTEM="$2"; shift 2 ;;
        --max-tokens) MAXTOK="$2"; shift 2 ;;
        *) echo "unknown flag: $1" >&2; exit 2 ;;
      esac
    done
    body="$(ATT="$ATT" SYSTEM="$SYSTEM" TASK="$TASK" MAXTOK="$MAXTOK" python3 - <<'PY'
import json, os
b = {"attachment_id": os.environ["ATT"]}
if os.environ.get("TASK"): b["task"] = os.environ["TASK"]
if os.environ.get("SYSTEM"): b["system"] = os.environ["SYSTEM"]
if os.environ.get("MAXTOK"): b["max_tokens"] = int(os.environ["MAXTOK"])
print(json.dumps(b))
PY
)"
    _call POST /api/debug/vision "$body" | _pp
    ;;

  video) # <attachment_id> [--mode native|frames] [--question "<q>"] [--system "<prompt>"] [--max-tokens N] [--spec P:M]
    ATT="${1:-}"; [ -n "$ATT" ] || { echo "usage: debug-connect.sh video <attachment_id> [--mode native|frames] [--question Q] [--max-tokens N] [--spec P:M]" >&2; exit 2; }
    shift
    MODE="" QUESTION="" SYSTEM="" MAXTOK="" SPEC=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --mode) MODE="$2"; shift 2 ;;
        --question) QUESTION="$2"; shift 2 ;;
        --system) SYSTEM="$2"; shift 2 ;;
        --max-tokens) MAXTOK="$2"; shift 2 ;;
        --spec) SPEC="$2"; shift 2 ;;
        *) echo "unknown flag: $1" >&2; exit 2 ;;
      esac
    done
    body="$(ATT="$ATT" MODE="$MODE" QUESTION="$QUESTION" SYSTEM="$SYSTEM" MAXTOK="$MAXTOK" SPEC="$SPEC" python3 - <<'PY'
import json, os
b = {"attachment_id": os.environ["ATT"]}
if os.environ.get("MODE"): b["mode"] = os.environ["MODE"]
if os.environ.get("QUESTION"): b["question"] = os.environ["QUESTION"]
if os.environ.get("SYSTEM"): b["system"] = os.environ["SYSTEM"]
if os.environ.get("MAXTOK"): b["max_tokens"] = int(os.environ["MAXTOK"])
if os.environ.get("SPEC"): b["spec"] = os.environ["SPEC"]
print(json.dumps(b))
PY
)"
    JOB=$(_call POST /api/debug/video-async "$body" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("job_id",""))')
    [ -n "$JOB" ] || { echo "no job id — the probe was refused" >&2; exit 1; }
    # Ten minutes: the frame pipeline is two dozen vision calls plus a summary, and a cold
    # Flash-Next load lands in front of the first one.
    DEADLINE=$(( $(date +%s) + 600 ))
    while [ "$(date +%s)" -lt "$DEADLINE" ]; do
      # One dropped poll (a tunnel blip, a 502 while the api restarts) is not the job's
      # answer: keep polling until the deadline rather than exit on it.
      OUT=$(_call GET "/api/debug/jobs/$JOB" 2>/dev/null) || OUT=""
      ST=$(printf '%s' "$OUT" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("status",""))
except Exception: print("")')
      if [ -n "$ST" ] && [ "$ST" != "pending" ]; then
        printf '%s' "$OUT" | _pp
        [ "$ST" = "done" ] || exit 1
        exit 0
      fi
      sleep 5
    done
    echo "video $JOB still pending after 600s; poll: debug-connect.sh raw GET /api/debug/jobs/$JOB" >&2; exit 1 ;;

  cards) # <attachment_id>... [--crops DIR] — scan one video, or photos, for trading cards and price them
    ATTS="" CROPS=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --crops) CROPS="$2"; shift 2 ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) ATTS="$ATTS $1"; shift ;;
      esac
    done
    [ -n "$ATTS" ] || { echo "usage: debug-connect.sh cards <attachment_id>... [--crops DIR]" >&2; exit 2; }
    body="$(ATTS="$ATTS" CROPS="$CROPS" python3 -c 'import json,os; print(json.dumps({"attachment_ids": os.environ["ATTS"].split(), "with_crops": bool(os.environ["CROPS"])}))')"
    JOB=$(_call POST /api/debug/cards-async "$body" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("job_id",""))')
    [ -n "$JOB" ] || { echo "no job id — the scan was refused" >&2; exit 1; }
    # Thirty minutes: a long stack is a vision read per held card, and two for an unsure number.
    DEADLINE=$(( $(date +%s) + 1800 ))
    while [ "$(date +%s)" -lt "$DEADLINE" ]; do
      OUT=$(_call GET "/api/debug/jobs/$JOB" 2>/dev/null) || OUT=""
      ST=$(printf '%s' "$OUT" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("status",""))
except Exception: print("")')
      if [ -n "$ST" ] && [ "$ST" != "pending" ]; then
        # The crops are written out as files rather than printed: base64 JPEGs drown the JSON.
        printf '%s' "$OUT" | CROPS="$CROPS" python3 -c 'import base64,json,os,sys
d = json.load(sys.stdin); out = os.environ.get("CROPS")
for i, c in enumerate(((d.get("result") or {}).get("cards") or []), 1):
    b = c.pop("crop_jpeg_b64", None)
    if out and b:
        os.makedirs(out, exist_ok=True)
        c["crop_file"] = os.path.join(out, "card-%02d.jpg" % i)
        open(c["crop_file"], "wb").write(base64.b64decode(b))
print(json.dumps(d, indent=2))'
        [ "$ST" = "done" ] || exit 1
        exit 0
      fi
      sleep 5
    done
    echo "cards $JOB still pending after 1800s; poll: debug-connect.sh raw GET /api/debug/jobs/$JOB" >&2; exit 1 ;;

  sql)
    SQL="$(_text_arg "$@")"
    [ -n "$SQL" ] || { echo "usage: debug-connect.sh sql '<select ...>'" >&2; exit 2; }
    body="$(SQL="$SQL" python3 -c 'import json,os; print(json.dumps({"sql": os.environ["SQL"]}))')"
    _call POST /api/debug/sql "$body" | _pp
    ;;

  fetch) # <url> [--offset N] [--find TERM] — run a URL through the live direct→reader→solver path
    URL="${1:-}"; [ -n "$URL" ] || { echo "usage: debug-connect.sh fetch <url> [--offset N] [--find TERM]" >&2; exit 2; }
    shift
    OFF=0 FIND=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --offset) OFF="$2"; shift 2 ;;
        --find) FIND="$2"; shift 2 ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) break ;;
      esac
    done
    body="$(URL="$URL" OFF="$OFF" FIND="$FIND" python3 -c 'import json,os; print(json.dumps({"url": os.environ["URL"], "offset": int(os.environ["OFF"]), "find": os.environ["FIND"]}))')"
    _call POST /api/debug/fetch "$body" | _pp
    ;;

  solve) # <url> [--offset N] [--find TERM] — force ONLY the byparr solver tier (skip direct+reader)
    URL="${1:-}"; [ -n "$URL" ] || { echo "usage: debug-connect.sh solve <url> [--offset N] [--find TERM]" >&2; exit 2; }
    shift
    OFF=0 FIND=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --offset) OFF="$2"; shift 2 ;;
        --find) FIND="$2"; shift 2 ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) break ;;
      esac
    done
    body="$(URL="$URL" OFF="$OFF" FIND="$FIND" python3 -c 'import json,os; print(json.dumps({"url": os.environ["URL"], "offset": int(os.environ["OFF"]), "find": os.environ["FIND"]}))')"
    _call POST /api/debug/solve "$body" | _pp
    ;;

  tavily) # <url> [--offset N] [--find TERM] — force ONLY the hosted Tavily Extract tier
    URL="${1:-}"; [ -n "$URL" ] || { echo "usage: debug-connect.sh tavily <url> [--offset N] [--find TERM]" >&2; exit 2; }
    shift
    OFF=0 FIND=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --offset) OFF="$2"; shift 2 ;;
        --find) FIND="$2"; shift 2 ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) break ;;
      esac
    done
    body="$(URL="$URL" OFF="$OFF" FIND="$FIND" python3 -c 'import json,os; print(json.dumps({"url": os.environ["URL"], "offset": int(os.environ["OFF"]), "find": os.environ["FIND"], "tier": "tavily"}))')"
    _call POST /api/debug/fetch "$body" | _pp
    ;;

  browse) # "<goal>" [--start-url URL] [--max-steps N] [--spec P:M] [--budget N] [--no-wait] — one goal through the browse sub-agent
    GOAL="${1:-}"; [ -n "$GOAL" ] || { echo "usage: debug-connect.sh browse \"<goal>\" [--start-url URL] [--max-steps N] [--spec P:M] [--budget N] [--no-wait]" >&2; exit 2; }
    shift
    START="" STEPS="" SPEC="" BUDGET="" NOWAIT=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --start-url) START="$2"; shift 2 ;;
        --max-steps) STEPS="$2"; shift 2 ;;
        --spec) SPEC="$2"; shift 2 ;;
        --budget) BUDGET="$2"; shift 2 ;;
        --no-wait) NOWAIT=1; shift ;;
        *) echo "unknown flag: $1" >&2; exit 2 ;;
      esac
    done
    body="$(GOAL="$GOAL" START="$START" STEPS="$STEPS" SPEC="$SPEC" BUDGET="$BUDGET" python3 - <<'PY'
import json, os
b = {"goal": os.environ["GOAL"]}
if os.environ.get("START"): b["start_url"] = os.environ["START"]
if os.environ.get("STEPS"): b["max_steps"] = int(os.environ["STEPS"])
if os.environ.get("SPEC"): b["spec"] = os.environ["SPEC"]
if os.environ.get("BUDGET"): b["reasoning_budget"] = int(os.environ["BUDGET"])
print(json.dumps(b))
PY
)"
    JOB=$(_call POST /api/debug/browse "$body" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("job_id",""))')
    [ -n "$JOB" ] || { echo "no job id — the browse run was refused" >&2; exit 1; }
    if [ -n "$NOWAIT" ]; then echo "$JOB"; exit 0; fi
    # Six minutes: the run's own wall clock is four, and a cold model load lands in front of
    # its first step.
    DEADLINE=$(( $(date +%s) + 360 ))
    while [ "$(date +%s)" -lt "$DEADLINE" ]; do
      OUT=$(_call GET "/api/debug/jobs/$JOB" 2>/dev/null) || OUT=""
      ST=$(printf '%s' "$OUT" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("status",""))
except Exception: print("")')
      if [ -n "$ST" ] && [ "$ST" != "pending" ]; then
        printf '%s' "$OUT" | _pp
        [ "$ST" = "done" ] || exit 1
        exit 0
      fi
      sleep 5
    done
    echo "browse $JOB still pending after 360s; poll: debug-connect.sh raw GET /api/debug/jobs/$JOB" >&2; exit 1 ;;

  agent-turn) # "<message>" [--session ID] [--title T] [--image FILE]... [--model M] [--effort E] [--no-wait] — one Jerv chat turn as the owner
    MSG="${1:-}"; [ -n "$MSG" ] || { echo "usage: debug-connect.sh agent-turn \"<message>\" [--session ID] [--title T] [--image FILE]... [--model M] [--effort E] [--no-wait]" >&2; exit 2; }
    shift
    SESSION="" TITLE="" MODEL="" EFFORT="" NOWAIT="" IMAGES=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --session) SESSION="$2"; shift 2 ;;
        --title) TITLE="$2"; shift 2 ;;
        --image) IMAGES="$IMAGES${IMAGES:+$'\n'}$2"; shift 2 ;;
        --model) MODEL="$2"; shift 2 ;;
        --effort) EFFORT="$2"; shift 2 ;;
        --no-wait) NOWAIT=1; shift ;;
        *) echo "unknown flag: $1" >&2; exit 2 ;;
      esac
    done
    # The body goes through a file: base64 photos pass curl's ~128 KiB single-argument limit.
    BODY_FILE="$(mktemp)"
    trap 'rm -f "$BODY_FILE"' EXIT  # the message must not outlive a failed body build
    MSG="$MSG" SESSION="$SESSION" TITLE="$TITLE" MODEL="$MODEL" EFFORT="$EFFORT" IMAGES="$IMAGES" python3 - >"$BODY_FILE" <<'PY'
import base64, json, mimetypes, os
b = {"message": os.environ["MSG"]}
for key, env in (("session_id", "SESSION"), ("title", "TITLE"), ("model", "MODEL"),
                 ("reasoning_effort", "EFFORT")):
    if os.environ.get(env): b[key] = os.environ[env]
images = [p for p in os.environ.get("IMAGES", "").split("\n") if p]
if images:
    b["images"] = [{"filename": os.path.basename(p),
                    "media_type": mimetypes.guess_type(p)[0] or "image/jpeg",
                    "data_b64": base64.b64encode(open(p, "rb").read()).decode()} for p in images]
print(json.dumps(b))
PY
    JOB=$(_call POST /api/debug/agent/turn "" "$BODY_FILE" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("job_id",""))') || JOB=""
    rm -f "$BODY_FILE"
    [ -n "$JOB" ] || { echo "no job id — the turn was refused" >&2; exit 1; }
    if [ -n "$NOWAIT" ]; then echo "$JOB"; exit 0; fi
    # Twenty minutes: a figure turn on the local model can think for several.
    DEADLINE=$(( $(date +%s) + 1200 ))
    while [ "$(date +%s)" -lt "$DEADLINE" ]; do
      OUT=$(_call GET "/api/debug/jobs/$JOB" 2>/dev/null) || OUT=""
      ST=$(printf '%s' "$OUT" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("status",""))
except Exception: print("")')
      if [ -n "$ST" ] && [ "$ST" != "pending" ]; then
        printf '%s' "$OUT" | _pp
        [ "$ST" = "done" ] || exit 1
        exit 0
      fi
      sleep 10
    done
    echo "agent turn $JOB still pending after 1200s; poll: debug-connect.sh raw GET /api/debug/jobs/$JOB" >&2; exit 1 ;;
  logs)
    svc="${1:-}"; [ -n "$svc" ] || { echo "usage: debug-connect.sh logs <service> [--tail N]" >&2; exit 2; }
    shift
    tail=200
    [ "${1:-}" = "--tail" ] && { tail="$2"; shift 2; }
    _call GET "/api/debug/logs/$svc?tail=$tail"
    ;;

  external-calls) # [--hours N] [--service S] [--limit N] — calls to outside services (Tavily, Brave, ...)
    q="hours=24"
    while [ $# -gt 0 ]; do
      case "$1" in
        --hours) q="${q/hours=24/hours=$2}"; shift 2 ;;
        --service) q="$q&service=$2"; shift 2 ;;
        --limit) q="$q&limit=$2"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
      esac
    done
    _call GET "/api/debug/external-calls?$q" | _pp
    ;;
  growbot-calls) # [--minutes N] [--kind llm|stt|tts] [--limit N] [--full] — the creature's call log
    q="minutes=60"
    while [ $# -gt 0 ]; do
      case "$1" in
        --minutes) q="${q/minutes=60/minutes=$2}"; shift 2 ;;
        --kind) q="$q&kind=$2"; shift 2 ;;
        --limit) q="$q&limit=$2"; shift 2 ;;
        --full) q="$q&full=true"; shift ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
      esac
    done
    _call GET "/api/debug/growbot/calls?$q" | _pp
    ;;
  growbot-latency) # [--minutes N] — the call log's latency split by kind, stage, picture or not
    m=60; [ "${1:-}" = "--minutes" ] && m="$2"
    _call GET "/api/debug/growbot/calls/summary?minutes=$m" | _pp
    ;;
  growbot-replay) # --body-file f.json — run a chat request (an edited logged one) through the creature's lane
    [ "${1:-}" = "--body-file" ] || { echo "usage: debug-connect.sh growbot-replay --body-file f.json" >&2; exit 2; }
    # A body with a real frame outgrows one argument, so curl reads the file itself.
    curl -sS -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
      --data-binary @"$2" "$BASE/api/debug/growbot/replay" | _pp
    ;;
  growbot-brainlog) # [--hours 1|3|6] — the brain log zip (redacted), saved to the current dir
    h=1; [ "${1:-}" = "--hours" ] && h="$2"
    # Straight to a file: _call holds the body in a shell variable, which drops a zip's NULs.
    f="growbot-brain-log-${h}h.zip"
    code="$(curl -sS -o "$f" -w '%{http_code}' -H "Authorization: Bearer $KEY" \
      "$BASE/api/debug/growbot/brain-log?hours=$h")" || { echo "curl failed" >&2; exit 1; }
    [ "$code" = 200 ] || { cat "$f" >&2; rm -f "$f"; echo "HTTP $code" >&2; exit 1; }
    echo "saved $f"
    ;;

  host) _call GET /api/debug/host | _pp ;;

  gpu) _call GET /api/debug/gpu | _pp ;;   # kernel/MES/BIOS-split checks, KFD evictions per process, free 2 MiB blocks

  beside-gufo) # [minutes|off] — let renders run beside a loaded Gufo for a watched test
    case "${1:-}" in
      "") _call GET /api/debug/image/beside-gufo | _pp ;;
      off) _call DELETE /api/debug/image/beside-gufo | _pp ;;
      *) _call POST /api/debug/image/beside-gufo "{\"minutes\": $1}" | _pp ;;
    esac ;;

  disk) # [--refresh] — disk usage breakdown: filesystems, docker df, PROJECT_DIR sizes
    q=""; [ "${1:-}" = "--refresh" ] && q="?refresh=1"
    _call GET "/api/debug/disk$q" | _pp
    ;;

  drives) # every drive the host sees, mounted or not: partitions, filesystems, mounts
    _call GET /api/debug/disk/devices | _pp
    ;;

  disk-clean) # [--apply] [build_cache unused_images orphan_volumes] — dry run unless --apply
    dry=true
    [ "${1:-}" = "--apply" ] && { dry=false; shift; }
    [ "$#" -gt 0 ] || set -- build_cache unused_images orphan_volumes
    acts=""
    for a in "$@"; do
      case "$a" in
        build_cache|unused_images|orphan_volumes) acts="$acts${acts:+,}\"$a\"" ;;
        *) echo "unknown action: $a (build_cache, unused_images, orphan_volumes)" >&2; exit 2 ;;
      esac
    done
    _call POST /api/debug/disk/cleanup "{\"actions\":[$acts],\"dry_run\":$dry}" | _pp
    ;;

  gateway-logs) # [--tail N] — the model engine's OWN stdout (slot lifecycle), not the container log
    tail=200
    [ "${1:-}" = "--tail" ] && { tail="$2"; shift 2; }
    _call GET "/api/debug/llm/gateway-logs?tail=$tail"
    ;;

  image) _call GET /api/debug/image | _pp ;;  # image gen: enabled/reachable/installed + room above the floor

  image-service) # start|stop — the comfyui service, through the supervisor
    case "${1:-}" in start|stop) ;; *) echo "usage: image-service start|stop" >&2; exit 2 ;; esac
    _call POST "/api/debug/image/service/$1" | _pp
    ;;

  image-provision) # [status] — download the catalog's image model and start comfyui (a
    # supervisor one-shot, ~16 GB the first time); `status` reads its state and log tail
    case "${1:-}" in
      "") _call POST /api/debug/image/provision | _pp ;;
      status) _call GET /api/debug/image/provision/status | _pp ;;
      *) echo "usage: image-provision [status]" >&2; exit 2 ;;
    esac
    ;;

  image-probe) # [--resolution tiny|small|medium|large] [--aspect A] [--seed N] [--model ID] "prompt" — one render, nothing stored
    # The progressive co-load test's instrument: run it tiny → small → medium → large and read each
    # result's free_before_gb / min_free_gb / peak_gb before trusting the catalog's coload_gb.
    RES="tiny" ASPECT="" SEED="" MODEL=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --resolution) RES="$2"; shift 2 ;;
        --aspect) ASPECT="$2"; shift 2 ;;
        --seed) SEED="$2"; shift 2 ;;
        --model) MODEL="$2"; shift 2 ;;
        --) shift; break ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) break ;;
      esac
    done
    body="$(RES="$RES" ASPECT="$ASPECT" SEED="$SEED" MODEL="$MODEL" PROMPT="$*" python3 -c '
import json, os
b = {"prompt": os.environ["PROMPT"] or "a red flower on a white table", "resolution": os.environ["RES"]}
if os.environ["ASPECT"]: b["aspect"] = os.environ["ASPECT"]
if os.environ["SEED"]: b["seed"] = int(os.environ["SEED"])
if os.environ["MODEL"]: b["model"] = os.environ["MODEL"]
print(json.dumps(b))')"
    _call POST /api/debug/image/probe "$body" | _pp
    ;;

  edit-probe) # [--resolution tiny|small|medium|large] [--seed N] [--model ID] --out out.png "prompt" first.png [ref.png [ref.png]] — one edit, nothing stored
    # The first image is the one edited (the output keeps its aspect); the rest are references.
    RES="small" SEED="" OUT="" MODEL=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --resolution) RES="$2"; shift 2 ;;
        --seed) SEED="$2"; shift 2 ;;
        --model) MODEL="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --) shift; break ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) break ;;
      esac
    done
    [ -n "$OUT" ] && [ $# -ge 2 ] || { echo "usage: debug-connect.sh edit-probe --out out.png \"prompt\" first.png [ref.png ...]" >&2; exit 2; }
    req="$(mktemp)"; res="$(mktemp)"
    # The request holds copies of the images: gone however this ends.
    trap 'rm -f "$req" "$res"' EXIT
    RES="$RES" SEED="$SEED" MODEL="$MODEL" python3 -c '
import base64, json, os, sys
b = {"prompt": sys.argv[1], "resolution": os.environ["RES"],
     "images_base64": [base64.b64encode(open(p, "rb").read()).decode() for p in sys.argv[2:]]}
if os.environ["SEED"]: b["seed"] = int(os.environ["SEED"])
if os.environ["MODEL"]: b["model"] = os.environ["MODEL"]
print(json.dumps(b))' "$@" > "$req"
    _call POST /api/debug/image/edit-probe "" "$req" > "$res" || { cat "$res"; exit 1; }
    python3 -c '
import base64, json, sys
out = json.load(open(sys.argv[1]))
png = out.pop("png_base64", None)
if not png:
    sys.exit("no picture came back: " + json.dumps(out))
open(sys.argv[2], "wb").write(base64.b64decode(png))
print(json.dumps(out))' "$res" "$OUT"
    ;;

  drop-cache) # [<id,id>] — release the page-cache copy of model weights (all models if omitted)
    q=""; [ -n "${1:-}" ] && q="?models=$1"
    _call POST "/api/debug/llm/drop-page-cache$q" | _pp
    ;;

  upstream-logs) # [<stream>] [--tail N] — the engine's OWN log; <stream> = upstream (default) or a model id
    stream=upstream
    case "${1:-}" in ""|--tail) ;; *) stream="$1"; shift ;; esac
    tail=400
    [ "${1:-}" = "--tail" ] && { tail="$2"; shift 2; }
    _call GET "/api/debug/llm/upstream-logs?stream=$stream&tail=$tail"
    ;;

  engine) # [next|current] — which local engine and Gufo build serves; a name switches the build
    case "${1:-}" in
      "") _call GET "/api/debug/llm/engine" | _pp ;;
      next|current)
        _call POST "/api/debug/llm/engine" "{\"engine\": \"gufo\", \"build\": \"$1\"}" | _pp ;;
      *) echo "usage: debug-connect.sh engine [next|current]" >&2; exit 2 ;;
    esac
    ;;

  props) # <model_id> — the engine's OWN build / n_ctx / total_slots (RESIDENT models only)
    m="${1:?usage: debug-connect.sh props <model_id>}"
    _call GET "/api/debug/llm/local-models/$m/props" | _pp
    ;;

  slots) # <model_id> — per-slot state; the ONLY reliable "is speculation drafting?" signal
    m="${1:?usage: debug-connect.sh slots <model_id>}"
    _call GET "/api/debug/llm/local-models/$m/slots" | _pp
    ;;

  spec-metrics|serving-metrics) # <model_id> — speculation AND prompt-cache reuse counters
    m="${1:?usage: debug-connect.sh spec-metrics <model_id>}"
    _call GET "/api/debug/llm/local-models/$m/metrics" | _pp
    ;;

  extra-args) # <model_id> [flag ...] — try engine launch flags live; no args CLEARS them
    m="${1:?usage: debug-connect.sh extra-args <model_id> [flag ...]}"; shift
    body="$(ARGS="$*" python3 -c 'import json,os,shlex
print(json.dumps({"args": shlex.split(os.environ["ARGS"])}))')"
    _call PUT "/api/debug/llm/local-models/$m/extra-args" "$body" | _pp
    ;;

  ctx) # <model_id> <tokens> — the served -c, re-stamped and applied on the model's next load
    m="${1:?usage: debug-connect.sh ctx <model_id> <tokens>}"
    n="${2:?usage: debug-connect.sh ctx <model_id> <tokens>}"
    _call PUT "/api/debug/llm/local-models/$m/context-window" "{\"context_window\": $n}" | _pp
    ;;

  prime) # <model_id> — run the real jerv prime and return elapsed_ms: the measurement instrument
    m="${1:?usage: debug-connect.sh prime <model_id>}"
    _call POST "/api/debug/llm/local-models/$m/prime" '{}' | _pp
    ;;

  # NB: the `-np` parallel-slot count has NO command here on purpose. Its route
  # (`PUT /api/settings/llm/local-models/{id}/parallel-slots`) is owner-authenticated, not a
  # capability-token route, so a debug token cannot set it — it is a PWA action (Settings →
  # LLM → On-box models). A speculative model is clamped to one slot in the config generator
  # regardless, so a stale override there cannot break it.

  metrics) _call GET /api/debug/host/metrics | _pp ;;  # host telemetry: GPU busy %, power, load

  llm) _call GET /api/debug/llm | _pp ;;

  llm-set) # <task> <provider:spec> [effort]
    task="${1:-}"; prov="${2:-}"; effort="${3:-}"
    [ -n "$task" ] && [ -n "$prov" ] || { echo "usage: debug-connect.sh llm-set <task> <provider> [effort]" >&2; exit 2; }
    body="$(TASK="$task" PROV="$prov" EFFORT="$effort" python3 - <<'PY'
import json, os
entry = {"provider": os.environ["PROV"]}
if os.environ.get("EFFORT"): entry["reasoning_effort"] = os.environ["EFFORT"]
print(json.dumps({"tasks": {os.environ["TASK"]: entry}}))
PY
)"
    _call PUT /api/debug/llm "$body" | _pp
    ;;

  load)   m="${1:?usage: debug-connect.sh load <model_id>}";   _call POST "/api/debug/llm/local-models/$m/load" | _pp ;;
  unload) m="${1:?usage: debug-connect.sh unload <model_id>}"; _call POST "/api/debug/llm/local-models/$m/unload" | _pp ;;
  install|uninstall) # <model_id> [cancel] — On-box models' Install/Uninstall: queue it for the next update
    m="${1:?usage: debug-connect.sh $cmd <model_id> [cancel]}"
    if [ "${2:-}" = cancel ]; then verb=DELETE; else verb=POST; fi
    _call "$verb" "/api/debug/llm/local-models/$m/$cmd" | _pp ;;
  task-stop) t="${1:?usage: debug-connect.sh task-stop <task_id>}"; _call POST "/api/debug/tasks/$t/stop" && echo "stopped" ;;

  replay) # --body-file f.json — multi-turn sitting replay against recorded tool results
    # Drives a jmolt sitting PAST its first move by feeding back the results the night
    # actually observed, so a prompt change can be measured against the decision it is meant
    # to affect. `tool-probe` returns one call and jmolt's opening move is pinned by the
    # prologue, so nothing later is reachable with it. Build the body with
    # scripts/jmolt-replay-build.py (it pulls a real sitting out of agent_turns).
    BODYFILE=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --body-file) BODYFILE="$2"; shift 2 ;;
        --) shift; break ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) break ;;
      esac
    done
    [ -n "$BODYFILE" ] || { echo "usage: debug-connect.sh replay --body-file <f.json>" >&2; exit 2; }
    _call POST /api/debug/replay "$(cat "$BODYFILE")" | _pp
    ;;

  panel-flash) # [--port /dev/ttyACM0] [--name Quorra] [--role jpet|display] [--board ID] [--erase] — flash a panel
    # Uses the network the owner asked this box to REMEMBER; a Wi-Fi password is never
    # taken from here, because it would then live in a debug transcript. Mints a fresh
    # device key and retires the ones it replaced — which the flash only started actually
    # doing with migration 0211; before that a re-flashed panel kept every key it had ever
    # been given, and they all still authenticated.
    #
    # --role decides whether this unit joins the twins' addressing. Defaults to `jpet`,
    # which is what every panel in the house is; `display` is an endpoint the owner
    # operates that no pet can reach.
    #
    # --board picks the image set and esptool's chip: `s3-amoled-18` (the default, every
    # jpet) or `c6-amoled-216` (the owner's C6 panel). The api refuses an unknown one.
    fport=""; fname=""; frole="jpet"; fboard="s3-amoled-18"; ferase="false"
    while [ $# -gt 0 ]; do
      case "$1" in
        --port) fport="$2"; shift 2 ;;
        --name) fname="$2"; shift 2 ;;
        --role) frole="$2"; shift 2 ;;
        --board) fboard="$2"; shift 2 ;;
        --erase) ferase="true"; shift ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
      esac
    done
    case "$frole" in
      jpet|display) ;;
      *) echo "--role must be jpet or display" >&2; exit 2 ;;
    esac
    body="$(P="$fport" N="$fname" R="$frole" B="$fboard" E="$ferase" python3 -c 'import json,os; print(json.dumps({"port": os.environ["P"], "name": os.environ["N"], "role": os.environ["R"], "board": os.environ["B"], "erase": os.environ["E"] == "true"}))')"
    _call POST /api/debug/endpoint/flash "$body" | _pp ;;

  panel-address) # why a panel is, or is not, reaching this box over the LAN
    _call GET /api/debug/endpoint/address | _pp ;;

  panel-console) # [--port /dev/ttyACM0] [--seconds N] [--no-reset] — a panel's own boot log
    # The owner has no terminal AND, before this, no way to hand over what a panel said:
    # the live console is owner-only in the PWA, so diagnosing a flashed unit meant asking
    # them to read lines back. Resets by default — a panel checks for firmware every 15
    # minutes, and a reset puts the whole boot in the first few seconds.
    cport=""; csecs="25"; creset="true"
    while [ $# -gt 0 ]; do
      case "$1" in
        --port) cport="$2"; shift 2 ;;
        --seconds) csecs="$2"; shift 2 ;;
        --no-reset) creset="false"; shift ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
      esac
    done
    _call GET "/api/debug/endpoint/console?port=$cport&seconds=$csecs&reset=$creset" | _pp ;;

  panel-heard) # [--now] — what each panel last HEARD, as a named table rather than a tuple
    # The decode ring is the only window onto recognition, and it rode here as a positional
    # `jsonb` tuple nobody could read without knowing its shape — which changed twice.
    # --now raises the counter first and waits a poll, so the ring is this minute's rather
    # than up to fifteen minutes old. A panel that is off never answers either way.
    if [ "${1:-}" = "--now" ]; then
      _call POST "/api/debug/endpoint/report-now" | _pp
      # Two polls' worth: the panel fetches settings every 3 s and then has to POST.
      sleep 8
    fi
    _call GET "/api/debug/endpoint/heard" | _pp ;;

  panel-reach) # [--now] — can each panel reach this box, and if not, why not
    # THE ROUTE THAT ANSWERS "WHY DID THE PET NOT ANSWER HER?". A request that dies on the
    # panel never arrives here, so the access log — a record of what WORKED — cannot show it;
    # the failures are exactly what is not in it. The panel keeps the reasons across the
    # outage and hands them over when it can speak again.
    # READ `stale_s` FIRST: a panel that has gone silent shows a HEALTHY row with an old
    # timestamp, because everything under it arrived by telemetry and telemetry is a POST.
    # --now is best-effort for the same reason: a panel that cannot reach the box cannot be
    # made to report, and then the stale row IS the answer.
    if [ "${1:-}" = "--now" ]; then
      _call POST "/api/debug/endpoint/report-now" | _pp
      sleep 8
    fi
    _call GET "/api/debug/endpoint/reach" | _pp ;;

  panel-report-now) # ask every panel to post its telemetry on its next poll (~3 s)
    # Raises a counter the settings poll carries; the panel posts when it CHANGES, so this
    # reaches each panel exactly once and leaves nothing to clear. It does NOT shorten the
    # fifteen-minute cycle — that interval is what makes a report at 6-7 s of uptime mean
    # "this panel just booted".
    _call POST "/api/debug/endpoint/report-now" | _pp ;;

  panel-list) _call GET /api/debug/panel | _pp ;;  # board, last pickup and published commands

  panel-cmd | panel-shot) # <device|c6> <command> [--arg k=v ...] [--confirm] | <device|c6> [out.png]
    # Queue one command through the box's debug relay, wait for the panel's answer and print
    # it. Exits non-zero if it was refused, expired, or the panel answered ok:false — so a
    # `reboot` that did not happen never reads as one that did (see `_call`).
    dev="${1:?usage: debug-connect.sh $cmd <device|c6> ...}"; shift
    if [ "$cmd" = "panel-shot" ]; then
      pcmd=screenshot; out="${1:-}"; [ $# -gt 0 ] && shift
    else
      pcmd="${1:?usage: debug-connect.sh panel-cmd <device|c6> <command> [--arg k=v] [--confirm]}"
      shift
    fi
    confirm=false; kvs=()
    while [ $# -gt 0 ]; do
      case "$1" in
        --arg) kvs+=("${2:?--arg needs k=v}"); shift 2 ;;
        --confirm) confirm=true; shift ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
      esac
    done
    dev=$(_panel_device "$dev") || exit 2
    body=$(CMD="$pcmd" CONFIRM="$confirm" python3 -c '
import json, os, sys
args = {}
for kv in sys.argv[1:]:
    k, sep, v = kv.partition("=")
    if not sep:
        sys.exit("--arg %r is not k=v" % kv)
    args[k] = int(v) if k in ("level", "x", "y", "value") else v
print(json.dumps({"command": os.environ["CMD"], "args": args,
                  "confirm": os.environ["CONFIRM"] == "true"}))
' "${kvs[@]+"${kvs[@]}"}") || exit 2
    # The refusal's body (needs_confirm, offline + last_seen_s, unknown_command + the list)
    # is the useful part, so it is printed rather than swallowed by the parse below.
    queued=$(_call POST "/api/debug/panel/$dev/command" "$body") || { printf '%s' "$queued" | _pp; exit 1; }
    rid=$(printf '%s' "$queued" | python3 -c 'import json,sys; print(json.load(sys.stdin)["request_id"])')
    # Long-poll in 20 s slices: each call stays under the tunnel's ~100 s edge limit, and the
    # request is dead within 60 s (uncollected) or 120 s (unanswered) whatever happens.
    st=queued; res=
    for _ in 1 2 3 4 5 6 7 8 9; do
      res=$(_call GET "/api/debug/panel/$dev/result/$rid?wait=20") || exit 1
      st=$(printf '%s' "$res" | python3 -c 'import json,sys; print(json.load(sys.stdin)["state"])')
      case "$st" in done | expired) break ;; esac
    done
    printf '%s' "$res" | _pp
    [ "$st" = "done" ] || { echo "request $rid: $st" >&2; exit 1; }
    ok=$(printf '%s' "$res" | python3 -c 'import json,sys; print((json.load(sys.stdin)["result"] or {}).get("ok"))')
    [ "$ok" = "True" ] || { echo "the panel answered ok:false" >&2; exit 1; }
    if [ "$cmd" = "panel-shot" ]; then
      out="${out:-panel-${rid:0:8}.png}"
      code=$(curl -sS -o "$out" -w '%{http_code}' -H "Authorization: Bearer $KEY" \
        "$BASE/api/debug/panel/$dev/screenshot/$rid.png")
      [ "$code" = "200" ] || { echo "HTTP $code fetching the screenshot" >&2; rm -f "$out"; exit 1; }
      echo "wrote $out" >&2
    fi
    ;;

  panel-notify) # <device|c6> "Title" [--body T] [--choice A]... [--image F] [--mode M] [--audio F | --say T] [--hide S] [--chime] [--sender S] [--no-wait]
    # Put a notice on the panel through the box (JPANEL_C6_PLAN.md §2) and, unless --no-wait,
    # wait for how it ends: answered (and with what), dismissed, or expired. A refusal is the
    # box's answer at the door, printed as it came, and exits non-zero.
    dev="${1:?usage: debug-connect.sh panel-notify <device|c6> \"Title\" [options]}"; shift
    title="${1:?usage: debug-connect.sh panel-notify <device|c6> \"Title\" [options]}"; shift
    nbody=; nimage=; nmode=auto; naudio=; nsay=; nhide=; nchime=false; nsender=debug; nwait=true
    nchoices=()
    while [ $# -gt 0 ]; do
      case "$1" in
        --body) nbody="$2"; shift 2 ;;
        --choice) nchoices+=("$2"); shift 2 ;;
        --image) nimage="$2"; shift 2 ;;
        --mode) nmode="$2"; shift 2 ;;
        --audio) naudio="$2"; shift 2 ;;
        --say) nsay="$2"; shift 2 ;;
        --hide) nhide="$2"; shift 2 ;;
        --chime) nchime=true; shift ;;
        --sender) nsender="$2"; shift 2 ;;
        --no-wait) nwait=false; shift ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
      esac
    done
    dev=$(_panel_device "$dev") || exit 2
    # The body is built in Python so a title with quotes, or a 2 MB picture, is never a shell
    # string; it goes to curl on stdin for the same reason (an argv has a size limit).
    payload=$(TITLE="$title" NBODY="$nbody" NIMAGE="$nimage" NMODE="$nmode" NAUDIO="$naudio" \
      NSAY="$nsay" NHIDE="$nhide" NCHIME="$nchime" NSENDER="$nsender" python3 -c '
import base64, json, os, sys
e = os.environ
body = {"title": e["TITLE"], "sender": e["NSENDER"], "chime": e["NCHIME"] == "true",
        "image_mode": e["NMODE"], "choices": sys.argv[1:]}
if e["NBODY"]:
    body["body"] = e["NBODY"]
if e["NHIDE"]:
    body["hide_after_s"] = int(e["NHIDE"])
if e["NSAY"]:
    body["say"] = e["NSAY"]
for key, path in (("image_b64", e["NIMAGE"]), ("audio_b64", e["NAUDIO"])):
    if path:
        with open(path, "rb") as f:
            body[key] = base64.b64encode(f.read()).decode()
print(json.dumps(body))
' "${nchoices[@]+"${nchoices[@]}"}") || exit 2
    out=$(printf '%s' "$payload" | curl -sS -X POST -H "Authorization: Bearer $KEY" \
      -H "Content-Type: application/json" --data-binary @- -w '\n%{http_code}' \
      "$BASE/api/debug/panel/$dev/notice") || exit 1
    code="${out##*$'\n'}"; out="${out%$'\n'*}"
    printf '%s' "$out" | _pp
    [ "$code" = "202" ] || { echo "HTTP $code: refused" >&2; exit 1; }
    [ "$nwait" = "true" ] || exit 0
    nid=$(printf '%s' "$out" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
    st=queued; res=
    # Twenty-second slices under the tunnel's edge limit; the question is answerable for
    # fifteen minutes, so give up long before that and say what it was.
    for _ in $(seq 1 15); do
      res=$(_call GET "/api/debug/panel/$dev/notice/$nid?wait=20") || exit 1
      st=$(printf '%s' "$res" | python3 -c 'import json,sys; print(json.load(sys.stdin)["state"])')
      case "$st" in answered | dismissed | expired) break ;; esac
    done
    printf '%s' "$res" | _pp
    echo "notice $nid: $st" >&2
    ;;

  ble-scan) # [seconds] — listen on the box's Bluetooth for Tiles (3-60 s, default 15)
    secs="${1:-15}"
    case "$secs" in *[!0-9]*|'') echo "usage: debug-connect.sh ble-scan [seconds]" >&2; exit 2 ;; esac
    _call POST /api/debug/ble/scan "{\"seconds\": $secs}" | _pp ;;

  ble-ring) # <tile name> — ring one of the owner's Tiles from the box, showing each step
    t="${1:?usage: debug-connect.sh ble-ring <tile name>}"
    _call POST /api/debug/ble/ring "$(python3 -c 'import json,sys; print(json.dumps({"tile": sys.argv[1]}))' "$t")" | _pp ;;

  sdr) _call GET /api/debug/sdr | _pp ;;   # is the USB radio there, and is anything holding it?
  sdr-sessions) _call GET /api/debug/sdr/sessions | _pp ;;  # which radios are held, and which the icon shows

  tune) # <MHz> [--seconds N] [--mode fm|nfm|wbfm|am|usb|lsb] [--gain G] [--no-transcribe]
    f="${1:?usage: debug-connect.sh tune <MHz> [--seconds N] [--mode M] [--gain G]}"; shift
    SECS=8; MODE=fm; G=; TR=true
    while [ $# -gt 0 ]; do
      case "$1" in
        --seconds) SECS="$2"; shift 2 ;;
        --mode) MODE="$2"; shift 2 ;;
        --gain) G="$2"; shift 2 ;;
        --no-transcribe) TR=false; shift ;;
        *) shift ;;
      esac
    done
    q="frequency_mhz=$f&seconds=$SECS&mode=$MODE&transcribe=$TR"
    [ -n "$G" ] && q="$q&gain=$G"
    _call POST "/api/debug/sdr/capture?$q" | _pp ;;

  sweep) # <startMHz> <stopMHz> [--seconds N] [--bin-khz K] [--gain G] [--channel-khz C]
         #                        [--csv] [--out DIR] [--no-wait]
    # A band sweep. TAKES THE RADIO for the duration, as a real lease — so it is refused
    # with a 409 while APRS is logging, and the omnibox shows it while it runs.
    #
    # The PNG and (with --csv) rtl_power's raw numbers are written to files and the JSON
    # names them, because both are megabytes of base64: printing them inline buries the
    # eight lines that are the actual result, and a terminal is not a place to read a
    # waterfall from. --csv exists because calibrating the detector against the
    # detector's own summary is circular — the first round of thresholds was set by
    # reading brightness off the PNG, which is not a measurement.
    a="${1:?usage: debug-connect.sh sweep <startMHz> <stopMHz> [--seconds N] [--bin-khz K]}"
    b="${2:?usage: debug-connect.sh sweep <startMHz> <stopMHz> [--seconds N] [--bin-khz K]}"
    shift 2
    SECS=60; BINK=5; G=; CHK=0; WAIT=1; CSV=0; OUTDIR="${TMPDIR:-/tmp}"
    while [ $# -gt 0 ]; do
      case "$1" in
        --seconds) SECS="$2"; shift 2 ;;
        --bin-khz) BINK="$2"; shift 2 ;;
        --gain) G="$2"; shift 2 ;;
        --channel-khz) CHK="$2"; shift 2 ;;   # how wide a signal is here; sizes `steady` too
        --out) OUTDIR="$2"; shift 2 ;;
        --csv) CSV=1; shift ;;
        --no-wait) WAIT=0; shift ;;
        *) shift ;;
      esac
    done
    q="start_mhz=$a&stop_mhz=$b&seconds=$SECS&bin_khz=$BINK&channel_khz=$CHK"
    [ -n "$G" ] && q="$q&gain=$G"
    [ "$CSV" = "1" ] && q="$q&include_csv=true"
    JOB=$(_call POST "/api/debug/sdr/sweep?$q" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("job_id",""))')
    [ -n "$JOB" ] || { echo "no job id — the sweep was refused" >&2; exit 1; }
    if [ "$WAIT" = "0" ]; then echo "$JOB"; exit 0; fi
    # Poll until it lands. The sweep holds the radio for `seconds`, so the deadline is
    # that plus slack for the retune settle before the first row.
    DEADLINE=$(( $(date +%s) + SECS + 90 ))
    while [ "$(date +%s)" -lt "$DEADLINE" ]; do
      OUT=$(_call GET "/api/debug/jobs/$JOB")
      ST=$(printf '%s' "$OUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("status",""))')
      [ "$ST" = "pending" ] || { printf '%s' "$OUT" | _sweep_out "$JOB" "$OUTDIR"; exit 0; }
      sleep 5
    done
    echo "sweep $JOB still pending after $((SECS + 90))s" >&2; exit 1 ;;

  radio) # <MHz> [--mode M] — start live listening; no MHz releases the radio
    if [ -n "${1:-}" ]; then
      f="$1"; shift; M=wbfm
      while [ $# -gt 0 ]; do case "$1" in --mode) M="$2"; shift 2 ;; *) shift ;; esac; done
      _call POST "/api/debug/sdr/listen?frequency_mhz=$f&mode=$M" | _pp
    else
      _call POST /api/debug/sdr/stop | _pp
    fi ;;

  soapy-probe) # [--serial S] [--mhz M] [--rate S/s] [--bins N] — F0's questions, asked of a dongle
    SER=; MHZ=10.0; RATE=256000; BINS=1024
    while [ $# -gt 0 ]; do
      case "$1" in
        --serial) SER="$2"; shift 2 ;;
        --mhz) MHZ="$2"; shift 2 ;;
        --rate) RATE="$2"; shift 2 ;;
        --bins) BINS="$2"; shift 2 ;;
        *) shift ;;
      esac
    done
    q="frequency_mhz=$MHZ&rate_hz=$RATE&bins=$BINS"
    [ -n "$SER" ] && q="$q&serial=$SER"
    _call POST "/api/debug/sdr/soapy-probe?$q" | _pp ;;

  spectrum-probe) # [--section ID | --from MHZ --to MHZ] [--seconds N] [--serial S]
    SEC=; FROM=; TO=; SECS=3; SER=
    while [ $# -gt 0 ]; do
      case "$1" in
        --section) SEC="$2"; shift 2 ;;
        --from) FROM="$2"; shift 2 ;;
        --to) TO="$2"; shift 2 ;;
        --seconds) SECS="$2"; shift 2 ;;
        --serial) SER="$2"; shift 2 ;;
        *) shift ;;
      esac
    done
    q="seconds=$SECS"
    [ -n "$SEC" ] && q="$q&section=$SEC"
    [ -n "$FROM" ] && q="$q&start_mhz=$FROM"
    [ -n "$TO" ] && q="$q&stop_mhz=$TO"
    [ -n "$SER" ] && q="$q&serial=$SER"
    _call POST "/api/debug/sdr/spectrum-probe?$q" | _pp ;;

  sdr-reset) # <serial> — re-enumerate one dongle, for one that has stopped answering
    ser="${1:?usage: debug-connect.sh sdr-reset <serial>}"
    _call POST "/api/debug/sdr/reset?serial=$ser" | _pp ;;

  refresh) # <service> — pull main and rebuild ONE service: the fast path for the sidecar
    svc="${1:?usage: debug-connect.sh refresh <service>}"
    _call POST "/api/debug/refresh?service=$svc" | _pp ;;
  refresh-status) # [tail] — that refresh's state + log tail
    _call GET "/api/debug/refresh/status?tail=${1:-200}" | _pp ;;

  backup) # take a full backup — the Data screen's "Back up everything", from here
    # The one that makes `update` survivable. Starts it only: the archive stays on the
    # box and there is no route here that reads it, because a token that could pull it
    # would be every note and attachment in one request. Poll `backup-status` and wait
    # for state=done, exit_code=0 — STARTING a backup is not HAVING one.
    _call POST "/api/debug/backup" | _pp ;;

  backup-status) # [tail] — that backup's state + log tail
    _call GET "/api/debug/backup/status?tail=${1:-200}" | _pp ;;

  update) # pull main, rebuild, restart — the Ops → Update button, from here
    # No ref to pass, deliberately: the supervisor builds whatever `main` is, so this
    # can only deploy what a merged PR already put there. Poll `update-status` for the
    # log tail and `version` for the git_sha actually serving — a restart and a rebuild
    # look identical until you read that.
    _call POST "/api/debug/update" | _pp ;;

  update-status) # [tail] — the running (or last) update's state and log tail
    _call GET "/api/debug/update/status?tail=${1:-200}" | _pp ;;

  update-runs) # [limit] — every past update, newest first, with its duration
    _call GET "/api/debug/update/runs?limit=${1:-20}" | _pp ;;

  update-steps) # [name] — one update's steps, slowest first (default: the newest run)
    name="${1:-}"
    if [ -z "$name" ]; then
      name="$(_call GET "/api/debug/update/runs?limit=1" \
        | python3 -c 'import json,sys; r=json.load(sys.stdin)["runs"]; print(r[0]["name"] if r else "")')"
      [ -n "$name" ] || { echo "no update runs on the box" >&2; exit 1; }
    fi
    _call GET "/api/debug/update/runs/$name/log?tail=1" | python3 -c '
import json, sys
body = json.load(sys.stdin)
run = body["run"]
print("%s  %s  exit=%s  total=%ss" % (run["name"], run["state"], run["exit_code"], run["duration_s"]))
for s in sorted(body["steps"], key=lambda s: -s["duration_s"]):
    print("%8.1fs  +%7.1fs  %s" % (s["duration_s"], s["offset_s"], s["line"][:110]))
' ;;

  listen-probe)
    mhz=""; mode="fm"; secs="5"; serial=""; gain=""; tr=""; band=""; ret=""
    # `$1` is already the first ARGUMENT here — the verb was shifted off above, which
    # is what every other option-taking command in this file assumes.
    while [ $# -gt 0 ]; do
      case "$1" in
        --mhz) mhz="$2"; shift 2 ;;
        --mode) mode="$2"; shift 2 ;;
        --seconds) secs="$2"; shift 2 ;;
        --serial) serial="$2"; shift 2 ;;
        --gain) gain="$2"; shift 2 ;;
        --transcribe) tr="true"; shift ;;
        --band) band="true"; shift ;;
        --retune-to) ret="$2"; shift 2 ;;
        *) shift ;;
      esac
    done
    [ -n "$mhz" ] || { echo "usage: debug-connect.sh listen-probe --mhz <MHz> [--mode fm] [--seconds 5] [--gain dB] [--serial S] [--transcribe] [--band] [--retune-to MHz]" >&2; exit 2; }
    q="mhz=$mhz&mode=$mode&seconds=$secs"
    [ -n "$serial" ] && q="$q&serial=$serial"
    [ -n "$gain" ] && q="$q&gain=$gain"
    [ -n "$tr" ] && q="$q&transcribe=true"
    [ -n "$band" ] && q="$q&band=true"
    [ -n "$ret" ] && q="$q&retune_to=$ret"
    _call POST "/api/debug/sdr/listen-probe?$q" | _pp
    ;;

  minecraft) # [status|start|stop|restart|logs [N]|console "<cmd>"|snapshot [label]|snapshots|props|set-prop K V|version [true]|update|probe-pack [remove]|worlds|test-world SLOT SEED|test-reset SLOT MODE [SEED]|load SLOT]
    # The Bedrock server (MINECRAFT_BEDROCK_PLAN §3a). Game-scoped: no shell, no world
    # download; `stop`/`save` are refused on the console — use stop/snapshot here.
    sub="${1:-status}"; [ "$#" -gt 0 ] && shift
    case "$sub" in
      status) _call GET /api/debug/minecraft | _pp ;;
      start|stop|restart) _call POST "/api/debug/minecraft/$sub" | _pp ;;
      logs) _call GET "/api/debug/minecraft/logs?tail=${1:-200}" | _pp ;;
      console)
        c="${1:?usage: debug-connect.sh minecraft console \"<command>\" [wait_s]}"
        _call POST /api/debug/minecraft/console \
          "$(python3 -c 'import json,sys; print(json.dumps({"command": sys.argv[1], "wait_s": float(sys.argv[2])}))' "$c" "${2:-3}")" | _pp ;;
      snapshot)
        _call POST /api/debug/minecraft/snapshot \
          "$(python3 -c 'import json,sys; print(json.dumps({"label": sys.argv[1]}))' "${1:-}")" | _pp ;;
      snapshots) _call GET /api/debug/minecraft/snapshots | _pp ;;
      props) _call GET /api/debug/minecraft/properties | _pp ;;
      version) _call GET "/api/debug/minecraft/version?refresh=${1:-false}" | _pp ;;
      update) _call POST /api/debug/minecraft/update | _pp ;;  # backup, install latest, restart
      probe-pack) # [install|remove] — the bundled M0 probe pack; restarts the server
        if [ "${1:-install}" = remove ]; then b='{"install": false}'; else b='{"install": true}'; fi
        _call POST /api/debug/minecraft/probe-pack "$b" | _pp ;;
      set-prop)
        k="${1:?usage: debug-connect.sh minecraft set-prop <key> <value|null>}"
        body="$(python3 -c 'import json,sys; v=sys.argv[2]; print(json.dumps({"set": {sys.argv[1]: None if v == "null" else v}}))' "$k" "${2:-null}")"
        _call PUT /api/debug/minecraft/properties "$body" | _pp ;;
      worlds) _call GET /api/debug/minecraft/worlds | _pp ;;
      test-world) # SLOT SEED — a test world (crash site armed) in an empty slot (§SW4)
        s="${1:?usage: debug-connect.sh minecraft test-world <slot> <seed>}"
        _call POST "/api/debug/minecraft/test-worlds/$s" \
          "$(python3 -c 'import json,sys; print(json.dumps({"seed": sys.argv[1]}))' "${2:?seed}")" | _pp ;;
      test-reset) # SLOT same_seed|new_seed|empty [SEED] — only a test world
        s="${1:?usage: debug-connect.sh minecraft test-reset <slot> <mode> [seed]}"
        _call POST "/api/debug/minecraft/test-worlds/$s/reset" \
          "$(python3 -c 'import json,sys; print(json.dumps({"mode": sys.argv[1], "seed": sys.argv[2] or None}))' "${2:?mode}" "${3:-}")" | _pp ;;
      load) _call POST "/api/debug/minecraft/worlds/${1:?usage: debug-connect.sh minecraft load <slot>}/load" | _pp ;;
      *) echo "unknown minecraft subcommand: $sub" >&2; exit 2 ;;
    esac
    ;;

  rpg-pack) # DIR — load a private RPG pack directory from its pack.json manifest
    dir="${1:?usage: debug-connect.sh rpg-pack <dir>}"
    # Every file is checked and read before anything is sent, so a typo can't half-load a pack.
    plan="$(python3 -I - "$dir" <<'PY'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
manifest = root / "pack.json"
if not manifest.is_file():
    sys.exit(f"no pack.json in {root}")
try:
    doc = json.loads(manifest.read_text(encoding="utf-8"))
except ValueError as exc:
    sys.exit(f"pack.json is not JSON: {exc}")
routes = {"rules": "/api/debug/rpg/rules", "books": "/api/debug/rpg/books",
          "settings": "/api/debug/rpg/settings"}
if not isinstance(doc, dict) or not doc or set(doc) - set(routes):
    sys.exit("pack.json holds only rules, books and settings, each a list of file names")
lines = []
for kind in routes:
    files = doc.get(kind, [])
    if not isinstance(files, list) or not all(isinstance(f, str) and f for f in files):
        sys.exit(f"pack.json: {kind} is a list of file names")
    for name in files:
        path = (root / name).resolve()
        # A manifest names files in its own directory, never one elsewhere on the machine.
        if root not in path.parents or not path.is_file() or "\t" in name or "\n" in name:
            sys.exit(f"pack.json: {name} is not a file inside {root}")
        try:
            text = path.read_text(encoding="utf-8")
            if kind == "books":
                json.loads(text)
        except ValueError as exc:
            sys.exit(f"pack.json: {name} does not read as {'JSON' if kind == 'books' else 'UTF-8'}: {exc}")
        lines.append(f"{kind}\t{routes[kind]}\t{path}")
if not lines:
    sys.exit("pack.json names no files")
print("\n".join(lines))
PY
)" || exit 2
    body="$(mktemp)"
    trap 'rm -f "$body"' EXIT
    loaded=0
    while IFS=$'\t' read -r kind route path; do
      [ -n "$kind" ] || continue
      # A book is the route's own JSON; a rules or setting pack is YAML sent as {text}.
      python3 -I - "$kind" "$path" "$body" <<'PY' || exit 2
import json, sys
kind, src, out = sys.argv[1:]
text = open(src, encoding="utf-8").read()
if kind == "books":
    json.loads(text)
    open(out, "w", encoding="utf-8").write(text)
else:
    json.dump({"text": text}, open(out, "w", encoding="utf-8"))
PY
      if ! out="$(_call POST "$route" "" "$body")"; then
        echo "$out" | _pp
        echo "refused: $kind $(basename "$path") ($loaded loaded before it)" >&2
        exit 1
      fi
      id="$(printf '%s' "$out" | python3 -I -c 'import json,sys; d=json.load(sys.stdin); print(d.get("id") or d.get("book") or "?")')"
      echo "loaded $kind $id ($(basename "$path"))"
      loaded=$((loaded + 1))
    done <<< "$plan"
    echo "$loaded item(s) loaded"
    ;;

  puppet-draw) # [--model ID] [--seed N] [--out p.svg] "words" — one unsaved drawing, polled
    MODEL="" SEED="" OUT=""
    while [ "${1:-}" != "" ]; do
      case "$1" in
        --model) MODEL="$2"; shift 2 ;;
        --seed) SEED="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --) shift; break ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) break ;;
      esac
    done
    [ $# -ge 1 ] || { echo "usage: debug-connect.sh puppet-draw [--model ID] [--seed N] [--out p.svg] \"words\"" >&2; exit 2; }
    body="$(MODEL="$MODEL" SEED="$SEED" WORDS="$*" python3 -c '
import json, os
b = {"words": os.environ["WORDS"]}
if os.environ["MODEL"]: b["model"] = os.environ["MODEL"]
if os.environ["SEED"]: b["seed"] = int(os.environ["SEED"])
print(json.dumps(b))')"
    res="$(mktemp)"; trap 'rm -f "$res"' EXIT
    _call POST /api/debug/puppets/draw "$body" > "$res" || { cat "$res"; exit 1; }
    id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$res")"
    while :; do
      sleep 5
      _call GET "/api/debug/puppets/draw/$id" "" > "$res" || { cat "$res"; exit 1; }
      state="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["status"]); print("%ss, %s chars written" % (d["seconds"], d["written"]), file=sys.stderr)' "$res")"
      [ "$state" = "drawing" ] || break
    done
    OUT="$OUT" python3 -c '
import json, os, sys
d = json.load(open(sys.argv[1]))
svg, rig = d.pop("svg", ""), d.pop("rig", "")
if os.environ["OUT"] and svg:
    open(os.environ["OUT"], "w").write(svg)
    d["written_to"] = os.environ["OUT"]
print(json.dumps(d, indent=2))' "$res"
    ;;

  raw) # METHOD PATH [JSON_BODY] — escape hatch for anything not wrapped above
    method="${1:?usage: debug-connect.sh raw <METHOD> <path> [body]}"
    path="${2:?usage: debug-connect.sh raw <METHOD> <path> [body]}"
    _call "$method" "$path" "${3:-}" | _pp
    ;;

  help|-h|--help) usage 0 ;;
  *) echo "unknown command: $cmd" >&2; usage 2 ;;
esac

#!/bin/sh
# GUFO_ENGINE_PLAN G0: stock Gufo measured on this box, run by the supervisor's `gufo-probe`
# one-shot (supervisor/src/supervisor/gateway.py `_gufo_probe_command`), which has already
# stopped the LLM engine and puts it back when this exits. POSIX sh: it runs in docker:cli.
#
# It serves the box's installed q8e Q4 shard 1 through a link in a scratch folder beside
# shard 2 (stock Gufo's split reader needs the whole set; it reads the shipped IQ4_NL engram
# from shard 2, since the Q8 table needs P3) and the BF16 projector Gufo pins. Missing files
# are fetched at the pinned revision and removed afterwards unless $1 is 1.
#
# Every finding is a `[gufo-probe] RESULT <name> <json>` line; the debug route parses them.
# Stage g1 (G1's on-box exit) shares the scratch set-up below and then runs
# deploy/gufo-probe-g1.sh against our patched image instead of the stock measurements;
# stage p4 runs only that script's GPU tests and its K/V type agreement and speed checks.
#
#   sh src/deploy/gufo-probe-inner.sh <keep scratch: 0|1> [stage: g0|g1|p4]
set -u

KEEP="${1:-0}"
STAGE="${2:-g0}"
case "$STAGE" in g0|g1|p4) ;; *) echo "[gufo-probe] unknown stage" >&2; exit 64 ;; esac
log() { echo "[gufo-probe] $*"; }
result() { echo "[gufo-probe] RESULT $1 $2"; }

REPO=unsloth/Qwen4-35B-A3B-GGUF
# The catalog's pin (local_catalog._QWEN4_HF_REVISION), which is also the one Gufo's lock names.
REV=400b9113d44de8dfb8541a690aebbeaf8f597d3b
QUANT=UD-Q4_K_XL
S1=Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf
S2=Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf
MMPROJ=mmproj-BF16.gguf
# SHA-256 from Gufo's models.lock.json at the pinned image's release (v0.43.0).
LOCK_S1=df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6
LOCK_S2=419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4
LOCK_MMPROJ=db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e

MODELS=local-models
Q8E=qwen4-35b-a3b-q8e
PLAIN=qwen4-35b-a3b
SCRATCH_NAME=.gufo-probe
SCRATCH="$MODELS/$SCRATCH_NAME"
SERVE=jbrain-gufo-probe-serve
RUN=jbrain-gufo-probe-run
DL=jbrain-gufo-probe-download
CLIENT=jbrain-gufo-probe-client
LLAMA=jbrain-gufo-probe-llama
GPUTESTS=jbrain-gufo-probe-gputests
# G1's weight-digest cache, so a second start of the patched image can skip the full hash.
CACHE_VOLUME="${COMPOSE_PROJECT_NAME:-jbrain}_gufo_probe_cache"
URL="http://$SERVE:8080"
CONTEXT=1048576
# A 1M-token prompt is about 4-5 MB of text; Gufo's default body cap is far smaller.
MAX_BODY=67108864
# The download step, pinned like the Gufo image so it cannot drift between runs.
PY_IMAGE=python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34
HF_HUB=huggingface_hub==2.8.0
# The supervisor reaps a one-shot at 6 h without running this script's trap, so the run
# ends itself first: no load attempt starts with under an hour left, and the request
# checks are cut off 10 minutes before the deadline.
DEADLINE=${GUFO_PROBE_DEADLINE:-$(( $(date +%s) + 5 * 3600 + 30 * 60 ))}
LOAD_WAIT_S=1200
left() { echo $(( DEADLINE - $(date +%s) )); }
# Output from the third-party image is indented, so nothing it prints can pass for one of
# this script's RESULT or gpu_mem lines.
quote() { sed 's/^/  | /'; }

compose() { docker compose --profile gufo-probe "$@"; }
gufo() { compose run --rm --no-deps -T --name "$RUN" gufo-probe "$@"; }
client() { compose run --rm --no-deps -T --name "$CLIENT" gufo-probe-client "$@"; }

gpu_mem() {
  for f in /sys/class/drm/card*/device/mem_info_gtt_used \
           /sys/class/drm/card*/device/mem_info_vram_used; do
    [ -r "$f" ] && log "$1 ${f##*/}=$(cat "$f")"
  done
  return 0
}

cleanup() {
  docker rm -f "$SERVE" "$RUN" "$DL" "$CLIENT" "$LLAMA" "$GPUTESTS" >/dev/null 2>&1 || true
  docker volume rm "$CACHE_VOLUME" >/dev/null 2>&1 || true
  if [ "$KEEP" = 1 ]; then
    log "keeping $SCRATCH for a rerun"
  else
    rm -rf "$SCRATCH"
    log "removed $SCRATCH"
  fi
}
trap cleanup EXIT
docker rm -f "$SERVE" "$RUN" "$DL" "$CLIENT" "$LLAMA" "$GPUTESTS" >/dev/null 2>&1 || true

if [ ! -f "$MODELS/$Q8E/$QUANT/$S1" ]; then
  log "$Q8E is not installed; install it from the PWA first"
  exit 2
fi
ENGRAM=$(find "$MODELS/$Q8E" -name '*engram-Q8_0.gguf_file' | head -n 1)
if [ -z "$ENGRAM" ]; then
  log "$Q8E has no Q8_0 engram file; reinstall it from the PWA"
  exit 2
fi

log "pulling the pinned Gufo image"
compose pull gufo-probe || { log "could not pull the Gufo image"; exit 3; }

# Relative links, so they resolve inside the containers' /models as on the host.
mkdir -p "$SCRATCH/$QUANT" "$SCRATCH/mmproj"
ln -sfn "../../$Q8E/$QUANT/$S1" "$SCRATCH/$QUANT/$S1"
if [ ! -e "$SCRATCH/$QUANT/$S2" ] && [ -f "$MODELS/$PLAIN/$QUANT/$S2" ]; then
  ln -sfn "../../$PLAIN/$QUANT/$S2" "$SCRATCH/$QUANT/$S2"
fi
want=""
[ -e "$SCRATCH/$QUANT/$S2" ] || want="$want $QUANT/$S2"
[ -f "$SCRATCH/mmproj/$MMPROJ" ] || want="$want $MMPROJ"
if [ -n "$want" ]; then
  log "fetching$want at $REV (shard 2 is 11.5 GB, the projector 0.9 GB)"
  # $PWD: the daemon resolves -v on the host, where the project dir has the same path.
  # Through `quote` like every other third-party output; the pipeline hides the exit
  # status, so success is a marker file.
  rm -f "$SCRATCH/.dl-ok"
  { docker run --rm --name "$DL" -e REPO="$REPO" -e REV="$REV" -e WANT="$want" \
    -e HF_HUB="$HF_HUB" -v "$PWD/$SCRATCH/dl:/out" "$PY_IMAGE" sh -c \
    'pip install --quiet "$HF_HUB" && hf download "$REPO" $WANT --revision "$REV" --local-dir /out' \
    && : > "$SCRATCH/.dl-ok"; } 2>&1 | quote
  [ -f "$SCRATCH/.dl-ok" ] || { log "download failed"; exit 4; }
  rm -f "$SCRATCH/.dl-ok"
  [ -f "$SCRATCH/dl/$QUANT/$S2" ] && mv "$SCRATCH/dl/$QUANT/$S2" "$SCRATCH/$QUANT/$S2"
  [ -f "$SCRATCH/dl/$MMPROJ" ] && mv "$SCRATCH/dl/$MMPROJ" "$SCRATCH/mmproj/$MMPROJ"
  rm -rf "$SCRATCH/dl"
fi

hash_of() { sha256sum "$1" | cut -d' ' -f1; }
result hashes "{\"shard1\":\"$(hash_of "$SCRATCH/$QUANT/$S1")\",\"shard1_lock\":\"$LOCK_S1\",\"shard2\":\"$(hash_of "$SCRATCH/$QUANT/$S2")\",\"shard2_lock\":\"$LOCK_S2\",\"mmproj\":\"$(hash_of "$SCRATCH/mmproj/$MMPROJ")\",\"mmproj_lock\":\"$LOCK_MMPROJ\"}"

header=$(client header "/models/$Q8E/$QUANT/$S1" "/models/${ENGRAM#"$MODELS"/}")
echo "$header"
native=$(echo "$header" | sed -n 's/.*\.context_length": \([0-9][0-9]*\).*/\1/p' | head -n 1)
YARN=""
if [ -z "$native" ] || [ "$native" -lt "$CONTEXT" ]; then
  YARN="--enable-yarn"
fi
log "native context ${native:-unknown}; serving $CONTEXT ${YARN:-without YaRN}"

if [ "$STAGE" != g0 ]; then
  . "$(dirname "$0")/gufo-probe-g1.sh"
  exit "$g1_rc"
fi

log "gufo diagnose"
{ gufo gufo diagnose --json || log "diagnose exited $?"; } 2>&1 | quote

MODEL="/models/$SCRATCH_NAME/$QUANT/$S1"
log "gufo bench (AR, stock Q4 files)"
{ gufo gufo bench -m "$MODEL" -p 2048 -n 128 -d 0,8192,32768 -r 2 || log "bench exited $?"; } 2>&1 | quote

# Bench results depend on the power limit and shader clocks, so both go with them.
for f in /sys/class/drm/card*/device/hwmon/hwmon*/power1_cap \
         /sys/class/drm/card*/device/pp_dpm_sclk; do
  [ -r "$f" ] && log "power ${f##*/}: $(tr '\n' ' ' < "$f")"
done
comfy=$(docker ps --filter name=comfyui --format '{{.Status}}' | head -n 1)
result comfyui "{\"status\":\"${comfy:-not running}\"}"
gpu_mem before_serve

# The largest session count that loads at 1M (FitSessions refuses what cannot fit).
served=""
for n in 14 8 4 2 1; do
  if [ "$(left)" -lt 3600 ]; then
    log "out of time before trying $n sessions"
    break
  fi
  docker rm -f "$SERVE" >/dev/null 2>&1 || true
  log "gufo serve: $n sessions x $CONTEXT"
  compose run -d --no-deps --name "$SERVE" gufo-probe gufo serve \
    --host 0.0.0.0 --port 8080 --max-request-bytes "$MAX_BODY" llm \
    --model "$MODEL" --mmproj "/models/$SCRATCH_NAME/mmproj/$MMPROJ" \
    --served-model-name probe --sessions "$n" --context "$CONTEXT" $YARN \
    --speculative mtp >/dev/null || continue
  waited=0
  while [ "$waited" -lt "$LOAD_WAIT_S" ]; do
    if [ "$(docker inspect -f '{{.State.Running}}' "$SERVE" 2>/dev/null)" != "true" ]; then
      break
    fi
    if client ready "$URL" >/dev/null 2>&1; then
      served="$n"
      break
    fi
    sleep 15
    waited=$((waited + 15))
  done
  [ -n "$served" ] && break
  log "did not load at $n sessions:"
  docker logs --tail 40 "$SERVE" 2>&1 | quote
done
if [ -z "$served" ]; then
  result serve '{"sessions":null}'
  exit 5
fi
result serve "{\"sessions\":$served,\"context\":$CONTEXT,\"yarn\":\"$YARN\"}"
gpu_mem loaded
docker logs "$SERVE" 2>&1 | grep -E 'event=|queue_budget|shared_state|session|error|warn' | tail -n 150 | quote

rc=0
budget=$(( $(left) - 600 ))
[ "$budget" -gt 60 ] || budget=60
log "request checks get ${budget}s"
timeout "$budget" docker compose --profile gufo-probe run --rm --no-deps -T --name "$CLIENT" \
  gufo-probe-client serve "$URL" || rc=$?
gpu_mem after_requests
log "server log since load (errors and events):"
docker logs "$SERVE" 2>&1 | grep -E 'event=|error|warn|exhausted' | tail -n 60 | quote
exit $rc

# GUFO_ENGINE_PLAN G1's on-box exit, sourced by deploy/gufo-probe-inner.sh (stages g1 and p4) once the
# scratch set (shard 1 linked, shard 2, the BF16 projector) is in place. POSIX sh, docker:cli.
#
# It builds our patched image (deploy/Dockerfile.gufo) and its GPU-test image from this box's
# checked-out source, runs Gufo's own GPU tests against our patches, then serves the patched
# engine beside the stock one to check, in order:
#   - the ROCm runtime the running process loaded is the patched one the build named;
#   - P1-P3 change no token: greedy output of the patched build (F16, reading shard 2's IQ4_NL
#     table through --ngram-table) equals the stock build's on fixed prompts that run past
#     several pooled-key blocks, resume from a cache restore and include an image;
#   - a second start reuses the weight-digest cache;
#   - P4: q8_0 greedy agreement with F16 on the same prompts, beside llama.cpp's own q8_0-vs-F16
#     agreement measured here, then the same for the other q8 types (patch 0005: q8_fit, q8_mix,
#     q8_mix_fit); prefill and decode at 32k against F16, per type;
#   - the 2M x 14 x 1M load with the projector and the Q8 engram, its pool, and needles at
#     128k, 512k and 1M; an image against a pool full of idle cached conversations;
#   - last, the throwaway every-extension build.
# Every check reports a RESULT line; a failed one does not stop the later ones. Stage p4
# runs only the GPU tests (which cover every K/V type's kernels) and the P4 agreement and
# speed checks, for a rerun of them alone.

g1_rc=0
PATCHED_IMAGE=jbrain2-gufo:local
MAX_BODY_G1=134217728
STOCK_MODEL="/models/$SCRATCH_NAME/$QUANT/$S1"
SHARD2_TABLE="/models/$SCRATCH_NAME/$QUANT/$S2"
MMPROJ_PATH="/models/$SCRATCH_NAME/mmproj/$MMPROJ"
Q8_ENGRAM="/models/${ENGRAM#"$MODELS"/}"
# The plain model llama.cpp measures its own q8_0 agreement on: its shard 2 carries the
# IQ4_NL table, which stays on the CPU (the tensor exceeds Vulkan's 4 GiB binding limit).
LLAMA_MODEL="/models/$PLAIN/$QUANT/$S1"
LLAMA_IMAGE=jbrain2-flash-next:local
LLAMA_BINARY=/opt/llama.cpp/bin/llama-server
# Small serves for the token checks: two sessions, a 128k window, a pool that holds both.
SMALL="--sessions 2 --context 131072"
SMALL_POOL="--shared-state-tokens 262144"
# The q8 types past q8_0 (patch 0005), each measured against F16 as q8_0 is.
Q8_VARIANTS="q8_fit q8_mix q8_mix_fit"

g1_fail() { g1_rc=1; log "FAILED: $*"; }

# Seconds a long step may take and still leave the trap time to clean up before the
# reaper's 6 h (which removes only the containers, not the scratch, volume or images).
budget() {
  _b=$(( $(left) - 1800 ))
  [ "$_b" -gt 60 ] || _b=60
  echo "$_b"
}

# A timed `client` run: `timeout` stops the compose CLI, not the container it started,
# and a leftover would hold the name every later `client` call uses.
client_timed() {
  _crc=0
  timeout "$(budget)" docker compose --profile gufo-probe run --rm --no-deps -T \
    --name "$CLIENT" gufo-probe-client "$@" || _crc=$?
  docker rm -f "$CLIENT" >/dev/null 2>&1 || true
  return "$_crc"
}

# Starts $SERVE from compose service $1 with `gufo serve … llm` and the rest, and waits for
# /ready. 0 when it serves; otherwise its log is shown and the container removed.
serve_up() {
  _svc="$1"
  shift
  if [ "$(left)" -lt 2400 ]; then
    log "out of time before serving $_svc"
    return 1
  fi
  docker rm -f "$SERVE" >/dev/null 2>&1 || true
  log "serve ($_svc): $*"
  compose run -d --no-deps --name "$SERVE" "$_svc" gufo serve \
    --host 0.0.0.0 --port 8080 --max-request-bytes "$MAX_BODY_G1" llm "$@" >/dev/null \
    || { log "could not start $_svc"; return 1; }
  _waited=0
  while [ "$_waited" -lt "$LOAD_WAIT_S" ]; do
    if [ "$(docker inspect -f '{{.State.Running}}' "$SERVE" 2>/dev/null)" != "true" ]; then
      break
    fi
    if client ready "$URL" >/dev/null 2>&1; then
      return 0
    fi
    sleep 10
    _waited=$((_waited + 10))
  done
  log "did not serve:"
  docker logs --tail 40 "$SERVE" 2>&1 | quote
  docker rm -f "$SERVE" >/dev/null 2>&1 || true
  return 1
}

# The load line Gufo prints when it is ready, for its elapsed time.
load_ms() {
  docker logs "$SERVE" 2>&1 | sed -n 's/.*event=load_completed.* elapsed_ms=\([0-9]*\).*/\1/p' \
    | tail -n 1
}

# Greedy answers to the fixed prompts, kept in the scratch folder for `client compare`.
greedy() {
  _tag="$1"
  shift
  client_timed greedy "$URL" "$_tag" "$@" > "$SCRATCH/greedy-$_tag.log" 2>&1 || true
  cat "$SCRATCH/greedy-$_tag.log"
}

stop_serve() { docker rm -f "$SERVE" >/dev/null 2>&1 || true; }

# Runs a command with only the end of its output shown, indented, and returns its status (a
# pipeline's own status is the last command's, so the command's goes through a file).
# Only the end: the status route reads a bounded tail, and a build's thousands of lines
# would push this run's results out of it.
quiet() {
  _rcf="$SCRATCH/.rc"
  rm -f "$_rcf"
  { "$@"; echo "$?" > "$_rcf"; } 2>&1 | tail -n 60 | quote
  _rc=$(cat "$_rcf" 2>/dev/null || echo 1)
  rm -f "$_rcf"
  return "$_rc"
}

docker volume rm "$CACHE_VOLUME" >/dev/null 2>&1 || true
# A kept scratch folder holds the last run's answers; a step that fails this time must not
# be compared on them.
rm -f "$SCRATCH"/greedy-*.log "$SCRATCH/bench.log" "$SCRATCH/gputests.log"

# --- build ---------------------------------------------------------------------------------

log "building the patched Gufo image and its GPU tests from this checkout"
started=$(date +%s)
build_rc=0
# This re-tags jbrain2-gufo:local from this checkout, the same image an update builds.
quiet timeout "$(budget)" docker compose --profile gufo build gufo || build_rc=$?
engine_s=$(( $(date +%s) - started ))
tests_rc=0
quiet timeout "$(budget)" docker compose --profile gufo-probe build gufo-gputests || tests_rc=$?
result build "{\"engine_rc\":$build_rc,\"engine_s\":$engine_s,\"gputests_rc\":$tests_rc,\"total_s\":$(( $(date +%s) - started ))}"
if [ "$build_rc" -ne 0 ]; then
  g1_fail "the patched image did not build"
  g1_rc=6
  result g1 "{\"rc\":$g1_rc}"
  return 0
fi
# Fixed reads of our own image, with nothing it does not need.
inspect() { docker run --rm --network none --cap-drop ALL --read-only "$@"; }
source_line=$(inspect --entrypoint cat "$PATCHED_IMAGE" /opt/gufo-source.txt 2>/dev/null | head -n 1)
want_rocr=$(inspect --entrypoint cat "$PATCHED_IMAGE" /opt/gufo-rocr.txt 2>/dev/null | head -n 1)
log "patched source: $source_line"

# --- Gufo's GPU tests ------------------------------------------------------------------------

if [ "$STAGE" = p4 ]; then
  log "stage p4: stock, restart, full loads, pool image and every-extension build skipped"
fi
if [ "$tests_rc" -eq 0 ]; then
  log "Gufo's qwen4exp GPU tests"
  rm -f "$SCRATCH/.gt-rc"
  { timeout "$(budget)" docker compose --profile gufo-probe run --rm --no-deps -T \
      --name "$GPUTESTS" gufo-gputests; echo "$?" > "$SCRATCH/.gt-rc"; } \
    2>&1 | tee "$SCRATCH/gputests.log" | quote
  gt_rc=$(cat "$SCRATCH/.gt-rc" 2>/dev/null || echo 1)
  summary=$(grep -c '] passed in' "$SCRATCH/gputests.log" || true)
  failed=$(grep '] failed in' "$SCRATCH/gputests.log" | sed 's/^\[\([^]]*\)\].*/\1/' | tr '\n' ' ')
  result gputests "{\"rc\":$gt_rc,\"passed\":${summary:-0},\"failed\":\"${failed% }\"}"
  docker rm -f "$GPUTESTS" >/dev/null 2>&1 || true
  [ "$gt_rc" -eq 0 ] || g1_fail "GPU tests"
else
  result gputests '{"rc":null,"error":"the GPU-test image did not build"}'
  g1_fail "the GPU-test image did not build"
fi

# --- P1-P3 change no token: stock against patched, both F16 on shard 2's table ---------------

if [ "$STAGE" = g1 ]; then
  if serve_up gufo-probe --model "$STOCK_MODEL" --mmproj "$MMPROJ_PATH" --served-model-name probe \
      $SMALL --speculative mtp; then
    greedy stock --image --many
  else
    g1_fail "the stock image did not serve"
  fi
  stop_serve
fi

if serve_up gufo-probe-patched --model "$STOCK_MODEL" --ngram-table "$SHARD2_TABLE" \
    --mmproj "$MMPROJ_PATH" --served-model-name probe $SMALL $SMALL_POOL --kv-type f16 \
    --speculative mtp; then
  # The library the running process mapped, against the one the build put in the wrapper.
  got_rocr=$(docker exec "$SERVE" sh -c 'cat /proc/[0-9]*/maps 2>/dev/null' \
    | grep -o '/nix/store/[^ ]*/lib/libhsa-runtime64[^ ]*' | sort -u | head -n 1)
  rocr_ok=false
  case "$got_rocr" in "${want_rocr:-none}"/lib/*) rocr_ok=true ;; esac
  result rocr "{\"expected\":\"$want_rocr\",\"loaded\":\"$got_rocr\",\"patched\":$rocr_ok}"
  [ "$rocr_ok" = true ] || g1_fail "the loaded ROCm runtime is not the patched one"
  greedy patched-f16 --image --many
  stop_serve
else
  g1_fail "the patched image did not serve"
fi

if [ "$STAGE" = g1 ]; then
  # A second start reuses the saved weight digests. Gufo hashes the weights only when its disk
  # prompt cache is on (qwen4exp runner.cpp: the fingerprint is taken for --cache-disk or TP),
  # so this pair turns it on, in /tmp, kept apart from the token checks above. StoreDigest
  # writes a temp file and renames it, so a digest reused rather than rewritten keeps its inode.
  DISK="--cache-disk /tmp/gufo-disk --cache-disk-bytes 1073741824"
  digest_inodes() {
    inspect -v "$CACHE_VOLUME:/c:ro" --entrypoint sh "$PATCHED_IMAGE" \
      -c 'stat -c %i /c/gufo/gguf-sha256-v1/* 2>/dev/null' 2>/dev/null | sort | tr '\n' ' '
  }
  restart_ok=false
  if serve_up gufo-probe-patched --model "$STOCK_MODEL" --ngram-table "$SHARD2_TABLE" \
      --served-model-name probe $SMALL $SMALL_POOL --kv-type f16 $DISK; then
    first_ms=$(load_ms)
    stop_serve
    before=$(digest_inodes)
    if serve_up gufo-probe-patched --model "$STOCK_MODEL" --ngram-table "$SHARD2_TABLE" \
        --served-model-name probe $SMALL $SMALL_POOL --kv-type f16 $DISK; then
      second_ms=$(load_ms)
      after=$(digest_inodes)
      digests=$(echo "$after" | wc -w | tr -dc 0-9)
      if [ "${digests:-0}" -gt 0 ] && [ "$before" = "$after" ]; then
        restart_ok=true
      fi
      # Load time is reported, not judged: the hash is a few seconds of a minute's load.
      result restart "{\"first_load_ms\":${first_ms:-null},\"second_load_ms\":${second_ms:-null},\"digests\":${digests:-0},\"reused\":$restart_ok}"
    else
      result restart '{"error":"the second start did not serve"}'
    fi
    stop_serve
  else
    result restart '{"error":"the first start with the disk cache did not serve"}'
  fi
  [ "$restart_ok" = true ] || g1_fail "the second start did not reuse the weight digests"
  client compare "/models/$SCRATCH_NAME/greedy-stock.log" \
    "/models/$SCRATCH_NAME/greedy-patched-f16.log" equal_stock_patched || g1_fail "stock and patched differ"
fi

# --- P4: q8_0 against F16 on the same image, and llama.cpp's own q8_0 for scale -------------

if serve_up gufo-probe-patched --model "$STOCK_MODEL" --ngram-table "$SHARD2_TABLE" \
    --mmproj "$MMPROJ_PATH" --served-model-name probe $SMALL $SMALL_POOL --kv-type q8_0 \
    --speculative mtp; then
  greedy patched-q8 --image --many
else
  g1_fail "the patched image did not serve with q8_0"
fi
stop_serve
client compare "/models/$SCRATCH_NAME/greedy-patched-f16.log" \
  "/models/$SCRATCH_NAME/greedy-patched-q8.log" agree_gufo_q8 || true

llama_up() {
  docker rm -f "$LLAMA" >/dev/null 2>&1 || true
  [ "$(left)" -gt 2400 ] || return 1
  compose run -d --no-deps --name "$LLAMA" --entrypoint "$LLAMA_BINARY" gufo-probe-llama \
    -m "$LLAMA_MODEL" --jinja -ngl 999 -ot per_layer_token_embd=CPU -c 131072 -np 1 -fa on \
    -ctk "$1" -ctv "$1" --host 0.0.0.0 --port 8080 >/dev/null || return 1
  _waited=0
  while [ "$_waited" -lt "$LOAD_WAIT_S" ]; do
    [ "$(docker inspect -f '{{.State.Running}}' "$LLAMA" 2>/dev/null)" = "true" ] || break
    client ready "http://$LLAMA:8080" >/dev/null 2>&1 && return 0
    sleep 10
    _waited=$((_waited + 10))
  done
  docker logs --tail 40 "$LLAMA" 2>&1 | quote
  return 1
}
if [ ! -f "$MODELS/$PLAIN/$QUANT/$S1" ]; then
  result agree_llama_q8 '{"error":"the plain qwen4-35b-a3b model is not installed"}'
elif ! docker image inspect "$LLAMA_IMAGE" >/dev/null 2>&1; then
  result agree_llama_q8 '{"error":"the flash-next image is not built"}'
else
  for kv in f16 q8_0; do
    if llama_up "$kv"; then
      client_timed greedy "http://$LLAMA:8080" "llama-$kv" --many > "$SCRATCH/greedy-llama-$kv.log" 2>&1 \
        || true
      cat "$SCRATCH/greedy-llama-$kv.log"
    else
      log "llama.cpp did not serve with $kv"
    fi
    docker rm -f "$LLAMA" >/dev/null 2>&1 || true
  done
  client compare "/models/$SCRATCH_NAME/greedy-llama-f16.log" \
    "/models/$SCRATCH_NAME/greedy-llama-q8_0.log" agree_llama_q8 || true
fi

# --- P4 speed at 32k ---------------------------------------------------------------------------

for kv in f16 q8_0; do
  if [ "$(left)" -lt 2400 ]; then
    result "bench_$kv" '{"error":"out of time"}'
    continue
  fi
  out=$(timeout "$(budget)" docker compose --profile gufo-probe run --rm --no-deps -T --name "$RUN" gufo-probe-patched gufo bench \
    -m "$STOCK_MODEL" --ngram-table "$Q8_ENGRAM" --kv-type "$kv" -p 2048 -n 128 -d 32768 -r 2 2>&1)
  echo "$out" | quote
  pp=$(echo "$out" | awk -F'|' '/pp2048 @ d32768/ {gsub(/ /,"",$(NF-1)); split($(NF-1),a,"±"); print a[1]}')
  tg=$(echo "$out" | awk -F'|' '/tg128 @ d32768/ {gsub(/ /,"",$(NF-1)); split($(NF-1),a,"±"); print a[1]}')
  docker rm -f "$RUN" >/dev/null 2>&1 || true
  result "bench_$kv" "{\"pp_32k\":${pp:-null},\"tg_32k\":${tg:-null}}" | tee -a "$SCRATCH/bench.log"
done

# P4's judged exit: q8_0 agrees with F16 at least as well as llama.cpp's q8_0 does, and is
# within 10% of F16 at 32k. The pool's 15% check needs G0's F16 rate and is read by hand.
client verdict "/models/$SCRATCH_NAME" || g1_fail "P4's agreement or speed"

# The other q8 types against the same F16 answers, after the judged checks so that a type
# that hangs cannot cost q8_0 its verdict. Reported beside q8_0, never judged and never the
# stage's failure: which one serves is the owner's K/V type setting.
for kv in $Q8_VARIANTS; do
  if serve_up gufo-probe-patched --model "$STOCK_MODEL" --ngram-table "$SHARD2_TABLE" \
      --mmproj "$MMPROJ_PATH" --served-model-name probe $SMALL $SMALL_POOL --kv-type "$kv" \
      --speculative mtp; then
    greedy "patched-$kv" --image --many
  else
    log "the patched image did not serve with $kv"
  fi
  stop_serve
  client compare "/models/$SCRATCH_NAME/greedy-patched-f16.log" \
    "/models/$SCRATCH_NAME/greedy-patched-$kv.log" "agree_gufo_$kv" || true
done
for kv in $Q8_VARIANTS; do
  if [ "$(left)" -lt 2400 ]; then
    result "bench_$kv" '{"error":"out of time"}'
    continue
  fi
  out=$(timeout "$(budget)" docker compose --profile gufo-probe run --rm --no-deps -T --name "$RUN" gufo-probe-patched gufo bench \
    -m "$STOCK_MODEL" --ngram-table "$Q8_ENGRAM" --kv-type "$kv" -p 2048 -n 128 -d 32768 -r 2 2>&1)
  echo "$out" | quote
  pp=$(echo "$out" | awk -F'|' '/pp2048 @ d32768/ {gsub(/ /,"",$(NF-1)); split($(NF-1),a,"±"); print a[1]}')
  tg=$(echo "$out" | awk -F'|' '/tg128 @ d32768/ {gsub(/ /,"",$(NF-1)); split($(NF-1),a,"±"); print a[1]}')
  docker rm -f "$RUN" >/dev/null 2>&1 || true
  result "bench_$kv" "{\"pp_32k\":${pp:-null},\"tg_32k\":${tg:-null}}" | tee -a "$SCRATCH/bench.log"
done
# The verdict again, now with the types above under `variants`; q8_0 was judged already.
client verdict "/models/$SCRATCH_NAME" || true

if [ "$STAGE" = g1 ]; then
  # --- 2M x 14 x 1M with the projector and the Q8 engram, then needles ------------------------

  FULL="--sessions 14 --context $CONTEXT --shared-state-tokens 2097152"
  for kv in q8_0 f16; do
    if [ "$(left)" -lt 3600 ]; then
      log "out of time before the $kv full load"
      if [ "$kv" = q8_0 ]; then
        result full_q8_0 '{"error":"out of time"}'
        g1_fail "no time left for the 2M x 14 x 1M load"
      fi
      break
    fi
    if serve_up gufo-probe-patched --model "$STOCK_MODEL" --ngram-table "$Q8_ENGRAM" \
        --mmproj "$MMPROJ_PATH" --served-model-name probe $FULL $YARN --kv-type "$kv" \
        --speculative mtp; then
      gpu_mem "loaded_$kv"
      if [ "$kv" = q8_0 ]; then
        client_timed full "$URL" "$kv" 131072,524288,1048576 || g1_fail "the full q8_0 load's checks"
      else
        client_timed full "$URL" "$kv" "" || true
      fi
      gpu_mem "after_$kv"
    else
      result "full_$kv" '{"loaded":false}'
      [ "$kv" = q8_0 ] && g1_fail "2M x 14 x 1M did not load with q8_0"
    fi
    stop_serve
  done

  # --- an image against a pool full of idle cached conversations -------------------------------

  if serve_up gufo-probe-patched --model "$STOCK_MODEL" --ngram-table "$Q8_ENGRAM" \
      --mmproj "$MMPROJ_PATH" --served-model-name probe --sessions 4 --context 131072 \
      --shared-state-tokens 262144 --kv-type q8_0 --speculative mtp; then
    client_timed poolimage "$URL" || g1_fail "an image against a full pool"
  else
    result pool_image '{"error":"did not serve"}'
    g1_fail "the pool-image serve"
  fi
  stop_serve
  gpu_mem after_requests

  # --- the throwaway every-extension build -------------------------------------------------------

  if [ "$(left)" -gt 3600 ]; then
    log "throwaway build with every extension (a break in a model sharing the patched code)"
    all_rc=0
    all_budget=$(budget)
    all_start=$(date +%s)
    quiet timeout "$all_budget" docker build -f src/deploy/Dockerfile.gufo --build-arg 'GUFO_EXTENSIONS=*' \
      -t jbrain2-gufo-all:probe src || all_rc=$?
    docker image rm jbrain2-gufo-all:probe >/dev/null 2>&1 || true
    # Out of time is not a break in another model: it compiles every extension's kernels.
    # Judged by the clock, since what busybox's `timeout` leaves the docker CLI to exit with
    # depends on the CLI.
    if [ "$all_rc" -ne 0 ] && [ $(( $(date +%s) - all_start )) -ge "$all_budget" ]; then
      result all_extensions '{"rc":null,"error":"out of time"}'
    else
      result all_extensions "{\"rc\":$all_rc}"
      [ "$all_rc" -eq 0 ] || g1_fail "the every-extension build"
    fi
  else
    result all_extensions '{"rc":null,"error":"out of time"}'
  fi
fi

if [ "$KEEP" != 1 ]; then
  docker image rm jbrain2-gufo-gputests:local >/dev/null 2>&1 || true
fi
result g1 "{\"rc\":$g1_rc}"

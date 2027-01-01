#!/bin/sh
# Provision the operator's locally-hosted LLM models at the tail of an update —
# the PWA's no-shell path to installing a model (e.g. a big 3-bit MoE) onto the
# box. Invoked by deploy/update-inner.sh (the PWA update one-shot) and by
# `jbrain update` (host parity), AFTER the stack is back up.
#
# When local hosting is enabled it provisions the UNION of:
#   1. the PWA install queue   (settings store, owner-scoped, via jbrain.cli),
#   2. the current LOCAL_MODELS (.env),
#   3. the recommended set      (the catalog),
# MINUS the uninstall set: the PWA uninstall queue PLUS any DECOMMISSIONED catalog id
# (local_catalog.RETIRED_IDS) still present on the box, and any hidden weights base no
# installed or queued model reads (local_catalog.orphaned_bases) — so retiring a model from the
# catalog uninstalls + prunes it on the next update, no shell needed (CLAUDE.md #10).
# Then: downloads any missing weights, re-stamps llama-swap.gufo.yaml, rewrites only
# LOCAL_MODELS in .env (every other line — the GPU GIDs, the gateway URL — is
# preserved, which is WHY this does not re-run the host setup script in the
# bash-less, GPU-less updater), restarts the gateway + api, and clears the queue.
#
# Idempotent: an unchanged set re-runs as a cheap no-op (huggingface skips files
# already present). Best-effort by contract — callers tolerate a non-zero exit so
# a provisioning hiccup never aborts the update; the queue persists for a retry.
#
# POSIX sh (runs in the bash-less docker:cli one-shot) and no host python3 (the
# updater has none): every Python step runs inside the api container.
#
# Run from the install dir (cwd holds docker-compose.yml + .env + ./src).
set -eu

say() { printf '\n[local-llm] %s\n' "$*"; }

# Remove the retired engines' saved prompt slots (`local-models/.kvslots`). llama-server wrote
# them; Gufo keeps its prompt cache in its own volume and reads none of them, so the folder is
# disk nothing will ever read again and the owner has no shell to `rm` it (CLAUDE.md #10).
# Runs on every sync, the no-change one included, so an Update clears a box that has one. The
# api owns these paths and can swap one for a symlink, so neither may be a link, and `rm -rf`
# on the path itself removes a swapped-in link rather than following it.
retire_kvslots() {
  models="$PWD/local-models"
  kv="$models/.kvslots"
  { [ -d "$kv" ] && [ ! -L "$kv" ] && [ ! -L "$models" ]; } || return 0
  rm -rf -- "$kv" 2>/dev/null && say "removed the retired engines' saved prompt slots (.kvslots)" \
    || true
}

# Remove every folder of Gufo's prompt cache whose model is not in the kept roster `$ids`. Gufo
# keeps one disk-tier folder per served model in its cache volume (`<volume>/prompt/<id>`, up to
# 32 GiB each), and nothing else reads or removes one whose model is gone, whether this run
# removed it or an earlier one did. The next build (GUFO_ENGINE_PLAN G8, G9) keeps its own in
# `<volume>/prompt-next/<id>`: those follow the same roster while the image holds that build
# (deploy/local-engine.sh writes local-models/gufo-next.txt), and all go once it does not, so a
# comparison that ends leaves no cache behind. Every folder goes through the weights prune
# script and its guards, the keep set among them, in a throwaway container that mounts only that
# volume and the script. Skipped when the volume does not exist, so it never creates one. Runs on
# the no-change sync too, where `$ids` is the served roster. Best-effort: a cache only saves a
# re-prime.
retire_prompt_caches() {
  _vol="${COMPOSE_PROJECT_NAME:-jbrain}_gufo_cache"
  docker volume inspect "$_vol" >/dev/null 2>&1 || return 0
  _next_keep=""
  [ -f "$PWD/local-models/gufo-next.txt" ] && _next_keep="$ids"
  # shellcheck disable=SC2016  # the folder list is built inside the container.
  docker run --rm --network none -e KEEP="$ids" -e KEEP_NEXT="$_next_keep" \
    -e PRUNE_WHAT="prompt cache" \
    -v "$_vol:/cache" \
    -v "$PWD/src/deploy/prune-local-weights.sh:/prune.sh:ro" \
    alpine sh -c "$PROMPT_CACHE_PRUNE" || true
}
# The container's command: each folder's own name, never a word-split listing; the next build's
# folders against their own keep set.
PROMPT_CACHE_PRUNE='prune() { _dir="$1"; set --; for d in "$_dir"/*/; do [ -d "$d" ] && set -- "$@" "$(basename "$d")"; done; sh /prune.sh "$_dir" "$@"; }; prune /cache/prompt; KEEP="${KEEP_NEXT:-}"; prune /cache/prompt-next'

# The ids of list $1 that are not in list $2, one per line (both whitespace-separated).
drop_ids() {
  for _id in $1; do
    printf '%s\n' $2 | grep -qxF -- "$_id" || printf '%s\n' "$_id"
  done
}

# The catalog ids in the declined file $1 (one per line), or nothing.
read_declined() {
  [ -f "$1" ] || return 0
  grep -x '[a-z0-9._-]\{1,\}' "$1" || true
}

# Replace the declined file $1 with the catalog ids in list $2 (whitespace-separated): a
# fresh file renamed over it, so a half-written list is never read. Best-effort; a refused
# write keeps the old list.
write_declined() {
  _tmp="$(mktemp "$1.XXXXXX" 2>/dev/null)" || return 0
  printf '%s\n' $2 | grep -x '[a-z0-9._-]\{1,\}' | sort -u > "$_tmp" || true
  mv -f "$_tmp" "$1" || rm -f "$_tmp"
}

[ -f .env ] || { say "no .env — skipping model sync"; exit 0; }
grep -q '^LOCAL_LLM_ENABLED=true' .env || { say "hosting off — skipping model sync"; exit 0; }

# The engine helpers: starting Gufo, and clearing what the retired engines left. Shared with
# update-inner.sh.
. src/deploy/local-engine.sh

# Catalog reads run in the api image (pure Python; --no-deps skips the database).
catalog() { docker compose run --rm --no-deps -T api python "$@"; }

# 1. The PWA install queue (owner-scoped DB read). This runs after `up -d`, so the
#    db is up. A clean empty result is the normal "nothing queued" case. A FAILED read is
#    not "nothing queued", and step 2c, which prunes, needs to tell the two apart.
queues_read=1
requested="$(docker compose run --rm -T api python -m jbrain.cli local-provision-ids)" \
  || { requested=''; queues_read=''; }

# 1b. The PWA UNINSTALL queue (the mirror). These ids are SUBTRACTED from the union
#    below so a removed model drops out of LOCAL_MODELS / the manifest / llama-swap
#    and stops being served — and, behind hard guards, has its weights pruned.
removing="$(docker compose run --rm -T api python -m jbrain.cli local-remove-ids)" \
  || { removing=''; queues_read=''; }

# 2. Current selection from .env (LOCAL_MODELS=["a","b"] -> newline list; ids have
#    no spaces/quotes, so strip the JSON punctuation) + the recommended set.
current="$(grep '^LOCAL_MODELS=' .env | sed 's/^LOCAL_MODELS=//' | tr -d '[]" ' | tr ',' '\n' || true)"
reco="$(catalog -c "from jbrain.llm import local_catalog; print('\n'.join(local_catalog.recommended_ids()))" || true)"

# 2b. DECOMMISSIONED catalog ids (local_catalog.RETIRED_IDS) — models dropped from the
#    catalog that must be actively uninstalled from any box still holding them, not just
#    hidden from the picker. Folded into the uninstall set below so their weights are
#    pruned on the next update (the operator can't `rm` them — CLAUDE.md #10). Filter to
#    the ones ACTUALLY PRESENT (in the .env roster or on disk) so a box that never had one
#    contributes nothing here and still hits the routine fast-path; once pruned, the next
#    update sees none present and the tombstone goes quiet.
retired="$(catalog -c "from jbrain.llm import local_catalog; print('\n'.join(local_catalog.retired_ids()))" || true)"
retire_present=''
for rid in $retired; do
  [ -n "$rid" ] || continue
  # On disk counts at any depth a download lays out: a quant folder (`<id>/UD-Q4_K_XL/`) or a
  # linked entry's `mmproj/` holds its .gguf a level or two down, not beside the id.
  if printf '%s\n' "$current" | grep -qxF "$rid" \
      || find "$PWD/local-models/$rid" -maxdepth 3 -name '*.gguf' 2>/dev/null | grep -q .; then
    retire_present="${retire_present} ${rid}"
  fi
done
[ -n "$retire_present" ] && say "retiring decommissioned models:${retire_present}"

# 3. Union (blank lines dropped), THEN subtract the uninstall set (the PWA queue PLUS
#    the present decommissioned ids). Precedence is deliberate: the subtraction is
#    applied LAST so a removed id can never be resurrected by the recommended set
#    (uninstalling a recommended model like gpt-oss-120b must stick until the operator
#    re-installs it; a retired id can never come back at all). `grep -vxF` against a temp
#    file of the remove ids is the set difference (whole-line, fixed-string).
#    A recommended model the owner uninstalled stays uninstalled: the recommended set offers
#    only the ids not in the declined file (written at step 8 below). Without it the removal
#    held only while it sat in the queue, and the NEXT sync re-added it from the recommended
#    set and re-downloaded it (gpt-oss-120b + Qwen3-VL, ~95 GB, 2026-12-05).
# Kept in the install dir beside .env, which only root writes: the api owns local-models,
# and there it could swap the file (or the temp file beside it) for a link that root then
# reads or writes through.
declined_file="$PWD/.local-models-uninstalled"
declined="$(read_declined "$declined_file")"
# shellcheck disable=SC2086  # id lists are deliberately word-split.
reco="$(drop_ids "$reco" "$declined")"
# A retired id still in the PWA install queue (queued before the update that retired it) is
# not "present", so the subtraction below misses it; drop it here so it never reaches .env.
requested="$(drop_ids "$requested" "$retired")"
# 2c. A HIDDEN weights base (local_catalog.listed is false: `qwen4-35b-a3b-q8e`, once the Pooled
#    engine's Qwen4, now only the Gufo Qwen4's weights) is installed and kept with the entries
#    that read it (step 3b) and nothing else. One with no reader installed or queued — a box
#    that ran it as the Pooled model and never installed the Gufo Qwen4 — holds ~44 GiB that
#    nothing serves and the PWA does not list, so the owner cannot remove it either: it is
#    retired like a decommissioned id. The readers are every id this sync could keep (queued,
#    installed, recommended) less the uninstall queue. A failed catalog read retires nothing.
# A queue read that failed could hide the very reader that keeps the base (the Gufo Qwen4
#    queued from the PWA), so then nothing is retired here: the next update looks again. The
#    catalog's answer carries a fixed prefix, so a traceback or an old api image's output is
#    never read as ids.
if [ -n "$queues_read" ]; then
  readers="$(drop_ids "$(printf '%s\n%s\n%s\n' "$requested" "$current" "$reco")" "$removing")"
  # shellcheck disable=SC2086  # $readers is a deliberately word-split id list.
  orphans="$(catalog -m jbrain.llm.local_catalog --orphaned-bases $readers 2>/dev/null \
    | sed -n 's/^orphaned-bases://p' | tail -n1 || true)"
  printf '%s' "$orphans" | grep -Eq '^[A-Za-z0-9._ -]*$' || orphans=''
  for oid in $orphans; do
    if printf '%s\n' "$current" | grep -qxF "$oid" \
        || find "$PWD/local-models/$oid" -maxdepth 3 -name '*.gguf' 2>/dev/null | grep -q .; then
      say "removing $oid: no installed model reads its weights"
      retire_present="${retire_present} ${oid}"
    fi
  done
else
  say "skipping the unused-weights check: the install or uninstall queue could not be read"
fi
union="$(printf '%s\n%s\n%s\n' "$requested" "$current" "$reco" | grep -v '^[[:space:]]*$' | sort -u)"
remove_file="$(mktemp)"
trap 'rm -f "$remove_file"' EXIT
# One id per line: `retire_present` is a space-separated list, and as one line (" a b") it
# matched no whole-line id below, so a retired model was never subtracted or pruned.
# shellcheck disable=SC2086  # deliberately word-split into one id per line.
{ printf '%s\n' "$removing"; printf '%s\n' $retire_present; } \
  | grep -v '^[[:space:]]*$' | sort -u > "$remove_file"
# Set difference union - removing. Only run `grep -vxF -f` when the remove file is
# NON-EMPTY: BusyBox grep (this runs in the docker:cli one-shot, Alpine/busybox — not
# GNU) treats an EMPTY -f pattern file as a pattern that matches EVERY line, so
# `grep -v` against it would drop the whole union → an empty `$ids` → a spurious "no
# models to sync" on every install where nothing is queued for removal (the common
# case). GNU grep returns all lines here, which is why this passed local testing but
# silently no-op'd on the box. With no removals, ids IS the union.
if [ -s "$remove_file" ]; then
  ids="$(printf '%s\n' "$union" | grep -vxF -f "$remove_file" | tr '\n' ' ')"
else
  ids="$(printf '%s\n' "$union" | grep -v '^[[:space:]]*$' | tr '\n' ' ')"
fi
# 3b. An entry that serves another's files (`weights_from`, Gufo's) brings its base: installing
#    it installs the base, and the base stays (kept from the prune too) while it is installed,
#    even when the base itself was queued for removal. Added AFTER the subtraction for that
#    reason. A failed read leaves the roster as it is; a linked install then fails loudly in
#    the download, which needs the base's files.
if [ -n "$ids" ]; then
  # shellcheck disable=SC2086  # $ids is a deliberately word-split id list.
  _with_bases="$(catalog -m jbrain.llm.local_catalog --with-bases $ids 2>/dev/null | tail -n1 || true)"
  if printf '%s' "$_with_bases" | grep -Eq '^[A-Za-z0-9._ -]+$'; then
    for _b in $_with_bases; do
      case " $ids " in *" $_b "*) ;; *) say "installing $_b too: an installed model serves its files"; ids="$ids $_b" ;; esac
    done
  fi
fi
# Empty `$ids` is a VALID terminal state now that the uninstall queue is subtracted
# above: "uninstall every served model" leaves an empty roster that must still be
# APPLIED (write LOCAL_MODELS=[], restart, prune, clear) — bailing here would wedge
# the removal forever. Only a truly idle run (nothing queued AND nothing to remove)
# is a no-op. NB: `_manifest([])` returns the FULL catalog, so the download/swap
# steps below are gated on a non-empty `$ids` to avoid re-pulling everything.
if [ -z "$ids" ] && [ ! -s "$remove_file" ]; then say "no models to sync"; exit 0; fi

# Fast path for a ROUTINE update: nothing is queued (install OR uninstall) and the desired roster
# already equals LOCAL_MODELS, so the download below would only RE-VERIFY weights already on disk —
# an ~2-minute `hf download` re-hash of every model for ZERO change, the dominant cost of a no-op
# update. Skip it, but only once a cheap on-disk check confirms each model's weights are present
# (a `*.gguf` glob, NOT an hf hash) so a missing/corrupt weight still falls through to a full,
# self-healing sync. The gateway is restarted by update-inner.sh after us regardless, exactly as
# the "no models to sync" exit above already relies on — so skipping the sync's own restart is safe.
requested_ids="$(printf '%s\n' "$requested" | grep -v '^[[:space:]]*$' | sort -u || true)"
current_ids="$(printf '%s\n' "$current" | grep -v '^[[:space:]]*$' | sort -u || true)"

# The FULL roster's manifest, built once and reused by the completeness check below, the
# download filter, and the llama-swap re-stamp — so all three agree on what each model needs.
manifest=''
if [ -n "$ids" ]; then
  # shellcheck disable=SC2086  # $ids is a deliberately word-split id list.
  manifest="$(catalog -m jbrain.llm.local_catalog $ids)"
  [ -n "$manifest" ] || { say "empty manifest — aborting sync"; exit 1; }
fi

# Ids whose REQUIRED weights are incomplete, resolving the same globs the config re-stamp
# will (`llama_swap_config --check`), NOT a bare `*.gguf` presence check. A model's required
# file set is a catalog property that changes: when an entry gains a file it didn't need before
# (a vision projector added to a text-only variant) the old weights still match `*.gguf` and
# look complete, so the download is skipped — and the re-stamp, which resolves every glob for
# the whole roster at once, then fails for EVERY model. Cheap (no hf hash, just globs).
incomplete_ids() {
  [ -n "$manifest" ] || return 0
  MANIFEST="$manifest" docker compose run --rm --no-deps -T -e MANIFEST \
    api python -m jbrain.llm.llama_swap_config --check /data/local-models 2>/dev/null || true
}

# Bring an MTP head already on disk up to the catalog's pinned release (deploy/mtpgraft):
# the download step never re-hashes a present shard, so an upstream MTP-only update (Qwen4,
# 2026-12-07) would otherwise reach fresh installs but never this box. Patches ~0.6 GB in place,
# writing only once the patched file's sha256 equals the new release's; a no-op once verified.
# Only while no engine runs: a live engine has the shard mapped, and a PWA install runs
# this sync without the update's engine stop, so that path leaves it to the next Ops → Update.
# Best-effort: a refusal is logged and the head on disk keeps serving.
#
# An update that left Gufo up (JBRAIN_ENGINE_KEPT) owes no graft, or it would not have. One
# that is owed is recorded, so the next update takes the engine down for it.
graft_mtp() {
  [ -z "${JBRAIN_ENGINE_KEPT:-}" ] || return 0
  case "$manifest" in *'"mtp_graft_from": "'[0-9a-f]*) ;;
    *) rm -f "$LOCAL_ENGINE_GRAFT_OWED"; return 0 ;;
  esac
  touch "$LOCAL_ENGINE_GRAFT_OWED" 2>/dev/null || true
  # By label, not `compose ps`: the engine sits behind a profile, which `ps` may not see, and
  # a retired engine left on the box has no compose service at all. One query per service,
  # because docker ANDs label filters. Gufo maps q8e's shard 1 through its link.
  for svc in gufo local-llm flash-next; do
    if [ -n "$(docker ps -q --filter "label=com.docker.compose.service=$svc" 2>/dev/null)" ]; then
      say "$svc is running — MTP graft deferred to the next update"
      return 0
    fi
  done
  docker rm -f jbrain-mtp-graft >/dev/null 2>&1 || true
  docker run --rm --name jbrain-mtp-graft -e MANIFEST="$manifest" \
    -v "$PWD/local-models:/models" -v "$PWD/src/deploy/mtpgraft:/graft:ro" \
    python:3.11-slim python -I /graft/graft.py /models \
    || { say "MTP graft did not finish (any refusal is logged above); the next update retries"
      return 0; }
  rm -f "$LOCAL_ENGINE_GRAFT_OWED"
}

if [ -z "$requested_ids" ] && [ ! -s "$remove_file" ] && [ "$union" = "$current_ids" ]; then
  missing="$(incomplete_ids | tr '\n' ' ' | sed 's/ *$//')"
  if [ -z "$missing" ]; then
    say "roster unchanged and weights present — skipping re-download ($ids)"
    graft_mtp
    retire_kvslots
    retire_prompt_caches
    exit 0
  fi
  say "roster unchanged but weights incomplete for: $missing — running full sync"
fi

say "syncing models: ${ids:-<none>}"

# Whether the final roster holds a Gufo model: yes / no / unknown (a failed catalog read).
# Its config is rendered on yes and deleted only on a definite no.
gufo_answer="$(local_engine_answer "$ids")"

if [ -n "$ids" ]; then
  # 4. Download ONLY the models whose required weights are incomplete. `hf download` re-hashes
  #    every file it is handed even when the bytes are already present (~2 min/model), so
  #    pulling the whole roster re-verifies models that never changed — the dominant cost
  #    when provisioning onto a box that already holds most of the set (adding one model to
  #    a ten-model roster re-verified all ten). The filter resolves each model's catalog globs
  #    (`llama_swap_config --check`, no hf hash), so it agrees BY CONSTRUCTION with what the
  #    re-stamp below demands: a genuinely missing, interrupted, or newly-REQUIRED file (a
  #    projector added to a variant that shipped without one) falls through to a full,
  #    self-healing pull instead of passing a `*.gguf` glance and failing the re-stamp for the
  #    whole roster. The remaining trade — a present-but-corrupt file is not re-hashed — is
  #    backstopped by that same re-stamp, which fails loudly rather than serving a bad weight.
  #    The manifest was built above the fast path and is reused here unchanged.
  download_ids="$(incomplete_ids | tr '\n' ' ' | sed 's/ *$//')"
  present_ids=''
  for id in $ids; do
    case " $download_ids " in *" $id "*) ;; *) present_ids="${present_ids} ${id}" ;; esac
  done
  present_ids="${present_ids# }"
  [ -n "$present_ids" ] && say "weights present — skipping re-verify for: ${present_ids}"

  if [ -n "$download_ids" ]; then
    # shellcheck disable=SC2086  # $download_ids is a deliberately word-split id list.
    dl_manifest="$(catalog -m jbrain.llm.local_catalog $download_ids)"
    [ -n "$dl_manifest" ] || { say "empty manifest — aborting sync"; exit 1; }
    # Log the provisioning plan (id -> repo (quant) include=glob) for the models actually
    # pulled — the first thing to read when a download fails. Best-effort (never fatal).
    # -e injects MAN into the api container (a bare `MAN=…` would set it only in THIS shell).
    docker compose run --rm --no-deps -T -e MAN="$dl_manifest" api python -c 'import json,os
for m in json.loads(os.environ["MAN"]):
    print("[local-llm]   %s <- %s (%s) include=%s" % (m["id"], m["hf_repo"], m["quant"], m["gguf_include"]))' \
      || true
    # Free-disk pre-check. This is the path a PWA **Install** actually runs, and it had no
    # disk check at all — while the guarded one (scripts/local-llm-setup.sh) is a shell script
    # the owner cannot run (CLAUDE.md #10). So the product told them to use the unguarded
    # route: queueing the ~85 GB Q8 coder from the drawer on a box with 40 GB free filled the
    # disk with no warning, and surfaced as `hf` errors buried in a provision log AFTER the
    # filesystem was already full — the same filesystem as the database, the blob store and
    # the backups.
    #
    # Sized from the catalog's `own_size_gb` (else `size_gb`: a linked entry downloads only
    # its own files) for the models actually being downloaded, plus a
    # 10 GB margin for hf's `.cache` staging and the rest of the box. REFUSES rather than
    # warns: the queue persists, so a refusal is a retry after the owner frees space, whereas
    # proceeding is a full disk with a half-downloaded model on it.
    need_gb="$(printf '%s' "$dl_manifest" | python3 -c 'import json,sys
print(int(sum(m.get("own_size_gb") or m.get("size_gb") or 0 for m in json.load(sys.stdin))) + 10)' 2>/dev/null || echo 0)"
    avail_gb="$(df -BG --output=avail "$PWD/local-models" 2>/dev/null | tail -1 | tr -dc '0-9')"
    if [ -n "$avail_gb" ] && [ "$need_gb" -gt 0 ] && [ "$avail_gb" -lt "$need_gb" ]; then
      say "NOT ENOUGH DISK for [${download_ids}] — need ~${need_gb} GB, only ${avail_gb} GB free."
      say "Models stay queued. Free space (Settings -> uninstall a model) and the next sync retries."
      exit 1
    fi

    # Absolute models dir: `docker run -v` resolves its source on the daemon, which has no
    # notion of this script's cwd, so a relative `./local-models` is not the host path the api
    # reads — pass the absolute path (cwd is the install dir). Capture the download's exit code
    # so a failure is a LOUD, greppable line in the log (both the Ops screen and
    # /api/debug/provision/status read this tail) instead of a bare non-zero exit. On failure we
    # exit here: steps 5-8 (re-stamp, enable, restart, clear-queue) are deliberately skipped so a
    # half-downloaded model is never served, and the queue persists for a retry.
    set +e
    MANIFEST="$dl_manifest" DOWNLOAD_CONTAINER="jbrain-local-models-sync-dl" \
      sh src/deploy/download-local-weights.sh "$PWD/local-models"
    dl_rc=$?
    set -e
    if [ "$dl_rc" -ne 0 ]; then
      say "DOWNLOAD FAILED for [${download_ids}] (rc=${dl_rc}) — see the hf output above for the reason (404 / auth / disk / network). Models stay queued for a retry."
      exit "$dl_rc"
    fi
  else
    say "all roster weights already present — no downloads needed"
  fi
  graft_mtp

  # 5. Re-stamp Gufo's config (llama-swap.gufo.yaml) for the new set (the api re-renders
  #    it, resolving each glob to a real downloaded filename), only with a Gufo model
  #    installed. The app (jbrain.llm.residency) is the sole evictor. --user 0: the
  #    bind-mounted weights dir is root-owned (sudo setup + the root download container),
  #    but the api image runs as non-root appuser. Write as root, like the weights.
  if [ "$gufo_answer" = yes ]; then
    docker compose run --rm --no-deps -T --user 0 \
      -e MANIFEST="$manifest" \
      api python -m jbrain.llm.llama_swap_config --engine gufo /data/local-models
  fi
else
  # Empty roster: every served model was uninstalled. Skip download/swap (nothing to
  # fetch; `_manifest([])` would pull the whole catalog), but still apply the removal
  # below — LOCAL_MODELS=[], restart, prune, clear.
  say "no models remain enabled — clearing local roster"
fi

# 5c. The last Gufo model is gone: drop its config too, so nothing (a stale container) can
#    start a gateway that lists weights no longer on disk.
if [ "$gufo_answer" = no ] && [ -f "$PWD/local-models/llama-swap.gufo.yaml" ]; then
  say "no Gufo-engine model remains — removing llama-swap.gufo.yaml"
  rm -f -- "$PWD/local-models/llama-swap.gufo.yaml"
fi

retire_kvslots

# 6. Rewrite only LOCAL_MODELS in .env to the union (build the JSON array in sh —
#    no host python). Every other line is left untouched.
json='['
sep=''
for id in $ids; do
  json="${json}${sep}\"${id}\""
  sep=','
done
json="${json}]"
sed -i '/^LOCAL_MODELS=/d' .env
echo "LOCAL_MODELS=$json" >> .env

# 7. Restart the gateway + api so the new config and LOCAL_MODELS take effect (api
#    reads LOCAL_MODELS at boot; the gateway reloads the swap config). The explicit
#    profile starts the gateway even though the update's plain `up -d` skips it.
#
#    NOT during an update. update-inner.sh deliberately unloads the models and removes the
#    gateway before it builds, because bringing tens of gigabytes back while the build and
#    recreate are allocating is what once spiked a kernel reclaim livelock and hard-locked
#    the host. This `up -d` sat right in that window. When the update sets
#    JBRAIN_SKIP_GATEWAY_START it restarts the gateway itself, once, after the churn — so
#    skipping here loses nothing and the api restart still happens below.
#
#    Outside an update, Gufo is started through local_engine_start, which starts nothing (and
#    says so) when no Gufo model or image is there.
if [ -n "${JBRAIN_SKIP_GATEWAY_START:-}" ]; then
  say "update in progress — leaving the gateway down; it is restarted after the rebuild"
  docker compose up -d api
else
  docker compose up -d
  local_engine_start "$(local_engine_ready)"
fi

# 7b. Prune the weights for uninstalled models (DESTRUCTIVE — see prune-local-weights.sh
#    for the four hard guards). The model is ALREADY out of LOCAL_MODELS / the gateway
#    by this point (step 6/7), so the safety requirement is met even if this fails;
#    deletion only reclaims disk. Pass the FINAL keep set ($ids) and the remove set so
#    the prune can never touch a model we still serve. Best-effort, like the rest.
# shellcheck disable=SC2046  # the removing ids are a deliberately word-split list.
KEEP="$ids" sh src/deploy/prune-local-weights.sh "$PWD/local-models" $(cat "$remove_file") || true

# 7b'. Prompt caches of models no longer kept (`retire_prompt_caches`). Not when the catalog read
#    failed: Gufo's config was then left as it was, so it may still serve a model this run
#    dropped from the roster.
case "$gufo_answer" in yes|no) retire_prompt_caches ;; esac

# 7c. Sweep stale huggingface .cache partials from every remaining model dir. An
#    interrupted/killed download leaves tens of GB of *.incomplete staging behind (hf
#    streams shards into <model>/.cache/huggingface/download/ and only promotes a shard
#    to the top level when it completes), which nothing else reclaims. The finished
#    *.gguf live ABOVE .cache, so dropping .cache never touches a usable weight — hf
#    recreates it on the next download. The `*/` glob matches only direct children, and
#    the realpath check rejects a symlinked-out cache. Best-effort, like the rest.
#    A linked entry's projector downloads into its own `mmproj/` folder, so that one
#    level down is swept the same way.
for cache in "$PWD"/local-models/*/.cache "$PWD"/local-models/*/mmproj/.cache; do
  [ -d "$cache" ] || continue
  cache_abs="$(realpath "$cache" 2>/dev/null || true)"
  case "$cache_abs" in
    "$PWD"/local-models/*/.cache) : ;;
    *)                            continue ;;
  esac
  case "$(dirname "$cache_abs")" in
    "$PWD"/local-models/*/mmproj) model_dir="$(dirname "$(dirname "$cache_abs")")" ;;
    *)                            model_dir="$(dirname "$cache_abs")" ;;
  esac
  [ "$(dirname "$model_dir")" = "$PWD/local-models" ] || continue
  say "clearing partials: ${cache_abs#"$PWD"/local-models/}"
  rm -rf -- "$cache_abs" || true
done

# 8. Clear the queues — everything requested is now provisioned and enabled, and every
#    uninstall has been applied, so both must stop showing as queued. Best-effort: a
#    missed clear only leaves stale rows that the next sync would re-apply as a no-op.
#
# 8a. Remember the uninstalls (step 3's declined file): this run's removals join it, and a
#    model installed again from the PWA leaves it. Written before the queues clear, so a
#    removal is never forgotten in between.
# shellcheck disable=SC2046  # the remove file is one id per line.
write_declined "$declined_file" \
  "$(drop_ids "$declined $(cat "$remove_file")" "$requested")"

# 8b. Clear the queues — only when step 1 read them: a queue this run never saw was never
#    applied, and clearing it would drop the owner's install or uninstall instead of leaving
#    it for the next update.
if [ -n "$queues_read" ]; then
  docker compose run --rm -T api python -m jbrain.cli local-provision-clear || true
  docker compose run --rm -T api python -m jbrain.cli local-remove-clear || true
else
  say "leaving the install and uninstall queues for the next update (they could not be read)"
fi
say "model sync complete"

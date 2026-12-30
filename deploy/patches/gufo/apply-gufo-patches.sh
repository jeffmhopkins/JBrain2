#!/usr/bin/env bash
# Apply JBrain's Gufo patches (docs/plans/GUFO_ENGINE_PLAN.md §3, G1) to a Gufo checkout at
# the pinned commit, in order, and commit them, so the Nix flake (which builds only files git
# tracks) sees every file a patch adds. Run by deploy/Dockerfile.gufo's build stage and by
# CI's apply check against a fresh clone.
#
#   0001  --shared-state-tokens: the sessions share an operator-sized K/V pool (P1)
#   0002  pooled indexer keys demand-mapped; images charge the shared cap as they arrive (P2)
#   0003  --ngram-table: the n-gram table from another GGUF, the Q8_0 engram (P3)
#   0004  --kv-type q8_0: the K/V cache as Q8_0 (P4)
#   0005  --kv-type q8_fit, q8_mix, q8_mix_fit: q8_0's row with less rounding noise
#   0006  Flash-Next takes 0001's --shared-state-tokens and 0003's --ngram-table (G7)
#   (0007, the MTP gates as serve options, was dropped with gufo #2366, which replaced them)
#   0008  input_video chat parts: a video as its frames, paired into Qwen's video tokens
#   0009  a Qwen call's list or object argument streams as it is written, not whole at its close
#   0010  cache_sacrificial: automated sessions give up their idle K/V before a person's chat
#   0011  cache_ram: automated requests leave the RAM cache's checkpoints to a person's chats
#   0012  q8 checkpoints fill their memory's pages; a full cache keeps a chat's deepest one
#   0013  a long chat's pictures stay decoded, instead of being decoded again at every step
#   0014  cache_persist_prefix: only a request's system turns and tools reach the disk, once
#
# Unlike apply-llama-patches.sh these are whole-file git patches, not anchors: they touch
# C++ and HIP across a dozen files, and `git apply` refuses any hunk that no longer matches,
# so a pin bump that drifts fails here instead of shipping half a patch.
#
# Usage: apply-gufo-patches.sh <gufo checkout> [<patch dir>]
# The patch dir defaults to this script's directory and holds PIN (the 40-char commit the
# patches are made against) and NNNN-*.patch. The checkout must be clean at PIN, or already
# carry exactly this script's commit on top of PIN (a re-run then changes nothing).
set -euo pipefail

SRC="${1:?usage: apply-gufo-patches.sh <gufo checkout> [<patch dir>]}"
DIR="${2:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
MARK="jbrain: Gufo patches"

pin="$(tr -d '[:space:]' < "$DIR/PIN")"
if ! printf '%s' "$pin" | grep -Eq '^[0-9a-f]{40}$'; then
  echo "[gufo-patch] FATAL: $DIR/PIN must hold a full 40-char commit SHA, got '$pin'" >&2
  exit 1
fi

git_() { git -C "$SRC" "$@"; }
head="$(git_ rev-parse HEAD)"

if [ "$head" != "$pin" ]; then
  if [ "$(git_ rev-parse HEAD~1 2>/dev/null || true)" = "$pin" ] &&
     git_ log -1 --format=%s | grep -Fqx "$MARK"; then
    echo "[gufo-patch] already applied on $pin — nothing to do"
    exit 0
  fi
  echo "[gufo-patch] FATAL: $SRC is at $head, not the pin $pin" >&2
  exit 1
fi
if [ -n "$(git_ status --porcelain)" ]; then
  echo "[gufo-patch] FATAL: $SRC has local changes; apply to a clean checkout" >&2
  exit 1
fi

shopt -s nullglob
patches=("$DIR"/[0-9][0-9][0-9][0-9]-*.patch)
if [ "${#patches[@]}" -eq 0 ]; then
  echo "[gufo-patch] FATAL: no NNNN-*.patch in $DIR" >&2
  exit 1
fi

for patch in "${patches[@]}"; do
  # --index stages added files with the edits; a hunk that does not apply fails the run.
  if ! git_ apply --index --whitespace=nowarn "$patch"; then
    echo "[gufo-patch] FATAL: $(basename "$patch") does not apply to $pin" >&2
    exit 1
  fi
  # Every file the patch adds must now be tracked, or the flake would build without it.
  while IFS= read -r added; do
    [ -n "$added" ] || continue
    if ! git_ ls-files --error-unmatch -- "$added" >/dev/null 2>&1; then
      echo "[gufo-patch] FATAL: $(basename "$patch") adds $added, which git does not track" >&2
      exit 1
    fi
  done < <(git_ apply --numstat --summary "$patch" | sed -n 's/^ create mode [0-7]* //p')
  echo "[gufo-patch] applied $(basename "$patch")"
done

git_ -c user.name=jbrain -c user.email=jbrain@localhost commit -q -m "$MARK" \
  -m "$(for p in "${patches[@]}"; do basename "$p"; done)"
echo "[gufo-patch] done: ${#patches[@]} patch(es) on $pin, committed as $(git_ rev-parse --short HEAD)"

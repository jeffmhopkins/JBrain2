#!/bin/sh
# Re-build growbot/site/ and growbot/firmware/ from the upstream commit pinned in
# patches/upstream.json, with the growbot.dev files committed in patches/live/ laid over it.
# To move to a new upstream, change the pin, run this, and review the diff in its own PR: a
# patch that no longer applies fails here, naming itself.
#
#   ./sync.sh                  rebuild from the pin and the committed live/ files (no growbot.dev)
#   ./sync.sh --refresh-live   first re-take growbot.dev's newer files into live/ (a catch-up PR)
set -eu
here=$(cd "$(dirname "$0")" && pwd)
refresh=0
for arg in "$@"; do
  case "$arg" in
    --refresh-live) refresh=1 ;;
    *) echo "sync.sh: unknown argument $arg" >&2; exit 2 ;;
  esac
done
repo=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["repo"])' "$here/patches/upstream.json")
commit=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["commit"])' "$here/patches/upstream.json")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git init -q "$work/upstream"
git -C "$work/upstream" fetch -q --depth 1 "$repo" "$commit"
git -C "$work/upstream" checkout -q FETCH_HEAD
if [ "$refresh" = 1 ]; then
  python3 -I "$here/patches/live.py" refresh --upstream "$work/upstream"
else
  python3 -I "$here/patches/live.py" github-files --upstream "$work/upstream"
fi
python3 -I "$here/patches/live.py" lay --upstream "$work/upstream"
python3 -I "$here/patches/apply.py" --upstream "$work/upstream" --vendor-cache "${GROWBOT_VENDOR_CACHE:-$work/vendor}" --out "$here"

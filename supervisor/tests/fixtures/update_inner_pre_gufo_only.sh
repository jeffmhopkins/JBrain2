# The library calls of the PREVIOUS deploy/update-inner.sh (origin/main before the Gufo-only
# PR #2537), verbatim, in the order it runs them. The first update after that PR runs THAT
# script against the NEW deploy/local-engine.sh, so each of these must keep working:
# test_deploy_scripts.py sources the library and runs this file against a fake docker.
# Not shellchecked and not shipped: a test fixture.
local_engine_unload_for_update || echo "[update] unload skipped (gateway unreachable?)"
docker compose --profile local-llm --profile flash-next --profile gufo rm -sf local-llm flash-next gufo || true
ENGINE=standard
SELECTED_ENGINE=standard
local_engine_select
if [ "$ENGINE" != standard ]; then
  echo "[update] $(local_engine_label "$ENGINE") is the selected engine — not rebuilding or smoke-testing the standard gateway this update"
fi
if [ "$ENGINE" = standard ]; then
  echo "OLD-STANDARD-GATEWAY-WORK"
fi
_ready_final="$(local_engine_ready)"
echo "[update] restarting the local engine ($SELECTED_ENGINE selected)"
local_engine_start "$SELECTED_ENGINE" "$_ready_final" || true
echo "STARTED=[$LOCAL_ENGINE_STARTED]"
local_engine_start "$(local_engine_read)" "$(local_engine_ready)" \
  || echo "[update] WARNING: the local engine did not restart — run Ops → Update again"
echo "RESTORED=[$LOCAL_ENGINE_STARTED]"

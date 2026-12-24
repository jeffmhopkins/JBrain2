# Ops → Updates

Owner, 2026-12-24: "I just want things to update when I say update ... keep the update button but just
have one for the server, the Android app, the watch ... things can be automatic at the same time."

- **A, chosen** (`a-toggles-one-button.html`): three rows with an Auto switch each and one Update now.
  Built in `frontend/src/screens/OpsScreen.tsx` (`UpdateTargets`), backed by `backend/src/jbrain/box_updates.py`.
- B (`b-pick-then-update.html`): checkboxes choose what the tap updates, switches in a section below. Not taken.
- C (`c-updating.html`): A while it runs. The built card keeps the existing log instead of per-row progress.

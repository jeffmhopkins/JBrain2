# Map places line in Server settings

> **Status:** Plan · **Last verified:** 2026-12-25

The GUI gate for keeping a state's map places on the box (`backend/src/jbrain/mapplaces/`):
three versions of where the owner downloads, refreshes and removes a US state. **A** a line
in Server settings → The assistant, **B** a layers sheet on the Location screen, **C** a grid
of states. **A was picked (2026-12-25): it is the binding spec**, built as
`frontend/src/screens/MapPlacesSettings.tsx`. The place counts and dates are dummies.

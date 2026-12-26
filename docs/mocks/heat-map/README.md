# Heat map dials on the Location screen

> **Status:** Plan · **Last verified:** 2026-12-25

The GUI gate for tuning the Location heat map: three versions of where the owner sets how
wide each spot draws and how much time in one spot reads as red. **A** two sliders in the
Map sheet under Heat map, **B** a strip floating on the map while it shows heat, **C**
preset buttons in the Map sheet. **The owner picked A (2026-12-25): it is the binding spec**,
built as `HeatSliders` in `frontend/src/screens/LocationScreen.tsx`. The heat and its
points are dummies.

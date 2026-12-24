# Settings → Access mocks

Three versions of the debug-token card, drawn on the owner's phone screenshot of the old
page (a cramped mint row, boxed name pills, timestamps with seconds, uneven Suspend and
Revoke). Interactive on the Claude canvas *Access page refresh*; the `.dc.html` files are
its artboards, kept here as the record.

- **A · Tidied in place** (`Main.dc.html`) — today's layout with a stacked form and
  same-size Suspend / Revoke buttons on every row.
- **B · Tokens first, mint in a sheet** (`B-tokens-first.dc.html`) — the list first, rows
  open on tap for their buttons, *New token* opens a bottom sheet.
- **C · On/off rows, new token on top** (`C-switch-rows.dc.html`) — **picked by the owner
  2026-12-23.** A switch and an ✕ per row; a new token appears at the top of the list with
  its Copy button. Binding for what is now `screens/DebugAccessLine.tsx` (DESIGN.md "Server settings → Access").

`built/` holds the shipped card in dev:mock: dark, light, just minted, and an armed revoke.

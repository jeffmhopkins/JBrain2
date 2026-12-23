# Chat Settings tab mocks

Three calmer versions of a chat's Settings tab (the left-swipe panel), after the owner's
screenshots of the old one: every setting a full card with a paragraph of help, caps
section labels, grey and white row titles mixed, uneven bottom padding, and a section label
showing through under the tab bar when scrolled. Interactive on the Claude canvas *Chat
settings, three calmer layouts*; the `.dc.html` files are its artboards, kept as the record.

- **A · One line per setting** (`Main.dc.html`) — **picked by the owner 2026-12-23.** Each
  setting is one row with its current value; a tap opens a sheet holding the choices and
  the explanation. A value that differs from its default reads in the accent. Binding for
  `frontend/src/agent/ChatPanel.tsx` and `SettingRow.tsx` (DESIGN.md "Full Brain lateral
  shortcuts").
- **B · Summary first** (`B-summary-first.dc.html`) — one sentence describes the chat, each
  underlined part opening its setting; only what was changed is listed, the rest behind
  *All settings*.
- **C · Same controls, quieter** (`C-quiet-inline.dc.html`) — today's inline controls with
  the explanations behind an info button.

`built/` holds the shipped tab in dev:mock: the tab dark and light, and the Future tasks,
Cameras and Keep this chat sheets.

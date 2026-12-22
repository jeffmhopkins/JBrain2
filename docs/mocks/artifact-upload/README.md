# GUI gate: adding a file to Artifacts without sending it

> **Status:** Living · **Last verified:** 2026-12-22 — the owner picked all four frames ("Add chip plus composer choice") on 2026-12-22; built as shown.

A file the owner adds to a chat's Artifacts is stored like any chat upload, but jerv's next turn is told only its key, name, kind and size, and reaches the bytes with a tool when asked (cast a video to a TV, play a track). `add-to-artifacts.html` is the binding spec, four frames on one page:

| Frame | What it shows |
|---|---|
| 1 | A steel **＋ Add** chip leads the Artifacts tab's find row and opens the phone's picker. |
| 2 | The file uploads in place: a tile with the person mark and a progress bar; no turn runs. |
| 3 | The chat shows a quiet "You added … to Artifacts" line above the next message, and jerv casts it by key without watching it. |
| 4 | The composer's ＋ asks once for a video, a track or a big file: "Just add to Artifacts" (the default) or "Send with my message". |

`tokens.css` is a copy of the app's tokens so the mock reads true. The build: `backend/src/jbrain/api/chat_attachments.py` (`/sessions/{id}/shelf`), `agent/attachment_content.py` (`shelf_note`), and `frontend/src/agent/shelf.ts`.

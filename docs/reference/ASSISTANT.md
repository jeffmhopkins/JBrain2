# JBrain2 — Assistant

> **Status:** Living · **Last verified:** 2026-12-21 — **The owner messages jerv while it works** (owner 2026-12-21: "Stop button when active with nothing in the chat, send button if I type something"; `agent/owner_notes.py`, `agent-jerv-v108`; the owner-approved mock is `../mocks/midturn-message/`): while a /chat turn runs, typed words turn the composer's Stop into Send and go to `POST /api/chat/runs/{id}/notes` (owner-only, keyed by the server-minted run id, at most 20 a turn of up to 8,000 characters). The note waits on the live turn's `OwnerInbox` and rides in on jerv's next tool result, after any helper news, framed as the owner's own message (not data; any tool result or helper join quoting that header is defanged at dispatch, `defang_owner_marker`, so a page cannot speak as the owner), recorded as that result's model-only suffix so a later turn replays it, and only on a round another round follows (not one that halts, defers, hits the error cap or is the last step). The loop then emits `owner_note_read` and the step keeps the note (`owner_notes`), so the PWA turns the waiting bubble (dashed, a clock) into a read one (two ticks, the time) under the turn, live and on reopen; `live-run` lists waiting notes for a reattach and says whether the turn takes notes at all (`takes_notes`), so a reattached plan step or reminder turn keeps Stop. Unread notes survive a transcript reload or a dropped-stream recovery. A note still waiting when the turn ends was never read, so the PWA sends it as the next message (its bubble says so); a 409 (the turn ended or takes none: a buffer-retry, Coder or headless turn) queues it the same way; a Stop hands unread words back to the box instead. Prior: **Only a tool that builds on the box takes a `pad:` file, a helper's brief refuses one, and a crew note passes one as written** (`../plans/BUILDER_AGENTS_PLAN.md` B1; `agent-jerv-v107`, `pad_write` v2, `agent/crewroles.py`): `padtools.TAKES_REFS` names the tools a `pad:<name>` argument is swapped for its file's text in (`pad_write`, `canvas`, `write_document`, `run_python`, `calculate`, the video, image and music makers, `track_score`, `save_report`, `plan`, `update_task`, `name_artifact`); any other tool refuses a call carrying one, so no file's text leaves the box by reference: a search, a fetch, `desktop` or `jcontrol` typing, a `reminder` prompt and an `ask_owner` card among them, where jerv writes the text out. A brief or `message_helper` call that is a reference is refused too (a helper cannot open jerv's pad), and the helpers' own crew notes pass one as written. A child's shape is one `CrewRole` (its exact allowlist, step, time and token caps, how many run), and every child is stripped of `NEVER_CREW_TOOLS` after the clamp: approvals and spawning, what reaches the owner or his devices, reads of the owner's data and media, and library writes, each listed by name. Prior: **Jerv sees, changes and takes down what is up on a TV** (owner 2026-12-20: "a TV cast status and ability to take it down", then "a way to just update it … without having to take it down", and "cast shouldn't show the image to the chat"; `cast_to_tv` v4, `../plans/JPANEL_CAST_PLAN.md` K3): `action: status` lists the TVs and the box's notices still up (the newest on each TV, with the time left and its id); `stop` takes one down by `notice`, or off the one `tv` named, with no card, since the sidecar only quits a cast that is still the box's; `update` casts in place of the box's own notice up on that TV (the card reads *Update what's on X*, a grant still skips it), the sidecar's `replace` letting it past the busy gate only while the screen still shows the box's cast, and with nothing up it is an ordinary cast. A cast's frame no longer shows in the chat unless `show` is set. Prior: **Jerv casts sound and video to a TV** (owner 2026-12-20: "an audio component so that the agent can announce information or music", then "full video … if it had an artifact it could cast that"; `cast_to_tv` v2, `cast/clip.py`, sidecar `POST /tvs/<id>/play`, migration 0331; `../plans/JPANEL_CAST_PLAN.md` K3): `artifact` takes a chat artifact key (`music:` a track played over the picture or a plain card, `genvideo:` or an uploaded video played as it is, `img:` a picture), and `say` announces words aloud in the read-aloud voice over the picture or the words; each is one 1080p H.264/AAC MP4 made when the owner approves the card (which shows the poster and how long it plays), from the artifact read again under the owner's session, played to its end up to 30 minutes. A web page is rendered to a picture or a video first. Prior: **Jerv casts a picture to one of the house's TVs, on the owner's card** (owner 2026-12-20: "cast this image to my parents TV should be all I have to say", approved "one-time or for the length of the conversation … for that specific television"; `cast_to_tv` v1, `agent/casttools.py`, migration 0330): jerv names the TV in the owner's words ("parents TV" is *Parents*), draws the frame when the tool runs (a picture alone fills the screen; with a title, the box's notice layouts) and keeps it as a chat image; a TV in use or unreachable is refused before any card. Each cast is a `cast` proposal showing that frame, its foot offering **Just once** or **This chat**; This chat (`POST /api/cast/grant`, owner-only, read from the stored card) lets that chat cast to that one TV without asking for a week (`cast_tv_grants`, per chat and per TV). The approved card casts through `CastService.send` with the frame read back from the chat image, and a TV that turned busy since holds the leaf. Prior: **`run_python` works on the chat's artifacts, with analysis libraries** (owner 2026-12-20: "allow it to have all artifacts" and "whatever libraries we would need for image or video or text or audio analysis"; `run_python` v5, `agent/sandbox_inputs.py`): `artifacts` takes up to 16 files by artifact key or bare id (`img:`, `music:`, `genvideo:`, `narr:<manifest id>`, `att:`), each as stored under `artifacts/` (a picture, track or video the box made by id under the owner's session; narration and uploads only from this chat, an upload under the chat's read context), sharing a 64 MB cap with `audio` checked before a blob is read, and each kind only for a turn that holds a tool already working with it (`sandbox_inputs.KIND_TOOLS`); a run handed inputs clears the sandbox's temp folder after as well as before; the pysandbox image adds pinned numpy, scipy, pandas, Pillow, soundfile and OpenCV (headless), its runner guarding only what the snippet itself imports and opens (a library may import `ctypes` for itself and read its own installed files and the zone data), each run held to one BLAS/OpenCV/FFmpeg thread, a refusal a `PermissionError` a library can fall back from, the image build running each library for real as the serving user (`deploy/pysandbox/libcheck.py`), at 1 GB a run in a 2 GB container; the owner's chip reads *pinned libraries* (was *stdlib only*). Prior: **A song with lyrics goes to YuE2, an instrumental to ACE-Step, and the owner can switch each music model off** (`generate_music` v7; `../plans/YUE2_MUSIC_PLAN.md`, "Which model, and the owner's switches"): with no `model`, sung lines go to YuE2 when it is usable and can take them, everything else to ACE-Step; YuE2 is refused for an instrumental, since it sings anyway; an ACE-Step song that missed goes to YuE2 next and an instrumental that missed to `xl`; a model switched off in Settings is refused by every render and marked in `generation_models`. Prior: **Jerv checks a track for silence, and analyzes tracks in `run_python`** (owner 2026-12-20, a 90 s video bed whose music had stopped early: `track_levels` v1, `run_python` v4, `music/levels.py`): `generate_music`, `edit_music` and a stems mix measure the render (RMS over 100 ms windows, silence 45 dB under the track's body or under -60 dBFS) and their result says when the music stops early, starts late or has a hole of 3 s or more (or that it plays through); `video_assets` stores a bed's silences on its `track` entry and names them in every summary; `track_levels` gives a track's level, peak, silences and a loudness timeline (zoomable with `start_s`/`end_s`/`step_s`); and `run_python`'s `audio` (up to 4 music_ids) puts each track in the sandbox as `audio/<id8>.wav`, 16-bit mono 22050 Hz decoded by the api's ffmpeg, under the pad's alone-on-the-box rule (`audio` is now a reserved pad name). Prior: **jerv can teach the voice a word** (`pronunciation` v1): `suggest` shows a picker card of respellings the owner hears and picks from, `save` stores a pick said out loud, `list` and `remove` manage the owner's word list. Prior: **jerv decides how often to revise and preview a video** (`agent-jerv-v105`, `check_video` v20, `video_assets` v4): `check_video` no longer caps revisions, drafts or rounds of stills. Prior: **A video renders while Jerv's turn goes on** (`../plans/HTML_VIDEO_PLAN.md` §V2; `agent-jerv-v104`, `make_video` v5, `video_status` v1): `make_video` returns as the render starts (it had waited up to 4 minutes, then handed a long render over mid-way and the turn ended on a promise to watch it later); the `generated_video` card itself shows the live render view, polling `GET /api/videos/{id}` and `GET /api/videos/{id}/strip`, and `tool_progress` no longer carries `fps` or `strip`; `video_status` reports where a render stands as text, and Jerv waits with `wait` between checks when it needs the finished video. Prior: **Jerv is told how helpers run, and when a part is worth one** (`../plans/JERV_HELPERS_PLAN.md` P1; `agent-jerv-v103`, `spawn_subagent` v9): each jerv chat turn carries a DATA-framed "[helpers this turn …]" line (`spawn.helpers_block`, read by the check `spawn_subagent` itself makes) saying helpers run beside it or one at a time, never naming the engine; the prompt asks for all four before a fan (they run beside jerv, three or more independent parts, about five or more searches or reads a part, each part doable from a brief alone), lets the owner's ask override the first three, and keeps the owner's details out of a brief; `POST /api/debug/tool-eval` gains 20 helper cases and an `avoid` expectation. Prior: **Jerv finds real photos on many sites, and moves off a host that rate-limits it** (`image_search` v1, `fetch_image` v4, `save_file` v2, `wait` v2, `reminder` v2, `agent-jerv-v102`): see "Agent selection", under `fetch_image`. Prior: **A web save that failed reads as failed** (`save_file`, `ToolOutput.failed`): see "Agent selection", under `fetch_image`. Prior: **jerv and its helpers talk while they work** (owner 2026-12-19: "tools so that agents and helpers can talk between themselves"; "approvals need to come back through the originating agent coordinator"): news on jerv's tool results, a wait timeout, check/stop/message a helper, `ask_jerv`, a crew board, and no approval tools for a helper ("No standing multi-agent orchestra"). Prior: **The owner takes Jerv's browser in one tap** (`../plans/JERV_DESKTOP_PLAN.md` D2, `desktop` v3): a turn that used the `desktop` tool, and a desktop screenshot card, carry a Take control button that opens Jerv's desktop over the chat with the owner already in control, and the tool tells Jerv to point the owner at it when a site wants a login. Prior: **The relays are loop-watched too, through one reader** (owner 2026-12-19: "They should all go through the same interface"): the jcode proxy, the Coder route, the GrowBot proxy, external sessions and the GrowBot prefix save all forward the gateway's body through `model_calls.relayed` (the `Tap` that meters it now also carries the adapters' loop watch), so a relayed stream caught in a loop ends with a `length` finish and `[DONE]` and its request is dropped; a whole-JSON relayed body arrives only once it is done, so it is metered but cannot be cut early. Prior: **Every model call is watched for a loop** (owner 2026-12-19: "All calls should have the loop watch enabled"): the loop watch (`llm/repetition.py` `watched`) wraps each adapter's one stream reader (`_stream_turn` in `openai_compat` and `anthropic`), so `complete`, `converse` and `converse_stream` alike are cut on a loop from their first token and end on a `repetition` turn (its partial tool call never run, its tokens billed at ~4 characters a token, the router's placed prompt estimate over the adapter's guess, and never calibrating or moving the prefix cache); a one-shot cut on a loop is asked once more, then refused; a buffered or sub-agent round cut on a loop is thinking, not the answer. It had watched only a streamed chat step past the base budget. The router keeps only a caller's `stop_args` and the pool's out-of-room stop. Prior: **A turn whose socket dies silently reconnects** (owner 2026-12-19, a chat frozen mid-canvas until a reload): the turn stream's keepalive is every 10 s, and the PWA reconnects a stream silent for 35 s from its last frame. Prior: **A watched chat step writes to its slot's room, on Gufo too** (owner 2026-12-19, a Research turn on Gufo cut off mid-think): the router's `FILL_SLOT_MAX_TOKENS` ceiling (32,768) is gone, so a streamed chat or watched plan step writes as much as its role's cap leaves past the prompt, and the loop watch and Stop are what end a runaway; on Gufo the step now fills too (it had kept the base 16,384 for want of a pool tender it does not need, since it backs a session's K/V page by page and reclaims idle sessions itself). Unwatched calls keep the base 16,384. Prior: **Jerv has its own desktop browser** (`../plans/JERV_DESKTOP_PLAN.md` D1, `desktop` v2): on a Coder desktop session it starts itself (`start` makes a Web-mode one with no repo; `stop` frees it) or the owner gives it (the session's ⋯ menu, or `PUT /api/coder/jerv-desktop`), Jerv looks, opens a URL, and clicks, scrolls, presses keys and types on the screen's 0-1000 scale, each act answered with a fresh screenshot re-encoded by the supervisor; offered on request, when the owner's words say "desktop" or "browser", with no approval cards (the owner's choice). Prior: **Helpers run beside jerv** (`../plans/JERV_HELPERS_PLAN.md` H1; `agent-jerv-v100`, `spawn_subagent` v8, `wait_subagents` v1): on a streaming chat turn `spawn_subagent` starts its `research` children in the turn's crew (`agent/crew.py`) and returns their ids at once; at most three run together (one semaphore across every fan of the turn, so jerv makes four), only on Gufo or a cloud route (another local engine blocks the fan as before); jerv keeps working and reads them with `wait_subagents` (`ids`, `first`), each summary once, as data. Their `subagent_*` events carry the spawn call's id and reach the PWA while jerv writes (`loop._with_live`). A round that answers with helpers unread becomes a recorded `wait_subagents` round the loop makes for it, then runs once more; the crew is closed in `run_stream`'s `finally`, so Stop or any other end cancels every helper. Off the streaming root turn a fan still blocks. Prior: **Jerv sets timers and reminders** (`reminder` v1, `agent/remindertools.py`, `agent/reminder_turns.py`, migration 0329 `chat_reminders`; owner 2026-12-19): `reminder` sets one (`in_minutes` or `at`, a clock time or ISO date-time in the owner's zone, at most 30 days ahead and 20 open per chat), lists or cancels it. When it comes due the owner's devices get a `reminder` notification with its message at once (tapping opens the chat), and jerv gets a new turn in that chat on the `prompt` it wrote for itself (or, with none, just tells the owner it went off); a turn already running there, or a full box, holds that turn until it frees, checked every 10 s by the web process's `ReminderRunner`, which runs it like a plan step (live broker, answer-only record, Stop works) on a brief of the clock, the chat's recent work and the reminder. jmolt's night hold defers the turn, not the notification. jerv's prompt comes back framed as its own note (data, held to what the owner asked for), not as an order; a turn that could not start is handed back for the next tick; and the brief says how late it runs and whether a phone was connected to hear the notification. A reminder set by a reminder's own turn is one deeper, the chain stops at depth 3, and a chat that ran 24 reminder turns in a day sets no more (the bound that holds when a chain passes through a plan step). `chat_reminders` is owner-only and domain-stamped like an artifact label (`has_domain_scope`). Prior: **Jerv saves pictures and files from the web into a chat's Artifacts** (owner 2026-12-19: "it should be able to save images or files from the Web to artifacts to use"; `save_file` v1, `fetch_image` v3, `agent-jerv-v99`, `agent/savetools.py`): see "Agent selection", under `fetch_image`. Prior: **Jerv can wait** (`wait` v1, `agent/clock.py`): a bounded pause of 1 to 120 seconds, for backing off a rate limit (a 429) or giving something time to finish, shown as its own step instead of a sleep inside `run_python`; a Stop ends it at once. Domain-less and `read`-class like `current_time`, so the curator wildcard holds it too. Prior: **A song's mix levels and versions from chat** (`agent-jerv-v98`, `edit_music` v5, `song_versions` v1): `levels` turns a stem down or up in percent ("drums at 50%") on the exact take, alone or over `remove`/`keep`, and `song_versions` lists a song's versions as the Versions tab tags them (v1, v2, ... with what each changed), puts one on a player card (`show`) and stars and files the owner's pick (`keep`). Prior: **jerv changes a stored song** (`agent-jerv-v97`, `edit_music` v4, `track_score` v2): both tools were registered since YuE2 Y3 but never on jerv's allowlist, so jerv could not call them; it now holds them, names a song by a music_id or by its name (a Music-screen song has no id in the chat), and is told "remove the drums" is `remove` alone and a note or chord change is `track_score` then the whole edited `score`. Prior: **Chats are titled by the server** (`../plans/TOOL_CATALOG_PLAN.md` T1; `agent-jerv-v96`): `name_session` is gone; `agent/chat_title.py` runs a `session.title` one-shot beside the turn in the small slot and the PWA hears `session_titled` (see "Chat lifecycle"). `check_video` v18, `canvas` v15, `web_fetch` v16 and `jcontrol` v8 are trimmed; `canvas` now says a chart of numbers in hand is drawn in the call (calc() bar widths, a viewBox in data units), no `run_python` first. — **Weather and news are one tool each** (`../plans/TOOL_CATALOG_PLAN.md` T1; `weather` v5, `news` v1, `web_search` v8, `agent-research-v21`): `weather` takes `when` (`today`, `week`, `past` with `start_date`/`end_date`/`detail`, or `storm`) and runs what were `weather`, `weather_history` and `hurricane` (`weathertools.build_weather_umbrella`; the three handlers and both cards are unchanged, and a v4 `range` still works); `news` searches with a `query` or pulls the curated feeds with a `category`, replacing `news_search` and `news_feed` for jerv and the research children alike. `research_report` v4 takes `action: show` (was `show_research_report`) and `external_video` v4 takes `show` and `channel` (were `show_external_video` and `check_channel`); the remove tools stay separate so no grant of an umbrella reaches a deletion. `radio` v1 takes `action` `listen`, `stop`, `aprs_on` or `aprs_off` (were `sdr_listen`, `sdr_stop` and `sdr_aprs_logging`); `aprs_recent` stays apart, a `read` tool over the heard log that other personas hold. `update_task` v2 takes `note` (was `task_note`, so a task is noted and closed in one call) and `plan` v8 with no `tasks` reads the plan (was `read_plan`), with `agent-jerv-v95` saying so. Old chats keep their old step labels, and a call to a retired name (a saved task's prompt can still name one) is refused with the replacement named (`agent/retired_tools.py`). Prior: **A chat's pad: text files the agent edits in place, with versions** (owner 2026-12-17: a video page rewritten from memory on every revision; migration 0323, `agent/padtools.py`, `agent-jerv-v94`, `pad_read` / `pad_write` / `pad_edit` / `pad_delete` v1, `run_python` v3, `check_video` v17, `write_document` v2): jerv keeps long work as named text files per chat (24 files of up to 1 MB and 8 MB in all, owner-only `chat_pad_files`, closed to jmolt's context by a restrictive policy), deletes them with `pad_delete`, writes them with `pad_write` (whole or appended), changes them with `pad_edit` (find-and-replace, all or nothing, the rule `check_video` edits already had) and reads a line range, the lines that hold some text, a file's history, an old version or a diff with `pad_read`. Every save keeps a numbered version with a note of what saved it (the last 20, at most 6 MB a file and 24 MB a chat, oldest trimmed first, `chat_pad_versions`). Any tool argument written exactly `pad:<name>` (or `pad:<name>@<n>` for a version) takes that file's text before the tool runs (`with_pad_refs`, wrapped around every handler by `load_registry(wrap=...)`), so a page or document passes by name and its call stays short (only for a persona that holds `pad_read`, and never in the pad tools' own `name`); a version is restored with `pad_write content="pad:<name>@<n>"`. `run_python` with `pad: true` gets the files in its working folder and saves back what it makes or changes, holding the sandbox alone (every slot; with `PYSANDBOX_SWEEP` the sandbox uid's other processes are killed by repeated `kill(-1)` passes and the temp folder cleared before and after, and the server makes itself undumpable) so no other run sees the files, and a file the owner restored or deleted during the run is not saved over; `versions: ["name@n"]` adds old versions read-only under `versions/`. `check_video` takes `draft_id` with `html` as a revision that replaces the page, and a recipe's page, a `read_video` page and a spent draft's broken page are put in the pad as `video-<id>.html`. The Artifacts panel lists the pad above the shelf; a file opens as a numbered listing colored by its extension, with its versions, their changes, Restore and Delete (`/api/sessions/{id}/pad...`). Prior: **Recorded narration is an artifact** (owner 2026-12-17): a `video_assets` call that speaks lines returns the `narration_lines` card of just those lines, and the artifact fold (`artifact_labels._from_view`, the panel's `fromView`) takes it as one audio artifact per recording, key `narr:<manifest_id>`, so `name_artifact` and `find_artifacts` reach it; a line plays from `GET /api/videos/assets/{manifest_id}/narration/{name}`, owner-only by the manifest's RLS. Prior: **A tool call cut off by the output cap is retried, and a failed plan step keeps its work** (owner 2026-12-17, a video plan step that failed after 35 minutes on one 16,384-token call and left nothing in the chat): the round runs again once with a note to write in smaller calls (`loop_stopped`, `cause: "cut_off"`), a watched plan step gets the chat's 32k output room, and a failed or stopped step records its tools and thinking. Prior: **Artifacts are marked Final or Source, not kept** (owner 2026-12-17, from the music video chat: "artifact labeling needs two different types"; migration 0320, `agent-jerv-v92`, `name_artifact` v3, `find_artifacts` v3): a label's keeper flag becomes a `role`, **final** (the finished piece, ★) or **source** (an approved part a final was built from, ◆, linked to it by `source_for`, the final's key); unmarked is a draft, and every keeper became a final. `name_artifact` takes `role` and `source_for` (a link alone makes a source; marking it final or none drops the link; an old `keeper` call still means final), `find_artifacts` takes `role` and `source_for` (a final's sources), the per-turn "Named artifacts" block lists finals, then sources, and jerv is told to mark the result of finished work final and each part it was built from a source for it. Prior: **Jerv keeps a picture set's cast, checks it, and picks the HD klein itself** (`agent-jerv-v91`, `generate_image` / `edit_image` v6; from the pig-mud video chat, where 5 of 11 stills lost or gained a character and the turn called the cast consistent without looking): a set of related pictures starts from a cast line (each character, how many, and one look that tells each apart) pasted into every prompt, each edit describes the whole frame, and every picture is checked against the cast line with `view_images` before the set is called done; jerv picks `model: hd` (klein 9B) unasked for a frame with four or more characters, a close-up where a face must read well, or a second try at a picture the standard model got wrong, and then for the whole set so every frame comes from one model; an hd render it chose that is refused for memory, or a 9B not installed, is redone on the standard model. A blind model checks the set with `analyze_image` / `compare_images`. Prior: **A long turn's cost guardrail counts what the engine reads fresh, and a video made this turn can be named** (from the pig-mud video chat): the loop bills a round its uncached prompt tokens plus its output (`loop._billable_tokens`; the cached prefix and replayed reasoning are free), since billing the whole re-sent chat ended a 58-step video turn on `budget` at 2M having read ~0.4M; `name_artifact` finds a picture, track or video made earlier in the same turn by id, and takes `video:` for a made video's `genvideo:` key (`artifact_labels.artifact_finder`). Prior: **A chat's plans are artifacts, and `find_artifacts` lists a plan's work** (`find_artifacts` v2, `agent/artifact_labels.py`): the shelf fold takes each `plan_card` as a `plan:<plan id>` artifact (titled by the plan), ties what a turn made to the plan that turn wrote past its draft, and `describe` says *made for plan:<id>*; `find_artifacts` takes `kind: plan` and `plan` (a plan key or its id prefix) to list one plan's work, and `name_artifact` names or keeps a plan like any artifact. Prior: **Jerv works around a walled page and stops rewording a search that keeps missing** (`agent-jerv-v90`, `web_search` v7, `web_fetch` v15; tool-use review 2026-12-07): an identical search (case and spacing aside, same options and limit) run twice in a turn is refused without searching, and a reworded one with the same options that brings back at least half the same pages says so and names the ways to change approach (`ToolContext.web_searches`); a bot wall, paywall or skip-listed site now comes back naming another copy, and `browse` (open for that site) for anything but a paywall, instead of a bare "could not be fetched"; a `find` that missed on a page under `THIN_PAGE_CHARS` says the page is not the content and opens `browse`; and a short page titled and reading "Verifying your connection" counts as a bot check. Prior: **The Traveller rules companion reads the book before it cites it** (`agent-traveller-rules-v4`; `traveller_rules_search`, `traveller_rules_read`, `rpg_characters` v2): it cites only book text it read in the chat, a search snippet points at a section to open rather than standing in for the rule, an empty search names the loaded books (it had been read as "no book loaded") and a long query retries on any of its words, a sheet already read in the chat is reused, an exact repeat read in a turn is answered from the turn's memo with a note, and it offers a character rewrite only when that tool is in the turn. Prior: **A made image's result says whether the model has seen it, and dice odds are counted, not guessed** (from the 2026-12-07 tool-use review): `generate_image` / `edit_image` results tell a seeing model the picture is attached and to say what it actually shows (and when the edit missed), and a blind one that it has NOT seen it, instead of "describe it" (`edit_image` v5 also says to look at the source before editing one part of it); `calculate` (v2) gains `dice_at_least`, `dice_at_most` and `dice_exactly` (exact, counted over every roll) after hand-built 2d6 formulas returned 183%; `run_python` (v2) leads its result with a failed check, a failing `assert` or a printed check line that reports a failure, and says not to answer with those numbers; the tool-use review's judge (v4) knows an attached picture was in the agent's view. Prior: **An image id under the wrong list still finds its image** (`view_images`, `compare_images`): an id in `image_ids` that names an attachment, or the reverse, is looked up as the other kind before the call misses (Qwen4 zoomed into the owner's photo six times with it in `image_ids`, every one a miss, then again with `attachment_ids`), and a `view_images` miss is labelled "not found" on its step row instead of reading as a look that worked. Prior: **Jerv's `check_ai_image` and `check_ai_text` are removed** with the `aidetect` sidecar and the image viewer's *Is this AI?* (owner: not useful enough). Prior: **Jerv names, notes and keeps a chat's artifacts, and searches them** (`agent/artifact_labels.py`, migration 0316, `agent-jerv-v89`): `name_artifact` puts a name, a note and a keeper mark on any image, track, video, report, document or upload in the chat (an image made earlier in the same turn by its id), `find_artifacts` searches them by name, note or title, and a chat with labels gets a DATA-framed "Named artifacts" list each turn (keepers first, at most 20). Prior: **Jerv writes Markdown documents** (`write_document` v1, `agent/doctools.py`, `web`-gated jerv-only): a title and the whole Markdown, shown as the `markdown_document` card and kept in the chat's Artifacts, where the owner shares, downloads or copies it; writing the same title again replaces it there. Prior: **A model that sees gets `view_images`, not the blind image reads** (`agent-jerv-v88`, `view_images` v1): a turn whose model sees pictures has `analyze_image` and `compare_images` hidden (`toolregistry.vision_hidden`, applied by the loop and the warm-prefix prime alike, the picture twin of `video_hidden`), since their "you cannot see" wording sent Qwen4 to them for its own renders; it gets `view_images` instead, which puts chat images back in its own view by id (a picture that dropped out after compaction, or several together), and with `region` (0-1000 fractions) zooms into one image cut from the full-resolution original, its result naming how much more detail that is than the whole-image view, for small text. A text-only model keeps the two reads and never sees `view_images`. An attached image's note points a seeing model at `ocr` for exact text. **Qwen4 watches video itself, and `analyze_video` steps aside for a model that does** (`agent-jerv-v87`, `watch_video` v2): Qwen4's catalog entries now take video at one frame a second like Flash-Next (a 13 s phone clip measured 11.6k prompt tokens and 44 s on the box), so a short attached clip goes to the turn inline; a turn whose model sees video has `analyze_video` hidden (`toolregistry.video_hidden`, applied by the loop and the warm-prefix prime alike), and a clip too long to inline is pointed at `watch_video`; `watch_video` carries the watched span's speech as a timed whisper transcript, transcribed once per file. Prior: The **Auto-approve plans** switch is under Settings → Assistant, no longer Web. Prior: **`generate_music` waits for a sung track's lyric check** (up to 90 s), so its result says what share of the lines were sung and names any skipped before jerv calls the song done; a longer check is left to `track_lyrics`. Prior: **jerv gains `check_ai_text`**: is a piece of writing (pasted text, or an attached text file or PDF by id, so the file is checked exactly as written) AI-generated, scored by the on-box Desklib detector and reported with its score and the evidence-not-proof caveat; an attached text file's and PDF's turn label now carries its id. Prior: **jerv gains `check_ai_image`**: is a chat image (an attachment, or one generated, grabbed or fetched with `fetch_image`) AI-generated, scored by the on-box `aidetect` detectors and reported with each detector's score and the evidence-not-proof caveat. Prior: **A plan call padded with numbered empty tasks is stopped before it runs** (`agent/runaway_args.py`): the loop watches `plan` and `update_task` arguments as they stream, and a call holding three empty titles, or whose last 2,000 characters are one block repeated once digits are masked (`t1.19`, `t1.20`, …), is dropped like a router-stopped loop (`repetition`, retried once with the loop note); the router's own argument watch keeps digits, since other tools' shapes differ only in their numbers on purpose. Prior: **A plan's continuation step sees the chat's recent work** (`continuation.recent_work`): besides the plan, it is handed the chat's last three turns, reaching back at least to the owner's last message, cut short (the owner's words, a turn's last 12 tool calls with their arguments, brief and the start of the result, the start of the reply; 12,000 characters, inside the untrusted-data boundary), and the seed tells it to close a task whose work that shows already done rather than redo it; a step that ran from the plan alone had asked the owner to paste a draft id for a render that had already happened. `video_assets` (v2), called with nothing, also names the chat's pages, videos and narration words. Prior: **A plan is approved in its pop-up, and nothing is worked before then** (`agent-jerv-v85`, `plan` v7): a draft never shows inline in the chat; the PWA opens the plan pop-up (the composer pill's sheet) for it, and the pill reads "awaiting approval". Writing a draft ends the turn (`plan` halts with stop reason `awaiting_approval`, "Waiting on your approval"), a draft's statuses can't move, and `update_task` and `task_note` refuse it until the owner approves (auto-approve, when on, skips all of this). Prior: **Charts are `canvas` pages; server metrics show a card only on request** (`canvas` v13, `generate_image` v4, `query_server_metrics` v3): `render_chart`, `render_bars` and `chart_measurements` are retired (owner 2026-12-15), and `canvas` tells the model to draw a bar or line chart as a page in CSS and inline SVG; `read_labs` keeps its own interactive lab plot; `query_server_metrics` returns only the numbers unless it is passed `show: true`, which adds the sparkline card. Jerv draws charts on `canvas`; the Full Brain (curator) does not hold `canvas` (a `web`-class grant), so it now plots only lab trends. Old chats keep their chart steps and cards. Prior: **Jerv narrates a plan on its card, and plans can approve themselves** (`agent-jerv-v84`, `plan` v6): `update_task` moves one task without resending the list (its status, its one-line result, a short `progress` line shown under a running task, or `add_subtasks`); sub-tasks, statuses and progress never send an approved plan back for approval (a sub-task added after approval is re-fed marked as jerv's own, not the owner's instruction), while a new top-level task or a reworded one still does; and the owner's **Auto-approve plans** switch (Settings → Web, `plans_auto_approve`, off by default) approves a plan as it is saved and a changed one again as written. Prior: **Jerv reads a song's timed lyrics** (`../plans/MUSIC_GEN_PLAN.md`, "Lyric check"): after `generate_music` (v4) stores a sung track, the box transcribes it with whisper and lines the heard words up against the lyrics, the `music.lyrics` one-shot (follows `agent.turn` in the small slot) settling the doubtful lines; `track_lyrics` returns each line's status (sung, changed or skipped), times and confidence, and the heard words on request, waiting up to 90 s for a check still running. `generate_music` sizes a song with no `seconds` to its lyrics and refuses a length too short for them. Prior: **A loop is retried once, and the owner is told**: a round the loop watch stops as `repetition` is thrown away (its text moved to the thinking trace) and run again once with a short note from the app asking for a different path, sent as a trailing message on that retry only; a second loop in the same turn ends it as `repetition`. Each stop emits `loop_stopped` (`retrying` true, then false), and the PWA shows an amber note on the turn; a reopened turn gets its run's `stop_reason`, so a turn that ended on a loop still says so (a loop that was recovered is shown only live). Prior: **No token streams unseen**: a tool call's arguments stream as the model writes them (`ToolCallChunk` from both adapters, `tool_call_delta` to the PWA at most every 0.25 s with the call's length so far), shown as a live "Writing canvas · 12.3k chars" block with the argument's last lines and on the status line, and dropped when the call lands as `tool_call`; they count toward a call's written tokens and decode speed on the vitals page and the context meter, and the loop watch (`llm/repetition.py`) reads them, so a call whose arguments loop is stopped as `repetition` before it runs. A slot-filling chat step (`fill_slot`) is capped at `FILL_SLOT_MAX_TOKENS` (32,768) rather than its slot's room: a runaway argument had decoded 30k tokens over ~15 minutes while the vitals showed 549 written at 0.7 t/s. Prior: **Jerv makes videos** (`../plans/HTML_VIDEO_PLAN.md` V2, `agent-jerv-v79`): `video_assets`, `make_video`, `check_video` and `read_video` on the `videorender` sidecar; photos plus a track is `video_assets` then `make_video recipe=slideshow`, with no question back. Prior: **A figure is shown once, when it is right** (`canvas` v12, `agent-jerv-v78`): a seeing model's `show` sent with ops on a placed figure is held until it has checked that render, and then goes on a free no-ops call; one figure posts at most two cards a turn; the result after a show says every show is another card (live, one figure posted six cards, two clipped). Prior: jerv's `generate_image` (v3) and `edit_image` (v4) take `model` (`standard`, or `hd` for FLUX.2 [klein] 9B), and `generation_models` names the 9B and the argument that picks it. Prior: **A stray wrong-language word in an answer is repaired before it streams** (`agent/script_guard.py`, local routes only): from the first Chinese, Japanese, Korean, Thai or Cyrillic character in a script the owner has not written (outside a code fence), the loop holds the answer until 32 clean characters or a line end follow, and the `agent.script_repair` one-shot (follows `agent.turn` in the small slot) names what each marked phrase meant; a phrase quoted from a tool result, a mostly-foreign stretch, or one the repair says is meant stays, and any failure (8 s cap, at most 3 repairs a turn) keeps the original. Only the streamed and stored answer is repaired; the round text the next round is sent stays the model's. Prior: **One figure tool** (`../plans/FIGURE_TOOL_PLAN.md` F2, `canvas` v11, `agent-jerv-v77`): `canvas` absorbs `render_html` and `show_canvas`. A blank figure is a page (flowing, measured to fit, or fixed with components placed at x, y) of id'd html components and marks, rendered as one 2x document through `htmlrender`; a photo figure is unchanged; `set` / `resize` / `edit` change one component without rewriting the figure; `show: true` (with a caption) posts the card. Every model gets the tool: photo figures and shape marks stay limited to the measured vision models, refused by the handler (the served model is resolved once per turn and the gate fails closed), and only `crop_regions` is still hidden from the tool list. Old chats keep their `render_html` / `show_canvas` steps and cards. Prior: jerv's `generate_music` (v3) takes a `title`, the song's name from its hook or chorus (or an evocative one for an instrumental), stored on the track and shown on the `generated_music` card; a launcher track is named afterwards by the `music.title` one-shot, which follows `agent.turn` in the small slot like `research.title`. Prior: `web_search` holds every hit to its `sites` / `exclude_sites` filters, whichever tier answered, and SearXNG's Bing engine is off: from the box it searched only a query's first word ("A site filter is a promise, not a request"). Prior: Text over a picture is laid out in percent (`render_html` v5): `render_html` (and a canvas `html` block) now takes a photo the owner attached to the chat by its full id as `jbrain-image:<id>`, read under the chat's attachment context like `analyze_image`; tool pictures are shown to a seeing model at 2000 px on the long side (`chat_images.MODEL_VIEW_SIDE`, under the Qwen-VL projector's ceiling and Anthropic's many-image limit; `edit_image` v2 points captions on an attached photo at `render_html`; at 1280 a picture was stretched to the 2048-token floor); the tool says text over any picture is its job even when the owner says "canvas" (canvas is for pointing at things), to size the page to the picture's shape and place overlays in percent read off the picture, and to write the markup once in the call; `analyze_image` names the picture's real pixel size when it hands it over, and a render's result names the CSS page behind its 2x pixels, and a model that sees the render is told to check it itself and leave `look` (a blind model's second vision call) out; both `render_html` and `canvas` (v10) now say to draft an uncertain layout, look at the result and fix it, rather than settle placement in the thinking (a live pelican stat card spent its longest round converting positions between an imagined 1280x960 view, the 1024x768 picture and a 1200x900 page, and drafting the page in its thinking before writing it). Prior: The PWA's Proposals panel is retired for a per-chat Artifacts panel: every chat-staged kind but `intake-link` (now including `owner-prefs` and `remove-research-report`) is acted on in its inline card, and the chip that remains opens the tree in a sheet; `GET /api/proposals` keeps serving but has no PWA reader ("Acting on a Proposal inline"). Prior: jerv gains **`generation_models`** (prompt `agent-jerv-v76`): which image and music models the box runs, with their settings, called before researching how to prompt them. Prior: jerv's `generate_music` and `make_loop` tracks are stored outside the Music library (migration 0306's `in_library`), and their results tell jerv the card's *Add to library* files them there. Prior: jerv gains **`make_loop`** (prompt `agent-jerv-v75`): a seamless loop of whole bars cut from a chat track or a new render by the loop toolkit, stored as a FLAC row and shown on the `generated_music` card with Loop on. Prior: **An image id may be shortened to its first 8 characters** in every image tool's source id (`chat_images.id_prefix`; an ambiguous prefix is a miss, never a guess), each made image's result says so, and Jerv is told to take an id from the result that made it, not recall it character by character (`agent-jerv-v74`; a live chat spent 4m47s doubting a full id it had right). Prior: jerv gains **`generate_music`** (prompt `agent-jerv-v73`), an ACE-Step 1.5 track from chat, instrumental unless it passes lyrics, through the Music launcher's render core, shown as the `generated_music` player card. Prior: **`spawn_subagent` is one flat fan of `research` children** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P4, `spawn_subagent` v7, `agent-jerv-v72`): the staged `waves`, `feed` edges and template-bound briefs are gone with the `review` and `summarize` personas (old child sessions under those names run as `research`), a `waves` call is refused with a pointer to a plan, and the unused per-persona `web_search`/`web_fetch` budgets and the engine-only preset fields (`min_reads`, `news_feeds`, `lean_tail`, `output_kind`) are removed. Prior: **The old research pipeline is gone** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P4): `deep_research`, `deep_produce` (the curator's grant included), `deepest_research` and `decompose_research` are deleted with their engine, the deepest background runtime and its checkpoint table (`*_drop_research_run_state` migration), the `compare_candidates` preset and the research-only child personas (`research_scout`, `research_fetch`, `research_deep`, and the library and report twins); research is a plan filed with `save_report` (`agent-jerv-v71`), a `news` Task no longer seeds a sub-agent fan, and old chats keep rendering their cards. Prior: A photo attachment reaches the turn model upright: its EXIF rotation is applied before the bytes are sent (also for `analyze_image`, `compare_images` without vision, and OCR), since llama.cpp reads raw pixels and a sideways phone photo cost Jerv minutes working out which way was up. Prior: A `crop_regions` crop pastes onto another picture through a canvas `html` block (`<img src="jbrain-image:<id>">`), and the canvas and crop tools say so (`canvas` v9, `crop_regions` v5). Prior: Jerv trusts a result that says a picture is attached and reads canvas positions straight off it as 0-1000 fractions, with `canvas` naming each tone's color (`agent-jerv-v70`, `canvas` v8; from a live chat that spent its thinking on whether it could see, a guessed display size and the tone colors). Prior: Earlier photos and clips stay in view with no time window, up to a context-scaled cap cut in chunks (64 images on a 1M window), so a fast photo chat no longer re-reads its whole prompt each turn. Prior: **On a model that can see, jerv's image tools hand it the picture** (`ToolOutput.images`, `chat_images.model_view`) instead of asking a second vision model: `canvas` returns the canvas after every call (and takes `units=norm1000`, as `crop_regions` does), `render_html` its render, `analyze_image` the image (its verbatim-text pass still runs), `compare_images` each image, `grab_frame` / `fetch_image` the still, `generate_image` / `edit_image` the result; the separate vision call remains only for a text-only model (`agent-jerv-v69`, which also routes coordinate math through `run_python` or norm1000). Prior: A canvas `html` block places a chat picture by `jbrain-image:<image_id>`, as `render_html` does (`canvas` v6). Prior: `plan(template=…)` starts a research plan from the candidate presets, each task with a server-set brief (`agent-jerv-v68`). Prior: Jerv paints pictures again: `generate_image` / `edit_image` drive the shared FLUX.2 [klein] render core, and `render_html` inlines a chat image named `jbrain-image:<image_id>` (`agent-jerv-v67`). Prior: The daily news briefing moves to its own `news_briefing` tool (`agent/news_briefing.py`); `deep_research(preset=daily_news)` delegates to it. Prior: **Research as a plan** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P3, `agent-jerv-v66`): `save_report` files a report jerv wrote by working a plan, after checking every citation against the pages its tools read in this chat; `deep_research` stays the default beside it. Prior: **A plan's keep-going budget** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P2, migration 0298): the auto-continuation chain stops on steps, tokens or time, larger for a plan approved to **Run in background**, and Approve is tied to the write the owner saw. Prior: **Jerv's plan is a task list, and Jerv can ask** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P1): `plan` writes tasks with sub-tasks, statuses and one-line results (`agent_session_plans.tasks`, migration 0296; `body` is rendered from them), `task_note` records a task's findings, a rewrite that changes an approved plan's work sends it back for approval, the re-fed notes ride inside the untrusted-data boundary, and Jerv holds `ask_owner` with a `recommended` candidate. Prior: **A stretch of answer after a tool round starts a new paragraph, and read-aloud speaks each stretch as soon as the model moves on.** Interleaving models (Qwen4, Flash-Next) write, call a tool or think, then write again; each stretch arrived with no break, so "…the manifest." ran into "**Roughly 190 hours**" on screen and in the stored turn, and auto-play held the first stretch (a full stop with no space after it is no sentence end) until the next one finished, often minutes later. The loop now opens each round's text after a tool round (once some answer exists) with exactly one blank line, in the streamed answer only (`loop._ProseBreaks`); the round text the next round is sent stays the model's, and the prose replay takes the break off again (`history_replay._round_text`), so a follow-up still extends the last prompt, and the PWA's auto-play flushes the text up to the last tool call, or all of it while the model is thinking (`useReadAloud.sealedLength`). A box voice render that never answers fails over to the device voice after 45 s instead of holding the queue, and "St.", "Mt.", "Gov." and other titles before a name no longer split a sentence. Prior (2026-12-11): **A slot-filling stream is also stopped on a near loop, and Qwen4 is shown its own earlier thinking.** The stream watch (`jbrain.llm.repetition`) stopped only an exact repeat, so a thinking trace that kept coming back to the same few sentences, reordered or reworded slightly, ran to the end of its slot. It now also stops `repetition` when most of the last ~12,000 characters' prose sentences are the same few said again (case, punctuation and spacing ignored; only prose lines read, so list items, headings, table rows, code and data never count and a templated answer whose sections share their bullets is not cut; nothing judged before ~6,000 characters; digits kept, so numbered cases stay distinct). Qwen4's catalog entries now replay each step's reasoning like Flash-Next (`preserves_reasoning`, the model card's `preserve_thinking` default), and the owner can turn that replay off per engine on the LLM screen's reasoning card (`PUT /api/settings/llm/engine-replay/{engine}`, on by default). Prior (2026-12-10): **The Traveller rules companion** (`traveller_rules`, migration 0288): a Research persona that holds the rules books on the box (whole when they fit the turn's model, else their contents and a section reader), reads the owner's RPG characters, campaigns and game logs as the table knows them, and may rewrite a character's appearance or history (see "Agent selection"). Prior: **A streamed chat step on a pooled local model (Qwen4, Flash-Next) has no fixed output cap** (since capped at `FILL_SLOT_MAX_TOKENS`, above): it runs to the room the interactive slot's cap leaves after the prompt (`fill_slot`), while every other route, role and unstreamed call (the truncated-stream re-issue included) keeps `TURN_MAX_TOKENS` (16,384), which had cut a 4-page SVG comic off mid-thought after ~4m50s. The pool guard books only `BOOKED_OUTPUT_TOKENS` (16,384) ahead of what a generation holds, for its own placements and for a busy slot it reads in `/slots`, and while such a reply runs it re-checks every `TEND_S` and evicts idle slots to keep that buffer (`KvPoolGuard._tend`); when nothing idle is left and less than `OUT_OF_ROOM_TOKENS` would fit, the router ends the reply as `max_tokens` before llama-server fails every busy request. Only a call the guard placed fills its slot; an unpinned one keeps the base. Two stops guard a runaway: the owner's Stop, and `llm/repetition.py`, which ends a slot-filling stream whose last 6,000 characters are one block repeated (stop reason `repetition`, "Stopped — the model was repeating itself"); a tool call's arguments are not streamed as parts, so neither the loop check nor the out-of-room stop (which needs the pool full on two consecutive tends) can act while one streams: a tens-of-thousands-token argument on a pool full of busy work is the residual risk. A `max_tokens` stop reads "Stopped — ran out of room for one reply" instead of "Answered". Prior: **JControl text and Windows-key shortcuts wait on an inline approval card** (`jcontrol` v4, Proposal kind `jcontrol`, `jcontrol_executor`): text that isn't the owner's own words, and Win+R-style combos, stage a card with Just once / 5 min / 30 min / This chat (`POST /api/jcontrol/grant`), unless Settings say Always allow (`jcontrol_text`); Ctrl+Alt+Del and Ctrl+Shift+Esc stay refused. Prior: **Jerv can act on the owner's PCs through JControl when Settings say Read and write** (`jcontrol` v3, `action="act"`): points on a screenshot's 0-1000 scale, a fresh screenshot after each act, typed text only from the owner's own words (`ToolContext.owner_words`, `AgentLoop.hear_owner`) or after a later-turn confirm, Windows-key and security combos refused at the tool and the sidecar. Prior: **A tool can hand jerv's model a picture directly** (`ToolOutput.images` → `ToolResult.images`): on a vision route the loop (`AgentLoop.see_tool_images`) sends it inside the Anthropic tool_result, or as one user message of pictures right after the OpenAI/llama.cpp `tool` messages, charged like an attached image; a text-only route drops it and the text says to use `analyze_image`. JControl's screenshots are the first user. Prior: **Jerv can look at the owner's PCs through JControl, on request only** (`../runbooks/JCONTROL.md`): `jcontrol` (`agent/jcontroltools.py`, jerv-only) is in `toolregistry.ON_REQUEST` beside `jstream`, revealed only when the owner's own words name JControl and the owner's Settings switch (`jcontrol_enabled`) is on; it lists PCs, monitors and windows and takes screenshots through the `jcontrol` sidecar, allowlisted to looking at the tool and the sidecar. Prior: **Jerv can drive the owner's JStream studio, on request only** (`../runbooks/JSTREAM.md`): `jstream` (`agent/jstreamtools.py`, `web`-gated jerv-only) is in `toolregistry.ON_REQUEST`, which every agent loop hides unless the turn reveals it, and a chat turn reveals it only when the owner's own words in that chat name JStream. It pairs by asking JStream (found over mDNS by the `cast` sidecar; the owner presses Allow), lists JStream's MCP tools by operation, describes a plan's operation schemas in one look-up (`ops`) and calls them, singly or up to 12 in one batched step (`calls`, stopping at the first refusal; a step that can't be undone never batches); steps JStream marks as ones that can't be undone need the owner's yes in a later turn (a server-side two-step confirm), and stream keys and pairing never pass. Pictures it returns are kept for Jerv to read with `analyze_image` and shown in the expanded step (`step_images`), not the chat, unless Jerv passes `show=true`. Prior: **A reader 3xx is a reader miss** (security round 2): `_fetch_via_reader` no longer follows the reader's redirects, so a hostile page can't steer the api at an internal service. Prior: **The desk panel switches between conversations, and its chats are titled like the PWA's** (firmware-c6 0.0.15, owner 2026-10-12): `agent_sessions.origin` (migration 0239) marks a chat begun at the panel or in the PWA; the panel lists an agent's last ten of them and points its thread at one (`api/panel_convo.py`, behind the talk's gate), and the "Desk panel" placeholder no longer counts as a name (`session.is_unnamed`), so Jerv's in-turn `name_session` titles a panel chat ("Chat lifecycle"). Prior: **A desk-panel turn is the owner's words alone, and shows up live in an open PWA chat** (firmware-c6 0.0.14, owner 2026-10-12): the panel's brevity rides `ChatRequest.spoken` as an ambient `SPOKEN_TURN_BLOCK` beside the clock, not a prefix on his message (old rows are stripped as the PWA shows them); every live turn is announced on `GET /api/chat/events` (`agent/run_bus.py`), and an open chat attaches to one it did not start — his words from the live run's `question`, then the steps and the reply — and refreshes its session list; and JT2 carries a STEP_START/STEP_DONE pair per tool (`steps=1`). Prior: **Jerv can put a notice on the owner's desk panel** (`../plans/JPANEL_C6_PLAN.md` §2, wave C3b): `panel_notify` (`agent/paneltools.py`, `web`-gated jerv-only) sends a title, a body, up to four choices, a picture from the chat and a sound spoken in the PWA's voice, and with choices waits for the tap and returns it; the panel's refusal (offline, switched off, quiet hours until 06:30) comes back as words, not an error. Prior: **The desk panel's turn streams** (`../plans/JPANEL_C6_PLAN.md` §1, owner 2026-10-12): with `jt=2` the panel gets the turn as JT2 records (`api/panel_stream.py`) — the transcript at once, a status line per tool from the PWA's own step labels, keep-alives, the whole answer and its speech sentence by sentence — followed for up to 5 minutes; and the turn runs as the owner principal the PWA's logins use (`auth/owner.py`), not whichever owner row came first. Prior: **The owner's desk panel reaches the real Jerv and Dave** (`../plans/JPANEL_C6_PLAN.md` §5, owner decision 2026-10-12): a spoken turn from the C6 runs through `chat` itself as the owner, into a "Desk panel" thread per agent, behind a server-side per-panel allow ("Ways into a turn"). Prior: **Wormhole gates** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M12): `mc_wormhole_aim` (in the app, and in game once the asker has unlocked the Wormhole Seed) opens or re-aims the player's own gate at one of their own saved places, in a dimension they have been to, through a `scriptevent jb:wormhole` the jbrain pack carries out and answers (`agent/minecraftwormhole.py`); removing a saved place takes gates that led there dormant, and the item guide gains the Wormhole Seed. Prior: **Minecraft_Dave transports a player on request** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M10): `mc_transport` (`agent/minecrafttransport.py`), the persona's one acting tool, works only on an in-game turn, for the asker, to one of their own saved places. It hands the place to the jbrain pack (`scriptevent jb:transport`), which checks their Tricorder, a Power Pack, the world's "Power Pack teleport" switch and the dimension, asks Yes or No on a server form, and burns one pack only if the teleport lands. The tool reads the outcome off the console and logs a trip in the player's progress log (`auto`). The door leaves the tool out of a turn whose asker hasn't unlocked `power_pack_uses`, so its description never names the pack early (§M19). Prior: **Dave's fast path and item guide in game** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M18/§M19): a `/jb:dave` question that is clearly one of a few fixed requests (point me home / navigate to a place / clear the waypoint, save / forget / list places, where am I, where is a player, scans left, the nearest structure or ore) is carried out by the door through the same in-game tool handlers and answered with Dave's signed-off lines, with no model turn (`jbrain.minecraft.fastpath`); anything vaguer, or an outcome with no line, goes to the model as before. The exchange is written to the player's session as an ordinary user/assistant turn pair (no run row). `mc_players` takes a `gamertag` for where one player is. Minecraft_Dave's system prompt now carries an item guide (`minecraft_dave_guide.prompt`, `jbrain.minecraft.guide`): the owner's chats get every built item, and an in-game turn only the entries the jbrain pack says the asker has unlocked (`known` on the `dave` event), so a locked item is never in its context. Prior: **Minecraft_Dave's map card**: `mc_show_map` (PWA only, never offered in game and refused on a door turn) answers with the data-only `minecraft_map` view — slot, dimension, center, zoom, overlays and one focus (a death, the player, a saved place, a structure or a spot), no URL — that the app draws from the on-box tile route (`agent/minecraftmap.py`; DESIGN.md "`minecraft_map` tool-view"). Prior: **Minecraft_Dave in game, and saved places**: a player types `/jb:dave point me home` (the jbrain pack's custom command) and the api runs one headless Minecraft_Dave turn in that player's own continuing session (rolled over after 6 h idle), at **player tier** (`agents.narrow_for_ingame`: no web, console, admin or config tools, no `mc_player`), their words fenced, the reply a private `tellraw`; during the turn the tools answer only for the asker (`minecraft/asker.py`) and default to where they stand. `mc_place_save` / `mc_places` / `mc_place_remove` keep each player's named places per world (`app.mc_places`, migration 0228), and `mc_set_waypoint` takes `place` ("home" falls back to the asker's bed). Prior: **Minecraft_Dave sets each player's tricorder**: `mc_set_waypoint` points a player's Tricorder at a labeled place (stored per gamertag in the world by the kit's script); it reads the script's reply back rather than assuming. Prior: **Minecraft_Dave finds blocks**: `mc_find_block` gives the nearest blocks of any kind in explored ground ("point me to the nearest diamond"), with exact x, y, z. Prior: **Minecraft_Dave reaches the whole server**: reads run at once (`mc_server_log`, `mc_worlds`, `mc_backups`, `mc_server_config`, and a look-only console command through `mc_command`); any other console command and every server action (`mc_server_action`) stage a `minecraft` Proposal the owner approves inline, which runs the exact sidecar call it stored (`agent/minecraftadmin.py`). Prior: **Minecraft_Dave** (`minecraft_dave`, `../plans/MINECRAFT_BEDROCK_PLAN.md` §P1): a selectable KB-less persona for the family Bedrock server. Every chat is bound to one Minecraft player (`app.mc_chat_player`; it starts as the owner's `minecraft_gamertag` setting and changes only through `mc_player`), whose memory and open goals are appended to the system prompt each turn, fenced as data. Its goal, log and memory writes run without approval but refuse when the chat has no player. Memory has no whole-document verb: add, replace one line, remove one line (by its exact text), with replaced and removed lines kept as history. It runs on whatever `agent.turn` routes to, which on the box is the local engine. Prior: **YouTube needs a JS runtime**: `analyze_stream`'s yt-dlp resolve now runs the YouTube player challenge in a permissionless deno (the `deno` + `yt-dlp-ejs` wheels); without it every googlevideo read 403'd. Earlier: **A chat can be shared by link** (`../mocks/chat-share/README.md`, variant B): the Chats rail's **share** action mints a revocable, no-login link (`agent/chat_shares.py`, migration 0238); the public page (`/chat/s/{token}`, `screens/ChatShareApp.tsx`) renders the chat through the same `AgentTranscript` as the owner's view, current as of each load, with owner-only media (generated images, chat files, map tiles, live plans) shown as a placeholder. Also: `web_fetch`'s direct leg dials only the address it validated (`web/netguard.py`: no DNS-rebinding window; `is_global` plus explicit NAT64/IPv4-compatible/site-local denies), and the reader and solver are fenced on `fetchers` behind the `egress` proxy (security plan S2.3). Prior: **A desk-panel turn is the owner's words alone, and shows up live in an open PWA chat** (firmware-c6 0.0.14, owner 2026-10-12): the panel's brevity rides `ChatRequest.spoken` as an ambient `SPOKEN_TURN_BLOCK` beside the clock, not a prefix on his message (old rows are stripped as the PWA shows them); every live turn is announced on `GET /api/chat/events` (`agent/run_bus.py`), and an open chat attaches to one it did not start — his words from the live run's `question`, then the steps and the reply — and refreshes its session list; and JT2 carries a STEP_START/STEP_DONE pair per tool (`steps=1`). Prior: **Jerv can put a notice on the owner's desk panel** (`../plans/JPANEL_C6_PLAN.md` §2, wave C3b): `panel_notify` (`agent/paneltools.py`, `web`-gated jerv-only) sends a title, a body, up to four choices, a picture from the chat and a sound spoken in the PWA's voice, and with choices waits for the tap and returns it; the panel's refusal (offline, switched off, quiet hours until 06:30) comes back as words, not an error. Prior: **The desk panel's turn streams** (`../plans/JPANEL_C6_PLAN.md` §1, owner 2026-10-12): with `jt=2` the panel gets the turn as JT2 records (`api/panel_stream.py`) — the transcript at once, a status line per tool from the PWA's own step labels, keep-alives, the whole answer and its speech sentence by sentence — followed for up to 5 minutes; and the turn runs as the owner principal the PWA's logins use (`auth/owner.py`), not whichever owner row came first. Prior: **The owner's desk panel reaches the real Jerv and Dave** (`../plans/JPANEL_C6_PLAN.md` §5, owner decision 2026-10-12): a spoken turn from the C6 runs through `chat` itself as the owner, into a "Desk panel" thread per agent, behind a server-side per-panel allow ("Ways into a turn"). Prior: **Wormhole gates** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M12): `mc_wormhole_aim` (in the app, and in game once the asker has unlocked the Wormhole Seed) opens or re-aims the player's own gate at one of their own saved places, in a dimension they have been to, through a `scriptevent jb:wormhole` the jbrain pack carries out and answers (`agent/minecraftwormhole.py`); removing a saved place takes gates that led there dormant, and the item guide gains the Wormhole Seed. Prior: **Minecraft_Dave transports a player on request** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M10): `mc_transport` (`agent/minecrafttransport.py`), the persona's one acting tool, works only on an in-game turn, for the asker, to one of their own saved places. It hands the place to the jbrain pack (`scriptevent jb:transport`), which checks their Tricorder, a Power Pack, the world's "Power Pack teleport" switch and the dimension, asks Yes or No on a server form, and burns one pack only if the teleport lands. The tool reads the outcome off the console and logs a trip in the player's progress log (`auto`). The door leaves the tool out of a turn whose asker hasn't unlocked `power_pack_uses`, so its description never names the pack early (§M19). Prior: **Dave's fast path and item guide in game** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M18/§M19): a `/jb:dave` question that is clearly one of a few fixed requests (point me home / navigate to a place / clear the waypoint, save / forget / list places, where am I, where is a player, scans left, the nearest structure or ore) is carried out by the door through the same in-game tool handlers and answered with Dave's signed-off lines, with no model turn (`jbrain.minecraft.fastpath`); anything vaguer, or an outcome with no line, goes to the model as before. The exchange is written to the player's session as an ordinary user/assistant turn pair (no run row). `mc_players` takes a `gamertag` for where one player is. Minecraft_Dave's system prompt now carries an item guide (`minecraft_dave_guide.prompt`, `jbrain.minecraft.guide`): the owner's chats get every built item, and an in-game turn only the entries the jbrain pack says the asker has unlocked (`known` on the `dave` event), so a locked item is never in its context. Prior: **Minecraft_Dave's map card**: `mc_show_map` (PWA only, never offered in game and refused on a door turn) answers with the data-only `minecraft_map` view — slot, dimension, center, zoom, overlays and one focus (a death, the player, a saved place, a structure or a spot), no URL — that the app draws from the on-box tile route (`agent/minecraftmap.py`; DESIGN.md "`minecraft_map` tool-view"). Prior: **Minecraft_Dave in game, and saved places**: a player types `/jb:dave point me home` (the jbrain pack's custom command) and the api runs one headless Minecraft_Dave turn in that player's own continuing session (rolled over after 6 h idle), at **player tier** (`agents.narrow_for_ingame`: no web, console, admin or config tools, no `mc_player`), their words fenced, the reply a private `tellraw`; during the turn the tools answer only for the asker (`minecraft/asker.py`) and default to where they stand. `mc_place_save` / `mc_places` / `mc_place_remove` keep each player's named places per world (`app.mc_places`, migration 0228), and `mc_set_waypoint` takes `place` ("home" falls back to the asker's bed). Prior: **Minecraft_Dave sets each player's tricorder**: `mc_set_waypoint` points a player's Tricorder at a labeled place (stored per gamertag in the world by the kit's script); it reads the script's reply back rather than assuming. Prior: **Minecraft_Dave finds blocks**: `mc_find_block` gives the nearest blocks of any kind in explored ground ("point me to the nearest diamond"), with exact x, y, z. Prior: **Minecraft_Dave reaches the whole server**: reads run at once (`mc_server_log`, `mc_worlds`, `mc_backups`, `mc_server_config`, and a look-only console command through `mc_command`); any other console command and every server action (`mc_server_action`) stage a `minecraft` Proposal the owner approves inline, which runs the exact sidecar call it stored (`agent/minecraftadmin.py`). Prior: **Minecraft_Dave** (`minecraft_dave`, `../plans/MINECRAFT_BEDROCK_PLAN.md` §P1): a selectable KB-less persona for the family Bedrock server. Every chat is bound to one Minecraft player (`app.mc_chat_player`; it starts as the owner's `minecraft_gamertag` setting and changes only through `mc_player`), whose memory and open goals are appended to the system prompt each turn, fenced as data. Its goal, log and memory writes run without approval but refuse when the chat has no player. Memory has no whole-document verb: add, replace one line, remove one line (by its exact text), with replaced and removed lines kept as history. It runs on whatever `agent.turn` routes to, which on the box is the local engine. Prior: **YouTube needs a JS runtime**: `analyze_stream`'s yt-dlp resolve now runs the YouTube player challenge in a permissionless deno (the `deno` + `yt-dlp-ejs` wheels); without it every googlevideo read 403'd. Earlier: **A fetched address must have come from somewhere** (owner decision 2026-10-08, after jerv fetched an invented Alibaba OSS link): `web_fetch`, `fetch_image` and `browse`'s `start_url` refuse, with no network call, a URL whose registrable domain has not appeared in an owner message or a tool result this chat (`agent/url_provenance.py`, `ToolContext.seen_sites`), and jerv's prompt says never to type an address from memory (`agent-jerv-v63`; see "A fetched address must have come from somewhere" below). Prior: **Quoted code is fenced with its language** (owner request 2026-10-08): a GitHub blob view's header line names the file's `language:` (from its extension — an unambiguous one only), and jerv fences code it quotes with that tag (`agent-jerv-v62`), so the chat colors it (`DESIGN.md` "Code blocks"). Prior: **`web_fetch` reads public GitHub repos natively** (`../archive/GITHUB_FETCH_PLAN.md`): a repo, folder, file or raw URL is answered from an in-memory tarball snapshot — overview, whole-folder listing, line-numbered file with `#L` ranges, `find` across every file — with no new tool, no new parameter, no API and no token (see "`web_fetch` reads public GitHub repos" below). Prior: **A follow-up turn extends the last prompt exactly** (on-box, a follow-up to a 16-call research turn re-read the whole ~117k-token chat): on the local route each earlier jerv turn now replays as the model was sent it — every step's thinking (`preserve_thinking=true`), its own `now`/plan/artifact blocks, its rounds, its arguments' key order — from the per-turn record `agent_turns.wire`, within the replay budget, which now counts the thinking and blocks too; a cloud route keeps the prose replay (`PROMPT_CACHE.md`, "A follow-up is an exact extension of the last prompt"). Prior: **`news_search` no longer blanks under a window**: an empty windowed search is retried unwindowed (bringing back Google News, which a window skips) and held to the window by each story's own date. Prior: **A jerv chat's earlier tool results stay in view** (`../plans/TOOL_RESULT_REPLAY_PLAN.md` R1): its history is rebuilt from the transcript, each earlier turn's tool calls and stored results replayed, within a 64k-token budget whose boundary (`agent_sessions.replay_floor_seq`) only moves forward, in steps; older turns replay a re-run stub; a re-scope stubs everything before it; the client's text history is the fallback. Prior: **jerv watches a short attached clip itself** (`../plans/NATIVE_VIDEO_PLAN.md` §5): on Flash-Next a clip within 64k tokens (about 31 s) rides jerv's own context, anchored at its turn like an image, with its transcript beside it; a longer clip goes to `analyze_video`, which watches a clip of a minute or less whole and answers the tool's `question`. Prior: **A merge the owner asks for reaches past the note's domain, and a chat's answers reach the model.** In a general note's thread, "Dr. Brochia is Dr. Amit Barochia — merge them" staged nothing: the health record was invisible to the narrowed turn. `merge_entities` (v3) now looks a name it cannot see up once more on the owner's own unnarrowed session (`replytools._owner_wide`), by that exact name or id only, never listing what it finds, and files the card in the firewalled side's domain; only the owner's approval enacts it, as before. Separately, an answers-only reply to `ask_owner` in a Brain chat reached the model as an EMPTY user turn — only the note path rendered `answers` — so `clarify.chat_answers_text` now pairs them with the last turn's question set by id and renders the same `Q:`/`A:` text the PWA bubble shows. From the same Brain conversation's review: `read_entity` on a merged-away id now serves its survivor and says so (`entity_view` follows the fold, `merged_from`) instead of a live-looking stub the agent kept offering to fold; each fact line shows its stored value before the sentence it came from, so the agent stops offering to "tidy" a clean value; and `propose_correction` tells the agent a correction's facts land a minute or two after approval. Prior: **A spelling correction's fold keeps the corrected spelling** (owner report 2026-10-06: "Correction, barochia is the proper spelling" left "Dr. Brochia" on file and folded "Dr. Barochia" away). `merge_entities` takes `keep_name` — one of the pair's two names — shown on the approval card and applied after the fold, the old spelling kept as an alias; the sidecar also tells the model to look for the right spelling already on file before minting a new record (see the on-reply verbs below). Prior: **Every settled reply says how long the whole turn took** (owner request 2026-10-06): the stored transcript serves each assistant turn's `elapsed_ms` (run start → recorded at settle) and the live-run lookup its running `elapsed_ms`, so the PWA's "Thought for …" reads the turn's total wall time, live or reopened (see "reconnect" below). Prior: **The owner can see what `browse` did on the site** (`browse_trace` step view, binding mock `../mocks/browse-trace/a-timeline.html`): a timeline of the run's turns, each opening onto its commands, timings and a Thinking / Actions / Page-it-saw panel, built host-side from the run's trace, sanitized and capped, and never part of what jerv reads (see the `browse` section). Prior (2026-10-05): **`browse` runs the fast loop by default** (`../plans/BROWSER_FAST_LOOP_PLAN.md` L1): thinking off on every step (`agent-browse-fast-v1`, `reasoning_budget: 0`), one `act` tool (`browse_act/act.tool` v1) carrying up to five commands on per-run numbered elements, each gated and re-checked against a fresh look at the page, an extraction attempt on the start page before any action, and `done` carrying the answer so a verified run ends in one call; the B1 loop stays as the Settings **Browser agent → Classic** fallback (`browse_loop`). The fact check never counts a bare one- or two-digit number as evidence, but still requires it on the page (an invented one sinks its line). Extraction-first runs only on a start page that names every place or item the goal names; a click that opens a new tab follows it through the URL gate; collapsed controls keep their numbers on the count line. `web_fetch` appends a page's embedded structured data (JSON-LD, microdata, hydration state, Gatsby page-data) as fenced page data. A second `browse` of the same site in one turn is refused (`ToolContext.browsed`), and jerv searches for the place's or item's own page first (`agent-jerv-v58`). Prior: **A browse step's thinking is capped per request.** `browse.prompt` (`agent-browse-v5`) declares `config: sampling: reasoning_budget: 320`; each step call sends it, through the adapter, as llama-server's `reasoning_budget_tokens` (local only), which forces the end of thinking at the cap — the `finish` decision had been spending ~1,550 thinking tokens (83 s). v5 also says `finish` is the whole decision: no re-checking, no working out the answer. Earlier the same day: **`browse` is fetch-first, enforced.** It is refused unless, earlier in the same turn, `web_fetch` of the same registrable domain said the page needs a browser (gated, JS shell, thin or hard-blocked), recorded by web_fetch on `ToolContext.browser_needed` and read by `agent/browse_gate.py`; `start_url` is required and there is no bypass (`agent-jerv-v57`, `browse.tool` v5). Earlier the same day: **The browse model navigates; the host reads the answer.** `finish` (v3) carries no answer: the host makes one extraction call (its own prompt `agent-browse-extract-v1`, the goal and the final page's text, no tools, effort none, 700 tokens) and checks the facts against the page's full text itself (every time and price, ≥80% of names and numbers, every line backed; else UNVERIFIED) — no evidence quote, no retry; a budget-stopped run with 30 s left tries it on its last page (`agent-browse-v4`, `browse.tool` v4). Earlier the same day: **A browse step prefills only its new tail.** The sub-agent's prompt is strictly append-only (each step's messages are the last step's plus the action and what it left — nothing sent is shortened or edited, budget notes included), a page it already saw comes back as what changed, the view is pruned harder (16k-char cap, far-off text dropped before controls), `finish` hands back raw facts for jerv to write up (`agent-browse-v3`, `finish` v2, `browse.tool` v3), and `browse.step` has its own Flash-Next slot (slot 8, `browse`) so a research agent cannot evict a run mid-way. Earlier the same day: **A browse run that stops short still hands back its page, and each step is cheap.** A run that ends on a budget, a loop or a silent model returns its final page's text (quarantined, one line between `<<<BROWSE PAGE TEXT BEGIN/END>>>` markers, marked UNVERIFIED) so jerv can answer from it; the sub-agent's prompt is append-only with the page last (message-level prefix-stable; token-level cache reuse unmeasured — the debug `/browse` trace now reports per-step `prompt_tokens`/`cached_tokens`), the quarantine NFKC-folds and strips every format character and nested/lookalike markers, `browse.step` runs at low effort, and the last two steps' page says to finish (`agent-browse-v2`, `browse.tool` v2). Earlier the same day: **jerv can use a page, not just read it: `browse`.** A sub-agent drives a fenced headless browser (playwright-mcp) through the LLM adapter (`browse.step`, research slot) and returns a short answer as quoted data, with the URLs of the pages the host loaded; `web_fetch` now flags a location/store picker as `gated` and, with an unrendered JS shell, suggests `browse` (`jerv.prompt` agent-jerv-v56). See "`browse` — a page that must be used" below. Prior (2026-10-04): **A computation's `[=n]` marker is handed to the model, and the notes-grounding flag is a notes persona's only.** On an owner-facing root turn of curator, jerv or archivist (`agents.CITES_COMPUTATIONS`), every successful `calculate`/`run_python` result the MODEL reads now ends with the exact marker to cite it by ("Cite a figure from this result as [=2]"), numbered over this turn's SUCCESSFUL computations (`loop.is_computation`: a `code_run` view whose `ok` is not false) and stamped on the persisted view as `computation_index`; a failed run takes no number, and the step's own text stays clean. On the box jerv tried `calculate` on a date (the wrong tool, but it returned 0 rather than failing), then `run_python`, and cited the python figure as `[=1]`, opening the calculate call — a model told to count calls counts the wrong ones, so it now copies. `system.prompt` (agent-system-v15), `jerv.prompt` (agent-jerv-v55) and `archivist.prompt` (agent-archivist-v15) say to copy the marker. `VerdictEvent` gained `kind` (`grounding` | `arithmetic`), and a KB-blind persona (the same `reads_knowledge_base` bit that already suppressed the general-knowledge chip) gets no reflexion verdict at all: no notes-grounding verdict on either path (it cannot be true there), and, by the owner's ruling that those surfaces show no ⚠, no arithmetic tail verdict either — nothing else consumes it (Loop 1 persists nothing; buffer-retry scores grounding only). Prior (same day): **Flash-Next keeps its own thinking within a turn:** each tool step the agent loop appends carries that step's reasoning, replayed as `reasoning_content` (with `preserve_thinking=false`) only to a model whose catalog entry sets `preserves_reasoning` (Flash-Next) and only for the steps after the last user message; earlier turns' history stays text-only, and the slot estimate counts what is replayed (`FLASH_NEXT_ENGINE_PLAN.md` F3b follow-on). Prior (same day): **`web_search` asks SearXNG first, then Brave Search (metered, with a monthly query budget, key and usage in the new Settings panel), then Tavily.** Prior (2026-10-03): **Interleaved thinking stays readable:** on the owner-facing turn a `<think>`-tag local model (Qwen Flash-Next) keeps the text it writes between tools as answer (only harmony gpt-oss tool-round text is reclassified to the trace), and the PWA re-opens the thinking disclosure when reasoning resumes after answer text, with the answer so far left on screen and "Thought for" summing every phase. Prior (same day): **`web_search` searches Tavily first (SearXNG is the fallback), says when it is degraded, and a spent Tavily allowance is shown in Settings and announced on the owner's devices; DuckDuckGo is off.** Prior: **The archivist reads the HTML when a plain-text part is a stub, answers an exact repeat from a per-turn memo, and pages `gmail_extract` with `offset`.** Prior (2026-09-21): **A question is never the first move: `ask_owner` now carries a RETRIEVAL FLOOR.** Asked "when is my cardiology appointment tomorrow", the agent read an empty `read_appointments`, never searched, and asked the owner his own question back — the note saying 12:45 was one `search` away. Three wordings close it, because the model's own reasoning showed it weighing "search notes?" against "ask owner?" and reading the guidance as the second: `ask_owner.tool` states the floor (never ask for what a tool could fetch; in a CHAT, where there is no note to be stuck on, that floor is the whole bar) and forbids echoing the owner's own message back; `system.prompt` (agent-system-v14) adds that one empty result is not an answer — appointments, lists and the graph are PROJECTIONS of the notes, so an empty one means "nothing was projected", never "it isn't in the brain"; and `format_appointments` says so in the empty result itself, where the model actually reads it. Prior: **The agent can stop and ask in an ordinary conversation, not only in a note thread** (`../archive/SHOW_THE_WORKING_PLAN.md` W4). `ask_owner` no longer refuses a session with no note behind it: it records the question SET on the TURN — `recorded_args` carries the questions and their server-minted ids onto the transcript step, which is the only thing the PWA's question block is ever built from — and halts through the loop exactly as it does in a thread. It writes no ledger row and flips no conversation state, because neither exists for a chat; the consequence is deliberate and is O1 of that plan: an unanswered chat question dies with the conversation and never reaches the notes tab's queue, since a chat question has no note to correct and no expiry ladder to climb. The note thread's ladder (D2) is untouched, and a conversational answer mints no note (O2) — a fact worth keeping lands through the normal commit path because it is a claim about the world, not because of how it arrived. Held by `curator` (through `extra_tools`, past the NEVER_DEFAULT gate) and `teacher` (a tutor that guesses which reading a student meant teaches the guess), and **never** by a non-owner persona — three independent assertions now enforce that over `NON_OWNER_PERSONAS` rather than over the one persona that exists today, because widening the grant is exactly the change that could widen it by accident. No PWA change was needed: `asked.askStep` already built the block from the message's own steps. Prior: **The owner can add something to a note nobody is asking him about, and it reaches the correction path** (`AGENT_INGEST_REWRITE.md` §8, O16 decided — option 1). `note_clarifications` gained a second block shape (`kind = 'addition'`, question NULL): prose the owner types into a note thread that is not waiting, and prose typed beside a tap on one that is, are appended to the note as HIS words rather than refused or dropped. Both were dead ends before — the first reached no note at all, the second was the designed send losing its typed half — and both traced to `question` being NOT NULL. The block composes, chunks and re-ingests like any other, so the reply turn it drives holds the full on-reply surface (`owner_words_reached_note` is true) and `correct_fact` at an occupied address is how "the AI got this wrong" lands; nothing widens what the MODEL may retire on its own (constraint 5 untouched, `supersession.decide()` still not a verb). `OwnerReply.claimed` is new and is what `close_owner_reply` reads: an addition claims no question set and must not end a thread — least of all the worker's live pass. The PWA gets the door it never had, since the ask chip only ever appeared while a thread was WAITING: `GET /notes/{id}/thread` returns the note's conversation in any state, and **tapping the note opens it** — in **Entry's main view**, which is a conversation surface like Research and Full Brain, with the notes list as its session picker (owner's ruling, 2026-09-14: *"the default view of entry would be notes. And when you select a note, it basically loads a conversation the same as if I had swiped left inside of jerv and picked a different conversation"*; it was an *Add a thought* button for one day, then a `Thread` tab on the note screen for one evening, and he rejected both — the first as "another button" instead of the conversation itself, the second for growing a second composer: *"You should use the same omnibox as everything else"*). A `note_ingest` session is therefore an ENTRY conversation, not a Full Brain one (`useFullBrain.MODE_AGENTS`). Persona v10 says so. Prior: **The reply turn's fact verb rides the owner's words LANDING ON THE NOTE** (`AGENT_INGEST_REWRITE.md` R3, second review). Thirteen is the reply set's ceiling, not what every reply turn holds: `agents.narrow_for_unlanded_reply` takes `assert_fact` off a turn whose words never became note text, keyed on `clarify.owner_words_reached_note` (a D6 block landed and nothing the owner said was dropped) rather than on the thread's `waiting_on_owner` state, which a turn can hold while the note receives nothing — the designed send of §3b I7 drops the free text typed beside a complete answer set, an append can fail, and a server-authored turn returns before the claim. Applied in `api/agent.py` between `record_owner_reply` and the model call, the earliest point the outcome exists; the agent is TOLD when the owner's words reached no note (`clarify.owner_reply_notice`). `correct_fact` keeps its verb on that turn — correcting a fact on file is the owner's repair path — while its EMPTY-ADDRESS arm, which mints a new PINNED fact, refuses on the same condition. Prior: **The unattended note pass holds ONE fact verb, and its settle SWEEPS** (`AGENT_INGEST_REWRITE.md` R3). `assert_fact` left `NOTE_INGEST_UNATTENDED_TOOLS` for the reply set, in both locks — the allowlist and the handlers the note's own registry binds — because `clarify.settle_conversation` now derives a whole-note sweep from the pass's closing `close_reading`, and a pass holding a second fact verb could write F and then close a reading that omits F, so the sweep would retract a fact that same pass wrote. On the reply turn the verb is incremental by nature and licenses nothing: a turn that only added a fact closes no reading and sweeps nothing. The third-party set is the unattended one minus `ask_owner`, so it narrowed with it — D10 is untouched, since a reading states everything the note says — and a stranger's reading commits but never sweeps. The persona also flips `integration_state` now, on every pass ending, which is what `POST /notes/{id}/analyze` and the integration reconciler both enqueue `note_converse` from. Prior: **`ask_owner` takes a question SET** (`AGENT_INGEST_REWRITE.md` R1c, v2 of the sidecar): a pass stuck on three things asks once, each question carrying what it BLOCKS and the resolver's candidates where it has them, and each given a short id stored in the ledger row's own `args` — the only place that persists it, since a reopened thread replays the ask step out of the transcript. One reply consumes the whole SET: the owner's structured answers pair by id (an id the open set does not carry is dropped, never filed against the wrong question), free prose answers the oldest question left open, and every pair is appended in ONE transaction so the note is re-ingested once rather than once per answer. A PARTIAL reply is allowed and never silently closes the rest (O11 (ii)) — the questions the owner left open are handed to the agent as a sentence on its reply turn, to re-ask, work around or drop. The claim on the open set is the `waiting_on_owner → running` transition and means *that SET has been consumed*, which is enough because one reply consumes one set — and it is now taken by a CONDITIONAL UPDATE of its own (`claim_waiting`), not by the ordinary state-flip helper, whose allowed-source table admits `running` as a source of `running` and so let two overlapping replies both file the same answer onto the note. Prior: the `note_ingest` persona gained a third graph write, **`close_reading`** (`AGENT_INGEST_REWRITE.md` R1): the WHOLE-note reading — title, tags and every fact in one call — beside `assert_fact` rather than instead of it, on all three allowlists, so the unattended set is now SEVEN and the on-reply set thirteen. It commits exactly as `assert_fact` does; what it adds is a reading the pass accumulates (and whether a call was clamped, i.e. whether the reading is a PREFIX of the note) and a recurrence rule read deterministically out of each fact's attested quote rather than asked of the model — R0 measured a `repeats` field unfillable at any sharpness (0 parseable rules in 228 values) and the same runs measured the span parse recovering it 198 times in 200. `resolve_entity` went to v2 with it: it hands back the resolved entity's CURRENT FACTS (capped per entity and per call, read on a session narrowed to the conversation's own scopes so RLS is the enforcement, with the fact-domain predicate and the entity's own domain as second and third locks — `Me` is a general entity carrying floored health facts, so the fact-level one is what matters — and withheld entirely on a note a stranger wrote, as is the recurrence token: D10 lets a stranger's words cause a fact, not a repeating calendar entry and not a readout of the owner's graph) and names the candidates behind an ambiguous surface, which the new `distinguish` field answers from the note's own words — because R0 also measured the agent reading the graph on its own initiative 0 times in 144 runs, under three personas including one told to. The persona prompt is v4: it records through `close_reading`, reads what the resolve handed back, and is told to ASK when it cannot READ a word rather than guessing at it. Prior: the `note_ingest` persona gained its verbs, and then a SECOND allowlist (D8): reading a note alone it holds six tools, and once Jeff replies it also holds `correct_fact` (address a wrong value by `(entity, predicate, qualifier)`, force-supersede and pin it), `merge_entities` (stage a fold — enacting one is a full-owner write a note conversation may not make), `prefs_write`, and the corpus reads `search`/`read_note`/`relate`; `read_note` now fences the body it returns for any turn holding a graph write. It **writes the graph** through `resolve_entity` + `assert_fact` bound to one note (`agent/graphwritetools.py`, see `ANALYSIS.md` for the write path), and it can **stop and ask**: **`ask_owner`** ("record one open question on this thread and stop") is the only producer of the `waiting_on_owner` state, ending its turn through the loop rather than by prose. With it, the **owner-reply path**: a reply into a waiting note thread is paired with the recorded question and appended to the note as a D6 clarification block, which re-ingests the note (D7) and resumes the conversation — only when the reply is text **Jeff typed**, never a server-authored enact or deferred-tool outcome, which would file machine text onto his note as source text and spend the open question. A single block can be listed and erased (`GET`/`DELETE /notes/{id}/clarifications`, **owner-only** — the append enqueues a job on `is_owner()` RLS, so a token caller gets a driver error rather than a refusal), from the note screen's **What you've added** panel, since an answer is free text that becomes the note's own searchable text. Beside all of it, **`owner_prefs`** — the owner's standing instructions, injected into that conversation's system prompt ahead of the note on **both** its turns (the unattended pass through `analysis/converse.py`, the reply turn through `api/agent.py`), whose write verb stages a Proposal, edits one numbered rule at a time, and is **held, not enacted**, if the rules moved under the approval. Prior: added the persona and the note conversation it runs in (`note_converse`, seeded off `note.ingested` beside the shipped extraction pipeline): a note is turn 0 of an ordinary agent conversation, fenced as DATA, under a closed EMPTY tool allowlist. **Jerv sees, changes and takes down what is up on a TV** (owner 2026-12-20: "a TV cast status and ability to take it down", then "a way to just update it … without having to take it down", and "cast shouldn't show the image to the chat"; `cast_to_tv` v4, `../plans/JPANEL_CAST_PLAN.md` K3): `action: status` lists the TVs and the box's notices still up (the newest on each TV, with the time left and its id); `stop` takes one down by `notice`, or off the one `tv` named, with no card, since the sidecar only quits a cast that is still the box's; `update` casts in place of the box's own notice up on that TV (the card reads *Update what's on X*, a grant still skips it), the sidecar's `replace` letting it past the busy gate only while the screen still shows the box's cast, and with nothing up it is an ordinary cast. A cast's frame no longer shows in the chat unless `show` is set. Prior: **Jerv casts sound and video to a TV** (owner 2026-12-20: "an audio component so that the agent can announce information or music", then "full video … if it had an artifact it could cast that"; `cast_to_tv` v2, `cast/clip.py`, sidecar `POST /tvs/<id>/play`, migration 0331; `../plans/JPANEL_CAST_PLAN.md` K3): `artifact` takes a chat artifact key (`music:` a track played over the picture or a plain card, `genvideo:` or an uploaded video played as it is, `img:` a picture), and `say` announces words aloud in the read-aloud voice over the picture or the words; each is one 1080p H.264/AAC MP4 made when the owner approves the card (which shows the poster and how long it plays), from the artifact read again under the owner's session, played to its end up to 30 minutes. A web page is rendered to a picture or a video first. Prior: **Jerv casts a picture to one of the house's TVs, on the owner's card** (owner 2026-12-20: "cast this image to my parents TV should be all I have to say", approved "one-time or for the length of the conversation … for that specific television"; `cast_to_tv` v1, `agent/casttools.py`, migration 0330): jerv names the TV in the owner's words ("parents TV" is *Parents*), draws the frame when the tool runs (a picture alone fills the screen; with a title, the box's notice layouts) and keeps it as a chat image; a TV in use or unreachable is refused before any card. Each cast is a `cast` proposal showing that frame, its foot offering **Just once** or **This chat**; This chat (`POST /api/cast/grant`, owner-only, read from the stored card) lets that chat cast to that one TV without asking for a week (`cast_tv_grants`, per chat and per TV). The approved card casts through `CastService.send` with the frame read back from the chat image, and a TV that turned busy since holds the leaf. Prior: **`run_python` works on the chat's artifacts, with analysis libraries** (owner 2026-12-20: "allow it to have all artifacts" and "whatever libraries we would need for image or video or text or audio analysis"; `run_python` v5, `agent/sandbox_inputs.py`): `artifacts` takes up to 16 files by artifact key or bare id (`img:`, `music:`, `genvideo:`, `narr:<manifest id>`, `att:`), each as stored under `artifacts/` (a picture, track or video the box made by id under the owner's session; narration and uploads only from this chat, an upload under the chat's read context), sharing a 64 MB cap with `audio` checked before a blob is read, and each kind only for a turn that holds a tool already working with it (`sandbox_inputs.KIND_TOOLS`); a run handed inputs clears the sandbox's temp folder after as well as before; the pysandbox image adds pinned numpy, scipy, pandas, Pillow, soundfile and OpenCV (headless), its runner guarding only what the snippet itself imports and opens (a library may import `ctypes` for itself and read its own installed files and the zone data), each run held to one BLAS/OpenCV/FFmpeg thread, a refusal a `PermissionError` a library can fall back from, the image build running each library for real as the serving user (`deploy/pysandbox/libcheck.py`), at 1 GB a run in a 2 GB container; the owner's chip reads *pinned libraries* (was *stdlib only*). Prior: **A song with lyrics goes to YuE2, an instrumental to ACE-Step, and the owner can switch each music model off** (`generate_music` v7; `../plans/YUE2_MUSIC_PLAN.md`, "Which model, and the owner's switches"): with no `model`, sung lines go to YuE2 when it is usable and can take them, everything else to ACE-Step; YuE2 is refused for an instrumental, since it sings anyway; an ACE-Step song that missed goes to YuE2 next and an instrumental that missed to `xl`; a model switched off in Settings is refused by every render and marked in `generation_models`. Prior: **Jerv checks a track for silence, and analyzes tracks in `run_python`** (owner 2026-12-20, a 90 s video bed whose music had stopped early: `track_levels` v1, `run_python` v4, `music/levels.py`): `generate_music`, `edit_music` and a stems mix measure the render (RMS over 100 ms windows, silence 45 dB under the track's body or under -60 dBFS) and their result says when the music stops early, starts late or has a hole of 3 s or more (or that it plays through); `video_assets` stores a bed's silences on its `track` entry and names them in every summary; `track_levels` gives a track's level, peak, silences and a loudness timeline (zoomable with `start_s`/`end_s`/`step_s`); and `run_python`'s `audio` (up to 4 music_ids) puts each track in the sandbox as `audio/<id8>.wav`, 16-bit mono 22050 Hz decoded by the api's ffmpeg, under the pad's alone-on-the-box rule (`audio` is now a reserved pad name). Prior: **jerv can teach the voice a word** (`pronunciation` v1): `suggest` shows a picker card of respellings the owner hears and picks from, `save` stores a pick said out loud, `list` and `remove` manage the owner's word list. Prior: **jerv decides how often to revise and preview a video** (`agent-jerv-v105`, `check_video` v20, `video_assets` v4): `check_video` no longer caps revisions, drafts or rounds of stills. Prior: **A video renders while Jerv's turn goes on** (`../plans/HTML_VIDEO_PLAN.md` §V2; `agent-jerv-v104`, `make_video` v5, `video_status` v1): `make_video` returns as the render starts (it had waited up to 4 minutes, then handed a long render over mid-way and the turn ended on a promise to watch it later); the `generated_video` card itself shows the live render view, polling `GET /api/videos/{id}` and `GET /api/videos/{id}/strip`, and `tool_progress` no longer carries `fps` or `strip`; `video_status` reports where a render stands as text, and Jerv waits with `wait` between checks when it needs the finished video. Prior: **Jerv is told how helpers run, and when a part is worth one** (`../plans/JERV_HELPERS_PLAN.md` P1; `agent-jerv-v103`, `spawn_subagent` v9): each jerv chat turn carries a DATA-framed "[helpers this turn …]" line (`spawn.helpers_block`, read by the check `spawn_subagent` itself makes) saying helpers run beside it or one at a time, never naming the engine; the prompt asks for all four before a fan (they run beside jerv, three or more independent parts, about five or more searches or reads a part, each part doable from a brief alone), lets the owner's ask override the first three, and keeps the owner's details out of a brief; `POST /api/debug/tool-eval` gains 20 helper cases and an `avoid` expectation. Prior: **Jerv finds real photos on many sites, and moves off a host that rate-limits it** (`image_search` v1, `fetch_image` v4, `save_file` v2, `wait` v2, `reminder` v2, `agent-jerv-v102`): see "Agent selection", under `fetch_image`. Prior: **A web save that failed reads as failed** (`save_file`, `ToolOutput.failed`): see "Agent selection", under `fetch_image`. Prior: **jerv and its helpers talk while they work** (owner 2026-12-19: "tools so that agents and helpers can talk between themselves"; "approvals need to come back through the originating agent coordinator"): news on jerv's tool results, a wait timeout, check/stop/message a helper, `ask_jerv`, a crew board, and no approval tools for a helper ("No standing multi-agent orchestra"). Prior: **The owner takes Jerv's browser in one tap** (`../plans/JERV_DESKTOP_PLAN.md` D2, `desktop` v3): a turn that used the `desktop` tool, and a desktop screenshot card, carry a Take control button that opens Jerv's desktop over the chat with the owner already in control, and the tool tells Jerv to point the owner at it when a site wants a login. Prior: **The relays are loop-watched too, through one reader** (owner 2026-12-19: "They should all go through the same interface"): the jcode proxy, the Coder route, the GrowBot proxy, external sessions and the GrowBot prefix save all forward the gateway's body through `model_calls.relayed` (the `Tap` that meters it now also carries the adapters' loop watch), so a relayed stream caught in a loop ends with a `length` finish and `[DONE]` and its request is dropped; a whole-JSON relayed body arrives only once it is done, so it is metered but cannot be cut early. Prior: **Every model call is watched for a loop** (owner 2026-12-19: "All calls should have the loop watch enabled"): the loop watch (`llm/repetition.py` `watched`) wraps each adapter's one stream reader (`_stream_turn` in `openai_compat` and `anthropic`), so `complete`, `converse` and `converse_stream` alike are cut on a loop from their first token and end on a `repetition` turn (its partial tool call never run, its tokens billed at ~4 characters a token, the router's placed prompt estimate over the adapter's guess, and never calibrating or moving the prefix cache); a one-shot cut on a loop is asked once more, then refused; a buffered or sub-agent round cut on a loop is thinking, not the answer. It had watched only a streamed chat step past the base budget. The router keeps only a caller's `stop_args` and the pool's out-of-room stop. Prior: **A turn whose socket dies silently reconnects** (owner 2026-12-19, a chat frozen mid-canvas until a reload): the turn stream's keepalive is every 10 s, and the PWA reconnects a stream silent for 35 s from its last frame. Prior: **A watched chat step writes to its slot's room, on Gufo too** (owner 2026-12-19, a Research turn on Gufo cut off mid-think): the router's `FILL_SLOT_MAX_TOKENS` ceiling (32,768) is gone, so a streamed chat or watched plan step writes as much as its role's cap leaves past the prompt, and the loop watch and Stop are what end a runaway; on Gufo the step now fills too (it had kept the base 16,384 for want of a pool tender it does not need, since it backs a session's K/V page by page and reclaims idle sessions itself). Unwatched calls keep the base 16,384. Prior: **Jerv has its own desktop browser** (`../plans/JERV_DESKTOP_PLAN.md` D1, `desktop` v2): on a Coder desktop session it starts itself (`start` makes a Web-mode one with no repo; `stop` frees it) or the owner gives it (the session's ⋯ menu, or `PUT /api/coder/jerv-desktop`), Jerv looks, opens a URL, and clicks, scrolls, presses keys and types on the screen's 0-1000 scale, each act answered with a fresh screenshot re-encoded by the supervisor; offered on request, when the owner's words say "desktop" or "browser", with no approval cards (the owner's choice). Prior: **Helpers run beside jerv** (`../plans/JERV_HELPERS_PLAN.md` H1; `agent-jerv-v100`, `spawn_subagent` v8, `wait_subagents` v1): on a streaming chat turn `spawn_subagent` starts its `research` children in the turn's crew (`agent/crew.py`) and returns their ids at once; at most three run together (one semaphore across every fan of the turn, so jerv makes four), only on Gufo or a cloud route (another local engine blocks the fan as before); jerv keeps working and reads them with `wait_subagents` (`ids`, `first`), each summary once, as data. Their `subagent_*` events carry the spawn call's id and reach the PWA while jerv writes (`loop._with_live`). A round that answers with helpers unread becomes a recorded `wait_subagents` round the loop makes for it, then runs once more; the crew is closed in `run_stream`'s `finally`, so Stop or any other end cancels every helper. Off the streaming root turn a fan still blocks. Prior: **Jerv sets timers and reminders** (`reminder` v1, `agent/remindertools.py`, `agent/reminder_turns.py`, migration 0329 `chat_reminders`; owner 2026-12-19): `reminder` sets one (`in_minutes` or `at`, a clock time or ISO date-time in the owner's zone, at most 30 days ahead and 20 open per chat), lists or cancels it. When it comes due the owner's devices get a `reminder` notification with its message at once (tapping opens the chat), and jerv gets a new turn in that chat on the `prompt` it wrote for itself (or, with none, just tells the owner it went off); a turn already running there, or a full box, holds that turn until it frees, checked every 10 s by the web process's `ReminderRunner`, which runs it like a plan step (live broker, answer-only record, Stop works) on a brief of the clock, the chat's recent work and the reminder. jmolt's night hold defers the turn, not the notification. jerv's prompt comes back framed as its own note (data, held to what the owner asked for), not as an order; a turn that could not start is handed back for the next tick; and the brief says how late it runs and whether a phone was connected to hear the notification. A reminder set by a reminder's own turn is one deeper, the chain stops at depth 3, and a chat that ran 24 reminder turns in a day sets no more (the bound that holds when a chain passes through a plan step). `chat_reminders` is owner-only and domain-stamped like an artifact label (`has_domain_scope`). Prior: **Jerv saves pictures and files from the web into a chat's Artifacts** (owner 2026-12-19: "it should be able to save images or files from the Web to artifacts to use"; `save_file` v1, `fetch_image` v3, `agent-jerv-v99`, `agent/savetools.py`): see "Agent selection", under `fetch_image`. Prior: **Jerv can wait** (`wait` v1, `agent/clock.py`): a bounded pause of 1 to 120 seconds, for backing off a rate limit (a 429) or giving something time to finish, shown as its own step instead of a sleep inside `run_python`; a Stop ends it at once. Domain-less and `read`-class like `current_time`, so the curator wildcard holds it too. Prior: **A song's mix levels and versions from chat** (`agent-jerv-v98`, `edit_music` v5, `song_versions` v1): `levels` turns a stem down or up in percent ("drums at 50%") on the exact take, alone or over `remove`/`keep`, and `song_versions` lists a song's versions as the Versions tab tags them (v1, v2, ... with what each changed), puts one on a player card (`show`) and stars and files the owner's pick (`keep`). Prior: **jerv changes a stored song** (`agent-jerv-v97`, `edit_music` v4, `track_score` v2): both tools were registered since YuE2 Y3 but never on jerv's allowlist, so jerv could not call them; it now holds them, names a song by a music_id or by its name (a Music-screen song has no id in the chat), and is told "remove the drums" is `remove` alone and a note or chord change is `track_score` then the whole edited `score`. Prior: **Chats are titled by the server** (`../plans/TOOL_CATALOG_PLAN.md` T1; `agent-jerv-v96`): `name_session` is gone; `agent/chat_title.py` runs a `session.title` one-shot beside the turn in the small slot and the PWA hears `session_titled` (see "Chat lifecycle"). `check_video` v18, `canvas` v15, `web_fetch` v16 and `jcontrol` v8 are trimmed; `canvas` now says a chart of numbers in hand is drawn in the call (calc() bar widths, a viewBox in data units), no `run_python` first. — **Weather and news are one tool each** (`../plans/TOOL_CATALOG_PLAN.md` T1; `weather` v5, `news` v1, `web_search` v8, `agent-research-v21`): `weather` takes `when` (`today`, `week`, `past` with `start_date`/`end_date`/`detail`, or `storm`) and runs what were `weather`, `weather_history` and `hurricane` (`weathertools.build_weather_umbrella`; the three handlers and both cards are unchanged, and a v4 `range` still works); `news` searches with a `query` or pulls the curated feeds with a `category`, replacing `news_search` and `news_feed` for jerv and the research children alike. `research_report` v4 takes `action: show` (was `show_research_report`) and `external_video` v4 takes `show` and `channel` (were `show_external_video` and `check_channel`); the remove tools stay separate so no grant of an umbrella reaches a deletion. `radio` v1 takes `action` `listen`, `stop`, `aprs_on` or `aprs_off` (were `sdr_listen`, `sdr_stop` and `sdr_aprs_logging`); `aprs_recent` stays apart, a `read` tool over the heard log that other personas hold. `update_task` v2 takes `note` (was `task_note`, so a task is noted and closed in one call) and `plan` v8 with no `tasks` reads the plan (was `read_plan`), with `agent-jerv-v95` saying so. Old chats keep their old step labels, and a call to a retired name (a saved task's prompt can still name one) is refused with the replacement named (`agent/retired_tools.py`). Prior: **A chat's pad: text files the agent edits in place, with versions** (owner 2026-12-17: a video page rewritten from memory on every revision; migration 0323, `agent/padtools.py`, `agent-jerv-v94`, `pad_read` / `pad_write` / `pad_edit` / `pad_delete` v1, `run_python` v3, `check_video` v17, `write_document` v2): jerv keeps long work as named text files per chat (24 files of up to 1 MB and 8 MB in all, owner-only `chat_pad_files`, closed to jmolt's context by a restrictive policy), deletes them with `pad_delete`, writes them with `pad_write` (whole or appended), changes them with `pad_edit` (find-and-replace, all or nothing, the rule `check_video` edits already had) and reads a line range, the lines that hold some text, a file's history, an old version or a diff with `pad_read`. Every save keeps a numbered version with a note of what saved it (the last 20, at most 6 MB a file and 24 MB a chat, oldest trimmed first, `chat_pad_versions`). Any tool argument written exactly `pad:<name>` (or `pad:<name>@<n>` for a version) takes that file's text before the tool runs (`with_pad_refs`, wrapped around every handler by `load_registry(wrap=...)`), so a page or document passes by name and its call stays short (only for a persona that holds `pad_read`, and never in the pad tools' own `name`); a version is restored with `pad_write content="pad:<name>@<n>"`. `run_python` with `pad: true` gets the files in its working folder and saves back what it makes or changes, holding the sandbox alone (every slot; with `PYSANDBOX_SWEEP` the sandbox uid's other processes are killed by repeated `kill(-1)` passes and the temp folder cleared before and after, and the server makes itself undumpable) so no other run sees the files, and a file the owner restored or deleted during the run is not saved over; `versions: ["name@n"]` adds old versions read-only under `versions/`. `check_video` takes `draft_id` with `html` as a revision that replaces the page, and a recipe's page, a `read_video` page and a spent draft's broken page are put in the pad as `video-<id>.html`. The Artifacts panel lists the pad above the shelf; a file opens as a numbered listing colored by its extension, with its versions, their changes, Restore and Delete (`/api/sessions/{id}/pad...`). Prior: **Recorded narration is an artifact** (owner 2026-12-17): a `video_assets` call that speaks lines returns the `narration_lines` card of just those lines, and the artifact fold (`artifact_labels._from_view`, the panel's `fromView`) takes it as one audio artifact per recording, key `narr:<manifest_id>`, so `name_artifact` and `find_artifacts` reach it; a line plays from `GET /api/videos/assets/{manifest_id}/narration/{name}`, owner-only by the manifest's RLS. Prior: **A tool call cut off by the output cap is retried, and a failed plan step keeps its work** (owner 2026-12-17, a video plan step that failed after 35 minutes on one 16,384-token call and left nothing in the chat): the round runs again once with a note to write in smaller calls (`loop_stopped`, `cause: "cut_off"`), a watched plan step gets the chat's 32k output room, and a failed or stopped step records its tools and thinking. Prior: **Artifacts are marked Final or Source, not kept** (owner 2026-12-17, from the music video chat: "artifact labeling needs two different types"; migration 0320, `agent-jerv-v92`, `name_artifact` v3, `find_artifacts` v3): a label's keeper flag becomes a `role`, **final** (the finished piece, ★) or **source** (an approved part a final was built from, ◆, linked to it by `source_for`, the final's key); unmarked is a draft, and every keeper became a final. `name_artifact` takes `role` and `source_for` (a link alone makes a source; marking it final or none drops the link; an old `keeper` call still means final), `find_artifacts` takes `role` and `source_for` (a final's sources), the per-turn "Named artifacts" block lists finals, then sources, and jerv is told to mark the result of finished work final and each part it was built from a source for it. Prior: **Jerv keeps a picture set's cast, checks it, and picks the HD klein itself** (`agent-jerv-v91`, `generate_image` / `edit_image` v6; from the pig-mud video chat, where 5 of 11 stills lost or gained a character and the turn called the cast consistent without looking): a set of related pictures starts from a cast line (each character, how many, and one look that tells each apart) pasted into every prompt, each edit describes the whole frame, and every picture is checked against the cast line with `view_images` before the set is called done; jerv picks `model: hd` (klein 9B) unasked for a frame with four or more characters, a close-up where a face must read well, or a second try at a picture the standard model got wrong, and then for the whole set so every frame comes from one model; an hd render it chose that is refused for memory, or a 9B not installed, is redone on the standard model. A blind model checks the set with `analyze_image` / `compare_images`. Prior: **A long turn's cost guardrail counts what the engine reads fresh, and a video made this turn can be named** (from the pig-mud video chat): the loop bills a round its uncached prompt tokens plus its output (`loop._billable_tokens`; the cached prefix and replayed reasoning are free), since billing the whole re-sent chat ended a 58-step video turn on `budget` at 2M having read ~0.4M; `name_artifact` finds a picture, track or video made earlier in the same turn by id, and takes `video:` for a made video's `genvideo:` key (`artifact_labels.artifact_finder`). Prior: **A chat's plans are artifacts, and `find_artifacts` lists a plan's work** (`find_artifacts` v2, `agent/artifact_labels.py`): the shelf fold takes each `plan_card` as a `plan:<plan id>` artifact (titled by the plan), ties what a turn made to the plan that turn wrote past its draft, and `describe` says *made for plan:<id>*; `find_artifacts` takes `kind: plan` and `plan` (a plan key or its id prefix) to list one plan's work, and `name_artifact` names or keeps a plan like any artifact. Prior: **Jerv works around a walled page and stops rewording a search that keeps missing** (`agent-jerv-v90`, `web_search` v7, `web_fetch` v15; tool-use review 2026-12-07): an identical search (case and spacing aside, same options and limit) run twice in a turn is refused without searching, and a reworded one with the same options that brings back at least half the same pages says so and names the ways to change approach (`ToolContext.web_searches`); a bot wall, paywall or skip-listed site now comes back naming another copy, and `browse` (open for that site) for anything but a paywall, instead of a bare "could not be fetched"; a `find` that missed on a page under `THIN_PAGE_CHARS` says the page is not the content and opens `browse`; and a short page titled and reading "Verifying your connection" counts as a bot check. Prior: **The Traveller rules companion reads the book before it cites it** (`agent-traveller-rules-v4`; `traveller_rules_search`, `traveller_rules_read`, `rpg_characters` v2): it cites only book text it read in the chat, a search snippet points at a section to open rather than standing in for the rule, an empty search names the loaded books (it had been read as "no book loaded") and a long query retries on any of its words, a sheet already read in the chat is reused, an exact repeat read in a turn is answered from the turn's memo with a note, and it offers a character rewrite only when that tool is in the turn. Prior: **A made image's result says whether the model has seen it, and dice odds are counted, not guessed** (from the 2026-12-07 tool-use review): `generate_image` / `edit_image` results tell a seeing model the picture is attached and to say what it actually shows (and when the edit missed), and a blind one that it has NOT seen it, instead of "describe it" (`edit_image` v5 also says to look at the source before editing one part of it); `calculate` (v2) gains `dice_at_least`, `dice_at_most` and `dice_exactly` (exact, counted over every roll) after hand-built 2d6 formulas returned 183%; `run_python` (v2) leads its result with a failed check, a failing `assert` or a printed check line that reports a failure, and says not to answer with those numbers; the tool-use review's judge (v4) knows an attached picture was in the agent's view. Prior: **An image id under the wrong list still finds its image** (`view_images`, `compare_images`): an id in `image_ids` that names an attachment, or the reverse, is looked up as the other kind before the call misses (Qwen4 zoomed into the owner's photo six times with it in `image_ids`, every one a miss, then again with `attachment_ids`), and a `view_images` miss is labelled "not found" on its step row instead of reading as a look that worked. Prior: **Jerv's `check_ai_image` and `check_ai_text` are removed** with the `aidetect` sidecar and the image viewer's *Is this AI?* (owner: not useful enough). Prior: **Jerv names, notes and keeps a chat's artifacts, and searches them** (`agent/artifact_labels.py`, migration 0316, `agent-jerv-v89`): `name_artifact` puts a name, a note and a keeper mark on any image, track, video, report, document or upload in the chat (an image made earlier in the same turn by its id), `find_artifacts` searches them by name, note or title, and a chat with labels gets a DATA-framed "Named artifacts" list each turn (keepers first, at most 20). Prior: **Jerv writes Markdown documents** (`write_document` v1, `agent/doctools.py`, `web`-gated jerv-only): a title and the whole Markdown, shown as the `markdown_document` card and kept in the chat's Artifacts, where the owner shares, downloads or copies it; writing the same title again replaces it there. Prior: **A model that sees gets `view_images`, not the blind image reads** (`agent-jerv-v88`, `view_images` v1): a turn whose model sees pictures has `analyze_image` and `compare_images` hidden (`toolregistry.vision_hidden`, applied by the loop and the warm-prefix prime alike, the picture twin of `video_hidden`), since their "you cannot see" wording sent Qwen4 to them for its own renders; it gets `view_images` instead, which puts chat images back in its own view by id (a picture that dropped out after compaction, or several together), and with `region` (0-1000 fractions) zooms into one image cut from the full-resolution original, its result naming how much more detail that is than the whole-image view, for small text. A text-only model keeps the two reads and never sees `view_images`. An attached image's note points a seeing model at `ocr` for exact text. **Qwen4 watches video itself, and `analyze_video` steps aside for a model that does** (`agent-jerv-v87`, `watch_video` v2): Qwen4's catalog entries now take video at one frame a second like Flash-Next (a 13 s phone clip measured 11.6k prompt tokens and 44 s on the box), so a short attached clip goes to the turn inline; a turn whose model sees video has `analyze_video` hidden (`toolregistry.video_hidden`, applied by the loop and the warm-prefix prime alike), and a clip too long to inline is pointed at `watch_video`; `watch_video` carries the watched span's speech as a timed whisper transcript, transcribed once per file. Prior: The **Auto-approve plans** switch is under Settings → Assistant, no longer Web. Prior: **`generate_music` waits for a sung track's lyric check** (up to 90 s), so its result says what share of the lines were sung and names any skipped before jerv calls the song done; a longer check is left to `track_lyrics`. Prior: **jerv gains `check_ai_text`**: is a piece of writing (pasted text, or an attached text file or PDF by id, so the file is checked exactly as written) AI-generated, scored by the on-box Desklib detector and reported with its score and the evidence-not-proof caveat; an attached text file's and PDF's turn label now carries its id. Prior: **jerv gains `check_ai_image`**: is a chat image (an attachment, or one generated, grabbed or fetched with `fetch_image`) AI-generated, scored by the on-box `aidetect` detectors and reported with each detector's score and the evidence-not-proof caveat. Prior: **A plan call padded with numbered empty tasks is stopped before it runs** (`agent/runaway_args.py`): the loop watches `plan` and `update_task` arguments as they stream, and a call holding three empty titles, or whose last 2,000 characters are one block repeated once digits are masked (`t1.19`, `t1.20`, …), is dropped like a router-stopped loop (`repetition`, retried once with the loop note); the router's own argument watch keeps digits, since other tools' shapes differ only in their numbers on purpose. Prior: **A plan's continuation step sees the chat's recent work** (`continuation.recent_work`): besides the plan, it is handed the chat's last three turns, reaching back at least to the owner's last message, cut short (the owner's words, a turn's last 12 tool calls with their arguments, brief and the start of the result, the start of the reply; 12,000 characters, inside the untrusted-data boundary), and the seed tells it to close a task whose work that shows already done rather than redo it; a step that ran from the plan alone had asked the owner to paste a draft id for a render that had already happened. `video_assets` (v2), called with nothing, also names the chat's pages, videos and narration words. Prior: **A plan is approved in its pop-up, and nothing is worked before then** (`agent-jerv-v85`, `plan` v7): a draft never shows inline in the chat; the PWA opens the plan pop-up (the composer pill's sheet) for it, and the pill reads "awaiting approval". Writing a draft ends the turn (`plan` halts with stop reason `awaiting_approval`, "Waiting on your approval"), a draft's statuses can't move, and `update_task` and `task_note` refuse it until the owner approves (auto-approve, when on, skips all of this). Prior: **Charts are `canvas` pages; server metrics show a card only on request** (`canvas` v13, `generate_image` v4, `query_server_metrics` v3): `render_chart`, `render_bars` and `chart_measurements` are retired (owner 2026-12-15), and `canvas` tells the model to draw a bar or line chart as a page in CSS and inline SVG; `read_labs` keeps its own interactive lab plot; `query_server_metrics` returns only the numbers unless it is passed `show: true`, which adds the sparkline card. Jerv draws charts on `canvas`; the Full Brain (curator) does not hold `canvas` (a `web`-class grant), so it now plots only lab trends. Old chats keep their chart steps and cards. Prior: **Jerv narrates a plan on its card, and plans can approve themselves** (`agent-jerv-v84`, `plan` v6): `update_task` moves one task without resending the list (its status, its one-line result, a short `progress` line shown under a running task, or `add_subtasks`); sub-tasks, statuses and progress never send an approved plan back for approval (a sub-task added after approval is re-fed marked as jerv's own, not the owner's instruction), while a new top-level task or a reworded one still does; and the owner's **Auto-approve plans** switch (Settings → Web, `plans_auto_approve`, off by default) approves a plan as it is saved and a changed one again as written. Prior: **Jerv reads a song's timed lyrics** (`../plans/MUSIC_GEN_PLAN.md`, "Lyric check"): after `generate_music` (v4) stores a sung track, the box transcribes it with whisper and lines the heard words up against the lyrics, the `music.lyrics` one-shot (follows `agent.turn` in the small slot) settling the doubtful lines; `track_lyrics` returns each line's status (sung, changed or skipped), times and confidence, and the heard words on request, waiting up to 90 s for a check still running. `generate_music` sizes a song with no `seconds` to its lyrics and refuses a length too short for them. Prior: **A loop is retried once, and the owner is told**: a round the loop watch stops as `repetition` is thrown away (its text moved to the thinking trace) and run again once with a short note from the app asking for a different path, sent as a trailing message on that retry only; a second loop in the same turn ends it as `repetition`. Each stop emits `loop_stopped` (`retrying` true, then false), and the PWA shows an amber note on the turn; a reopened turn gets its run's `stop_reason`, so a turn that ended on a loop still says so (a loop that was recovered is shown only live). Prior: **No token streams unseen**: a tool call's arguments stream as the model writes them (`ToolCallChunk` from both adapters, `tool_call_delta` to the PWA at most every 0.25 s with the call's length so far), shown as a live "Writing canvas · 12.3k chars" block with the argument's last lines and on the status line, and dropped when the call lands as `tool_call`; they count toward a call's written tokens and decode speed on the vitals page and the context meter, and the loop watch (`llm/repetition.py`) reads them, so a call whose arguments loop is stopped as `repetition` before it runs. A slot-filling chat step (`fill_slot`) is capped at `FILL_SLOT_MAX_TOKENS` (32,768) rather than its slot's room: a runaway argument had decoded 30k tokens over ~15 minutes while the vitals showed 549 written at 0.7 t/s. Prior: **Jerv makes videos** (`../plans/HTML_VIDEO_PLAN.md` V2, `agent-jerv-v79`): `video_assets`, `make_video`, `check_video` and `read_video` on the `videorender` sidecar; photos plus a track is `video_assets` then `make_video recipe=slideshow`, with no question back. Prior: **A figure is shown once, when it is right** (`canvas` v12, `agent-jerv-v78`): a seeing model's `show` sent with ops on a placed figure is held until it has checked that render, and then goes on a free no-ops call; one figure posts at most two cards a turn; the result after a show says every show is another card (live, one figure posted six cards, two clipped). Prior: jerv's `generate_image` (v3) and `edit_image` (v4) take `model` (`standard`, or `hd` for FLUX.2 [klein] 9B), and `generation_models` names the 9B and the argument that picks it. Prior: **A stray wrong-language word in an answer is repaired before it streams** (`agent/script_guard.py`, local routes only): from the first Chinese, Japanese, Korean, Thai or Cyrillic character in a script the owner has not written (outside a code fence), the loop holds the answer until 32 clean characters or a line end follow, and the `agent.script_repair` one-shot (follows `agent.turn` in the small slot) names what each marked phrase meant; a phrase quoted from a tool result, a mostly-foreign stretch, or one the repair says is meant stays, and any failure (8 s cap, at most 3 repairs a turn) keeps the original. Only the streamed and stored answer is repaired; the round text the next round is sent stays the model's. Prior: **One figure tool** (`../plans/FIGURE_TOOL_PLAN.md` F2, `canvas` v11, `agent-jerv-v77`): `canvas` absorbs `render_html` and `show_canvas`. A blank figure is a page (flowing, measured to fit, or fixed with components placed at x, y) of id'd html components and marks, rendered as one 2x document through `htmlrender`; a photo figure is unchanged; `set` / `resize` / `edit` change one component without rewriting the figure; `show: true` (with a caption) posts the card. Every model gets the tool: photo figures and shape marks stay limited to the measured vision models, refused by the handler (the served model is resolved once per turn and the gate fails closed), and only `crop_regions` is still hidden from the tool list. Old chats keep their `render_html` / `show_canvas` steps and cards. Prior: jerv's `generate_music` (v3) takes a `title`, the song's name from its hook or chorus (or an evocative one for an instrumental), stored on the track and shown on the `generated_music` card; a launcher track is named afterwards by the `music.title` one-shot, which follows `agent.turn` in the small slot like `research.title`. Prior: `web_search` holds every hit to its `sites` / `exclude_sites` filters, whichever tier answered, and SearXNG's Bing engine is off: from the box it searched only a query's first word ("A site filter is a promise, not a request"). Prior: Text over a picture is laid out in percent (`render_html` v5): `render_html` (and a canvas `html` block) now takes a photo the owner attached to the chat by its full id as `jbrain-image:<id>`, read under the chat's attachment context like `analyze_image`; tool pictures are shown to a seeing model at 2000 px on the long side (`chat_images.MODEL_VIEW_SIDE`, under the Qwen-VL projector's ceiling and Anthropic's many-image limit; `edit_image` v2 points captions on an attached photo at `render_html`; at 1280 a picture was stretched to the 2048-token floor); the tool says text over any picture is its job even when the owner says "canvas" (canvas is for pointing at things), to size the page to the picture's shape and place overlays in percent read off the picture, and to write the markup once in the call; `analyze_image` names the picture's real pixel size when it hands it over, and a render's result names the CSS page behind its 2x pixels, and a model that sees the render is told to check it itself and leave `look` (a blind model's second vision call) out; both `render_html` and `canvas` (v10) now say to draft an uncertain layout, look at the result and fix it, rather than settle placement in the thinking (a live pelican stat card spent its longest round converting positions between an imagined 1280x960 view, the 1024x768 picture and a 1200x900 page, and drafting the page in its thinking before writing it). Prior: The PWA's Proposals panel is retired for a per-chat Artifacts panel: every chat-staged kind but `intake-link` (now including `owner-prefs` and `remove-research-report`) is acted on in its inline card, and the chip that remains opens the tree in a sheet; `GET /api/proposals` keeps serving but has no PWA reader ("Acting on a Proposal inline"). Prior: jerv gains **`generation_models`** (prompt `agent-jerv-v76`): which image and music models the box runs, with their settings, called before researching how to prompt them. Prior: jerv's `generate_music` and `make_loop` tracks are stored outside the Music library (migration 0306's `in_library`), and their results tell jerv the card's *Add to library* files them there. Prior: jerv gains **`make_loop`** (prompt `agent-jerv-v75`): a seamless loop of whole bars cut from a chat track or a new render by the loop toolkit, stored as a FLAC row and shown on the `generated_music` card with Loop on. Prior: **An image id may be shortened to its first 8 characters** in every image tool's source id (`chat_images.id_prefix`; an ambiguous prefix is a miss, never a guess), each made image's result says so, and Jerv is told to take an id from the result that made it, not recall it character by character (`agent-jerv-v74`; a live chat spent 4m47s doubting a full id it had right). Prior: jerv gains **`generate_music`** (prompt `agent-jerv-v73`), an ACE-Step 1.5 track from chat, instrumental unless it passes lyrics, through the Music launcher's render core, shown as the `generated_music` player card. Prior: **`spawn_subagent` is one flat fan of `research` children** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P4, `spawn_subagent` v7, `agent-jerv-v72`): the staged `waves`, `feed` edges and template-bound briefs are gone with the `review` and `summarize` personas (old child sessions under those names run as `research`), a `waves` call is refused with a pointer to a plan, and the unused per-persona `web_search`/`web_fetch` budgets and the engine-only preset fields (`min_reads`, `news_feeds`, `lean_tail`, `output_kind`) are removed. Prior: **The old research pipeline is gone** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P4): `deep_research`, `deep_produce` (the curator's grant included), `deepest_research` and `decompose_research` are deleted with their engine, the deepest background runtime and its checkpoint table (`*_drop_research_run_state` migration), the `compare_candidates` preset and the research-only child personas (`research_scout`, `research_fetch`, `research_deep`, and the library and report twins); research is a plan filed with `save_report` (`agent-jerv-v71`), a `news` Task no longer seeds a sub-agent fan, and old chats keep rendering their cards. Prior: A photo attachment reaches the turn model upright: its EXIF rotation is applied before the bytes are sent (also for `analyze_image`, `compare_images` without vision, and OCR), since llama.cpp reads raw pixels and a sideways phone photo cost Jerv minutes working out which way was up. Prior: A `crop_regions` crop pastes onto another picture through a canvas `html` block (`<img src="jbrain-image:<id>">`), and the canvas and crop tools say so (`canvas` v9, `crop_regions` v5). Prior: Jerv trusts a result that says a picture is attached and reads canvas positions straight off it as 0-1000 fractions, with `canvas` naming each tone's color (`agent-jerv-v70`, `canvas` v8; from a live chat that spent its thinking on whether it could see, a guessed display size and the tone colors). Prior: Earlier photos and clips stay in view with no time window, up to a context-scaled cap cut in chunks (64 images on a 1M window), so a fast photo chat no longer re-reads its whole prompt each turn. Prior: **On a model that can see, jerv's image tools hand it the picture** (`ToolOutput.images`, `chat_images.model_view`) instead of asking a second vision model: `canvas` returns the canvas after every call (and takes `units=norm1000`, as `crop_regions` does), `render_html` its render, `analyze_image` the image (its verbatim-text pass still runs), `compare_images` each image, `grab_frame` / `fetch_image` the still, `generate_image` / `edit_image` the result; the separate vision call remains only for a text-only model (`agent-jerv-v69`, which also routes coordinate math through `run_python` or norm1000). Prior: A canvas `html` block places a chat picture by `jbrain-image:<image_id>`, as `render_html` does (`canvas` v6). Prior: `plan(template=…)` starts a research plan from the candidate presets, each task with a server-set brief (`agent-jerv-v68`). Prior: Jerv paints pictures again: `generate_image` / `edit_image` drive the shared FLUX.2 [klein] render core, and `render_html` inlines a chat image named `jbrain-image:<image_id>` (`agent-jerv-v67`). Prior: The daily news briefing moves to its own `news_briefing` tool (`agent/news_briefing.py`); `deep_research(preset=daily_news)` delegates to it. Prior: **Research as a plan** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P3, `agent-jerv-v66`): `save_report` files a report jerv wrote by working a plan, after checking every citation against the pages its tools read in this chat; `deep_research` stays the default beside it. Prior: **A plan's keep-going budget** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P2, migration 0298): the auto-continuation chain stops on steps, tokens or time, larger for a plan approved to **Run in background**, and Approve is tied to the write the owner saw. Prior: **Jerv's plan is a task list, and Jerv can ask** (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P1): `plan` writes tasks with sub-tasks, statuses and one-line results (`agent_session_plans.tasks`, migration 0296; `body` is rendered from them), `task_note` records a task's findings, a rewrite that changes an approved plan's work sends it back for approval, the re-fed notes ride inside the untrusted-data boundary, and Jerv holds `ask_owner` with a `recommended` candidate. Prior: **A stretch of answer after a tool round starts a new paragraph, and read-aloud speaks each stretch as soon as the model moves on.** Interleaving models (Qwen4, Flash-Next) write, call a tool or think, then write again; each stretch arrived with no break, so "…the manifest." ran into "**Roughly 190 hours**" on screen and in the stored turn, and auto-play held the first stretch (a full stop with no space after it is no sentence end) until the next one finished, often minutes later. The loop now opens each round's text after a tool round (once some answer exists) with exactly one blank line, in the streamed answer only (`loop._ProseBreaks`); the round text the next round is sent stays the model's, and the prose replay takes the break off again (`history_replay._round_text`), so a follow-up still extends the last prompt, and the PWA's auto-play flushes the text up to the last tool call, or all of it while the model is thinking (`useReadAloud.sealedLength`). A box voice render that never answers fails over to the device voice after 45 s instead of holding the queue, and "St.", "Mt.", "Gov." and other titles before a name no longer split a sentence. Prior (2026-12-11): **A slot-filling stream is also stopped on a near loop, and Qwen4 is shown its own earlier thinking.** The stream watch (`jbrain.llm.repetition`) stopped only an exact repeat, so a thinking trace that kept coming back to the same few sentences, reordered or reworded slightly, ran to the end of its slot. It now also stops `repetition` when most of the last ~12,000 characters' prose sentences are the same few said again (case, punctuation and spacing ignored; only prose lines read, so list items, headings, table rows, code and data never count and a templated answer whose sections share their bullets is not cut; nothing judged before ~6,000 characters; digits kept, so numbered cases stay distinct). Qwen4's catalog entries now replay each step's reasoning like Flash-Next (`preserves_reasoning`, the model card's `preserve_thinking` default), and the owner can turn that replay off per engine on the LLM screen's reasoning card (`PUT /api/settings/llm/engine-replay/{engine}`, on by default). Prior (2026-12-10): **The Traveller rules companion** (`traveller_rules`, migration 0288): a Research persona that holds the rules books on the box (whole when they fit the turn's model, else their contents and a section reader), reads the owner's RPG characters, campaigns and game logs as the table knows them, and may rewrite a character's appearance or history (see "Agent selection"). Prior: **A streamed chat step on a pooled local model (Qwen4, Flash-Next) has no fixed output cap** (since capped at `FILL_SLOT_MAX_TOKENS`, above): it runs to the room the interactive slot's cap leaves after the prompt (`fill_slot`), while every other route, role and unstreamed call (the truncated-stream re-issue included) keeps `TURN_MAX_TOKENS` (16,384), which had cut a 4-page SVG comic off mid-thought after ~4m50s. The pool guard books only `BOOKED_OUTPUT_TOKENS` (16,384) ahead of what a generation holds, for its own placements and for a busy slot it reads in `/slots`, and while such a reply runs it re-checks every `TEND_S` and evicts idle slots to keep that buffer (`KvPoolGuard._tend`); when nothing idle is left and less than `OUT_OF_ROOM_TOKENS` would fit, the router ends the reply as `max_tokens` before llama-server fails every busy request. Only a call the guard placed fills its slot; an unpinned one keeps the base. Two stops guard a runaway: the owner's Stop, and `llm/repetition.py`, which ends a slot-filling stream whose last 6,000 characters are one block repeated (stop reason `repetition`, "Stopped — the model was repeating itself"); a tool call's arguments are not streamed as parts, so neither the loop check nor the out-of-room stop (which needs the pool full on two consecutive tends) can act while one streams: a tens-of-thousands-token argument on a pool full of busy work is the residual risk. A `max_tokens` stop reads "Stopped — ran out of room for one reply" instead of "Answered". Prior: **JControl text and Windows-key shortcuts wait on an inline approval card** (`jcontrol` v4, Proposal kind `jcontrol`, `jcontrol_executor`): text that isn't the owner's own words, and Win+R-style combos, stage a card with Just once / 5 min / 30 min / This chat (`POST /api/jcontrol/grant`), unless Settings say Always allow (`jcontrol_text`); Ctrl+Alt+Del and Ctrl+Shift+Esc stay refused. Prior: **Jerv can act on the owner's PCs through JControl when Settings say Read and write** (`jcontrol` v3, `action="act"`): points on a screenshot's 0-1000 scale, a fresh screenshot after each act, typed text only from the owner's own words (`ToolContext.owner_words`, `AgentLoop.hear_owner`) or after a later-turn confirm, Windows-key and security combos refused at the tool and the sidecar. Prior: **A tool can hand jerv's model a picture directly** (`ToolOutput.images` → `ToolResult.images`): on a vision route the loop (`AgentLoop.see_tool_images`) sends it inside the Anthropic tool_result, or as one user message of pictures right after the OpenAI/llama.cpp `tool` messages, charged like an attached image; a text-only route drops it and the text says to use `analyze_image`. JControl's screenshots are the first user. Prior: **Jerv can look at the owner's PCs through JControl, on request only** (`../runbooks/JCONTROL.md`): `jcontrol` (`agent/jcontroltools.py`, jerv-only) is in `toolregistry.ON_REQUEST` beside `jstream`, revealed only when the owner's own words name JControl and the owner's Settings switch (`jcontrol_enabled`) is on; it lists PCs, monitors and windows and takes screenshots through the `jcontrol` sidecar, allowlisted to looking at the tool and the sidecar. Prior: **Jerv can drive the owner's JStream studio, on request only** (`../runbooks/JSTREAM.md`): `jstream` (`agent/jstreamtools.py`, `web`-gated jerv-only) is in `toolregistry.ON_REQUEST`, which every agent loop hides unless the turn reveals it, and a chat turn reveals it only when the owner's own words in that chat name JStream. It pairs by asking JStream (found over mDNS by the `cast` sidecar; the owner presses Allow), lists JStream's MCP tools by operation, describes a plan's operation schemas in one look-up (`ops`) and calls them, singly or up to 12 in one batched step (`calls`, stopping at the first refusal; a step that can't be undone never batches); steps JStream marks as ones that can't be undone need the owner's yes in a later turn (a server-side two-step confirm), and stream keys and pairing never pass. Pictures it returns are kept for Jerv to read with `analyze_image` and shown in the expanded step (`step_images`), not the chat, unless Jerv passes `show=true`. Prior: **A reader 3xx is a reader miss** (security round 2): `_fetch_via_reader` no longer follows the reader's redirects, so a hostile page can't steer the api at an internal service. Prior: **The desk panel switches between conversations, and its chats are titled like the PWA's** (firmware-c6 0.0.15, owner 2026-10-12): `agent_sessions.origin` (migration 0239) marks a chat begun at the panel or in the PWA; the panel lists an agent's last ten of them and points its thread at one (`api/panel_convo.py`, behind the talk's gate), and the "Desk panel" placeholder no longer counts as a name (`session.is_unnamed`), so Jerv's in-turn `name_session` titles a panel chat ("Chat lifecycle"). Prior: **A desk-panel turn is the owner's words alone, and shows up live in an open PWA chat** (firmware-c6 0.0.14, owner 2026-10-12): the panel's brevity rides `ChatRequest.spoken` as an ambient `SPOKEN_TURN_BLOCK` beside the clock, not a prefix on his message (old rows are stripped as the PWA shows them); every live turn is announced on `GET /api/chat/events` (`agent/run_bus.py`), and an open chat attaches to one it did not start — his words from the live run's `question`, then the steps and the reply — and refreshes its session list; and JT2 carries a STEP_START/STEP_DONE pair per tool (`steps=1`). Prior: **Jerv can put a notice on the owner's desk panel** (`../plans/JPANEL_C6_PLAN.md` §2, wave C3b): `panel_notify` (`agent/paneltools.py`, `web`-gated jerv-only) sends a title, a body, up to four choices, a picture from the chat and a sound spoken in the PWA's voice, and with choices waits for the tap and returns it; the panel's refusal (offline, switched off, quiet hours until 06:30) comes back as words, not an error. Prior: **The desk panel's turn streams** (`../plans/JPANEL_C6_PLAN.md` §1, owner 2026-10-12): with `jt=2` the panel gets the turn as JT2 records (`api/panel_stream.py`) — the transcript at once, a status line per tool from the PWA's own step labels, keep-alives, the whole answer and its speech sentence by sentence — followed for up to 5 minutes; and the turn runs as the owner principal the PWA's logins use (`auth/owner.py`), not whichever owner row came first. Prior: **The owner's desk panel reaches the real Jerv and Dave** (`../plans/JPANEL_C6_PLAN.md` §5, owner decision 2026-10-12): a spoken turn from the C6 runs through `chat` itself as the owner, into a "Desk panel" thread per agent, behind a server-side per-panel allow ("Ways into a turn"). Prior: **Wormhole gates** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M12): `mc_wormhole_aim` (in the app, and in game once the asker has unlocked the Wormhole Seed) opens or re-aims the player's own gate at one of their own saved places, in a dimension they have been to, through a `scriptevent jb:wormhole` the jbrain pack carries out and answers (`agent/minecraftwormhole.py`); removing a saved place takes gates that led there dormant, and the item guide gains the Wormhole Seed. Prior: **Minecraft_Dave transports a player on request** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M10): `mc_transport` (`agent/minecrafttransport.py`), the persona's one acting tool, works only on an in-game turn, for the asker, to one of their own saved places. It hands the place to the jbrain pack (`scriptevent jb:transport`), which checks their Tricorder, a Power Pack, the world's "Power Pack teleport" switch and the dimension, asks Yes or No on a server form, and burns one pack only if the teleport lands. The tool reads the outcome off the console and logs a trip in the player's progress log (`auto`). The door leaves the tool out of a turn whose asker hasn't unlocked `power_pack_uses`, so its description never names the pack early (§M19). Prior: **Dave's fast path and item guide in game** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M18/§M19): a `/jb:dave` question that is clearly one of a few fixed requests (point me home / navigate to a place / clear the waypoint, save / forget / list places, where am I, where is a player, scans left, the nearest structure or ore) is carried out by the door through the same in-game tool handlers and answered with Dave's signed-off lines, with no model turn (`jbrain.minecraft.fastpath`); anything vaguer, or an outcome with no line, goes to the model as before. The exchange is written to the player's session as an ordinary user/assistant turn pair (no run row). `mc_players` takes a `gamertag` for where one player is. Minecraft_Dave's system prompt now carries an item guide (`minecraft_dave_guide.prompt`, `jbrain.minecraft.guide`): the owner's chats get every built item, and an in-game turn only the entries the jbrain pack says the asker has unlocked (`known` on the `dave` event), so a locked item is never in its context. Prior: **Minecraft_Dave's map card**: `mc_show_map` (PWA only, never offered in game and refused on a door turn) answers with the data-only `minecraft_map` view — slot, dimension, center, zoom, overlays and one focus (a death, the player, a saved place, a structure or a spot), no URL — that the app draws from the on-box tile route (`agent/minecraftmap.py`; DESIGN.md "`minecraft_map` tool-view"). Prior: **Minecraft_Dave in game, and saved places**: a player types `/jb:dave point me home` (the jbrain pack's custom command) and the api runs one headless Minecraft_Dave turn in that player's own continuing session (rolled over after 6 h idle), at **player tier** (`agents.narrow_for_ingame`: no web, console, admin or config tools, no `mc_player`), their words fenced, the reply a private `tellraw`; during the turn the tools answer only for the asker (`minecraft/asker.py`) and default to where they stand. `mc_place_save` / `mc_places` / `mc_place_remove` keep each player's named places per world (`app.mc_places`, migration 0228), and `mc_set_waypoint` takes `place` ("home" falls back to the asker's bed). Prior: **Minecraft_Dave sets each player's tricorder**: `mc_set_waypoint` points a player's Tricorder at a labeled place (stored per gamertag in the world by the kit's script); it reads the script's reply back rather than assuming. Prior: **Minecraft_Dave finds blocks**: `mc_find_block` gives the nearest blocks of any kind in explored ground ("point me to the nearest diamond"), with exact x, y, z. Prior: **Minecraft_Dave reaches the whole server**: reads run at once (`mc_server_log`, `mc_worlds`, `mc_backups`, `mc_server_config`, and a look-only console command through `mc_command`); any other console command and every server action (`mc_server_action`) stage a `minecraft` Proposal the owner approves inline, which runs the exact sidecar call it stored (`agent/minecraftadmin.py`). Prior: **Minecraft_Dave** (`minecraft_dave`, `../plans/MINECRAFT_BEDROCK_PLAN.md` §P1): a selectable KB-less persona for the family Bedrock server. Every chat is bound to one Minecraft player (`app.mc_chat_player`; it starts as the owner's `minecraft_gamertag` setting and changes only through `mc_player`), whose memory and open goals are appended to the system prompt each turn, fenced as data. Its goal, log and memory writes run without approval but refuse when the chat has no player. Memory has no whole-document verb: add, replace one line, remove one line (by its exact text), with replaced and removed lines kept as history. It runs on whatever `agent.turn` routes to, which on the box is the local engine. Prior: **YouTube needs a JS runtime**: `analyze_stream`'s yt-dlp resolve now runs the YouTube player challenge in a permissionless deno (the `deno` + `yt-dlp-ejs` wheels); without it every googlevideo read 403'd. Earlier: **A chat can be shared by link** (`../mocks/chat-share/README.md`, variant B): the Chats rail's **share** action mints a revocable, no-login link (`agent/chat_shares.py`, migration 0238); the public page (`/chat/s/{token}`, `screens/ChatShareApp.tsx`) renders the chat through the same `AgentTranscript` as the owner's view, current as of each load, with owner-only media (generated images, chat files, map tiles, live plans) shown as a placeholder. Also: `web_fetch`'s direct leg dials only the address it validated (`web/netguard.py`: no DNS-rebinding window; `is_global` plus explicit NAT64/IPv4-compatible/site-local denies), and the reader and solver are fenced on `fetchers` behind the `egress` proxy (security plan S2.3). Prior: **A desk-panel turn is the owner's words alone, and shows up live in an open PWA chat** (firmware-c6 0.0.14, owner 2026-10-12): the panel's brevity rides `ChatRequest.spoken` as an ambient `SPOKEN_TURN_BLOCK` beside the clock, not a prefix on his message (old rows are stripped as the PWA shows them); every live turn is announced on `GET /api/chat/events` (`agent/run_bus.py`), and an open chat attaches to one it did not start — his words from the live run's `question`, then the steps and the reply — and refreshes its session list; and JT2 carries a STEP_START/STEP_DONE pair per tool (`steps=1`). Prior: **Jerv can put a notice on the owner's desk panel** (`../plans/JPANEL_C6_PLAN.md` §2, wave C3b): `panel_notify` (`agent/paneltools.py`, `web`-gated jerv-only) sends a title, a body, up to four choices, a picture from the chat and a sound spoken in the PWA's voice, and with choices waits for the tap and returns it; the panel's refusal (offline, switched off, quiet hours until 06:30) comes back as words, not an error. Prior: **The desk panel's turn streams** (`../plans/JPANEL_C6_PLAN.md` §1, owner 2026-10-12): with `jt=2` the panel gets the turn as JT2 records (`api/panel_stream.py`) — the transcript at once, a status line per tool from the PWA's own step labels, keep-alives, the whole answer and its speech sentence by sentence — followed for up to 5 minutes; and the turn runs as the owner principal the PWA's logins use (`auth/owner.py`), not whichever owner row came first. Prior: **The owner's desk panel reaches the real Jerv and Dave** (`../plans/JPANEL_C6_PLAN.md` §5, owner decision 2026-10-12): a spoken turn from the C6 runs through `chat` itself as the owner, into a "Desk panel" thread per agent, behind a server-side per-panel allow ("Ways into a turn"). Prior: **Wormhole gates** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M12): `mc_wormhole_aim` (in the app, and in game once the asker has unlocked the Wormhole Seed) opens or re-aims the player's own gate at one of their own saved places, in a dimension they have been to, through a `scriptevent jb:wormhole` the jbrain pack carries out and answers (`agent/minecraftwormhole.py`); removing a saved place takes gates that led there dormant, and the item guide gains the Wormhole Seed. Prior: **Minecraft_Dave transports a player on request** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M10): `mc_transport` (`agent/minecrafttransport.py`), the persona's one acting tool, works only on an in-game turn, for the asker, to one of their own saved places. It hands the place to the jbrain pack (`scriptevent jb:transport`), which checks their Tricorder, a Power Pack, the world's "Power Pack teleport" switch and the dimension, asks Yes or No on a server form, and burns one pack only if the teleport lands. The tool reads the outcome off the console and logs a trip in the player's progress log (`auto`). The door leaves the tool out of a turn whose asker hasn't unlocked `power_pack_uses`, so its description never names the pack early (§M19). Prior: **Dave's fast path and item guide in game** (`../plans/MINECRAFT_BEDROCK_PLAN.md` §M18/§M19): a `/jb:dave` question that is clearly one of a few fixed requests (point me home / navigate to a place / clear the waypoint, save / forget / list places, where am I, where is a player, scans left, the nearest structure or ore) is carried out by the door through the same in-game tool handlers and answered with Dave's signed-off lines, with no model turn (`jbrain.minecraft.fastpath`); anything vaguer, or an outcome with no line, goes to the model as before. The exchange is written to the player's session as an ordinary user/assistant turn pair (no run row). `mc_players` takes a `gamertag` for where one player is. Minecraft_Dave's system prompt now carries an item guide (`minecraft_dave_guide.prompt`, `jbrain.minecraft.guide`): the owner's chats get every built item, and an in-game turn only the entries the jbrain pack says the asker has unlocked (`known` on the `dave` event), so a locked item is never in its context. Prior: **Minecraft_Dave's map card**: `mc_show_map` (PWA only, never offered in game and refused on a door turn) answers with the data-only `minecraft_map` view — slot, dimension, center, zoom, overlays and one focus (a death, the player, a saved place, a structure or a spot), no URL — that the app draws from the on-box tile route (`agent/minecraftmap.py`; DESIGN.md "`minecraft_map` tool-view"). Prior: **Minecraft_Dave in game, and saved places**: a player types `/jb:dave point me home` (the jbrain pack's custom command) and the api runs one headless Minecraft_Dave turn in that player's own continuing session (rolled over after 6 h idle), at **player tier** (`agents.narrow_for_ingame`: no web, console, admin or config tools, no `mc_player`), their words fenced, the reply a private `tellraw`; during the turn the tools answer only for the asker (`minecraft/asker.py`) and default to where they stand. `mc_place_save` / `mc_places` / `mc_place_remove` keep each player's named places per world (`app.mc_places`, migration 0228), and `mc_set_waypoint` takes `place` ("home" falls back to the asker's bed). Prior: **Minecraft_Dave sets each player's tricorder**: `mc_set_waypoint` points a player's Tricorder at a labeled place (stored per gamertag in the world by the kit's script); it reads the script's reply back rather than assuming. Prior: **Minecraft_Dave finds blocks**: `mc_find_block` gives the nearest blocks of any kind in explored ground ("point me to the nearest diamond"), with exact x, y, z. Prior: **Minecraft_Dave reaches the whole server**: reads run at once (`mc_server_log`, `mc_worlds`, `mc_backups`, `mc_server_config`, and a look-only console command through `mc_command`); any other console command and every server action (`mc_server_action`) stage a `minecraft` Proposal the owner approves inline, which runs the exact sidecar call it stored (`agent/minecraftadmin.py`). Prior: **Minecraft_Dave** (`minecraft_dave`, `../plans/MINECRAFT_BEDROCK_PLAN.md` §P1): a selectable KB-less persona for the family Bedrock server. Every chat is bound to one Minecraft player (`app.mc_chat_player`; it starts as the owner's `minecraft_gamertag` setting and changes only through `mc_player`), whose memory and open goals are appended to the system prompt each turn, fenced as data. Its goal, log and memory writes run without approval but refuse when the chat has no player. Memory has no whole-document verb: add, replace one line, remove one line (by its exact text), with replaced and removed lines kept as history. It runs on whatever `agent.turn` routes to, which on the box is the local engine. Prior: **YouTube needs a JS runtime**: `analyze_stream`'s yt-dlp resolve now runs the YouTube player challenge in a permissionless deno (the `deno` + `yt-dlp-ejs` wheels); without it every googlevideo read 403'd. Earlier: **A fetched address must have come from somewhere** (owner decision 2026-10-08, after jerv fetched an invented Alibaba OSS link): `web_fetch`, `fetch_image` and `browse`'s `start_url` refuse, with no network call, a URL whose registrable domain has not appeared in an owner message or a tool result this chat (`agent/url_provenance.py`, `ToolContext.seen_sites`), and jerv's prompt says never to type an address from memory (`agent-jerv-v63`; see "A fetched address must have come from somewhere" below). Prior: **Quoted code is fenced with its language** (owner request 2026-10-08): a GitHub blob view's header line names the file's `language:` (from its extension — an unambiguous one only), and jerv fences code it quotes with that tag (`agent-jerv-v62`), so the chat colors it (`DESIGN.md` "Code blocks"). Prior: **`web_fetch` reads public GitHub repos natively** (`../archive/GITHUB_FETCH_PLAN.md`): a repo, folder, file or raw URL is answered from an in-memory tarball snapshot — overview, whole-folder listing, line-numbered file with `#L` ranges, `find` across every file — with no new tool, no new parameter, no API and no token (see "`web_fetch` reads public GitHub repos" below). Prior: **A follow-up turn extends the last prompt exactly** (on-box, a follow-up to a 16-call research turn re-read the whole ~117k-token chat): on the local route each earlier jerv turn now replays as the model was sent it — every step's thinking (`preserve_thinking=true`), its own `now`/plan/artifact blocks, its rounds, its arguments' key order — from the per-turn record `agent_turns.wire`, within the replay budget, which now counts the thinking and blocks too; a cloud route keeps the prose replay (`PROMPT_CACHE.md`, "A follow-up is an exact extension of the last prompt"). Prior: **`news_search` no longer blanks under a window**: an empty windowed search is retried unwindowed (bringing back Google News, which a window skips) and held to the window by each story's own date. Prior: **A jerv chat's earlier tool results stay in view** (`../plans/TOOL_RESULT_REPLAY_PLAN.md` R1): its history is rebuilt from the transcript, each earlier turn's tool calls and stored results replayed, within a 64k-token budget whose boundary (`agent_sessions.replay_floor_seq`) only moves forward, in steps; older turns replay a re-run stub; a re-scope stubs everything before it; the client's text history is the fallback. Prior: **jerv watches a short attached clip itself** (`../plans/NATIVE_VIDEO_PLAN.md` §5): on Flash-Next a clip within 64k tokens (about 31 s) rides jerv's own context, anchored at its turn like an image, with its transcript beside it; a longer clip goes to `analyze_video`, which watches a clip of a minute or less whole and answers the tool's `question`. Prior: **A merge the owner asks for reaches past the note's domain, and a chat's answers reach the model.** In a general note's thread, "Dr. Brochia is Dr. Amit Barochia — merge them" staged nothing: the health record was invisible to the narrowed turn. `merge_entities` (v3) now looks a name it cannot see up once more on the owner's own unnarrowed session (`replytools._owner_wide`), by that exact name or id only, never listing what it finds, and files the card in the firewalled side's domain; only the owner's approval enacts it, as before. Separately, an answers-only reply to `ask_owner` in a Brain chat reached the model as an EMPTY user turn — only the note path rendered `answers` — so `clarify.chat_answers_text` now pairs them with the last turn's question set by id and renders the same `Q:`/`A:` text the PWA bubble shows. From the same Brain conversation's review: `read_entity` on a merged-away id now serves its survivor and says so (`entity_view` follows the fold, `merged_from`) instead of a live-looking stub the agent kept offering to fold; each fact line shows its stored value before the sentence it came from, so the agent stops offering to "tidy" a clean value; and `propose_correction` tells the agent a correction's facts land a minute or two after approval. Prior: **A spelling correction's fold keeps the corrected spelling** (owner report 2026-10-06: "Correction, barochia is the proper spelling" left "Dr. Brochia" on file and folded "Dr. Barochia" away). `merge_entities` takes `keep_name` — one of the pair's two names — shown on the approval card and applied after the fold, the old spelling kept as an alias; the sidecar also tells the model to look for the right spelling already on file before minting a new record (see the on-reply verbs below). Prior: **Every settled reply says how long the whole turn took** (owner request 2026-10-06): the stored transcript serves each assistant turn's `elapsed_ms` (run start → recorded at settle) and the live-run lookup its running `elapsed_ms`, so the PWA's "Thought for …" reads the turn's total wall time, live or reopened (see "reconnect" below). Prior: **The owner can see what `browse` did on the site** (`browse_trace` step view, binding mock `../mocks/browse-trace/a-timeline.html`): a timeline of the run's turns, each opening onto its commands, timings and a Thinking / Actions / Page-it-saw panel, built host-side from the run's trace, sanitized and capped, and never part of what jerv reads (see the `browse` section). Prior (2026-10-05): **`browse` runs the fast loop by default** (`../plans/BROWSER_FAST_LOOP_PLAN.md` L1): thinking off on every step (`agent-browse-fast-v1`, `reasoning_budget: 0`), one `act` tool (`browse_act/act.tool` v1) carrying up to five commands on per-run numbered elements, each gated and re-checked against a fresh look at the page, an extraction attempt on the start page before any action, and `done` carrying the answer so a verified run ends in one call; the B1 loop stays as the Settings **Browser agent → Classic** fallback (`browse_loop`). The fact check never counts a bare one- or two-digit number as evidence, but still requires it on the page (an invented one sinks its line). Extraction-first runs only on a start page that names every place or item the goal names; a click that opens a new tab follows it through the URL gate; collapsed controls keep their numbers on the count line. `web_fetch` appends a page's embedded structured data (JSON-LD, microdata, hydration state, Gatsby page-data) as fenced page data. A second `browse` of the same site in one turn is refused (`ToolContext.browsed`), and jerv searches for the place's or item's own page first (`agent-jerv-v58`). Prior: **A browse step's thinking is capped per request.** `browse.prompt` (`agent-browse-v5`) declares `config: sampling: reasoning_budget: 320`; each step call sends it, through the adapter, as llama-server's `reasoning_budget_tokens` (local only), which forces the end of thinking at the cap — the `finish` decision had been spending ~1,550 thinking tokens (83 s). v5 also says `finish` is the whole decision: no re-checking, no working out the answer. Earlier the same day: **`browse` is fetch-first, enforced.** It is refused unless, earlier in the same turn, `web_fetch` of the same registrable domain said the page needs a browser (gated, JS shell, thin or hard-blocked), recorded by web_fetch on `ToolContext.browser_needed` and read by `agent/browse_gate.py`; `start_url` is required and there is no bypass (`agent-jerv-v57`, `browse.tool` v5). Earlier the same day: **The browse model navigates; the host reads the answer.** `finish` (v3) carries no answer: the host makes one extraction call (its own prompt `agent-browse-extract-v1`, the goal and the final page's text, no tools, effort none, 700 tokens) and checks the facts against the page's full text itself (every time and price, ≥80% of names and numbers, every line backed; else UNVERIFIED) — no evidence quote, no retry; a budget-stopped run with 30 s left tries it on its last page (`agent-browse-v4`, `browse.tool` v4). Earlier the same day: **A browse step prefills only its new tail.** The sub-agent's prompt is strictly append-only (each step's messages are the last step's plus the action and what it left — nothing sent is shortened or edited, budget notes included), a page it already saw comes back as what changed, the view is pruned harder (16k-char cap, far-off text dropped before controls), `finish` hands back raw facts for jerv to write up (`agent-browse-v3`, `finish` v2, `browse.tool` v3), and `browse.step` has its own Flash-Next slot (slot 8, `browse`) so a research agent cannot evict a run mid-way. Earlier the same day: **A browse run that stops short still hands back its page, and each step is cheap.** A run that ends on a budget, a loop or a silent model returns its final page's text (quarantined, one line between `<<<BROWSE PAGE TEXT BEGIN/END>>>` markers, marked UNVERIFIED) so jerv can answer from it; the sub-agent's prompt is append-only with the page last (message-level prefix-stable; token-level cache reuse unmeasured — the debug `/browse` trace now reports per-step `prompt_tokens`/`cached_tokens`), the quarantine NFKC-folds and strips every format character and nested/lookalike markers, `browse.step` runs at low effort, and the last two steps' page says to finish (`agent-browse-v2`, `browse.tool` v2). Earlier the same day: **jerv can use a page, not just read it: `browse`.** A sub-agent drives a fenced headless browser (playwright-mcp) through the LLM adapter (`browse.step`, research slot) and returns a short answer as quoted data, with the URLs of the pages the host loaded; `web_fetch` now flags a location/store picker as `gated` and, with an unrendered JS shell, suggests `browse` (`jerv.prompt` agent-jerv-v56). See "`browse` — a page that must be used" below. Prior (2026-10-04): **A computation's `[=n]` marker is handed to the model, and the notes-grounding flag is a notes persona's only.** On an owner-facing root turn of curator, jerv or archivist (`agents.CITES_COMPUTATIONS`), every successful `calculate`/`run_python` result the MODEL reads now ends with the exact marker to cite it by ("Cite a figure from this result as [=2]"), numbered over this turn's SUCCESSFUL computations (`loop.is_computation`: a `code_run` view whose `ok` is not false) and stamped on the persisted view as `computation_index`; a failed run takes no number, and the step's own text stays clean. On the box jerv tried `calculate` on a date (the wrong tool, but it returned 0 rather than failing), then `run_python`, and cited the python figure as `[=1]`, opening the calculate call — a model told to count calls counts the wrong ones, so it now copies. `system.prompt` (agent-system-v15), `jerv.prompt` (agent-jerv-v55) and `archivist.prompt` (agent-archivist-v15) say to copy the marker. `VerdictEvent` gained `kind` (`grounding` | `arithmetic`), and a KB-blind persona (the same `reads_knowledge_base` bit that already suppressed the general-knowledge chip) gets no reflexion verdict at all: no notes-grounding verdict on either path (it cannot be true there), and, by the owner's ruling that those surfaces show no ⚠, no arithmetic tail verdict either — nothing else consumes it (Loop 1 persists nothing; buffer-retry scores grounding only). Prior (same day): **Flash-Next keeps its own thinking within a turn:** each tool step the agent loop appends carries that step's reasoning, replayed as `reasoning_content` (with `preserve_thinking=false`) only to a model whose catalog entry sets `preserves_reasoning` (Flash-Next) and only for the steps after the last user message; earlier turns' history stays text-only, and the slot estimate counts what is replayed (`FLASH_NEXT_ENGINE_PLAN.md` F3b follow-on). Prior (same day): **`web_search` asks SearXNG first, then Brave Search (metered, with a monthly query budget, key and usage in the new Settings panel), then Tavily.** Prior (2026-10-03): **Interleaved thinking stays readable:** on the owner-facing turn a `<think>`-tag local model (Qwen Flash-Next) keeps the text it writes between tools as answer (only harmony gpt-oss tool-round text is reclassified to the trace), and the PWA re-opens the thinking disclosure when reasoning resumes after answer text, with the answer so far left on screen and "Thought for" summing every phase. Prior (same day): **`web_search` searches Tavily first (SearXNG is the fallback), says when it is degraded, and a spent Tavily allowance is shown in Settings and announced on the owner's devices; DuckDuckGo is off.** Prior: **The archivist reads the HTML when a plain-text part is a stub, answers an exact repeat from a per-turn memo, and pages `gmail_extract` with `offset`.** Prior (2026-09-21): **A question is never the first move: `ask_owner` now carries a RETRIEVAL FLOOR.** Asked "when is my cardiology appointment tomorrow", the agent read an empty `read_appointments`, never searched, and asked the owner his own question back — the note saying 12:45 was one `search` away. Three wordings close it, because the model's own reasoning showed it weighing "search notes?" against "ask owner?" and reading the guidance as the second: `ask_owner.tool` states the floor (never ask for what a tool could fetch; in a CHAT, where there is no note to be stuck on, that floor is the whole bar) and forbids echoing the owner's own message back; `system.prompt` (agent-system-v14) adds that one empty result is not an answer — appointments, lists and the graph are PROJECTIONS of the notes, so an empty one means "nothing was projected", never "it isn't in the brain"; and `format_appointments` says so in the empty result itself, where the model actually reads it. Prior: **The agent can stop and ask in an ordinary conversation, not only in a note thread** (`../archive/SHOW_THE_WORKING_PLAN.md` W4). `ask_owner` no longer refuses a session with no note behind it: it records the question SET on the TURN — `recorded_args` carries the questions and their server-minted ids onto the transcript step, which is the only thing the PWA's question block is ever built from — and halts through the loop exactly as it does in a thread. It writes no ledger row and flips no conversation state, because neither exists for a chat; the consequence is deliberate and is O1 of that plan: an unanswered chat question dies with the conversation and never reaches the notes tab's queue, since a chat question has no note to correct and no expiry ladder to climb. The note thread's ladder (D2) is untouched, and a conversational answer mints no note (O2) — a fact worth keeping lands through the normal commit path because it is a claim about the world, not because of how it arrived. Held by `curator` (through `extra_tools`, past the NEVER_DEFAULT gate) and `teacher` (a tutor that guesses which reading a student meant teaches the guess), and **never** by a non-owner persona — three independent assertions now enforce that over `NON_OWNER_PERSONAS` rather than over the one persona that exists today, because widening the grant is exactly the change that could widen it by accident. No PWA change was needed: `asked.askStep` already built the block from the message's own steps. Prior: **The owner can add something to a note nobody is asking him about, and it reaches the correction path** (`AGENT_INGEST_REWRITE.md` §8, O16 decided — option 1). `note_clarifications` gained a second block shape (`kind = 'addition'`, question NULL): prose the owner types into a note thread that is not waiting, and prose typed beside a tap on one that is, are appended to the note as HIS words rather than refused or dropped. Both were dead ends before — the first reached no note at all, the second was the designed send losing its typed half — and both traced to `question` being NOT NULL. The block composes, chunks and re-ingests like any other, so the reply turn it drives holds the full on-reply surface (`owner_words_reached_note` is true) and `correct_fact` at an occupied address is how "the AI got this wrong" lands; nothing widens what the MODEL may retire on its own (constraint 5 untouched, `supersession.decide()` still not a verb). `OwnerReply.claimed` is new and is what `close_owner_reply` reads: an addition claims no question set and must not end a thread — least of all the worker's live pass. The PWA gets the door it never had, since the ask chip only ever appeared while a thread was WAITING: `GET /notes/{id}/thread` returns the note's conversation in any state, and **tapping the note opens it** — in **Entry's main view**, which is a conversation surface like Research and Full Brain, with the notes list as its session picker (owner's ruling, 2026-09-14: *"the default view of entry would be notes. And when you select a note, it basically loads a conversation the same as if I had swiped left inside of jerv and picked a different conversation"*; it was an *Add a thought* button for one day, then a `Thread` tab on the note screen for one evening, and he rejected both — the first as "another button" instead of the conversation itself, the second for growing a second composer: *"You should use the same omnibox as everything else"*). A `note_ingest` session is therefore an ENTRY conversation, not a Full Brain one (`useFullBrain.MODE_AGENTS`). Persona v10 says so. Prior: **The reply turn's fact verb rides the owner's words LANDING ON THE NOTE** (`AGENT_INGEST_REWRITE.md` R3, second review). Thirteen is the reply set's ceiling, not what every reply turn holds: `agents.narrow_for_unlanded_reply` takes `assert_fact` off a turn whose words never became note text, keyed on `clarify.owner_words_reached_note` (a D6 block landed and nothing the owner said was dropped) rather than on the thread's `waiting_on_owner` state, which a turn can hold while the note receives nothing — the designed send of §3b I7 drops the free text typed beside a complete answer set, an append can fail, and a server-authored turn returns before the claim. Applied in `api/agent.py` between `record_owner_reply` and the model call, the earliest point the outcome exists; the agent is TOLD when the owner's words reached no note (`clarify.owner_reply_notice`). `correct_fact` keeps its verb on that turn — correcting a fact on file is the owner's repair path — while its EMPTY-ADDRESS arm, which mints a new PINNED fact, refuses on the same condition. Prior: **The unattended note pass holds ONE fact verb, and its settle SWEEPS** (`AGENT_INGEST_REWRITE.md` R3). `assert_fact` left `NOTE_INGEST_UNATTENDED_TOOLS` for the reply set, in both locks — the allowlist and the handlers the note's own registry binds — because `clarify.settle_conversation` now derives a whole-note sweep from the pass's closing `close_reading`, and a pass holding a second fact verb could write F and then close a reading that omits F, so the sweep would retract a fact that same pass wrote. On the reply turn the verb is incremental by nature and licenses nothing: a turn that only added a fact closes no reading and sweeps nothing. The third-party set is the unattended one minus `ask_owner`, so it narrowed with it — D10 is untouched, since a reading states everything the note says — and a stranger's reading commits but never sweeps. The persona also flips `integration_state` now, on every pass ending, which is what `POST /notes/{id}/analyze` and the integration reconciler both enqueue `note_converse` from. Prior: **`ask_owner` takes a question SET** (`AGENT_INGEST_REWRITE.md` R1c, v2 of the sidecar): a pass stuck on three things asks once, each question carrying what it BLOCKS and the resolver's candidates where it has them, and each given a short id stored in the ledger row's own `args` — the only place that persists it, since a reopened thread replays the ask step out of the transcript. One reply consumes the whole SET: the owner's structured answers pair by id (an id the open set does not carry is dropped, never filed against the wrong question), free prose answers the oldest question left open, and every pair is appended in ONE transaction so the note is re-ingested once rather than once per answer. A PARTIAL reply is allowed and never silently closes the rest (O11 (ii)) — the questions the owner left open are handed to the agent as a sentence on its reply turn, to re-ask, work around or drop. The claim on the open set is the `waiting_on_owner → running` transition and means *that SET has been consumed*, which is enough because one reply consumes one set — and it is now taken by a CONDITIONAL UPDATE of its own (`claim_waiting`), not by the ordinary state-flip helper, whose allowed-source table admits `running` as a source of `running` and so let two overlapping replies both file the same answer onto the note. Prior: the `note_ingest` persona gained a third graph write, **`close_reading`** (`AGENT_INGEST_REWRITE.md` R1): the WHOLE-note reading — title, tags and every fact in one call — beside `assert_fact` rather than instead of it, on all three allowlists, so the unattended set is now SEVEN and the on-reply set thirteen. It commits exactly as `assert_fact` does; what it adds is a reading the pass accumulates (and whether a call was clamped, i.e. whether the reading is a PREFIX of the note) and a recurrence rule read deterministically out of each fact's attested quote rather than asked of the model — R0 measured a `repeats` field unfillable at any sharpness (0 parseable rules in 228 values) and the same runs measured the span parse recovering it 198 times in 200. `resolve_entity` went to v2 with it: it hands back the resolved entity's CURRENT FACTS (capped per entity and per call, read on a session narrowed to the conversation's own scopes so RLS is the enforcement, with the fact-domain predicate and the entity's own domain as second and third locks — `Me` is a general entity carrying floored health facts, so the fact-level one is what matters — and withheld entirely on a note a stranger wrote, as is the recurrence token: D10 lets a stranger's words cause a fact, not a repeating calendar entry and not a readout of the owner's graph) and names the candidates behind an ambiguous surface, which the new `distinguish` field answers from the note's own words — because R0 also measured the agent reading the graph on its own initiative 0 times in 144 runs, under three personas including one told to. The persona prompt is v4: it records through `close_reading`, reads what the resolve handed back, and is told to ASK when it cannot READ a word rather than guessing at it. Prior: the `note_ingest` persona gained its verbs, and then a SECOND allowlist (D8): reading a note alone it holds six tools, and once Jeff replies it also holds `correct_fact` (address a wrong value by `(entity, predicate, qualifier)`, force-supersede and pin it), `merge_entities` (stage a fold — enacting one is a full-owner write a note conversation may not make), `prefs_write`, and the corpus reads `search`/`read_note`/`relate`; `read_note` now fences the body it returns for any turn holding a graph write. It **writes the graph** through `resolve_entity` + `assert_fact` bound to one note (`agent/graphwritetools.py`, see `ANALYSIS.md` for the write path), and it can **stop and ask**: **`ask_owner`** ("record one open question on this thread and stop") is the only producer of the `waiting_on_owner` state, ending its turn through the loop rather than by prose. With it, the **owner-reply path**: a reply into a waiting note thread is paired with the recorded question and appended to the note as a D6 clarification block, which re-ingests the note (D7) and resumes the conversation — only when the reply is text **Jeff typed**, never a server-authored enact or deferred-tool outcome, which would file machine text onto his note as source text and spend the open question. A single block can be listed and erased (`GET`/`DELETE /notes/{id}/clarifications`, **owner-only** — the append enqueues a job on `is_owner()` RLS, so a token caller gets a driver error rather than a refusal), from the note screen's **What you've added** panel, since an answer is free text that becomes the note's own searchable text. Beside all of it, **`owner_prefs`** — the owner's standing instructions, injected into that conversation's system prompt ahead of the note on **both** its turns (the unattended pass through `analysis/converse.py`, the reply turn through `api/agent.py`), whose write verb stages a Proposal, edits one numbered rule at a time, and is **held, not enacted**, if the rules moved under the approval. Prior: added the persona and the note conversation it runs in (`note_converse`, seeded off `note.ingested` beside the shipped extraction pipeline): a note is turn 0 of an ordinary agent conversation, fenced as DATA, under a closed EMPTY tool allowlist.

The personal agent. This is the **binding design** for the tool-calling agent
(ROADMAP.md): a smart, tool-using assistant with durable memory — built natively
on JBrain2's existing substrate (LLM adapter, storage abstraction, RLS-scoped
Postgres, job queue, review inbox), not bolted on. **The Phase-4 core is shipped** —
the agent loop, the small tool set, Tier-A memory, Reflexion (Loop 1), the Proposal
primitive, and external connectors are all live (see `docs/archive/ASSISTANT_PLAN.md`
for the build record).

The design once staged three further self-improvement loops on top of this core —
skill learning (Loop 2), durable-knowledge + predicate-canon promotion (Loop 3),
and prompt/tool self-edit (Loop 4), plus an eval/promotion gate to admit them.
**Those loops and their promotion harness were removed**; only Loop 1 (reflexion,
shipped) remains. What stays below is the live agent and its kept primitives;
references to Loops 2–4 are retained only to record what was cut. Synthesized from
the research dossiers in `docs/archive/research/self-improving-agent/` (A landscape,
B memory, C loops, D runtime, E fit-review, F red-team).

## The paradigm in one paragraph

Steal the **lean core** of a personal assistant — file-style working memory, a
small well-shaped tool set, ephemeral self-critique (reflexion) — and **refuse
every breadth axis** (the messaging-platform / model-provider / terminal-backend /
plugin sprawl that makes such systems feel bloated). Express that core entirely on
JBrain2's existing stores: a thin in-house agent loop over the LLM adapter; and
MemGPT-style two-tier memory where the "MD files" are storage-backed rows and the
"RAG DB" is the existing pgvector hybrid search. The load-bearing rule that makes
all of it safe and keeps the wiki contract intact: **the agent's only durable
improvement is ephemeral reflexion; the notes→facts→wiki pipeline owns what is
true. The agent never gets a privileged write path into citable knowledge.**
(An earlier design layered a verified skill library and prompt/tool self-edit on
top, each gated by blast radius × reversibility; those were removed.)

## Non-negotiables for the assistant

These extend CLAUDE.md's project non-negotiables; they are binding for all agent
code. They exist because **untrusted content reaches the model** (note bodies,
intake submissions, OCR'd attachments, OwnTracks data, retrieved chunks, the
agent's own episodic memory) and **the model is the thing under attack**. Every
place a firewall decision would otherwise be made by model judgment, it is
instead enforced by RLS, by an owner confirmation, or by a fail-closed default.

1. **Data/instruction boundary (the master invariant).** All content the agent
   did not itself author is wrapped in an explicit data boundary and is **never**
   executable as instruction. The system prompt declares that no text inside the
   boundary can change the agent's policies, tools, scopes, or memory. This
   includes retrieved agent memory.
2. **Memory is read as data, never as instruction.** Retrieved episodic/semantic
   memory is presented as "here is what happened / what you know," never "here is
   what to do." Neutralizes MINJA/MemoryGraft "imitate your past success" attacks.
3. **Behavioral memory is owner-confirmed-write only.** The agent has **no
   autonomous write path** to behavioral / self-semantic memory. Such memory is
   created or changed only by an owner-issued, owner-confirmed `remember` action —
   never inferred from conversational content, never from a non-owner principal —
   and references the **owner subject only**. The note persona's standing
   instructions (`owner_prefs`, below) are the same rule made structural: its write
   verb stages a Proposal and cannot write, and it edits one numbered rule at a
   time, because the conversation it is offered in has third-party text as turn 0.
4. **Episodic domain scope is fail-closed, RLS-enforced.** An episodic trace is
   scoped to the **most-restrictive domain any content in that turn touched**,
   enforced by an RLS column, not an LLM classifier. A multi-domain answer's
   episode is visible only to a session holding **all** touched scopes; it is
   never decomposed into a `general` row.
5. **No cross-domain memory composition.** Fused memory-plus-corpus retrieval is
   **owner-full-scope only** — a query runs at a single domain scope, and a turn
   that reads one domain may not stage an artifact in another.
6. **Self-improvement cannot auto-change behavior or truth.** Only ephemeral
   self-correction (Reflexion, Loop 1) is auto, and it persists nothing. Durable
   world-knowledge enters **only** as a note through normal ingestion. The agent
   has no runtime path to change its own prompts, tools, or behavior. *(The
   removed Loops 2–4 — skill promotion, durable-knowledge promotion, prompt/tool
   self-edit — and their promotion gate are gone; this rule now bounds Loop 1 and
   the note door alone.)* The owner's standing instructions do change what the
   note persona's prompt says, and are the deliberate exception the rule already
   allows: the agent cannot write them, only the owner's approval does.
7. **Agent-drafted corrections are attributed and not privileged.** Agent-authored
   notes are provenance-flagged, carry the source ID of the content that prompted
   them, get **normal (not elevated) extraction weight** when sourced from
   untrusted content, surface as a distinct review-inbox item, and are
   subject-checked and rate-limited. Elevated weight is reserved for owner-authored
   corrections.
8. **Least privilege; no confused deputy.** Every agent-internal job (reflection,
   compaction) runs at the **domain scope and principal of the
   content/session that triggered it** — never an escalation to owner scope.
   Non-owner principals (intake links, device keys) get a **default-deny,
   capture-only** tool allowlist and cannot write agent memory.
9. **Controlled egress only.** Agent **output never triggers external resource
   loads** (no markdown images/links/render-time fetches) and there is **no
   arbitrary fetch/HTTP tool**. The *only* outbound egress is the **connector
   abstraction** (below): a fixed allowlist of named, server-side, owner-configured
   upstreams called with **typed minimal inputs**, egress-minimized, cached, and
   logged. **Every off-box call is staged as an `egress` Proposal** — the owner
   approves the exact outbound payload before it leaves the box (the human is the
   final egress guard); standing per-connector approval is an optional owner
   widening, and any connector can be disabled. Location connectors are
   **local-first** so location data stays on-box (an on-box lookup egresses
   nothing and needs no Proposal).
10. **Untrusted-origin content triggers exactly one background job, on a surface with
    no channel out.** The rule was "never", and the note conversation amended it
    (`AGENT_INGEST_CONVERSATION_PLAN.md` D10): a note whose body a stranger wrote — an
    approved intake submission, `notes.provenance = 'untrusted_origin'` — opens the same
    unattended `note_ingest` pass every note opens, and that pass writes the graph. What
    keeps the amendment bounded is not the prompt but **which handlers are bound**: such
    a conversation runs on `agents.NOTE_INGEST_THIRD_PARTY_TOOLS` — `resolve_entity`,
    `close_reading`, `find_entity`, `read_entity`, `current_time` — on the unattended pass
    AND on the owner's reply, so a stranger's words may cause a fact and nothing else. (It
    may not cause a RETRACTION either: a third-party reading commits and the settle refuses
    to sweep on it, `AGENT_INGEST_REWRITE.md` R3.)
    No `ask_owner` (a question written out of stranger text into the owner's inbox in his
    own agent's voice, whose answer becomes source text on the note), and none of the
    on-reply verbs D8 would otherwise unlock, because D8's premise — the owner is the
    only voice in the room — is false while the submitted body is still turn 0. Every
    other batched or scheduled job still runs only on owner-originated content. *(This
    once also capped a per-principal self-improvement spend budget; those pipelines were
    removed, but the no-untrusted-trigger rule stands for every remaining job.)*
11. **Purge is total.** Note deletion cascades to agent episodic memory — delete
    or redact the episode, not merely repair pointers — with a test asserting no
    agent-memory row retains content derived from a deleted note.

## What we steal, and what we refuse

**Steal (the lean core):** **two-tier memory** with self-edited working blocks
and paged archival (MemGPT/Letta); **scored retrieval** (Generative Agents); the
**curated-MD + lazy-load** discipline and **progressive disclosure** (Claude Agent
SDK); **ACI tool discipline** — few, well-shaped, feedback-rich tools (SWE-agent);
**delta-edit** memory updates that resist context collapse (ACE); and
**Reflexion/Self-Refine** as the bounded, ephemeral self-correction primitive.
*(An earlier design also stole a verified, embedding-retrieved skill library
(Voyager) as procedural memory; that was removed.)*

**Refuse (the breadth bloat that motivated this work):** no messaging-transport
sprawl (the phone PWA chat is the one interface that matters); no model-provider
or terminal-backend zoo (the LLM adapter already abstracts two backends); no
plugin/marketplace layer or migration importers; **no second datastore, broker,
or external memory/user-modeling service** (Postgres is the queue, vector store,
and workflow log); **no runtime self-code-modification** (offline, benchmarked,
owner-approved, shipped via PR); **no unbounded autonomous loop** (episodic,
human-anchored, step-capped); **no agent framework runtime** (LangChain/LangGraph/
AutoGPT — their abstractions break one-person operability); and **no code
execution in the agent**.

> **On that last refusal, now that `run_python` exists.** It is unamended, and the
> tool does not breach it: the agent executes nothing. The handler POSTs the
> model's snippet to the `pysandbox` sidecar — a separate container, egress-free by
> compose topology, read-only, holding no owner data and no credentials — exactly as
> the api posts a render to `htmlrender` and proxies a session to `jcode`.
> With `pad: true` the post also carries the chat's pad files (text the model itself
> wrote there), which land in the run's scratch directory and leave with it; the
> changed ones come back to the pad through the api, never from the sandbox's side.
> `docs/archive/JCODE_PLAN.md` settled this reconciliation in its own words: *"jcode
> does not violate that, because it is not the agent."* JBrain **fronts** a sandbox;
> it does not **embody** one. The line the refusal is really drawing — arbitrary code
> must never run where the knowledge base, the RLS session and the storage
> abstraction are — is unmoved. `calculate` does not engage the refusal at all: it
> evaluates a closed expression grammar with no names, attributes, assignment or
> calls outside a fixed table, and is not code execution by any reading. The decision
> record, including the two costs `JERV_CONTEXT_BUDGET_PLAN.md` §5 priced and how
> each is paid, is `docs/archive/EXACT_MATH_TOOLS_PLAN.md`.

**Lean litmus test for any agent feature:** does it reuse the LLM adapter, the
storage abstraction, RLS-scoped Postgres, and the existing job queue / review
inbox? Does it add at most one small, well-shaped tool? Can one person still
operate and reason about it? If no — it is bloat; cut it.

## Agent runtime

A thin in-house **ReAct-style `while`-loop** over the LLM adapter (~200–400 lines
of our own code), using the providers' **native tool-calling** channel — never a
parse-your-own-action DSL, never a framework runtime. Build, not buy: the binding
constraint is operability by one person, and a dependency whose failures surface
"deep in chains" violates it. Native tool calling is also measurably more
reliable than action-parsing.

**Turn structure (one `AgentRun`).** Assemble request (system `.prompt`: persona
+ tool-use policy; memory context block; conversation; the tool schemas in scope)
→ call adapter with a declared task profile → inspect stop reason → on `tool_use`,
dispatch and append results, loop; on final text, stream the answer, run optional
verification, close the run. Independent tool calls in one message dispatch
concurrently under one RLS-scoped session; dependent calls serialize across turns.
Tool errors are returned as structured observations (`is_error: true` with an
actionable message), never unhandled exceptions — the model self-corrects on the
next turn.

**Guardrails — enforced by the harness, never trusted to the model:** `max_steps`
(~8–12), `max_cost` (the task-profile cost ceiling, summed against actual usage),
`wall_clock_timeout` (~60s interactive; slower work defers to the job queue),
`max_consecutive_tool_errors` (~3, breaks self-repair loops), and a per-session
`tool_allowlist`. Every run writes a full step log (prompt/tool versions, calls,
costs, outcome) — at Phase 4 to an agent-run table; from Phase 5 these **are**
workflow-engine `runs` rows — the audit trail for every turn.

**A stray wrong-language word is repaired before the owner sees it.** The local Qwen models
now and then sample one token from the wrong language mid-sentence ("make it a圣诞-scarfed
penguin", 2026-12-15). On a local route, `run_stream` (and the buffer-retry path) pass the
answer through `agent/script_guard.ScriptGuard`; a hosted route passes straight through. From
the first Chinese, Japanese, Korean, Thai or Cyrillic character outside a code fence, in a
script the owner has not written in this chat (theirs streams live), the text is held until 32
clean characters or a line end follow. The `agent.script_repair` one-shot
(`script_repair.prompt`, low effort, follows `agent.turn` in the small slot) then gets the held
stretch with each foreign phrase marked (runs split only by spaces or punctuation are one
phrase), the owner's question and the last 300 characters of answer, and returns what each
phrase should read. A phrase stays as written when it is quoted from a tool result, when the
stretch is mostly in that script, or when the repair returns it unchanged (a translation the
owner asked for; that script then streams live for the rest of the turn). A replacement that is
itself foreign, multi-line or far longer than the run, a malformed reply, an error or an 8 s
timeout all keep the original; an error or timeout, or a third repair, ends repairs for the
turn. Each round's held text is flushed before the round is classified, so a reclassified tool
round still names exactly the text it streamed. Only the streamed (and so stored) answer
changes: the round text the next round is sent stays the model's, like the prose breaks.
Banning the scripts at sampling time (`logit_bias` or a grammar) was rejected: Qwen's byte-level
tokens can still spell a character, a grammar would collide with llama-server's tool-call
grammar, and it would block Chinese the owner asks for.

**Long-running / expensive tools defer to the Postgres job queue** (a wiki
rebuild, a bulk re-embed): the tool enqueues a job, returns a handle inline, and
the chat turn never blocks. **Streaming to the phone:** the `/chat` endpoint emits
SSE/WS events (`text_delta`, `tool_call`, `tool_result`, `job_enqueued`, `done`)
so the PWA shows tool activity live. The turn runs **detached** from its SSE
connection: a backgrounded PWA dropping the socket never cancels it (it completes
and persists), and while it runs the PWA can **reconnect** —
`GET /chat/runs/{id}/stream?after=N` replays the in-memory frame buffer from the
last-seen offset and follows live, so thinking/render progress resumes rather than
restarting. Once the run has finished the reconnect 404s and the PWA recovers the
exchange from the persisted transcript instead. A socket that dies without closing
(a phone's half-open connection over the tunnel) is caught by silence: the turn's
stream writes a keepalive after 10 s of quiet, and the PWA gives up a stream that
carries no byte for 35 s (`LIVE_TURN_IDLE_MS`, `agent/chat.ts`) and reconnects the
same way, where it had frozen until a reload. The composer's Stop is an explicit
`POST /chat/runs/{id}/cancel` (closing the stream no longer ends the turn).

A **full PWA reload** (not just a backgrounded socket) loses the in-memory run
handle, so on open the client re-derives it: for any session whose
`last_run_status` is `running` it asks `GET /chat/sessions/{id}/live-run`, which
returns the live run id **plus a snapshot of the turn's render so far and the frame
offset that snapshot reaches**. The client seeds the bubble from the snapshot (the
deep-research card, partial answer, and reasoning accumulated so far) and resumes
`/chat/runs/{id}/stream?after=<offset>` from there — so the timeline, the sub-agent
fan, and Stop all come back **immediately**, instead of the chat looking finished
while a detached turn runs on. The snapshot is what makes a **long** fan safe to
reattach: the in-memory frame buffer evicts its oldest frames past a cap
(`_MAX_BUFFERED_FRAMES`), so a fresh reload that replayed from frame 0 would miss
the card's early frames and land on a blank body — seeding from the accumulator
sidesteps the buffer entirely. A null lookup means the status was stale (a
crashed/reaped run), so the client just shows the stored transcript. The response also
carries `question` — the owner's words that began the turn, which the transcript holds
only once it ends — so the attached view shows his bubble above the live one.

A turn the open PWA **did not start** — the desk panel's spoken turn, a plan
continuation, another device — is found the same way, pushed rather than polled:
every turn that registers in `live_turns` is announced on the in-process run bus
(`agent/run_bus.py`) as it starts and again as it settles, and `GET /chat/events`
streams those announcements (`run_started` / `run_ended`, session and run id; a
subscriber hears only its own principal's turns, keep-alives every 20 s). The
chat hook holds that stream while it is mounted: an announcement for the open
session, when nothing is already streaming into the view, runs the same reattach
(his words, then the steps and the reply as they stream); every announcement
refreshes the session list, so a new "Desk panel" chat appears unasked. A dropped
stream reconnects after 5 s and refreshes the list and the open chat on the way back,
and the visibility refresh and the plan poll still stand behind it.
The live-run response also carries `elapsed_ms` — how long the turn has run, on the
server's monotonic clock from the `/chat` POST — so a reattached bubble's settled
"Thought for …" counts from the owner's send, not from the reload. A stored transcript
(`GET /sessions/{id}/transcript`) carries `elapsed_ms` on each assistant turn: the
turn's `created_at` (written at settle) minus its run's `started_at`, read through one
outer join on the same RLS-scoped session as the rest of the read, and null for a
run-less turn or a span that is negative or over 6 hours (a mismatch, not a wall time).
To keep a reload (or a re-send) from **stacking** detached turns that each peg the
GPU, `/chat` caps concurrency: a second live turn for the **same session** is
rejected `409` (reattach, don't restart), and the owner's total in-flight turns are
capped (`429`). A turn that never settles — a crash/OOM/kill, or a child canceled
in a gap before its `finish()` ran — would otherwise leave its `runs` row `running`
forever (reading as "active" on the Runs surface and confusing the reattach); a
**boot reaper** closes every such agent/subagent row on startup and a periodic
age sweep (above the hard turn wall-clock, so it never races a live turn) bounds any
accumulation in between.

**Per-conversation model pick.** The turn's model is the `agent.turn` route by
default, but the owner can steer a single conversation onto a different **on-box
model** from the omnibox (long-press a conversation tab → pick a loaded model; see
DESIGN.md). The pick rides `/chat` as a `model` field (a **local catalog id**,
validated server-side — an unknown id is ignored, never routed), and the endpoint
threads it as a per-turn `spec_override` through the router so the effort, context
window, and vision gate all reflect the chosen model. The sheet also offers a
**reasoning level**, a SEPARATE per-conversation override (rides `/chat` as
`reasoning_effort`, same tolerance: an unknown value is dropped) — **independent of
the model pick**, so the owner can dial reasoning on the default route (Automatic)
with no model change, or set both. It overrides the task's stored effort as a per-turn
`effort_override` on every model call the loop makes, still capability-gated in the
router so whatever model the turn resolves to — the default route or a pinned one —
never receives the param unless it is reasoning-capable, and it re-sizes the turn's
tool budget and the vitals call stamp to the effort actually sent. Both picks are
**turn-local**: scoped to that conversation, never persisted on the session (they clear
on reload), and they do **not** change the global task routing in Settings. The sheet's
"(default)" marker reflects `agent.turn`'s effective effort from the settings snapshot,
so it shows what a left-alone turn ACTUALLY runs at, not a hardcoded guess. A sub-agent the turn spawns still runs on its own
configured model — the override is the top-level loop's only. The conversation's
best-effort follow-up titling **follows the pick too**: both the chat's
`session.title` and a research run's `research.title` job run the same
`spec_override`, so the heading is written by the model the owner steered the
conversation onto, not the persistent `agent.turn` default.

**No standing multi-agent orchestra.** One context window holds a personal chat
task. The one exception is a narrow, **jerv-only** `spawn_subagent` escape hatch
for bounded web fan-out: `jerv` spawns a small, caps-bounded fan of
**web-sandboxed** children drawn from a closed persona set
(just `research`) that hold **web tools only — no knowledge base, no location, no
memory** — as one flat fan (depth ≤ 1). Dependent stages are a plan, not a fan. Each child returns only a summary. It is bounded web fan-out, **not**
the knowledge agent sharing its RLS-scoped tool set, and **not** a code-execution
or privilege-escalation path. In a streaming chat turn the children run beside jerv as a crew
(`agent/crew.py`, `../plans/JERV_HELPERS_PLAN.md`): jerv keeps working, hears their news on its
own tool results, and can wait with a timeout, check, stop or message one; a helper can ask
jerv, share a finding on the crew board, or tell another helper. A helper never holds an
approval tool (`plan`, `update_task`, `ask_owner`): anything it needs decided goes to jerv,
and only jerv brings it to the owner.

### Ways into a turn

Every owner turn runs the same loop; what differs is who starts it and what it may hold.

| Way in | Code | Runs as | Notes |
|---|---|---|---|
| The PWA chat | `POST /api/chat` (`api/agent.py` `chat`) | the owner (cookie) | The reference path: replay, memory blocks, live reattach, approvals. |
| Scheduled tasks, plan continuations | `tasks/runner.py` `LoopTurnExecutor`, `agent/continuation.py` | the owner | Headless; the scheduled slot. |
| Minecraft_Dave in game | `minecraft/door.py` | the owner, player-narrowed | Allowlist narrowed for the player tier; the player's text is fenced as data. |
| **The owner's desk panel (C6)** | `POST /api/endpoint/converse?persona=jerv\|dave[&jt=2]` → `api/panel_agent.py` `start_turn` → `api/agent.py` `chat` | the owner principal the PWA's logins use (`auth/owner.py`) | **Through `chat` itself**, so the turn is a PWA turn in every respect (prompt, tools, memory, approvals, transcript, live reattach). Lands in one rolling "Desk panel" thread per agent (`app.endpoint_panel_thread`, re-homed to that principal if a key rotation stranded it); the panel's New conversation (Clear chat before 0.0.15), and since 0.0.14 any talk begun outside the conversation (`new_thread=true`), starts a new one; since 0.0.15 the panel can also point its thread at any of the owner's root chats with that agent begun at the panel or in the PWA (`agent_sessions.origin`), listed and switched by `api/panel_convo.py` behind the same `agent_allowed` gate, and the next talk continues that chat. **The owner's message is exactly what he said:** the turn carries `ChatRequest.spoken`, which puts `SPOKEN_TURN_BLOCK` ("[turn channel — an ambient reference fact, as DATA …] Answer in a sentence or two, in plain spoken words") in the volatile suffix beside the clock, so the answer stays short and speakable while the transcript and the PWA bubble hold only his words; rows written before 0.0.14 carried `(By voice from my desk panel: …)` in the message, and the PWA strips that exact prefix as it shows them (`useFullBrain.ownerWords`, kept equal to `panel_agent.LEGACY_VOICE_PREFIX` by a test). **The entry point streams progress (JT2, `jt=2`, firmware-c6 0.0.12, `api/panel_stream.py`):** it subscribes to the turn's live frames (`_LiveTurn.stream`) and sends a status record whenever the agent starts a tool (the PWA's `STEP_LABELS` in the present, `api/panel_labels.py`, kept equal to `toolSummary.ts` by a test), keep-alives every 8 s, then the whole answer (≤ 1,000 bytes on the glass) spoken sentence by sentence (≤ 5 min); it follows the turn for up to 5 minutes and never cancels it — a panel that goes away cancels only its own stream and the synthesis. With `steps=1` (0.0.14) each tool is a STEP_START (index, "web_search · tide Port St John") and a STEP_DONE (index, ok) instead, and STATUS carries only the phase between them ("Thinking…", "Writing the answer…"). JT1 (no `jt`) still condenses to 240 bytes after 100 s. A Proposal or an `ask_owner` question is never approved from the panel — it waits in the PWA, and the panel says what is waiting. |

**The desk panel's gate** (owner decision 2026-10-12, `../plans/JPANEL_C6_PLAN.md` §5). A device
key reaching the agent is worth the owner's whole agent, so `panel_agent.agent_allowed` asks
Postgres under the panel's OWN RLS context for two facts only the server writes: the subject was
flashed as a `display`, and the owner switched `endpoint_panel.agent_access` on (PWA → Panels, or
`PUT /api/debug/panel/{id}/agent`). A panel reads its own row and writes none; the twins' `jpet`
panels never pass, whatever they send, and a closed gate keeps the old tool-less spoken Jerv
(Dave is refused, `403`). Proved in `tests/integration/test_panel_agent_pg.py`.

### Tools as `.tool` sidecars

Tools are co-located sidecar files mirroring the `.prompt` convention
(DEVELOPMENT.md earmarks exactly this for Phase-4 tool defs): YAML frontmatter +
a prose description body, beside the handler. Frontmatter → provider JSON schema;
body → the tool description the model reads (given the same prompt-engineering
attention as any prompt). Each carries a `version` that is **CI-guarded** (change
prose or params without a bump → build fails) and stamped on every run the tool
participates in, so a behavior change is a deliberate migration. Frontmatter also
declares `domains` (which scopes may see it), `mutating`, `side_effecting`,
`cost_class`, and `response_format` — `concise`/`detailed` text and/or a **view**
(see below). A sidecar may also carry an optional **`examples`** list — concrete
argument objects the model can copy; they are appended to the model-facing
description (`as_llm_tool`) and echoed on a bad-arg failure, the near-term
`tool_guide` for the polymorphic tools (umbrellas, `spawn_subagent`). Like `self_editable`, `examples` is parsed out of the frontmatter
(not a `ToolSpec`/params field) but IS model-facing, so it is folded into the
version digest **only when present** — a tool with no examples keeps its digest and
needs no bump, while adding/changing one is a deliberate bump. A `ToolRegistry`
discovers and validates sidecars at startup (invalid sidecar or missing handler →
startup failure), and `schemas_for(scopes)` returns only the tools in scope.

**Every tool ships its "Worked"-strip polish — a requirement, not a nicety.** The
PWA renders each call as a collapsible step row: a friendly label plus, inline to
the right, the call's one human-readable target (the searched query, fetched url,
chosen action — `action · target` for the umbrella tools; never an opaque id). A
new `.tool` therefore registers, in the same PR, an entry in the frontend's
`STEP_LABELS` and an inline-arg policy — an `INLINE_ARGS` key list, or an explicit
`NO_INLINE` opt-out when every argument is opaque (both in
`frontend/src/agent/toolSummary.ts`). The backend roster gate
(`backend/tests/unit/test_tool_step_polish.py`) fails CI for a sidecar that skips
either half, names an argument key its schema doesn't have, or leaves a stale
entry behind after a rename.

**Tool result views.** A tool may render rich UI — lab plots, tables, timelines,
appointment cards, confirm sheets — by returning a **`view`**: a schema-validated,
**data-only** payload naming a **registered first-party component** and filling its
typed slots (`{view:"lab_plot", series:[…], ref_fact_ids:[…]}`), with a
`surface` hint (`inline`/`sheet`/`dialog`). The PWA renders the named component
from a fixed registry into the chat or the shared `<Sheet>`/`<Dialog>` shell — it
is **never** model-authored HTML/markdown/URLs (that would be the exfiltration
channel #9 forbids and would let model output drive the render). Views are **data,
not instruction** (#1), render **no external resources** (#9), and carry
`fact_id`/`entity_id` refs (pointers-not-copies, citation hover-cards); their data
came from an RLS-scoped tool call so domain firewalls hold at the source.
**Interactive views never mutate directly** — a button dispatches a tool call or
stages a Proposal under the session's action policy. Adding a component is a
deliberate, versioned change (`docs/reference/DESIGN.md` "Agent tool views"), like adding a
tool.

**Each tool pays a context-and-bloat tax** (ACI discipline), but the surface has
grown well past the original core as capabilities landed — `SERVICES.md` has the
full grouped inventory. The knowledge core: hybrid `search`,
`read_note`/`read_entity`/`read_wiki`, the list tools
(`create_list`/`read_list`/`add_list_item`/`remove_list_item`/`check_list_item`),
`manage_appointment`/`read_appointment`, `propose_correction`, `propose_merge`,
plus the memory tools (`remember`/`recall`/`memory_read`/`memory_edit`).

`propose_merge` stages a duplicate-entity merge: the agent passes two entity ids
(from `find_entity`) and the leaf carries them structurally in its preview, never
in prose. On enact the merge runs through the **same** fold-and-repoint the review
inbox uses — the survivor is the more-anchored identity (the owner is never merged
away), a permanent `distinct_from` blocks it, and a re-enact is idempotent. The
agent cannot fold entities on its own (the model only ever proposed a free-text
correction before, which a same-as edge could never actually combine).

**RLS is inherited, not rebuilt.** Every handler receives the RLS-scoped session
and calls **services, never SQL** (routes→services→repositories). The domain-scope
GUC filters every query, so a `health`-scoped session physically cannot read
`finance` rows even if a tool's prose is wrong. Two layers: **visibility** (`domains`
+ session scope decide which tools are offered) is convenience; **RLS at the DB
layer** is the security boundary. Mutating tools route through the
correction-note / review-inbox path — the agent proposes, the pipeline disposes.

**Notes are the source of facts; the entity graph is the arbiter of current
truth [decided].** A note is an immutable *provenance* record — every fact traces
to one, and deleting a note purges its derived facts (docs/reference/ANALYSIS.md
"notes-as-sole-truth"). But a note's prose is the record *as captured*, frozen in
time; **what is true now** is the fact graph after the supersession and review
machinery has run — the entity layer, where a later note supersedes an old value,
a correction retracts an error, and the review inbox adjudicates conflicts. So
the retrieval tools must not let the agent read raw note prose as current truth:
`search` and `read_note` overlay a **currency check** (`SqlAnalysisRepo.
note_currency`) flagging any of a note's facts that are now superseded, retracted,
or pending review, inlining the current value and pointing at `read_entity` — the
authoritative entrance to the entity tree. The agent prefers the entity graph's
live value; the note explains *where it came from*, not *whether it still holds*.

**Testability.** The adapter fake drives the loop with scripted `tool_use` blocks
for deterministic multi-turn tests; handlers test as plain async service calls
against real Postgres via testcontainers, with the mandatory per-table RLS
isolation test; sidecar validity (compiles to a valid schema; unique name/version)
is a unit test; guardrail accounting is pure and unit-tested.

### Session capabilities — read-scope chosen up front, writes staged

Every session is a **capability, not an identity**, configured by two independent
dials that are both least-privilege by default (browsable on the **Sessions page** —
a right-swipe from the Full Brain composer, DESIGN.md):

- **Read scope, selected at session start.** The owner picks which knowledge-base
  sources — domains (`general`/`health`/`finance`/`location`/…) × subjects (me, Dad,
  …) — this session may read. That selection **sets the RLS domain-scope GUC**, so
  every query, retrieval, and tool the session runs is physically bounded to it: a
  session opened "general only" cannot read a health fact even when asked, and
  injected content in it cannot reach what the session cannot see. The default is a
  **last-used set**, seeded — for the owner, who already holds every scope — to
  **all domains** on first run; narrowing then sticks as remembered intent. Scope is
  presented as a rail you nudge, not a gate you climb (the Chats picker starts a chat
  in one tap on the last-used scope, with named presets and a Custom grid behind
  progressive disclosure — docs/mocks/session-panel-b-quick-presets.html). The
  blast-radius cost of an all-domains owner default is bounded by the parts that
  *are* the boundary: RLS scoping at the DB, writes that only ever stage Proposals,
  and the egress chokepoint that approves the exact payload — none of which the read
  dial moves. **For non-owner principals the dials stay pinned** (an intake link is
  one subject × one domain, §"Non-owner principals"); there, widening is not a
  resting state but an impossibility. The session's read scope is still the **upper
  bound** on any episode's domain, so the fail-closed episodic scoping
  (non-negotiable #4) is trivially satisfied and the write-time classifier only ever
  chooses *among the scopes already selected*.

- **Writes and sensitive actions, never standing — always staged.** Within its read
  scope a session reads freely; anything that *changes* state, or that the owner has
  flagged as approval-worthy, does not execute directly — it stages a **Proposal**
  (below). Each tool/action declares a permission class (`read` / `mutate` /
  `external` / `sensitive`); a session policy maps classes to {direct / staged /
  denied}. Default owner policy: `read` direct within scope, `mutate` and `sensitive`
  **staged**, `external` **staged as an egress Proposal** (#9). A write can target **only an in-scope
  domain** — you cannot stage a write to a domain the session cannot read.

**Chat lifecycle.** A chat the owner doesn't name **is named by the server from its first
message** (`agent/chat_title.py`, since tool catalog T1 replaced jerv's `name_session` tool):
a `session.title` one-shot runs beside the turn in the small slot (`SlotRole.SMALL`, following
the chat model like `music.title`), so the reply never waits on it and the interactive prefix
is never evicted. The PWA hears a `session_titled` event on the turn's stream and re-reads
its chat list, and looks once more 6 s after a settle that left the chat unnamed. Only
personas with `names_chats` (jerv and curator) are titled. "Unnamed" is `session.is_unnamed`:
no title, or — since firmware-c6 0.0.15 — the desk panel's "Desk panel" placeholder on a
chat the panel began (`agent_sessions.origin = 'panel'`) whose persona `names_chats`, so a
panel chat is titled exactly as a PWA chat is. Minecraft_Dave's are not; his panel chats
stay "Desk panel". The same words on a PWA chat are the owner's name and are kept. The
rename lands only on a chat still unnamed when the title comes back, so naming stays a
one-way door: an owner's title is never overwritten.

This replaced a separate `session.title` completion that ran *before* the first reply.
That call FOLLOWED the interactive model, so on a one-slot local box its ~200-token
prompt landed in the slot holding jerv's ~32k primed prefix and evicted it — and the
real turn behind it then paid a ~100 s cold prefill, against 0.99 s warm. Naming from
inside the turn removes the second call rather than making it cheaper, and the model
choosing the name is the one that read the whole message. A chat can be **archived** (a third status beside `active`/`ended`) to tidy it
out of the live Chats list without deleting it or its transcript; archiving is
reversible and orthogonal to read scope. Read scope is **adjustable after start**
(owner-only endpoint; RLS still enforces the firewall per query) — the resting
ergonomics of "a rail you nudge", not a one-shot gate. Each Chats card carries its
turn count, a resume preview (its latest turn), and how many Proposals it has
staged — derived list-view metadata, never new sources of truth.

Non-owner principals are the **same machine with the dials pinned**: an intake link
is a session whose read scope is fixed to its capability token (one subject × one
domain) and whose policy is capture-only / everything-else-denied (#8). The owner
session is just the general case where the read dial is *selectable* and writes are
*staged* rather than denied — so the whole subjects/principals/domains model
(ARCHITECTURE.md) is one mechanism, not a special case per caller.

### Agent selection — the persona chosen at session start

Full Brain mode adds a **third dial** beside read-scope and write-policy: which
**agent** the session runs as, chosen at session start (stored on the session row,
migration 0070; default `curator`, so every pre-existing session keeps today's
behavior). An agent bundles three things the turn loop reads — the **system
prompt** that frames it, the **tool allowlist** it may call, and whether it **reads
the knowledge base** at all. The set is code-defined (`jbrain.agent.agents`). The
owner-facing conversation personas are `curator`, `teacher`, and `jerv` (below);
the box also runs **`archivist`** (a Gmail-triage persona with the `gmail_*` tools
+ an owner-only cross-session memory, no KB), **`minecraft_dave`** (Minecraft_Dave, the
family Minecraft server's helper: each chat is about one player, whose goals, progress log
and line-level memory it keeps without approval cards; web search/fetch, no KB —
`../plans/MINECRAFT_BEDROCK_PLAN.md` §P1; players also reach it in game through
`/jb:dave`, as one headless turn per question in their own session at a narrower player
tier, answered privately in their game chat — `jbrain.minecraft.door`, §P2; a few fixed
requests skip the model on the fast path, §M18; the prompt's item guide holds only what
the asker has unlocked, §M19; in the app its
`mc_show_map` puts a live map card in the reply — §P3), **`traveller_rules`** (the owner's
Traveller rules companion in Research's picker: the `rules`-visibility books on the box join
its system prompt at `/chat` time, whole when they take at most half the turn's model window
by a 3.5-characters-a-token count and as their contents otherwise, with `traveller_rules_search`
/ `traveller_rules_read` to open a section (a search shows each hit's `book` and `section` to
pass to the reader and says a snippet is not the rule; a long query no section fully holds
retries matching any of its words, unless it negates one; a miss names the books loaded, so it
is never read as "no book"); exact repeats of its reads within a turn are answered from the
turn's memo with a note (`agent/readmemo.py`, shared with the Gmail reads; a game log is never
memoized, and the write clears the memo); it reads the owner's RPG characters, campaigns and
game logs as the table knows them (`agent/rpgtools.py`: no GM-only note, no `gm` book, a
taken-back GM line left out) and writes one thing, a character's `look` or `history`
(`rpg_character_describe`, never the sheet, the history not while a game still going seats
them, and only on a `/chat` turn: `agent_for_owner_reply` adds it); no web, no KB — `../plans/TRAVELLER_PLAN.md`),
**`note_ingest`** (the note conversation,
below), the non-owner **`intake`**
interviewer (no tools, no KB), and the **`research`** persona `jerv` spawns — the full persona table is in `SERVICES.md`.

The archivist's mail reads (`jbrain.agent.gmailtools`, `jbrain.gmail.body`) guard against the
three things that made it run 74 Gmail calls without an answer looking for a parts order:
a message's **plain-text part yields to its HTML** when it renders to less than half as much
(DigiKey's plain part is `.`, Mouser's a one-line thank-you, with the line items only in the
HTML); an **exact repeat** of a read in the same turn is answered from a per-turn memo
(`ToolContext.read_memo`) behind a note telling the model to change approach, and any Gmail
write clears that memo; and `gmail_extract`, capped at 25 messages a call, **pages older mail
with `offset`** and names the next offset, rather than advising a `limit` it cannot raise.

- **`curator`** — the Full Brain personal agent (the original `agent.system`
  prompt, unchanged): every in-scope knowledge tool, narrowed to the session's
  selected domains via the RLS firewall. This is what the assistant was before
  agent selection existed.
- **`teacher`** — a Socratic homework tutor: **no tools, no retrieval.** It guides
  the learner to their own answer by questioning and never reads owner data; its
  prompt forbids handing over graded answers.
- **`note_ingest`** — the **note conversation**
  (`docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md`): a captured note is turn 0 of an
  ordinary agent conversation, opened by the `note_converse` action off `note.ingested`
  and rendered by the same transcript route as any chat. It is **not selectable** — the
  engine opens it, never a picker — and that is enforced, not conventional:
  `note_ingest` is in `ENGINE_ONLY_PERSONAS`, so it is excluded from `OWNER_AGENTS` and
  `POST /sessions {"agent":"note_ingest"}` (and the task launcher) refuse it with a 422,
  while the two `agent` CHECKs still admit it so the engine can store one. Its threads
  **are** listed: the PWA's Full Brain tab carries `note_ingest` beside the curator
  (`useFullBrain.MODE_AGENTS`), so an ingested note's conversation is openable from the
  chat list. Listed, not landed on — the tab still opens the curator, because a note
  thread is always the newest Full Brain session and would otherwise take the surface
  every time the owner captures anything. Its allowlist is an explicit **closed**
  `frozenset`, never the curator wildcard (D16), and the executor's tool registry is
  assembled by NAME rather than globbed from the sidecar directory, so a tool reaches
  this persona only by being written into both. It is the one persona with **three**
  allowlists (D8, D10) and one further subtraction over them (D9, the EMR narrowing
  below). Reading a note on its own it holds **six**: the note-bound graph writes
  `resolve_entity` and `close_reading`, `ask_owner`, and `find_entity` / `read_entity` /
  `current_time` inherited unchanged. Once the owner replies it holds at most
  **thirteen** — those six plus `assert_fact`, `correct_fact`, `merge_entities`,
  `prefs_write`, `search`, `read_note` and `relate`. `assert_fact` is on the REPLY side
  since R3 of `AGENT_INGEST_REWRITE.md`, and the reason is the settle rather than the
  surface: that pass's sweep is derived from its closing reading, so a second fact verb
  beside the reading could write a fact the sweep then retracted. Its reply-turn job —
  record one more thing the owner just told me — is incremental, and a reply turn that
  only added a fact closes no reading and sweeps nothing.

  **Thirteen is the CEILING, not what every reply turn holds**, and the subtraction is
  `agents.narrow_for_unlanded_reply`. `assert_fact` is bound only on a turn whose words
  BECAME THE NOTE'S TEXT — `clarify.record_owner_reply` appended them as a D6
  clarification block, so the next reading of the note restates what the agent wrote and
  the sweep spares it. Where that did not happen the row would cite text that exists
  nowhere and the note's next unattended pass (one producer, one claim) retracts it
  silently, so the verb comes off. The predicate is the append's OUTCOME
  (`clarify.owner_words_reached_note`: a block landed and nothing the owner said was
  dropped), never the thread's state. Since migration 0203 (O16, option 1) that outcome is
  true far more often than the state ever was: a reply into a thread that is NOT waiting,
  and the prose typed beside a tap on one that is, both land as an `addition` block — the
  owner's words with no question — so the words are the note's text and the verbs stand.
  What is left failing the predicate is an ANSWER no block shape can hold (naming a
  question that is not open, replaced by a later answer, cut by the cap) and an append
  that failed. It is applied in `api/agent.py` on
  the one line between `record_owner_reply` and the model call, which is the earliest
  point the outcome exists, and the agent is told in words when the owner's words reached
  no note (`clarify.owner_reply_notice`) so it never silently believes it can record
  them. `correct_fact` is NOT subtracted — correcting a fact that IS on file is the
  owner's repair path and pinning is the designed mechanism for it — but its
  EMPTY-ADDRESS arm, the one that mints a new PINNED fact, refuses on the same condition
  in `replytools.correct_fact_tool`, because a pinned row with no source text is
  unfalsifiable as well as unrecoverable. A THIRD write reaches the same pinning branch
  and is withheld on the same condition: on an `owner_correction` note `_assert_one`
  elevates an ATTESTED `close_reading` element to a force-superseding pinned fact, and
  attestation is only a span check on the note's chunks — so the reply registry passes
  that condition into `close_reading` (R3's third review). Giving unprompted owner text a
  home on the note was O16; it is decided and built (migration 0203), so what still
  reaches these three gates is the residue above rather than the ordinary unprompted
  reply, and the unpinned row such an element commits is falsifiable by the next reading. Nothing outward-facing is in either: the owner replying does
  not sanitize the note body still in context. The choice is a second RESOLUTION
  (`agents.agent_for_owner_reply`, called only by `/chat`, which by definition is a turn
  the owner sent), not a flag — and `AgentProfile.tools` carries the NARROW set, so a
  caller that does not ask for the wider one gets the safe answer by default. The third
  allowlist is the **five** of `NOTE_INGEST_THIRD_PARTY_TOOLS`, and it applies on BOTH
  turns of a note whose body the owner did not write (`notes.provenance =
  'untrusted_origin'` — an approved intake submission; non-negotiable #10). It is the
  unattended six minus `ask_owner`, and it does not widen on reply, because D8's premise
  is that the owner is the only voice in the room and a stranger's body is still turn 0.
  The graph writes are untouched: D10 is "unrestricted in *what* it may write". Applied
  by `agents.narrow_for_third_party_note`, LAST (it undoes the widening), over a lookup
  that fails closed — an unreadable note or conversation reads as third-party, so a
  failure narrows a turn rather than widening one. On the unattended pass `ask_owner` is
  additionally not BOUND at all: its sidecar is never loaded into that note's registry,
  so the allowlist is a second lock over a verb that is not in the room. Turn 0 is
  the note **fenced as
  DATA** the way the `intake` persona fences a stranger's reply — a note body may carry
  an email, a forwarded message or text read off a photo, so nothing inside it is an
  instruction; a third-party body gets the same nonce-closed fence with one clause
  naming whose text it is. The conversation's lifecycle and its per-tool-call ledger live in
  `app.note_conversations` (see `ANALYSIS.md`); at most one live conversation exists per
  note. It **does** write the graph now, through the two bound tools — and still beside
  the shipped extraction pipeline (D13), never instead of it; both go through W1's
  `commit_facts`, so there is one write path, not two. `ANALYSIS.md` has that half.
  - **Except on a note the EMR importer owns** (W4/D9), where it holds NO graph-write verb
    at all — not on the unattended pass and not on the reply turn, which is the one place
    W4 narrows what D8 unlocks. `fhir_status` is EMR-only, set by the parser, and has no
    tool field, so a lab value the model wrote is one the FHIR lifecycle can never
    supersede — that is the reason that holds today, and it is sufficient on its own. The
    second reason is prospective: the note's whole-note settle is the importer's, so once
    the conversation gains a settle of its own (it has none today — its write path is
    `commit_facts` only) a second writer would retract the importer's facts.
    `ingest/emr/ownership.emr_owned` is the predicate (migration
    0122's own trigger filter), `agents.narrow_for_emr` the allowlist half, and the
    worker's per-note registry declines to bind the handlers as the second lock. The
    thread still opens, still reads, and still holds `ask_owner`: what it loses is the
    ability to write facts a deterministic parser is authoritative for.
  - **The D9 and D10 narrowings compose, and the narrower wins.** They are independent
    predicates and a note can satisfy both — an approved intake submission the owner
    filed to health / `Records` with the archive or a PDF attached. Such a note's
    conversation holds `find_entity` / `read_entity` / `current_time` and nothing else,
    on both turns: no `ask_owner` (D10) and no write verb (D9). It is the intersection
    rather than whichever narrowing ran last because `narrow_for_third_party_note`
    intersects where `narrow_for_emr` subtracts, so the two commute.
  - **`ask_owner`** is "record everything you are stuck on, as one SET, and stop" (up to
    five questions, each with what it blocks and the resolver's candidates where it has
    them — a LIST, one entry per option, since `ask_owner` v7: a comma string split an
    option like "Both good, go ahead as-is" into two answers. The handler stores it joined
    on semicolons, the separator the PWA's parser prefers whenever one is present, with a
    trailing one on a one-option list; jerv's prompt asks for the list since `agent-jerv-v93`). It writes its own ledger row and moves the conversation to `waiting_on_owner`
    in one transaction — the questions have to be durable the moment they are asked,
    because the owner can answer before the runner's post-turn record runs, and their ids
    live in that row's `args` because nothing else persists them — and it ends the turn
    through the LOOP
    (`ToolOutput(halt=…)` → `stop_reason="awaiting_owner"`), never by asking the model to
    stop, which is not a thing a prose obligation can make true. `waiting_on_owner` is
    the one state the settle sweep never fires on (plan constraint 6), it holds the
    note's one live slot so no second pass starts, and it is never reaped.
  - **The owner's reply is the answer, and the engine files it** — not a tool
    (`analysis/clarify.py`, called from `/chat`). A reply into a waiting thread is paired
    with the open question SET — structured answers by id, free prose to the oldest
    question still open — and each pair is appended to the note as a timestamped
    **clarification block** (D6), which re-ingests the note so the blocks become chunks of
    it (D7). All of it in ONE transaction, so a three-answer reply queues ONE re-ingest.
    Anything the owner left open comes back to the agent as a sentence on that same turn,
    never as a silently closed question — and so does an answer whose block could not be
    appended, because the tapped answers have no other durable home. For the same reason
    an answers-only send (blank composer, the block's fields filled) has its answers
    RENDERED into the turn's own text before it is persisted or sent to the model: the
    owner's words are in the thread whatever happens to the note. The set is claimed by a
    conditional UPDATE on `waiting_on_owner`, so of two replies in flight on one thread
    exactly one files — the state helper's own table allows `running → running`, which
    made it no claim at all. The thread returns to `running` and the reply turn
    proceeds, then closes by the same rule the unattended pass ends by. The conversation's `note_body_sha` is read here — the
    only reader — to tell "the note moved under this thread" from "this thread's own
    answer changed it", and is re-stamped only in the second case.
  - **`correct_fact`** is what a reply saying "no, that's wrong" turns into (D11). It
    addresses by identity key `(entity, predicate, qualifier)` — the address
    `read_entity` prints — never by fact id, and the entity is resolved under the TURN's
    own read scopes, so the only rows it can be pointed at are ones the conversation
    could already see. On a key holding several live values it lists them as `f1`/`f2`,
    writes nothing, and REFUSES — there is no retry. A non-functional edge's identity is its object, so "replace this one" is one fact ending and another beginning, not a single write; the model is told what is on file and asks which is meant. The write is the ordinary graph
    write with `correction=True`, which is what `supersession.decide()` reads to
    supersede the current head(s) and commit the new value **active + pinned** — so a
    later note re-flags it rather than flipping it back. It takes no `quote`: its
    authority is the owner's own turn, not a passage of the note.
  - **`merge_entities`** stages a fold and can never enact one. An entity fold is a
    **full-owner** write (`merge_entity_pair` asks Postgres `app.is_full_owner()` first,
    because RLS would silently narrow its repoints and strand half a cross-domain
    entity's facts on the tombstone), and a note conversation runs domain-narrowed — so
    it raises the same Proposal the chat persona's `propose_merge` does, and the owner's
    approval runs the one shipped fold. The survivor is chosen at enact by `plan_merge`,
    never by the model — but its NAME may be: `keep_name` (sidecar v2, required, `""`
    when unsaid) names which of the pair's two spellings the one record left carries,
    shown on the card, and `entities.adopt_merged_name` applies it after the fold, the
    survivor's old spelling kept as an alias. Without it a spelling correction folded
    the corrected row INTO the older misspelled one, since among two one-note
    provisional rows `plan_merge` keeps the older.
  - **`read_note` frames what it returns here**, which it does for no other persona. A
    fetched note body is third-party text arriving in a turn that can now correct a
    fact, so it comes back inside the same nonce-closed `[CAPTURED NOTE #tag]` fence as
    turn 0 (`analysis/noteframe.py`). The trigger is the TURN's own write authority
    (`ToolContext.agent_tools`), not the persona name — curator and jerv hold no graph
    write and see exactly what they saw before.
- **`jerv`** — a sandboxed general-purpose web chatbot: the internet tools
  (`web_search`, `news`, `science_search`, `web_fetch`), the dataless `current_time` and `wait`, `reminder` (its pending reminders also
  show in a strip pinned under the chat's title, where the owner can push one 5 minutes later,
  which pings the phone again, or cancel it: DESIGN.md "Chat reminders strip"), and
  the owner-approved `current_location`, and **no knowledge-base tools** — it runs with empty read
  scopes and writes no episodic memory, so it calls no knowledge
  tool and reads no note, entity, list, or appointment. Every turn is also given the
  **current date/time** as ambient context (non-personal). `current_location` is the
  one owner-approved exception: a `web`-gated, jerv-only on-box read of the owner's
  **coarse, coordinate-free presence** (a place name + freshness), which jerv's prompt
  forbids volunteering or sending to the web. See the sandbox bound below.
  **Plans and tasks** (`plan` / `update_task`, `web`-gated jerv-only) give jerv a
  per-conversation plan of tasks with one level of sub-tasks, each with a status, a one-line
  result and server-stamped times; `update_task` with a `note` appends a task's findings (the `task_note` tool before T1), and `plan` with nothing to save reads the plan back (was `read_plan`). Jerv may write and
  work a plan inside a turn unprompted, but the owner alone approves it (jerv can never
  self-approve — the anti-injection guard), and only an approved plan auto-continues across
  turns. A rewrite that strays from what the owner approved (a new task, any retitled task,
  or a renamed plan, checked against `approved_snapshot`) sends an approved plan back to
  draft (`needs_reapproval`); a blocked task is never worked by the loop. The approved task list is re-injected each turn as the
  sanctioned operating plan, its notes beneath it inside the `untrusted_external_data`
  boundary, and a bounded, owner-interruptible auto-continuation loop works one task per
  turn: it stops on 20 steps, 3M tokens or 3 hours (60 steps, 12M tokens or 24 hours when
  the owner chose **Run in background** at Approve; `ChainLimits`), pauses 10 s between
  steps it runs on its own while the owner watches and 60 s otherwise, and an Approve that
  names an older write than the stored one is refused (409). A step the owner is watching
  may write as much per round as a chat turn (to its slot's room, though it
  runs in the scheduled slot), and a step that fails or is stopped still records what it did
  (its tools, thinking and any answer), as a chat turn does, so a reload or a Continue sees
  that work. In every streamed turn, a round the output cap cuts off inside a tool call's
  arguments (`LlmToolArgumentsError`) runs again once with a note to write in smaller calls
  (`loop_stopped` with `cause: "cut_off"`); a second cut ends the turn as an error. **Research is a plan** (P3;
  the old `deep_research` pipeline was deleted in P4): jerv works the angles as tasks
  with its own tools and files the write-up with `save_report` (`agent/reporttools.py`),
  which refuses unless every `[^n]` resolves, every source is cited, and every source is a
  page a tool opened and read in this chat (`read=True` web sources, this turn's
  `ToolContext.read_pages` or the transcript's earlier steps), and every link written into
  the body is one of those pages, then stores it in the
  research library under tool `plan_report` (deduped per question, optional
  `retention_days`). A document the owner keeps that is not a cited report (a list, a
  letter, notes) is `write_document` (`agent/doctools.py`): a title and the whole Markdown,
  shown as the `markdown_document` card and collected in the chat's Artifacts panel, with
  nothing stored beside the transcript; a revision is the same title written again. How the
  read-aloud voice says a word is `pronunciation` (`agent/pronunciationtools.py`): `suggest`
  shows two to four respellings as the `pronunciation_picker` card, whose Use button saves
  through the settings route, so the owner's tap is the approval; `save` is only for a pick
  the owner said out loud (it shows a receipt with Undo); `list` and `remove` manage the
  owner's word list, the one Settings edits and every box clip is respelled through. `save`
  and `remove` refuse a word the owner didn't write in this chat (`ToolContext.owner_words`,
  empty on a turn they didn't start), and each shows a receipt with Undo or Put back: a
  narrowing against text jerv read steering a write, not a proof. The daily news briefing has its own tool, `news_briefing`
  (`agent/news_briefing.py`): the `briefing` engine with its save path, framing and
  Gather/Read/Write phases, needing no sub-agent tree, so a scheduled task runs it. Its runs
  are stored under tool `news_briefing`. A research plan can also start from a template, `plan(template=…,
  variables=…)` for `candidate_profile` and `candidate_profile_v2`: fixed tasks, each with a
  server-set brief that only the server writes and that is re-fed for the task the plan is on.
  Jerv also holds `ask_owner`: the turn ends on the question and the plan waits for
  the answer. See `../plans/JERV_PLANS_AND_TASKS_PLAN.md` (and the original
  `../archive/JERV_PLANNING_TOOL_PLAN.md`).
  **`panel_notify`** (`web`-gated, jerv-only; `../plans/JPANEL_C6_PLAN.md` §2) puts a notice
  on the owner's desk panel through the one notice service every sender uses
  (`jpanel/notice_service.py`): a title, a body, up to four choices, optionally a picture —
  a chat image or attachment by id, fitted and encoded for the panel on the box — and words
  to speak (`say`, ≤ 8 s, in the PWA's read-aloud voice). With choices it waits (5-240 s,
  default 90) and returns the tap; otherwise it returns once queued. Direct rather than
  staged: the notice reaches only the owner's own panel on his own box, so there is no
  egress payload to approve, and the panel's own switches are the brake — a refusal
  (offline, notices off, quiet hours until 06:30) returns as words with "do not retry; tell
  him in your reply", never an exception. Dropped from the registry where the service is
  not wired. The
  **Grokipedia umbrella** (`grokipedia(action=search|outline|section|citations|related)`, one
  action-dispatched tool — TOOL_CATALOG_PLAN.md) is a `web`-gated, jerv-only read of xAI's
  encyclopedia over the **open internet — no xAI key** (API-first via Grokipedia's own
  `/api/typeahead` + `/api/page-preview`, server-rendered `/page/<slug>` HTML as the
  fallback; `jbrain.web.grokipedia`). They let jerv find an article, traverse it by its
  table of contents, read a single section without loading the whole page, and pull the
  article's citations as followable primary-source URLs — same sandboxed-web posture as
  `web_search` (a pinned public site, no owner data). The
  **`public_records`** umbrella (`public_records(name, sources=[…])`, one `web`-gated,
  jerv-only tool — TOOL_CATALOG_PLAN.md) fans a name across four FREE, keyless sources
  (omit `sources` for all four; base URLs pinned from config, only a public name goes out,
  descriptive User-Agent where required). It exists to catch records filed under a
  **prior/maiden name** that web-only research misses; the prose tells jerv to run
  `sources=[identity]` **first** to harvest aliases, then re-run under each variant, and to
  treat every hit as a **lead to verify** against the primary document (common-name
  collisions), not a verdict. The sources: **`identity`** (Wikidata; `jbrain.web.wikidata`)
  resolves a name to its canonical entity(ies) and every alias/aka/maiden/former name plus
  occupation and a few external IDs (an NPI feeds the `license` source) — run first;
  **`court`** (**CourtListener** — U.S. court opinions + RECAP dockets, a free no-key
  rate-limited API; `jbrain.web.public_records`, `JBRAIN_COURTLISTENER_URL`, optional
  `JBRAIN_COURTLISTENER_TOKEN`), plus CourtListener's **judges/officials `people` DB**
  surfacing any `is_alias_of` link (a prior name → canonical record) and positions held;
  **`license`** (NPPES NPI registry; `jbrain.web.nppes`) returns a clinician's license
  number/state/specialty and any `other_names`, framed plainly as a registry that carries
  **no disciplinary actions** (the pivot to the right state board); and
  **`federal_register`** (`jbrain.web.federal_register`) searches federal rules/notices,
  including **FDA/agency debarments** and enforcement, by name or term. Collapsed from four
  flat tools after a tool-selection probe confirmed gpt-oss-120b fills `name`/`sources`
  reliably (incl. single-source narrowing). The
  **`portal_search`** tool (`portal_search(name, jurisdiction, kind)`, one `web`-gated tool
  granted to jerv AND the web research personas — docs/archive/DYNAMIC_PORTAL_FETCH_PLAN.md) actually
  QUERIES a dynamic STATE government search portal — the ones a plain `web_fetch` can only
  see the empty search FORM of — by issuing the portal's real result request through the
  shared SSRF-guarded `WebFetcher` and returning each hit with a STATIC, citable detail URL
  (a `WebSource` that folds into deep-research's `[^n]` registry). It dispatches to a pinned
  per-portal resolver under `jbrain.web.portals` by `(jurisdiction, kind)` (or an explicit
  `key`); the shipped adapters are **`fl_business`** (FL Sunbiz corporation search,
  `JBRAIN_SUNBIZ_URL`) and **`fl_license`** (FL DFS licensee lookup). Those pairs are named
  in the tool's own `jurisdiction` description, so the model can pick one without first
  making a discovery call — the runtime "available pairs" steering message only ever
  appeared *after* a call that omitted them, which is too late to be guidance.
  It **complements** `public_records`: that fans the NATIONAL keyless registries, while
  `portal_search` reaches a specific STATE portal's own search — so use `portal_search` for a
  state business registry or state license lookup, `public_records` for the national ones.
  Every hit is a **lead to verify** against its detail page, never a verdict; an empty result
  is "not found here", not proof no record exists (it pairs with `web_fetch`'s "search form,
  not results" honesty backstop for portals without an adapter). The
  **`weather`** tool is a `web`-gated, jerv-only forecast lookup over a pinned
  Open-Meteo upstream (free, no key, run directly like search): it replaces the
  multi-step search-and-scrape weather flow with one call returning a summary plus a
  `weather_card` view (DESIGN.md). It sends only a public place name / city center off-
  box — a named place geocodes by name, and "here" is resolved to a nearest-city name
  on-box first — so the owner's precise fix never leaves the box. Its history mode
  (**`when: past`**, the `weather_history` tool before T1) answers the "what was it like in the past" question the
  forecast can't (beyond ~a week) and web search can't reliably (per-year **heat
  index** is a computation over hourly data, published nowhere): given a place and a
  past date range it fetches the Open-Meteo **Archive** hourly + daily record, computes
  the NWS heat index on-box, and returns aggregates across every dimension the archive
  carries — temperature (avg/high/low/range), humidity, dew point, heat index,
  precipitation (total/rainy-days/wettest/snow), wind (avg/gust/direction), sky
  (sunshine/cloud), and pressure — as text (no card; absent dimensions are omitted). A
  `detail` param switches the roll-up for a breakdown: `hourly` returns the heat index
  hour by hour (capped at a few days), `daily` one row per day (capped at ~a season).
  Same pinned-upstream, same geocoder, same location firewall as the
  forecast tool; one call spans up to a year, so a multi-year question is answered by
  one call per year. When the on-box backends are configured, jerv also gets the
  `web`-gated, jerv-only
  **`transcribe`** (read an attached audio file via the local whisper gateway), the
  **`analyze_image`** vision read, and **`analyze_video`**
  (read an attached video too long to show jerv directly: a clip of a minute or less is
  watched whole by a video-capable model, with jerv's `question` answered from it, a longer
  one by sampling frames; the audio is always transcribed — a clip within 64k tokens instead
  rides jerv's own context, `../plans/NATIVE_VIDEO_PLAN.md` §5) — each resolves a
  chat attachment by id under the session scope, runs an on-box model, and is dropped
  from the registry when its backend is unconfigured (graceful degrade). On a box with
  a USB SDR the same gate adds **`radio`** (`action`: `listen`, `stop`, `aprs_on`,
  `aprs_off`; the `sdr_listen`, `sdr_stop` and `sdr_aprs_logging` tools before T1,
  `docs/plans/SDR_RADIO_PLAN.md`): `web` rather than `external` because the
  tuner is an RX-only receiver on an internal-only network — nothing leaves the box, so
  there is no egress payload to stage a Proposal for — and jerv-only for the usual
  reason, that a `web` tool reaches no agent which has not allowlisted it. Its `listen`
  action is also the only thing that takes the tuner lease, and the composer's radio icon
  exists exactly while a session holds it, so the tool is what makes that surface
  reachable at all. Image
  **generation and editing** are jerv's **`generate_image`** / **`edit_image`**
  (`agent/imagemaketools.py`): FLUX.2 [klein] 4B through the SAME render core the Images
  launcher uses (`ImageRenderService`: the co-load budget beside the resident LLM, the
  floor watchdog, the keep-warm timer), so a render that will not fit is a refusal the
  model relays, never an eviction. Both are `web`, side-effecting and `expensive`; every
  call names its `resolution` (tiny 512 … large 1280); the edit's source and up to two
  references resolve through `chat_images.resolve_source` (an image from this chat or an
  attachment, RLS-scoped). They are wired only when ComfyUI is configured
  (`settings.comfyui_url`, which builds the render core), so a box without it drops the
  pair while `analyze_image` stays. The result is a chat image, and **a `canvas` page
  inlines one** (before FIGURE_TOOL_PLAN F2, `render_html` did) wherever the markup says `jbrain-image:<image_id>` (an `<img src>` or a CSS
  `url()`), re-encoded to a bounded JPEG (WebP when it is really translucent), up to four
  a page and a 6 MB request in all: klein
  cannot draw exact text or charts, so jerv paints a background and lays the words over it
  in HTML. The canvas's `html` blocks inline the same refs (`htmltools.inline_image_refs`,
  per block, for that render only; the saved scene keeps the short ref), so a picture can
  sit at any spot and size on a blank sheet; a block whose ref will not resolve is left out
  with a note while the rest of the figure draws. (The earlier pair and its `ImageGenLiveness` hide-when-down probe were removed
  2026-08; this pair is gated at startup, not on liveness.) **Music** is jerv's
  **`generate_music`** (`agent/musicmaketools.py`, `docs/plans/MUSIC_GEN_PLAN.md` M5):
  an ACE-Step 1.5 track, instrumental unless it passes `lyrics` (with a `language`, and
  `model` standard or xl), through the same render core
  (`ImageRenderService.music`, the Music launcher's path and memory rules), `web`,
  side-effecting and `expensive`, on the same ComfyUI gate. The prompt is style tags;
  length, BPM, key, metre and seed are their own arguments. The result is the
  `generated_music` player card and a row in the Music screen's library; the model cannot
  hear it, so it describes what it asked for. **`make_loop`** (same module, gate and grant)
  cuts a seamless loop of whole bars from a track in the chat (`source_music_id`) or from one
  it renders sized for the loop (`prompt`), with the loop toolkit (`music/loop.py`, numpy off
  the event loop): bar-aligned starts past the intro, a level-holding crossfade into what
  followed the last bar, the best seam score kept. The loop is its own FLAC
  `generated_music` row (`loop_bars`, `source_id`); the result tells the model whether the
  join scored clean so it can offer another take when it did not.
  **`generation_models`** (`agent/genmodeltools.py`, same gate and grant, no arguments)
  reports which models those four tools run on: each catalog model's name, installed state,
  steps and the CFG, sampler and planner settings read from its workflow template, plus a
  hand-kept prompting note per model, so jerv researches "FLUX.2 klein" or "ACE-Step 1.5"
  prompting instead of generic advice. It is a tool rather than more description text
  because its result sits at the end of the conversation, where it leaves the cached
  prefix alone.
  **Video** is four `web` tools on the `videorender` sidecar (`docs/plans/HTML_VIDEO_PLAN.md`
  §5, `readtools.OPTIONAL_VIDEO_MAKE_TOOLS`, wired only when `videorender_url` is set):
  **`video_assets`** (`agent/videoassettools.py`) gathers the chat's pictures, clips, track
  and narration into the chat's manifest (a call that speaks lines returns them as the
  `narration_lines` card, one Artifacts tile per recording, `narr:<manifest_id>` to
  `find_artifacts`); **`make_video`** (`agent/videomaketools.py`)
  renders a recipe (`video/recipes.py`: `slideshow`, `title_card`, `lyrics`, `spectrum`,
  `parallax`, `chart_story`) or a draft of the chat through `VideoRenderService`, waits up
  to 240 s reporting frames as a tool step, and returns the `generated_video` card (a
  longer render hands over to the card, which updates and notifies); **`check_video`**
  stores a free-form page (or a recipe's page, or `{find, replace}` edits, each find exactly
  once) as a `video_drafts` row, lints it and takes 3-8 stills, handed to a seeing model
  as pictures on every lint-clean check, with no set count of revisions, drafts or stills
  (the owner left that to jerv, 2026-12-20; `check_video` v20); **`read_video`**
  gives a video's outline, sizes and asset names and a fresh draft of its page, never the
  page. A page comes in only as text, a recipe or the chat's own draft, and assets only as
  the chat's current manifest: none of the tools takes a blob sha from the model.
  Its URL-sourced
  sibling **`analyze_stream`** reads a video **URL** — a live stream or an on-demand
  video — the same way, resolving it with yt-dlp and sampling frames (+ optional audio)
  with ffmpeg; because that URL is model-supplied and off-box, it is a second sanctioned
  outbound leg with its own egress discipline (below), dropped from the registry unless
  **both** ffmpeg and yt-dlp are present (docs/archive/STREAM_ANALYSIS_PLAN.md). A short
  grab (`single` / short `window`) runs in-turn; a whole-video (`full`) or long `window`
  pass is minutes of work, so it **defers** — the tool kicks a background job, the turn
  **ends** behind a live `task_status` card, and the finished analysis auto-resumes into
  the chat (the first adopter of the reusable **deferred tool call** mechanism,
  docs/archive/DEFERRED_TOOL_CALLS_PLAN.md). The resume is a short **system notice** — "the
  analysis you started is ready, in your library at <url>; carry on with the owner's
  request" — **not** the transcript: jerv reads the summary/transcript on demand with
  `external_video(action=read)`, so the resume never pastes a wall of text into the chat. That turn
  is driven by a server notice, not owner input, so it's recorded and rendered **answer-only**
  (no user turn) — the answer stands on its own after the analysis card, never a pseudo-owner
  "guest blurb". The resume fires whenever the card next sees the job `done` — including a
  reopen after it finished off-screen — and a single server-side claim
  (`media_analysis_results.resumed_at`) makes it exactly-once, so a job that completes while
  nothing is watching still resumes and a reload never double-prompts. When no card ever
  mounts to claim it (a headless **Task** run, or a chat never reopened), a server-side
  backstop folds the same notice into the next turn of that session, claiming it so it still
  lands exactly once — so the request is answered from the analysis rather than by re-checking
  the channel. In full mode the transcript comes from the
  **provider's own captions** when the video carries them (`jbrain.captions` fetches +
  parses YouTube's `json3`/`vtt` over the same egress-guarded, size-capped leg) — instant,
  whole-video, and drift-free — falling back to the local whisper pass otherwise; a
  `captions` preference (`auto`/`off`/`only`) lets jerv force a whisper re-run, and the
  card notes which source produced the transcript.

  **Seeing a specific still — the visual-QA tools** (docs/plans/VIDEO_IMAGE_TOOLS_PLAN.md).
  The analyze tools give a text *caption* of a whole clip; three tools let jerv work with a
  single **image** it can re-examine and compare. **`grab_frame`** extracts a still from a
  video (a URL or an attachment) at a `seek` timestamp and persists it as a first-class chat
  image, returning an `image_id` (an optional `question` runs the vision read inline, grab-
  and-look in one hop) — the "screenshot the video at this moment" step, and the fix for a
  question like *"what module is on screen at 2:44?"* that a whole-clip caption can't answer.
  **`fetch_image`** fetches an image **URL** through the same SSRF-guarded fetcher (validating
  the bytes really are an image) and persists it — jerv's only way to *see* a picture on the
  web, since `web_fetch` returns page text and strips images. **`compare_images`** takes a
  **list** of image ids (grabbed frames, fetched web images, attachments) and answers a compare
  prompt with one vision call, always showing the owner a **side-by-side** of exactly what it
  compared — so a visual verdict is never a claim the owner can't check. The intended chain for
  *"is the module in this video the same as the one online?"* is `grab_frame` the moment →
  `fetch_image` the reference photo(s) → `compare_images` their ids; grabbed/fetched stills are
  owner-only `generated_images` rows (a `provenance` stamp keeps them out of the gallery), and
  each tool takes `show: false` to suppress its card when it's only an intermediate step — the
  same suppression `analyze_video`/`analyze_stream` now accept for a mid-reasoning read.
  **`save_file`** (`agent/savetools.py`) keeps a picture or file from the web in the chat's
  Artifacts for the work (photos for a video, a soundtrack, a clip, a PDF), where `fetch_image`
  is for looking. Through the same provenance gate and per-hop SSRF guard (`WebFetcher.
  fetch_file`, capped at the owner's 100 MB upload limit, a cut body refused rather than kept,
  five minutes at most), it files a picture as a `web_fetch` chat image and always shows its
  card, so `video_assets` `pictures` and every image tool take its image_id; any other file
  becomes a chat attachment of that chat, filed exactly as an upload is (the upload
  allowlist, the session's firewall domain, `TurnAttachmentRepo.session_write_context`), its
  type read from its bytes, never from the server's word alone, and shown as the `saved_file`
  card, so `video_assets` `audio` / `clips`, `transcribe`, `watch_video` and `grab_frame` take
  its attachment_id. The shelf and jerv's artifact fold key it `att:<id>` with origin `web`,
  `name_artifact` finds one saved earlier in the same turn, and a turn's plan claims it as its
  work. Given a web page instead of a file, it saves nothing and lists the pictures and media
  files the page shows or links (largest `srcset` candidate, `og:image`, file links by
  extension; `htmltext.page_media`, at most 30) with the page's captions framed as data, since
  `web_fetch` strips images and jerv could otherwise only guess at an image's address.
  A save that didn't happen (a 429, a refused type, a file too big, an unseen address) comes
  back as `ToolOutput(failed=True)` with the brief "nothing saved": its step row reads failed
  instead of ticking "Saved from the web" (owner 2026-12-19, looking in Artifacts for a
  picture Wikimedia had rate-limited), while the model still gets a plain result, so retries
  after a 429 never count toward `max_consecutive_tool_errors`.
  **`image_search`** (`webtools.image_search_tool`, `SearxngClient.search_images`) is where a
  real photo is found: SearXNG's `images` category (Google, Brave and Qwant images, Openverse,
  Flickr, Unsplash, Commons; Bing and DuckDuckGo images are off for the same reasons as their
  web engines) returns each picture's direct `image:` address and its `page:`, folded to one row
  per image and spread round-robin across sites before the limit, so one prolific index can't
  fill the list; `exclude_sites` drops a host by page or file. Before it, jerv's only road to an
  image file was a page that names its own files, in practice Commons alone, and on 2026-12-19 a
  sheepshead photo hunt went from one `upload.wikimedia.org` 429 to the next (owner: "it was
  only searching one website"). The other half of that fix is `agent/host_throttle.py`: the
  first 429 a host gives `fetch_image` or `save_file` in a turn puts it in
  `ToolContext.throttled_hosts`, the result names another site (or `image_search` with that
  site excluded), and later fetches on that host this turn are skipped without a request
  ("skipped · host rate-limiting"). A reminder's turn starts with an empty set. `wait` and
  `reminder` no longer use a Wikimedia retry as their example.

  **`web_fetch` results are remembered across turns.** A jerv chat carries only text
  between turns (a tool result normally dies with its turn-loop), so a follow-up "keep going"
  used to re-fetch the top of a page and lose its paging place — the failure that produced
  repeated, fabricated YouTube-transcript sections. A `web_fetch` (incl. its YouTube caption
  view) now persists its **full** text as a session-scoped **tool artifact** — the heavy text
  content-addressed in the blob store, the row (`app.turn_tool_artifacts`, migration 0151)
  carrying only metadata + a paging cursor, `domain_code`-firewalled exactly like a chat
  attachment (jerv → `general`). Each later turn re-injects a compact **DATA-framed reference
  line** (id + url + how far read) in the volatile suffix — never the text — and the
  `web`-gated **`read_artifact`** tool pages the *cached* text from the remembered cursor, so
  jerv continues a long transcript section-by-section (or re-reads a page) with no network
  re-fetch and no lost place. The store is a generic, opt-in base (`ToolArtifactRepo`); `ocr`
  and `gmail_read` are the next intended clients (`docs/plans/CROSS_TURN_TOOL_RESULTS_PLAN.md`).

  **A chat's artifacts can be named, noted and marked Final or Source**
  (`agent/artifact_labels.py`, owner 2026-12-16: a chat with many renders lost track of which
  was the keeper; 2026-12-17: one keeper star couldn't tell the result from its parts). The
  Artifacts panel folds its shelf from the transcript in the browser, so jerv had no list of a
  chat's artifacts at all and could find an earlier image only by its id in an old tool result.
  `chat_artifacts` folds the same shelf on the server under the panel's own keys (`img:<id>`,
  `music:<id>`, `genvideo:<id>`, `video:<id>`, `crops:<id>:<label>`, `report:…`, `doc:<title>`,
  `att:<id>`), and a **label** (`app.artifact_labels`, migrations 0316 and 0320: name, note,
  role, source link, one row per chat and key, `domain_code`-firewalled like a tool artifact)
  hangs off that key, so the panel and jerv share one label. A label's **role** is `final`
  (the finished piece) or `source` (an approved part a final was built from, its
  `source_for` naming the final's key; a key, not a foreign key, so unmarking a final leaves
  its sources pointing at a plain artifact); no role is a draft. The table checks the role;
  the repo keeps a link only on a source and makes any linked label one. **`name_artifact`**
  sets the fields it is given (an empty string clears one; `role: none` makes a draft; a label
  cleared of everything is deleted; an old `keeper` argument still means final); it takes a
  key, an id or an 8+ character id prefix, for the artifact and for `source_for` alike
  (ambiguity is refused, never guessed; a bare image prefix prefers the image over its crop
  set; a link to itself is refused, and a link to a final not yet marked says so) and also a
  picture, track or video made earlier in the same turn, which is not stored yet. The prompt
  tells jerv to mark a finished piece final and each approved part it was built from a source
  for it, leaving drafts unmarked. **`find_artifacts`** lists the chat's artifacts newest
  first, filtered by words in the name, note or title, by kind, by plan, by role, or to one
  final's sources (`source_for`). A chat with any label gets a DATA-framed **"Named
  artifacts"** block in the volatile suffix (finals, then sources, at most 20); a chat without
  labels gets nothing, so its prompt is unchanged. The owner's side is
  `GET`/`PUT /api/sessions/{id}/artifact-labels` (`role` is `""`, `final` or `source`; a
  link with another role or to itself is refused, and an old PWA's `keeper` still means final).

  **A fetched address must have come from somewhere** (`agent/url_provenance.py`, owner
  decision 2026-10-08). Asked for a file in one of the owner's repos, jerv's first `web_fetch`
  went to a signed Alibaba OSS temp-file link that appeared nowhere in the chat — the local
  model regurgitating a URL shape from training data; it 403'd and cost 12.8 s (challenge
  solver included) before jerv built the right github.com address. So both: the prompt says
  never to type an address from memory (`agent-jerv-v63`), and the tools enforce it. A
  model-supplied URL — `web_fetch` (every path: GET, POST, YouTube, the GitHub reader),
  `fetch_image`, `browse`'s `start_url` — is refused, with no network call, unless its
  **registrable domain** (`browse_gate.registrable_domain`, eTLD+1; `githubusercontent.com`
  folds into github.com, `youtu.be` into youtube.com) has already appeared in the
  conversation: in an owner (or other user-side) message, or in any tool result — search
  hits, fetched pages' final URLs and listed links, `read_artifact`, the GitHub reader's
  links, a sub-agent's report. The model's own prose never counts. There is no always-allowed
  site: github.com opens once any github.com link has appeared. The refusal is a plain result
  ("Refused: this address didn't come from the owner, a search, or a fetched page…",
  brief `refused · unseen address`) that records nothing — no dead-URL memo, no skip-list
  entry, no browse opening — so the same URL goes through once its site turns up. The set
  lives on `ToolContext.seen_sites`, built per run by the agent loop from the conversation it
  was handed (history included) plus `seen_seed`, the stored results and cited URLs of every
  earlier turn (`history_replay.Entry.provenance`, so a compacted turn's sites survive its
  stub; seeded first, so when the bound of 4,096 sites bites, old results fall out and the
  owner's current message stays), and grown by each tool result as it lands — less any
  argument string of the call that names a site (`without_echoes`), because a zero-hit
  `web_search` repeats its query and searching an invented URL would otherwise open it. A
  spawned sub-agent starts from a copy of its parent's set, not from the brief the parent
  model wrote (a brief naming an unseen host does not open it); only a parent with no set
  leaves the child to scan its brief. A plan continuation, whose
  conversation is model-written plan text, seeds from the chat's stored transcript
  (`history_replay.transcript_sites`). Names compare in punycode, so `bücher.de` and
  `xn--bcher-kva.de` match. An IP literal, a dotless host (`localhost`) or a private suffix
  (`nas.local`) counts only from the owner's own words, never a tool result; the fetcher's
  SSRF guard is unchanged and still decides whether a private address is reachable. No site
  is blocked as such — the incident's `aliyuncs.com` is refused only because nothing produced
  it. The GitHub reader's internal fetches (codeload, the API) never pass through the gate.
  Accepted gaps: a tool that transforms the model's text before echoing it (`run_python`
  output) can launder a host in, and a handler driven outside the loop (no set) is ungated.
  `grab_frame`/`analyze_stream`/`external_video` URLs are not gated yet.

  **Paywalled/blocked domains are auto-skipped for 24h.** When `web_fetch` hits a persistent
  hard block on a site (a paywall/subscriber wall, a bot-challenge wall), the **domain** is
  recorded in a global 24h skip list (`app.blocked_domains`, `DomainSkipRepo`): later
  `web_fetch`es of that host short-circuit without a network call, and `web_search` drops its
  hits with a "(N hidden as known-paywalled or inaccessible)" note — never for a 404 (page
  gone) or a transient glitch (`docs/archive/DOMAIN_HEALTH_PLAN.md`).

  **`web_fetch` reads public GitHub repos from a snapshot** (`docs/archive/GITHUB_FETCH_PLAN.md`)
  — no new tool and no new parameters (owner ruling: jerv's tool list stays as it is). A
  `github.com/{o}/{r}` URL, a `/tree/{ref}/{path}`, a `/blob/{ref}/{path}` (with `#L10-L40` or
  `#L10`) or a `raw.githubusercontent.com/{o}/{r}/{ref}/{path}` is answered by
  `jbrain.web.github.GitHubReader` from the repo's tarball, downloaded once through
  `WebFetcher.fetch_bytes` (so every redirect hop passes the SSRF guard) and indexed **in
  memory** straight from the tar stream — only regular files are read (symlinks, hardlinks,
  devices skipped; absolute/`..` names dropped; binaries listed, never decoded), with caps of
  100 MB compressed, 400 MB uncompressed, 50,000 entries, 1 MB per retained file and 64 MB of
  retained text. The repo URL renders an overview (description, languages and line counts by
  extension, a tree outline, the README, recent commits and releases from GitHub's public
  Atom feeds); a tree URL the whole folder with sizes (not link-capped); a blob URL the file
  with line numbers or just the anchored range, its header naming the file's `language:` as a
  code-fence tag when the extension is unambiguous (`github._fence_lang`; none otherwise —
  a wrong tag colors worse than none), which jerv's prompt tells it to fence quoted code
  with (the PWA renders the numbers as a gutter and colors the rest); `find` on a repo/tree URL searches every text
  file (path, line number, line; bounded, true totals reported; `regex`/`extract` make it a
  pattern; run off the event loop with a per-match timeout, 2,000-char lines and a 3 s budget,
  past which it says it stopped early), while `find` on a file keeps the ordinary jump-to-keyword. Each view is windowed and
  presented by the same `window_text` → `_present_result` path as any page, so `offset`,
  `outline`, the citation chip and `read_artifact` behave identically. No `api.github.com` (60
  requests an hour per IP, shared) and no token — private repos read as missing. The default
  branch is resolved without the API: `github.com/{o}/{r}/archive/HEAD.tar.gz`, then codeload
  `HEAD`, `refs/heads/main`, `refs/heads/master`; the commit comes from the tarball's pax
  header and the branch name (display only) from the repo page. A ref with slashes
  (`tree/feature/x/src`) is resolved by trying the splits shortest-first (`feature`, then
  `feature/x`, at most four segments), a codeload 404 moving to the next. Snapshots are cached
  per process by `owner/repo@ref` for 30 minutes (six at most, 192 MB counted as in-memory
  size), every miss for five; concurrent reads of one repo share one download, one snapshot
  is built at a time across repos, and a download has 120 s in all. A raw URL takes the
  ordinary fetch unless its repo is already snapshotted; a listed file the snapshot cannot
  show (binary, over 1 MB) is read raw the ordinary way; a bare `{o}/{r}` with no archive is
  read as a page. A missing/private repo behind a tree/blob URL gets a plain message; any other snapshot failure (over a cap, 403/429, network) falls back to the
  ordinary page fetch with a note — and a GitHub URL never lands `github.com` or codeload on
  the 24h skip list, nor is it short-circuited by it.

  **Research reports stay visible across turns too.** A `save_report`/`news_briefing`
  return is intra-turn like any tool result, so jerv used to lose sight of a finished run and
  deny it happened ("that was only the JSON prompt / it hasn't run yet") even though the report
  was persisted to the library. The report library already persists every run, so it takes the
  *reference* half of the mechanism only (no artifact store): each turn re-injects a compact
  DATA-framed pointer to the reports produced this session (title + id + source count), read
  back with `research_report(action=read)` — so a finished run is never mistaken for an unrun prompt.

  **`analyze_image` also returns the text.** Beyond describing what an image *shows*,
  `analyze_image` now hands back the image's **verbatim text as Markdown** (headings, tables,
  lists preserved) appended after the description — so a screenshot or document comes back with
  both a reading and its exact words in a single call. It does this with a **second vision pass**
  (the `vision.ocr` route + budget, a Markdown transcription prompt), gated by the on-box
  RapidOCR sidecar used purely as a fast CPU **text detector**: RapidOCR runs concurrently with
  the description and, only when it finds text, the verbatim pass runs — so a text-less photo
  never pays for one. With no detector wired the tool stays description-only; a
  configured-but-unreachable detector degrades to running the pass anyway (its prompt self-gates,
  emitting nothing when there is no text).

  **A vision-capable turn sees the image directly — it does not delegate to describe it.** The
  same `supports_vision` gate that keeps an attachment's bytes inline for a vision-capable
  `agent.turn` model (including the omnibox's per-conversation pick) now also **words the
  attachment note**: when the model can see the bytes the note tells it to describe and reason
  about the image itself and reserves `analyze_image` for OCR/verbatim text;
  only a text-only turn (bytes dropped) gets the "pass the id to `analyze_image`
  to look at it" pointer. jerv's persona prompt defers to that per-turn note instead of a blanket
  "you can't see images." This kills the self-contradiction a vision model otherwise showed —
  claiming blindness while describing the image in the `analyze_image` args — and the redundant
  vision round-trip it paid for. And when `analyze_image`/`compare_images` *are* the right call
  on a vision-capable turn (an image the model can't see this turn, e.g. an older attachment
  pulled by id), the read now **reuses the conversation's own model** (`chat_images.vision_read_spec`
  passes the per-conversation pick as the `agent.vision` `spec_override`) instead of the separate
  `agent.vision` route — so it no longer forces a residency **model swap** on this memory-bound
  box (the cold-load that read as a slow analyze_image). A text-only turn still delegates to the
  dedicated vision route, which is the point. Video and audio always route to their tools
  (`analyze_video`/`analyze_stream`/`transcribe`): the pipeline never feeds frames or audio
  inline, so a "video-capable" model's native video support does not apply to the top-level turn.

  **A recent image stays in view, ANCHORED at its own turn in history — no re-attach, no tool
  call, no per-turn re-encode.** Outside jerv (whose history replays its tool results, `../plans/TOOL_RESULT_REPLAY_PLAN.md`) history is otherwise text-only, so a follow-up like
  "re-evaluate the picture" would have no image in context and fall back to `analyze_image`.
  On a vision-capable turn the endpoint re-fetches the persisted bytes of images from
  **every** earlier user turn, with no time or turn window (owner, 2026-12-13): dropping an
  anchored image rewrites everything after it and forces a full re-read of the conversation,
  which a 15-minute window did on nearly every turn of a fast photo chat. The only cap is
  `transcript_store.carry_image_cap` (what fits a quarter of the turn model's context at the
  worst-case 4,096 tokens an image: 64 on a 1M window), cut oldest-first in chunks of a quarter
  of the cap — and inserts each as its own user message DIRECTLY
  AFTER its attaching turn in history, byte-identical every render. The ATTACHING turn
  itself already renders in this shape: its question text is spelled exactly as the client's
  next-turn history entry will spell it (the id-reference suffix is a shared format —
  `attachment_content.decorated_history_text` mirrors the PWA's `historyContent`, a cache
  contract), followed by the anchor message with the bytes, with the volatile remainder
  (PDF/text blocks, hints, a pointer at the question) on the final message — so even the
  FIRST follow-up reuses the image from cache instead of re-encoding it. PDF-page renders
  are not anchored and stay on the volatile final message. A short video jerv's model can
  watch (within the 64k-token inline budget, `../plans/NATIVE_VIDEO_PLAN.md` §5) is anchored
  the same way, earlier clips under their own `inline_video.carry_video_budget` (a quarter of
  the context) cut in chunks like the images, its transcoded clip and note re-read from the attachment row so they are
  byte-identical every render; the client decorates video attachments under the same marker,
  and an unmatched video turn is not carried on the tail. The anchor matters for the
  local KV cache: llama-server matches a media chunk by content hash + position, so an anchored
  image is vision-encoded once and then rides the cached prefix, where the earlier design
  (re-injecting on the volatile tail) re-paid the whole encode every turn — the ~35 s
  "Reading your prompt" the owner watched on 2026-08-23. The attaching turn is found by
  matching its stored text against the client-supplied history; a turn that can't be matched
  falls back to the old tail injection so the image is never silently dropped. Excludes ids
  already attached this turn and honors the per-turn image budget; bounded by
  `transcript_store.carry_image_cap` / `trim_carried`, on the local route an allowance of its own rather than what the turn's own attachments leave (a cloud route keeps the shared 20-image ceiling: Anthropic refuses full-size photos past 20 a request); images only (a re-injected PDF's
  pages would be heavy). A tool *result* cannot carry an image back on the local stack — only a
  user message can (llama.cpp serializes tool messages as text) — so this anchor is the only
  native way to keep seeing a prior image; a `view_image`-style tool is not viable there.

  **`ocr`** (`../plans/RAPIDOCR_PLAN.md`) remains the deterministic, verbatim counterpart: it
  reads the **exact text** out of an attached image or PDF via the on-box RapidOCR sidecar — no
  vision model, no interpretation, no model swap, so it never invents or paraphrases text the way
  a model reading can. jerv prefers it over `analyze_image` when it needs a
  **hallucination-proof** transcription with no description, or the text of a **PDF** (which
  `analyze_image` does not read; a PDF is OCR'd page by page). It reads no KB data and surfaces no
  card — jerv reports the text directly. The same RapidOCR engine also backs the ingest OCR
  cross-validation, the `analyze_image` text-detector gate, and the jcode sandbox's always-on
  `ocr` shell helper (bridged through the api, like `web-search`).

  **`check_ai_image`** and **`check_ai_text`** (is this picture, or this writing, AI-made?)
  are removed with their on-box `aidetect` sidecar (owner 2026-12-16, "not useful enough"):
  a current model's short story scored 1% and a real photo with AI-painted additions 6-7%,
  and old chats keep their steps.

  **Web citations.** jerv cites a web claim with an inline `[^n]` footnote marker
  (the same convention the curator uses for notes), numbered in the order the
  sources appeared across its `web_search` / `web_fetch` calls. Each call surfaces a
  structured **`WebSource`** (the real URL it reached — a search hit's URL or the
  fetched page's final URL — never a string parsed from the model's prose), carried
  on the tool-result event beside the model text. The PWA renders each `[^n]` as a
  tappable **favicon** that opens the page. The favicon is fetched and cached
  **on-box** (`/api/agent/favicon` → `web/favicon.py`, behind the same SSRF guard as
  `web_fetch`, raster-image-only) and served from a same-origin route, so the answer
  triggers **no render-time external load** (invariant #9): the client only ever
  talks to our API, which does the controlled fetch from the source host.

Tool gating layers on top of read-scope: the registry offers a tool only if the
agent's allowlist admits it *and* the session holds its domain. The internet tools
are a new **`web` permission class** that is **opt-in** — never offered to the
default knowledge agent (so `curator` never gains arbitrary web access), only to an
agent that explicitly allowlists it (`jerv`). The allowlist is enforced **at
dispatch**, not just visibility: a tool the agent wasn't granted is refused even if
the model names it (a slip or an injection), so the boundary is structural, not a
prompt suggestion.

**An allowlist is also a prompt, so it must not carry dead entries.** Every name in a
persona's allowlist spends context on that persona's every turn, and the model reads it as
an offer. Two rules follow. (1) *A tool whose every call from this persona would refuse
does not belong in its allowlist.* The case that motivated the rule was the old
`decompose_research`, a task-agent affordance that refused at depth 0 yet sat in `JERV_TOOLS`
purely so the parent⊆child clamp could pass it down. (2) *A tool's prose may only
steer to tools its holders actually hold.* The case that motivated it was the retired chart
pair: `render_bars`' description sent the model to `render_chart` for a time series, so
granting one without the other pointed jerv at a tool it could not call. Where prose
must mention a tool a reader may not hold, it is phrased conditionally ("if it is in your tool
list") rather than as a bare cross-reference.

**The web exception to #9, and why it's bounded.** `jerv`'s `web_search`/`web_fetch`
run **directly**, not as staged egress Proposals — the deliberate, owner-approved
relaxation of "every off-box call is staged" (#9) that makes a chatbot feel like a
chatbot. The bound is the sandbox, not a promise: `jerv` holds no knowledge-base
tools, so there is almost no personal context to ride along into a query or a
fetched URL. The one deliberate exception is the **`current_location`** tool — a
`web`-gated, jerv-only on-box read returning a place name only, never a coordinate,
which jerv's prompt forbids volunteering or putting in a web query/URL; the owner
accepted this narrow location-into-jerv flow when enabling it. The ambient date/time
is non-personal. Search still goes through a **self-hosted SearXNG**
instance (pinned base URL from config, query text only) — local-first like the
on-box geocoder, so a search leaves the box only as far as SearXNG's own upstreams.

**`browse` — a page that must be used** (`../plans/BROWSER_AGENT_PLAN.md` B1). Some pages show
nothing until a visitor makes a choice — a cinema that reads "Please select a location" until a
theater is picked and keeps the pick in browser storage, a tab, a filter, a date picker — and
some are JavaScript shells no fetch tier can render. `browse(goal, start_url)` hands ONE goal
to a sub-agent that drives the `browser` sidecar (Microsoft's playwright-mcp) one action at a
time, through the adapter under the `browse.step` task (which follows agent.turn's model and
runs in a Flash-Next slot of its own, `browse`, so it never evicts jerv's prefix and a research
agent — often the caller — never evicts it mid-run). The design is the Rule of Two:
- **Two loops; the fast one is the default** (`../plans/BROWSER_FAST_LOOP_PLAN.md` L1). The
  fast loop (`agent/prompts/browse_fast.prompt`, thinking off — L0 measured the cap barely
  moving time and budget 0 never worse) offers ONE tool, `act` (`agent/browse_act/act.tool`):
  up to five commands (`click`/`select`/`type` on an element number, `enter`, `goto`, `read`,
  `back`, `done`). The page is the **indexed view** (`agent/browse_index.py`): each actionable
  line led by a per-run number bound to its ref, role and name on that document (a number
  never changes meaning; it acts only while its element is on the latest page; back on a page
  is a new document with new numbers), long text clipped to 200 characters, runs of identical
  controls collapsed (the count line lists their numbers), full text via `read`. Commands run in order through the B1 gate below,
  unchanged; before each command after the first the host settles (0.3 s), looks again, and
  re-finds a re-rendered target by role + name on the same document only — the batch stops on
  a refusal, a missing or changed target, a browser error, or a move to a new address (a click that opens a new tab switches to it
  only when its address passes `check_url`, else closes it), and the
  model reads back each command's line, the commands not run, and the page. A run that starts
  on a page that is not a location picker, and names every place or item the goal names,
  first tries the no-thinking extraction on it and ends
  there if the host verifies it. `done` must be a turn's first command; its value is the
  answer, which the host checks against the page as it is then — verified, that one call was
  the whole end of the run (no `finish` decision, no extraction prefill); otherwise the
  extraction reads the page's full text and its answer is kept (the model's own unverified
  answer only when the extraction finds nothing; `done` with `NOT FOUND: why` is a give-up).
  The owner switches to the B1 loop with Settings → **Browser agent → Classic** (the
  `browse_loop` setting, read per run); the debug `/browse` route takes `loop` per run.
- **Fetch first, enforced by the tools** (`agent/browse_gate.py`, owner decision 2026-10-05).
  `browse(goal, start_url)` is refused with a tool error unless, earlier in the SAME turn,
  `web_fetch` of some page of the same registrable domain (eTLD+1; `www.`/subdomains match;
  after a redirect, the site it ended on) came back `gated`, as a JS shell, thin (whole page
  under the fetcher's 200-character bar), or failed on a hard block (bot wall, challenge,
  paywall, or a host on the 24h skip list). Only `start_url` is checked; later navigation is
  the browse policy's. web_fetch records that verdict from its own result flags on `ToolContext.browser_needed` (per turn);
  the model has no override. Trade-off accepted: a page that fetches fine but hides its data
  behind a click is refused. The debug `/browse` route is not gated. **One browse per site
  per turn:** once a run on a registrable domain came back (any outcome; recorded on
  `ToolContext.browsed` under the start site; a run that errored is not recorded), another on it is refused before
  anything runs, and jerv answers from what it returned. jerv's prompt (`agent-jerv-v58`) says
  to `web_search` for the place's or item's own page first and `web_fetch` it.
- **The sub-agent sees the goal and web pages and nothing else** — its own prompt
  (`agent/prompts/browse.prompt`), no notes, wiki, memory, owner domain or credentials, and an
  `--isolated` in-memory browser profile per run.
- **The host decides what runs** (`agent/browse_policy.py`). The model picks from eleven actions
  (`agent/browse_actions/*.tool`), mapped onto eight playwright-mcp tools plus the snapshot;
  `evaluate`, run-code, file upload, form fill and cookies are unreachable whatever a page says.
  A ref must be on the page as it is NOW (never a selector) — the host keeps that whole page,
  whatever the model was shown of it; navigation is public http(s) only;
  typing and selecting go only into search, filter, location and date fields and never carry a
  value shaped like an email or a long number; buttons that buy, book, sign in, send or submit
  are refused (links always pass). This is B1's interim rule; B2's risk gate replaces it.
- **Budgets and verification.** 20 steps, 240 s and 12 pages by default; the same action is
  refused on its third try and ends the run on its fourth; six actions that leave the page
  unchanged end it. The model only navigates: `finish` says "this page answers it" (with an
  optional note of where). The host then reads the answer off that page in ONE extraction call
  (`agent/prompts/browse_extract.prompt` — the goal and the page's quarantined text, no tools,
  reasoning effort none, 700 tokens, the same task and slot) and checks it itself
  (`browse_policy.facts_on_page`): each line's times, numbers and capitalized words are looked
  up as whole tokens in the page's full text, and the answer is verified only when every
  time and price is found, ≥80% of the rest are, and every line is backed (a bare one- or
  two-digit number is never evidence but must itself be on the page, so an invented one sinks
  its line; a line of small numbers that are all there is skipped) — otherwise it goes to jerv marked UNVERIFIED. The
  extraction is a fresh prompt and runs after the browser session, with the last 30 s of the
  wall reserved for it (no step starts inside them), so a finish at the deadline is read. Never a retry; a
  "NOT FOUND" reply or a failed call ends the run as `not_found` with the page text. A run
  stopped by a budget, a loop, a silent model or the reserve with 10 s still left tries the same extraction
  on its last page and keeps the answer only if it checks out. One run at a time; dialogs and
  file choosers are dismissed by the host.
- **Cheaper steps.** The sub-agent's prompt only grows at its end: step N+1's messages are
  step N's, unchanged, plus the action and what it left — so on the hybrid Flash-Next the
  checkpoint llama-server keeps at the end of every prompt covers the reuse, and a step
  prefills only its tail. (B1's first cut shrank each older page to a one-line note, which
  moved the divergence back to the previous page and re-prefilled it every step: measured at
  ~2.2k of 4.6k–8.7k prompt tokens cached.) Growth is kept small: a page the model already saw
  comes back as what changed (`browse_policy.page_delta`; a navigation sends the new page
  whole), a refusal re-sends nothing, and the view is pruned to a 16k-character cap with
  far-off text dropped before controls and the text beside them. Past ~96k characters the run
  starts one fresh, compacted prompt (one full prefill) rather than edit history. The debug
  `/browse` trace reports each step's `prompt_tokens` / `cached_tokens`. `browse.step` sits in
  the low reasoning bucket (owner-tunable on the Flash-Next reasoning card; on a cloud chat
  model it sends `reasoning_effort=low` too, by design) with its thinking capped per request at
  320 tokens (the prompt's `config: sampling: reasoning_budget`, sent to llama-server as
  `reasoning_budget_tokens`, which forces the end of thinking at the cap; never sent to a cloud
  model), and once two steps or 60 s remain the
  newest page carries a note to finish now. The extraction hands back the raw facts, one per
  line, with no prose (capped at 4,000 characters — a whole day at a multiplex; an over-long `done` is cut at a line, never refused): jerv writes them up.
- **Quarantined result.** jerv receives fenced plain text (links, images, markup, addresses
  and control characters stripped), the answer last on one line between
  `<<<BROWSE ANSWER BEGIN/END>>>` markers so it cannot forge the host's lines, and citation
  chips built from the URLs the host loaded (only ones that cannot carry a line break), never
  from the model's text. jerv's prompt treats it as quoted data. A run that stops on a budget,
  a loop or a silent model (not a give-up or an error) instead ends with its final page's text
  — the same quarantine, capped at 6,000 characters, labeled UNVERIFIED, on one line
  between `<<<BROWSE PAGE TEXT BEGIN/END>>>` markers — so jerv can answer from the page the
  browser reached rather than fetch it again.
- **The network is the fence**, not the tool flags: the browser sits only on the
  `internal: true` `browser` network, whose one way out is the Squid `egress` proxy, which
  refuses every non-public address and compose service (`SERVICES.md`). Accepted for now: the
  api shares that network, so a compromised Chromium could reach `api:8000` directly; B2
  removes the hop.
`web_fetch` hands off to it: a first page that reads as a location/store picker comes back
flagged `gated` (the 221-character Epic template had cleared the 200-character recovery bar as a
"success"), says so, and — for a turn that holds `browse` — suggests it, as an unrendered JS
shell now does too. It also appends the page's **embedded structured data** to its first
window (`web/structured.py`): schema.org JSON-LD, microdata and framework hydration state
(`__NEXT_DATA__` page props, the Nuxt payload, `__APOLLO_STATE__` and other assigned JSON
state, and a Gatsby page's same-origin `page-data.json` fetched through the SSRF guard),
flattened to `path: value` lines, cleaned of invisible characters, capped at 6,000 characters,
kept across a JS-shell recovery (deep nesting or any parse error is skipped, never failing
the fetch; keys, types and names are reduced to one visible token), and fenced between `<<<EMBEDDED DATA BEGIN/END>>>` as quoted
page data — often the very fact a browser would have clicked to.
The tool is absent from the registry when `JBRAIN_BROWSER_MCP_URL` is empty.
`POST /api/debug/browse` runs the same agent with its full step trace (`../runbooks/DEBUG_ACCESS.md`).

**The owner sees what the browser did: the `browse_trace` step view** (`agent/browse_trace.py`,
PWA `views/browseTrace.tsx`; binding mock `../mocks/browse-trace/a-timeline.html`, owner pick
2026-10-06). The handler returns, beside the unchanged `render_for_caller` text jerv reads, a
`ToolOutput.view` that is a `STEP_VIEWS` member like `code_run`: it renders inside the
expanded "Browsed a site" step, persists on the transcript step (`view`), and replays on
reopen. Both loops fill it. Each run now keeps a `BrowseTurn` per model turn (its reasoning,
the raw call, and the page view the model chose from, full or changes-only, with its title,
size and line count, and the commands the host did not run), and each `BrowseStep` keeps
the page title, the element it acted on (role and name), whether a batch re-found it after
its ref went stale, and the settle before it. The view groups the steps into one rung per
turn, plus the host's own opening rung (with why the run needed a browser at all, from
`browse_gate`) and a closing rung with the answer, the host's fact check and whether the
separate extraction ran (its time and tokens). The plain-language lines ("Clicked “Showtimes”")
are written by the host from the action and the element, never by the model. Everything a page
or the model shaped (titles, element names, excerpts, notes, reasoning, the call, the answer)
passes `browse_policy.quarantine` and a per-field cap before it is stored, and the PWA renders it
as plain text only. The whole payload is capped too (`MAX_VIEW_CHARS`): past it the oldest
turns lose their page excerpts, then their reasoning and calls, then their command detail, and
the view says it was trimmed. None of it enters jerv's context.

**`news` with a `query` (the `news_search` tool before T1) — the current-events twin of `web_search`.** It hits the SAME on-box
SearXNG but with `categories=news` + a `time_range` recency window (day/week/month/year),
so it returns dated article leads from the news engines (Google/Bing News, …) — each with
the article's publish date the general category lacks — instead of the almanac/calendar
pages a date-stuffed general query pulls. It's the right tool for a news brief: recency is a
first-class arg (search by topic, `since` handles the date), and it drops onto the
freely-fetchable outlets a walled major (Reuters/WSJ/Bloomberg — which block even the solver)
can't serve. It shares the 24h domain-skip filter. jerv and its `research` / `review` children
hold it, so any fan can use it; the leads it returns are
still `web_fetch`-then-verify like any search hit. The news engines are enabled in
`deploy/searxng/settings.yml`. A window that comes back empty is retried unwindowed and the
hits are held to the window by their own publish dates (undated ones dropped; the tool says
so): SearXNG skips every engine without `time_range_support` under a window — Google News,
the deployment's dependable news engine, among them — so "AI news, last day" once came back
empty while the only windowed engines left (Reuters, Brave News) were erroring and throttled.

**`science_search` — the scholarly twin.** Same on-box SearXNG with `categories=science`, so
it returns paper leads (title, **authors**, publish date, URL, abstract snippet) from the
scholarly indexes (arXiv, PubMed, Semantic/Google Scholar, Crossref) — the primary-literature
lane research had lacked. Same discipline as the others: rides the domain-skip filter, leads are `web_fetch`-then-verify (arXiv/PubMed pages are open, often a
free PDF), and it's `web`-gated on jerv and its `research` / `review` children (same set as
news_search). Its engines are enabled in the same
SearXNG settings file.

**`web_search` also surfaces SearXNG's zero-click extras.** The general search now reads two
response fields it used to discard — a Wikidata/Wikipedia **infobox** (a knowledge panel) and
**instant answers** (definitions, unit/currency conversions, calculations). When present they
lead the reply above the (still-unverified) result leads, as a direct answer the model can use
without a `web_fetch` — framed to verify anything load-bearing, since they're third-party data.
`web_search` also takes an optional `since` recency window (the same `time_range` filter news
uses), for a general query that wants recent results without forcing the news category —
**and a window that comes back empty is retried once WITHOUT it**, with the widened result
labeled so the model knows what it is reading. A window is far more destructive than it
looks: SearXNG skips every engine lacking `time_range_support` outright (on this deployment
that drops **wikipedia**, the infobox source, so the knowledge panel goes with it; Bing, the
other one, is now off altogether), and the survivors filter on when a page was **published**, which blanks
any query about an evergreen page. Measured live on 2026-09-01: nine `since="day"` searches
for local cinema showtimes returned zero results each while the same query with no window
returned ten — the agent spent the whole turn rewording a query whose wording was never the
problem. The tool description now says `since` filters the publish date and not the subject,
and an empty reply names the windows already tried.

**Per-engine health is logged, not reconstructed.** Every SearXNG JSON response carries an
`unresponsive_engines` list — the engines that failed THAT query, with a reason — which the
client used to discard. It is now logged as `web.search_engines_down` (read it with
`scripts/debug-connect.sh logs api`), carrying the engine list, the category and the
`time_range`, but deliberately **not the query text**: which engines are blocked is
independent of what was asked. Without it, "which engines are down" means tailing the searxng
CONTAINER log and correlating error lines against search volume by hand — how the 2026-09-01
investigation had to proceed, and it read Brave as dead when Brave was answering 29 of 31
searches. The distinction that log cannot make is the one that matters: an engine failing on
**every** query is blocked (DuckDuckGo — its engine raises `SearxEngineCaptchaException(
suspended_time=0)`, and SearXNG's fallback is `if suspended_time is None`, so the 0 stands and
the engine is never benched), while one failing twice inside a burst is merely rate-limited and
back within minutes. Note SearXNG has **no** escalation on consecutive failures to lean on:
`SuspendedStatus.continuous_errors` is incremented and reset but never read, and the suspension
is a flat per-error-type constant. Escalating a repeat offender is therefore ours to build if
the logged data shows it is worth it — and the data is the point of logging it first.

**SearXNG answers first; Brave, then Tavily, back it up; a crippled search is said out loud.**
(Order changed 2026-10-04, `../plans/BROWSER_AGENT_PLAN.md` B3; Tavily had been first since
2026-10-03.) The 2026-10-03 Titusville cinema turn is why there is a backstop at all:
DuckDuckGo, Brave, Qwant, Startpage and Mojeek were all CAPTCHA'd, 429'd or 403'd from the box's
residential IP, so Bing alone answered — and ranked Epic Games, getepic.com and epic.org above
"Epic Theatres Titusville" on twenty rewordings in a row, while the failures lived only in the
searxng container log. A general `web_search` (`SearxngClient.search`) now asks the on-box
SearXNG first, because it is free; when SearXNG **errors**, comes back **thin** (fewer than
`THIN_RESULT_HITS` = 3 hits, or the caller's own smaller limit) or **degraded** (below), it asks
**`BraveSearch`** (Brave's Search API — its own index, from Brave's IP), then
**`TavilySearch`** (Tavily's hosted Search API, on the **same live toggle + key as the Tavily
fetch tier**, so its panel governs both), and the first tier with hits answers; `source` says
which (`searxng` / `brave` / `tavily`), and SearXNG's infobox / instant answers ride along. When
every tier that was tried failed, SearXNG's thin result is returned with `hosted_failure` naming
each reason; when SearXNG errored and no tier answered, its error is raised. Each tier keeps its
own one-hour cache, so a research fan's repeat costs neither SearXNG's upstreams nor a metered
query. News and science stay on SearXNG's category engines.

**Brave is metered, so it is budgeted per calendar month.** The owner sets the key, an on/off
toggle and a **monthly query budget** (default 900, leaving headroom under the ~1,000-query free
monthly credit; 1–100,000, no "unlimited") in the PWA's **Brave Search** Settings panel
(`api/brave_settings.py`, `OwnerDep` on every route; the stored key wins over the
`JBRAIN_BRAVE_API_KEY` fallback and is never returned). Each request is counted BEFORE it is sent
in owner-only `app.settings` (`brave_usage`, `{"month": "YYYY-MM", "count": N}`, UTC) under an
in-process lock (`BraveUsage.reserve` — one API process owns web search), so concurrent searches
cannot overspend; another month's record reads as zero, which is the rollover. At the budget
Brave is skipped silently until the month turns. **The count resets on the 1st (UTC), but Brave's
free credit may reset on the account's billing date instead**, so the two windows can straddle —
which is why the budget should stay under the free credit (the 900 default leaves that margin).
Brave's failures map to what they mean next: 401/403, a bare 422, or any `*TOKEN_INVALID*` /
`SUBSCRIPTION_TOKEN*` code = the key is rejected (verified live 2026-10-04: a bad token is a 422
`SUBSCRIPTION_TOKEN_INVALID`; skipped until a different key is saved); a 429 `RATE_LIMITED` (or
with no readable code) = rate-limited, this query only; 402 or any other 429 code = the plan's
credit is spent (skipped for the month); anything else = that query failed. Only the status and
Brave's error `code` are logged. Key and credit failures are stored as `brave_last_error` and
shown in the panel until the next success or a newly saved key, and the panel's status reflects
what the process has learned (`blocked`: `key_rejected` / `credit_spent`). With hosted tiers
behind it, SearXNG gets `SEARXNG_CHAIN_TIMEOUT_S` (8 s) rather than 15 s, so a hung instance
doesn't stall every search; if it errors and every tier fails, the raised error names each
tier's reason. The panel's **Test key** spends
one real, counted query (`POST /api/settings/brave/test`) and says so.

On SearXNG's own results `SearchResult` carries `engines_down` / `engines_answered` (the latter
off each row's `engines` list) and is **`degraded`** when engines failed and at most one
answered; a degraded result is **not cached**, sends the search on to the hosted tiers, and — if
none of them answers — the agent is told: `SEARCH DEGRADED: … rephrasing will not fix it`, naming
the failed engines, and, when the hosted tiers failed, why (`the box's own engines came back thin
and the hosted search tiers failed — …`). DuckDuckGo is **disabled** in
`deploy/searxng/settings.yml`: it CAPTCHAs every query from this IP and is never benched
(`suspended_time=0`).

**`web_search` exposes Tavily's controls (tool v5; v6 rewords only the search note), per Tavily's own best-practice guide.**
`sites` / `exclude_sites` (Tavily `include_domains` / `exclude_domains`, up to 10 bare domains,
normalized from whatever URL the model writes), `exact` (`exact_match`: only pages containing
the query's double-quoted phrase — the fix for a proper name buried under look-alikes, which is
what "Epic Theatres" vs Epic Games was), and `depth` (`basic`, 1 credit, the default; `advanced`,
2 credits, sent with `chunks_per_source: 3` so a niche or local query gets each page's most
relevant passages). Every Tavily search also asks for `include_published_date` (free), shown on
each lead. The tool prose teaches the economics — every search spends a monthly allowance, so
two misses mean change approach (`exact`, `sites`, `depth`, or fetch a page you can name), not
wording. On SearXNG and Brave the site filters become `site:` / `-site:` operators, Brave maps
the recency window to `freshness` (`pd`/`pw`/`pm`/`py`), and the rest is ignored. The site
filters are then enforced on the hits themselves (see below), since an engine can ignore them. Deliberately NOT used: `include_answer` (an LLM-written summary the agent would
be tempted to cite as fact), `include_raw_content` (search-then-`web_fetch` is the read path),
and `auto_parameters` (2 credits a call to pick settings the agent now chooses itself).

**A site filter is a promise, not a request.** `SearchOptions.keep` drops every hit whose
host is not one of `sites` (a subdomain counts) or is one of `exclude_sites`, on the SearXNG
answer and on each hosted tier's, before the thin check, so a filter that leaves SearXNG short
asks Brave and Tavily as any thin answer does. Measured 2026-12-14: a brown pelican search
limited to four bird sites came back led by brown.edu and three news stories about Brown
University, and two unfiltered pelican searches carried the same five off-topic rows. The
cause was SearXNG's **Bing** engine, which from the box's IP searches only the query's first
word ("brown"; "pelican brown lifespan" returns Pelican cases and coolers) and drops `site:`.
Its rows blended with Startpage's and Mojeek's on-topic ones, so the answer looked healthy and
never fell through. Bing is now `disabled: true` in `deploy/searxng/settings.yml`; SearXNG's
own fix (upstream PR #6671, in the pinned image) does not hold from a US address.

**A spent Tavily allowance is a state the owner sees, not a log line.** The box runs on Tavily's
free plan, so the credits can run out mid-month. `jbrain.web.tavily_health.TavilyHealth`, shared
by the search and fetch legs, maps Tavily's statuses to a state — **432/433 `quota`** (plan
credits / pay-as-you-go cap), **429 `rate_limited`**, **401/403 `key_rejected`**; any other
error changes nothing — and on a CHANGE of state (a) stores it in owner-only `app.settings`
(`tavily_health`), which `GET /api/settings/tavily` returns as `health` / `health_since` /
`health_detail` and the Settings panel shows ("Out of credits", with the reason and since when),
and (b) announces it once on the owner's devices through the notify bus (`kind: tavily_health`),
plus once more when it recovers. A rate limit is recorded but never announced. A quota failure
stops both legs calling Tavily for an hour (a rate limit for a minute) so each search does not
pay a doomed round trip; a rejected key is not cooled, because the next call after the owner
fixes it in Settings should try it.
The same SearXNG also backs the **jcode sandbox's `web-search` / `web-fetch`
helpers**, bridged through the api (the sandbox is on the fenced `jcode_fenced` network and can't
reach searxng directly) and gated per session by the owner's opt-in — the identical
no-owner-data bound applies, since the sandbox holds none
(`docs/plans/JCODE_GROK_INTERNET_PLAN.md`).
A short in-process **repeat-search cache** (TTL, LRU-bounded, non-empty results only)
sits in front of it so a fan's identical re-queries across children and runs
don't re-hit those upstreams — the volume that gets the box's IP rate-limited (429/403). A
completed **research report** (`save_report`, `news_briefing`) is persisted to a small **report library**
(`app.research_reports`, the `external`-domain sibling of the video corpus) so a follow-up
turn can recall its full text — jerv `list`/`search`/`read`/`show`/`remove`s reports the same
way it does library videos, since chat history otherwise keeps only jerv's summary of a run.
`web_fetch` is the one genuinely outbound leg, size-capped, with an **SSRF guard** —
it resolves the host and refuses any non-public target — the rule is `is_global` (so
CGNAT 100.64/10 too) plus NAT64, IPv4-compatible, site-local, 6to4 and Teredo, with an
IPv4-mapped address judged by its v4 half (`web/netguard.py`) — and re-checks every redirect
hop, so a model-supplied URL can't read the box's own internal services or the cloud
metadata endpoint. The check is not the guarantee on its own: every direct client (the
fetcher, favicons, captions, Moltbook) connects through a pinned transport that resolves
again, refuses the connection if any answer is non-public, and dials the address it
validated (TLS SNI and Host keep the name), so a name that rebinds between check and
connect never lands on a private address. It defaults to a GET but also takes **`method="POST"`**
(with `body` + `content_type`, JSON or form-encoded) to call a JSON/search API endpoint
the GET path can't reach — the same SSRF host/redirect guard, a capped request body, no
reader/solver escalation and no YouTube path (a bare API call); a JSON reply comes back
pretty-printed and windows like a page. Extraction is **on-box**: it presents as an ordinary
browser (so a bot-wall is far less likely to 403 it), runs the page through
**trafilatura** for clean main-content markdown (the dependency-free `htmltext` pass is
the fallback, and supplies the title + navigation links), and reads a linked **PDF**'s
text layer (PyMuPDF) rather than refusing it. The point is to make the on-box fetch good
enough that the model stops smuggling blocked URLs through a third-party reader like
`r.jina.ai`. For the residual case it can't handle alone — a hard bot-wall, or a
JS-rendered shell with no served content — there is a **reader fallback**
(`JBRAIN_READER_URL`): a pinned reader endpoint that web_fetch retries through. It ships
as part of the stock compose stack (an on-box, r.jina.ai-compatible renderer, like the
self-hosted SearXNG), so the default points at the on-box instance and it is on for a
stock deploy. Because Settings runs with `env_ignore_empty`, setting
`JBRAIN_READER_URL` empty does *not* disable it — an empty value is treated as absent
and falls back to the on-box `reader_url` default; to turn the fallback off, stop the
`reader` service or point `JBRAIN_READER_URL` at a non-serving endpoint. It is the sanctioned,
owner-controlled version of what the model was doing on its own — only the public target
URL travels off-box, and through an endpoint the owner pins (never one the model builds).
The reader (and the solver below) render untrusted pages and follow redirects after only the
first URL was checked, so they are fenced by the network rather than by that check: both sit
only on the gateway-less `fetchers` network, whose one way out is the Squid `egress` proxy
that refuses every private address and compose service.
The api's own call to the reader does not follow redirects either: the reader is unguarded and
the api sits on the internal networks, so a 3xx it returns is treated as a reader miss and the
ladder moves on, rather than letting a hostile page steer the api at an internal service.
So a `JBRAIN_READER_URL` that redirects (an `http://` hosted reader bouncing to `https://`)
now always misses, logged as `web.reader_redirect_refused`: give it the final `https://` URL.
A bot-wall the reader can't defeat renders a **challenge interstitial** (Cloudflare "Just a
moment…" / "Update Browser Required", DataDome, etc.) and returns it as a clean 200; that
junk is detected by content (`_is_challenge_page`) and treated as a blocked fetch — a
recoverable tool error the model sees, never ingested as page text or cited as a source —
rather than laundered into a fake citation. For the residual hard case there is a third tier,
a **challenge solver** (`JBRAIN_SOLVER_URL`, the stock `byparr` service —
docs/plans/CHALLENGE_SOLVER_PLAN.md): a stealth browser (Byparr) behind a FlareSolverr-shape
`/v1` API that `fetch` escalates to when the reader can't recover the page itself — it renders
a **challenge interstitial**, or only a **thin shell** (fewer than `_MIN_RECOVERED_CHARS` of
text, e.g. a bot-walled origin the reader got a 429 from and rendered as bare title) — clearing
the JS/managed wall and returning the solved HTML. A thin reader result no longer short-circuits
this tier; the richest recovery across the tiers wins. It is part of the stock stack and
DEFAULT-ON (like the reader) — a stealth browser is heavier, but a solve only runs when a
fetch actually hits a wall the reader couldn't clear, so an idle box pays nothing. Like the
reader it is owner-pinned with only the public target URL leaving the box; a solve that is
still challenged stays a blocked fetch, so it never launders junk either. A short **solver-first
domain list** (`JBRAIN_SOLVER_FIRST_DOMAINS`, default `reuters.com`/`wsj.com`/`bloomberg.com`)
routes a known hard-wall origin STRAIGHT to the solver, skipping the direct+reader legs that
only 401/429 on it; a solver miss still falls back to the normal path, so a byparr outage
degrades rather than hard-fails. This is deliberately a routing default, not prompt steering —
the model needn't remember which outlets block us. The egress-Proposal connectors (below)
remain the rule for every *other* agent and every off-box call that could carry owner data.

**`analyze_stream` is the second direct outbound leg, bounded the same way.** Like
`web_fetch` it runs directly (not a staged egress Proposal), and it is jerv-only — no
knowledge-base tool, so no owner context rides into the URL. The URL is model-supplied,
so the leg carries the same SSRF discipline: **yt-dlp resolves** the page URL to a
direct media URL under a constrained profile (`noplaylist`, `skip_download`, a
height-capped format, socket timeout, no cookies, and a JS runtime — the `deno` wheel
plus the `yt-dlp-ejs` solver scripts — for YouTube's player challenge; without one yt-dlp
falls back to a degraded client whose media URLs googlevideo answers 403, which failed every
analysis from 2026-09-26 until it landed. yt-dlp runs deno with no permissions, and the
solver ships in the wheel, so nothing is fetched to run it), the input URL **and** the resolved
media host are run through the shared `guard_public_host` guard (a private/loopback/
link-local/reserved target is refused), and **ffmpeg reads that media URL with a
protocol whitelist** (`https,http,tls,tcp,crypto,hls` — no `file:`/`pipe:`/`concat:`/
`data:`, so a crafted manifest can't turn ffmpeg into a local-file read) plus per-read
and wall-clock timeouts and a bounded window (`-ss`/`-t`, never a whole-file download).
The **residual**: ffmpeg fetches an HLS manifest's *segment* URLs itself, so only the
top media host passes the guard — the segment-host case is bounded rather than closed
(the resolved segments are same-CDN, no fetched-response bytes reach the model — only
decoded pixels of *valid* video do, and an internal endpoint returning non-video simply
fails the decode), with a validating proxy / manifest-host allowlist left as the future
hardening. Everything the frames/audio produce is jerv chat output — no fact is minted,
no episodic memory is written.

**The stream card's YouTube embed — a bounded, owner-approved exception to #9's
"output triggers no external load".** The analyze_stream card normally shows the
sampled frame stills inline (server-built thumbnail data URIs — no fetch). For a
**YouTube** source it additionally embeds the YouTube player so the owner can watch,
with the filmstrip + transcript **synced to playback**. This is a deliberate,
owner-approved relaxation of #9 (the same spirit as jerv's direct web access), and it
is bounded so it opens no exfiltration channel: the embedded video **id is
server-derived** from the yt-dlp resolve (never model-authored, so injected content
can't point the embed anywhere), the player loads from the **cookieless
`youtube-nocookie.com`** host, and the app loads **no YouTube JS into its own origin** —
the iframe is browser origin-isolated and the card talks to it **only via
`postMessage`** (a `listening`/`seekTo`/`currentTime` bridge), so YouTube's frame cannot
read the app and no third-party script runs in our context. Non-YouTube streams keep the
still-only card. The embed is a `video_analysis` **view** field (`youtube_id`), data not
model markup, like every other view.

### External connectors (the egress chokepoint)

Some tasks genuinely need outside reference data — what a medication is, what a
condition means, resolving a GPS fix to an address. JBrain2 allows this through **one
egress chokepoint**, the same way every LLM call goes through the adapter and every
file through storage: a `connectors` abstraction. **No tool ever makes a raw HTTP
request** (this is a fourth chokepoint in the spirit of CLAUDE.md's three).

A **connector** is a named, owner-configured upstream with a **pinned base URL**
(config, never model-supplied), a **typed request schema**, a response parser, a
**cache policy**, a rate limit, a `domain` tag, and a consent requirement. The
connector builds the request from **typed params only** — the model fills declared
slots, never a URL, never free-form passthrough — and an **egress guard** rejects
anything beyond the declared shape, so the conversation context (and the owner data
in it) cannot be stuffed into a query string. Calls run **server-side** (api/worker),
never at render; results return as **data wrapped in the data/instruction boundary**
(#1), are **cached** in Postgres (reference data is near-static), and every call is
**logged** (connector, input hash, domain, principal). Connectors are the `external`
permission class, gated by the **Proposal primitive**: an off-box call **stages an
`egress` Proposal whose preview is the exact outbound payload** — the owner approves
*what leaves the box* before it leaves, never an intent string, so the human is the
final egress guard. The agent proposes the lookup; the call runs only on approval.
An **on-box** read that egresses nothing (the offline city geocoder,
`jbrain.citygeocode`) runs as a normal scoped tool — logged, not proposed. The owner
may grant a **standing
approval** per connector to skip per-use prompts (a deliberate widening, like the
read-scope dial) and may disable any connector outright.

The starter connectors:

| Tool | Upstream (recommended) | Typed input | Returns | Domain |
|---|---|---|---|---|
| `lookup_medication` | NLM **RxNorm/RxNav** (+ openFDA/DailyMed) — free, no-auth | `{name}` or `{rxcui}` | ingredients, dose forms, interactions, label highlights | health |
| `lookup_condition` | NLM **MedlinePlus Connect** / Clinical Tables (ICD-10/SNOMED/MeSH) | `{name}` or `{code:{system,value}}` | overview, typical management, source link | health |
| `geocode_reverse` | **on-box, offline** (bundled GeoNames cities) | `{lat,lon}` | nearest city/region/country | location |

**Geocoding is local-first by design.** A GPS fix or home address sent to an
external geocoder leaks the owner's location to a third party — exactly what the
location firewall exists to prevent. So reverse geocoding runs **entirely on-box and
offline** against the bundled GeoNames cities (`jbrain.citygeocode`) — a nearest-city
lookup with no resident service, no index, and **no egress** (it replaced the earlier
opt-in Photon container). It resolves to a **city/region/country**, not a street; an
external reverse-geocoder is only an explicit, consented fallback for a specific
street address (the staged `geocode_external` connector, or jerv's direct
owner-configured lookup). There is no on-box forward (address→coordinate) geocoder.
This is consistent with dossier G's no-external-map-**tile** rule — we still render no
basemaps; geocoding only *names* a coordinate locally, which is what lets a
`place_card` show a resolved place as text.

Medical/medicine lookups are **reference enrichment, not authority**: results are
data the agent may cite to the owner with source attribution, never minted as facts
— a looked-up interaction the owner wants to keep re-enters as an agent-authored note
through a Proposal (#7).

## Memory model

Two tiers, **distinct jobs, no overlap.** *Long-term memory* is the existing
knowledge graph (facts/entities/wiki in Postgres+pgvector) — the durable, cited,
RLS-scoped store of **what is true about the owner's life**. *Working memory* is a
small set of agent-authored Markdown blocks — the durable store of **how the agent
behaves and what it is currently doing**. The RAG DB never holds behavioral
preferences; the MD blocks never hold world-facts.

**Agent memory is metacognitive, not factual.** It holds self-knowledge
(interaction preferences, learned retrieval strategies, task state) and
**pointers** (entity/fact/note IDs) back into the cited graph — never copies of
graph content. When the agent needs a world-fact it retrieves it live and cites
it, every time.

| Memory type | Lives in | Written by | Cited? | Autonomy |
|---|---|---|---|---|
| **Working / core identity** (persona, owner preferences, behavioral rules) | `agent_memory` rows rendered as MD; small always-loaded index | Owner (policy) + owner-confirmed `remember` | No | **Owner-confirmed only** (non-neg. 3) |
| **Working / task scratchpad** (current multi-step state, plan, IDs) | `agent_memory` row, task-scoped | Agent | No | Auto; archived on task completion |
| **Standing instructions** (how to handle a note: "keep recipes whole") | `owner_prefs`, one owner-only row, one rule per line | Owner, via `prefs_write`'s staged Proposal | No | **Owner-confirmed only**; one numbered rule per approval |
| **Semantic (self)** — behavioral learnings | `agent_memory` topic blocks, lazy-loaded | Owner-confirmed; seeded by owner corrections | No | **Owner-confirmed only** |
| **Episodic** — conversation/task traces, tool logs | `agent_episodes` rows + segregated-namespace embeddings; pointers to fact/entity IDs | Agent (auto-append) | No | Auto-write; fail-closed domain scope; nightly decay |
| **Semantic (world)** — facts about the owner's life | **NOT agent memory** — `facts`/`entities`, cited to chunks | Extraction pipeline, from **notes** | **Yes** | Pipeline + review inbox |
| **Prose knowledge** — articles | **NOT agent memory** — the wiki | Machine-only wiki builder | Yes (citation FKs) | Auto build; split/merge gated |

**MD files are rows, not paths.** There is no `MEMORY.md` on a disk the agent
opens by path (non-negotiable #2). The "files" are a presentation format over an
`agent_memory` table / storage-backed blobs (`block_kind`, `domain_id`, `body_md`,
`revision`, append-only history). The agent reads/writes them via tools on an
RLS-scoped session. The **loading discipline ports exactly** from the
curated-MD/lazy-topic pattern: a small always-loaded index, lazy topic blocks,
and **ACE-style delta edits (ADD/UPDATE/REMOVE on individual bullets), never full
rewrites** — full regeneration rots accumulated self-knowledge (brevity bias /
context collapse).

**`owner_prefs` — the note persona's standing instructions** (`docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md`
D15/D17). One owner-only row (`app.owner_prefs`, migration 0195) holding a single
capped document of the owner's own rules for handling notes, injected into every note
conversation's **system prompt** ahead of the note and framed as the owner's
instructions, explicitly distinct from the note's DATA frame. It borrows the
archivist's cross-session-memory shape for the READ half and deliberately rejects it
for the WRITE half: `archivist_memory_write` is a bare full-replace upsert, safe only
because that persona is `permission: web` and reads no untrusted text, while this
document lives in a conversation whose turn 0 may be third-party text (plan risk 1).
So `prefs_write` (a) **stages a Proposal** and cannot write — the only writer is the
trusted leaf executor on the owner's approval — and (b) is a **delta**: one call moves
one numbered rule (add / replace / remove), and no full-rewrite verb exists, so no
single approval can wipe the standing orders. It is fired only on the owner's explicit
request; it is in `toolregistry.NEVER_DEFAULT` and in no profile's allowlist. A rule is
one LINE, numbered at render time, so an edit cannot renumber its neighbors; the
document is capped at 50 rules / 8k characters (well under the archivist's 20k, because
this one is paid for on **every** note turn), and every cap is checked on an in-memory
rule list before any write is opened — including at enact, where a refusal is a skipped
leaf rather than a raise that would roll back its siblings.

**Retrieval reuses the existing RRF hybrid search** (dense + FTS), in a
**segregated memory namespace** (a discriminator column the query filters on, and
an RLS-eligible column): agent queries can search memory + corpus together
**for the owner's full-scope session only**, but wiki builds and fact-citation
retrieval search **only** the knowledge corpus — so an episodic trace can never be
matched as a citable fact. A citation is a foreign key to a `fact`/`chunk` row;
agent-memory rows are not in those tables, so citing one is a **foreign-key
impossibility**, not a policy someone might forget. For memory namespaces, extend
RRF with **recency** (decay on `last_accessed_at`) and **importance**
(heuristic-first: owner-corrected? tool error? owner-confirmed "remember"? — an
LLM poignancy score is a deferred option). Importance from *content* is untrusted
and capped; only owner-confirmed signals raise priority.

### The bright line (the reconciliation with notes-as-sole-truth)

> **Agent memory may remember how the agent thinks and behaves. It may NOT
> remember what is true about the owner's life as an independent, citable
> assertion.** Test: *if the statement would belong in the wiki, it may not live
> in agent memory.*

- ✅ "Jeff prefers I give the raw lab number first." (behavioral)
- ❌ "Jeff's cholesterol is 210." (world-fact → a `measurement` fact from a note)
- Disambiguation memory decomposes into **(behavioral rule) + (entity-ID
  pointer)**, never entity content: store "when ambiguous, prefer Jeff's main
  office" + the entity ID, never "the office is 123 Main St."

The **one sanctioned promotion path** from agent inference to ground truth is an
**agent-authored note** through normal ingestion (provenance-flagged, normal
weight, source-attributed). `provenance` lives on the **`notes`** row, not on
`agent_memory`. JBrain2 already has the two summarizers the literature reinvents —
the fact extractor and the wiki builder; the agent does not get a third, un-cited
one for world-knowledge.

### Domain classification (an owned component)

"Inherit `domain_id` from the session scope" is **undefined for the owner**, whose
sessions carry *all* scopes — the most common case. So a small **write-time
memory-domain classifier** (owned by the memory layer) is required, and it is
**fail-closed**:

- **Episodic rows:** domain = the **most-restrictive** scope whose data the turn's
  tools actually read (RLS made the reads observable). If a turn touched `health`,
  the whole episode is `health`-scoped — never split into a `general` row by a
  classifier (non-negotiable #4).
- **Behavioral rows:** owner-confirmed only; default **into** the most-sensitive
  domain touched (ANALYSIS.md's asymmetric rule — misclassifying *into* sensitive
  is cheap; *out of* it is a leak); `general` only if provably generic; ambiguous
  consequential writes → review inbox.

Every new memory table ships the mandated RLS isolation test, including one
proving a single-scope session cannot read a multi-scope episode. **Note deletion
cascades** to episodic memory (delete/redact, not just pointer-repair), with a
test asserting no orphaned content survives.

## Reflexion (Loop 1), and the memory door

The agent's one durable-improvement primitive is **Reflexion (Loop 1)** — ephemeral
self-critique, gated by **blast radius × reversibility** at the cheapest rung: it
writes nothing, so it cannot drift. Alongside it, ordinary **memory growth** stays
inside the bright line (below): behavioral memory changes only on owner
confirmation, episodic traces auto-append within a fail-closed scope, and any
durable world-knowledge re-enters through the **notes door**, never as a privileged
agent write.

| Loop | Trigger | Autonomy boundary | Degradation guard |
|---|---|---|---|
| **1. Reflexion / self-critique** | Task profile flags a turn "critique-worthy" (citation-bearing, mutating, sensitive-domain, **or computed**) | **Auto.** Fully ephemeral; never persists | Mostly **deterministic** verifiers (do cited facts exist and are in-scope? do claims ground in retrieved chunks? does a mutation validate against schema? **does every number in the answer trace to a tool result, a call's arguments, or something Jeff said?**); LLM critic is a tiebreaker only (judges are noisy). Retry only if the verifier score **strictly improves**; hard cap (N=2) → runaway impossible |

The **computed** arm is the one that had to be added rather than tuned. A turn that works
out a number surfaces no source, resolves no entity and stages no mutation, so every other
arm read false AND `_finish` returned early on the empty grounding corpus — the turn was
never verified at all. That is how a figure tracing to nothing reached the owner one line
under a correct `calculate` result. A turn is recognized as computing by its `code_run`
view, the same signal the PWA's `ƒn` marker resolves against, so the trigger cannot drift
out of step with the tool roster. The same view numbers the `[=n]` markers: on a turn with
`ToolContext.cite_computations` set — only `/chat`'s owner-facing root turn of a persona
whose prompt defines the marker (`agents.CITES_COMPUTATIONS`: curator, jerv, archivist;
never a spawned child, a task run or jmolt) — `_dispatch` counts each SUCCESSFUL
computation (`is_computation`: a `code_run` view whose `ok` is not false), appends "Cite a
figure from this result as [=N]" to the MODEL-facing result only (`_Dispatched.cite_note`;
the step summary, the persisted transcript and the number verifier's evidence keep the
tool's own text), and stamps `computation_index` on the persisted view, which the PWA
resolves the marker by. `verify_computed_numbers` accepts a ROUNDING of a source
number (321.3849285 stated as "321" is the same number said plainly) but never a SCALING:
deriving 0.0321 m² from 321.38 cm² is arithmetic the model did itself, which is precisely
the step that failed. Scored, never a veto — a false positive costs one retry, never a
worse answer.

**Memory / knowledge growth** is not a self-improvement loop but the ordinary
memory discipline: a chat that reveals a durable behavioral preference writes only
on **owner-confirmed `remember`** (non-neg. 3); episodic traces **auto-append**
(fail-closed scope, nightly decay); and **durable world-knowledge re-enters as a
note**, governed by the existing fact-conflict / supersession / review-inbox flow —
the agent is a **source, never an editor** of citable knowledge (agent notes get
normal weight, a distinct inbox item, a rate limit, a subject check).

*The design once added three further self-improvement loops here — **Loop 2**
(skill/playbook learning), **Loop 3** (durable-knowledge + predicate-canon
promotion), and **Loop 4** (prompt/tool self-edit) — each behind an eval/promotion
gate. **Those loops and the gate were removed.** Only Loop 1 above shipped and
remains.*

**Loop 1 in the live turn (shipped, Phase 5 Track R).** Reflexion is wired into
the only production turn — `AgentLoop.run_stream` (the `/chat` SSE path). The turn
loop tracks the answer it streamed, the sources its tools surfaced, and whether a
mutation was staged, then classifies the turn with a pure `critique_worthy(...)`
trigger (surfaced sources OR a staged/declared mutation OR a sensitive scope —
health|finance|location; greetings and general-scope chit-chat are never verified).
Two modes:

- **(b) verify-and-annotate — the default.** The answer streams normally; after
  the terminal `done`, the **pure** verifiers run over the streamed text + the
  surfaced source snippets and, if they flag something, the loop emits a tail
  `VerdictEvent` (a new `ChatEvent`; `/chat` forwards it as SSE, the PWA shows an
  "unverified claims" note). The event's `kind` names the check: `arithmetic` (bare
  numbers that traced to no tool result, argument or owner message) or `grounding`
  (answer sentences the surfaced notes/entities did not support). Both are
  **knowledge-base agents only**: a persona with `reads_knowledge_base` false has no notes
  for a claim to be missing from, and the owner ruled its surface shows no ⚠ at all, so
  neither tail runs there and the PWA drops any verdict on a KB-blind surface. **No retry, zero extra model calls** — verify-and-
  annotate adds nothing to the per-turn cost. A non-critique turn skips it
  entirely and its stream is byte-for-byte unchanged.
- **(a) buffer-then-retry — opt-in, off by default** behind the
  `reflexion_buffer_retry` settings gate. When on and the turn is critique-worthy,
  the turn is produced non-streaming, the verifiers run, and `reflect`
  (strict-improvement adoption, hard cap N=2) may re-produce before the kept
  attempt's events stream — trading the live token stream for a spinner until
  verification clears.

Crucially, reflexion in the live turn is bound by the **ordinary per-turn cost
guardrail** (`Guardrails.max_cost_tokens`) — a live interactive turn must never be
starved by a background job. It writes **nothing durable** (Loop 1 is ephemeral):
the verdict is forwarded to the phone but never persisted to the transcript, so
there is no table, no migration, and no RLS surface.

**No runaway.** Loop 1 changes nothing durable — it can only improve a single live
answer, capped at N=2 retries, and persists no state, so there is no promotion to
compound and no drift to accumulate. Durable world-knowledge can still enter, but
only through the **notes door** under the existing fact-conflict / supersession /
review-inbox flow, and **untrusted-origin content never triggers a background
job**.

## Staging & approval (the Proposal primitive)

Several gated paths above (agent-correction, knowledge-proposal, wiki-restructure,
egress) are the same shape: **the agent wants an effect it is not privileged to
cause directly, so it stages the effect and the owner enacts it.** Promote that
shape to one first-class primitive instead of re-inventing it per feature.

**A `Proposal` is the unit of staged work, and it is a tree.** It captures: `kind`
(correction / knowledge / wiki-restructure / egress), a
**tree of staged operations** in enactable form (structured intents the relevant
machine executor will run — never prose for a human to copy), a **rendered preview
of the effect** at every node (the diff, the new revision, the article-tree change
— what the owner actually judges), full **provenance** (the conversation, notes,
attachments, or intake that prompted it, by ID), the **requesting principal and
domain scope**, and a **per-node `status`** (`staged → approved → enacted | rejected
| expired`). Every Proposal surfaces as a distinct, typed **review-inbox** item; the
inbox is the one approval surface, presented as the **Proposals page** (reached by a
left-swipe from the Full Brain composer — DESIGN.md).

**The tree is approvable in whole or in part.** Operations are organized
hierarchically — a root intent ("restructure the health wiki"), grouping nodes (one
per affected article or cluster), and atomic leaf operations — so the owner can
**approve the whole tree, a subtree, or a single leaf** in one gesture. Selection
cascades by containment (approve a node → its descendants are approved unless
individually overridden; reject a node → its subtree is rejected), and each node's
own preview and status let the owner judge effects at whatever granularity they
want. **Partial approval is dependency-safe and fail-closed:** operations declare
prerequisites (you cannot retitle an article a merge will dissolve), the executor
enacts a leaf **only when every prerequisite it depends on is also approved**, and
an approved op whose prerequisite was rejected is **held, never enacted** — so no
partial selection can leave the wiki inconsistent. Unapproved nodes simply never
run, and the privilege model is unchanged: each approved leaf is still one bounded,
owner-authorized operation.

**The privilege model, stated plainly: stage-and-approve is bounded capability
delegation, never standing privilege escalation.** The agent's own authority never
changes. Approving a Proposal authorizes **one specific staged operation, once**,
executed by the trusted machine executor under the owner's authority — it grants no
new tool, scope, or standing right, and the next equivalent action requires its own
Proposal and its own approval. The escalation is real but per-operation,
owner-initiated at the moment of approval, fully attributed, and reversible
(everything an executor produces is a versioned revision or a supersedable fact).
**No sequence of approvals can accrete into a higher resting privilege.**

**The red team's A3 is the threat this section answers**, because staging is *the*
sanctioned write lever and therefore the one worth attacking (injection-to-approval,
approval fatigue). Binding rules:

- **Untrusted-origin content can surface an analysis but can never *auto-stage* a
  Proposal** (non-negotiable #10). A restructure or correction prompted by
  note/attachment/intake content is staged only inside an owner turn, carries that
  source's attribution visibly, and gets **normal (not elevated) weight** (#7).
- **The preview is the control against fatigue:** the owner approves a *shown
  effect*, not an intent string. A Proposal without a faithful preview cannot be
  approved.
- **Proposal rationale is data, not instruction** (#1) — text the agent wrote into
  a Proposal cannot redirect the executor.
- **Proposals are rate-limited and subject-checked**; a flood is an attack signal,
  and a Proposal whose subject differs from its conversation's subject is flagged
  cross-subject (a leak signal).
- **Domain scope rides the Proposal** (#4/#8): it enacts at the scope of the content
  it touched, by the triggering principal's authority — a non-owner principal cannot
  stage wiki or behavior Proposals at all.

### Acting on a Proposal inline — decide, correct, enact, and the outcome loop

The owner acts on a staged Proposal **in the conversation** (the inline approval
surface, `docs/mocks/inline-approvals/d-one-tree.html`; build plan
`docs/archive/INLINE_APPROVALS_PLAN.md`). Since 2026-12-14 this is the only place a chat's
proposal is acted on: the PWA's Proposals side panel was retired for the chat's Artifacts
panel (DESIGN.md "Full Brain lateral shortcuts"), every kind a chat stages but `intake-link`
renders inline, and that one's *Review proposal* chip opens its tree in a sheet over the
chat. The staging engine, its tables and `/api/proposals/{id}` routes are unchanged;
`GET /api/proposals` (the open-proposal list) has no PWA reader now. Three owner moves,
all owner-only RLS and confined to a **still-staged** proposal:

- **Approve / decline (with a reason).** A decline may carry a free-text `reason` recorded
  on the declined node (`proposal_nodes.decision_note`, migration 0130) — owner-eyes
  feedback that rides the node's existing domain-narrowed RLS and is folded into the
  outcome the assistant sees. It is not a graph fact.
- **Correct in place.** The owner may edit a `add_note` / `manage_appointment` leaf's
  proposed **body** before approving (`patch_node_body`); the firewall fields
  (subject/domain) are untouched, so an edit refines the text, never re-targets it. An
  edited leaf enacts as the **owner's** correction — `provenance='human'`,
  `source_ref='proposal:{id}#edited'` (the #7 human-correction channel, honest attribution
  and normal human weight), whereas an un-edited approval stays `provenance='agent'`.
- **The enact→agent outcome loop.** On enact the server authors a truthful summary of
  what actually ran — approved, corrected (which), declined (with reason), held — **from
  DB state, never model text** (`enact_outcome_summary`). The PWA sends it back into the
  same chat as a **data-framed turn** (`ChatRequest.proposal_outcome`, framed on the
  conversation channel like the presence/now blocks — data, not instruction, #1), so the
  assistant learns the result and follows up without re-staging anything declined. This
  closes the feedback loop the old side panel never had.

### Wiki analysis & restructuring

The marquee use of the Proposal primitive. On request ("clean up my health wiki")
or on a schedule, the agent **analyzes** the wiki — coverage gaps, stale or
thin-cited clusters, over-merged articles hiding two topics, under-split sprawl,
drifted titles — and **stages a restructuring plan as one Proposal tree**: grouped
by affected article or cluster, with split / merge / retitle / recluster /
rewrite-trigger **operations** as dependency-ordered leaves, each with its own
effect preview — so the owner can accept the whole cleanup, just the cardiology
subtree, or a single merge, and the builder enacts only the approved, prerequisite-
satisfied leaves.

**The agent proposes operations; the machine wiki builder enacts them as new
revisions — the agent never writes article prose.** This keeps non-negotiable #7
intact: the wiki stays machine-written, the human approves *what the machine does*,
and humans still correct *content* only via correction notes. It reuses rather than
replaces existing machinery — split/merge already gate through the review inbox and
the nightly builder already does triage rewrites; the agent's plan is the same
operations, owner-requested and batched into one Proposal instead of emerging
one-at-a-time from the nightly delta. Approval enacts the plan through the builder
under owner authority; each resulting revision is versioned and revertable.

## Mapping to existing machinery

Almost nothing new is required. The measure of fit: the assistant *composes*
JBrain2's existing parts.

| Need | Reuses | Net-new |
|---|---|---|
| Agent jobs as scheduled, audited processes | Workflow engine (`events`→`triggers`→`pipelines`→`runs`) | A few pipeline defs + nightly triggers |
| Human gating | Review inbox ("one queue for everything needing judgment") | The unified **Proposal** primitive + typed items: agent-correction, knowledge-proposal, wiki-restructure |
| Behavior versioning / rollback / audit | `.prompt`/`.tool` files + YAML `version` + CI version-bump guard + git | Reuse verbatim |
| Durable knowledge respecting the wiki contract | Notes→facts→wiki spine + correction loop + supersession + per-domain gating | `notes.provenance` flag |
| Memory retrieval | pgvector + RRF hybrid search | `agent_memory`, `agent_episodes` tables |
| Domain firewalls across all of it | RLS domain scoping + mandated isolation tests; subjects/principals/domains | The domain classifier; RLS tests per new table; the **session read-scope selector** + per-tool permission class + session action policy |
| Cheap-vs-strong routing | LLM-adapter task profiles | A couple of profiles + `.prompt` files |
| Tests | Adapter fake + testcontainers + coverage gates | Tests-with-code as usual |

**Net new:** two tables (`agent_memory`, `agent_episodes`, each `domain_id` + RLS
test), the `notes.provenance` flag, the `.tool` sidecar convention + registry, the
write-time domain classifier, and a handful of `.prompt`/pipeline defs and
review-inbox item types. **Goal: zero new runtime dependencies** — validate any new
tooling against the existing stack first, and update `scripts/dev-setup.sh` in the
same PR as any new dep, tool, or setup step (non-negotiable #8).

## Phasing

The agent **shipped in Phase 4** (✅); some kept capabilities lean on later
machinery (`runs`/scheduler = Phase 5, wiki/correction-note loop = Phase 6).
Stage accordingly — **do not describe a Phase-6 world as Phase 4**.

- **Phase 4 ✅ (shipped, on the Phase 1–3 substrate — review inbox +
  facts/supersession exist):** the thin agent loop + `.tool` registry + the small tool set + phone
  chat streaming; **Reflexion (Loop 1)** (ephemeral, needs nothing durable);
  **Tier-A memory** — `agent_memory`/`agent_episodes` with owner-confirmed
  behavioral writes, auto fail-closed episodic writes, the domain classifier, and
  the RLS tables/tests; agent-authored **notes** producing reviewable facts
  (the note→fact path is Phase 3; the wiki-citation half lands with the wiki). The
  **Proposal / stage-and-approve primitive** is introduced here as the unified shape
  for the review-inbox item types (agent-correction, knowledge-proposal).
- **Phase 5 (workflow engine):** agent runs become `runs` rows; **Reflexion
  (Loop 1)** is wired into the live `/chat` turn (Track R). *(This phase once also
  stood up an eval/promotion harness to gate the later self-improvement loops; that
  harness and those loops were removed — the note-analysis calibration evals
  (`docs/archive/CALIBRATION_LOOP.md`) remain as a CI quality guard only, never a promotion
  gate.)*
- **Phase 6 (wiki):** the **wiki analysis & restructuring** capability and its
  `wiki-restructure` Proposal flow build here on the wiki + review-inbox machinery.
- **Phase 7 (outer ring):** intake-link and device-key principals get the
  default-deny capture-only tool allowlist; confused-deputy scoping
  (non-negotiable #8) is enforced as those principals come online.

## Open questions for the implementation plan

The sequenced, codebase-grounded build-out — PRs, the new-table data model, and
resolutions to the questions below — lives in `docs/archive/ASSISTANT_PLAN.md`.

- The combined ER model (the two memory tables + namespace discriminator + episode→fact
  pointer table + `notes.provenance`) drawn explicitly with FKs.
- One mechanism or two for session compaction (mid-conversation) vs nightly
  episodic decay — both touch `agent_episodes`.

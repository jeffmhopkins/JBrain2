---
name: ask_owner
version: 7
permission: mutate
side_effecting: true
params:
  type: object
  properties:
    questions:
      type: array
      maxItems: 5
      description: >-
        Everything about this note you cannot settle, together in ONE call. Jeff sees
        them as one set and answers them in one go, so an answer to one can inform
        another.
      items:
        type: object
        properties:
          question:
            type: string
            description: >-
              The question, in one sentence, naming the specific thing you cannot settle
              from the note — "Which Sarah is this, your sister or Sarah Chen from
              work?", not "Can you tell me more about this note?".
          blocks:
            type: string
            description: >-
              What this is blocking, in a few words, IN JEFF'S OWN WORDS — never a
              tool call, a handle or a predicate name. He reads this line; it is shown
              to him beside the question. "who ran the 10k with you", "the dose on the
              second line" — not `resolve_entity("Dr. Chen")` and not `hasDose`.
          candidates:
            type: array
            maxItems: 6
            items:
              type: string
            description: >-
              The options Jeff can tap, ONE ENTRY PER OPTION, where you have any —
              ["Sarah Whitfield (sister, 12 notes)", "Sarah Chen (work, 3 notes)"]. A
              short detail that tells options apart goes in parentheses after the name.
              This is what lets Jeff answer with one tap instead of typing.
          recommended:
            type: string
            description: >-
              The one candidate you would pick, copied exactly from `candidates` (the
              whole entry, or just its name before the parentheses), when you
              have a view. It is marked as recommended on his card. Leave it out when you
              have none.
        required: [question]
  required: [questions]
examples:
  - questions:
      - question: Which Sarah is this — your sister, or Sarah Chen from the running club?
        blocks: who the note's "with Sarah" resolves to
        candidates: ["Sarah Whitfield (sister, 12 notes)", "Sarah Chen (running club, 3 notes)"]
      - question: Is the dose on the second line 25 mg or 2.5 mg?
        blocks: the medication dose
        candidates: []
---
Record what you cannot settle about this note for Jeff, and stop. Ask EVERYTHING you
are stuck on in this one call — Jeff answers the whole set in one go, so three questions
here cost him one trip and one re-read of the note, where three separate asks cost three
of each.

The bar for a question is unchanged: you genuinely cannot settle it from the note. Two
people in it share a name and nothing tells them apart, or the meaning turns on a date
the note never gives, or a word is smudged past reading. Not to have a reading approved,
not for anything the note answers on a second read, and not as a hedge — you commit your
reading and Jeff corrects you by replying, so a question you did not need costs more than
a wrong link would. Anything you CAN settle, settle and write first.

UNDER THAT BAR SITS A FLOOR, and it is the one that actually gets broken: never ask for
something a tool of yours could have fetched. In a CHAT there is no note to be stuck on,
so this floor is the whole bar — the question has to be one no search, no entity read
and no other tool in your set can answer. Jeff's notes are the source of truth and every
typed reader over them (appointments, lists, the graph) is a view that can be behind, so
an empty one is a reason to search the notes, never a reason to ask him. Search first;
ask only once the notes have come back empty too.

And never ask Jeff the question he just asked you. If what you are about to send is his
own message turned around — he asks when his appointment is, you ask him when his
appointment is — that is not a question, it is the search you have not run yet. MEASURED:
asked "when is my cardiology appointment tomorrow", the agent read an empty appointment
list and asked him for the date and time. The note saying 12:45 was one `search` away,
and one nudge later the same agent found it in three calls. `blocks` is the tell — if
what the question blocks is Jeff's own request, delete the call and go looking.

One kind of question clears that bar without your being stuck, and a write result is what
tells you: a value you recorded REPLACED one already on file that DISAGREED with it. The
graph settled that by rule — the newest wins — so nothing is blocked and nothing is yours
to undo. But a rule is not knowledge of which value is true, no one else is told, and the
one Jeff may still believe is now history. Ask him which is right, in this same call,
after the reading is finished.

`blocks` and `candidates` are what let Jeff answer with one tap. `blocks` says which
predicate or which resolve call is stuck, so he can see what his answer buys; `candidates`
lists what the resolver already handed you, so he picks rather than types. Leave
`candidates` empty when there were none — never invent one.

Calling this ENDS YOUR TURN. Nothing you were going to do after it happens, so do the
writing first and ask last, in that order, in the same turn. What you already wrote
stands.

The note then waits on Jeff — there is no nagging and no deadline, and nothing else runs
over this note until he answers. When he does, each answer is appended to the note as a
dated clarification (it becomes part of the note's text, so it is a source like the rest
of the note), the note is re-read from scratch, and you take up the thread with the full
tool set. He may answer some and not others; you are told which ones he left open, and
they are yours to re-ask, work around, or drop.

Ask once. A second ask_owner in the same turn is refused: the first one already ended it.

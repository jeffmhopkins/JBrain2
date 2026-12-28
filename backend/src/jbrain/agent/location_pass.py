"""Whether a Jerv turn may read the owner's own location history (agent/locationtools.py).

The owner, 2026-12-27: "I think I'm about ready to have jerv have access to my location data.
But it'll be the same way that we have a toggle that we turn on, or an approval for the chat, for
once or for the entire chat". So the health statistics gate (agent/health_pass.py) is copied:
the chat's Location switch, off by default; off, a turn the owner reads on a screen gets a card
(Just once, All chat) and ends, and a turn with nobody to tap it is told the switch is off.

Brain chats keep reading location by their `location` scope and never see this: it is only for
a persona that names these tools on its closed allowlist past its empty read scopes (Jerv). It
covers the owner's OWN device, and their own linked Tile trackers (`where_are_my_tiles`), alone:
Jerv never resolves another person or device, and never
gets the household tools (where_is, device_status, home_status) or the one that stages a note
(save_place). Jerv has the internet, so what these return (stop names, addresses, times) can
reach a web search once allowed; the coordinate guard (agent/position_gate.py) still holds.
"""

from __future__ import annotations

from dataclasses import dataclass

# The location reads Jerv may hold behind the switch. `toolregistry` admits these to an
# allowlist that names them whatever its scopes, so a Jerv chat (no domains) is offered them.
LOCATION_TOOLS = frozenset(
    {
        "where_was_i",
        "location_history",
        "location_query",
        "time_at_place",
        "find_when_at",
        "nearby_now",
        "where_are_my_tiles",
    }
)
ASK_VIEW = "location_access_ask"

# The place names a widened Jerv read may show: no health or finance fence (a clinic, a bank)
# turns up in its answer, the way a Brain chat without those domains sees none either.
NAME_SCOPES = ("general", "location")

# How a stay inside a fence of a domain these scopes hide is told: never by its name, and never
# by the map's shop beside it either.
PRIVATE_PLACE = "a private place"

ASKED = (
    "Not read yet: location is off in this chat, so the owner is being asked (Just once or All"
    " chat). Your turn ends here; say nothing more."
)
OFF = (
    "Not read: the owner's location history is off for this chat, and they can't be asked here."
    " Say so in a sentence: they can turn on Location in this chat's settings, or ask in a chat"
    " on their phone."
)
OFF_TASK = (
    "Not read: this task isn't allowed the owner's location history. Say the task can't read it"
    " until the owner turns on My location history in the task's Without asking."
)
OWNER_ONLY = (
    "Refused: in this chat you may read only the owner's own location, never another person's"
    ' or device\'s. Leave `subject` out (or "me") for the owner.'
)


@dataclass(frozen=True)
class LocationPass:
    """`allowed`: the chat's switch is on, or this turn claimed a Just once. `can_ask`: an owner
    reads this turn on a screen, where the card can be tapped. `task`: a task run, allowed only
    by its own My location history switch (tasks/allowances.py), with nobody to ask."""

    allowed: bool
    can_ask: bool = False
    task: bool = False

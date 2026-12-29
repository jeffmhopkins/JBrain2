"""Settings shared by every helper container run from the supervisor's own image."""

from __future__ import annotations

# A helper run from the supervisor's own image inherits that image's labels, and compose
# stamps the project and service onto every image it builds, and its HEALTHCHECK. Left
# alone, Ops lists the helper as a second "supervisor" stuck "starting", and a Restart
# meant for the supervisor could land on it. Blank labels override the inherited ones.
SELF_IMAGE_HELPER_LABELS = {
    "com.docker.compose.project": "",
    "com.docker.compose.service": "",
}
SELF_IMAGE_HELPER_HEALTHCHECK = {"test": ["NONE"]}

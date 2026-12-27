"""Container entrypoint: wire real settings and a real docker client."""

import docker

from supervisor.app import create_app
from supervisor.ble_scan import BleScans
from supervisor.coder import CoderProbes
from supervisor.coder_desktop import DesktopProbeDocker, DesktopProbes
from supervisor.coder_docker import CoderDockerOps
from supervisor.coder_reencode import CoderReencoder, ReencodeDockerOps
from supervisor.coder_session import CoderSessions
from supervisor.coder_smoke import CoderSmokes
from supervisor.config import Settings
from supervisor.disk_cleanup import DiskCleanup
from supervisor.disk_usage import DiskUsage
from supervisor.gateway import ComposeDockerGateway

# SUPERVISOR_TOKEN comes from the environment at runtime (see Settings on an empty one).
settings = Settings()  # pyright: ignore[reportCallIssue]
client = docker.from_env()
gateway = ComposeDockerGateway(client, settings.compose_project, settings.project_dir)
disk = DiskUsage(gateway, settings.compose_project, settings.project_dir)
cleanup = DiskCleanup(
    gateway,
    settings.compose_project,
    settings.project_dir,
    on_applied=disk.invalidate,
)
coder_ops = CoderDockerOps(client, settings.compose_project)
smokes = CoderSmokes(coder_ops)
# The same host check, create lock and session listing as the smoke and sessions.
desktop = DesktopProbes(
    DesktopProbeDocker(client), host=coder_ops, create_lock=smokes.create_lock
)
app = create_app(
    settings,
    gateway,
    disk=disk,
    cleanup=cleanup,
    coder=CoderProbes(gateway),
    smokes=smokes,
    # One create lock for both: subnet and address picks must never race. One mode
    # table too: every gateway start pushes the lists from what the api last sent.
    # A running desktop probe's memory counts against a session create's budget.
    sessions=CoderSessions(
        coder_ops,
        smokes.create_lock,
        modes=smokes.modes,
        reserved_gb=desktop.reserved_gb,
    ),
    desktop=desktop,
    reencoder=CoderReencoder(ReencodeDockerOps(client)),
    ble=BleScans(client),
)

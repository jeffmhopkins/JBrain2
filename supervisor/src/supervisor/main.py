"""Container entrypoint: wire real settings and a real docker client."""

import docker

from supervisor.app import create_app
from supervisor.coder import CoderProbes
from supervisor.coder_docker import CoderDockerOps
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
app = create_app(
    settings,
    gateway,
    disk=disk,
    cleanup=cleanup,
    coder=CoderProbes(gateway),
    smokes=CoderSmokes(CoderDockerOps(client, settings.compose_project)),
)

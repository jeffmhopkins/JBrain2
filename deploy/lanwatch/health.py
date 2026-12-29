"""The lanwatch container's healthcheck: GET /healthz on the address server.py listens on.

A file, not a `python -c` line, so a failure can SAY why. Docker keeps what a probe
prints in the container's health log, which Ops → Services shows beside "unhealthy"; the
one-liner this replaced exited 1 with nothing, and the owner saw only an empty log.
Proxy variables are ignored: the probe is a local call, never one for a proxy.
"""

from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request

import server


def main() -> int:
    # Docker runs the probe as the image's user, root holding the server's start-up
    # capabilities: it needs none of them to make one local call.
    server.drop_privileges()
    address = server.bridge_address()
    if address is None:
        print("no docker0 address: the server has nowhere to listen")
        return 1
    url = f"http://{address}:{os.environ.get('LANWATCH_PORT', '19192')}/healthz"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=3) as resp:
            if resp.status == 200:
                # Healthy either way; the health log says when the listener is deaf, and
                # that a restart of the container brings it back.
                if b'"deaf"' in resp.read(200):
                    print("up, but the listener is deaf: restart lanwatch from Ops → Services")
                return 0
            print(f"{url} answered {resp.status}")
    except urllib.error.HTTPError as exc:
        # Whatever answered, its body says why (a proxy or another listener on the port).
        print(f"{url} answered {exc.code}: {exc.read()[:200].decode(errors='replace')}")
    except Exception as exc:  # noqa: BLE001 - the reason is the whole point of this file
        print(f"{url}: {exc!r}")
    return 1


if __name__ == "__main__":
    sys.exit(main())

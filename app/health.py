"""Container probes for the API Unix socket and successful worker loop activity."""

import http.client
from pathlib import Path
import socket
import sys
import time


class UnixConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect("/run/dora/api.sock")


def _heartbeat(service):
    return Path(f"/tmp/dora-{service}.heartbeat")


def mark_healthy(service):
    _heartbeat(service).touch(mode=0o600)


def healthy(service):
    if service == "api":
        connection = UnixConnection("localhost", timeout=5)
        try:
            connection.request("GET", "/ready")
            with connection.getresponse() as response:
                return response.status == 200
        finally:
            connection.close()
    return time.time() - _heartbeat(service).stat().st_mtime < 120


if __name__ == "__main__":
    try:
        service = sys.argv[1]
        ok = service in ("api", "worker", "graph-worker") and healthy(service)
    except (OSError, http.client.HTTPException, IndexError):
        ok = False
    sys.exit(0 if ok else 1)

"""Run a local health probe or simulate a 503 on a loopback-only fixture."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


class FailureFixture(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(503 if self.path == "/healthz" else 404)
        self.end_headers()


def probe(address):
    for _ in range(25):
        try:
            with urlopen(f"http://{address}/healthz", timeout=1) as response:
                return response.status
        except HTTPError as error:
            return error.code
        except URLError:
            time.sleep(0.2)
    raise RuntimeError("The local API never started")


def observed(simulation):
    if simulation:
        with HTTPServer(("127.0.0.1", 0), FailureFixture) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                return probe(f"127.0.0.1:{server.server_port}")
            finally:
                server.shutdown()
                thread.join()
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / "todo"
        subprocess.run(["go", "build", "-o", binary, "./cmd/todo"], check=True)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            address = f"127.0.0.1:{listener.getsockname()[1]}"
        with subprocess.Popen([binary, "-addr", address]) as server:
            try:
                return probe(address)
            finally:
                server.terminate()


if __name__ == "__main__":
    simulation = os.environ.get("SIMULATE") == "true"
    status = observed(simulation)
    report = {"path": "/healthz", "expected_status": 200, "observed_status": status, "simulation": simulation}
    Path(sys.argv[1]).write_text(json.dumps(report) + "\n")
    print(json.dumps(report))
    sys.exit(status != 200)

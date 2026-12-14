"""Switchable card-network availability stub."""

import os
import telemetry
import threading
import time

from common import JsonHandler, serve

PARAMETER = "/recoverable/card-network/mode"


class ModePoller:
    """Cache a recent switch reading; stale or failed reads fail closed."""

    def __init__(self, source, interval=0.5, max_age=1.0, clock=time.monotonic):
        self.source = source
        self.clock = clock
        self.interval = interval
        self.max_age = max_age
        self.mode = None
        self.read_at = 0.0
        self.lock = threading.Lock()
        self.stop_event = threading.Event()

    def poll(self):
        started = self.clock()
        try:
            mode = self.source()
        except Exception:  # noqa: BLE001 - unavailable switch must fail closed
            mode = None
        with self.lock:
            self.mode = mode if mode in ("ok", "fail") else None
            self.read_at = started

    def available(self):
        with self.lock:
            return self.mode == "ok" and self.clock() - self.read_at < self.max_age

    def start(self):
        def run():
            while not self.stop_event.is_set():
                self.poll()
                self.stop_event.wait(self.interval)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread


def make_handler(poller):
    class Handler(JsonHandler):
        def do_GET(self):
            if self.path == "/health":
                self.send_health()
            elif self.path == "/authorize":
                self.send_json(200 if poller.available() else 503, {"available": poller.available()})
            else:
                self.not_found()

    return Handler


def main():
    telemetry.initialize("card-network")
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "ssm",
        region_name=os.environ.get("AWS_REGION", "us-east-1"),
        config=Config(connect_timeout=0.3, read_timeout=0.3, retries={"total_max_attempts": 1}),
    )
    poller = ModePoller(lambda: client.get_parameter(Name=PARAMETER)["Parameter"]["Value"])
    poller.start()
    serve(make_handler(poller))


if __name__ == "__main__":
    main()

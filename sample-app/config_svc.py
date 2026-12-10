"""`config-svc`: serves a small static configuration document behind `api`."""
import telemetry

from common import JsonHandler, serve

CONFIG = {"feature_flags": {"instant-payments": True}, "version": 1}


class Handler(JsonHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_health()
        elif self.path == "/config":
            self.send_json(200, CONFIG)
        else:
            self.not_found()


def main():
    telemetry.initialize("config-svc")
    serve(Handler)


if __name__ == "__main__":
    main()

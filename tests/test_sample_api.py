import importlib.util
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest


def test_health_endpoint():
    path = Path(__file__).resolve().parents[1] / "sample-app" / "server.py"
    spec = importlib.util.spec_from_file_location("sample_server", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    server = module.ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        with urlopen(url + "/health") as response:
            assert response.status == 200
            assert response.read() == b'{"status":"ok"}\n'
        with pytest.raises(HTTPError) as error:
            urlopen(url + "/missing")
        assert error.value.code == 404
    finally:
        server.shutdown()
        thread.join()
        server.server_close()

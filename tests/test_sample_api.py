from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from tests.support.sample_app import closed_port_url, load, running


@pytest.mark.p1
@pytest.mark.parametrize("module", ["api", "payments_svc", "ledger_svc"])
@pytest.mark.covers("1.1:AC-1")
def test_health_endpoint(module):
    if module == "api":
        handler = load("api").make_handler(closed_port_url(), load("common").HttpClient())
    elif module == "payments_svc":
        handler = load("payments_svc").make_handler(None, closed_port_url(), None, None)
    else:
        handler = load("ledger_svc").make_handler(None)
    with running(handler) as url:
        with urlopen(url + "/health") as response:
            assert response.status == 200
            assert response.read() == b'{"status":"ok"}\n'
        with pytest.raises(HTTPError) as error:
            urlopen(url + "/missing")
        assert error.value.code == 404

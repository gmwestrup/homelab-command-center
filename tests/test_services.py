import http.server
import socket
import threading

import pytest

from command_center.services import ServiceSpec, check_service, parse_service_list

NOW = "2026-01-01T00:00:00+00:00"


def test_parse_mixed_list():
    specs = parse_service_list("Plex=http://192.0.2.10:32400/web, NAS-SMB=192.0.2.10:445")
    assert specs[0] == ServiceSpec(name="Plex", url="http://192.0.2.10:32400/web")
    assert specs[1] == ServiceSpec(name="NAS-SMB", host="192.0.2.10", port=445)


def test_parse_accepts_newlines_and_skips_blank_items():
    specs = parse_service_list("A=10.0.0.1:1\n\nB=10.0.0.2:2,")
    assert [s.name for s in specs] == ["A", "B"]


@pytest.mark.parametrize("text", ["no-equals", "Name=", "Name=hostonly", "Name=host:notaport", "Name=h:70000"])
def test_parse_rejects_bad_entries(text):
    with pytest.raises(ValueError):
        parse_service_list(text)


def test_tcp_check_is_up_when_port_listens():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    try:
        port = listener.getsockname()[1]
        row = check_service(ServiceSpec(name="local", host="127.0.0.1", port=port), NOW)
        assert row["status"] == "up"
        assert row["name"] == "local"
    finally:
        listener.close()


def test_tcp_check_is_down_when_nothing_listens():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    row = check_service(ServiceSpec(name="closed", host="127.0.0.1", port=port, timeout=1), NOW)
    assert row["status"] == "down"


class _Quiet(http.server.BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(204 if self.path == "/ok" else 503)
        self.end_headers()

    def log_message(self, *args):
        pass


def test_http_check_treats_below_500_as_up():
    server = http.server.HTTPServer(("127.0.0.1", 0), _Quiet)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        up = check_service(ServiceSpec(name="ok", url=base + "/ok"), NOW)
        down = check_service(ServiceSpec(name="bad", url=base + "/broken"), NOW)
        assert up["status"] == "up" and "HTTP 204" in up["detail"]
        assert down["status"] == "down" and "HTTP 503" in down["detail"]
    finally:
        server.shutdown()
        server.server_close()

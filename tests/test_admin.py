import socket

import pytest

from gcs.admin import AdminClient, AdminHandler, AdminServer, AdminWorker
from gcs.admin.protocol import MAX_LINE, decode, encode
from gcs.config import load_settings
from gcs.events import EventBus

TOKEN = "secret"
SERVICES = ["bridge", "camera_streamer"]
COMMANDS = {
    "power_off": ["sudo", "shutdown", "-h", "now"],
    "reboot": ["sudo", "shutdown", "-r", "now"],
    "service_status": ["systemctl", "is-active", "{service}"],
    "service_restart": ["sudo", "systemctl", "restart", "{service}"],
}


class FakeRunner:
    def __init__(self, outputs=None, error=None):
        self.calls = []
        self.outputs = outputs or {}
        self.error = error

    def __call__(self, argv, timeout=10.0):
        self.calls.append(list(argv))
        if self.error is not None:
            raise self.error
        return self.outputs.get(tuple(argv), (0, "done"))


def make_handler(runner=None, dry_run=False):
    runner = runner or FakeRunner()
    return AdminHandler(TOKEN, SERVICES, COMMANDS, runner=runner, dry_run=dry_run), runner


def ask(handler, command, **fields):
    return handler.handle({"token": TOKEN, "command": command, **fields})


def start_server(handler):
    server = AdminServer(handler, "127.0.0.1", 0)
    server.start()
    return server, server.address[1]


def test_bad_token_is_rejected():
    handler, runner = make_handler()
    response = handler.handle({"token": "wrong", "command": "status"})
    assert response["ok"] is False
    assert response["message"] == "unauthorised"
    assert runner.calls == []


def test_missing_token_is_rejected():
    handler, runner = make_handler()
    response = handler.handle({"command": "reboot", "confirm": True})
    assert response["ok"] is False
    assert response["message"] == "unauthorised"
    assert runner.calls == []


def test_unknown_command_is_rejected():
    handler, runner = make_handler()
    response = ask(handler, "format_disk")
    assert response["ok"] is False
    assert "unknown command" in response["message"]
    assert runner.calls == []


def test_status_lists_every_whitelisted_service():
    runner = FakeRunner(
        {
            ("systemctl", "is-active", "bridge"): (0, "active"),
            ("systemctl", "is-active", "camera_streamer"): (3, "inactive"),
        }
    )
    handler, _ = make_handler(runner)
    response = ask(handler, "status")
    assert response["ok"] is True
    assert response["services"] == {"bridge": "active", "camera_streamer": "inactive"}


def test_status_for_a_service_outside_the_whitelist_is_rejected():
    handler, runner = make_handler()
    response = ask(handler, "status", service="sshd")
    assert response["ok"] is False
    assert runner.calls == []


def test_status_reports_unavailable_when_systemctl_is_missing():
    handler, _ = make_handler(FakeRunner(error=FileNotFoundError("systemctl")))
    response = ask(handler, "status")
    assert response["services"] == {"bridge": "unavailable", "camera_streamer": "unavailable"}


def test_restart_runs_the_configured_command_for_a_whitelisted_service():
    handler, runner = make_handler()
    response = ask(handler, "restart_service", service="bridge")
    assert response["ok"] is True
    assert runner.calls == [["sudo", "systemctl", "restart", "bridge"]]


def test_restart_rejects_services_outside_the_whitelist():
    handler, runner = make_handler()
    for name in ("sshd", "bridge; rm -rf /", "../bridge", ""):
        assert ask(handler, "restart_service", service=name)["ok"] is False
    assert runner.calls == []


def test_restart_without_a_service_is_rejected():
    handler, runner = make_handler()
    assert ask(handler, "restart_service")["ok"] is False
    assert runner.calls == []


def test_reboot_and_power_off_need_confirmation():
    handler, runner = make_handler()
    for command in ("reboot", "power_off"):
        response = ask(handler, command)
        assert response["ok"] is False
        assert "confirm" in response["message"]
    assert runner.calls == []


def test_confirmed_reboot_and_power_off_run_the_configured_commands():
    handler, runner = make_handler()
    assert ask(handler, "reboot", confirm=True)["ok"] is True
    assert ask(handler, "power_off", confirm=True)["ok"] is True
    assert runner.calls == [["sudo", "shutdown", "-r", "now"], ["sudo", "shutdown", "-h", "now"]]


def test_dry_run_never_executes_anything():
    handler, runner = make_handler(dry_run=True)
    responses = [
        ask(handler, "restart_service", service="bridge"),
        ask(handler, "reboot", confirm=True),
        ask(handler, "power_off", confirm=True),
    ]
    for response in responses:
        assert response["ok"] is True
        assert response["dry_run"] is True
        assert "dry run" in response["message"]
    assert runner.calls == []


def test_failing_command_is_reported():
    runner = FakeRunner({("sudo", "systemctl", "restart", "bridge"): (1, "permission denied")})
    handler, _ = make_handler(runner)
    response = ask(handler, "restart_service", service="bridge")
    assert response["ok"] is False
    assert response["message"] == "permission denied"


def test_command_that_cannot_start_is_reported():
    handler, _ = make_handler(FakeRunner(error=OSError("no such file")))
    response = ask(handler, "reboot", confirm=True)
    assert response["ok"] is False
    assert "could not run" in response["message"]


def test_protocol_round_trip():
    data = encode({"command": "status"})
    assert data.endswith(b"\n")
    assert decode(data) == {"command": "status"}


def test_protocol_rejects_bad_messages():
    for bad in (b"not json\n", b"[1, 2]\n", b"\xff\xfe\n", b"x" * (MAX_LINE + 1)):
        with pytest.raises(ValueError):
            decode(bad)


def test_server_and_client_round_trip():
    runner = FakeRunner({("systemctl", "is-active", "bridge"): (0, "active")})
    handler, _ = make_handler(runner)
    server, port = start_server(handler)
    try:
        response = AdminClient("127.0.0.1", port, TOKEN, 2.0).request("status", "bridge")
    finally:
        server.stop()
    assert response["ok"] is True
    assert response["services"] == {"bridge": "active"}


def test_client_with_wrong_token_is_refused():
    handler, runner = make_handler()
    server, port = start_server(handler)
    try:
        response = AdminClient("127.0.0.1", port, "wrong", 2.0).request("reboot", confirm=True)
    finally:
        server.stop()
    assert response["ok"] is False
    assert response["message"] == "unauthorised"
    assert runner.calls == []


def test_client_reports_unreachable_server():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    response = AdminClient("127.0.0.1", port, TOKEN, 1.0).request("status")
    assert response["ok"] is False
    assert "unreachable" in response["message"]


def test_server_survives_garbage_input():
    handler, _ = make_handler()
    server, port = start_server(handler)
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as sock:
            sock.sendall(b"this is not json\n")
            reply = decode(sock.makefile("rb").readline())
        good = AdminClient("127.0.0.1", port, TOKEN, 2.0).request("status")
    finally:
        server.stop()
    assert reply["ok"] is False
    assert good["ok"] is True


def test_admin_port_is_separate_from_payload_control():
    settings = load_settings("does-not-exist.json")
    assert settings["admin"]["port"] != settings["network"]["port"]
    assert str(settings["admin"]["port"]) not in settings["mavlink"]["url"]


def test_worker_reports_results_on_the_bus():
    bus = EventBus()
    results = bus.subscribe("admin.result")
    notices = bus.subscribe("operator.notice")
    runner = FakeRunner({("systemctl", "is-active", "bridge"): (0, "active")})
    handler, _ = make_handler(runner)
    server, port = start_server(handler)
    worker = AdminWorker(bus, AdminClient("127.0.0.1", port, TOKEN, 2.0))
    worker.start()
    try:
        bus.publish("admin.request", {"command": "status", "service": "bridge"})
        result = results.get(timeout=3).data
        notice = notices.get(timeout=3).data
    finally:
        worker.stop()
        server.stop()
    assert result["ok"] is True
    assert result["services"] == {"bridge": "active"}
    assert notice["level"] == "info"
    assert "bridge=active" in notice["message"]

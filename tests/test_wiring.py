import json
import time

from gcs.admin import AdminHandler, AdminServer
from gcs.app import Application
from gcs.control import parse_action

COMMANDS = {
    "power_off": ["sudo", "shutdown", "-h", "now"],
    "reboot": ["sudo", "shutdown", "-r", "now"],
    "service_status": ["systemctl", "is-active", "{service}"],
    "service_restart": ["sudo", "systemctl", "restart", "{service}"],
}


class FakeMav:
    def __init__(self):
        self.commands = []
        self.manual = []

    def command_long_send(self, *args):
        self.commands.append(args)

    def manual_control_send(self, *args):
        self.manual.append(args)

    def heartbeat_send(self, *args, **kwargs):
        pass


class FakeConn:
    def __init__(self, messages=()):
        self.mav = FakeMav()
        self.target_system = 1
        self.target_component = 1
        self._messages = list(messages)

    def recv_match(self, blocking=True, timeout=None):
        if self._messages:
            return self._messages.pop(0)
        time.sleep(timeout or 0.01)
        return None


class Beat:
    """A heartbeat message that knows which system and component sent it."""

    def __init__(self, system, component, autopilot=3):
        self.type = 12
        self.autopilot = autopilot
        self.base_mode = 0
        self.custom_mode = 19
        self._system = system
        self._component = component

    def get_type(self):
        return "HEARTBEAT"

    def get_srcSystem(self):
        return self._system

    def get_srcComponent(self):
        return self._component


def make_app(tmp_path, out=print, vehicle=True, connect=None, admin_port=9100):
    settings = {
        "log_file": str(tmp_path / "logs" / "t.log"),
        "profiles_dir": str(tmp_path / "profiles"),
        "mavlink": {"control_rate_hz": 50},
        "admin": {"port": admin_port, "token": "secret", "timeout_s": 2.0},
    }
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(settings))
    return Application(str(path), out=out, vehicle=vehicle, connect=connect)


def pad(*buttons, axes=()):
    return {"name": "Pad", "axes": tuple(axes), "buttons": tuple(buttons), "hats": ()}


def wait_for(condition, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


def step_until(app, condition, timeout=3.0):
    def check():
        app.step()
        return condition()

    return wait_for(check, timeout)


def test_heartbeats_are_not_printed(tmp_path):
    lines = []
    app = make_app(tmp_path, lines.append, vehicle=False)
    app.bus.publish("link.heartbeat", {"armed": False, "mode": "MANUAL"})
    app.step()
    assert lines == []


def test_telemetry_is_printed_only_when_it_changes(tmp_path):
    lines = []
    app = make_app(tmp_path, lines.append, vehicle=False)
    state = {"armed": True, "mode": "MANUAL", "altitude_m": -1.5, "depth_m": 1.5}
    app.bus.publish("telemetry.update", state)
    app.bus.publish("telemetry.update", dict(state, depth_m=1.54))
    app.bus.publish("telemetry.update", dict(state, depth_m=2.5))
    app.step()
    assert lines == [
        "telemetry: ARMED mode=MANUAL depth=1.5 m",
        "telemetry: ARMED mode=MANUAL depth=2.5 m",
    ]


def test_arm_button_reaches_the_vehicle(tmp_path):
    conn = FakeConn()
    app = make_app(tmp_path, connect=lambda: conn)
    app.profiles.active = {"buttons": {"0": "arm"}}
    app.link.start()
    try:
        app.bus.publish("link.status", {"connected": True})
        app.bus.publish("input.gamepad", pad(True))
        app.step()
        assert wait_for(lambda: conn.mav.commands)
    finally:
        app.link.stop()
    assert conn.mav.commands[0][2] == 400


def test_sticks_reach_the_vehicle_as_manual_control(tmp_path):
    conn = FakeConn()
    app = make_app(tmp_path, connect=lambda: conn)
    profile = {"axes": {"1": "surge"}}
    app.link.start()
    app.control.start()
    try:
        app.bus.publish("link.status", {"connected": True})
        app.bus.publish("profile.activated", {"profile": "p", "controller": "Pad", "data": profile})
        app.bus.publish("input.gamepad", pad(axes=(0.0, 1.0)))
        assert wait_for(lambda: any(call[1] == 1000 for call in conn.mav.manual))
    finally:
        app.control.stop()
        app.link.stop()


def test_vehicle_side_can_be_disabled(tmp_path):
    app = make_app(tmp_path, vehicle=False)
    assert app.link is None
    assert app.control is None
    assert app.commander is None
    app.step()


def test_admin_status_is_a_safe_action():
    assert parse_action("admin:status") == ("admin.request", {"command": "status"})
    assert parse_action("admin:reboot") is None


def test_admin_status_button_reaches_the_admin_server(tmp_path, monkeypatch):
    monkeypatch.delenv("GCS_ADMIN_TOKEN", raising=False)
    handler = AdminHandler("secret", ["bridge"], COMMANDS, runner=lambda argv, timeout=10.0: (0, "active"))
    server = AdminServer(handler, "127.0.0.1", 0)
    server.start()
    lines = []
    app = make_app(tmp_path, lines.append, vehicle=False, admin_port=server.address[1])
    app.profiles.active = {"buttons": {"0": "admin:status"}}
    app.admin.start()
    try:
        app.bus.publish("input.gamepad", pad(True))
        assert step_until(app, lambda: "[INFO] Admin status: bridge=active" in lines)
    finally:
        app.admin.stop()
        server.stop()


def test_link_aims_commands_at_the_autopilot(tmp_path):
    conn = FakeConn([Beat(7, 1)])
    app = make_app(tmp_path, connect=lambda: conn)
    app.link.start()
    try:
        assert wait_for(lambda: conn.target_system == 7)
    finally:
        app.link.stop()
    assert conn.target_component == 1


def test_link_ignores_heartbeats_from_other_components(tmp_path):
    conn = FakeConn([Beat(7, 1), Beat(7, 191, autopilot=8)])
    app = make_app(tmp_path, connect=lambda: conn)
    app.link.start()
    try:
        assert wait_for(lambda: app.link.messages >= 2)
        time.sleep(0.1)
    finally:
        app.link.stop()
    assert conn.target_system == 7
    assert conn.target_component == 1


def test_queued_messages_are_flushed_when_the_link_stops(tmp_path):
    conn = FakeConn()
    app = make_app(tmp_path, connect=lambda: conn)
    app.link._conn = conn
    app.link.send(lambda c: c.mav.command_long_send(1, 1, 400, 0, 0, 0, 0, 0, 0, 0, 0))
    app.link._flush()
    assert len(conn.mav.commands) == 1

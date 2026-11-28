"""Application wiring: every module talks through the event bus (R14, R17, R18)."""
import logging
import os
import queue
import time

from gcs.admin import AdminClient, AdminWorker
from gcs.config import ProfileAutoLoader, ProfileManager, load_settings
from gcs.control import ActionMapper, ControlLoop, VehicleCommander
from gcs.events import EventBus
from gcs.input import Gamepad, HotplugMonitor, Sampler, gamepad_source
from gcs.link import MavlinkLink
from gcs.logging_setup import setup_logging

logger = logging.getLogger(__name__)

# Already announced through operator notices, or too chatty to print.
QUIET_TOPICS = {
    "link.heartbeat",
    "link.status",
    "link.command_ack",
    "command.confirmed",
    "command.failed",
    "failsafe.state",
    "admin.request",
    "admin.result",
}


class Application:
    """Creates the modules and connects them through the event bus.

    The main thread does the operator-facing work: profiles, actions,
    commands and printing. The timing-critical work runs in threads: the
    input sampler, the MAVLink link and the control loop. They talk to the
    rest of the program only through the bus and the link's send queue.
    """

    def __init__(self, settings_path="configs/settings.json", out=print, vehicle=True, connect=None):
        self.settings = load_settings(settings_path)
        setup_logging(self.settings)
        self._out = out
        self.bus = EventBus()
        self.profiles = ProfileManager(self.settings["profiles_dir"])
        self.autoloader = ProfileAutoLoader(self.bus, self.profiles)
        self.actions = ActionMapper(self.bus, self.profiles)
        self.hotplug = HotplugMonitor()
        self.gamepad = Gamepad(self.settings["deadzone"])
        self.link = None
        self.commander = None
        self.control = None
        if vehicle:
            self._build_vehicle(connect)
        self.admin = self._build_admin()
        self.sampler = None
        self._threads = []
        self._connected = self.bus.subscribe("controller.connected")
        self._disconnected = self.bus.subscribe("controller.disconnected")
        self._activated = self.bus.subscribe("profile.activated")
        self._everything = self.bus.subscribe("*")
        self._last_pad = None
        self._last_telemetry = None

    def _build_vehicle(self, connect):
        mav = self.settings["mavlink"]
        self.link = MavlinkLink(self.bus, mav["url"], mav["heartbeat_timeout_s"], connect=connect)
        self.commander = VehicleCommander(self.bus, self.link.send, mav["command_timeout_s"])
        self.control = ControlLoop(self.bus, self.link.send, mav["control_rate_hz"], mav["input_timeout_s"])

    def _build_admin(self):
        admin = self.settings["admin"]
        token = os.environ.get("GCS_ADMIN_TOKEN") or admin["token"]
        client = AdminClient(admin["host"], admin["port"], token, admin["timeout_s"])
        return AdminWorker(self.bus, client)

    def step(self):
        """Handle all pending events once. Called in a loop by run()."""
        self.autoloader.pump()
        self.actions.pump()
        if self.commander is not None:
            self.commander.pump()
        self._drain(self._connected, self._on_connected)
        self._drain(self._disconnected, self._on_disconnected)
        self._drain(self._activated, self._on_profile_activated)
        self._drain(self._everything, self._print_event)

    @staticmethod
    def _drain(sub, handler):
        while True:
            try:
                event = sub.get_nowait()
            except queue.Empty:
                return
            handler(event)

    def _on_connected(self, event):
        if not self.gamepad.is_connected:
            self.gamepad.open()

    def _on_disconnected(self, event):
        self.gamepad.close()

    def _on_profile_activated(self, event):
        profile = self.profiles.active or {}
        self.gamepad.deadzone = profile.get("deadzone", self.settings["deadzone"])
        logger.info("Dead-zone is now %s", self.gamepad.deadzone)

    def _print_event(self, event):
        line = self._describe(event)
        if line:
            self._out(line)

    def _describe(self, event):
        topic = event.topic
        data = event.data
        if topic in QUIET_TOPICS:
            return None
        if topic == "input.gamepad":
            snapshot = (data["axes"], data["buttons"], data["hats"])
            if snapshot == self._last_pad:
                return None  # unchanged, don't flood the console
            self._last_pad = snapshot
            axes = [round(a, 2) for a in data["axes"]]
            pressed = [i for i, b in enumerate(data["buttons"]) if b]
            return f"gamepad {data['name']}: axes={axes} buttons={pressed} hats={list(data['hats'])}"
        if topic == "input.key":
            return f"key {data['key']} {'down' if data['pressed'] else 'up'}"
        if topic == "operator.notice":
            return f"[{data['level'].upper()}] {data['message']}"
        if topic == "telemetry.update":
            return self._describe_telemetry(data)
        if topic == "control.setpoint":
            values = " ".join(f"{name}={value:+.2f}" for name, value in data.items())
            return f"setpoint {values}"
        if topic == "command.sent":
            return f"command sent: {data['command']}"
        return f"{topic} {data}"

    def _describe_telemetry(self, data):
        depth = data.get("depth_m")
        key = (data.get("armed"), data.get("mode"), None if depth is None else round(depth, 1))
        if key == self._last_telemetry:
            return None
        self._last_telemetry = key
        armed = {True: "ARMED", False: "disarmed"}.get(data.get("armed"), "?")
        depth_text = "?" if depth is None else f"{depth:.1f} m"
        return f"telemetry: {armed} mode={data.get('mode')} depth={depth_text}"

    def start(self):
        """Start the worker threads."""
        self.hotplug.start()
        self.sampler = Sampler(
            self.bus,
            [self.hotplug.poll, gamepad_source(self.gamepad)],
            rate_hz=self.settings["sampling_rate_hz"],
        )
        self._threads = [self.sampler, self.admin]
        if self.link is not None:
            self._threads += [self.link, self.control]
        for thread in self._threads:
            thread.start()
        logger.info("GCS started. Press Ctrl+C to stop.")

    def stop(self):
        """Stop the threads in reverse order, so the control loop sends its final neutral first."""
        for thread in reversed(self._threads):
            thread.stop()
        self.gamepad.close()

    def run(self, duration=None):
        """Start everything and loop until Ctrl+C (or `duration` seconds)."""
        self.start()
        end = None if duration is None else time.monotonic() + duration
        try:
            while end is None or time.monotonic() < end:
                self.step()
                time.sleep(0.02)
        except KeyboardInterrupt:
            logger.info("Interrupted by operator")
        finally:
            self.stop()
            self.step()  # print anything published during shutdown
            logger.info("GCS stopped")

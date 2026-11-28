"""Admin client: used from inside the GCS (R33)."""
import logging
import queue
import socket
import threading

from .protocol import MAX_LINE, decode, encode

logger = logging.getLogger(__name__)


class AdminClient:
    """Sends one admin request over TCP and returns the response dict."""

    def __init__(self, host, port, token, timeout_s=5.0):
        self._host = host
        self._port = port
        self._token = token
        self._timeout = timeout_s

    def request(self, command, service=None, confirm=False):
        message = {"command": command, "token": self._token}
        if service is not None:
            message["service"] = service
        if confirm:
            message["confirm"] = True
        try:
            with socket.create_connection((self._host, self._port), timeout=self._timeout) as sock:
                sock.sendall(encode(message))
                data = sock.makefile("rb").readline(MAX_LINE + 1)
        except OSError as exc:
            return {"ok": False, "message": f"admin server unreachable: {exc}"}
        if not data:
            return {"ok": False, "message": "no response from admin server"}
        try:
            return decode(data)
        except ValueError as exc:
            return {"ok": False, "message": f"bad response: {exc}"}


class AdminWorker(threading.Thread):
    """Runs admin requests off the control path and reports back on the bus.

    Publish admin.request {"command", "service", "confirm"}. The answer comes
    back as admin.result and as an operator.notice.
    """

    def __init__(self, bus, client):
        super().__init__(name="admin-worker", daemon=True)
        self._bus = bus
        self._client = client
        self._requests = bus.subscribe("admin.request")
        self._stop_event = threading.Event()

    def run(self):
        while not self._stop_event.is_set():
            try:
                event = self._requests.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._handle(event.data)
            except Exception:
                logger.exception("Admin request failed")

    def _handle(self, data):
        command = data.get("command")
        service = data.get("service")
        response = self._client.request(command, service, bool(data.get("confirm")))
        ok = bool(response.get("ok"))
        message = response.get("message") or self._describe(response)
        self._bus.publish(
            "admin.result",
            {
                "command": command,
                "service": service,
                "ok": ok,
                "message": message,
                "services": response.get("services"),
            },
        )
        label = command if service is None else f"{command} {service}"
        self._bus.publish(
            "operator.notice",
            {"level": "info" if ok else "warning", "message": f"Admin {label}: {message}"},
        )

    @staticmethod
    def _describe(response):
        services = response.get("services")
        if services:
            return ", ".join(f"{name}={state}" for name, state in services.items())
        return "ok" if response.get("ok") else "failed"

    def stop(self, timeout=1.0):
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout)

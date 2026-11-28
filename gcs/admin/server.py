"""Admin server: runs on the vehicle (bottomside), on its own port (R33)."""
import logging
import socketserver
import threading

from .protocol import MAX_LINE, decode, encode

logger = logging.getLogger(__name__)


class _Handler(socketserver.StreamRequestHandler):
    timeout = 5.0  # a stalled client cannot hold a thread forever

    def handle(self):
        try:
            line = self.rfile.readline(MAX_LINE + 1)
            if not line:
                return
            try:
                request = decode(line)
            except ValueError as exc:
                response = {"ok": False, "message": str(exc)}
            else:
                try:
                    response = self.server.admin_handler.handle(request)
                except Exception:
                    logger.exception("Admin handler failed")
                    response = {"ok": False, "message": "internal error"}
            self.wfile.write(encode(response))
        except OSError as exc:
            logger.info("Admin connection error: %s", exc)


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class AdminServer:
    """TCP server for admin requests. Its port is separate from MAVLink."""

    def __init__(self, handler, host="127.0.0.1", port=9100):
        self._server = _Server((host, port), _Handler)
        self._server.admin_handler = handler
        self._thread = None
        self._running = False

    @property
    def address(self):
        return self._server.server_address

    def start(self):
        """Serve in a background thread."""
        self._running = True
        self._thread = threading.Thread(target=self._server.serve_forever, name="admin-server", daemon=True)
        self._thread.start()
        logger.info("Admin server listening on %s:%s", *self.address)

    def serve_forever(self):
        """Serve in the calling thread until interrupted."""
        self._running = True
        logger.info("Admin server listening on %s:%s", *self.address)
        self._server.serve_forever()

    def stop(self):
        if self._running:
            self._server.shutdown()
            self._running = False
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(1.0)

"""Admin command handling: authenticated, whitelisted and shell-free (R33, R34)."""
import hmac
import logging
import subprocess

logger = logging.getLogger(__name__)

DEFAULT_TOKEN = "change-me"


def run_command(argv, timeout=10.0):
    """Run a command without a shell. Returns (exit_code, output)."""
    result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    return result.returncode, (result.stdout + result.stderr).strip()


class AdminHandler:
    """Decides what an admin request may do, and does it.

    Commands: status, restart_service, reboot and power_off. Services must
    be on the whitelist, reboot and power_off need confirm=true, and with
    dry_run the changing commands are described but never executed.
    """

    def __init__(self, token, services, commands, runner=run_command, dry_run=True):
        self._token = str(token)
        self._services = list(services)
        self._commands = commands
        self._runner = runner
        self._dry_run = dry_run
        if self._token == DEFAULT_TOKEN:
            logger.warning("Admin token is still the default; set admin.token or GCS_ADMIN_TOKEN")
        if dry_run:
            logger.warning("Admin dry run is ON: reboot, power_off and restarts are not executed")

    def handle(self, request):
        """Return a response dict for one request dict."""
        if not self._authorised(request.get("token")):
            logger.warning("Admin request rejected: bad token")
            return self._fail("unauthorised")
        command = request.get("command")
        if command == "status":
            return self._status(request.get("service"))
        if command == "restart_service":
            return self._restart(request.get("service"))
        if command in ("reboot", "power_off"):
            return self._system(command, bool(request.get("confirm")))
        return self._fail(f"unknown command: {command!r}")

    def _authorised(self, token):
        if not isinstance(token, str):
            return False
        return hmac.compare_digest(token.encode(), self._token.encode())

    @staticmethod
    def _fail(message):
        return {"ok": False, "message": message}

    def _argv(self, name, service=""):
        return [part.replace("{service}", service) for part in self._commands[name]]

    def _service_state(self, service):
        try:
            _code, output = self._runner(self._argv("service_status", service))
        except (OSError, subprocess.SubprocessError) as exc:
            logger.info("Could not query %s: %s", service, exc)
            return "unavailable"
        return output.splitlines()[0] if output else "unknown"

    def _status(self, service):
        if service is not None and service not in self._services:
            return self._fail(f"service not allowed: {service!r}")
        names = [service] if service is not None else self._services
        states = {name: self._service_state(name) for name in names}
        return {"ok": True, "dry_run": self._dry_run, "services": states}

    def _restart(self, service):
        if service not in self._services:
            return self._fail(f"service not allowed: {service!r}")
        return self._execute(f"restart {service}", self._argv("service_restart", service))

    def _system(self, command, confirmed):
        if not confirmed:
            return self._fail(f"{command} needs confirm=true")
        return self._execute(command, self._argv(command))

    def _execute(self, label, argv):
        if self._dry_run:
            logger.warning("Admin dry run: would %s (%s)", label, " ".join(argv))
            return {"ok": True, "dry_run": True, "message": f"dry run: would run {' '.join(argv)}"}
        logger.warning("Admin command: %s (%s)", label, " ".join(argv))
        try:
            code, output = self._runner(argv)
        except (OSError, subprocess.SubprocessError) as exc:
            return self._fail(f"could not run command: {exc}")
        if code != 0:
            return self._fail(output or f"command failed (exit code {code})")
        return {"ok": True, "dry_run": False, "message": output or "done"}

"""Admin command line: python -m gcs.admin serve | status | restart | reboot | power_off"""
import argparse
import json
import os

from gcs.config import load_settings
from gcs.logging_setup import setup_logging

from .client import AdminClient
from .handler import AdminHandler
from .server import AdminServer


def build_parser():
    parser = argparse.ArgumentParser(prog="gcs.admin", description="GCS admin server and client")
    parser.add_argument("--config", default="configs/settings.json")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("serve", help="run the admin server (on the vehicle)")
    status = sub.add_parser("status", help="show service status")
    status.add_argument("service", nargs="?")
    restart = sub.add_parser("restart", help="restart a whitelisted service")
    restart.add_argument("service")
    for name in ("reboot", "power_off"):
        sub.add_parser(name, help=f"{name} the vehicle computer").add_argument(
            "--yes", action="store_true", help="confirm"
        )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    settings = load_settings(args.config)
    admin = settings["admin"]
    token = os.environ.get("GCS_ADMIN_TOKEN") or admin["token"]

    if args.action == "serve":
        setup_logging(settings)
        handler = AdminHandler(token, admin["services"], admin["commands"], dry_run=admin["dry_run"])
        server = AdminServer(handler, admin["host"], admin["port"])
        print(f"Admin server on {admin['host']}:{admin['port']} (dry run: {admin['dry_run']}). Ctrl+C to stop.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()
        return 0

    client = AdminClient(admin["host"], admin["port"], token, admin["timeout_s"])
    command = "restart_service" if args.action == "restart" else args.action
    response = client.request(command, getattr(args, "service", None), getattr(args, "yes", False))
    print(json.dumps(response, indent=2))
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

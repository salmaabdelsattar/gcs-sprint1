"""Entry point: python -m gcs"""
import argparse

from gcs.app import Application


def main():
    parser = argparse.ArgumentParser(prog="gcs", description="Ground Control Station (headless)")
    parser.add_argument("--config", default="configs/settings.json")
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="stop after this many seconds (default: run until Ctrl+C)",
    )
    parser.add_argument(
        "--no-vehicle",
        action="store_true",
        help="run without the MAVLink link and the control loop",
    )
    args = parser.parse_args()
    Application(args.config, vehicle=not args.no_vehicle).run(args.duration)


if __name__ == "__main__":
    main()

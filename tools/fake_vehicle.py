"""A small fake ROV for demos without hardware.

Run it first:   python tools/fake_vehicle.py
Then run the GCS:   python -m gcs

It sends a heartbeat and depth readings, acknowledges arm/disarm and mode
commands, and prints the MANUAL_CONTROL values it receives.
"""
import argparse
import time

from pymavlink import mavutil

SUBMARINE = 12
ARDUPILOT = 3
STATE_ACTIVE = 4
ARMED_FLAG = 128
CUSTOM_MODE_FLAG = 1
CMD_DO_SET_MODE = 176
CMD_ARM_DISARM = 400


class FakeVehicle:
    def __init__(self, target):
        self.conn = mavutil.mavlink_connection(target, source_system=1, source_component=1)
        self.armed = False
        self.mode = 19  # MANUAL
        self.depth = 1.0
        self._last_manual = None

    def send_heartbeat(self):
        base_mode = CUSTOM_MODE_FLAG | (ARMED_FLAG if self.armed else 0)
        self.conn.mav.heartbeat_send(SUBMARINE, ARDUPILOT, base_mode, self.mode, STATE_ACTIVE)

    def send_depth(self):
        self.conn.mav.vfr_hud_send(0.0, 0.0, 0, 0, -self.depth, 0.0)

    def handle(self, msg):
        kind = msg.get_type()
        if kind == "COMMAND_LONG":
            self._command(msg)
        elif kind == "MANUAL_CONTROL":
            self.depth = max(0.0, self.depth - (msg.z - 500) / 500 * 0.05)
            values = (msg.x, msg.y, msg.z, msg.r)
            if values != self._last_manual:
                self._last_manual = values
                print(f"MANUAL_CONTROL surge={msg.x} sway={msg.y} heave={msg.z} yaw={msg.r}")

    def _command(self, msg):
        if msg.command == CMD_ARM_DISARM:
            self.armed = msg.param1 >= 0.5
            print("ARMED" if self.armed else "DISARMED")
        elif msg.command == CMD_DO_SET_MODE:
            self.mode = int(msg.param2)
            print(f"MODE {self.mode}")
        self.conn.mav.command_ack_send(msg.command, 0)
        self.send_heartbeat()


def main():
    parser = argparse.ArgumentParser(description="Fake ROV for testing the GCS without hardware")
    parser.add_argument("--target", default="udpout:127.0.0.1:14550")
    args = parser.parse_args()
    vehicle = FakeVehicle(args.target)
    print(f"Fake vehicle sending to {args.target}. Ctrl+C to stop.")
    last_beat = 0.0
    last_depth = 0.0
    try:
        while True:
            now = time.monotonic()
            if now - last_beat >= 1.0:
                last_beat = now
                vehicle.send_heartbeat()
            if now - last_depth >= 0.25:
                last_depth = now
                vehicle.send_depth()
            msg = vehicle.conn.recv_match(blocking=True, timeout=0.05)
            if msg is not None:
                vehicle.handle(msg)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()

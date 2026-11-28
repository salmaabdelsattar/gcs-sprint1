# GCS: Ground Control Station

A headless Python ground control station for an ROV, built for the Triton ROVs software
training. Phase 1 is the foundation: an event bus, configuration and mapping profiles, and
operator input. Phase 2 adds the vehicle link: MAVLink, telemetry, commands, manual control
with a failsafe, and an admin channel.

## Requirements

- Python 3.10 or newer (developed on 3.14)
- `pygame-ce` (controller) and `pymavlink` (vehicle link), installed from `requirements.txt`
- A controller and a vehicle are optional. A fake vehicle is included for demos, and the
  tests use fakes.

## Setup

```
git clone https://github.com/salmaabdelsattar/gcs-sprint1.git
cd gcs-sprint1
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```
python -m gcs                    # run until Ctrl+C
python -m gcs --duration 30      # stop after 30 seconds
python -m gcs --no-vehicle       # without the MAVLink link and control loop
```

The GCS listens for MAVLink on `mavlink.url` (default `udpin:0.0.0.0:14550`), which is
where MAVProxy's network output should point.

## Demo without hardware

In one terminal start the fake vehicle, and in another start the GCS:

```
python tools/fake_vehicle.py
python -m gcs
```

You will see the heartbeat and depth telemetry. With a controller connected, the sticks
drive MANUAL_CONTROL, button 0 arms (confirmed by the vehicle), and unplugging the
controller or stopping the fake vehicle triggers the failsafe and an operator alert.

## Admin channel

The admin server runs on the vehicle computer and the client runs inside the GCS, on a
separate port (`admin.port`, default 9100) from MAVLink.

```
python -m gcs.admin serve              # on the vehicle
python -m gcs.admin status             # status of the whitelisted services
python -m gcs.admin restart bridge     # restart one whitelisted service
python -m gcs.admin reboot --yes
python -m gcs.admin power_off --yes
```

Safety: requests need `admin.token` (or the `GCS_ADMIN_TOKEN` environment variable), only
services in `admin.services` can be restarted, `reboot` and `power_off` need explicit
confirmation, and commands run without a shell. `admin.dry_run` is **true** by default, so
nothing destructive runs until it is set to false on the vehicle computer.

## Configuration

Everything tunable lives in `configs/settings.json`: sampling rate, dead-zone, logging, the
MAVLink URL, heartbeat and failsafe timeouts, control rate, and the admin settings.
Mapping profiles live in `configs/profiles/`, one JSON file each, and the profile for a
recognised controller is loaded automatically when it is plugged in.

## Test and lint

```
pytest
ruff check .
```

## Project layout

```
gcs/
  app.py            wires the modules together through the event bus
  __main__.py       python -m gcs entry point
  events/           thread-safe publish-subscribe event bus
  input/            gamepad, keyboard, dead-zones, hot-plug, sampling thread
  config/           settings loader, mapping profiles, profile auto-load
  logging_setup/    rotating file and console logging
  link/             MAVLink thread, heartbeat monitor, telemetry decoding
  control/          actions, vehicle commands, motion mapping, failsafe, control loop
  admin/            admin server, client and command handler
configs/            settings and mapping profiles
tools/              fake vehicle for demos
tests/              pytest suite
```

## Design notes

- **Event bus.** Modules never import each other's internals. They publish and subscribe by
  topic (`input.gamepad`, `telemetry.update`, `action.arm`, `operator.notice`, ...). Each
  subscriber has its own `queue.Queue`, and publishing never blocks.
- **Threads.** The input sampler, the MAVLink link, the control loop and the admin worker
  each run in their own thread. They communicate only through bus queues and the link's
  send queue, and only the link thread touches the MAVLink socket.
- **Commands.** Arm, disarm and mode changes are confirmed by COMMAND_ACK or by a heartbeat
  that shows the new state, and the operator is told if the vehicle refuses or stays silent.
- **Failsafe.** If the controller disconnects or goes silent, or the heartbeat is lost, the
  control loop sends neutral MANUAL_CONTROL values and raises an operator alert.
- **Hot-plug.** Disconnecting or reconnecting a controller never crashes the program, and
  the matching profile is loaded without restarting.

## Requirements coverage

| Requirement | Where |
|---|---|
| R1 gamepad input | `gcs/input/gamepad.py` |
| R2 keyboard input | `gcs/input/keyboard.py` |
| R3 fixed-rate sampling thread | `gcs/input/sampler.py` |
| R4 hot-plug handling | `gcs/input/hotplug.py`, `Gamepad.read` |
| R5 dead-zones | `gcs/input/deadzone.py` |
| R8 profiles, auto-load | `gcs/config/loader.py`, `gcs/config/autoload.py` |
| R14 threading | `gcs/input/sampler.py`, `gcs/link/connection.py`, `gcs/control/manual.py` |
| R15 safe communication | `gcs/events/bus.py` (queues) |
| R17 packages and interfaces | `gcs/*/__init__.py` |
| R18 event bus | `gcs/events/bus.py`, `gcs/app.py` |
| R19 configuration in files | `configs/`, `gcs/config/loader.py` |
| R20 MAVLink connection, heartbeat status | `gcs/link/connection.py`, `gcs/link/telemetry.py` |
| R21 arm/disarm and mode, confirmed | `gcs/control/commands.py`, `gcs/control/actions.py` |
| R22 input to MANUAL_CONTROL | `gcs/control/motion.py`, `gcs/control/manual.py` |
| R23 telemetry on the bus | `gcs/link/telemetry.py` (`telemetry.update`) |
| R24 failsafe | `gcs/control/failsafe.py`, `gcs/control/manual.py` |
| R33 admin server and client, separate port | `gcs/admin/` |
| R34 admin commands and whitelist | `gcs/admin/handler.py` |

## Known limits

- Keyboard events are implemented and tested on the bus (`input.key`), but live key capture
  needs a window, so it is wired in with the GUI in a later phase.
- Motion uses ArduSub's MANUAL_CONTROL scaling (heave 0 to 1000, with 500 as neutral).
- The vehicle link and admin server have been tested with fakes and the included fake
  vehicle, not on real hardware.

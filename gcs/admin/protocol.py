"""Newline-delimited JSON messages for the admin channel (R33)."""
import json

MAX_LINE = 4096


def encode(message):
    """Turn a dict into one line of bytes."""
    return (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")


def decode(line):
    """Turn one received line into a dict. Raises ValueError if it is not valid."""
    if len(line) > MAX_LINE:
        raise ValueError("message too long")
    try:
        message = json.loads(line.decode("utf-8"))
    except ValueError as exc:
        raise ValueError("invalid JSON") from exc
    if not isinstance(message, dict):
        raise ValueError("message must be a JSON object")
    return message

"""Failsafe: neutral commands and an alert when input or the link is lost (R24)."""
import logging
import time

from .queues import drain

logger = logging.getLogger(__name__)


class Failsafe:
    """Tracks whether the operator input and the vehicle link are healthy.

    Input counts as lost when the controller disconnects, or when it was
    streaming and then goes silent for input_timeout_s. The link counts as
    lost when the heartbeat monitor reports it. While either is lost,
    `active` is True and the control loop sends neutral commands. Each new
    combination of reasons raises its own operator alert.
    """

    def __init__(self, bus, input_timeout_s=0.5, clock=time.monotonic):
        self._bus = bus
        self._timeout = input_timeout_s
        self._clock = clock
        self._samples = bus.subscribe("input.gamepad")
        self._disconnected = bus.subscribe("controller.disconnected")
        self._link = bus.subscribe("link.status")
        self._last_sample = None
        self._input_lost = False
        self._link_lost = False
        self._reported = []
        self.active = False

    def reasons(self):
        reasons = []
        if self._input_lost:
            reasons.append("controller input lost")
        if self._link_lost:
            reasons.append("vehicle link lost")
        return reasons

    def pump(self):
        """Process events and check timeouts. Returns True while the failsafe is active."""
        if drain(self._samples):
            self._last_sample = self._clock()
            self._input_lost = False
        if drain(self._disconnected):
            self._last_sample = None
            self._input_lost = True
        if self._last_sample is not None and self._clock() - self._last_sample > self._timeout:
            self._input_lost = True
        for event in drain(self._link):
            self._link_lost = not event.data.get("connected")
        self._update()
        return self.active

    def _update(self):
        reasons = self.reasons()
        if reasons == self._reported:
            return
        self._reported = reasons
        self.active = bool(reasons)
        self._bus.publish("failsafe.state", {"active": self.active, "reasons": reasons})
        if reasons:
            message = "FAILSAFE: " + " and ".join(reasons) + " - sending neutral commands"
            logger.warning(message)
            notice = {"level": "alert", "message": message}
        else:
            logger.info("Failsafe cleared")
            notice = {"level": "info", "message": "Failsafe cleared: control restored"}
        self._bus.publish("operator.notice", notice)

"""Shared lifecycle vocabulary; M2 simulation implements transitions, hardware is pending."""

from enum import StrEnum


class DeviceState(StrEnum):
    IDLE = "idle"
    PREPARING = "preparing"
    PREPARED = "prepared"
    ARMING = "arming"
    WAITING_START = "waiting_start"
    # Running, holding a 0 A rest (or output OFF) until a trigger edge starts the next step.
    WAITING_TRIGGER = "waiting_trigger"
    RUNNING = "running"
    COMPLETE = "complete"
    ABORTING = "aborting"
    ABORTED = "aborted"
    RECOVERING = "recovering"
    ERROR = "error"

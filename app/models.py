"""Typed data models shared across the app."""

from dataclasses import dataclass


@dataclass
class Prompt:
    """A user-defined digest topic with a daily run time ("HH:MM")."""

    id: int
    topic: str
    run_time: str
    enabled: bool
    created_at: str
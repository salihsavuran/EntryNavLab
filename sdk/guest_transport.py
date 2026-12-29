"""Explicit guest-transport surface for the synthetic lab panel.

The current ARM guest protocol is a newline-delimited text key stream
(left/right/enter/back/power/tick/quit) with STATE lines in response. This
module names the supported operations and provides explicit rejection for
unsupported operations so fakes/tests cannot silently accept unknown inputs.
"""
from __future__ import annotations

from typing import Any, Protocol

SUPPORTED_SERIAL_KEYS = frozenset(
    {"left", "right", "enter", "back", "power", "tick", "quit"}
)


class UnsupportedGuestOperation(RuntimeError):
    """Raised when a caller asks a transport/guest for an unsupported action."""


class GuestTransport(Protocol):
    """Minimal fakeable transport used by headless panel/playback adapters."""

    def send(self, key: str) -> None: ...

    def next_state(self, timeout: float = 60) -> Any: ...

    def close(self) -> None: ...


def validate_serial_key(key: str) -> str:
    """Validate one supported synthetic guest key or raise explicitly."""
    if not isinstance(key, str) or key not in SUPPORTED_SERIAL_KEYS:
        raise UnsupportedGuestOperation(
            f"unsupported guest input operation: {key!r}; "
            f"supported keys are {', '.join(sorted(SUPPORTED_SERIAL_KEYS))}"
        )
    return key

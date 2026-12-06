"""Exception types shared by the bot."""

from __future__ import annotations


class FreezeBotError(Exception):
    """Base error for the bot."""


class ConfigError(FreezeBotError):
    """Invalid or incomplete configuration."""


class ChainError(FreezeBotError):
    """A chain poller could not complete a safe unit of work."""


class HttpTransportError(FreezeBotError):
    """The HTTP request did not produce a response."""


class DeliveryError(FreezeBotError):
    """An adapter failed to deliver a notification.

    ``retry_after`` is an optional server-provided delay in seconds.  The
    dispatcher honours it as a floor for the next attempt.
    """

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after

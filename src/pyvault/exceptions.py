"""Exception hierarchy. Each family maps to a stable CLI exit code (docs/protocol.md)."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    USAGE = 2
    DECLINED = 3
    CONNECTIVITY = 4
    AUTHENTICATION = 5
    INTEGRITY = 6
    IO = 7
    UNCONFIRMED = 8
    INTERNAL = 70


class PyVaultError(Exception):
    """Base class. Messages must never contain keys, SAS values, tokens or file contents."""

    exit_code: ExitCode = ExitCode.INTERNAL


class UsageError(PyVaultError):
    exit_code = ExitCode.USAGE


class ConnectivityError(PyVaultError):
    """Network-level failure. Only this family may trigger relay fallback, pre-handshake only."""

    exit_code = ExitCode.CONNECTIVITY


class SignalingError(ConnectivityError):
    """Rendezvous refused or failed (expired room, rate limit, bad message)."""


class WrongInstanceError(SignalingError):
    """This copy of the service does not know the room or the token. Another copy might."""


class ProtocolError(PyVaultError):
    """Malformed, oversized, unknown or out-of-state frame. Terminates the session."""

    exit_code = ExitCode.AUTHENTICATION


class ConnectionLostError(ProtocolError):
    """The established connection ended or stalled. The session is over, like any other
    ProtocolError. It is deliberately not a ConnectivityError: it must never cause a fallback."""

    exit_code = ExitCode.CONNECTIVITY


class PeerAbortedError(ProtocolError):
    """The peer sent an authenticated ABORT."""


class AuthenticationError(PyVaultError):
    """Commitment mismatch, invalid tag, bad counter, missing confirmation."""

    exit_code = ExitCode.AUTHENTICATION


class DeclinedError(PyVaultError):
    """A user rejected the SAS, or confirmation timed out / hit EOF."""

    exit_code = ExitCode.DECLINED


class IntegrityError(PyVaultError):
    exit_code = ExitCode.INTEGRITY


class FileSafetyError(PyVaultError):
    exit_code = ExitCode.IO


class DeliveryUnconfirmedError(PyVaultError):
    """Everything was sent, but the receiver's verdict never arrived."""

    exit_code = ExitCode.UNCONFIRMED

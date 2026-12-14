from .client import CdpClient, CdpConnection, ReceivedEvent
from .codec import decode_cdp, encode_cdp
from .error import (
    CDPCommandError,
    CDPConnectionError,
    CDPDecodeError,
    CDPError,
    CDPEventOverflowError,
    CDPSessionClosedError,
    CDPStreamClosedError,
    CDPTimeoutError,
)
from .error import (  # smelt: ignore[api/reexport-convention] -- Legacy API.
    deprecated_exception as deprecated_exception,
)
from .error import (
    exception_getattr as _exception_getattr,
)
from .event_queue import OverflowPolicy
from .events import EventSubscription
from .executor import CommandExecutor
from .transport import Transport, TransportEvent
from .unset import UNSET, UnsetType

__all__ = [
    "CdpClient",
    "CdpConnection",
    "CommandExecutor",
    "EventSubscription",
    "ReceivedEvent",
    "decode_cdp",
    "encode_cdp",
    "Transport",
    "TransportEvent",
    "CDPError",
    "CDPConnectionError",
    "CDPCommandError",
    "CDPTimeoutError",
    "CDPSessionClosedError",
    "CDPStreamClosedError",
    "CDPDecodeError",
    "CDPEventOverflowError",
    "OverflowPolicy",
    "UNSET",
    "UnsetType",
]


__getattr__ = _exception_getattr(__name__)

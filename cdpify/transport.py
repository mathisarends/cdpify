from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    ItemsView,
    Iterator,
    Mapping,
)
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class TransportEvent:
    """A wire event with a read-only snapshot of its top-level parameters.

    Nested values are shared. Use deepcopy(dict(event.params)) to edit them.
    """

    method: str
    params: Mapping[str, Any]
    session_id: str | None = None

    def __post_init__(self) -> None:
        if type(self.params) is not EventParams:
            object.__setattr__(self, "params", EventParams(self.params))


class Transport(Protocol):
    @property
    def is_connected(self) -> bool:
        """Whether the connection can accept commands."""
        ...

    async def connect(self) -> None:
        """Open the connection before the caller sends commands."""

    async def disconnect(self) -> None:
        """Close the connection and release outstanding requests and event readers."""

    async def execute(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Send and await a command within the total budget in seconds.

        None disables the transport deadline. CdpConnection owns the deadline and
        passes None here, avoiding duplicate timers. Custom transports must
        allow that outer cancellation to propagate.
        Cancellation must release resources associated with the request.
        """
        ...

    def events(self) -> AsyncIterator[TransportEvent]:
        """Yield incoming events until the connection closes.

        ``CdpConnection`` consumes this stream and routes events to listeners.
        Subscribe with ``listen()`` on the connection or a bound client.
        """
        ...


type EventHandler = Callable[[TransportEvent | None], Awaitable[None]]


@runtime_checkable
class CallbackTransport(Transport, Protocol):
    """Optional transport capability for delivering events without a queue."""

    def set_event_handler(self, handler: EventHandler | None) -> None:
        """Select callback delivery before connecting; None selects events().

        Await the handler for each event, in order, and once with None on
        stream closure. Handlers must not wait for commands on this transport:
        they run inside its receive loop. CdpConnection only enqueues listener data.
        """
        ...


class EventParams(Mapping[str, Any]):
    """A shallow snapshot shared by the transport, router and raw listeners.

    Unlike a mapping proxy, this supports deepcopy and pickle.
    """

    __slots__ = ("_data",)

    def __init__(self, params: Mapping[str, Any]) -> None:
        self._data = dict(params)

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __repr__(self) -> str:
        return repr(self._data)

    def items(self) -> ItemsView[str, Any]:
        # Decoding walks every field. Avoid a Python lookup per key.
        return self._data.items()

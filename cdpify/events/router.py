from collections.abc import Callable
from typing import Any

from cdpify.error import CDPSessionClosedError
from cdpify.event_queue import EventQueue, OverflowPolicy, validate_queue_options
from cdpify.transport import TransportEvent

from .dispatcher import EventDispatcher, RawCDPEvent
from .session import SessionState
from .subscription import EventSubscription


class EventRouter:
    """Route transport events to listeners and track the sessions they belong to."""

    def __init__(
        self,
        *,
        max_queue_size: int = 0,
        overflow: OverflowPolicy = "error",
        on_session_closed: Callable[[str], None] | None = None,
    ) -> None:
        # Validate the default even when no listeners are registered yet.
        validate_queue_options(max_queue_size, overflow=overflow)
        self._max_queue_size = max_queue_size
        self._overflow: OverflowPolicy = overflow
        self._on_session_closed = on_session_closed
        self._dispatcher = EventDispatcher()
        self._sessions: dict[str, SessionState] = {}
        self._detached_sessions: set[str] = set()
        self._buffers: dict[str | None, set[EventQueue[RawCDPEvent]]] = {}
        self._closed = False

    @property
    def is_closed(self) -> bool:
        return self._closed

    def open(self) -> None:
        """Accept new listeners again, e.g. after a reconnect."""
        self._closed = False

    def ensure_session_open(self, session_id: str) -> None:
        if self._closed or session_id in self._detached_sessions:
            raise CDPSessionClosedError(session_id)

    def session(self, session_id: str) -> SessionState:
        """Return the state all clients of a session share; closed if it ended."""
        if not session_id:
            raise ValueError("session_id must not be empty")
        state = self._sessions.get(session_id)
        if state is not None:
            return state
        state = SessionState(session_id)
        if self._closed or session_id in self._detached_sessions:
            state.close()
        else:
            self._sessions[session_id] = state
        return state

    def close(self) -> None:
        """End every session and, once its buffer is consumed, every listener."""
        if self._closed:
            return
        self._closed = True
        self._detached_sessions.clear()
        for buffers in self._buffers.values():
            for buffer in buffers:
                buffer.finish()
        self._buffers.clear()
        self._dispatcher = EventDispatcher()
        sessions, self._sessions = self._sessions, {}
        for state in sessions.values():
            self._end_session(state)

    async def dispatch(self, event: TransportEvent) -> bool:
        if self._closed:
            return False
        if event.method == "Target.attachedToTarget":
            self._record_attachment(event)
        # A buffered event may outlive the session registry. Keep the route
        # with the event without registering unknown IDs on raw-only streams.
        route = self._sessions.get(event.session_id) if event.session_id else None
        handled = await self._dispatcher.dispatch(
            event.method,
            RawCDPEvent(
                params=event.params,
                session_id=event.session_id,
                method=event.method,
                session=route,
            ),
        )
        if event.method == "Target.detachedFromTarget":
            # The envelope identifies the parent session, if there is one.
            detached_id = event.params.get("sessionId")
            if isinstance(detached_id, str):
                self.close_session(detached_id)
        return handled

    def close_session(self, session_id: str) -> None:
        """End one session on either a detach reply or a detach notification."""
        if self._closed or session_id in self._detached_sessions:
            return
        self._detached_sessions.add(session_id)
        for buffer in self._buffers.pop(session_id, ()):
            buffer.finish()
        self._dispatcher.remove_session_handlers(session_id)
        state = self._sessions.pop(session_id, None)
        if state is not None:
            self._end_session(state)
        # Chrome ends the sessions attached through this one without a
        # notification, because their parent can no longer receive it.
        children = [
            child.session_id
            for child in self._sessions.values()
            if child.parent_id == session_id
        ]
        for child_id in children:
            self.close_session(child_id)

    def listen[T](
        self,
        *event_types: type[T],
        session_id: str | None,
        timeout_seconds: float | None = None,
        event_name: str | None = None,
        max_queue_size: int | None = None,
        overflow: OverflowPolicy | None = None,
    ) -> EventSubscription[T]:
        """Subscribe one ordered stream to every listed event type in a scope."""
        types_by_name = _resolve_event_types(event_types, event_name)
        return self._subscribe(
            tuple(types_by_name),
            _decoder(types_by_name),
            session_id=session_id,
            timeout_seconds=timeout_seconds,
            max_queue_size=max_queue_size,
            overflow=overflow,
        )

    def listen_all[T, R](
        self,
        *event_types: type[T],
        wrap: Callable[[T, str | None], R],
        wrap_closed: Callable[[T, SessionState], R] | None = None,
        timeout_seconds: float | None = None,
        event_name: str | None = None,
        max_queue_size: int | None = None,
        overflow: OverflowPolicy | None = None,
    ) -> EventSubscription[R]:
        """Pair each event with its route, including sessions closed before read."""
        types_by_name = _resolve_event_types(event_types, event_name)
        decode = _decoder(types_by_name)

        def convert(event: RawCDPEvent) -> R:
            value = decode(event)
            session = event.session
            if wrap_closed is not None and session is not None and session.is_closed:
                return wrap_closed(value, session)
            return wrap(value, event.session_id)

        return self._subscribe(
            tuple(types_by_name),
            convert,
            all_sessions=True,
            timeout_seconds=timeout_seconds,
            max_queue_size=max_queue_size,
            overflow=overflow,
        )

    def listen_raw(
        self,
        method: str | None = None,
        *,
        session_id: str | None,
        all_sessions: bool = False,
        timeout_seconds: float | None = None,
        max_queue_size: int | None = None,
        overflow: OverflowPolicy | None = None,
    ) -> EventSubscription[TransportEvent]:
        """Subscribe to wire dictionaries; None matches every method in scope."""
        return self._subscribe(
            (method,),
            lambda event: TransportEvent(event.method, event.params, event.session_id),
            session_id=session_id,
            all_sessions=all_sessions,
            timeout_seconds=timeout_seconds,
            max_queue_size=max_queue_size,
            overflow=overflow,
        )

    def _subscribe[T](
        self,
        event_names: tuple[str | None, ...],
        convert: Callable[[RawCDPEvent], T],
        *,
        session_id: str | None = None,
        all_sessions: bool = False,
        timeout_seconds: float | None,
        max_queue_size: int | None,
        overflow: OverflowPolicy | None,
    ) -> EventSubscription[T]:
        if session_id is not None:
            self.ensure_session_open(session_id)
        buffer = EventQueue[RawCDPEvent](
            self._max_queue_size if max_queue_size is None else max_queue_size,
            overflow=self._overflow if overflow is None else overflow,
        )
        if self._closed:
            buffer.finish()
            return EventSubscription(
                buffer,
                convert,
                timeout_seconds=timeout_seconds,
                unsubscribe=_do_nothing,
            )

        scope = None if all_sessions else session_id

        async def handler(event: RawCDPEvent) -> None:
            buffer.push(event)
            if buffer.failed:
                unsubscribe()

        def unsubscribe() -> None:
            buffer.finish(discard=True)
            buffers = self._buffers.get(scope)
            if buffers is not None:
                buffers.discard(buffer)
                if not buffers:
                    del self._buffers[scope]
            for event_name in event_names:
                self._dispatcher.remove_handler(
                    event_name,
                    handler,
                    session_id=session_id,
                    all_sessions=all_sessions,
                )

        for event_name in event_names:
            self._dispatcher.add_handler(
                event_name,
                handler,
                session_id=session_id,
                all_sessions=all_sessions,
            )
        self._buffers.setdefault(scope, set()).add(buffer)
        return EventSubscription(
            buffer, convert, timeout_seconds=timeout_seconds, unsubscribe=unsubscribe
        )

    def _record_attachment(self, event: TransportEvent) -> None:
        session_id = event.params.get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            return
        state = self.session(session_id)
        # The envelope names the session that attached this one, if any.
        state.parent = self.session(event.session_id) if event.session_id else None
        target_info = event.params.get("targetInfo")
        target_id = (
            target_info.get("targetId") if isinstance(target_info, dict) else None
        )
        if isinstance(target_id, str):
            state.target_id = target_id

    def _end_session(self, state: SessionState) -> None:
        state.close()
        if self._on_session_closed is not None:
            self._on_session_closed(state.session_id)


def _resolve_event_types(
    event_types: tuple[type, ...], event_name: str | None
) -> dict[str, type]:
    match event_types:
        case ():
            raise TypeError("Pass at least one event type to listen for")
        case (event_type,) if event_name is not None:
            return {event_name: event_type}
    if event_name is not None:
        raise TypeError("event_name= renames a single event type")
    types_by_name: dict[str, type] = {}
    for event_type in event_types:
        name = _event_name(event_type)
        if types_by_name.setdefault(name, event_type) is not event_type:
            raise TypeError(f"{name} is listed with more than one event class")
    return types_by_name


def _decoder(types_by_name: dict[str, type]) -> Callable[[RawCDPEvent], Any]:
    if len(types_by_name) == 1:
        (event_type,) = types_by_name.values()
        return lambda event: event.decode(event_type)
    return lambda event: event.decode(types_by_name[event.method])


def _event_name(event_type: type) -> str:
    name = getattr(event_type, "__cdp_event__", None)
    if not isinstance(name, str):
        raise TypeError(
            f"{event_type.__qualname__} does not define __cdp_event__; "
            "pass event_name= to listen for it"
        )
    return name


def _do_nothing() -> None:
    pass

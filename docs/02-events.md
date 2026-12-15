# Level 2: Events

CDP pushes events such as `Network.requestWillBeSent` or `Page.loadEventFired`
to the connection. `cdpify` exposes them as typed async streams.

## Subscribing

Pass a generated event class to `listen()`. The returned `EventSubscription` is
an async iterator of typed events:

```python
from cdpify.domains.network import RequestWillBeSentEvent

await connection.network.enable()  # most domains only emit events once enabled

async for event in connection.listen(RequestWillBeSentEvent):
    print(event.request.method, event.request.url)
```

An `EventSubscription` supports three ways of reading:

| Usage | Behavior |
| --- | --- |
| `async for event in sub` | Yields events until the stream ends, then stops normally. |
| `await sub.next(timeout_seconds=...)` | Returns one event. Raises `TimeoutError` if none arrives in time, `CDPStreamClosedError` if the stream has ended. |
| `async with sub:` | Unsubscribes when the block exits. Combine with either of the above. |

Further members:

- `await sub.aclose()` unsubscribes immediately and drops buffered events.
- `sub.closed` is `True` once no further events will be returned.
- `sub.dropped_events` counts events discarded by the
  [overflow policy](#limiting-buffered-events).

## Several event types in one stream

Pass several event classes to receive them through one subscription, in the
order Chrome sent them. Tell them apart with `match`:

```python
from cdpify.domains.page import FrameNavigatedEvent, LoadEventFiredEvent

await connection.page.enable()
async with connection.listen(FrameNavigatedEvent, LoadEventFiredEvent) as events:
    await connection.page.navigate(url="https://example.com")
    async for event in events:
        match event:
            case FrameNavigatedEvent(frame=frame):
                print("navigated to", frame.url)
            case LoadEventFiredEvent():
                break
```

Separate subscriptions each keep their own buffer, so the order between them
is lost as soon as one reader falls behind. Use one stream when a handler
depends on what another event type reported first.

The subscription is typed as the union of the classes, here
`EventSubscription[FrameNavigatedEvent | LoadEventFiredEvent]`. Pyright
infers this. Mypy infers `object` for several classes, so annotate the
variable with the union if you use it. `event_name=` renames a single class
and cannot be combined with several.

## Subscribe first, then trigger

A subscription is registered **as soon as `listen()` returns**, and events are
buffered until you read them. So when you wait for an event that your own
command causes, subscribe before sending the command:

```python
from cdpify.domains.page import LoadEventFiredEvent

await connection.page.enable()
async with connection.listen(LoadEventFiredEvent) as loaded:
    await connection.page.navigate(url="https://example.com")
    await loaded.next(timeout_seconds=10)
```

Subscribing after `navigate()` returns would race the browser and could miss
the event.

## Timeouts

`listen(..., timeout_seconds=seconds)` sets a default deadline for every read from that
subscription. `next(timeout_seconds=...)` overrides it for a single read:

| `next()` argument | Meaning |
| --- | --- |
| omitted | Use the `timeout_seconds` given to `listen()` (default: wait forever). |
| `None` | Wait forever. |
| `0` | Return an already buffered event, or raise `TimeoutError` immediately. |
| `seconds` | Wait up to that long. |

An `async for` loop uses the `listen()` timeout for each iteration and raises
`TimeoutError` when it expires.

## When streams end

A stream ends when:

- you leave its `async with` block or call `aclose()`;
- the connection disconnects (buffered events are still delivered first);
- Chrome detaches the target session a [session-scoped](03-sessions.md)
  subscription belongs to (buffered events are delivered first);
- its buffer overflows under `overflow="error"` (see below).

After that, `async for` stops and `next()` raises `CDPStreamClosedError`, or
`CDPEventOverflowError` for an overflow.

## Scopes: root, session, all

Every event arrives either on the root connection or on a target session.
Choose the scope with the object you call `listen()` on:

| Call | Receives |
| --- | --- |
| `connection.listen(Event)` | Events from the root connection only |
| `tab.listen(Event)` | Events from that session only |
| `connection.listen_all(Event)` | Events from the root and every session |

```python
tab = await connection.attach(target_id)

async for event in tab.listen(RequestWillBeSentEvent):
    print(event.request.url)  # this tab's requests only
```

`listen_all()` wraps each event in a `ReceivedEvent` so the routing metadata
stays separate from the CDP model:

```python
async for received in connection.listen_all(RequestWillBeSentEvent):
    print(received.session_id, received.value.request.url)
```

`received.session_id` is `None` for root events. `received.client` sends
commands on the route the event arrived on: the session's `CdpClient`, or the
connection itself for a root event. That is the client to answer with:

```python
from cdpify.domains.fetch import RequestPausedEvent

async for received in connection.listen_all(RequestPausedEvent):
    tab = received.client
    await tab.fetch.continue_request(request_id=received.value.request_id)
```

An open session always has the same client, so `received.client` is the
object `attach()` or `for_session()` returned for that session. Use
`received.client.target_id` to find out which tab a session event belongs to.
Buffered events keep the original target and parent even if the session has
ended by the time you read them. In that case `received.client.is_closed` is
true and the client cannot send commands.

## Running several listeners

Each subscription is independent. To process several event types
concurrently, run one task per stream:

```python
from cdpify.domains.network import LoadingFailedEvent, ResponseReceivedEvent


async def log_responses() -> None:
    async for event in connection.listen(ResponseReceivedEvent):
        print(event.response.status, event.response.url)


async def log_failures() -> None:
    async for event in connection.listen(LoadingFailedEvent):
        print("failed:", event.error_text)


async with asyncio.TaskGroup() as group:
    group.create_task(log_responses())
    group.create_task(log_failures())
```

See [`examples/network_monitoring.py`](../examples/network_monitoring.py) for a
complete script.

## Event models are shared and read-only

An incoming event is decoded once per event class, when the first listener
reads it. All matching `listen()`, `CdpClient.listen()` and `listen_all()`
subscriptions receive **the same object**. Treat events as read-only; changing
one changes what the other listeners see. Copy it if you need a private,
mutable instance:

```python
from copy import deepcopy

owned = deepcopy(event)
```

Unread events are never decoded, and the cached model is released once every
subscription has read or discarded the event.

## Limiting buffered events

By default every subscription buffers without limit. Set `max_queue_size` on
the connection to cap each listener's buffer, and override it per subscription.
`0` means unlimited.

What happens when a buffer is full depends on the overflow policy:

| `overflow=` | Behavior |
| --- | --- |
| `"error"` (default) | The affected subscription ends; its next read raises `CDPEventOverflowError`. |
| `"drop_oldest"` | The oldest buffered event is discarded and `dropped_events` is incremented. |

`"error"` makes loss explicit. That matters for events that need a reply, such
as `Fetch.requestPaused`, where silently dropping one would stall a request.
Choose `"drop_oldest"` for streams where loss is acceptable:

```python
connection = CdpConnection(ws_url, max_queue_size=256, overflow="drop_oldest")

async with connection:
    async with connection.listen(RequestWillBeSentEvent, max_queue_size=32) as events:
        event = await events.next(timeout_seconds=10)
        print(events.dropped_events)
```

Overflow never blocks command responses or other subscriptions. The same
options apply to `listen()`, `listen_all()`, session listeners and raw streams.

`CDPEventOverflowError` carries `max_queue_size` and `dropped_events` for
diagnostics.

## Raw events

Raw subscriptions skip decoding and yield `TransportEvent` objects with the wire
`method`, the `camelCase` `params` mapping and the `session_id`. Use them for
events missing from the generated spec, or to inspect the wire data:

```python
async with tab.listen_raw("Future.event") as events:
    event = await events.next(timeout_seconds=5)
    print(event.method, event.session_id, event.params)
```

| Call | Scope |
| --- | --- |
| `connection.listen_raw(method)` | Root connection |
| `session.listen_raw(method)` | One session |
| `connection.listen_all_raw(method)` | Root and every session |

Omit `method` to receive every event in the scope. Raw streams follow the same
lifetime and buffering rules as typed ones.

All listeners share a read-only snapshot of the top-level parameters. Assigning
or deleting a key in `event.params` raises `TypeError`. Use `dict(event.params)`
to edit top-level keys or pass the parameters to `json.dumps()`.

Nested dictionaries and lists are still shared with other listeners and the
lazy decoder. To edit nested values, make a private copy first.

```python
from copy import deepcopy

params = deepcopy(dict(event.params))
```

## Custom event classes

Generated event classes carry their wire name in `__cdp_event__`. To decode an
event into your own dataclass, pass the name explicitly:

```python
from dataclasses import dataclass


@dataclass
class LoadFired:
    timestamp: float


async for event in connection.listen(LoadFired, event_name="Page.loadEventFired"):
    print(event.timestamp)
```

Generated event dataclasses contain only fields defined by the CDP
specification; routing data such as the session ID is never mixed in.

## Next

**Level 3: [Multiple targets](03-sessions.md).** Attach to several tabs and
route commands and events per target. Event-driven recipes are in the
[cookbook](cookbook.md#level-2-events).

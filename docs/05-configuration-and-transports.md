# Level 5: Configuration and transports

This guide covers every `CdpConnection` option and the transport layer underneath
it.

## Connection options

```python
connection = CdpConnection(
    "ws://127.0.0.1:9222/devtools/browser/...",
    # Commands and events
    default_timeout_seconds=30.0,       # total budget per command in seconds; None disables
    max_queue_size=0,           # per-listener event buffer; 0 = unlimited
    overflow="error",           # or "drop_oldest"
    # WebSocket transport
    additional_headers={"Authorization": "Bearer token"},
    max_frame_size=100 * 1024 * 1024,
    compression=None,           # or "deflate"
    open_timeout_seconds=10.0,
    close_timeout_seconds=10.0,
)
```

| Option | Default | Meaning |
| --- | --- | --- |
| `url` | (required unless `transport`) | WebSocket URL of a page or the browser |
| `transport` | `None` | A custom [`Transport`](#custom-transports). Mutually exclusive with `url`. |
| `default_timeout_seconds` | `30.0` | Total budget per command in seconds, for every transport. See [Timeouts](04-timeouts-and-errors.md#timeouts). |
| `max_queue_size` | `0` | Buffer limit per event listener. `0` is unlimited. See [Events](02-events.md#limiting-buffered-events). |
| `overflow` | `"error"` | What a full buffer does: end that stream with an error, or `"drop_oldest"` |
| `additional_headers` | `None` | Extra HTTP headers for the WebSocket handshake |
| `max_frame_size` | 100 MiB | Largest accepted incoming frame, in bytes. Raise it for large screenshots or response bodies. |
| `compression` | `None` | `"deflate"` enables WebSocket compression |
| `open_timeout_seconds` | `10.0` | Seconds allowed for the opening handshake |
| `close_timeout_seconds` | `10.0` | Seconds allowed for the closing handshake |

The last five options configure the built-in WebSocket transport and only
apply when you pass `url`. A custom transport manages its own connection
settings.

### Compression

Compression is off by default: on a local connection it costs CPU and adds
latency. Turn it on when Chrome runs on another machine and bandwidth matters
more:

```python
connection = CdpConnection(remote_url, compression="deflate")
```

### Proxies

Connections use the proxy from `HTTP_PROXY`, `HTTPS_PROXY` or the system
settings, so a remote browser stays reachable from a company network.
`localhost`, names ending in `.localhost` and loopback addresses such as
`127.0.0.1` and `[::1]` always connect directly.

### JSON backend

With the `orjson` extra installed, the WebSocket transport uses `orjson` for
encoding and decoding automatically, and falls back to the standard library
otherwise. Outgoing messages stay text frames either way.

With both backends, NaN and infinity raise `ValueError` before anything is
sent, because JSON cannot represent them. Raw `execute()` parameters must be in
wire format. Generated models raise `TypeError` there, so convert them with
[`encode_cdp()`](04-timeouts-and-errors.md#decoding-raw-payloads) first.

Both backends send enum members as their value, `UUID` objects as strings, and
`datetime`, `date` and `time` objects as ISO 8601 strings. CDP fields that hold
a time, such as `expires` on a cookie, expect a number. Pass
`moment.timestamp()` there.

```bash
pip install "cdpify[websocket,orjson]"
```

### Logging

`cdpify` logs through the standard `logging` module under the `cdpify`
namespace. Enable debug output to see every event method as it arrives:

```python
import logging

logging.getLogger("cdpify").setLevel(logging.DEBUG)
```

Logs and errors name only the scheme, host and port of the WebSocket URL,
because hosted browsers often take an API key in the rest of it.

## Connection lifecycle

```python
connection = CdpConnection(ws_url)

await connection.connect()      # raises CDPConnectionError if already connected
print(connection.is_connected)
await connection.disconnect()   # idempotent and safe to call concurrently
```

`async with CdpConnection(...)` does the same. A connection can be reconnected after
it has disconnected. On disconnect, event streams deliver what they have
buffered and then end. Subscriptions and bound clients do not carry over to a
new connection: subscribe and attach again after reconnecting. Cancelling one
caller of `disconnect()` does not interrupt the shutdown that other callers
wait for.

## Transports

A transport moves CDP messages; `CdpConnection` adds typing, timeouts, sessions and
event routing on top. `CdpConnection(url)` creates the built-in
`WebSocketTransport`, which needs the `websocket` extra. `connection.transport`
returns the transport in use.

### Using `WebSocketTransport` directly

For low-level tooling you can use the transport directly. It accepts the
WebSocket options listed above. Its commands have no default deadline.

```python
from cdpify.transports.websocket import WebSocketTransport

transport = WebSocketTransport(ws_url, compression="deflate")
await transport.connect()
try:
    result = await transport.execute(
        "Runtime.evaluate", {"expression": "1 + 1"}, timeout_seconds=5
    )
finally:
    await transport.disconnect()
```

Its `max_queue_size` and `overflow` options bound the buffer of its own
`events()` stream with the same policies as connection subscriptions.
`transport.dropped_events` counts the events that policy discarded from the
current stream. A stream after a reconnect starts again at zero.
Each call to `events()` binds to one connection, even if you start reading
later. You can start a reader before the first `connect()`. It ends if that
attempt fails or is cancelled. After reconnecting, call `events()` again.

### Custom transports

To speak CDP over something else, such as a pipe, a proxy or an in-memory
fake for tests, implement the `Transport` protocol and pass it to the connection:

```python
from collections.abc import AsyncIterator
from typing import Any

from cdpify import CdpConnection, TransportEvent


class MyTransport:
    @property
    def is_connected(self) -> bool: ...

    async def connect(self) -> None: ...

    async def disconnect(self) -> None: ...

    async def execute(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]: ...

    def events(self) -> AsyncIterator[TransportEvent]: ...


connection = CdpConnection(transport=MyTransport())
```

The contract:

- `execute()` sends one command, routed to `session_id` if given, and returns
  the response's `result` dictionary. Raise `CDPCommandError` for CDP error
  responses.
- `timeout_seconds` is the total budget. Pass `None` to disable the deadline.
  `CdpConnection` enforces its own deadline and passes `None`, so your transport
  must let the outer cancellation propagate and release that request's
  resources when cancelled.
- `events()` yields a `TransportEvent(method, params, session_id)` for every
  incoming event until the connection closes. `CdpConnection` is its only
  consumer. Constructing a `TransportEvent` takes a shallow snapshot of
  `params`. Treat nested lists and dictionaries as read-only after delivery.
- `disconnect()` releases outstanding requests and ends the event stream. If it
  raises, the caller of `connection.disconnect()` gets that error. While
  `is_connected` stays true, calling `connection.disconnect()` again retries.

### Callback delivery

For lower latency, a transport can additionally implement
`CallbackTransport` from `cdpify.transport` and push events straight into the
connection instead of through `events()`; the built-in WebSocket transport does
this. The connection calls `set_event_handler(handler)` before connecting. Await
the handler for each event in order, and once with `None` when the stream
closes. The handler runs inside your receive loop, so it must never wait for a
command response on the same transport.

Transports that implement only `events()` keep working.

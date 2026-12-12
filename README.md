# cdpify

**Fully typed, Pythonic access to the Chrome DevTools Protocol.**

The Chrome DevTools Protocol (CDP) is a JSON-over-WebSocket API with hundreds
of commands and events. `cdpify` generates a typed Python API from the official
specification: every command is a method, every parameter a keyword argument,
every result and event a dataclass, and your editor knows all of them.

**Raw CDP:** hand-built JSON, string keys, untyped results.

```python
await ws.send(json.dumps({
    "id": 1,
    "method": "Runtime.evaluate",
    "params": {"expression": "document.title", "returnByValue": True},
}))
title = json.loads(await ws.recv())["result"]["result"]["value"]
```

**cdpify:** one typed, autocompleted call.

```python
result = await connection.runtime.evaluate(
    expression="document.title",
    return_by_value=True,
)
title = result.result.value
```

## Why cdpify?

- **Typed end to end.** Arguments, results, events and nested protocol types
  are generated dataclasses, enums and aliases. Autocomplete, hover docs and
  Pyright/mypy checks work out of the box.
- **Pythonic.** `snake_case` names, keyword arguments, `async with`,
  `async for`, `StrEnum`s and regular exceptions. `cdpify` converts to and from
  the `camelCase` wire format for you.
- **Complete.** All 59 CDP domains, regenerated weekly from upstream Chrome.
  The spec's descriptions, units and deprecation markers land in the
  docstrings.
- **Lean.** No required dependencies; the WebSocket transport and `orjson`
  speedups are optional extras.

## Installation

```bash
pip install "cdpify[websocket]"
```

Requires Python 3.12+. Add the `orjson` extra for faster JSON
(`pip install "cdpify[websocket,orjson]"`).

Upgrading from 0.6.x? See the [migration guide](https://github.com/mathisarends/cdpify/blob/main/docs/migration.md#06x--unreleased).

## Quick start

Start Chrome with remote debugging enabled:

```bash
chrome --remote-debugging-port=9222 --user-data-dir=/tmp/cdpify-profile
```

Then connect to a tab and drive it:

```python
import asyncio
import json
from urllib.request import urlopen

from cdpify import CdpConnection
from cdpify.domains.page import LoadEventFiredEvent


def page_url() -> str:
    with urlopen("http://localhost:9222/json") as response:
        targets = json.load(response)
    return next(t["webSocketDebuggerUrl"] for t in targets if t["type"] == "page")


async def main() -> None:
    async with CdpConnection(page_url()) as connection:
        await connection.page.enable()
        async with connection.listen(LoadEventFiredEvent) as loaded:
            await connection.page.navigate(url="https://example.com")
            await loaded.next(timeout_seconds=10)

        result = await connection.runtime.evaluate(
            expression="document.title",
            return_by_value=True,
        )
        print(result.result.value)


asyncio.run(main())
```

## Core API at a glance

A `CdpConnection` owns the WebSocket. A direct page connection can run page
commands immediately. On a browser connection, use `attach(target_id)` to
get a `CdpClient` bound to one session. Both expose the same generated domains,
raw commands and scoped event streams.

| You want to… | API |
| --- | --- |
| Connect | `async with CdpConnection(ws_url) as connection:` |
| Send a command | `await connection.<domain>.<command>(**params)`, e.g. `connection.page.navigate(url=...)` |
| Wait for one event | `async with connection.listen(Event) as sub:` … `await sub.next(timeout_seconds=10)` |
| Stream events | `async for event in connection.listen(Event):` |
| Attach to a target | `tab = await connection.attach(target_id)` |
| Use an existing session | `tab = connection.for_session(session_id)` |
| Bring a tab to the front | `await tab.page.bring_to_front()` |
| Release one session | `await tab.detach()` |
| Limit how long a call may take | `async with asyncio.timeout(5):` |
| Call something not in the spec | `await connection.execute("Domain.method", {...})` |

### Commands

Domains are properties, commands are methods, results are dataclasses:

```python
document = await connection.dom.get_document()
heading = await connection.dom.query_selector(node_id=document.root.node_id, selector="h1")
html = await connection.dom.get_outer_html(node_id=heading.node_id)
print(html.outer_html)
```

### Events

Subscribe with a generated event class and iterate. Subscriptions buffer from
the moment they are created, so subscribe first and then trigger the event:

```python
from cdpify.domains.page import LoadEventFiredEvent

await connection.page.enable()
async with connection.listen(LoadEventFiredEvent) as loaded:
    await connection.page.navigate(url="https://example.com")
    await loaded.next(timeout_seconds=10)
```

```python
from cdpify.domains.network import ResponseReceivedEvent

await connection.network.enable()
async for event in connection.listen(ResponseReceivedEvent):
    print(event.response.status, event.response.url)
```

### Multiple tabs

Use the browser WebSocket URL from `/json/version` to control several tabs.
Each client keeps its own route when the foreground tab changes.

```python
async with CdpConnection(browser_url) as connection:
    a = await connection.target.create_target(url="about:blank")
    b = await connection.target.create_target(url="about:blank")
    first = await connection.attach(a.target_id)
    second = await connection.attach(b.target_id)

    await second.page.bring_to_front()
    title = await first.runtime.evaluate(expression="document.title")
    await first.page.bring_to_front()
    await second.detach()  # The second tab stays open.
```

### Errors

Failures are ordinary exceptions:

```python
from cdpify import CDPCommandError

try:
    await connection.dom.query_selector(node_id=-1, selector="h1")
except CDPCommandError as error:
    print(error.method, error.code, error.message)
```

## Documentation

The docs are a learning path: each level builds on the previous one.

| Level | Guide | You learn |
| --- | --- | --- |
| 1 | [First steps](https://github.com/mathisarends/cdpify/blob/main/docs/01-first-steps.md) | Connecting, commands, naming, enums, types |
| 2 | [Events](https://github.com/mathisarends/cdpify/blob/main/docs/02-events.md) | Subscriptions, timeouts, scopes, buffering |
| 3 | [Multiple targets](https://github.com/mathisarends/cdpify/blob/main/docs/03-sessions.md) | Attaching to tabs, sessions, concurrency |
| 4 | [Timeouts and errors](https://github.com/mathisarends/cdpify/blob/main/docs/04-timeouts-and-errors.md) | Deadlines, error types, decoding, `UNSET` |
| 5 | [Configuration and transports](https://github.com/mathisarends/cdpify/blob/main/docs/05-configuration-and-transports.md) | All connection options, custom transports |
| ★ | [Cookbook](https://github.com/mathisarends/cdpify/blob/main/docs/cookbook.md) | Complete recipes, from screenshots to request interception |

See also the [migration guide](https://github.com/mathisarends/cdpify/blob/main/docs/migration.md),
[development guide](https://github.com/mathisarends/cdpify/blob/main/docs/development.md),
runnable [examples](https://github.com/mathisarends/cdpify/tree/main/examples)
and the [changelog](https://github.com/mathisarends/cdpify/blob/main/CHANGELOG.md).

## Resources

- [Chrome DevTools Protocol reference](https://chromedevtools.github.io/devtools-protocol/)
- [CDP specification repository](https://github.com/ChromeDevTools/devtools-protocol)

The code-generation approach was inspired by
[`cdp-use`](https://github.com/browser-use/cdp-use).

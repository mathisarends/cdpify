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
result = await client.runtime.evaluate(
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

Upgrading from 0.5.x? See the [0.6.0 migration guide](https://github.com/mathisarends/cdpify/blob/main/docs/migration.md#05x--060).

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

from cdpify import CdpClient


def page_url() -> str:
    with urlopen("http://localhost:9222/json") as response:
        targets = json.load(response)
    return next(t["webSocketDebuggerUrl"] for t in targets if t["type"] == "page")


async def main() -> None:
    async with CdpClient(page_url()) as client:
        await client.page.navigate(url="https://example.com")

        result = await client.runtime.evaluate(
            expression="document.title",
            return_by_value=True,
        )
        print(result.result.value)


asyncio.run(main())
```

### Use a hosted browser endpoint

When a host supplies a complete browser-level `wss://` URL, pass it directly to
`CdpClient`. The local `/json` endpoint in the quick start returns page URLs.
Browser-level connections use `client.attach()` to send page commands to a
particular target. See the [Cloudbrowser connection guide][hosted-cdp] for an
example of a hosted endpoint and its reconnect behavior.

[hosted-cdp]: https://cloudbrowser.tv/docs/connections

Provide `BROWSER_CDP_URL` through your environment or secret store. Preserve the
complete URL, including its path and query string, and keep it out of logs when
it grants access. The example below requires a host that allows CDP browser
context creation. It creates and disposes only a fresh context, leaving the
browser and any existing tabs open.

```python
import asyncio
import os

from cdpify import CdpClient


async def main() -> None:
    async with CdpClient(os.environ["BROWSER_CDP_URL"]) as client:
        context = await client.target.create_browser_context(dispose_on_detach=True)
        try:
            target = await client.target.create_target(
                url="about:blank",
                browser_context_id=context.browser_context_id,
            )
            tab = await client.attach(target.target_id)
            result = await tab.runtime.evaluate(
                expression="document.title = 'Temporary CDP tab'",
                return_by_value=True,
            )
            print(result.result.value)
        finally:
            await client.target.dispose_browser_context(
                browser_context_id=context.browser_context_id
            )


asyncio.run(main())
```

## Core API at a glance

Almost everything you do with `cdpify` uses these few building blocks:

| You want to… | API |
| --- | --- |
| Connect | `async with CdpClient(ws_url) as client:` |
| Send a command | `await client.<domain>.<command>(**params)`, e.g. `client.page.navigate(url=...)` |
| Wait for one event | `async with client.listen(Event) as sub:` … `await sub.next(timeout_seconds=10)` |
| Stream events | `async for event in client.listen(Event):` |
| Control another tab | `tab = await client.attach(target_id)`, then `tab.page`, `tab.listen(...)` |
| Limit how long a call may take | `async with asyncio.timeout(5):` |
| Call something not in the spec | `await client.execute("Domain.method", {...})` |

### Commands

Domains are properties, commands are methods, results are dataclasses:

```python
document = await client.dom.get_document()
heading = await client.dom.query_selector(node_id=document.root.node_id, selector="h1")
html = await client.dom.get_outer_html(node_id=heading.node_id)
print(html.outer_html)
```

### Events

Subscribe with a generated event class and iterate. Subscriptions buffer from
the moment they are created, so subscribe first and then trigger the event:

```python
from cdpify.domains.page import LoadEventFiredEvent

await client.page.enable()
async with client.listen(LoadEventFiredEvent) as loaded:
    await client.page.navigate(url="https://example.com")
    await loaded.next(timeout_seconds=10)
```

```python
from cdpify.domains.network import ResponseReceivedEvent

await client.network.enable()
async for event in client.listen(ResponseReceivedEvent):
    print(event.response.status, event.response.url)
```

### Sessions

Connect to the browser once and drive many targets concurrently:

```python
target = await client.target.create_target(url="https://example.org")
tab = await client.attach(target.target_id)

await tab.page.enable()
shot = await tab.page.capture_screenshot(format="png")
```

### Errors

Failures are ordinary exceptions:

```python
from cdpify import CDPCommandError

try:
    await client.dom.query_selector(node_id=-1, selector="h1")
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
| 5 | [Configuration and transports](https://github.com/mathisarends/cdpify/blob/main/docs/05-configuration-and-transports.md) | All client options, custom transports |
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

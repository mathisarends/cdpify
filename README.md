# cdpify

[![PyPI version](https://img.shields.io/pypi/v/cdpify?style=for-the-badge&logo=pypi&logoColor=white&color=3776AB)](https://pypi.org/project/cdpify/)
[![Python 3.12 | 3.13 | 3.14 | 3.15](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14%20%7C%203.15-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://github.com/mathisarends/cdpify/blob/main/.github/workflows/ci.yml)
[![CI status](https://img.shields.io/github/actions/workflow/status/mathisarends/cdpify/ci.yml?branch=main&style=for-the-badge&logo=githubactions&logoColor=white&label=CI)](https://github.com/mathisarends/cdpify/actions/workflows/ci.yml)

**A typed, async Python client for the [Chrome DevTools Protocol](https://chromedevtools.github.io/devtools-protocol/), generated from its specification.**

CDP is JSON over a WebSocket, so you can use it from Python without a client
library. Here is the same task with and without cdpify: count the links on a page.
`page_ws_url` is the tab's WebSocket URL, and [First steps](https://github.com/mathisarends/cdpify/blob/main/docs/01-first-steps.md#find-a-websocket-url)
shows where to find it.

### Without cdpify

```python
import json
from websockets.asyncio.client import connect

async with connect(page_ws_url) as ws:
    await ws.send(json.dumps({"id": 1, "method": "DOM.getDocument"}))
    while (reply := json.loads(await ws.recv())).get("id") != 1:
        pass  # an event, not the reply

    root_id = reply["result"]["root"]["nodeId"]
    await ws.send(json.dumps({
        "id": 2,
        "method": "DOM.querySelectorAll",
        "params": {"nodeId": root_id, "selector": "a[href]"},
    }))
    while (reply := json.loads(await ws.recv())).get("id") != 2:
        pass

    print(len(reply["result"]["nodeIds"]))
```

### With cdpify

```python
from cdpify import CdpConnection

async with CdpConnection(page_ws_url) as tab:
    document = await tab.dom.get_document()
    links = await tab.dom.query_selector_all(
        node_id=document.root.node_id,
        selector="a[href]",
    )
    print(len(links.node_ids))
```

Both send the same two commands. The differences:

| | Without cdpify | With cdpify |
| --- | --- | --- |
| **Commands** | Method and parameter names are strings you look up in the docs | Methods with keyword arguments, autocompletion and the spec's docs on hover |
| **Typos** | Chrome rejects an unknown method, but ignores an unknown optional parameter: `returnByvalue` has no effect and raises no error | Pyright reports it in your editor, and Python raises a `TypeError` |
| **Results** | Nested dictionaries | Dataclasses: `links.node_ids` is a `list[int]` |
| **Replies** | You match IDs and skip events that arrive in between | Each `await` returns its own reply, even with commands running concurrently |
| **Errors** | `reply["result"]` raises a `KeyError` | `CDPCommandError` with the method, code and Chrome's message |

For one or two commands in a script, the first version is fine. cdpify pays off
once you use more of the protocol or need commands and events at the same time.

## Events

Chrome sends events over the same socket as replies. To print the HTTP status
of a page reload, you need `Network.responseReceived`.

**Without cdpify**

```python
await ws.send(json.dumps({"id": 1, "method": "Network.enable"}))
await ws.send(json.dumps({"id": 2, "method": "Page.reload"}))

async for raw in ws:
    message = json.loads(raw)
    if message.get("method") != "Network.responseReceived":
        continue
    if message["params"]["type"] == "Document":
        response = message["params"]["response"]
        print(response["status"], response["url"])
        break
```

This loop now owns the socket. If it sends another command, it also has to pick
out the reply, and the `while` loop from the first example would throw away
every event that arrives before it.

**With cdpify**

```python
from cdpify.domains.network import ResourceType, ResponseReceivedEvent

await tab.network.enable()
async with tab.listen(ResponseReceivedEvent, timeout_seconds=10) as responses:
    await tab.page.reload()
    async for event in responses:
        if event.type is ResourceType.DOCUMENT:
            print(event.response.status, event.response.url)
            break
```

Each `listen()` has its own buffer, so you can send commands inside the loop and
run several listeners side by side. Events are dataclasses too: `event.type` is
a `ResourceType` enum and `event.response.status` an `int`.

## From the CDP docs to Python

All 59 domains are generated from the spec and follow the same naming rules, so
you can keep using the [CDP reference](https://chromedevtools.github.io/devtools-protocol/):

| CDP | cdpify |
| --- | --- |
| `DOM.getOuterHTML` | `tab.dom.get_outer_html()` |
| `returnByValue` | `return_by_value` |
| `Network.responseReceived` | `ResponseReceivedEvent` |

If Chrome has a command that the bundled spec doesn't know yet, send it by its
CDP name. You get the plain result dictionary back:

```python
result = await tab.execute("Domain.newCommand", {"someParam": True})
```

## Get started

```bash
pip install "cdpify[websocket]"
```

Requires **Python 3.12+**. The core has no required dependencies. The
`websocket` extra adds the Chrome transport, and `orjson` is optional for
faster JSON encoding and decoding.

Follow [First steps](https://github.com/mathisarends/cdpify/blob/main/docs/01-first-steps.md)
to start Chrome and find a page's WebSocket URL. Inside
`async with CdpConnection(page_ws_url) as tab:` you can run the examples above.
For several tabs, `await browser.attach(target_id)` returns a session-bound
`CdpClient` with the same domain namespaces.

Upgrading? The [migration guide](https://github.com/mathisarends/cdpify/blob/main/docs/migration.md)
lists what to change for each release. Coming from 0.6.x, start by replacing
`CdpClient(page_ws_url)` with `CdpConnection(page_ws_url)`.

## Explore cdpify

| Task | Guide |
| --- | --- |
| Connect to an existing tab and run JavaScript | [First steps](https://github.com/mathisarends/cdpify/blob/main/docs/01-first-steps.md) |
| Wait for a page load or stream network requests | [Events](https://github.com/mathisarends/cdpify/blob/main/docs/02-events.md) |
| Drive several tabs over one connection | [Multiple targets](https://github.com/mathisarends/cdpify/blob/main/docs/03-sessions.md) |
| Set deadlines and handle failed commands | [Timeouts and errors](https://github.com/mathisarends/cdpify/blob/main/docs/04-timeouts-and-errors.md) |
| Tune buffering or bring your own transport | [Configuration and transports](https://github.com/mathisarends/cdpify/blob/main/docs/05-configuration-and-transports.md) |
| Extract links, capture console output or mock an API | [Cookbook](https://github.com/mathisarends/cdpify/blob/main/docs/cookbook.md) |

Browse the [runnable examples](https://github.com/mathisarends/cdpify/tree/main/examples)
or see the [development guide](https://github.com/mathisarends/cdpify/blob/main/docs/development.md)
to run tests and regenerate the client. Check the
[changelog](https://github.com/mathisarends/cdpify/blob/main/CHANGELOG.md) before upgrading.

The code generator was inspired by [`cdp-use`](https://github.com/browser-use/cdp-use).
